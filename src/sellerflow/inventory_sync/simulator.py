"""本地进程内库存源模拟器, 用于在无真实 ERP 或仓库时验证同步闭环."""

from collections.abc import Sequence

from sellerflow.inventory_sync.models import InventorySourceItem

SIMULATOR_LOW_STOCK_SKU = "SIM-BTL-001"
SIMULATOR_STABLE_STOCK_SKU = "SIM-BTL-002"


def _default_snapshots() -> tuple[tuple[InventorySourceItem, ...], ...]:
    """返回两步确定性库存场景: 首次零库存, 第二次补货后保持可售."""
    return (
        (
            InventorySourceItem(sku=SIMULATOR_LOW_STOCK_SKU, quantity=0),
            InventorySourceItem(sku=SIMULATOR_STABLE_STOCK_SKU, quantity=24),
        ),
        (
            InventorySourceItem(sku=SIMULATOR_LOW_STOCK_SKU, quantity=12),
            InventorySourceItem(sku=SIMULATOR_STABLE_STOCK_SKU, quantity=24),
        ),
    )


class InventorySimulator:
    """只返回合成 SKU 与数量的本地库存源适配器.

    每个快照按调用顺序消费, 超过给定场景长度后重复最后一个快照, 因而既支持
    稳定的单快照测试, 也支持无真实系统时演练暂停、补货恢复和再次同步。该
    模拟器不读取环境变量、不访问网络、不保存运行请求或外部响应; 可选的失败
    开关只存在于 Python 实例中, 不提供 HTTP 控制入口。
    """

    def __init__(
        self,
        snapshots: Sequence[Sequence[InventorySourceItem]] | None = None,
    ) -> None:
        scenario = _default_snapshots() if snapshots is None else snapshots
        if not scenario:
            raise ValueError("库存模拟器至少需要一个快照")
        # 构造时复制所有条目, 避免调用方后续修改外部对象影响已经装配的场景.
        self._snapshots = tuple(
            tuple(self._copy_item(item) for item in snapshot) for snapshot in scenario
        )
        self._fetch_count = 0
        self.fail_next_fetch = False

    @property
    def fetch_count(self) -> int:
        """返回适配器被同步服务调用的次数, 便于验证幂等重放不重复拉取."""
        return self._fetch_count

    async def fetch_inventory(self, *, sync_run_id: str) -> list[InventorySourceItem]:
        """返回当前场景快照副本; 运行编号不落内存, 读取异常使用固定中文说明."""
        del sync_run_id
        self._fetch_count += 1
        snapshot_index = min(self._fetch_count - 1, len(self._snapshots) - 1)
        if self.fail_next_fetch:
            self.fail_next_fetch = False
            raise RuntimeError("本地库存源模拟读取失败")
        return [self._copy_item(item) for item in self._snapshots[snapshot_index]]

    @staticmethod
    def _copy_item(item: object) -> InventorySourceItem:
        """只接受库存事实模型并返回副本, 不接纳任意请求对象或原始响应."""
        if not isinstance(item, InventorySourceItem):
            raise TypeError("库存模拟器只接受 InventorySourceItem")
        return item.model_copy()
