"""可替换库存源适配器协议; 当前不包含任何真实 ERP 或仓库连接实现."""

from collections.abc import Sequence
from typing import Protocol

from sellerflow.inventory_sync.models import InventorySourceItem


class InventorySourceAdapter(Protocol):
    """库存源适配器协议, 真实连接器必须用显式实现替换默认未配置状态."""

    async def fetch_inventory(self, *, sync_run_id: str) -> Sequence[InventorySourceItem]:
        """读取一次完整库存快照; 外部适配器不得向日志或结果写入凭据与原始响应."""
        ...
