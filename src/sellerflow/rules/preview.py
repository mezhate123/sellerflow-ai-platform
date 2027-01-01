"""库存规则只读批量预演模型与确定性模拟逻辑."""

from __future__ import annotations

from collections import Counter
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sellerflow.execution.models import ExecutionStatus
from sellerflow.execution.store import ExecutionStore, RuleExecutionSnapshot
from sellerflow.rules.models import INVENTORY_RULE_KEY

MAX_PREVIEW_ITEMS = 500
MAX_PREVIEW_QUANTITY = 10_000_000


class InventoryRulePreviewDecision(StrEnum):
    """预演对单条 SKU 给出的确定性决策."""

    WOULD_PAUSE = "would_pause"
    WOULD_RESUME = "would_resume"
    UNCHANGED = "unchanged"
    SKIPPED = "skipped"


class InventoryRulePreviewItem(BaseModel):
    """预演清单中的一条 SKU 库存输入."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sku: str = Field(min_length=1, max_length=100)
    quantity: int = Field(ge=0, le=MAX_PREVIEW_QUANTITY)

    @field_validator("sku", mode="before")
    @classmethod
    def reject_control_characters(cls, value: object) -> object:
        """在去除首尾空白前拒绝控制字符, 防止换行或制表符被静默清洗."""
        if isinstance(value, str) and any(
            ord(character) < 32 or ord(character) == 127 for character in value
        ):
            raise ValueError("SKU 不能包含控制字符")
        return value


class InventoryRulePreviewRequest(BaseModel):
    """只读预演候选规则参数及最多 500 条库存事实."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool
    threshold: int = Field(ge=0, le=1_000_000)
    items: list[InventoryRulePreviewItem] = Field(
        min_length=1,
        max_length=MAX_PREVIEW_ITEMS,
    )


class InventoryRulePreviewSummary(BaseModel):
    """按决策汇总本次预演结果, 便于调用方快速核对影响面."""

    total: int
    would_pause: int
    would_resume: int
    unchanged: int
    skipped: int


class InventoryRulePreviewResult(BaseModel):
    """单条 SKU 的当前快照、预演决策和固定中文原因."""

    sku: str
    quantity: int
    decision: InventoryRulePreviewDecision
    execution_id: str | None = None
    execution_ids: list[str] = Field(default_factory=list[str])
    execution_status: ExecutionStatus | None = None
    projected_status: ExecutionStatus | None = None
    message: str


class InventoryRulePreviewResponse(BaseModel):
    """只读预演响应; read_only 固定为 true, 明确结果尚未写入或执行."""

    rule_key: str
    enabled: bool
    threshold: int
    read_only: Literal[True] = True
    summary: InventoryRulePreviewSummary
    results: list[InventoryRulePreviewResult]


def _target_result(
    *,
    item: InventoryRulePreviewItem,
    target: RuleExecutionSnapshot,
    decision: InventoryRulePreviewDecision,
    projected_status: ExecutionStatus,
    message: str,
) -> InventoryRulePreviewResult:
    """基于已确定的唯一执行目标构造逐项结果, 避免重复装配公共字段."""
    return InventoryRulePreviewResult(
        sku=item.sku,
        quantity=item.quantity,
        decision=decision,
        execution_id=target.id,
        execution_ids=[target.id],
        execution_status=target.status,
        projected_status=projected_status,
        message=message,
    )


