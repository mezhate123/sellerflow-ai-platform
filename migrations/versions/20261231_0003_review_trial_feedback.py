"""保存审核规则准确性反馈和疑似漏报, 为真实试用提供可追溯样本."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261231_0003"
down_revision: str | None = "20261231_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_SQL = """
CREATE TABLE IF NOT EXISTS listing_issue_accuracy_feedback (
    id BIGSERIAL PRIMARY KEY,
    task_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    issue_id TEXT NOT NULL,
    classification TEXT NOT NULL CHECK (classification IN ('confirmed', 'false_positive')),
    note TEXT NOT NULL,
    actor TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_listing_issue_feedback_task
    ON listing_issue_accuracy_feedback(task_id, version, id DESC);

CREATE TABLE IF NOT EXISTS listing_missed_issue_reports (
    id BIGSERIAL PRIMARY KEY,
    task_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('missing_field', 'risk_claim', 'other')),
    section TEXT NOT NULL CHECK (
        section IN (
            'source', 'facts', 'title', 'key_points', 'description',
            'search_terms', 'attributes', 'other'
        )
    ),
    excerpt TEXT,
    note TEXT NOT NULL,
    actor TEXT NOT NULL,
    reported_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_listing_missed_reports_task
    ON listing_missed_issue_reports(task_id, id DESC);
"""


def upgrade() -> None:
    """新增只追加的试用反馈表, 不改变已有任务、版本或审核事件."""
    op.execute(_UPGRADE_SQL)


def downgrade() -> None:
    """仅在确认不再需要试用反馈证据时删除本版本新增的两张表."""
    op.execute("DROP TABLE IF EXISTS listing_missed_issue_reports")
    op.execute("DROP TABLE IF EXISTS listing_issue_accuracy_feedback")
