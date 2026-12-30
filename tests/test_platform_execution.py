"""模拟平台执行底座测试: 审核门禁、幂等、暂停恢复、失败与未知结果对账."""

from pathlib import Path
from typing import Any

import httpx

from sellerflow.execution.errors import PlatformDefinitiveError, PlatformUnknownOutcomeError
from sellerflow.execution.models import PlatformReceipt
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.store import ExecutionStore
from sellerflow.listing.models import (
    DraftAttribute,
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingFact,
    ProductSource,
)
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app

SOURCE: dict[str, Any] = {
    "sku": "BTL-EXEC-001",
    "product_name": "Insulated Bottle",
    "target_marketplace": "amazon_us",
    "source_text": "品牌: ExampleBrand\n材质: 304 stainless steel",
}


def make_content() -> GeneratedListingContent:
    """构造可通过事实核验的最小英文草稿."""
    return GeneratedListingContent(
        facts=[
            ListingFact(field="brand", value="ExampleBrand", evidence="品牌: ExampleBrand"),
            ListingFact(
                field="material", value="304 stainless steel", evidence="材质: 304 stainless steel"
            ),
        ],
        draft=ListingDraft(
            title=GroundedText(text="ExampleBrand Stainless Steel Bottle", source_fields=["brand"]),
            key_points=[
                GroundedText(text="Made with 304 stainless steel.", source_fields=["material"])
            ],
            description=GroundedText(text="A stainless steel bottle.", source_fields=["material"]),
            search_terms=["stainless steel bottle"],
            attributes=[
                DraftAttribute(
                    name="material", value="304 stainless steel", source_fields=["material"]
                )
            ],
        ),
    )


class FakeGenerator:
    """返回固定草稿的模拟模型, 不访问真实模型服务."""

    @property
    def model_name(self) -> str:
        """返回固定模型名."""
        return "fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """忽略输入并返回可核验草稿."""
        del source
        return make_content()


def build_app(tmp_path: Path, adapter: SandboxPlatformAdapter | None = None) -> Any:
    """构造使用临时数据库和指定平台适配器的测试应用."""
    database = tmp_path / "execution-test.db"
    return create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=adapter or SandboxPlatformAdapter(),
        auth_enabled=False,
    )


async def request(
    app: Any,
    method: str,
    path: str,
    json: dict[str, Any] | None = None,
    params: dict[str, str | int] | None = None,
) -> httpx.Response:
    """通过内存 ASGI 客户端发送请求."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path, json=json, params=params)


async def approved_task(app: Any) -> str:
    """创建并审核通过一条上架任务, 返回任务编号."""
    created = await request(app, "POST", "/api/v1/listing-drafts", SOURCE)
    assert created.status_code == 200
    task_id = str(created.json()["id"])
    approved = await request(
        app,
        "POST",
        f"/api/v1/listing-drafts/{task_id}/review",
        {"action": "approve", "reviewer_name": "主管"},
    )
    assert approved.status_code == 200
    return task_id


async def test_only_approved_listing_can_submit_and_submission_is_idempotent(
    tmp_path: Path,
) -> None:
    """未批准草稿被拒绝; 批准后提交产生一次模拟效果, 重复幂等键不再写入."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    task_id = await approved_task(app)
    payload = {"listing_task_id": task_id, "idempotency_key": "submit-001", "actor": "运营小王"}

    first = await request(app, "POST", "/api/v1/executions/listings", payload)
    second = await request(app, "POST", "/api/v1/executions/listings", payload)

    assert first.status_code == 200
    assert first.json()["status"] == "active"
    assert first.json()["external_id"].startswith("sandbox-BTL-EXEC-001-")
    assert second.json()["id"] == first.json()["id"]
    assert adapter.effect_count == 1
    assert [event["event_type"] for event in first.json()["events"]] == [
        "submission_requested",
        "submission_confirmed",
    ]


async def test_unapproved_task_is_rejected(tmp_path: Path) -> None:
    """待审核任务不能绕过人工批准直接提交平台."""
    app = build_app(tmp_path)
    created = await request(app, "POST", "/api/v1/listing-drafts", SOURCE)
    task_id = created.json()["id"]
    refused = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "blocked-1", "actor": "运营小王"},
    )
    assert refused.status_code == 409
    assert "审核通过" in refused.json()["detail"]


async def test_pause_and_resume_confirm_platform_state(tmp_path: Path) -> None:
    """暂停与恢复先调用平台再确认状态, 重复暂停不产生第二次效果."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    task_id = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "sub-flow", "actor": "运营"},
    )
    execution_id = submitted.json()["id"]
    pause_body = {"idempotency_key": "pause-1", "actor": "运营"}

    paused = await request(app, "POST", f"/api/v1/executions/{execution_id}/pause", pause_body)
    repeated = await request(app, "POST", f"/api/v1/executions/{execution_id}/pause", pause_body)
    resumed = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/resume",
        {"idempotency_key": "resume-1", "actor": "运营"},
    )

    assert paused.json()["status"] == "paused"
    assert repeated.json()["id"] == paused.json()["id"]
    assert resumed.json()["status"] == "active"
    assert adapter.effect_count == 3
    assert [action["action_type"] for action in resumed.json()["actions"]] == [
        "submit_listing",
        "pause_listing",
        "resume_listing",
    ]