class InventoryRulePreviewService:
    """在不写数据库、不调用适配器的前提下模拟库存规则影响."""

    def __init__(self, execution_store: ExecutionStore) -> None:
        self._store = execution_store

    def preview(self, request: InventoryRulePreviewRequest) -> InventoryRulePreviewResponse:
        """按候选启用状态和阈值逐项给出确定性决策, 保持输入顺序返回."""
        sku_counts = Counter(item.sku for item in request.items)
        unique_skus = [item.sku for item in request.items if sku_counts[item.sku] == 1]
        snapshots_by_sku = self._store.find_rule_snapshots_by_skus(unique_skus)

        results: list[InventoryRulePreviewResult] = []
        for item in request.items:
            if sku_counts[item.sku] > 1:
                results.append(
                    InventoryRulePreviewResult(
                        sku=item.sku,
                        quantity=item.quantity,
                        decision=InventoryRulePreviewDecision.SKIPPED,
                        message="SKU 在本次预演中重复出现, 无法确定应使用的数量",
                    )
                )
                continue
            results.append(
                self._simulate_item(
                    item,
                    snapshots_by_sku.get(item.sku, []),
                    enabled=request.enabled,
                    threshold=request.threshold,
                )
            )

        decisions = Counter(result.decision for result in results)
        return InventoryRulePreviewResponse(
            rule_key=INVENTORY_RULE_KEY,
            enabled=request.enabled,
            threshold=request.threshold,
            summary=InventoryRulePreviewSummary(
                total=len(results),
                would_pause=decisions[InventoryRulePreviewDecision.WOULD_PAUSE],
                would_resume=decisions[InventoryRulePreviewDecision.WOULD_RESUME],
                unchanged=decisions[InventoryRulePreviewDecision.UNCHANGED],
                skipped=decisions[InventoryRulePreviewDecision.SKIPPED],
            ),
            results=results,
        )

    @staticmethod
    def _simulate_item(
        item: InventoryRulePreviewItem,
        snapshots: list[RuleExecutionSnapshot],
        *,
        enabled: bool,
        threshold: int,
    ) -> InventoryRulePreviewResult:
        """依据实际规则语义模拟一条 SKU, 人工暂停和非目标状态永不预测动作."""
        if not snapshots:
            return InventoryRulePreviewResult(
                sku=item.sku,
                quantity=item.quantity,
                decision=InventoryRulePreviewDecision.SKIPPED,
                message="没有找到该 SKU 的执行任务",
            )

        actionable = [
            snapshot
            for snapshot in snapshots
            if snapshot.status in {ExecutionStatus.ACTIVE, ExecutionStatus.PAUSED}
        ]
        if not actionable:
            latest = snapshots[0]
            return InventoryRulePreviewResult(
                sku=item.sku,
                quantity=item.quantity,
                decision=InventoryRulePreviewDecision.SKIPPED,
                execution_id=latest.id,
                execution_ids=[snapshot.id for snapshot in snapshots],
                execution_status=latest.status,
                projected_status=latest.status,
                message=(
                    f"执行任务当前状态为 {latest.status.value}, 仅 active 或 paused 可应用库存规则"
                ),
            )
        if len(actionable) > 1:
            return InventoryRulePreviewResult(
                sku=item.sku,
                quantity=item.quantity,
                decision=InventoryRulePreviewDecision.SKIPPED,
                execution_ids=[snapshot.id for snapshot in actionable],
                message=(
                    f"该 SKU 有 {len(actionable)} 个 active 或 paused 执行任务, "
                    "归属不唯一, 请人工确认"
                ),
            )

        target = actionable[0]
        if not enabled:
            return _target_result(
                item=item,
                target=target,
                decision=InventoryRulePreviewDecision.UNCHANGED,
                projected_status=target.status,
                message="候选规则已停用, 不会触发暂停或恢复",
            )

        if target.status is ExecutionStatus.ACTIVE:
            if item.quantity <= threshold:
                return _target_result(
                    item=item,
                    target=target,
                    decision=InventoryRulePreviewDecision.WOULD_PAUSE,
                    projected_status=ExecutionStatus.PAUSED,
                    message=(
                        f"库存 {item.quantity} 不高于候选阈值 {threshold}, 将自动暂停执行任务"
                    ),
                )
            return _target_result(
                item=item,
                target=target,
                decision=InventoryRulePreviewDecision.UNCHANGED,
                projected_status=target.status,
                message="库存高于候选阈值且任务当前可售, 无需自动动作",
            )

        if item.quantity > threshold:
            if target.paused_by_inventory:
                return _target_result(
                    item=item,
                    target=target,
                    decision=InventoryRulePreviewDecision.WOULD_RESUME,
                    projected_status=ExecutionStatus.ACTIVE,
                    message=(
                        f"库存 {item.quantity} 高于候选阈值 {threshold}, "
                        "将自动恢复由库存规则暂停的执行任务"
                    ),
                )
            return _target_result(
                item=item,
                target=target,
                decision=InventoryRulePreviewDecision.UNCHANGED,
                projected_status=target.status,
                message="人工暂停保持不变, 库存规则不会自动恢复",
            )

        if not target.paused_by_inventory:
            message = "人工暂停保持不变, 库存规则不会自动恢复"
        else:
            message = "库存不高于候选阈值且任务已暂停, 无需自动动作"
        return _target_result(
            item=item,
            target=target,
            decision=InventoryRulePreviewDecision.UNCHANGED,
            projected_status=target.status,
            message=message,
        )
