"""模拟平台执行底座测试: 审核门禁、幂等、暂停恢复、失败与未知结果对账."""

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from sellerflow.auth.models import ROLE_PERMISSIONS, Permission, Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution.errors import PlatformDefinitiveError, PlatformUnknownOutcomeError
from sellerflow.execution.models import ApprovedListingPayload, PlatformReceipt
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


def build_app(
    tmp_path: Path,
    adapter: SandboxPlatformAdapter | None = None,
    *,
    database: Path | None = None,
    auth_enabled: bool = False,
) -> Any:
    """构造使用临时数据库和指定平台适配器的测试应用."""
    database_path = database if database is not None else tmp_path / "execution-test.db"
    return create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database_path),
        execution_store=ExecutionStore(database_path),
        platform_adapter=adapter or SandboxPlatformAdapter(),
        auth_enabled=auth_enabled,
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


def set_execution_timestamps(database: Path, timestamps: dict[str, str]) -> None:
    """直接调整测试库中的更新时间, 用于确定性地验证列表排序."""
    with sqlite3.connect(database) as connection:
        for execution_id, updated_at in timestamps.items():
            connection.execute(
                "UPDATE platform_executions SET updated_at = ? WHERE id = ?",
                (updated_at, execution_id),
            )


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

    async def submit_listing(
        self,
        *,
        operation_key: str,
        draft: ApprovedListingPayload,
    ) -> PlatformReceipt:
        """先创建模拟商品, 再抛出未知结果异常."""
        await super().submit_listing(operation_key=operation_key, draft=draft)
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


async def test_empty_execution_list_returns_explicit_empty_page(tmp_path: Path) -> None:
    """空数据库查询返回空列表和零总数, 不伪造任何执行记录."""
    app = build_app(tmp_path)

    response = await request(app, "GET", "/api/v1/executions")

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


async def test_execution_list_filters_by_platform_and_status_with_filtered_total(
    tmp_path: Path,
) -> None:
    """平台、状态及组合筛选都返回过滤后的总数和分页结果, 不泄露商品原文."""
    database = tmp_path / "execution-list-filter.db"
    app = build_app(tmp_path, FailOnceSubmitAdapter(), database=database)

    failed_task = await approved_task(app)
    failed = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": failed_task, "idempotency_key": "list-filter-failed", "actor": "运营"},
    )
    assert failed.json()["status"] == "failed"
    failed_id = str(failed.json()["id"])

    active_task = await approved_task(app)
    active = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": active_task, "idempotency_key": "list-filter-active", "actor": "运营"},
    )
    assert active.json()["status"] == "active"
    active_id = str(active.json()["id"])

    paused_task = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": paused_task, "idempotency_key": "list-filter-paused", "actor": "运营"},
    )
    paused_id = str(submitted.json()["id"])
    paused = await request(
        app,
        "POST",
        f"/api/v1/executions/{paused_id}/pause",
        {"idempotency_key": "list-filter-pause", "actor": "运营"},
    )
    assert paused.json()["status"] == "paused"
    set_execution_timestamps(
        database,
        {
            failed_id: "2026-12-30T10:00:00+00:00",
            active_id: "2026-12-30T11:00:00+00:00",
            paused_id: "2026-12-30T12:00:00+00:00",
        },
    )

    all_page = await request(app, "GET", "/api/v1/executions", params={"limit": 2, "offset": 1})
    assert all_page.status_code == 200
    assert all_page.json()["total"] == 3
    assert [item["id"] for item in all_page.json()["items"]] == [active_id, failed_id]
    serialized = json.dumps(all_page.json(), ensure_ascii=False)
    assert str(SOURCE["source_text"]) not in serialized
    assert "source_text" not in serialized

    sandbox = await request(app, "GET", "/api/v1/executions", params={"platform": "sandbox"})
    assert sandbox.json()["total"] == 3
    assert [item["id"] for item in sandbox.json()["items"]] == [
        paused_id,
        active_id,
        failed_id,
    ]

    shopify = await request(app, "GET", "/api/v1/executions", params={"platform": "shopify"})
    assert shopify.json()["total"] == 0
    assert shopify.json()["items"] == []

    failed_filter = await request(app, "GET", "/api/v1/executions", params={"status": "failed"})
    assert failed_filter.json()["total"] == 1
    assert [item["id"] for item in failed_filter.json()["items"]] == [failed_id]

    combined = await request(
        app,
        "GET",
        "/api/v1/executions",
        params={"platform": "sandbox", "status": "paused", "limit": 1, "offset": 0},
    )
    assert combined.json()["total"] == 1
    assert [item["id"] for item in combined.json()["items"]] == [paused_id]

    cross_platform = await request(
        app,
        "GET",
        "/api/v1/executions",
        params={"platform": "shopify", "status": "active"},
    )
    assert cross_platform.json()["total"] == 0
    assert cross_platform.json()["items"] == []


