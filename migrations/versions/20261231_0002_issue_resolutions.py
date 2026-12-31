"""增加审核问题处理结论表, 保留版本和可信操作人."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261231_0002"
down_revision: str | None = "20261230_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """创建问题处理表, 同一版本同一问题只保留最新明确结论."""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS listing_task_issue_resolutions (
            task_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            issue_id TEXT NOT NULL,
            decision TEXT NOT NULL CHECK (decision IN ('accepted_risk', 'not_applicable')),
            reason TEXT NOT NULL,
            actor TEXT NOT NULL,
            resolved_at TEXT NOT NULL,
            PRIMARY KEY (task_id, version, issue_id),
            FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
        )
        """
    )


def downgrade() -> None:
    """回滚问题处理表; 执行前必须确认已备份."""
    op.execute("DROP TABLE IF EXISTS listing_task_issue_resolutions")
