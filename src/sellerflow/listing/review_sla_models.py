"""审核 SLA 站内提醒的数据模型与固定文案规则.

提醒只表达到期、逾期和升级状态, 不复制商品原文、提示词或完整请求体.
同一个任务、截止时间、提醒类型和接收人只生成一次通知, 修改截止时间后进入新周期.
"""

from datetime import datetime
from enum import StrEnum
from typing import Self, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ReviewSlaNotificationType(StrEnum):
    """审核 SLA 通知的三个确定性阶段."""

    UPCOMING = "upcoming"
    OVERDUE = "overdue"
    ESCALATED = "escalated"


class ReviewSlaScanRequest(BaseModel):
    """管理员触发 SLA 扫描时可调整的提醒窗口与升级阈值."""

    model_config = ConfigDict(extra="forbid")

    # 默认到期前 24 小时提醒, 最长支持 7 天, 避免一次扫描覆盖过远计划.
    upcoming_minutes: int = Field(default=1_440)
    # 默认逾期 24 小时后升级, 最长支持 30 天, 与普通逾期提醒保持独立.
    escalation_minutes: int = Field(default=1_440)

    @model_validator(mode="before")
    @classmethod
    def validate_request_fields(cls, data: object) -> object:
        """在 Pydantic 默认英文错误前拒绝未知字段并给出中文提示."""
        if not isinstance(data, dict):
            return data
        raw = cast(dict[object, object], data)
        unknown = sorted(
            str(key) for key in raw if not isinstance(key, str) or key not in cls.model_fields
        )
        if unknown:
            raise ValueError(f"包含不支持的字段: {', '.join(unknown)}")
        return raw

    @model_validator(mode="after")
    def validate_ranges(self) -> Self:
        """中文校验两个阈值, 防止零值或超长窗口造成重复扫描与误升级."""
        if not 1 <= self.upcoming_minutes <= 10_080:
            raise ValueError("upcoming_minutes 必须在 1 到 10080 之间")
        if not 1 <= self.escalation_minutes <= 43_200:
            raise ValueError("escalation_minutes 必须在 1 到 43200 之间")
        return self


class ReviewSlaScanResponse(BaseModel):
    """一次扫描的稳定统计, 区分扫描任务数、新建数和幂等跳过数."""

    scanned_at: datetime
    scanned_tasks: int
    created_notifications: int
    skipped_notifications: int
    upcoming_notifications: int
    overdue_notifications: int
    escalated_notifications: int


class ReviewSlaNotificationRecord(BaseModel):
    """当前用户可见的一条站内提醒, 不暴露其他接收人或内部幂等键."""

    id: int
    task_id: str
    notification_type: ReviewSlaNotificationType
    due_at: datetime
    triggered_at: datetime
    title: str
    message: str
    read_at: datetime | None = None


class ReviewSlaNotificationListResponse(BaseModel):
    """当前用户提醒的分页结果及全部未读计数."""

    items: list[ReviewSlaNotificationRecord] = Field(
        default_factory=list[ReviewSlaNotificationRecord]
    )
    total: int
    unread_count: int
    limit: int
    offset: int