async def test_execution_list_orders_by_updated_at_then_id_desc(tmp_path: Path) -> None:
    """更新时间相同时按执行编号倒序, 更新时间不同时最近更新排在最前."""
    database = tmp_path / "execution-list-order.db"
    app = build_app(tmp_path, database=database)
    first_task = await approved_task(app)
    second_task = await approved_task(app)
    first = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": first_task, "idempotency_key": "order-first", "actor": "运营"},
    )
    second = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": second_task, "idempotency_key": "order-second", "actor": "运营"},
    )
    first_id = str(first.json()["id"])
    second_id = str(second.json()["id"])
    tied_timestamp = "2026-12-30T12:00:00+00:00"
    set_execution_timestamps(database, {first_id: tied_timestamp, second_id: tied_timestamp})

    tied = await request(app, "GET", "/api/v1/executions")

    expected_tied = sorted([first_id, second_id], reverse=True)
    assert [item["id"] for item in tied.json()["items"]] == expected_tied

    newer, older = expected_tied
    set_execution_timestamps(
        database,
        {
            newer: "2026-12-30T13:00:00+00:00",
            older: "2026-12-30T11:00:00+00:00",
        },
    )
    ordered = await request(app, "GET", "/api/v1/executions")
    assert [item["id"] for item in ordered.json()["items"]] == [newer, older]


async def test_execution_list_rejects_invalid_filter_and_pagination(tmp_path: Path) -> None:
    """非法平台、状态、分页边界统一返回 422, 不静默退回默认范围."""
    app = build_app(tmp_path)
    invalid_queries: list[dict[str, str | int]] = [
        {"platform": "amazon"},
        {"platform": ""},
        {"status": "unknown"},
        {"status": ""},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 10_001},
        # 超出 SQLite 64 位整数范围的值也必须在参数校验阶段拒绝, 不能落入存储层返回 500.
        {"offset": "9" * 40},
    ]

    for params in invalid_queries:
        response = await request(app, "GET", "/api/v1/executions", params=params)
        assert response.status_code == 422, params
        assert isinstance(response.json()["detail"], list)


async def test_execution_list_accepts_exact_pagination_limits(tmp_path: Path) -> None:
    """分页上限本身应被接受, 空库返回显式空页并原样回显 limit 与 offset."""
    app = build_app(tmp_path)

    response = await request(
        app,
        "GET",
        "/api/v1/executions",
        params={"limit": 100, "offset": 10_000},
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "limit": 100,
        "offset": 10_000,
    }


