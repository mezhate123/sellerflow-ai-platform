"""规则反馈处置队列的数据模型.

运营提交的误报、有效问题和漏报是规则改进线索, 管理员处置后才有明确去向.
处置只表达是否纳入后续规则评估, 不会自动改写规则或放宽任何审批门禁.
"""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from sellerflow.listing.models import ListingDataSource


class RuleFeedbackKind(StrEnum):
    """反馈线索的两种来源, 对应已有两张追加式反馈表."""

    ISSUE_ACCURACY = "issue_accuracy"
    MISSED_ISSUE = "missed_issue"


class RuleFeedbackDecision(StrEnum):
    """管理员对反馈是否进入规则评估的处置结论."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"


class RuleFeedbackDispositionRequest(BaseModel):
    """管理员提交处置结论和理由; 请求不接受客户端伪造操作人."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: RuleFeedbackDecision
    # 理由用于后续复盘为什么采纳或忽略线索, 不能只留下一个状态值.
    note: str = Field(min_length=2, max_length=1000)


class RuleFeedbackDispositionRecord(BaseModel):
    """一条不可覆盖的反馈处置记录, 保留管理员、时间、结论和理由."""

    id: int
    feedback_kind: RuleFeedbackKind
    feedback_id: int
    task_version: int
    decision: RuleFeedbackDecision
    note: str
    actor: str
    recorded_at: datetime


class RuleFeedbackItem(BaseModel):
    """跨任务反馈队列中的一条统一线索及其最新处置结果."""

    feedback_kind: RuleFeedbackKind
    feedback_id: int
    task_id: str
    sku: str
    product_name: str
    data_source: ListingDataSource
    trial_cohort: str | None = None
    version: int
    submitted_by: str
    submitted_at: datetime
    # 问题准确性反馈使用问题编号、分类和有效/误报判断.
    issue_id: str | None = None
    classification: Literal["confirmed", "false_positive"] | None = None
    # 漏报线索使用类别、所在位置和可选的原文片段.
    category: Literal["missing_field", "risk_claim", "other"] | None = None
    section: str | None = None
    excerpt: str | None = None
    note: str
    latest_disposition: RuleFeedbackDispositionRecord | None = None


class RuleFeedbackListResponse(BaseModel):
    """按处置状态过滤后的反馈队列分页, 同时给出全局待处置/已处置计数."""

    items: list[RuleFeedbackItem] = Field(default_factory=list[RuleFeedbackItem])
    total: int
    open_count: int
    triaged_count: int
    limit: int
    offset: int
