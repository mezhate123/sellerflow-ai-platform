"""统一审计查询的领域枚举、筛选条件和响应模型."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class AuditDomain(StrEnum):
    """审计事件所属的业务领域, 用于跨领域筛选和稳定标识."""

    REVIEW = "review"
    EXECUTION = "execution"
    INVENTORY = "inventory"
    RULES = "rules"
    AUTH = "auth"


class AuditEventQuery(BaseModel):
    """统一审计查询条件; 时间统一转换为 UTC 后与数据库 ISO 时间比较."""

    model_config = ConfigDict(extra="forbid")

    domain: AuditDomain | None = None
    event_type: str | None = Field(default=None, max_length=100, pattern=r"^[a-z0-9_]+$")
    actor: str | None = Field(default=None, min_length=1, max_length=100)
    q: str | None = Field(default=None, min_length=1, max_length=200)
    occurred_from: datetime | None = None
    occurred_to: datetime | None = None
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    @field_validator("occurred_from", "occurred_to")
    @classmethod
    def normalize_time(cls, value: datetime | None) -> datetime | None:
        """把无时区时间按 UTC 处理, 有偏移的时间转换到 UTC, 保证字符串排序一致."""
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def validate_time_range(self) -> "AuditEventQuery":
        """开始时间晚于结束时间时拒绝查询, 防止调用方误以为筛选生效."""
        if (
            self.occurred_from is not None
            and self.occurred_to is not None
            and self.occurred_from > self.occurred_to
        ):
            raise ValueError("开始时间不能晚于结束时间")
        return self


class AuditEvent(BaseModel):
    """跨领域统一展示的一条审计事件; 原始业务表仍保留完整不可变记录."""

    id: str
    domain: AuditDomain
    event_type: str
    actor: str
    occurred_at: datetime
    resource_type: Literal[
        "listing_task",
        "platform_execution",
        "inventory_sync_run",
        "inventory_rule",
        "auth_account",
    ]
    resource_id: str
    listing_task_id: str | None = None
    resource_name: str
    sku: str | None = None
    external_id: str | None = None
    version: int | None = None
    quantity: int | None = None
    summary: str
    detail: str | None = None


class AuditEventListResponse(BaseModel):
    """统一审计检索结果, 分页总数始终反映筛选后的全部记录."""

    items: list[AuditEvent]
    total: int
    limit: int
    offset: int