async def test_execution_list_requires_authentication_and_read_permission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """匿名返回固定 401, 缺少执行读取权限返回固定 403, 审计员可按筛选查询."""
    database = tmp_path / "execution-list-auth.db"
    setup_app = build_app(tmp_path, database=database)
    task_id = await approved_task(setup_app)
    submitted = await request(
        setup_app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "list-auth-submit", "actor": "运营"},
    )
    execution_id = str(submitted.json()["id"])

    auth = AuthStore(database)
    auth.create_user("list-auditor", "只读审计", "correct-horse-battery", Role.AUDITOR)
    auth.create_user("list-operator", "库存运营", "correct-horse-battery", Role.OPERATOR)
    app = build_app(tmp_path, database=database, auth_enabled=True)

    anonymous = await request(app, "GET", "/api/v1/executions", params={"platform": "sandbox"})
    assert anonymous.status_code == 401
    assert anonymous.json() == {"detail": "请先登录"}

    auditor = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    try:
        login = await auditor.post(
            "/api/v1/auth/login",
            json={"username": "list-auditor", "password": "correct-horse-battery"},
        )
        assert login.status_code == 200
        allowed = await auditor.get(
            "/api/v1/executions", params={"platform": "sandbox", "status": "active"}
        )
        assert allowed.status_code == 200
        assert allowed.json()["total"] == 1
        assert allowed.json()["items"][0]["id"] == execution_id
    finally:
        await auditor.aclose()

    monkeypatch.setitem(
        ROLE_PERMISSIONS,
        Role.OPERATOR,
        ROLE_PERMISSIONS[Role.OPERATOR] - {Permission.EXECUTION_READ},
    )
    operator = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    try:
        login = await operator.post(
            "/api/v1/auth/login",
            json={"username": "list-operator", "password": "correct-horse-battery"},
        )
        assert login.status_code == 200
        forbidden = await operator.get("/api/v1/executions", params={"platform": "sandbox"})
        assert forbidden.status_code == 403
        assert forbidden.json() == {"detail": "当前角色 operator 无权执行此操作"}
    finally:
        await operator.aclose()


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


class FailOnceSubmitAdapter(SandboxPlatformAdapter):
    """第一次明确拒绝提交且不产生副作用, 第二次才真正创建模拟商品."""

    attempts = 0

    async def submit_listing(
        self,
        *,
        operation_key: str,
        draft: ApprovedListingPayload,
    ) -> PlatformReceipt:
        """模拟平台瞬态拒绝, 用于验证同任务重试不会重复创建商品."""
        self.attempts += 1
        if self.attempts == 1:
            raise PlatformDefinitiveError("平台临时校验失败")
        return await super().submit_listing(operation_key=operation_key, draft=draft)


async def test_failed_submission_retries_in_same_execution_with_audit(tmp_path: Path) -> None:
    """明确失败的提交可在原任务内重试, 同幂等键重复请求不会再次调用平台."""
    adapter = FailOnceSubmitAdapter()
    app = build_app(tmp_path, adapter)
    task_id = await approved_task(app)
    failed = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "submit-failed", "actor": "运营"},
    )
    execution_id = failed.json()["id"]
    assert failed.json()["status"] == "failed"
    assert failed.json()["retryable_action"] == "submit_listing"
    assert adapter.effect_count == 0

    retry_payload = {
        "idempotency_key": "submit-retry-1",
        "actor": "运营",
        "reason": "已确认平台未创建商品并修复临时校验条件",
    }
    retried = await request(app, "POST", f"/api/v1/executions/{execution_id}/retry", retry_payload)
    assert retried.status_code == 200
    assert retried.json()["id"] == execution_id
    assert retried.json()["status"] == "active"
    assert retried.json()["retryable_action"] is None
    assert retried.json()["external_id"].startswith("sandbox-BTL-EXEC-001-")
    assert [action["status"] for action in retried.json()["actions"]] == [
        "failed",
        "succeeded",
    ]
    assert adapter.effect_count == 1
    retry_event = next(
        event for event in retried.json()["events"] if event["event_type"] == "retry_requested"
    )
    assert "重试失败的提交动作" in retry_event["detail"]
    assert "已确认平台未创建商品" in retry_event["detail"]

    replay = await request(app, "POST", f"/api/v1/executions/{execution_id}/retry", retry_payload)
    assert replay.status_code == 200
    assert len(replay.json()["actions"]) == 2
    assert adapter.effect_count == 1
    invalid_reason = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/retry",
        {"idempotency_key": "submit-retry-short", "actor": "运营", "reason": "短"},
    )
    assert invalid_reason.status_code == 422
    not_retryable = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/retry",
        {
            "idempotency_key": "submit-retry-after-success",
            "actor": "运营",
            "reason": "成功任务不应再次重试",
        },
    )
    assert not_retryable.status_code == 409

    audit = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"event_type": "retry_requested"},
    )
    assert audit.json()["total"] == 1
    assert audit.json()["items"][0]["summary"] == "重试明确失败的平台动作"
    assert audit.json()["items"][0]["actor"] == "运营"


