"""仅在内存中模拟外部电商平台, 用于验证执行可靠性而不触碰真实店铺."""

from typing import Protocol

from sellerflow.execution.errors import PlatformDefinitiveError
from sellerflow.execution.models import (
    ApprovedListingPayload,
    PlatformObservation,
    PlatformReceipt,
)


class PlatformAdapter(Protocol):
    """平台适配器协议, 真实平台连接器必须实现相同语义."""

    async def submit_listing(
        self,
        *,
        operation_key: str,
        draft: ApprovedListingPayload,
    ) -> PlatformReceipt: ...

    async def pause_listing(self, external_id: str) -> PlatformReceipt: ...

    async def resume_listing(self, external_id: str) -> PlatformReceipt: ...

    async def get_listing_state(
        self,
        *,
        operation_key: str,
        external_id: str | None,
    ) -> PlatformObservation: ...


class SandboxPlatformAdapter:
    """内存模拟平台: 支持幂等提交、状态读回与明确的不存在结果."""

    def __init__(self) -> None:
        # operation_key 与 external_id 都可定位同一模拟商品, 提交重复请求不会产生第二个商品.
        self._by_operation: dict[str, PlatformReceipt] = {}
        self._by_external: dict[str, PlatformReceipt] = {}
        self.effect_count = 0

    async def submit_listing(
        self,
        *,
        operation_key: str,
        draft: ApprovedListingPayload,
    ) -> PlatformReceipt:
        """按执行任务标识幂等创建模拟商品并返回外部编号."""
        existing = self._by_operation.get(operation_key)
        if existing is not None:
            return existing
        external_id = f"sandbox-{draft.sku}-{operation_key[:8]}"
        receipt = PlatformReceipt(external_id=external_id, state="active")
        self._by_operation[operation_key] = receipt
        self._by_external[external_id] = receipt
        self.effect_count += 1
        return receipt

    async def pause_listing(self, external_id: str) -> PlatformReceipt:
        """把存在的模拟商品改为暂停状态; 已暂停时重复调用保持幂等."""
        current = self._by_external.get(external_id)
        if current is None:
            raise PlatformDefinitiveError("模拟平台中不存在该商品")
        if current.state != "paused":
            current = PlatformReceipt(external_id=external_id, state="paused")
            self._by_external[external_id] = current
            for key, receipt in list(self._by_operation.items()):
                if receipt.external_id == external_id:
                    self._by_operation[key] = current
            self.effect_count += 1
        return current

    async def resume_listing(self, external_id: str) -> PlatformReceipt:
        """把暂停的模拟商品恢复可售; 已可售时重复调用保持幂等."""
        current = self._by_external.get(external_id)
        if current is None:
            raise PlatformDefinitiveError("模拟平台中不存在该商品")
        if current.state != "active":
            current = PlatformReceipt(external_id=external_id, state="active")
            self._by_external[external_id] = current
            for key, receipt in list(self._by_operation.items()):
                if receipt.external_id == external_id:
                    self._by_operation[key] = current
            self.effect_count += 1
        return current

    async def get_listing_state(
        self,
        *,
        operation_key: str,
        external_id: str | None,
    ) -> PlatformObservation:
        """按外部编号或提交操作键读取真实模拟状态, 找不到时返回明确不存在."""
        receipt = self._by_external.get(external_id) if external_id else None
        if receipt is None:
            receipt = self._by_operation.get(operation_key)
        if receipt is None:
            return PlatformObservation(exists=False)
        return PlatformObservation(
            exists=True, external_id=receipt.external_id, state=receipt.state
        )
