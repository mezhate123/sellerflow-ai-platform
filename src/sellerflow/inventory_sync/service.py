"""库存同步运行编排: 持久化意图、拉取快照、逐项校验并复用现有库存规则."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast

from sellerflow.execution.models import (
    InventoryBatchItem,
    InventoryBatchRequest,
    InventoryBatchResult,
)
from sellerflow.execution.service import PlatformExecutionService
from sellerflow.inventory_sync.errors import InventorySourceUnavailableError
from sellerflow.inventory_sync.models import (
    InventorySourceItem,
    InventorySyncItemResult,
    InventorySyncItemStatus,
    InventorySyncRetryRequest,
    InventorySyncRunDetail,
    InventorySyncRunListResponse,
    InventorySyncRunRequest,
    InventorySyncRunStatus,
)
from sellerflow.inventory_sync.source import InventorySourceAdapter
from sellerflow.inventory_sync.store import InventorySyncStore

MAX_SYNC_ITEMS = 500
MAX_SKU_LENGTH = 100
MAX_INVENTORY_QUANTITY = 10_000_000


@dataclass(frozen=True)
class _ValidatedSnapshotItem:
    """完成基础校验后的库存条目, 仍可能因重复 SKU 被标记失败."""

    sku: str
    quantity: int | None
    error: str | None


class InventorySyncService:
    """编排库存源读取和现有确定性上下架规则, 不复制任何暂停或恢复规则."""

    def __init__(
        self,
        execution_service: PlatformExecutionService,
        store: InventorySyncStore,
        adapter: InventorySourceAdapter | None = None,
    ) -> None:
        self._execution_service = execution_service
        self._store = store
        self._adapter = adapter

    async def run(self, request: InventorySyncRunRequest) -> InventorySyncRunDetail:
        """持久化同步意图后读取库存快照; 幂等重放不再访问外部适配器."""
        adapter = self._require_adapter()
        sync_run, created = self._store.create_run(
            source=request.source,
            actor=request.actor,
            idempotency_key=request.idempotency_key,
        )
        if not created:
            return sync_run
        return await self._execute_run(
            adapter,
            sync_run,
            idempotency_key=request.idempotency_key,
            actor=request.actor,
        )

    async def retry_failed_run(
        self,
        run_id: str,
        request: InventorySyncRetryRequest,
    ) -> InventorySyncRunDetail:
        """仅对终态失败运行创建新运行并重新读取完整快照, 原记录保持不变."""
        adapter = self._require_adapter()
        sync_run, created = self._store.create_retry_run(
            retry_of_run_id=run_id,
            actor=request.actor,
            idempotency_key=request.idempotency_key,
        )
        if not created:
            return sync_run
        return await self._execute_run(
            adapter,
            sync_run,
            idempotency_key=request.idempotency_key,
            actor=request.actor,
        )

    def _require_adapter(self) -> InventorySourceAdapter:
        """返回已装配适配器; 未配置时在写入任何运行前返回 503."""
        if self._adapter is None:
            # 未配置真实库存源时不消耗外部幂等键, 避免后续配置完成后无法复用请求编号.
            raise InventorySourceUnavailableError(
                "尚未配置库存源适配器, 当前仅支持显式注入测试适配器"
            )
        return self._adapter

    async def _execute_run(
        self,
        adapter: InventorySourceAdapter,
        sync_run: InventorySyncRunDetail,
        *,
        idempotency_key: str,
        actor: str,
    ) -> InventorySyncRunDetail:
        """执行已持久化运行, 统一处理适配器边界、逐项校验和规则应用."""
        self._store.mark_running(sync_run.id)
        try:
            # 适配器可能违反协议或返回畸形数据, 先用 object 承接再做运行时边界校验.
            snapshot = cast(
                object,
                await adapter.fetch_inventory(sync_run_id=sync_run.id),
            )
            if not isinstance(snapshot, Sequence) or isinstance(snapshot, (str, bytes, bytearray)):
                raise TypeError
            sequence = cast(Sequence[object], snapshot)
            # 先按 Sequence 长度拒绝超大快照, 避免在失败前无谓复制整份外部清单.
            if len(sequence) > MAX_SYNC_ITEMS:
                return self._finish(
                    sync_run.id,
                    [],
                    failure_message=(
                        f"库存快照超过单次 {MAX_SYNC_ITEMS} 条上限, 未应用任何库存规则"
                    ),
                )
            raw_items = list(sequence)
        except Exception:
            # 外部异常可能夹带地址、凭据或响应正文, 只持久化固定中文业务说明.
            return self._finish(
                sync_run.id,
                [],
                failure_message="库存源读取失败, 未应用任何库存规则",
            )

        items = self._prepare_items(raw_items)
        self._store.create_items(sync_run.id, items)
        eligible = [item for item in items if item.status is InventorySyncItemStatus.PENDING]
        if eligible:
            items = await self._apply_rules(
                idempotency_key=idempotency_key,
                actor=actor,
                items=items,
                eligible=eligible,
            )
        return self._finish(sync_run.id, items)

    def list_runs(
        self,
        limit: int,
        offset: int,
        *,
        source: str | None = None,
        status: InventorySyncRunStatus | None = None,
        retry_only: bool | None = None,
    ) -> InventorySyncRunListResponse:
        """按来源、状态和重试谱系筛选后分页查询同步运行摘要."""
        return self._store.list_runs(
            limit=limit,
            offset=offset,
            source=source,
            status=status,
            retry_only=retry_only,
        )

    def get_run(self, run_id: str) -> InventorySyncRunDetail:
        """读取单次同步运行和逐项处理结果."""
        return self._store.get_run(run_id)

    async def _apply_rules(
        self,
        *,
        idempotency_key: str,
        actor: str,
        items: list[InventorySyncItemResult],
        eligible: list[InventorySyncItemResult],
    ) -> list[InventorySyncItemResult]:
        """把合法且不重复的 SKU 交给现有批量规则服务, 保持单批规则版本一致."""
        batch_request = InventoryBatchRequest(
            items=[
                InventoryBatchItem(sku=item.sku, quantity=item.quantity or 0) for item in eligible
            ],
            idempotency_key=idempotency_key,
            actor=actor,
        )
        try:
            response = await self._execution_service.batch_update_inventory(batch_request)
        except Exception:
            # 规则执行边界出现未预期异常时只标记失败, 不把底层异常或请求正文写入结果.
            failed_skus = {item.sku for item in eligible}
            return [
                _failed_item(item, "库存规则执行失败, 请检查服务状态后使用新的幂等键重试")
                if item.sku in failed_skus
                else item
                for item in items
            ]

        by_sku = {result.sku: result for result in response.results}
        return [
            self._map_batch_result(item, by_sku.get(item.sku))
            if item.status is InventorySyncItemStatus.PENDING
            else item
            for item in items
        ]

    @staticmethod
    def _map_batch_result(
        item: InventorySyncItemResult,
        result: InventoryBatchResult | None,
    ) -> InventorySyncItemResult:
        """把现有批量规则结果映射为同步逐项状态, 保留原决策和中文原因."""
        if result is None:
            return _failed_item(item, "库存规则未返回该 SKU 的处理结果")
        if result.decision in {"auto_paused", "auto_resumed"}:
            status = InventorySyncItemStatus.APPLIED
        elif result.decision == "unchanged":
            status = InventorySyncItemStatus.UNCHANGED
        else:
            status = InventorySyncItemStatus.SKIPPED
        return InventorySyncItemResult(
            sku=item.sku,
            quantity=item.quantity,
            status=status,
            decision=result.decision,
            execution_id=result.execution_id,
            execution_status=result.execution_status,
            message=result.message,
        )

    def _finish(
        self,
        run_id: str,
        items: list[InventorySyncItemResult],
        *,
        failure_message: str | None = None,
    ) -> InventorySyncRunDetail:
        """汇总逐项状态并原子写入最终运行结果."""
        failed = sum(item.status is InventorySyncItemStatus.FAILED for item in items)
        if failure_message is not None:
            status = InventorySyncRunStatus.FAILED
            message = failure_message
        elif failed == 0:
            status = InventorySyncRunStatus.COMPLETED
            message = "库存同步完成" if items else "库存快照为空, 未应用任何库存规则"
        elif failed == len(items):
            status = InventorySyncRunStatus.FAILED
            message = "库存同步失败, 请查看逐项结果"
        else:
            status = InventorySyncRunStatus.PARTIAL_FAILED
            message = "部分库存条目处理失败, 已保留其他条目的处理结果"
        return self._store.finish_run(
            run_id,
            status=status,
            items=items,
            result_message=message,
        )

    @classmethod
    def _prepare_items(cls, raw_items: Sequence[object]) -> list[InventorySyncItemResult]:
        """逐条校验库存快照, 隔离非法条目并拒绝歧义重复 SKU."""
        validated = [cls._validate_source_item(raw) for raw in raw_items]
        sku_counts = Counter(item.sku for item in validated if item.error is None)
        prepared: list[InventorySyncItemResult] = []
        for item in validated:
            if item.error is not None:
                prepared.append(
                    InventorySyncItemResult(
                        sku=item.sku,
                        quantity=item.quantity,
                        status=InventorySyncItemStatus.FAILED,
                        message=item.error,
                    )
                )
            elif sku_counts[item.sku] > 1:
                prepared.append(
                    InventorySyncItemResult(
                        sku=item.sku,
                        quantity=item.quantity,
                        status=InventorySyncItemStatus.FAILED,
                        message="SKU 在本次库存快照中重复出现, 无法确定应使用的数量",
                    )
                )
            else:
                prepared.append(
                    InventorySyncItemResult(
                        sku=item.sku,
                        quantity=item.quantity,
                        status=InventorySyncItemStatus.PENDING,
                        message="等待应用库存规则",
                    )
                )
        return prepared

    @staticmethod
    def _validate_source_item(raw: object) -> _ValidatedSnapshotItem:
        """校验单个适配器条目的类型、SKU 安全边界和库存数量范围."""
        if not isinstance(raw, InventorySourceItem):
            return _ValidatedSnapshotItem(
                sku="<无效条目>",
                quantity=None,
                error="库存源条目格式无效",
            )
        display_sku = _display_sku(raw.sku)
        normalized_sku = raw.sku.strip()
        if not normalized_sku:
            return _ValidatedSnapshotItem(
                sku=display_sku,
                quantity=None,
                error="SKU 不能为空",
            )
        if len(normalized_sku) > MAX_SKU_LENGTH:
            return _ValidatedSnapshotItem(
                sku=display_sku,
                quantity=None,
                error=f"SKU 长度不能超过 {MAX_SKU_LENGTH} 个字符",
            )
        if any(ord(character) < 32 or ord(character) == 127 for character in normalized_sku):
            return _ValidatedSnapshotItem(
                sku=display_sku,
                quantity=None,
                error="SKU 包含非法控制字符",
            )
        raw_quantity = cast(object, raw.quantity)
        if isinstance(raw_quantity, bool) or not isinstance(raw_quantity, int):
            return _ValidatedSnapshotItem(
                sku=normalized_sku,
                quantity=None,
                error="库存数量必须是整数",
            )
        if raw_quantity < 0 or raw_quantity > MAX_INVENTORY_QUANTITY:
            return _ValidatedSnapshotItem(
                sku=normalized_sku,
                quantity=raw_quantity,
                error=f"库存数量必须在 0 到 {MAX_INVENTORY_QUANTITY} 之间",
            )
        return _ValidatedSnapshotItem(
            sku=normalized_sku,
            quantity=raw_quantity,
            error=None,
        )


def _display_sku(value: str) -> str:
    """生成可安全持久化和展示的 SKU 标签, 控制字符替换为空格."""
    sanitized = "".join(
        " " if ord(character) < 32 or ord(character) == 127 else character for character in value
    )
    return sanitized[:MAX_SKU_LENGTH] if sanitized else "<空 SKU>"


def _failed_item(
    item: InventorySyncItemResult,
    message: str,
) -> InventorySyncItemResult:
    """保留原 SKU 和数量并生成受控失败结果."""
    return InventorySyncItemResult(
        sku=item.sku,
        quantity=item.quantity,
        status=InventorySyncItemStatus.FAILED,
        execution_id=item.execution_id,
        execution_status=item.execution_status,
        message=message,
    )
