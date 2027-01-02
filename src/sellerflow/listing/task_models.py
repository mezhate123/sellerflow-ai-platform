"""审核任务、人工修改请求、审核动作和操作记录的对外数据模型."""

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sellerflow.listing.models import (
    IssueResolution,
    ListingDataSource,
    ListingDraft,
    ListingFact,
    ListingSourceRequest,
    ProductSource,
    ReviewReport,
    TargetMarketplace,
)
from sellerflow.listing.rule_feedback_models import RuleFeedbackDispositionRecord


class BatchListingCreateRequest(BaseModel):
    """一次导入 1 至 50 个商品资料, 同批 SKU 不允许重复."""

    model_config = ConfigDict(extra="forbid")

    items: list[ListingSourceRequest] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_unique_skus(self) -> Self:
        """同批重复 SKU 会让运营难以区分任务, 在调用模型前整体拒绝."""
        skus = [item.sku.casefold() for item in self.items]
        if len(skus) != len(set(skus)):
            raise ValueError("批量导入中不能包含重复 SKU")
        return self


class BatchListingCreateResult(BaseModel):
    """批量导入中一个商品的处理结果, 成功与失败可以同时存在."""

    index: int
    sku: str
    status: Literal["created", "failed"]
    task_id: str | None = None
    error: str | None = None


class BatchListingCreateResponse(BaseModel):
    """按输入顺序返回每条结果和成功/失败数量, 不因单条失败回滚已完成任务."""

    total: int
    created_count: int
    failed_count: int
    results: list[BatchListingCreateResult]


class ListingTaskStatus(StrEnum):
    """审核任务在内部工作流中的三种状态."""

    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    RETURNED = "returned"


class ListingTaskPriority(StrEnum):
    """审核任务计划优先级, 数字顺序只用于统一排序和显示."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


TaskSort = Literal[
    "updated_desc", "updated_asc", "risk_desc", "missing_desc", "due_asc", "priority_desc"
]
TaskAssignmentFilter = Literal["any", "mine", "unassigned"]


class ReviewAction(StrEnum):
    """运营可以提交的审核结论."""

    APPROVE = "approve"
    RETURN = "return"


class ReviewEventType(StrEnum):
    """写入操作记录表的审核任务事件."""

    CREATED = "created"
    DRAFT_EDITED = "draft_edited"
    APPROVED = "approved"
    RETURNED = "returned"
    # 退回任务重新进入可编辑状态时记录, 不覆盖原退回意见.
    REOPENED = "reopened"
    ASSIGNED = "assigned"
    UNASSIGNED = "unassigned"
    # 优先级或截止时间变化不产生新草稿版本, 但必须单独保留旧值与新值.
    PLAN_UPDATED = "plan_updated"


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


class ReopenRevisionRequest(BaseModel):
    """重新打开退回任务时提交的原因, 用于区分主动重审和无意重复操作."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=2, max_length=2000)


class RestoreVersionRequest(BaseModel):
    """从历史版本生成新草稿时提交的原因; 来源版本由路径参数确定."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=2, max_length=2000)


class TaskAssignmentRequest(BaseModel):
    """认领、分配或取消任务负责人; 空负责人表示取消当前分配."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    assignee_user_id: str | None = Field(default=None, max_length=100)
    reason: str = Field(default="", max_length=500)


class BatchTaskAssignmentRequest(BaseModel):
    """一次调整 1 至 50 个不重复任务的负责人; 空负责人表示批量取消分配."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_ids: list[str] = Field(min_length=1, max_length=50)
    assignee_user_id: str | None = Field(default=None, min_length=1, max_length=100)
    reason: str = Field(default="", max_length=500)

    @field_validator("task_ids")
    @classmethod
    def validate_unique_task_ids(cls, value: list[str]) -> list[str]:
        """拒绝空白或重复任务编号, 防止同一任务在批次中被重复计费和留痕."""
        normalized = [item.strip() for item in value]
        if any(not item for item in normalized):
            raise ValueError("任务编号不能为空")
        if len(set(normalized)) != len(normalized):
            raise ValueError("批量分配不能包含重复任务")
        return normalized


class BatchReopenRequest(BaseModel):
    """一次重新打开 1 至 50 个不重复的已退回审核任务."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_ids: list[str] = Field(min_length=1, max_length=50)
    reason: str = Field(min_length=2, max_length=2000)

    @field_validator("task_ids")
    @classmethod
    def validate_unique_task_ids(cls, value: list[str]) -> list[str]:
        """拒绝空白或重复任务编号, 防止同一任务在批次中被重复重开和留痕."""
        normalized = [item.strip() for item in value]
        if any(not item for item in normalized):
            raise ValueError("任务编号不能为空")
        if len(set(normalized)) != len(normalized):
            raise ValueError("批量重开不能包含重复任务")
        return normalized


