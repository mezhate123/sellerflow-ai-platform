"""审核任务、人工修改请求、审核动作和操作记录的对外数据模型."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sellerflow.listing.models import (
    IssueResolution,
    ListingDraft,
    ListingFact,
    ProductSource,
    ReviewReport,
    TargetMarketplace,
)


class ListingTaskStatus(StrEnum):
    """审核任务在内部工作流中的三种状态."""

    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    RETURNED = "returned"


class ReviewAction(StrEnum):
    """运营可以提交的审核结论."""

    APPROVE = "approve"
    RETURN = "return"


class ReviewEventType(StrEnum):
    """写入操作记录表的四类审核任务事件."""

    CREATED = "created"
    DRAFT_EDITED = "draft_edited"
    APPROVED = "approved"
    RETURNED = "returned"


class DraftEditRequest(BaseModel):
    """运营保存人工修改稿时提交的请求."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    editor_name: str = Field(min_length=1, max_length=100)
    # 只允许修改草稿内容, 商品事实和原文由系统保留, 人工请求不能改写依据.
    draft: ListingDraft


class ReviewDecisionRequest(BaseModel):
    """运营提交通过或退回结论时发送的请求."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: ReviewAction
    reviewer_name: str = Field(min_length=1, max_length=100)
    comment: str = Field(default="", max_length=2_000)

    @model_validator(mode="after")
    def validate_return_comment(self) -> Self:
        """退回修改必须说明原因, 通过时允许不填写意见."""
        if self.action is ReviewAction.RETURN and not self.comment:
            raise ValueError("退回修改时必须填写原因")
        return self


class IssueResolutionRequest(BaseModel):
    """审核人处理当前版本一条问题; 操作人由认证会话覆盖, 请求不能伪造."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["accepted_risk", "not_applicable"]
    reason: str = Field(min_length=2, max_length=1000)


class ReviewAuditEvent(BaseModel):
    """按时间顺序记录的一次任务操作."""

    id: int
    event_type: ReviewEventType
    actor: str
    version: int
    occurred_at: datetime
    comment: str | None = None
    changed_fields: list[str] = Field(default_factory=list[str])


class ListingTaskSummary(BaseModel):
    """审核任务列表中的一行摘要信息."""

    id: str
    sku: str
    product_name: str
    target_marketplace: TargetMarketplace
    status: ListingTaskStatus
    generator_model: str
    current_version: int
    missing_fields: list[str]
    risk_finding_count: int
    reviewer_name: str | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ListingTaskDetail(BaseModel):
    """审核任务详情, 同时保留人工当前稿和 AI 原始生成结果."""

    id: str
    sku: str
    product_name: str
    target_marketplace: TargetMarketplace
    status: ListingTaskStatus
    generator_model: str
    current_version: int
    approved_version: int | None
    source: ProductSource
    facts: list[ListingFact]
    draft: ListingDraft
    review: ReviewReport
    original_draft: ListingDraft
    original_review: ReviewReport
    reviewer_name: str | None
    reviewed_at: datetime | None
    review_comment: str | None
    created_at: datetime
    updated_at: datetime
    history: list[ReviewAuditEvent]
    issue_resolutions: list[IssueResolution] = Field(default_factory=list[IssueResolution])


class ListingTaskListResponse(BaseModel):
    """分页后的审核任务列表."""

    items: list[ListingTaskSummary]
    total: int
    limit: int
    offset: int