class AmbiguousPauseAdapter(SandboxPlatformAdapter):
    """平台已经生效但响应丢失的故障适配器."""

    async def pause_listing(self, external_id: str) -> PlatformReceipt:
        """先实际暂停, 再模拟连接中断让调用方无法得知结果."""
        await super().pause_listing(external_id)
        raise PlatformUnknownOutcomeError("连接在平台生效后中断")


async def test_unknown_outcome_reconciles_without_blind_retry(tmp_path: Path) -> None:
    """暂停响应丢失后进入待对账, 对账读回 paused 而不重复发送暂停命令."""
    adapter = AmbiguousPauseAdapter()
    app = build_app(tmp_path, adapter)
    task_id = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "sub-unknown", "actor": "运营"},
    )
    execution_id = submitted.json()["id"]
    outcome = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "pause-unknown", "actor": "运营"},
    )
    assert outcome.json()["status"] == "reconciling"
    assert outcome.json()["actions"][-1]["status"] == "unknown"
    effects_before_reconcile = adapter.effect_count

    reconciled = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/reconcile",
        {"idempotency_key": "reconcile-1", "actor": "主管"},
    )

    assert reconciled.json()["status"] == "paused"
    assert adapter.effect_count == effects_before_reconcile
    assert reconciled.json()["events"][-1]["event_type"] == "reconciliation_completed"
    assert "paused" in reconciled.json()["events"][-1]["detail"]


class AmbiguousSubmitAdapter(SandboxPlatformAdapter):
    """平台已创建商品但响应丢失的故障适配器."""

    async def submit_listing(self, *, operation_key: str, sku: str, title: str) -> PlatformReceipt:
        """先创建模拟商品, 再抛出未知结果异常."""
        await super().submit_listing(operation_key=operation_key, sku=sku, title=title)
        raise PlatformUnknownOutcomeError("提交响应丢失")


async def test_unknown_submission_reconciles_by_operation_key(tmp_path: Path) -> None:
    """提交响应丢失时先用任务操作键找回外部编号, 确认成功而不重复创建."""
    adapter = AmbiguousSubmitAdapter()
    app = build_app(tmp_path, adapter)
    task_id = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "submit-unknown", "actor": "运营"},
    )
    assert submitted.json()["status"] == "reconciling"
    assert submitted.json()["external_id"] is None
    execution_id = submitted.json()["id"]

    reconciled = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/reconcile",
        {"idempotency_key": "reconcile-submit", "actor": "运营"},
    )

    assert reconciled.json()["status"] == "active"
    assert reconciled.json()["external_id"] is not None
    assert adapter.effect_count == 1


class RejectPauseAdapter(SandboxPlatformAdapter):
    """明确拒绝暂停且不产生平台效果的适配器."""

    async def pause_listing(self, external_id: str) -> PlatformReceipt:
        """模拟平台永久拒绝暂停."""
        raise PlatformDefinitiveError("商品状态不允许暂停")


async def test_definitive_pause_failure_restores_active_and_records_error(tmp_path: Path) -> None:
    """平台明确拒绝暂停时保持 active, 动作标记失败并留下中文错误."""
    app = build_app(tmp_path, RejectPauseAdapter())
    task_id = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "sub-reject", "actor": "运营"},
    )
    execution_id = submitted.json()["id"]
    failed = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "pause-reject", "actor": "运营"},
    )
    assert failed.json()["status"] == "active"
    assert failed.json()["actions"][-1]["status"] == "failed"
    assert failed.json()["last_error"] == "商品状态不允许暂停"


async def test_list_and_idempotency_conflict(tmp_path: Path) -> None:
    """执行列表可查询; 同一幂等键用于不同动作返回 409."""
    app = build_app(tmp_path)
    task_id = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "shared-key", "actor": "运营"},
    )
    execution_id = submitted.json()["id"]
    listing = await request(app, "GET", "/api/v1/executions")
    conflict = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "shared-key", "actor": "运营"},
    )
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == execution_id
    assert conflict.status_code == 409


