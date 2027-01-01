"""为审核 SLA 到期提醒与逾期升级增加独立站内通知表."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261231_0011"
down_revision: str | None = "20261231_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """创建幂等通知表与接收人/任务索引, 不改写既有任务和审计事件."""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS review_sla_notifications (
            id BIGSERIAL PRIMARY KEY,
            task_id TEXT NOT NULL,
            recipient_user_id TEXT NOT NULL,
            recipient_name TEXT NOT NULL,
            notification_type TEXT NOT NULL CHECK (
                notification_type IN ('upcoming', 'overdue', 'escalated')
            ),
            due_at TEXT NOT NULL,
            triggered_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            idempotency_key TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            read_at TEXT,
            FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_review_sla_notifications_recipient "
        "ON review_sla_notifications(recipient_user_id, read_at, triggered_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_review_sla_notifications_task "
        "ON review_sla_notifications(task_id, notification_type, due_at)"
    )


def downgrade() -> None:
    """仅移除新增提醒表; 既有任务、版本和业务事件不受影响."""
    op.execute("DROP TABLE IF EXISTS review_sla_notifications")
