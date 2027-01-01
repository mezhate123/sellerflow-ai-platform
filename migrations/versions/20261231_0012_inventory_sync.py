"""增加库存同步运行、逐项结果和不可变事件表."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261231_0012"
down_revision: str | None = "20261231_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """创建库存同步三张表及查询索引, 不改写现有库存观察和规则数据."""
    op.create_table(
        "inventory_sync_runs",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("total_items", sa.Integer(), server_default="0", nullable=False),
        sa.Column("applied_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("unchanged_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("skipped_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("result_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("started_at", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'partial_failed', 'failed')",
            name="ck_inventory_sync_run_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "idx_inventory_sync_runs_updated",
        "inventory_sync_runs",
        ["updated_at", "id"],
        unique=False,
    )

    op.create_table(
        "inventory_sync_items",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=True),
        sa.Column("execution_id", sa.Text(), nullable=True),
        sa.Column("execution_status", sa.Text(), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'applied', 'unchanged', 'skipped', 'failed')",
            name="ck_inventory_sync_item_status",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["inventory_sync_runs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "position"),
    )
    op.create_index(
        "idx_inventory_sync_items_run",
        "inventory_sync_items",
        ["run_id", "position"],
        unique=False,
    )

    op.create_table(
        "inventory_sync_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["inventory_sync_runs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_inventory_sync_events_run",
        "inventory_sync_events",
        ["run_id", "id"],
        unique=False,
    )
    op.create_index(
        "idx_inventory_sync_events_occurred",
        "inventory_sync_events",
        ["occurred_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    """按外键依赖倒序移除库存同步表, 其他领域数据保持不变."""
    op.drop_index("idx_inventory_sync_events_occurred", table_name="inventory_sync_events")
    op.drop_index("idx_inventory_sync_events_run", table_name="inventory_sync_events")
    op.drop_table("inventory_sync_events")
    op.drop_index("idx_inventory_sync_items_run", table_name="inventory_sync_items")
    op.drop_table("inventory_sync_items")
    op.drop_index("idx_inventory_sync_runs_updated", table_name="inventory_sync_runs")
    op.drop_table("inventory_sync_runs")