async def active_execution(app: Any) -> str:
    """创建已批准任务并提交到模拟平台, 返回 active 执行编号."""
    task_id = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "sub-inventory", "actor": "运营"},
    )
    return str(submitted.json()["id"])


async def test_zero_inventory_auto_pauses_and_restock_resumes(tmp_path: Path) -> None:
    """库存归零触发规则暂停, 补货后只恢复由库存规则暂停的商品."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)

    depleted = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 0, "idempotency_key": "stock-zero", "actor": "ERP同步"},
    )
    restocked = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 30, "idempotency_key": "stock-thirty", "actor": "ERP同步"},
    )

    assert depleted.json()["status"] == "paused"
    assert depleted.json()["inventory_quantity"] == 0
    assert depleted.json()["paused_by_inventory"] is True
    assert depleted.json()["actions"][-1]["actor"] == "库存规则引擎"
    assert restocked.json()["status"] == "active"
    assert restocked.json()["inventory_quantity"] == 30
    assert restocked.json()["paused_by_inventory"] is False
    assert adapter.effect_count == 3


async def test_manual_pause_is_not_auto_resumed_by_inventory(tmp_path: Path) -> None:
    """人工暂停的商品即使补货也保持暂停, 避免自动化越权覆盖人的决定."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)
    await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "manual-pause", "actor": "运营"},
    )
    restocked = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 50, "idempotency_key": "manual-stock", "actor": "ERP同步"},
    )
    assert restocked.json()["status"] == "paused"
    assert restocked.json()["paused_by_inventory"] is False
    assert restocked.json()["inventory_quantity"] == 50
    assert adapter.effect_count == 2


async def test_manual_resume_clears_inventory_pause_source(tmp_path: Path) -> None:
    """库存规则暂停后由运营手工恢复时, 必须清除规则暂停来源, 避免总览继续统计为自动暂停."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)
    depleted = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 0, "idempotency_key": "manual-resume-stock", "actor": "ERP同步"},
    )
    assert depleted.json()["status"] == "paused"
    assert depleted.json()["paused_by_inventory"] is True

    resumed = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/resume",
        {"idempotency_key": "manual-resume", "actor": "运营"},
    )

    assert resumed.status_code == 200
    assert resumed.json()["status"] == "active"
    assert resumed.json()["paused_by_inventory"] is False
    assert resumed.json()["inventory_quantity"] == 0


async def test_inventory_rule_versions_drive_threshold_and_appear_in_audit(
    tmp_path: Path,
) -> None:
    """规则版本采用乐观并发和幂等更新, 新阈值真实影响库存动作并进入统一审计."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)

    initial = await request(app, "GET", "/api/v1/inventory-rules/sandbox-low-stock-pause")
    assert initial.status_code == 200
    assert initial.json()["current"]["version"] == 1
    assert initial.json()["current"]["enabled"] is True
    assert initial.json()["current"]["threshold"] == 0

    update_payload = {
        "expected_version": 1,
        "enabled": True,
        "threshold": 2,
        "actor": "运营主管",
        "reason": "低库存预警阈值调整为 2",
        "idempotency_key": "rule-threshold-2",
    }
    updated = await request(
        app,
        "PUT",
        "/api/v1/inventory-rules/sandbox-low-stock-pause",
        update_payload,
    )
    assert updated.status_code == 200
    assert updated.json()["current"]["version"] == 2
    assert updated.json()["current"]["threshold"] == 2
    assert [item["version"] for item in updated.json()["history"]] == [2, 1]

    low_stock = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 2, "idempotency_key": "threshold-low", "actor": "ERP同步"},
    )
    assert low_stock.json()["status"] == "paused"
    assert low_stock.json()["paused_by_inventory"] is True
    restocked = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 3, "idempotency_key": "threshold-restock", "actor": "ERP同步"},
    )
    assert restocked.json()["status"] == "active"
    assert restocked.json()["paused_by_inventory"] is False

    audit = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"domain": "rules", "limit": 100},
    )
    assert audit.status_code == 200
    assert audit.json()["total"] == 2
    latest_rule_event = audit.json()["items"][0]
    assert latest_rule_event["event_type"] == "rule_updated"
    assert latest_rule_event["actor"] == "运营主管"
    assert "触发阈值 2" in latest_rule_event["detail"]
    assert "低库存预警阈值调整为 2" in latest_rule_event["detail"]

    # 网络重试复用幂等键必须返回原版本, 即使调用方仍携带旧的预期版本号.
    replay = await request(
        app,
        "PUT",
        "/api/v1/inventory-rules/sandbox-low-stock-pause",
        update_payload,
    )
    assert replay.status_code == 200
    assert replay.json()["current"]["version"] == 2
    assert len(replay.json()["history"]) == 2

    stale = await request(
        app,
        "PUT",
        "/api/v1/inventory-rules/sandbox-low-stock-pause",
        {**update_payload, "threshold": 5, "idempotency_key": "stale-update"},
    )
    assert stale.status_code == 409
    assert "请刷新后再提交" in stale.json()["detail"]

    disabled = await request(
        app,
        "PUT",
        "/api/v1/inventory-rules/sandbox-low-stock-pause",
        {
            "expected_version": 2,
            "enabled": False,
            "threshold": 2,
            "actor": "运营主管",
            "reason": "暂停自动动作进行演练",
            "idempotency_key": "rule-disable",
        },
    )
    assert disabled.status_code == 200
    assert disabled.json()["current"]["enabled"] is False
    unchanged = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 0, "idempotency_key": "disabled-rule-stock", "actor": "ERP同步"},
    )
    assert unchanged.json()["status"] == "active"
    assert unchanged.json()["inventory_quantity"] == 0
    assert adapter.effect_count == 3


