"""建立 SellerFlow AI 首个 PostgreSQL 完整业务结构."""

from collections.abc import Sequence

from alembic import op

revision: str = "20261230_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_SQL = """
CREATE TABLE IF NOT EXISTS listing_tasks (
    id TEXT PRIMARY KEY,
    sku TEXT NOT NULL,
    product_name TEXT NOT NULL,
    target_marketplace TEXT NOT NULL,
    source_text TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('needs_review', 'approved', 'returned')),
    generator_model TEXT NOT NULL,
    current_version INTEGER NOT NULL,
    approved_version INTEGER,
    reviewer_name TEXT,
    reviewed_at TEXT,
    review_comment TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS listing_task_versions (
    task_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    facts_json TEXT NOT NULL,
    draft_json TEXT NOT NULL,
    review_json TEXT NOT NULL,
    author_type TEXT NOT NULL CHECK (author_type IN ('ai', 'human')),
    author_name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, version),
    FOREIGN KEY (task_id) REFERENCES listing_tasks(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS listing_task_events (
    id BIGSERIAL PRIMARY KEY,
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
CREATE INDEX IF NOT EXISTS idx_listing_tasks_status_updated
    ON listing_tasks(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_listing_task_events_task ON listing_task_events(task_id, id);
CREATE INDEX IF NOT EXISTS idx_listing_task_events_occurred
    ON listing_task_events(occurred_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS platform_executions (
    id TEXT PRIMARY KEY,
    listing_task_id TEXT NOT NULL,
    listing_version INTEGER NOT NULL,
    sku TEXT NOT NULL,
    platform TEXT NOT NULL,
    external_id TEXT,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    last_error TEXT,
    inventory_quantity INTEGER,
    paused_by_inventory INTEGER NOT NULL DEFAULT 0,
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS execution_actions (
    id TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (execution_id) REFERENCES platform_executions(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS execution_events (
    id BIGSERIAL PRIMARY KEY,
    execution_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    detail TEXT,
    FOREIGN KEY (execution_id) REFERENCES platform_executions(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS inventory_observations (
    id BIGSERIAL PRIMARY KEY,
    execution_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (execution_id) REFERENCES platform_executions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_platform_executions_updated ON platform_executions(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_execution_actions_execution
    ON execution_actions(execution_id, created_at);
CREATE INDEX IF NOT EXISTS idx_execution_events_execution ON execution_events(execution_id, id);
CREATE INDEX IF NOT EXISTS idx_execution_events_occurred
    ON execution_events(occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_inventory_observations_created
    ON inventory_observations(created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS inventory_rule_versions (
    rule_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    threshold INTEGER NOT NULL CHECK (threshold >= 0),
    actor TEXT NOT NULL,
    reason TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (rule_key, version)
);
CREATE INDEX IF NOT EXISTS idx_inventory_rule_versions_created
    ON inventory_rule_versions(rule_key, version DESC);

CREATE TABLE IF NOT EXISTS auth_users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'reviewer', 'operator', 'auditor')),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    csrf_token TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    FOREIGN KEY (user_id) REFERENCES auth_users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id, expires_at DESC);
CREATE TABLE IF NOT EXISTS auth_events (
    id BIGSERIAL PRIMARY KEY,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    target_user_id TEXT,
    target_username TEXT NOT NULL,
    target_display_name TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_events_occurred ON auth_events(occurred_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS auth_login_attempts (
    attempt_key TEXT PRIMARY KEY,
    failure_count INTEGER NOT NULL,
    first_failed_at TEXT NOT NULL,
    locked_until TEXT
);
"""


def upgrade() -> None:
    """创建首个完整结构; IF NOT EXISTS 让已接入的现有库可以安全登记为基线."""
    op.execute(_UPGRADE_SQL)


def downgrade() -> None:
    """仅在确认备份后回滚完整结构, 依次删除所有业务表."""
    for table in (
        "auth_login_attempts",
        "auth_events",
        "auth_sessions",
        "auth_users",
        "inventory_rule_versions",
        "inventory_observations",
        "execution_events",
        "execution_actions",
        "platform_executions",
        "listing_task_events",
        "listing_task_versions",
        "listing_tasks",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
