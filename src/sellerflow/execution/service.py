"""编排平台执行: 审核校验、意图持久化、适配器调用、结果确认、对账与库存规则."""

from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal

from sellerflow.execution.errors import (
    ExecutionError,
    ExecutionNotFoundError,
    IdempotencyConflictError,
    InvalidExecutionStateError,
    PlatformDefinitiveError,
    PlatformNotConfiguredError,
)
from sellerflow.execution.models import (
    ApprovedListingAttribute,
    ApprovedListingPayload,
    ExecutionActionRecord,
    ExecutionActionRequest,
    ExecutionActionStatus,
    ExecutionActionType,
    ExecutionDetail,
    ExecutionListResponse,
    ExecutionPlatform,
    ExecutionPlatformCapability,
    ExecutionPlatformListResponse,
    ExecutionPreflightIssue,
    ExecutionPreflightIssueCode,
    ExecutionPreflightItem,
    ExecutionPreflightRequest,
    ExecutionPreflightResponse,
    ExecutionStatus,
    InventoryBatchRequest,
    InventoryBatchResponse,
    InventoryBatchResult,
    InventoryHealthIssue,
    InventoryHealthItem,
    InventoryHealthRecord,
    InventoryHealthResponse,
    InventoryHealthSummary,
    InventoryUpdateRequest,
    RetryExecutionRequest,
    SeasonalScheduleApplyRequest,
    SeasonalScheduleDecision,
    SeasonalSchedulePhase,
    SeasonalScheduleResponse,
    SeasonalScheduleResult,
    SubmitListingRequest,
)
from sellerflow.execution.sandbox import PlatformAdapter
from sellerflow.execution.store import ExecutionStore
from sellerflow.listing.models import ListingDraft
from sellerflow.listing.task_models import ListingTaskDetail, ListingTaskStatus
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.rules.models import InventoryRuleConfig
from sellerflow.rules.store import InventoryRuleStore

_PREFLIGHT_ISSUE_MESSAGES: dict[ExecutionPreflightIssueCode, str] = {
    ExecutionPreflightIssueCode.LISTING_TASK_NOT_FOUND: "审核任务不存在",
    ExecutionPreflightIssueCode.LISTING_TASK_NOT_APPROVED: "审核任务尚未批准",
    ExecutionPreflightIssueCode.APPROVED_VERSION_NOT_CURRENT: "已批准版本不是当前版本",
    ExecutionPreflightIssueCode.EFFECTIVE_EXECUTION_EXISTS: "该草稿已有有效执行任务",
    ExecutionPreflightIssueCode.PLATFORM_UNAVAILABLE: "目标平台未装配可用适配器",
    ExecutionPreflightIssueCode.APPROVED_PAYLOAD_INVALID: "定稿无法构造可提交的平台白名单载荷",
}


def _utc_now() -> datetime:
    """返回当前 UTC 时间; 独立函数便于测试固定计划窗口阶段."""
    return datetime.now(UTC)


