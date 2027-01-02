"""平台执行命令、状态、动作、审计事件、季节计划和接口响应模型."""

import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ExecutionPlatform = Literal["sandbox", "shopify"]


class ExecutionStatus(StrEnum):
    """平台商品执行生命周期状态."""

    SUBMITTING = "submitting"
    ACTIVE = "active"
    PAUSING = "pausing"
    PAUSED = "paused"
    RESUMING = "resuming"
    RECONCILING = "reconciling"
    FAILED = "failed"


class ExecutionActionType(StrEnum):
    """一次平台命令的意图类型."""

    SUBMIT = "submit_listing"
    PAUSE = "pause_listing"
    RESUME = "resume_listing"
    RECONCILE = "reconcile"


class ExecutionActionStatus(StrEnum):
    """单次平台命令的最终或处理中状态."""

    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNKNOWN = "unknown"


class ExecutionPreflightIssueCode(StrEnum):
    """发布前确定性预检的稳定阻断问题代码."""

    LISTING_TASK_NOT_FOUND = "listing_task_not_found"
    LISTING_TASK_NOT_APPROVED = "listing_task_not_approved"
    APPROVED_VERSION_NOT_CURRENT = "approved_version_not_current"
    EFFECTIVE_EXECUTION_EXISTS = "effective_execution_exists"
    PLATFORM_UNAVAILABLE = "platform_unavailable"
    APPROVED_PAYLOAD_INVALID = "approved_payload_invalid"


class SeasonalSchedulePhase(StrEnum):
    """服务端当前 UTC 时间相对季节计划窗口所处阶段."""

    BEFORE_START = "before_start"
    IN_PAUSE = "in_pause"
    AFTER_END = "after_end"


class SeasonalScheduleDecision(StrEnum):
    """季节计划对单条执行任务的确定性处理结论."""

    PAUSED = "paused"
    RESUMED = "resumed"
    UNCHANGED = "unchanged"
    SKIPPED = "skipped"
    FAILED = "failed"
    RECONCILING = "reconciling"


class SubmitListingRequest(BaseModel):
    """请求把某份已批准草稿提交到指定平台."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    listing_task_id: str = Field(min_length=1, max_length=100)
    platform: ExecutionPlatform = "sandbox"
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    actor: str = Field(min_length=1, max_length=100)


class ExecutionPreflightRequest(BaseModel):
    """在正式提交前批量检查审核任务是否满足发布条件."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    platform: ExecutionPlatform = "sandbox"
    listing_task_ids: list[str] = Field(min_length=1, max_length=50)

    @field_validator("listing_task_ids")
    @classmethod
    def validate_listing_task_ids(cls, value: list[str]) -> list[str]:
        """编号必须非空、字符受限且不重复, 避免批量查询出现歧义或重复项."""
        normalized = [item.strip() for item in value]
        pattern = r"^[A-Za-z0-9._:-]{1,100}$"
        if any(re.fullmatch(pattern, item) is None for item in normalized):
            raise ValueError("审核任务编号只能包含 1 至 100 位字母、数字及 ._:-")
        if len(set(normalized)) != len(normalized):
            raise ValueError("审核任务编号不能重复")
        return normalized


class ExecutionPreflightIssue(BaseModel):
    """预检发现的一项确定性问题, 原因固定为中文且不携带内部异常."""

    code: ExecutionPreflightIssueCode
    message: str


class ExecutionPreflightItem(BaseModel):
    """按请求顺序返回的单个审核任务预检结论."""

    listing_task_id: str
    submittable: bool
    issues: list[ExecutionPreflightIssue]


class ExecutionPreflightResponse(BaseModel):
    """一次发布前预检的总体结论与逐项阻断原因."""

    platform: ExecutionPlatform
    submittable: bool
    items: list[ExecutionPreflightItem]