class TaskPlanUpdateRequest(BaseModel):
    """调整待审核或已退回任务的优先级与截止时间; 显式提交空 due_at 表示取消截止."""

    model_config = ConfigDict(extra="forbid")

    priority: ListingTaskPriority | None = None
    due_at: datetime | None = None

    @field_validator("due_at")
    @classmethod
    def validate_due_timezone(cls, value: datetime | None) -> datetime | None:
        """截止时间必须携带时区, 防止无时区输入被服务器或浏览器各自猜测."""
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("截止时间必须包含时区")
        return value

    @model_validator(mode="after")
    def validate_requested_changes(self) -> Self:
        """拒绝空请求或显式空优先级; 截止时间则允许显式 null 用于取消."""
        fields = self.model_fields_set
        if "priority" in fields and self.priority is None:
            raise ValueError("优先级不能为空")
        if not fields.intersection({"priority", "due_at"}):
            raise ValueError("至少需要调整优先级或截止时间")
        return self


class TaskRevisionRequest(BaseModel):
    """从已批准定稿发起新修订任务的原因和可选新 SKU."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=2, max_length=1000)
    new_sku: str | None = Field(default=None, min_length=1, max_length=100)


class TaskSourceRevisionRequest(BaseModel):
    """用修正或补充后的商品资料从现有任务派生新任务时提交的请求."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=2, max_length=1000)
    # 商品名称和原文必须显式提交, 后端会与来源任务比较, 拒绝原样复制的请求.
    product_name: str = Field(min_length=1, max_length=500)
    source_text: str = Field(min_length=1, max_length=20_000)
    # 可选更换 SKU; 不提交时沿用来源任务 SKU, 其余来源属性一律由服务端继承.
    new_sku: str | None = Field(default=None, min_length=1, max_length=100)


class TaskCommentCreateRequest(BaseModel):
    """新增跟进备注; 正文中的 @username 由服务端解析为启用账号."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    body: str = Field(min_length=2, max_length=2000)


class TaskCommentResolveRequest(BaseModel):
    """标记跟进备注已解决时可选填写处理结论."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    note: str = Field(default="", max_length=1000)


class TaskCommentMention(BaseModel):
    """被 @ 的启用账号快照, 不保存密码或邮箱."""

    user_id: str
    username: str
    display_name: str


class TaskCommentRecord(BaseModel):
    """任务协作区的一条追加式跟进备注及其解决状态."""

    id: int
    task_id: str
    version: int
    author_id: str
    author_name: str
    body: str
    mentions: list[TaskCommentMention] = Field(default_factory=list[TaskCommentMention])
    created_at: datetime
    resolved_at: datetime | None = None
    resolved_by_id: str | None = None
    resolved_by_name: str | None = None
    resolution_note: str | None = None


class PersonalWorkTask(BaseModel):
    """个人工作台中的一条分配任务摘要."""

    task_id: str
    sku: str
    product_name: str
    status: ListingTaskStatus
    priority: ListingTaskPriority
    due_at: datetime | None
    is_overdue: bool
    current_version: int
    updated_at: datetime


class PersonalWorkMention(BaseModel):
    """@ 当前用户且尚未解决的跟进线索."""

    task_id: str
    sku: str
    product_name: str
    comment_id: int
    author_name: str
    body: str
    version: int
    created_at: datetime


class PersonalWorkSummary(BaseModel):
    """登录用户进入系统后需要优先处理的个人事项."""

    assigned_tasks: list[PersonalWorkTask] = Field(default_factory=list[PersonalWorkTask])
    unresolved_mentions: list[PersonalWorkMention] = Field(
        default_factory=list[PersonalWorkMention]
    )
    unassigned_pending_tasks: int
    overdue_tasks: int
    urgent_tasks: int


class IssueResolutionRequest(BaseModel):
    """审核人处理当前版本一条问题; 操作人由认证会话覆盖, 请求不能伪造."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["accepted_risk", "not_applicable"]
    reason: str = Field(min_length=2, max_length=1000)


class IssueAccuracyFeedbackRequest(BaseModel):
    """审核人判断当前版本某条检查问题是否准确; 该反馈不直接解除审批门禁."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    issue_id: str = Field(min_length=1, max_length=500)
    classification: Literal["confirmed", "false_positive"]
    # 自由文本用于解释具体语境, 后续规则调整必须回看这条真实依据而不是只看计数.
    note: str = Field(min_length=2, max_length=1000)


class IssueAccuracyFeedbackRecord(BaseModel):
    """一条不可覆盖的规则准确性反馈, 保留判断人、版本和时间."""

    id: int
    issue_id: str
    version: int
    classification: Literal["confirmed", "false_positive"]
    note: str
    actor: str
    recorded_at: datetime
    # 管理员可能稍后在反馈队列处置; 未处置时保持空值, 不把提交等同于采纳.
    latest_disposition: RuleFeedbackDispositionRecord | None = None