async def test_old_failed_submission_cannot_retry_after_replacement_execution(
    tmp_path: Path,
) -> None:
    """失败任务之后又创建了新的有效执行时, 重试旧任务必须被拒绝以防重复商品."""
    adapter = FailOnceSubmitAdapter()
    app = build_app(tmp_path, adapter)
    task_id = await approved_task(app)
    old = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "old-failed", "actor": "运营"},
    )
    replacement = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": "new-attempt", "actor": "运营"},
    )
    assert replacement.json()["status"] == "active"
    rejected = await request(
        app,
        "POST",
        f"/api/v1/executions/{old.json()['id']}/retry",
        {
            "idempotency_key": "late-retry",
            "actor": "运营",
            "reason": "旧任务不能与新的有效执行重复",
        },
    )
    assert rejected.status_code == 409
    assert "其他有效执行" in rejected.json()["detail"]
    assert adapter.effect_count == 1


class FailOncePauseAdapter(SandboxPlatformAdapter):
    """第一次明确拒绝暂停, 第二次允许暂停成功."""

    pause_attempts = 0

    async def pause_listing(self, external_id: str) -> PlatformReceipt:
        """模拟暂停校验条件已恢复后再次执行."""
        self.pause_attempts += 1
        if self.pause_attempts == 1:
            raise PlatformDefinitiveError("暂停条件暂不满足")
        return await super().pause_listing(external_id)


async def test_failed_pause_retries_as_new_action_and_keeps_original(tmp_path: Path) -> None:
    """暂停明确失败后保留 active 和失败动作, 重试成功追加第二条暂停动作."""
    adapter = FailOncePauseAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)
    failed = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "pause-failed", "actor": "运营"},
    )
    assert failed.json()["status"] == "active"
    assert failed.json()["retryable_action"] == "pause_listing"
    assert failed.json()["actions"][-1]["status"] == "failed"

    retried = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/retry",
        {
            "idempotency_key": "pause-retry",
            "actor": "主管",
            "reason": "平台暂停条件已恢复",
        },
    )
    assert retried.status_code == 200
    assert retried.json()["status"] == "paused"
    assert retried.json()["retryable_action"] is None
    assert [action["status"] for action in retried.json()["actions"][-2:]] == [
        "failed",
        "succeeded",
    ]
    assert adapter.effect_count == 2
    retry_event = next(
        event for event in retried.json()["events"] if event["event_type"] == "retry_requested"
    )
    assert "重试失败的暂停动作" in retry_event["detail"]


async def test_repeated_definitive_failure_keeps_retry_available(tmp_path: Path) -> None:
    """重试仍被平台明确拒绝时保持 active, 保留两次失败动作并允许继续修复后重试."""
    adapter = RejectPauseAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)
    await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "pause-reject-first", "actor": "运营"},
    )
    again = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/retry",
        {
            "idempotency_key": "pause-reject-retry",
            "actor": "主管",
            "reason": "再次核对平台条件后尝试暂停",
        },
    )
    assert again.status_code == 200
    assert again.json()["status"] == "active"
    assert again.json()["retryable_action"] == "pause_listing"
    assert again.json()["last_error"] == "商品状态不允许暂停"
    assert [action["status"] for action in again.json()["actions"][-2:]] == [
        "failed",
        "failed",
    ]
    # 第一次提交创建一个商品, 两次被明确拒绝的暂停都没有产生平台效果.
    assert adapter.effect_count == 1


async def test_unknown_pause_cannot_skip_reconciliation(tmp_path: Path) -> None:
    """暂停结果未知时必须先对账, 重试接口返回 409 且不追加平台效果."""
    adapter = AmbiguousPauseAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)
    uncertain = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "pause-unknown-guard", "actor": "运营"},
    )
    assert uncertain.json()["status"] == "reconciling"
    assert uncertain.json()["retryable_action"] is None
    effects_before = adapter.effect_count

    refused = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/retry",
        {
            "idempotency_key": "unsafe-retry",
            "actor": "运营",
            "reason": "不能绕过未知结果对账",
        },
    )
    assert refused.status_code == 409
    assert "先对账" in refused.json()["detail"]
    assert adapter.effect_count == effects_before


