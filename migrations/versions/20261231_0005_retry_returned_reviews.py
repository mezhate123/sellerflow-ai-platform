"""允许审核任务记录重新打开修订事件, 保持退回历史并形成可重审闭环."""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "20261231_0005"
down_revision: str | None = "20261231_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """把 PostgreSQL 事件类型约束扩展为包含 reopened."""
    op.execute(
        "ALTER TABLE listing_task_events DROP CONSTRAINT listing_task_events_event_type_check"
    )
    op.execute(
        "ALTER TABLE listing_task_events ADD CONSTRAINT listing_task_events_event_type_check "
        "CHECK (event_type IN ('created', 'draft_edited', 'approved', 'returned', 'reopened'))"
    )


def downgrade() -> None:
    """存在重新打开事件时拒绝降级, 避免旧代码无法解释或丢失审计历史."""
    connection = op.get_bind()
    reopened = int(
        connection.execute(
            text("SELECT COUNT(*) FROM listing_task_events WHERE event_type = 'reopened'")
        ).scalar_one()
    )
    if reopened > 0:
        raise RuntimeError("已有重新打开事件, 请先保留或迁移审计记录后再降级")
    op.execute(
        "ALTER TABLE listing_task_events DROP CONSTRAINT listing_task_events_event_type_check"
    )
    op.execute(
        "ALTER TABLE listing_task_events ADD CONSTRAINT listing_task_events_event_type_check "
        "CHECK (event_type IN ('created', 'draft_edited', 'approved', 'returned'))"
    )
