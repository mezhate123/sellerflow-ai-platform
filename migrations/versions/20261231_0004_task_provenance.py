"""为审核任务保存真实试用、构造样例和测试来源及真实试用批次."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261231_0004"
down_revision: str | None = "20261231_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_SQL = """
ALTER TABLE listing_tasks
    ADD COLUMN data_source TEXT NOT NULL DEFAULT 'legacy_unclassified';
ALTER TABLE listing_tasks
    ALTER COLUMN data_source SET DEFAULT 'constructed_sample';
ALTER TABLE listing_tasks ADD COLUMN trial_cohort TEXT;
ALTER TABLE listing_tasks ADD CONSTRAINT ck_listing_tasks_data_source CHECK (
    data_source IN ('real_trial', 'constructed_sample', 'test', 'legacy_unclassified')
);
ALTER TABLE listing_tasks ADD CONSTRAINT ck_listing_tasks_trial_cohort CHECK (
    (data_source = 'real_trial' AND trial_cohort IS NOT NULL AND length(trim(trial_cohort)) > 0)
    OR (data_source <> 'real_trial' AND trial_cohort IS NULL)
);
"""


def upgrade() -> None:
    """给旧任务填历史未分类, 以后默认构造样例, 真实试用必须带批次."""
    op.execute(_UPGRADE_SQL)


def downgrade() -> None:
    """仅在确认无需保留来源证据时回滚; 删除列会丢失任务来源和批次."""
    op.execute("ALTER TABLE listing_tasks DROP CONSTRAINT ck_listing_tasks_trial_cohort")
    op.execute("ALTER TABLE listing_tasks DROP CONSTRAINT ck_listing_tasks_data_source")
    op.execute("ALTER TABLE listing_tasks DROP COLUMN trial_cohort")
    op.execute("ALTER TABLE listing_tasks DROP COLUMN data_source")