class ApprovedListingAttribute(BaseModel):
    """允许提交到外部平台的结构化属性, 不携带事实字段引用."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=80)
    value: str = Field(min_length=1, max_length=500)


class ApprovedListingPayload(BaseModel):
    """外部平台适配器唯一可见的白名单草稿载荷.

    商品原文、事实依据、审核意见、反馈理由和任务内部字段都不会进入这里,
    避免真实平台请求或错误记录意外携带本地审核资料.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sku: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=4_000)
    key_points: list[str] = Field(min_length=1, max_length=5)
    description: str = Field(min_length=1, max_length=4_000)
    search_terms: list[str] = Field(min_length=1, max_length=30)
    attributes: list[ApprovedListingAttribute] = Field(
        default_factory=list[ApprovedListingAttribute], max_length=30
    )


class ExecutionActionRequest(BaseModel):
    """暂停、恢复或对账命令的幂等请求."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    actor: str = Field(min_length=1, max_length=100)


class RetryExecutionRequest(ExecutionActionRequest):
    """运营确认平台未产生副作用后, 请求重试一条明确失败的动作."""

    # 原因用于解释为什么这次可以安全重试, 和操作人、原动作一起进入不可变审计.
    reason: str = Field(min_length=2, max_length=500)


class InventoryUpdateRequest(ExecutionActionRequest):
    """上报商品库存并触发确定性上下架规则."""

    quantity: int = Field(ge=0, le=10_000_000)


class InventoryBatchItem(BaseModel):
    """批量库存清单中的一行 SKU 与数量."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    sku: str = Field(min_length=1, max_length=100)
    quantity: int = Field(ge=0, le=10_000_000)


class InventoryBatchRequest(BaseModel):
    """来自 ERP 或仓库导出的批量库存上报."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    items: list[InventoryBatchItem] = Field(min_length=1, max_length=500)
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    actor: str = Field(min_length=1, max_length=100)


class InventoryBatchResult(BaseModel):
    """批量库存中单个 SKU 的规则处理结果."""

    sku: str
    quantity: int
    decision: Literal["auto_paused", "auto_resumed", "unchanged", "skipped"]
    execution_id: str | None = None
    execution_status: ExecutionStatus | None = None
    message: str


class InventoryBatchResponse(BaseModel):
    """一次批量库存导入的逐项结果."""

    actor: str
    results: list[InventoryBatchResult]


class SeasonalScheduleApplyRequest(BaseModel):
    """手动应用一个季节暂停/恢复窗口到指定执行任务."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schedule_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    starts_at: datetime
    ends_at: datetime
    execution_ids: list[str] = Field(min_length=1, max_length=100)
    actor: str = Field(min_length=1, max_length=100)

    @field_validator("starts_at", "ends_at")
    @classmethod
    def validate_schedule_timezone(cls, value: datetime) -> datetime:
        """窗口时间必须带时区并统一为 UTC, 避免主机时区改变暂停边界."""
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("季节计划时间必须包含时区")
        return value.astimezone(UTC)

    @field_validator("execution_ids")
    @classmethod
    def validate_execution_ids(cls, value: list[str]) -> list[str]:
        """执行编号仅接受安全字符且不得重复, 防止审计记录被注入或重复处理."""
        pattern = r"^[A-Za-z0-9._:-]{1,100}$"
        normalized = [item.strip() for item in value]
        if any(not item or re.fullmatch(pattern, item) is None for item in normalized):
            raise ValueError("执行编号只能包含 1 至 100 位字母、数字及 ._:-")
        if len(set(normalized)) != len(normalized):
            raise ValueError("季节计划不能包含重复执行编号")
        return normalized

    @model_validator(mode="after")
    def validate_schedule_window(self) -> Self:
        """暂停窗口必须严格递增, 空窗口会被拒绝而不是按边界随意归类."""
        if self.starts_at >= self.ends_at:
            raise ValueError("季节计划结束时间必须晚于开始时间")
        return self


class SeasonalScheduleResult(BaseModel):
    """一条执行任务在季节计划中的应用结论."""

    execution_id: str
    execution_status: ExecutionStatus | None = None
    decision: SeasonalScheduleDecision
    message: str


class SeasonalScheduleResponse(BaseModel):
    """一次季节计划应用的当前阶段与逐项安全结果."""

    schedule_key: str
    phase: SeasonalSchedulePhase
    starts_at: datetime
    ends_at: datetime
    actor: str
    results: list[SeasonalScheduleResult]


