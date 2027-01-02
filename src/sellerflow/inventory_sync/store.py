"""库存同步运行、逐项结果和审计事件的 SQLite/PostgreSQL 持久化."""

import sqlite3
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

from sellerflow.database import DatabaseTarget, database_connection, is_postgres_target
from sellerflow.execution.models import ExecutionStatus
from sellerflow.inventory_sync.errors import (
    InventorySyncIdempotencyConflictError,
    InventorySyncNotFoundError,
    InventorySyncNotRetryableError,
)
from sellerflow.inventory_sync.models import (
    InventorySyncDecision,
    InventorySyncItemResult,
    InventorySyncItemStatus,
    InventorySyncRunDetail,
    InventorySyncRunListResponse,
    InventorySyncRunStatus,
    InventorySyncRunSummary,
)

_TABLES = """
CREATE TABLE IF NOT EXISTS inventory_sync_runs (
    id TEXT PRIMARY KEY,
    retry_of_run_id TEXT,
    source TEXT NOT NULL,
    actor TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (
        status IN ('pending', 'running', 'completed', 'partial_failed', 'failed')
    ),
    total_items INTEGER NOT NULL DEFAULT 0,
    applied_count INTEGER NOT NULL DEFAULT 0,
    unchanged_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    result_message TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (retry_of_run_id) REFERENCES inventory_sync_runs(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS inventory_sync_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    sku TEXT NOT NULL,
    quantity INTEGER,
    status TEXT NOT NULL CHECK (
        status IN ('pending', 'applied', 'unchanged', 'skipped', 'failed')
    ),
    decision TEXT,
    execution_id TEXT,
    execution_status TEXT,
    message TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES inventory_sync_runs(id) ON DELETE CASCADE,
    UNIQUE (run_id, position)
);

CREATE TABLE IF NOT EXISTS inventory_sync_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    detail TEXT,
    FOREIGN KEY (run_id) REFERENCES inventory_sync_runs(id) ON DELETE CASCADE
);
"""

