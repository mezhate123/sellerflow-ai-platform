"""为审核任务增加可空负责人字段和分配留痕事件."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261231_0006"
down_revision: str | None = "20261231_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """旧任务无需回填, 负责人默认空; 事件允许 assigned/unassigned."""
    for column in (
        "assigned_reviewer_id",
        "assigned_reviewer_name",
        "assigned_at",
        "assigned_by",
    ):
        op.execute(f"ALTER TABLE listing_tasks ADD COLUMN {column} TEXT")
    op.execute(
        "ALTER TABLE listing_task_events DROP CONSTRAINT listing_task_events_event_type_check"
    )
    op.execute(
        "ALTER TABLE listing_task_events ADD CONSTRAINT listing_task_events_event_type_check "
        "CHECK (event_type IN ('created','draft_edited','approved','returned','reopened',"
        "'assigned','unassigned'))"
    )


def downgrade() -> None:
    """开发期回滚会删除负责人状态; 测试数据可重建, 不在迁移中保留分配历史."""
    op.execute(
        "ALTER TABLE listing_task_events DROP CONSTRAINT listing_task_events_event_type_check"
    )
    op.execute(
        "ALTER TABLE listing_task_events ADD CONSTRAINT listing_task_events_event_type_check "
        "CHECK (event_type IN ('created','draft_edited','approved','returned','reopened'))"
    )
    for column in (
        "assigned_by",
        "assigned_at",
        "assigned_reviewer_name",
        "assigned_reviewer_id",
    ):
        op.execute(f"ALTER TABLE listing_tasks DROP COLUMN {column}")
