"""为审核任务增加优先级、截止时间和计划变更事件."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261231_0008"
down_revision: str | None = "20261231_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """旧任务统一取普通优先级且无截止时间; 测试期无需回填或历史改写."""
    op.execute("ALTER TABLE listing_tasks ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal'")
    op.execute(
        "ALTER TABLE listing_tasks ADD CONSTRAINT ck_listing_tasks_priority "
        "CHECK (priority IN ('low','normal','high','urgent'))"
    )
    op.execute("ALTER TABLE listing_tasks ADD COLUMN due_at TEXT")
    op.execute(
        "ALTER TABLE listing_task_events DROP CONSTRAINT listing_task_events_event_type_check"
    )
    op.execute(
        "ALTER TABLE listing_task_events ADD CONSTRAINT listing_task_events_event_type_check "
        "CHECK (event_type IN ('created','draft_edited','approved','returned','reopened',"
        "'assigned','unassigned','plan_updated'))"
    )


def downgrade() -> None:
    """开发期测试数据按约定直接回滚计划字段; 已有 plan_updated 事件时由约束拒绝."""
    op.execute(
        "ALTER TABLE listing_task_events DROP CONSTRAINT listing_task_events_event_type_check"
    )
    op.execute(
        "ALTER TABLE listing_task_events ADD CONSTRAINT listing_task_events_event_type_check "
        "CHECK (event_type IN ('created','draft_edited','approved','returned','reopened',"
        "'assigned','unassigned'))"
    )
    op.execute("ALTER TABLE listing_tasks DROP COLUMN due_at")
    op.execute("ALTER TABLE listing_tasks DROP CONSTRAINT ck_listing_tasks_priority")
    op.execute("ALTER TABLE listing_tasks DROP COLUMN priority")
