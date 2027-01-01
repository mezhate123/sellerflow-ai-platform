"""为库存同步运行增加失败重试谱系字段、外键和索引."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261231_0013"
down_revision: str | None = "20261231_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """增加可空原运行引用, 保留既有运行、逐项结果和不可变事件."""
    op.add_column(
        "inventory_sync_runs",
        sa.Column("retry_of_run_id", sa.Text(), nullable=True),
    )
    op.create_foreign_key(
        "fk_inventory_sync_runs_retry_of",
        "inventory_sync_runs",
        "inventory_sync_runs",
        ["retry_of_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_inventory_sync_runs_retry_of",
        "inventory_sync_runs",
        ["retry_of_run_id"],
        unique=False,
    )


def downgrade() -> None:
    """移除重试谱系索引、外键和字段, 不修改同步运行或逐项结果."""
    op.drop_index("idx_inventory_sync_runs_retry_of", table_name="inventory_sync_runs")
    op.drop_constraint(
        "fk_inventory_sync_runs_retry_of",
        "inventory_sync_runs",
        type_="foreignkey",
    )
    op.drop_column("inventory_sync_runs", "retry_of_run_id")
