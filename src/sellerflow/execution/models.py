"""平台执行命令、状态、动作、审计事件和接口响应模型."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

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


class SubmitListingRequest(BaseModel):
    """请求把某份已批准草稿提交到指定平台."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    listing_task_id: str = Field(min_length=1, max_length=100)
    platform: ExecutionPlatform = "sandbox"
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    actor: str = Field(min_length=1, max_length=100)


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