class FailOnceResumeAdapter(SandboxPlatformAdapter):
    """第一次明确拒绝恢复, 第二次允许恢复成功."""

    resume_attempts = 0

    async def resume_listing(self, external_id: str) -> PlatformReceipt:
        """模拟恢复请求的瞬态拒绝."""
        self.resume_attempts += 1
        if self.resume_attempts == 1:
            raise PlatformDefinitiveError("平台暂不允许恢复")
        return await super().resume_listing(external_id)


async def test_failed_resume_retries_without_repeating_pause(tmp_path: Path) -> None:
    """恢复明确失败后保持 paused, 重试只追加恢复动作并最终读回 active."""
    adapter = FailOnceResumeAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app)
    await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "pause-before-resume", "actor": "运营"},
    )
    failed = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/resume",
        {"idempotency_key": "resume-failed", "actor": "运营"},
    )
    assert failed.json()["status"] == "paused"
    assert failed.json()["retryable_action"] == "resume_listing"
    effects_before_retry = adapter.effect_count

    retried = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/retry",
        {
            "idempotency_key": "resume-retry",
            "actor": "主管",
            "reason": "平台恢复限制已解除",
        },
    )
    assert retried.json()["status"] == "active"
    assert retried.json()["retryable_action"] is None
    assert retried.json()["actions"][-1]["action_type"] == "resume_listing"
    assert retried.json()["actions"][-1]["status"] == "succeeded"
    assert adapter.effect_count == effects_before_retry + 1


async def test_retry_requires_execution_permission_and_uses_trusted_actor(tmp_path: Path) -> None:
    """审计员只能读执行任务, 运营角色可重试且服务端用登录身份覆盖伪造操作人."""
    database = tmp_path / "execution-retry-auth.db"
    task_store = ReviewTaskStore(database)
    execution_store = ExecutionStore(database)
    adapter = FailOnceSubmitAdapter()
    setup_app = create_app(
        generator=FakeGenerator(),
        task_store=task_store,
        execution_store=execution_store,
        platform_adapter=adapter,
        auth_enabled=False,
    )
    task_id = await approved_task(setup_app)
    failed = await request(
        setup_app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "idempotency_key": "submit-auth-failed",
            "actor": "准备任务",
        },
    )
    execution_id = failed.json()["id"]

    auth = AuthStore(database)
    auth.create_user("retry-operator", "库存运营", "correct-horse-battery", Role.OPERATOR)
    auth.create_user("retry-auditor", "只读审计", "correct-horse-battery", Role.AUDITOR)
    app = create_app(
        generator=FakeGenerator(),
        task_store=task_store,
        execution_store=execution_store,
        platform_adapter=adapter,
        auth_enabled=True,
    )
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as auditor,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as operator,
    ):
        auditor_login = await auditor.post(
            "/api/v1/auth/login",
            json={"username": "retry-auditor", "password": "correct-horse-battery"},
        )
        operator_login = await operator.post(
            "/api/v1/auth/login",
            json={"username": "retry-operator", "password": "correct-horse-battery"},
        )
        payload = {
            "idempotency_key": "auth-retry-key",
            "actor": "伪造管理员",
            "reason": "运营确认提交失败没有平台副作用",
        }
        forbidden = await auditor.post(
            f"/api/v1/executions/{execution_id}/retry",
            json=payload,
            headers={"X-CSRF-Token": auditor_login.json()["csrf_token"]},
        )
        assert forbidden.status_code == 403
        retried = await operator.post(
            f"/api/v1/executions/{execution_id}/retry",
            json=payload,
            headers={"X-CSRF-Token": operator_login.json()["csrf_token"]},
        )
        assert retried.status_code == 200
        assert retried.json()["status"] == "active"
        assert retried.json()["actions"][-1]["actor"] == "库存运营 (retry-operator)"
        retry_event = next(
            event for event in retried.json()["events"] if event["event_type"] == "retry_requested"
        )
        assert retry_event["actor"] == "库存运营 (retry-operator)"