class InventoryHealthIssue(StrEnum):
    """库存健康清单中的确定性问题标签."""

    ZERO_STOCK = "zero_stock"
    LOW_STOCK = "low_stock"
    UNREPORTED_INVENTORY = "unreported_inventory"
    INVENTORY_RULE_PAUSED = "inventory_rule_paused"
    MANUAL_PAUSED = "manual_paused"


class InventoryHealthRecord(BaseModel):
    """健康查询从执行表读取的最小只读投影.

    只包含计算问题标签和展示待办项所需字段, 不读取操作人、幂等键、
    错误信息、动作或审计事件, 避免敏感内部资料进入健康响应.
    """

    id: str
    listing_task_id: str
    listing_version: int
    sku: str
    platform: str
    external_id: str | None
    status: ExecutionStatus
    inventory_quantity: int | None
    paused_by_inventory: bool
    updated_at: datetime


class InventoryHealthSummary(BaseModel):
    """库存健康汇总; 不受问题筛选和分页参数影响."""

    total_executions: int
    reported_inventory: int
    unreported_inventory: int
    zero_stock: int
    active_stock_total: int
    at_or_below_threshold: int
    inventory_rule_paused: int
    manual_paused: int


class InventoryHealthItem(BaseModel):
    """补货待办视图中的单个执行任务, 字段严格限制为公开白名单."""

    id: str
    listing_task_id: str
    listing_version: int
    sku: str
    platform: str
    external_id: str | None
    status: ExecutionStatus
    inventory_quantity: int | None
    paused_by_inventory: bool
    updated_at: datetime
    issues: list[InventoryHealthIssue]


class InventoryHealthResponse(BaseModel):
    """库存健康接口响应, 同时提供生效规则、全量摘要与筛选后的待办分页."""

    rule_enabled: bool
    threshold: int
    summary: InventoryHealthSummary
    items: list[InventoryHealthItem]
    total: int
    limit: int
    offset: int


class ExecutionAuditEvent(BaseModel):
    """平台执行过程中追加的不可变审计事件."""

    id: int
    event_type: str
    actor: str
    occurred_at: datetime
    detail: str | None = None


class ExecutionActionRecord(BaseModel):
    """一次平台命令的幂等键、状态和结果."""

    id: str
    action_type: ExecutionActionType
    idempotency_key: str
    status: ExecutionActionStatus
    actor: str
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class ExecutionDetail(BaseModel):
    """执行任务详情, 包含当前外部状态、动作历史与审计事件."""

    id: str
    listing_task_id: str
    listing_version: int
    sku: str
    platform: str
    external_id: str | None
    status: ExecutionStatus
    actor: str
    last_error: str | None
    # 仅由服务端根据状态和动作历史计算; 未知结果和正常动作都不会被标为可重试.
    retryable_action: ExecutionActionType | None = None
    inventory_quantity: int | None
    paused_by_inventory: bool
    created_at: datetime
    updated_at: datetime
    actions: list[ExecutionActionRecord]
    events: list[ExecutionAuditEvent]


class ExecutionListResponse(BaseModel):
    """按更新时间倒序返回的执行任务列表."""

    items: list[ExecutionDetail]
    total: int
    limit: int
    offset: int


class ExecutionPlatformCapability(BaseModel):
    """单个平台当前进程是否显式装配了可用连接器, 不包含任何连接配置."""

    platform: ExecutionPlatform
    available: bool


class ExecutionPlatformListResponse(BaseModel):
    """平台能力查询响应, 只暴露平台标识和可用状态."""

    items: list[ExecutionPlatformCapability]


class PlatformReceipt(BaseModel):
    """适配器成功执行后返回的外部回执."""

    external_id: str
    state: Literal["active", "paused"]


class PlatformObservation(BaseModel):
    """适配器写后核对或对账时读取到的平台状态."""

    exists: bool
    external_id: str | None = None
    state: Literal["active", "paused"] | None = None
