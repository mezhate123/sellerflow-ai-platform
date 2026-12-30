"""库存规则配置、更新请求和版本历史的强类型模型."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

INVENTORY_RULE_KEY = "sandbox-low-stock-pause"


class InventoryRuleConfig(BaseModel):
    """一条不可变规则版本; 当前配置始终取版本号最大的记录."""

    rule_key: str
    scope: Literal["sandbox_inventory"] = "sandbox_inventory"
    version: int
    enabled: bool
    threshold: int
    actor: str
    reason: str
    updated_at: datetime


class InventoryRuleHistory(BaseModel):
    """当前规则配置及完整版本历史, 最新版本排在前面."""

    current: InventoryRuleConfig
    history: list[InventoryRuleConfig]


class InventoryRuleUpdateRequest(BaseModel):
    """更新 sandbox 低库存暂停规则; 版本号和幂等键共同防止覆盖或重复写入."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    expected_version: int = Field(ge=1)
    enabled: bool
    threshold: int = Field(ge=0, le=1_000_000)
    actor: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=2, max_length=500)
    idempotency_key: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