_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_inventory_sync_runs_updated
    ON inventory_sync_runs(updated_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_inventory_sync_runs_retry_of
    ON inventory_sync_runs(retry_of_run_id);
CREATE INDEX IF NOT EXISTS idx_inventory_sync_items_run
    ON inventory_sync_items(run_id, position);
CREATE INDEX IF NOT EXISTS idx_inventory_sync_events_run
    ON inventory_sync_events(run_id, id);
CREATE INDEX IF NOT EXISTS idx_inventory_sync_events_occurred
    ON inventory_sync_events(occurred_at DESC, id DESC);
"""


def _now() -> str:
    """返回统一带时区的 UTC 时间字符串."""
    return datetime.now(UTC).isoformat()


class InventorySyncStore:
    """保存库存同步意图、逐项结果和不可变运行事件."""

    def __init__(self, database_target: DatabaseTarget) -> None:
        self._database_target = database_target

    @property
    def database_target(self) -> DatabaseTarget:
        """返回与其他领域共享的数据库目标, 供审计装配核对一致性."""
        return self._database_target

    @property
    def database_path(self) -> Path:
        """返回 SQLite 路径, 保持与其他领域存储一致的只读属性."""
        return Path(self._database_target)

    def ensure_schema(self) -> None:
        """在查询或写运行之前初始化同步相关表."""
        with self._connection():
            pass

    def create_schema(self) -> None:
        """只创建同步表结构, 不写默认数据; 供数据迁移先建空目标表."""
        self.ensure_schema()

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        """打开连接并确保同步表存在."""
        with database_connection(self._database_target) as connection:
            connection.executescript(_TABLES)
            if not is_postgres_target(self._database_target):
                self._migrate_sqlite(connection)
            connection.executescript(_INDEXES)
            yield connection

    @staticmethod
    def _migrate_sqlite(connection: sqlite3.Connection) -> None:
        """旧 SQLite 同步运行表补充可空重试谱系字段, 保留全部既有运行与事件."""
        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(inventory_sync_runs)").fetchall()
        }
        if "retry_of_run_id" not in columns:
            connection.execute("ALTER TABLE inventory_sync_runs ADD COLUMN retry_of_run_id TEXT")

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """写操作使用立即事务, 保证运行状态、逐项结果和事件原子提交."""
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            else:
                connection.execute("COMMIT")

    def create_run(
        self,
        *,
        source: str,
        actor: str,
        idempotency_key: str,
    ) -> tuple[InventorySyncRunDetail, bool]:
        """持久化同步意图; 同键同请求返回原运行, 同键不同内容抛出冲突."""
        run_id = str(uuid4())
        now = _now()
        created = True
        try:
            with self._transaction() as connection:
                existing = connection.execute(
                    "SELECT * FROM inventory_sync_runs WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    self._validate_idempotency(existing, source, actor)
                    run_id = str(existing["id"])
                    created = False
                else:
                    connection.execute(
                        """
                        INSERT INTO inventory_sync_runs (
                            id, source, actor, idempotency_key, status, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            source,
                            actor,
                            idempotency_key,
                            InventorySyncRunStatus.PENDING.value,
                            now,
                            now,
                        ),
                    )
                    self._insert_event(
                        connection,
                        run_id,
                        "inventory_sync_requested",
                        actor,
                        now,
                        "库存同步请求已持久化",
                    )
        except sqlite3.IntegrityError:
            # 并发首次请求同时插入时由唯一约束决出胜者; 失败方重新读取并校验语义.
            with self._connection() as connection:
                existing = connection.execute(
                    "SELECT * FROM inventory_sync_runs WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
            if existing is None:
                raise
            self._validate_idempotency(existing, source, actor)
            run_id = str(existing["id"])
            created = False
        return self.get_run(run_id), created

    def create_retry_run(
        self,
        *,
        retry_of_run_id: str,
        actor: str,
        idempotency_key: str,
    ) -> tuple[InventorySyncRunDetail, bool]:
        """为终态失败运行创建新运行; 同键同原运行重放, 跨运行或操作人冲突."""
        run_id = str(uuid4())
        now = _now()
        created = True
        try:
            with self._transaction() as connection:
                original = self._fetch_run_row(connection, retry_of_run_id)
                self._validate_retryable_status(original)
                source = str(original["source"])
                existing = connection.execute(
                    "SELECT * FROM inventory_sync_runs WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    self._validate_retry_idempotency(
                        existing,
                        retry_of_run_id=retry_of_run_id,
                        source=source,
                        actor=actor,
                    )
                    run_id = str(existing["id"])
                    created = False
                else:
                    connection.execute(
                        """
                        INSERT INTO inventory_sync_runs (
                            id, retry_of_run_id, source, actor, idempotency_key,
                            status, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            retry_of_run_id,
                            source,
                            actor,
                            idempotency_key,
                            InventorySyncRunStatus.PENDING.value,
                            now,
                            now,
                        ),
                    )
                    self._insert_event(
                        connection,
                        run_id,
                        "inventory_sync_retry_requested",
                        actor,
                        now,
                        "库存同步受控重试请求已持久化",
                    )
        except sqlite3.IntegrityError:
            # 并发同键重试由唯一约束决出胜者; 失败方重新读取并核对谱系语义.
            with self._connection() as connection:
                original = self._fetch_run_row(connection, retry_of_run_id)
                self._validate_retryable_status(original)
                source = str(original["source"])
                existing = connection.execute(
                    "SELECT * FROM inventory_sync_runs WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
            if existing is None:
                raise
            self._validate_retry_idempotency(
                existing,
                retry_of_run_id=retry_of_run_id,
                source=source,
                actor=actor,
            )
            run_id = str(existing["id"])
            created = False
        return self.get_run(run_id), created

    def mark_running(self, run_id: str) -> None:
        """在调用外部库存源前把已持久化的意图标记为运行中."""
        now = _now()
        with self._transaction() as connection:
            row = self._fetch_run_row(connection, run_id)
            if str(row["status"]) == InventorySyncRunStatus.PENDING.value:
                connection.execute(
                    "UPDATE inventory_sync_runs "
                    "SET status = ?, started_at = ?, updated_at = ? WHERE id = ?",
                    (InventorySyncRunStatus.RUNNING.value, now, now, run_id),
                )

    def create_items(self, run_id: str, items: Sequence[InventorySyncItemResult]) -> None:
        """在规则执行前保存逐项意图, 单条非法数据也保留为明确失败记录."""
        with self._transaction() as connection:
            self._fetch_run_row(connection, run_id)
            for position, item in enumerate(items, start=1):
                connection.execute(
                    """
                    INSERT INTO inventory_sync_items (
                        run_id, position, sku, quantity, status, decision,
                        execution_id, execution_status, message
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        position,
                        item.sku,
                        item.quantity,
                        item.status.value,
                        item.decision,
                        item.execution_id,
                        item.execution_status.value if item.execution_status is not None else None,
                        item.message,
                    ),
                )

    def finish_run(
        self,
        run_id: str,
        *,
        status: InventorySyncRunStatus,
        items: Sequence[InventorySyncItemResult],
        result_message: str,
    ) -> InventorySyncRunDetail:
        """原子写入最终状态、统计、逐项结果和不可变审计事件."""
        now = _now()
        counts = {
            InventorySyncItemStatus.APPLIED: 0,
            InventorySyncItemStatus.UNCHANGED: 0,
            InventorySyncItemStatus.SKIPPED: 0,
            InventorySyncItemStatus.FAILED: 0,
        }
        for item in items:
            if item.status in counts:
                counts[item.status] += 1
        with self._transaction() as connection:
            row = self._fetch_run_row(connection, run_id)
            actor = str(row["actor"])
            connection.execute(
                """
                UPDATE inventory_sync_runs
                SET status = ?, total_items = ?, applied_count = ?, unchanged_count = ?,
                    skipped_count = ?, failed_count = ?, result_message = ?,
                    completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    status.value,
                    len(items),
                    counts[InventorySyncItemStatus.APPLIED],
                    counts[InventorySyncItemStatus.UNCHANGED],
                    counts[InventorySyncItemStatus.SKIPPED],
                    counts[InventorySyncItemStatus.FAILED],
                    result_message,
                    now,
                    now,
                    run_id,
                ),
            )
            for position, item in enumerate(items, start=1):
                connection.execute(
                    """
                    UPDATE inventory_sync_items
                    SET status = ?, decision = ?, execution_id = ?, execution_status = ?,
                        message = ?
                    WHERE run_id = ? AND position = ?
                    """,
                    (
                        item.status.value,
                        item.decision,
                        item.execution_id,
                        item.execution_status.value if item.execution_status is not None else None,
                        item.message,
                        run_id,
                        position,
                    ),
                )
            event_type = {
                InventorySyncRunStatus.COMPLETED: "inventory_sync_completed",
                InventorySyncRunStatus.PARTIAL_FAILED: "inventory_sync_partial_failed",
                InventorySyncRunStatus.FAILED: "inventory_sync_failed",
            }.get(status, "inventory_sync_failed")
            detail = (
                f"{result_message}; 共 {len(items)} 项, "
                f"已应用 {counts[InventorySyncItemStatus.APPLIED]}, "
                f"无需动作 {counts[InventorySyncItemStatus.UNCHANGED]}, "
                f"跳过 {counts[InventorySyncItemStatus.SKIPPED]}, "
                f"失败 {counts[InventorySyncItemStatus.FAILED]}"
            )
            self._insert_event(connection, run_id, event_type, actor, now, detail)
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> InventorySyncRunDetail:
        """读取一次同步运行及其逐项结果."""
        with self._connection() as connection:
            row = self._fetch_run_row(connection, run_id)
            item_rows = connection.execute(
                """
                SELECT sku, quantity, status, decision, execution_id, execution_status, message
                FROM inventory_sync_items
                WHERE run_id = ?
                ORDER BY position, id
                """,
                (run_id,),
            ).fetchall()
        summary = self._build_summary(row)
        items = [self._build_item(item) for item in item_rows]
        return InventorySyncRunDetail(**summary.model_dump(), items=items)

    def list_runs(
        self,
        limit: int,
        offset: int,
        *,
        source: str | None = None,
        status: InventorySyncRunStatus | None = None,
        retry_only: bool | None = None,
    ) -> InventorySyncRunListResponse:
        """按可选来源、状态和重试谱系筛选后, 稳定分页返回同步运行摘要."""
        where_sql, params = self._run_filters(source, status, retry_only)
        with self._connection() as connection:
            count_row = connection.execute(
                # where_sql 只由固定列名条件拼接, 所有外部筛选值均通过参数绑定传入.
                f"SELECT COUNT(*) AS total FROM inventory_sync_runs{where_sql}",  # noqa: S608
                params,
            ).fetchone()
            rows = connection.execute(
                # 同一筛选条件同时用于总数和列表, 避免分页总数与条目口径漂移.
                f"SELECT * FROM inventory_sync_runs{where_sql} "  # noqa: S608
                "ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        total = int(count_row["total"]) if count_row is not None else 0
        return InventorySyncRunListResponse(
            items=[self._build_summary(row) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def _run_filters(
        source: str | None,
        status: InventorySyncRunStatus | None,
        retry_only: bool | None,
    ) -> tuple[str, tuple[str, ...]]:
        """构造参数化运行筛选条件, 供列表和总数查询复用同一口径."""
        clauses: list[str] = []
        params: list[str] = []
        # 来源和状态值只进入占位符参数, 不拼接到 SQL 文本中.
        if source is not None:
            clauses.append("source = ?")
            params.append(source)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        # true 只查重试运行, false 只查非重试运行; 省略时不限制谱系.
        if retry_only is not None:
            clauses.append(
                "retry_of_run_id IS NOT NULL" if retry_only else "retry_of_run_id IS NULL"
            )
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return where_sql, tuple(params)

    @staticmethod
    def _fetch_run_row(connection: sqlite3.Connection, run_id: str) -> sqlite3.Row:
        """读取运行主记录, 不存在时返回明确的 404 领域异常."""
        row = connection.execute(
            "SELECT * FROM inventory_sync_runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            # 不回显调用方传入的路径参数, 避免任意文本进入错误响应.
            raise InventorySyncNotFoundError("库存同步运行不存在")
        return row

    @staticmethod
    def _validate_idempotency(
        row: sqlite3.Row,
        source: str,
        actor: str,
    ) -> None:
        """同键请求必须来源和可信操作人一致, 防止复用外部编号覆盖语义."""
        if (
            row["retry_of_run_id"] is not None
            or str(row["source"]) != source
            or str(row["actor"]) != actor
        ):
            raise InventorySyncIdempotencyConflictError(
                "该幂等键已用于其他库存同步请求、来源或操作人"
            )

    @staticmethod
    def _validate_retryable_status(row: sqlite3.Row) -> None:
        """只允许已收口的失败或部分失败运行触发重试, 防止重复处理进行中任务."""
        if str(row["status"]) not in {
            InventorySyncRunStatus.FAILED.value,
            InventorySyncRunStatus.PARTIAL_FAILED.value,
        }:
            raise InventorySyncNotRetryableError("只有失败或部分失败的库存同步运行可以重试")

    @staticmethod
    def _validate_retry_idempotency(
        row: sqlite3.Row,
        *,
        retry_of_run_id: str,
        source: str,
        actor: str,
    ) -> None:
        """重试幂等键必须绑定同一原运行、继承来源和可信操作人."""
        persisted_retry_of = (
            str(row["retry_of_run_id"]) if row["retry_of_run_id"] is not None else None
        )
        if (
            persisted_retry_of != retry_of_run_id
            or str(row["source"]) != source
            or str(row["actor"]) != actor
        ):
            raise InventorySyncIdempotencyConflictError(
                "该幂等键已用于其他库存同步重试请求或操作人"
            )

    @staticmethod
    def _build_summary(row: sqlite3.Row) -> InventorySyncRunSummary:
        """把数据库运行行还原为强类型摘要."""
        return InventorySyncRunSummary(
            id=str(row["id"]),
            retry_of_run_id=(
                str(row["retry_of_run_id"]) if row["retry_of_run_id"] is not None else None
            ),
            source=str(row["source"]),
            idempotency_key=str(row["idempotency_key"]),
            actor=str(row["actor"]),
            status=InventorySyncRunStatus(str(row["status"])),
            total_items=int(row["total_items"]),
            applied_count=int(row["applied_count"]),
            unchanged_count=int(row["unchanged_count"]),
            skipped_count=int(row["skipped_count"]),
            failed_count=int(row["failed_count"]),
            result_message=(
                str(row["result_message"]) if row["result_message"] is not None else None
            ),
            created_at=datetime.fromisoformat(str(row["created_at"])),
            started_at=(
                datetime.fromisoformat(str(row["started_at"]))
                if row["started_at"] is not None
                else None
            ),
            completed_at=(
                datetime.fromisoformat(str(row["completed_at"]))
                if row["completed_at"] is not None
                else None
            ),
            updated_at=datetime.fromisoformat(str(row["updated_at"])),
        )

    @staticmethod
    def _build_item(row: sqlite3.Row) -> InventorySyncItemResult:
        """把数据库逐项记录还原为结果模型."""
        decision: InventorySyncDecision | None = None
        if row["decision"] is not None:
            decision = cast(InventorySyncDecision, str(row["decision"]))
        execution_status: ExecutionStatus | None = None
        if row["execution_status"] is not None:
            execution_status = ExecutionStatus(str(row["execution_status"]))
        return InventorySyncItemResult(
            sku=str(row["sku"]),
            quantity=int(row["quantity"]) if row["quantity"] is not None else None,
            status=InventorySyncItemStatus(str(row["status"])),
            decision=decision,
            execution_id=(str(row["execution_id"]) if row["execution_id"] is not None else None),
            execution_status=execution_status,
            message=str(row["message"]),
        )

    @staticmethod
    def _insert_event(
        connection: sqlite3.Connection,
        run_id: str,
        event_type: str,
        actor: str,
        occurred_at: str,
        detail: str,
    ) -> None:
        """在当前事务中追加不可变同步事件, 供统一审计只读检索."""
        connection.execute(
            """
            INSERT INTO inventory_sync_events (
                run_id, event_type, actor, occurred_at, detail
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, event_type, actor, occurred_at, detail),
        )