class MissedIssueReportRequest(BaseModel):
    """审核人补充当前规则没有报告的疑似漏报, 供后续基于样本改进规则."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    category: Literal["missing_field", "risk_claim", "other"]
    section: Literal[
        "source",
        "facts",
        "title",
        "key_points",
        "description",
        "search_terms",
        "attributes",
        "other",
    ]
    # 缺失字段或结构性问题可能没有可引用文本; 风险文案漏报应尽量填写原文片段.
    excerpt: str = Field(default="", max_length=1000)
    note: str = Field(min_length=2, max_length=1000)


class MissedIssueReportRecord(BaseModel):
    """审核人提交的一条疑似漏报记录, 与任务版本一起长期保留."""

    id: int
    version: int
    category: Literal["missing_field", "risk_claim", "other"]
    section: Literal[
        "source",
        "facts",
        "title",
        "key_points",
        "description",
        "search_terms",
        "attributes",
        "other",
    ]
    excerpt: str | None = None
    note: str
    actor: str
    reported_at: datetime
    # 漏报线索同样只展示最新处置, 完整处置历史由追加表和统一审计保留.
    latest_disposition: RuleFeedbackDispositionRecord | None = None


class ReviewAuditEvent(BaseModel):
    """按时间顺序记录的一次任务操作."""

    id: int
    event_type: ReviewEventType
    actor: str
    version: int
    occurred_at: datetime
    comment: str | None = None
    changed_fields: list[str] = Field(default_factory=list[str])
    # 人工保存若由历史版本恢复而来, 记录来源版本供时间线和审计解释.
    restored_from_version: int | None = None
    assignee_user_id: str | None = None
    assignee_name: str | None = None
    old_priority: ListingTaskPriority | None = None
    new_priority: ListingTaskPriority | None = None
    old_due_at: datetime | None = None
    new_due_at: datetime | None = None
    revision_of_task_id: str | None = None
    revision_of_version: int | None = None
    # 区分“已批准定稿复制修订”和“商品资料更新派生”, 旧事件没有该字段时为空.
    revision_kind: Literal["approved_final", "source_update"] | None = None


class ListingVersionSummary(BaseModel):
    """修订时间线中的一个不可变草稿版本及其关联审核事件."""

    version: int
    author_type: Literal["ai", "human"]
    author_name: str
    created_at: datetime
    events: list[ReviewAuditEvent] = Field(default_factory=list[ReviewAuditEvent])


class ListingVersionHistoryResponse(BaseModel):
    """一个审核任务的全部版本时间线."""

    task_id: str
    current_version: int
    approved_version: int | None
    versions: list[ListingVersionSummary]


class ListingVersionDetail(BaseModel):
    """读取指定历史版本所需的完整草稿、事实和检查结果."""

    task_id: str
    version: int
    author_type: Literal["ai", "human"]
    author_name: str
    created_at: datetime
    facts: list[ListingFact]
    draft: ListingDraft
    review: ReviewReport


class ListingTaskSummary(BaseModel):
    """审核任务列表中的一行摘要信息."""

    id: str
    sku: str
    product_name: str
    target_marketplace: TargetMarketplace
    data_source: ListingDataSource
    trial_cohort: str | None = None
    assigned_reviewer_id: str | None = None
    assigned_reviewer_name: str | None = None
    assigned_at: datetime | None = None
    status: ListingTaskStatus
    priority: ListingTaskPriority
    due_at: datetime | None
    # 由服务端当前 UTC 时间计算; 已批准任务结束 SLA, 不因历史截止时间继续标记逾期.
    is_overdue: bool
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
    data_source: ListingDataSource
    trial_cohort: str | None = None
    assigned_reviewer_id: str | None = None
    assigned_reviewer_name: str | None = None
    assigned_at: datetime | None = None
    assigned_by: str | None = None
    status: ListingTaskStatus
    priority: ListingTaskPriority
    due_at: datetime | None
    is_overdue: bool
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
    # 新接口返回全部当前问题反馈; 旧任务没有反馈时自然为空列表.
    issue_accuracy_feedback: list[IssueAccuracyFeedbackRecord] = Field(
        default_factory=list[IssueAccuracyFeedbackRecord]
    )
    missed_issue_reports: list[MissedIssueReportRecord] = Field(
        default_factory=list[MissedIssueReportRecord]
    )
    comments: list[TaskCommentRecord] = Field(default_factory=list[TaskCommentRecord])


class BatchTaskAssignmentResponse(BaseModel):
    """返回整批成功后的变更数量和按请求顺序排列的最新任务详情."""

    updated_count: int = Field(ge=0)
    items: list[ListingTaskDetail]


class BatchReopenResponse(BaseModel):
    """返回整批重开成功后的数量和按请求顺序排列的最新任务详情."""

    updated_count: int = Field(ge=0)
    items: list[ListingTaskDetail]


class ListingTaskListResponse(BaseModel):
    """分页后的审核任务列表."""

    items: list[ListingTaskSummary]
    total: int
    limit: int
    offset: int
