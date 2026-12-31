"""SQLite 兼容升级测试: 旧事件约束必须安全扩展且保留已有审核历史."""

import sqlite3
from pathlib import Path

from sellerflow.listing.task_store import ReviewTaskStore


def test_old_sqlite_event_table_is_rebuilt_without_losing_history(tmp_path: Path) -> None:
    """旧四类事件表升级后可以写 reopened, 原事件编号与内容保持不变."""
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as connection:
        connection.executescript(
            """
            CREATE TABLE listing_tasks (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE listing_task_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                event_type TEXT NOT NULL CHECK (
                    event_type IN ('created', 'draft_edited', 'approved', 'returned')
                ),
                actor TEXT NOT NULL,
                version INTEGER NOT NULL,
                occurred_at TEXT NOT NULL,
                details_json TEXT NOT NULL,
                FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
            );
            CREATE INDEX idx_listing_task_events_task ON listing_task_events(task_id, id);
            CREATE INDEX idx_listing_task_events_occurred
                ON listing_task_events(occurred_at DESC, id DESC);
            INSERT INTO listing_tasks (id, status, updated_at)
                VALUES ('task-old', 'returned', '2026-12-30T00:00:00+00:00');
            INSERT INTO listing_task_events (
                task_id, event_type, actor, version, occurred_at, details_json
            ) VALUES (
                'task-old', 'returned', '旧审核人', 1,
                '2026-12-30T00:00:00+00:00', '{"comment":"旧退回原因"}'
            );
            """
        )

    ReviewTaskStore(database).ensure_schema()

    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        event_sql = str(
            connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' "
                "AND name = 'listing_task_events'"
            ).fetchone()["sql"]
        )
        assert "'reopened'" in event_sql
        assert "'plan_updated'" in event_sql
        old = connection.execute(
            "SELECT id, event_type, actor, details_json FROM listing_task_events WHERE id = 1"
        ).fetchone()
        assert dict(old) == {
            "id": 1,
            "event_type": "returned",
            "actor": "旧审核人",
            "details_json": '{"comment":"旧退回原因"}',
        }
        connection.execute(
            "INSERT INTO listing_task_events "
            "(task_id, event_type, actor, version, occurred_at, details_json) "
            "VALUES ('task-old', 'reopened', '新审核人', 1, "
            "'2026-12-31T00:00:00+00:00', '{}')"
        )
        connection.execute(
            "INSERT INTO listing_task_events "
            "(task_id, event_type, actor, version, occurred_at, details_json) "
            "VALUES ('task-old', 'plan_updated', '新审核人', 1, "
            "'2026-12-31T00:01:00+00:00', '{}')"
        )
        count = connection.execute("SELECT COUNT(*) FROM listing_task_events").fetchone()[0]
        assert count == 3

        task_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(listing_tasks)")
        }
        assert {"data_source", "trial_cohort", "priority", "due_at"} <= task_columns
        migrated = connection.execute(
            "SELECT priority, due_at FROM listing_tasks WHERE id = 'task-old'"
        ).fetchone()
        assert tuple(migrated) == ("normal", None)
        feedback_table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name = 'listing_rule_feedback_dispositions'"
        ).fetchone()
        # 旧 SQLite 库连接时直接补建新增表, 无需重建或清空已有反馈与任务.
        assert feedback_table is not None
