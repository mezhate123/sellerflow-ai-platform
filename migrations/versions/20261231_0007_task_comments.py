"""为审核任务增加跟进备注、@ 提及和解决状态."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261231_0007"
down_revision: str | None = "20261231_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """新增独立协作表, 不改写已有任务表."""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS listing_task_comments (
            id BIGSERIAL PRIMARY KEY,
            task_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            author_id TEXT NOT NULL,
            author_name TEXT NOT NULL,
            body TEXT NOT NULL,
            mentions_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            resolved_at TEXT,
            resolved_by_id TEXT,
            resolved_by_name TEXT,
            resolution_note TEXT,
            FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_listing_task_comments_task "
        "ON listing_task_comments(task_id, id)"
    )


def downgrade() -> None:
    """开发期回滚删除协作表, 测试数据可重建."""
    op.execute("DROP TABLE IF EXISTS listing_task_comments")
