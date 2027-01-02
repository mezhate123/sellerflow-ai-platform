"""库存源快照、同步运行状态和 HTTP 接口模型."""

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sellerflow.execution.models import ExecutionStatus

InventorySyncDecision = Literal["auto_paused", "auto_resumed", "unchanged", "skipped"]
INVENTORY_SOURCE_MAX_LENGTH = 64
INVENTORY_SOURCE_PATTERN = r"^[A-Za-z0-9._-]+$"


class InventorySourceItem(BaseModel):
    """库存源返回的一条原始 SKU 库存事实.

    该模型只校验基础类型, 长度、范围、控制字符和重复 SKU 由同步服务逐项判断,
    这样单个异常条目不会让整份库存快照在适配器边界直接丢失。
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    sku: str
    quantity: int


class InventorySyncRunRequest(BaseModel):
    """发起一次库存拉取和规则应用的幂等请求."""

    # 不自动裁剪首尾空白, 避免换行或空格在清洗后被当作合法外部编号放行.
    model_config = ConfigDict(extra="forbid")

    # 外部编号只允许安全字符并限制长度, 与库存批量接口保持同一注入防护边界.
    idempotency_key: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
    actor: str = Field(min_length=1, max_length=100)
    # 来源标识只用于区分适配器用途, 明确禁止 URL、令牌或任意凭据格式.
    source: str = Field(
        default="default",
        min_length=1,
        max_length=INVENTORY_SOURCE_MAX_LENGTH,
        pattern=INVENTORY_SOURCE_PATTERN,
    )

    @field_validator("actor")
    @classmethod
    def reject_actor_control_characters(cls, value: str) -> str:
        """拒绝操作人中的控制字符, 防止认证关闭的兼容路径污染文本与审计存储."""
        if not value.strip():
            raise ValueError("操作人不能为空或仅包含空白")
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("操作人不能包含控制字符")
        return value


class InventorySyncRetryRequest(BaseModel):
    """为已失败运行创建一条新同步运行的受控重试请求."""

    # 重试只能继承原运行来源, 不接受客户端重新指定, 防止借重试改写来源语义.
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
    actor: str = Field(min_length=1, max_length=100)
    # 原因用于确认操作意图但不落库, 避免自由文本把敏感资料带入审计或响应.
    reason: str = Field(min_length=2, max_length=500)

    @field_validator("actor")
    @classmethod
    def reject_actor_control_characters(cls, value: str) -> str:
        """拒绝操作人中的控制字符, 防止认证关闭的兼容路径污染文本与审计存储."""
        if not value.strip():
            raise ValueError("操作人不能为空或仅包含空白")
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("操作人不能包含控制字符")
        return value

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        """要求重试原因包含至少两个非空白字符, 并拒绝控制字符."""
        if len(value.strip()) < 2:
            raise ValueError("重试原因至少需要两个非空白字符")
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("重试原因不能包含控制字符")
        return value


class InventorySyncRunStatus(StrEnum):
    """一次库存同步运行的最终或处理中状态."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL_FAILED = "partial_failed"
    FAILED = "failed"


class InventorySyncItemStatus(StrEnum):
    """库存同步中单个 SKU 的处理状态."""

    PENDING = "pending"
    APPLIED = "applied"
    UNCHANGED = "unchanged"
    SKIPPED = "skipped"
    FAILED = "failed"


class InventorySyncItemResult(BaseModel):
    """库存同步运行中单个 SKU 的规则处理结果."""

    sku: str
    quantity: int | None = None
    status: InventorySyncItemStatus
    decision: InventorySyncDecision | None = None
    execution_id: str | None = None
    execution_status: ExecutionStatus | None = None
    message: str


class InventorySyncRunSummary(BaseModel):
    """库存同步运行列表项和详情共享的摘要信息."""

    id: str
    retry_of_run_id: str | None = None
    source: str
    idempotency_key: str
    actor: str
    status: InventorySyncRunStatus
    total_items: int
    applied_count: int
    unchanged_count: int
    skipped_count: int
    failed_count: int
    result_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime


class InventorySyncRunDetail(InventorySyncRunSummary):
    """一次库存同步运行及其逐项结果."""

    items: list[InventorySyncItemResult]


class InventorySyncRunListResponse(BaseModel):
    """按更新时间倒序返回的库存同步运行列表."""

    items: list[InventorySyncRunSummary]
    total: int
    limit: int
    offset: int