async def test_duplicate_inventory_event_does_not_repeat_rule_action(tmp_path: Path) -> None:
    """同一库存幂等键重试不重复暂停, 不产生第二个规则动作或平台效果."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)
    payload = {"quantity": 0, "idempotency_key": "same-stock-event", "actor": "ERP同步"}
    first = await request(app, "POST", f"/api/v1/executions/{execution_id}/inventory", payload)
    second = await request(app, "POST", f"/api/v1/executions/{execution_id}/inventory", payload)
    assert first.json()["status"] == "paused"
    assert second.json()["status"] == "paused"
    assert len(first.json()["actions"]) == len(second.json()["actions"]) == 2
    assert adapter.effect_count == 2


async def test_batch_inventory_applies_rules_skips_unknown_and_manual_pause(tmp_path: Path) -> None:
    """批量清单自动暂停已知 SKU, 跳过未知/归属不唯一 SKU, 并保护人工暂停."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)
    payload = {
        "idempotency_key": "erp-sync-001",
        "actor": "ERP同步",
        "items": [
            {"sku": "BTL-EXEC-001", "quantity": 0},
            {"sku": "UNKNOWN-SKU", "quantity": 5},
        ],
    }
    response = await request(app, "POST", "/api/v1/executions/inventory/batch", payload)
    results = response.json()["results"]
    assert results[0]["decision"] == "auto_paused"
    assert results[0]["execution_id"] == execution_id
    assert results[0]["execution_status"] == "paused"
    assert results[1]["decision"] == "skipped"
    assert "没有找到" in results[1]["message"]
    resumed = await request(
        app,
        "POST",
        "/api/v1/executions/inventory/batch",
        {
            "idempotency_key": "erp-sync-002",
            "actor": "ERP同步",
            "items": [{"sku": "BTL-EXEC-001", "quantity": 12}],
        },
    )
    assert resumed.json()["results"][0]["decision"] == "auto_resumed"
    assert resumed.json()["results"][0]["execution_status"] == "active"
    assert adapter.effect_count == 3


async def test_batch_skips_ambiguous_sku_and_preserves_manual_pause(tmp_path: Path) -> None:
    """同 SKU 多个有效执行任务时跳过; 人工暂停的商品补货也保持不变."""
    app = build_app(tmp_path)
    task_id = await approved_task(app)
    for key in ("batch-sub-1", "batch-sub-2"):
        await request(
            app,
            "POST",
            "/api/v1/executions/listings",
            {"listing_task_id": task_id, "idempotency_key": key, "actor": "运营"},
        )
    ambiguous = await request(
        app,
        "POST",
        "/api/v1/executions/inventory/batch",
        {
            "idempotency_key": "batch-ambiguous",
            "actor": "ERP同步",
            "items": [{"sku": "BTL-EXEC-001", "quantity": 0}],
        },
    )
    assert ambiguous.json()["results"][0]["decision"] == "skipped"
    assert "不唯一" in ambiguous.json()["results"][0]["message"]

    single_app = build_app(tmp_path / "manual")
    execution_id = await active_execution(single_app)
    await request(
        single_app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "manual-pause-batch", "actor": "运营"},
    )
    manual = await request(
        single_app,
        "POST",
        "/api/v1/executions/inventory/batch",
        {
            "idempotency_key": "batch-manual",
            "actor": "ERP同步",
            "items": [{"sku": "BTL-EXEC-001", "quantity": 20}],
        },
    )
    assert manual.json()["results"][0]["decision"] == "unchanged"
    assert manual.json()["results"][0]["execution_status"] == "paused"
