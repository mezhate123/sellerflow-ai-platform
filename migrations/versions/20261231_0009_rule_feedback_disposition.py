"""增加规则反馈处置记录表.

原始误报、有效问题和漏报继续保存在各自追加表中; 本表只记录管理员对它们的
后续决定, 因而无需回填或改写已有测试数据.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261231_0009"
down_revision: str | None = "20261231_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """创建只追加的反馈处置表及按线索查询的索引."""
    op.create_table(
        "listing_rule_feedback_dispositions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("feedback_kind", sa.Text(), nullable=False),
        sa.Column("feedback_id", sa.Integer(), nullable=False),
        sa.Column("task_version", sa.Integer(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("recorded_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "feedback_kind IN ('issue_accuracy', 'missed_issue')",
            name="ck_listing_rule_feedback_kind",
        ),
        sa.CheckConstraint(
            "decision IN ('accepted', 'rejected')",
            name="ck_listing_rule_feedback_decision",
        ),
        sa.ForeignKeyConstraint(["task_id"], ["listing_tasks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_listing_rule_feedback_disposition_item",
        "listing_rule_feedback_dispositions",
        ["task_id", "feedback_kind", "feedback_id", "id"],
        unique=False,
    )


def downgrade() -> None:
    """只移除处置记录, 原始反馈表及任务历史保持不变."""
    op.drop_index(
        "idx_listing_rule_feedback_disposition_item",
        table_name="listing_rule_feedback_dispositions",
    )
    op.drop_table("listing_rule_feedback_dispositions")