class PlatformExecutionService:
    """把已批准草稿转换成可审计、幂等且可对账的平台命令."""

    def __init__(
        self,
        task_store: ReviewTaskStore,
        execution_store: ExecutionStore,
        adapter: PlatformAdapter,
        rule_store: InventoryRuleStore | None = None,
        shopify_adapter: PlatformAdapter | None = None,
    ) -> None:
        self._tasks = task_store
        self._store = execution_store
        self._adapter = adapter
        self._shopify_adapter = shopify_adapter
        self._rules = (
            rule_store
            if rule_store is not None
            else InventoryRuleStore(execution_store.database_target)
        )

    def list_executions(
        self,
        limit: int,
        offset: int,
        platform: ExecutionPlatform | None = None,
        status: ExecutionStatus | None = None,
    ) -> ExecutionListResponse:
        """按可选平台与状态筛选返回执行任务列表, 便于运营查看平台真实状态."""
        return self._store.list_executions(
            limit=limit,
            offset=offset,
            platform=platform,
            status=status,
        )

    def get_execution(self, execution_id: str) -> ExecutionDetail:
        """读取单条执行任务、动作历史和审计事件."""
        return self._store.get_execution(execution_id)

    def platform_capabilities(self) -> ExecutionPlatformListResponse:
        """返回当前进程显式装配的平台能力, 不泄露店铺域名、凭据或适配器细节."""
        return ExecutionPlatformListResponse(
            items=[
                # sandbox 始终由服务自身提供; Shopify 只认可调用方显式注入的适配器.
                ExecutionPlatformCapability(platform="sandbox", available=True),
                ExecutionPlatformCapability(
                    platform="shopify",
                    available=self._shopify_adapter is not None,
                ),
            ]
        )

    def preflight_listings(self, request: ExecutionPreflightRequest) -> ExecutionPreflightResponse:
        """只读判定批量定稿能否提交, 不创建执行、动作、审计或幂等键."""
        snapshots = self._tasks.get_preflight_snapshots(request.listing_task_ids)
        effective_task_ids = self._store.find_effective_listing_task_ids(request.listing_task_ids)
        # 仅检查进程内是否显式装配连接器, 不调用任何适配器方法, 也不返回配置细节.
        platform_available = request.platform == "sandbox" or self._shopify_adapter is not None
        items: list[ExecutionPreflightItem] = []
        for task_id in request.listing_task_ids:
            snapshot = snapshots.get(task_id)
            issues: list[ExecutionPreflightIssue] = []
            if snapshot is None:
                issues.append(
                    self._preflight_issue(ExecutionPreflightIssueCode.LISTING_TASK_NOT_FOUND)
                )
            else:
                approved_is_current = False
                if (
                    snapshot.status != ListingTaskStatus.APPROVED.value
                    or snapshot.approved_version is None
                ):
                    issues.append(
                        self._preflight_issue(ExecutionPreflightIssueCode.LISTING_TASK_NOT_APPROVED)
                    )
                elif snapshot.approved_version != snapshot.current_version:
                    issues.append(
                        self._preflight_issue(
                            ExecutionPreflightIssueCode.APPROVED_VERSION_NOT_CURRENT
                        )
                    )
                else:
                    approved_is_current = True

                if task_id in effective_task_ids:
                    issues.append(
                        self._preflight_issue(
                            ExecutionPreflightIssueCode.EFFECTIVE_EXECUTION_EXISTS
                        )
                    )
                if not platform_available:
                    issues.append(
                        self._preflight_issue(ExecutionPreflightIssueCode.PLATFORM_UNAVAILABLE)
                    )
                # 只有当前批准版本明确时才解析定稿, 避免对未批准任务产生级联误报.
                if approved_is_current and not self._preflight_payload_valid(
                    snapshot.sku, snapshot.draft_json
                ):
                    issues.append(
                        self._preflight_issue(ExecutionPreflightIssueCode.APPROVED_PAYLOAD_INVALID)
                    )
            items.append(
                ExecutionPreflightItem(
                    listing_task_id=task_id,
                    submittable=not issues,
                    issues=issues,
                )
            )
        return ExecutionPreflightResponse(
            platform=request.platform,
            submittable=all(item.submittable for item in items),
            items=items,
        )

    @staticmethod
    def _preflight_issue(
        code: ExecutionPreflightIssueCode,
    ) -> ExecutionPreflightIssue:
        """把稳定问题代码转换为固定中文原因, 不拼接任何输入或异常文本."""
        return ExecutionPreflightIssue(code=code, message=_PREFLIGHT_ISSUE_MESSAGES[code])

    def _preflight_payload_valid(self, sku: str, draft_json: str | None) -> bool:
        """验证已批准定稿可构造现有白名单载荷; 损坏数据统一视为不可提交."""
        if draft_json is None:
            return False
        try:
            draft = ListingDraft.model_validate_json(draft_json)
            self._approved_payload_from_draft(sku, draft)
        except Exception:
            # 持久化草稿或字段可能已损坏; 预检只返回固定问题代码, 不回传异常内容和输入值.
            return False
        return True

    def get_inventory_health(
        self,
        *,
        issue_filter: InventoryHealthIssue | None,
        limit: int,
        offset: int,
    ) -> InventoryHealthResponse:
        """按当前只读规则汇总库存健康, 再对全量问题清单筛选和分页."""
        rule = self._rules.get_current_read_only()
        # 规则表不存在或尚无版本时以产品默认基线展示, 不在只读查询中写入默认规则.
        rule_enabled = rule.enabled if rule is not None else True
        threshold = rule.threshold if rule is not None else 0
        records = self._store.list_inventory_health_records()
        issue_pairs = [
            (record, self._inventory_health_issues(record, threshold)) for record in records
        ]
        summary = InventoryHealthSummary(
            total_executions=len(records),
            reported_inventory=sum(
                1 for record in records if record.inventory_quantity is not None
            ),
            unreported_inventory=sum(1 for record in records if record.inventory_quantity is None),
            zero_stock=sum(1 for record in records if record.inventory_quantity == 0),
            active_stock_total=sum(
                record.inventory_quantity or 0
                for record in records
                if record.status is ExecutionStatus.ACTIVE and record.inventory_quantity is not None
            ),
            at_or_below_threshold=sum(
                1
                for record in records
                if record.inventory_quantity is not None and record.inventory_quantity <= threshold
            ),
            inventory_rule_paused=sum(
                1
                for record in records
                if record.status is ExecutionStatus.PAUSED and record.paused_by_inventory
            ),
            manual_paused=sum(
                1
                for record in records
                if record.status is ExecutionStatus.PAUSED and not record.paused_by_inventory
            ),
        )
        filtered = [
            (record, issues)
            for record, issues in issue_pairs
            if issue_filter is None or issue_filter in issues
        ]
        items = [
            InventoryHealthItem(
                id=record.id,
                listing_task_id=record.listing_task_id,
                listing_version=record.listing_version,
                sku=record.sku,
                platform=record.platform,
                external_id=record.external_id,
                status=record.status,
                inventory_quantity=record.inventory_quantity,
                paused_by_inventory=record.paused_by_inventory,
                updated_at=record.updated_at,
                issues=issues,
            )
            for record, issues in filtered[offset : offset + limit]
        ]
        return InventoryHealthResponse(
            rule_enabled=rule_enabled,
            threshold=threshold,
            summary=summary,
            items=items,
            total=len(filtered),
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def _inventory_health_issues(
        record: InventoryHealthRecord, threshold: int
    ) -> list[InventoryHealthIssue]:
        """按确定性顺序计算问题标签, 低库存判断不因规则停用而失效."""
        issues: list[InventoryHealthIssue] = []
        quantity = record.inventory_quantity
        if quantity is None:
            issues.append(InventoryHealthIssue.UNREPORTED_INVENTORY)
        else:
            if quantity == 0:
                issues.append(InventoryHealthIssue.ZERO_STOCK)
            if quantity <= threshold:
                issues.append(InventoryHealthIssue.LOW_STOCK)
        if record.status is ExecutionStatus.PAUSED:
            issues.append(
                InventoryHealthIssue.INVENTORY_RULE_PAUSED
                if record.paused_by_inventory
                else InventoryHealthIssue.MANUAL_PAUSED
            )
        return issues

    async def update_inventory(
        self, execution_id: str, request: InventoryUpdateRequest
    ) -> ExecutionDetail:
        """接收库存事实并按确定性规则自动暂停或恢复已执行商品."""
        rule = self._rules.get_current()
        return await self._update_inventory_with_rule(execution_id, request, rule)

    async def _update_inventory_with_rule(
        self,
        execution_id: str,
        request: InventoryUpdateRequest,
        rule: InventoryRuleConfig,
    ) -> ExecutionDetail:
        """使用调用方固定的规则版本处理库存观察, 保证批量导入在同一版本下完成."""
        detail = self._store.get_execution(execution_id)
        if detail.status not in {ExecutionStatus.ACTIVE, ExecutionStatus.PAUSED}:
            raise InvalidExecutionStateError(
                f"执行任务当前状态为 {detail.status.value}, 不能应用库存上下架规则"
            )
        is_new = self._store.record_inventory(
            execution_id, request.quantity, request.idempotency_key, request.actor
        )
        if not is_new:
            return self._store.get_execution(execution_id)

        rule_actor = "库存规则引擎"
        if (
            rule.enabled
            and request.quantity <= rule.threshold
            and detail.status == ExecutionStatus.ACTIVE
        ):
            result = await self.pause_listing(
                execution_id,
                ExecutionActionRequest(
                    idempotency_key=self._rule_key("pause", execution_id, request.idempotency_key),
                    actor=rule_actor,
                ),
            )
            if result.status == ExecutionStatus.PAUSED:
                self._store.mark_paused_by_inventory(execution_id, True)
            return self._store.get_execution(execution_id)

        # 只有库存规则自己暂停的商品才允许补货自动恢复, 人工暂停必须由人确认恢复.
        if (
            rule.enabled
            and request.quantity > rule.threshold
            and detail.status == ExecutionStatus.PAUSED
            and detail.paused_by_inventory
        ):
            # 统一的恢复流程会清除规则暂停标记, 这里只负责触发补货恢复.
            await self.resume_listing(
                execution_id,
                ExecutionActionRequest(
                    idempotency_key=self._rule_key("resume", execution_id, request.idempotency_key),
                    actor=rule_actor,
                ),
            )
            return self._store.get_execution(execution_id)
        return self._store.get_execution(execution_id)

    async def batch_update_inventory(
        self, request: InventoryBatchRequest
    ) -> InventoryBatchResponse:
        """按 SKU 批量应用库存规则; 不存在或归属不唯一的 SKU 给出明确跳过原因."""
        results: list[InventoryBatchResult] = []
        # 一整批导入只读取一次规则版本, 防止配置在执行中途变化导致同一批标准不一致.
        rule = self._rules.get_current()
        for item in request.items:
            ids = self._store.find_rule_execution_ids_by_sku(item.sku)
            if not ids:
                results.append(
                    InventoryBatchResult(
                        sku=item.sku,
                        quantity=item.quantity,
                        decision="skipped",
                        message="没有找到可售或已暂停的执行任务",
                    )
                )
                continue
            if len(ids) > 1:
                results.append(
                    InventoryBatchResult(
                        sku=item.sku,
                        quantity=item.quantity,
                        decision="skipped",
                        message=f"该 SKU 有 {len(ids)} 个有效执行任务, 归属不唯一, 请人工确认",
                    )
                )
                continue
            execution_id = ids[0]
            before = self._store.get_execution(execution_id)
            digest = sha256(
                f"{execution_id}:{request.idempotency_key}:{item.sku}:{item.quantity}".encode()
            ).hexdigest()[:32]
            try:
                after = await self._update_inventory_with_rule(
                    execution_id,
                    InventoryUpdateRequest(
                        quantity=item.quantity,
                        idempotency_key=f"inventory-batch-{digest}",
                        actor=request.actor,
                    ),
                    rule,
                )
            except ExecutionError as exc:
                results.append(
                    InventoryBatchResult(
                        sku=item.sku,
                        quantity=item.quantity,
                        decision="skipped",
                        execution_id=execution_id,
                        execution_status=before.status,
                        message=str(exc),
                    )
                )
                continue
            decision: Literal["auto_paused", "auto_resumed", "unchanged", "skipped"]
            message: str
            if (
                rule.enabled
                and item.quantity <= rule.threshold
                and after.paused_by_inventory
                and after.status == ExecutionStatus.PAUSED
            ):
                decision, message = (
                    "auto_paused",
                    f"库存 {item.quantity} 不高于阈值 {rule.threshold}, 已自动暂停并读回确认",
                )
            elif (
                rule.enabled
                and item.quantity > rule.threshold
                and before.paused_by_inventory
                and after.status == ExecutionStatus.ACTIVE
            ):
                decision, message = (
                    "auto_resumed",
                    f"库存 {item.quantity} 高于阈值 {rule.threshold}, 已自动恢复可售并读回确认",
                )
            elif (
                before.status == ExecutionStatus.PAUSED
                and not before.paused_by_inventory
                and rule.enabled
                and item.quantity > rule.threshold
            ):
                decision, message = "unchanged", "人工暂停保持不变, 库存规则不会自动恢复"
            elif not rule.enabled:
                decision, message = "unchanged", "库存规则已停用, 仅保存库存事实"
            else:
                decision, message = "unchanged", f"无需自动动作, 当前状态 {after.status.value}"
            results.append(
                InventoryBatchResult(
                    sku=item.sku,
                    quantity=item.quantity,
                    decision=decision,
                    execution_id=execution_id,
                    execution_status=after.status,
                    message=message,
                )
            )
        return InventoryBatchResponse(actor=request.actor, results=results)

    @staticmethod
    def _rule_key(action: str, execution_id: str, observation_key: str) -> str:
        """由库存观察幂等键派生固定长度的自动动作幂等键, 重复上报不会重复执行."""
        digest = sha256(f"{execution_id}:{observation_key}".encode()).hexdigest()[:32]
        return f"inventory-{action}-{digest}"

    async def apply_seasonal_schedule(
        self, request: SeasonalScheduleApplyRequest
    ) -> SeasonalScheduleResponse:
        """按服务端 UTC 阶段手动应用季节上下架, 逐项隔离缺失任务和动作失败."""
        now = _utc_now()
        if now < request.starts_at:
            phase = SeasonalSchedulePhase.BEFORE_START
        elif now < request.ends_at:
            phase = SeasonalSchedulePhase.IN_PAUSE
        else:
            phase = SeasonalSchedulePhase.AFTER_END

        # 整批复用同一规则版本, 避免季末恢复期间阈值变化导致同批标准不一致.
        rule = self._rules.get_current()
        results: list[SeasonalScheduleResult] = []
        for execution_id in request.execution_ids:
            result = await self._apply_seasonal_execution(
                execution_id,
                request,
                phase,
                rule,
            )
            results.append(result)
        return SeasonalScheduleResponse(
            schedule_key=request.schedule_key,
            phase=phase,
            starts_at=request.starts_at,
            ends_at=request.ends_at,
            actor=request.actor,
            results=results,
        )

    async def _apply_seasonal_execution(
        self,
        execution_id: str,
        request: SeasonalScheduleApplyRequest,
        phase: SeasonalSchedulePhase,
        rule: InventoryRuleConfig,
    ) -> SeasonalScheduleResult:
        """读取单条执行任务并按当前阶段安全暂停、恢复或跳过."""
        try:
            detail = self._store.get_execution(execution_id)
        except ExecutionNotFoundError:
            return SeasonalScheduleResult(
                execution_id=execution_id,
                decision=SeasonalScheduleDecision.SKIPPED,
                message="执行任务不存在, 已跳过",
            )

        if phase is SeasonalSchedulePhase.BEFORE_START:
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.UNCHANGED,
                message="季节计划尚未开始, 未执行平台动作",
            )

        if phase is SeasonalSchedulePhase.IN_PAUSE:
            return await self._apply_seasonal_pause(execution_id, detail, request)
        return await self._apply_seasonal_resume(execution_id, detail, request, rule)

    async def _apply_seasonal_pause(
        self,
        execution_id: str,
        detail: ExecutionDetail,
        request: SeasonalScheduleApplyRequest,
    ) -> SeasonalScheduleResult:
        """在暂停窗口内只暂停 active 商品, 不覆盖任何既有暂停来源."""
        pause_key, _ = self._seasonal_action_keys(execution_id, request)
        if detail.status is ExecutionStatus.PAUSED:
            if detail.paused_by_inventory:
                message = "商品由库存规则暂停, 季节计划不接管该来源"
            elif self._latest_successful_pause_key(detail) == pause_key:
                message = "该商品已由当前季节计划暂停, 幂等跳过"
            else:
                message = "商品已被人工或其他季节计划暂停, 季节计划不覆盖该状态"
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.UNCHANGED,
                message=message,
            )
        if detail.status is not ExecutionStatus.ACTIVE:
            action = self._action_for_key(detail, pause_key)
            if action is not None and action.status in {
                ExecutionActionStatus.PENDING,
                ExecutionActionStatus.UNKNOWN,
            }:
                return SeasonalScheduleResult(
                    execution_id=execution_id,
                    execution_status=detail.status,
                    decision=SeasonalScheduleDecision.RECONCILING,
                    message="季节暂停结果未知, 请先对账, 不会自动重试",
                )
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.SKIPPED,
                message=f"执行任务当前状态为 {detail.status.value}, 已跳过",
            )

        try:
            updated = await self._pause_listing(
                execution_id,
                ExecutionActionRequest(idempotency_key=pause_key, actor=request.actor),
                audit_request_detail=f"季节计划 {request.schedule_key} 在窗口内请求暂停",
                safe_failure_message="平台明确拒绝季节暂停, 请核对商品状态后人工处理",
            )
        except PlatformNotConfiguredError:
            return self._seasonal_failed_result(
                execution_id, detail, "目标平台未配置可用连接器, 未执行季节计划"
            )
        except (InvalidExecutionStateError, IdempotencyConflictError):
            return self._seasonal_failed_result(
                execution_id, detail, "执行状态或季节计划动作键冲突, 未完成暂停"
            )
        return self._seasonal_action_result(
            execution_id,
            updated,
            pause_key,
            SeasonalScheduleDecision.PAUSED,
            ExecutionStatus.PAUSED,
            "季节计划已暂停商品并读回确认",
            "平台明确拒绝季节暂停, 请核对商品状态后人工处理",
            "季节暂停结果未知, 请先对账, 不会自动重试",
        )

    async def _apply_seasonal_resume(
        self,
        execution_id: str,
        detail: ExecutionDetail,
        request: SeasonalScheduleApplyRequest,
        rule: InventoryRuleConfig,
    ) -> SeasonalScheduleResult:
        """窗口结束后只恢复本计划暂停且仍满足库存安全条件的商品."""
        pause_key, resume_key = self._seasonal_action_keys(execution_id, request)
        if detail.status is ExecutionStatus.ACTIVE:
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.UNCHANGED,
                message="商品当前可售, 无需季节计划恢复",
            )
        if detail.status is not ExecutionStatus.PAUSED:
            action = self._action_for_key(detail, resume_key)
            if action is not None and action.status in {
                ExecutionActionStatus.PENDING,
                ExecutionActionStatus.UNKNOWN,
            }:
                return SeasonalScheduleResult(
                    execution_id=execution_id,
                    execution_status=detail.status,
                    decision=SeasonalScheduleDecision.RECONCILING,
                    message="季节恢复结果未知, 请先对账, 不会自动重试",
                )
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.SKIPPED,
                message=f"执行任务当前状态为 {detail.status.value}, 已跳过",
            )

        if detail.paused_by_inventory:
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.UNCHANGED,
                message="商品由库存规则暂停, 季节计划不代为恢复",
            )
        if self._latest_successful_pause_key(detail) != pause_key:
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.UNCHANGED,
                message="商品由人工或其他季节计划暂停, 当前计划不代为恢复",
            )
        if (
            rule.enabled
            and detail.inventory_quantity is not None
            and detail.inventory_quantity <= rule.threshold
        ):
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.UNCHANGED,
                message="库存规则已启用且库存仍不高于阈值, 暂不恢复",
            )

        try:
            updated = await self._resume_listing(
                execution_id,
                ExecutionActionRequest(idempotency_key=resume_key, actor=request.actor),
                audit_request_detail=f"季节计划 {request.schedule_key} 在窗口结束后请求恢复",
                safe_failure_message="平台明确拒绝季节恢复, 请核对商品状态后人工处理",
            )
        except PlatformNotConfiguredError:
            return self._seasonal_failed_result(
                execution_id, detail, "目标平台未配置可用连接器, 未执行季节计划"
            )
        except (InvalidExecutionStateError, IdempotencyConflictError):
            return self._seasonal_failed_result(
                execution_id, detail, "执行状态或季节计划动作键冲突, 未完成恢复"
            )
        return self._seasonal_action_result(
            execution_id,
            updated,
            resume_key,
            SeasonalScheduleDecision.RESUMED,
            ExecutionStatus.ACTIVE,
            "季节计划已恢复商品并读回确认",
            "平台明确拒绝季节恢复, 请核对商品状态后人工处理",
            "季节恢复结果未知, 请先对账, 不会自动重试",
        )

    @staticmethod
    def _seasonal_failed_result(
        execution_id: str,
        detail: ExecutionDetail,
        message: str,
    ) -> SeasonalScheduleResult:
        """把季节调用的本地冲突转换为不含底层异常的安全失败结果."""
        return SeasonalScheduleResult(
            execution_id=execution_id,
            execution_status=detail.status,
            decision=SeasonalScheduleDecision.FAILED,
            message=message,
        )

    @staticmethod
    def _seasonal_action_result(
        execution_id: str,
        detail: ExecutionDetail,
        action_key: str,
        success_decision: SeasonalScheduleDecision,
        success_status: ExecutionStatus,
        success_message: str,
        failed_message: str,
        reconciling_message: str,
    ) -> SeasonalScheduleResult:
        """依据固定动作键的落盘状态生成结论, 重复调用不会再次触发平台."""
        action = PlatformExecutionService._action_for_key(detail, action_key)
        if action is not None and action.status in {
            ExecutionActionStatus.PENDING,
            ExecutionActionStatus.UNKNOWN,
        }:
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.RECONCILING,
                message=reconciling_message,
            )
        if action is not None and action.status is ExecutionActionStatus.FAILED:
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.FAILED,
                message=failed_message,
            )
        if detail.status is success_status:
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=success_decision,
                message=success_message,
            )
        if action is not None and action.status is ExecutionActionStatus.SUCCEEDED:
            return SeasonalScheduleResult(
                execution_id=execution_id,
                execution_status=detail.status,
                decision=SeasonalScheduleDecision.UNCHANGED,
                message="季节动作已执行过, 后续状态变化不会被当前动作键重复覆盖",
            )
        return SeasonalScheduleResult(
            execution_id=execution_id,
            execution_status=detail.status,
            decision=SeasonalScheduleDecision.FAILED,
            message=failed_message,
        )

    @staticmethod
    def _action_for_key(
        detail: ExecutionDetail, idempotency_key: str
    ) -> ExecutionActionRecord | None:
        """按幂等键查找动作记录, 用于判断季节动作是否已成功、失败或待对账."""
        return next(
            (
                action
                for action in reversed(detail.actions)
                if action.idempotency_key == idempotency_key
            ),
            None,
        )

    @staticmethod
    def _latest_successful_pause_key(detail: ExecutionDetail) -> str | None:
        """返回最近一次成功暂停的幂等键, 防止季节计划接管其他来源的暂停."""
        return next(
            (
                action.idempotency_key
                for action in reversed(detail.actions)
                if action.action_type is ExecutionActionType.PAUSE
                and action.status is ExecutionActionStatus.SUCCEEDED
            ),
            None,
        )

    @staticmethod
    def _seasonal_action_keys(
        execution_id: str,
        request: SeasonalScheduleApplyRequest,
    ) -> tuple[str, str]:
        """由任务、计划与 UTC 窗口派生稳定暂停/恢复动作键, 保证同窗重放幂等."""
        window = (
            f"{execution_id}:{request.schedule_key}:"
            f"{request.starts_at.astimezone(UTC).isoformat()}:"
            f"{request.ends_at.astimezone(UTC).isoformat()}"
        )
        digest = sha256(window.encode()).hexdigest()[:32]
        return f"seasonal-pause-{digest}", f"seasonal-resume-{digest}"

    async def submit_listing(self, request: SubmitListingRequest) -> ExecutionDetail:
        """将审核通过的草稿提交到指定平台, 重复幂等键不会产生第二次外部写入."""
        existing = self._store.get_by_submission_key(request.idempotency_key)
        if existing is not None:
            if existing.listing_task_id != request.listing_task_id:
                raise IdempotencyConflictError("提交幂等键已用于其他审核任务")
            if existing.platform != request.platform:
                raise IdempotencyConflictError("提交幂等键已用于其他平台")
            return existing

        # 未配置目标连接器时必须在写入本地执行意图前失败, 不能留下假执行任务.
        adapter = self._adapter_for(request.platform)
        task = self._tasks.get_task(request.listing_task_id)
        if task.status != ListingTaskStatus.APPROVED or task.approved_version is None:
            raise InvalidExecutionStateError("只有审核通过并形成内部定稿的任务才能提交到平台")
        # 在落盘执行意图前完成白名单裁剪和校验, 参数错误不能留下虚假的外部执行记录.
        approved_payload = self._approved_payload(task)

        execution_id, action_id = self._store.create_execution(
            listing_task_id=task.id,
            listing_version=task.approved_version,
            sku=task.sku,
            platform=request.platform,
            idempotency_key=request.idempotency_key,
            actor=request.actor,
        )
        try:
            # 外部调用只有参数准备完成且本地意图已经提交后才发生.
            receipt = await adapter.submit_listing(
                operation_key=execution_id,
                draft=approved_payload,
            )
        except PlatformDefinitiveError as exc:
            return self._store.finish_action(
                execution_id=execution_id,
                action_id=action_id,
                status=ExecutionStatus.FAILED,
                action_status=ExecutionActionStatus.FAILED,
                event_type="submission_failed",
                actor=request.actor,
                detail=f"平台明确拒绝: {exc}",
                last_error=str(exc),
            )
        except Exception:
            # 超时、断线或未知异常都可能发生在平台落库之后, 绝不能盲目重试提交.
            return self._store.finish_action(
                execution_id=execution_id,
                action_id=action_id,
                status=ExecutionStatus.RECONCILING,
                action_status=ExecutionActionStatus.UNKNOWN,
                event_type="submission_unknown",
                actor=request.actor,
                detail="平台结果未知, 等待对账后再决定是否重试",
                last_error="平台响应超时或连接中断, 结果待对账",
            )
        return self._store.finish_action(
            execution_id=execution_id,
            action_id=action_id,
            status=self._execution_status(receipt.state),
            action_status=ExecutionActionStatus.SUCCEEDED,
            event_type="submission_confirmed",
            actor=request.actor,
            detail=f"平台已确认 {receipt.state}, 外部编号 {receipt.external_id}",
            external_id=receipt.external_id,
        )

    async def pause_listing(
        self, execution_id: str, request: ExecutionActionRequest
    ) -> ExecutionDetail:
        """暂停已上架商品; 已暂停时直接返回幂等结果."""
        return await self._pause_listing(execution_id, request)

    async def _pause_listing(
        self,
        execution_id: str,
        request: ExecutionActionRequest,
        *,
        retry_of: str | None = None,
        retry_reason: str | None = None,
        audit_request_detail: str | None = None,
        safe_failure_message: str | None = None,
    ) -> ExecutionDetail:
        """执行暂停; 显式重试写入原动作, 季节计划可覆盖为不含敏感信息的固定说明."""
        existing = self._idempotent_result(execution_id, ExecutionActionType.PAUSE, request)
        if existing is not None:
            return existing
        detail = self._store.get_execution(execution_id)
        if detail.status == ExecutionStatus.PAUSED:
            return detail
        external_id = self._require_external_id(detail)
        adapter = self._adapter_for(detail.platform)
        event_type = "retry_requested" if retry_of is not None else "pause_requested"
        request_detail = (
            audit_request_detail
            if audit_request_detail is not None
            else (
                f"重试失败的暂停动作 {retry_of[:8]}: {retry_reason}"
                if retry_of is not None
                else "运营请求暂停平台商品"
            )
        )
        action_id = self._store.begin_action(
            execution_id=execution_id,
            action_type=ExecutionActionType.PAUSE,
            idempotency_key=request.idempotency_key,
            actor=request.actor,
            allowed_status=ExecutionStatus.ACTIVE,
            next_status=ExecutionStatus.PAUSING,
            event_type=event_type,
            detail=request_detail,
        )
        try:
            receipt = await adapter.pause_listing(external_id)
        except PlatformDefinitiveError as exc:
            failure_message = (
                safe_failure_message
                if safe_failure_message is not None
                else f"暂停被明确拒绝: {exc}"
            )
            failure_error = safe_failure_message if safe_failure_message is not None else str(exc)
            return self._store.finish_action(
                execution_id=execution_id,
                action_id=action_id,
                status=ExecutionStatus.ACTIVE,
                action_status=ExecutionActionStatus.FAILED,
                event_type="pause_failed",
                actor=request.actor,
                detail=failure_message,
                last_error=failure_error,
            )
        except Exception:
            return self._store.finish_action(
                execution_id=execution_id,
                action_id=action_id,
                status=ExecutionStatus.RECONCILING,
                action_status=ExecutionActionStatus.UNKNOWN,
                event_type="pause_unknown",
                actor=request.actor,
                detail="暂停结果未知, 等待读回平台状态",
                last_error="平台响应超时或连接中断, 结果待对账",
            )
        return self._store.finish_action(
            execution_id=execution_id,
            action_id=action_id,
            status=ExecutionStatus.PAUSED,
            action_status=ExecutionActionStatus.SUCCEEDED,
            event_type="pause_confirmed",
            actor=request.actor,
            detail=f"平台已确认 {receipt.state}, 外部编号 {receipt.external_id}",
        )

    async def resume_listing(
        self, execution_id: str, request: ExecutionActionRequest
    ) -> ExecutionDetail:
        """恢复已暂停商品; 已 active 时直接返回幂等结果."""
        return await self._resume_listing(execution_id, request)

    async def _resume_listing(
        self,
        execution_id: str,
        request: ExecutionActionRequest,
        *,
        retry_of: str | None = None,
        retry_reason: str | None = None,
        audit_request_detail: str | None = None,
        safe_failure_message: str | None = None,
    ) -> ExecutionDetail:
        """执行恢复; 显式重试保留原失败记录, 季节计划使用固定脱敏失败说明."""
        existing = self._idempotent_result(execution_id, ExecutionActionType.RESUME, request)
        if existing is not None:
            return existing
        detail = self._store.get_execution(execution_id)
        if detail.status == ExecutionStatus.ACTIVE:
            return detail
        external_id = self._require_external_id(detail)
        adapter = self._adapter_for(detail.platform)
        event_type = "retry_requested" if retry_of is not None else "resume_requested"
        request_detail = (
            audit_request_detail
            if audit_request_detail is not None
            else (
                f"重试失败的恢复动作 {retry_of[:8]}: {retry_reason}"
                if retry_of is not None
                else "运营请求恢复平台商品"
            )
        )
        action_id = self._store.begin_action(
            execution_id=execution_id,
            action_type=ExecutionActionType.RESUME,
            idempotency_key=request.idempotency_key,
            actor=request.actor,
            allowed_status=ExecutionStatus.PAUSED,
            next_status=ExecutionStatus.RESUMING,
            event_type=event_type,
            detail=request_detail,
        )
        try:
            receipt = await adapter.resume_listing(external_id)
        except PlatformDefinitiveError as exc:
            failure_message = (
                safe_failure_message
                if safe_failure_message is not None
                else f"恢复被明确拒绝: {exc}"
            )
            failure_error = safe_failure_message if safe_failure_message is not None else str(exc)
            return self._store.finish_action(
                execution_id=execution_id,
                action_id=action_id,
                status=ExecutionStatus.PAUSED,
                action_status=ExecutionActionStatus.FAILED,
                event_type="resume_failed",
                actor=request.actor,
                detail=failure_message,
                last_error=failure_error,
            )
        except Exception:
            return self._store.finish_action(
                execution_id=execution_id,
                action_id=action_id,
                status=ExecutionStatus.RECONCILING,
                action_status=ExecutionActionStatus.UNKNOWN,
                event_type="resume_unknown",
                actor=request.actor,
                detail="恢复结果未知, 等待读回平台状态",
                last_error="平台响应超时或连接中断, 结果待对账",
            )
        resumed = self._store.finish_action(
            execution_id=execution_id,
            action_id=action_id,
            status=ExecutionStatus.ACTIVE,
            action_status=ExecutionActionStatus.SUCCEEDED,
            event_type="resume_confirmed",
            actor=request.actor,
            detail=f"平台已确认 {receipt.state}, 外部编号 {receipt.external_id}",
        )
        # 无论人工恢复还是补货恢复, 只要平台已确认 active, 就不再处于“库存规则暂停”.
        # 在统一出口清除标记, 避免人工恢复后页面仍把已可售商品统计为自动暂停.
        self._store.mark_paused_by_inventory(execution_id, False)
        return self._store.get_execution(resumed.id)

    async def retry_failed_action(
        self, execution_id: str, request: RetryExecutionRequest
    ) -> ExecutionDetail:
        """只重试平台已明确拒绝且无副作用的动作; 未知结果必须先对账.

        新的尝试追加动作和 retry_requested 审计, 原失败动作保持不变. 同一幂等键
        重复请求直接返回当前执行结果, 不会再次调用平台.
        """
        identity = self._store.get_action_identity(request.idempotency_key)
        if identity is not None:
            existing_execution_id, _ = identity
            if existing_execution_id != execution_id:
                raise IdempotencyConflictError("幂等键已用于其他执行任务或动作")
            return self._store.get_execution(execution_id)

        detail = self._store.get_execution(execution_id)
        retryable_action = detail.retryable_action
        if retryable_action is None:
            raise InvalidExecutionStateError("当前没有可重试的明确失败动作; 结果未知时必须先对账")
        retried = self._retried_action_record(detail, retryable_action)
        if retryable_action is ExecutionActionType.SUBMIT:
            return await self._retry_submission(detail, retried, request)
        action_request = ExecutionActionRequest(
            idempotency_key=request.idempotency_key,
            actor=request.actor,
        )
        if retryable_action is ExecutionActionType.PAUSE:
            return await self._pause_listing(
                execution_id,
                action_request,
                retry_of=retried.id,
                retry_reason=request.reason,
            )
        if retryable_action is ExecutionActionType.RESUME:
            return await self._resume_listing(
                execution_id,
                action_request,
                retry_of=retried.id,
                retry_reason=request.reason,
            )
        # 可重试类型只可能来自上面的白名单; 防御未来新增类型时绕过边界.
        raise InvalidExecutionStateError("该动作类型不允许直接重试")

    @staticmethod
    def _retried_action_record(
        detail: ExecutionDetail, retryable_action: ExecutionActionType
    ) -> ExecutionActionRecord:
        """找回本次要重试的原动作; 正常动作或未知结果不会进入这里."""
        for action in reversed(detail.actions):
            if action.action_type is not retryable_action:
                continue
            if retryable_action is ExecutionActionType.SUBMIT:
                if action.status in {
                    ExecutionActionStatus.FAILED,
                    ExecutionActionStatus.UNKNOWN,
                }:
                    return action
            elif action.status is ExecutionActionStatus.FAILED:
                return action
        raise InvalidExecutionStateError("找不到对应的已确认失败动作, 请刷新后重试")

    async def _retry_submission(
        self,
        detail: ExecutionDetail,
        retried: ExecutionActionRecord,
        request: RetryExecutionRequest,
    ) -> ExecutionDetail:
        """在同一个执行任务中重新提交; 仅允许原定稿仍有效且没有其他有效执行时重试."""
        if self._store.has_other_effective_execution(detail.id, detail.listing_task_id):
            raise InvalidExecutionStateError("该定稿已有其他有效执行任务, 不能重试旧失败任务")
        task = self._tasks.get_task(detail.listing_task_id)
        if (
            task.status != ListingTaskStatus.APPROVED
            or task.approved_version != detail.listing_version
        ):
            raise InvalidExecutionStateError("原定稿已不再处于可提交的批准版本")

        adapter = self._adapter_for(detail.platform)
        # 先校验并构造白名单载荷, 避免校验失败时留下悬空动作或误入未知对账.
        approved_payload = self._approved_payload(task)
        action_id = self._store.begin_action(
            execution_id=detail.id,
            action_type=ExecutionActionType.SUBMIT,
            idempotency_key=request.idempotency_key,
            actor=request.actor,
            allowed_status=ExecutionStatus.FAILED,
            next_status=ExecutionStatus.SUBMITTING,
            event_type="retry_requested",
            detail=f"重试失败的提交动作 {retried.id[:8]}: {request.reason}",
        )
        try:
            receipt = await adapter.submit_listing(
                operation_key=detail.id,
                draft=approved_payload,
            )
        except PlatformDefinitiveError as exc:
            return self._store.finish_action(
                execution_id=detail.id,
                action_id=action_id,
                status=ExecutionStatus.FAILED,
                action_status=ExecutionActionStatus.FAILED,
                event_type="submission_failed",
                actor=request.actor,
                detail=f"重试提交仍被平台明确拒绝: {exc}",
                last_error=str(exc),
            )
        except Exception:
            return self._store.finish_action(
                execution_id=detail.id,
                action_id=action_id,
                status=ExecutionStatus.RECONCILING,
                action_status=ExecutionActionStatus.UNKNOWN,
                event_type="submission_unknown",
                actor=request.actor,
                detail="重试提交结果未知, 等待对账后再决定是否继续",
                last_error="平台响应超时或连接中断, 结果待对账",
            )
        return self._store.finish_action(
            execution_id=detail.id,
            action_id=action_id,
            status=self._execution_status(receipt.state),
            action_status=ExecutionActionStatus.SUCCEEDED,
            event_type="submission_confirmed",
            actor=request.actor,
            detail=f"重试提交成功, 平台已确认 {receipt.state}, 外部编号 {receipt.external_id}",
            external_id=receipt.external_id,
        )

    async def reconcile(
        self, execution_id: str, request: ExecutionActionRequest
    ) -> ExecutionDetail:
        """对提交、暂停、恢复或中断中的命令读回平台真实状态."""
        existing = self._idempotent_result(execution_id, ExecutionActionType.RECONCILE, request)
        if existing is not None:
            return existing
        detail = self._store.get_execution(execution_id)
        uncertain = {
            ExecutionStatus.SUBMITTING,
            ExecutionStatus.PAUSING,
            ExecutionStatus.RESUMING,
            ExecutionStatus.RECONCILING,
        }
        if detail.status not in uncertain:
            raise InvalidExecutionStateError(
                f"执行任务当前状态为 {detail.status.value}, 不需要对账"
            )
        adapter = self._adapter_for(detail.platform)
        action_id = self._store.begin_action(
            execution_id=execution_id,
            action_type=ExecutionActionType.RECONCILE,
            idempotency_key=request.idempotency_key,
            actor=request.actor,
            allowed_status=detail.status,
            next_status=ExecutionStatus.RECONCILING,
            event_type="reconciliation_started",
            detail="开始向平台读回真实状态",
        )
        try:
            observation = await adapter.get_listing_state(
                operation_key=execution_id,
                external_id=detail.external_id,
            )
        except Exception as exc:
            return self._store.finish_action(
                execution_id=execution_id,
                action_id=action_id,
                status=ExecutionStatus.RECONCILING,
                action_status=ExecutionActionStatus.UNKNOWN,
                event_type="reconciliation_deferred",
                actor=request.actor,
                detail="平台仍无法读取, 保持待对账状态",
                last_error=str(exc),
            )
        if not observation.exists or observation.external_id is None or observation.state is None:
            return self._store.finish_action(
                execution_id=execution_id,
                action_id=action_id,
                status=ExecutionStatus.FAILED,
                action_status=ExecutionActionStatus.SUCCEEDED,
                event_type="reconciliation_completed",
                actor=request.actor,
                detail="平台确认不存在对应商品, 执行任务标记失败",
            )
        reconciled_status = (
            ExecutionStatus.ACTIVE if observation.state == "active" else ExecutionStatus.PAUSED
        )
        reconciled = self._store.finish_action(
            execution_id=execution_id,
            action_id=action_id,
            status=reconciled_status,
            action_status=ExecutionActionStatus.SUCCEEDED,
            event_type="reconciliation_completed",
            actor=request.actor,
            detail=f"对账确认平台状态为 {observation.state}, 外部编号 {observation.external_id}",
            external_id=observation.external_id,
        )
        if reconciled_status == ExecutionStatus.ACTIVE:
            self._store.mark_paused_by_inventory(execution_id, False)
            return self._store.get_execution(execution_id)
        return reconciled

    def _adapter_for(self, platform: str) -> PlatformAdapter:
        """按已持久化平台选择连接器, 未显式装配时返回固定 503 业务错误."""
        if platform == "sandbox":
            return self._adapter
        if platform == "shopify":
            if self._shopify_adapter is None:
                raise PlatformNotConfiguredError("Shopify 开发测试店连接器未配置")
            return self._shopify_adapter
        raise PlatformNotConfiguredError("目标平台未配置可用连接器")

    @staticmethod
    def _approved_payload(task: ListingTaskDetail) -> ApprovedListingPayload:
        """从已批准草稿复制最小白名单字段, 排除原文、事实依据和审核内部信息."""
        return PlatformExecutionService._approved_payload_from_draft(task.sku, task.draft)

    @staticmethod
    def _approved_payload_from_draft(sku: str, draft: ListingDraft) -> ApprovedListingPayload:
        """按现有平台白名单从 SKU 与草稿构造载荷, 供真实提交和只读预检共用."""
        return ApprovedListingPayload(
            sku=sku,
            title=draft.title.text,
            key_points=[item.text for item in draft.key_points],
            description=draft.description.text,
            search_terms=list(draft.search_terms),
            attributes=[
                ApprovedListingAttribute(name=item.name, value=item.value)
                for item in draft.attributes
            ],
        )

    @staticmethod
    def _execution_status(state: str) -> ExecutionStatus:
        """把适配器确认状态映射为执行任务主状态."""
        return ExecutionStatus.ACTIVE if state == "active" else ExecutionStatus.PAUSED

    def _idempotent_result(
        self,
        execution_id: str,
        action_type: ExecutionActionType,
        request: ExecutionActionRequest,
    ) -> ExecutionDetail | None:
        """检查动作幂等键, 同键同任务直接返回当前结果, 跨任务使用则拒绝."""
        identity = self._store.get_action_identity(request.idempotency_key)
        if identity is None:
            return None
        existing_execution_id, existing_type = identity
        if existing_execution_id != execution_id or existing_type is not action_type:
            raise IdempotencyConflictError("幂等键已用于其他执行任务或动作")
        return self._store.get_execution(execution_id)

    @staticmethod
    def _require_external_id(detail: ExecutionDetail) -> str:
        """暂停和恢复必须已有平台外部编号, 否则拒绝调用适配器."""
        if detail.external_id is None:
            raise InvalidExecutionStateError("执行任务尚无平台外部编号, 不能执行该动作")
        return detail.external_id
