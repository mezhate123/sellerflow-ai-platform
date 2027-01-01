"""季节性定时暂停/恢复规则测试: 阶段、幂等、来源保护、失败对账与脱敏."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

import sellerflow.execution.service as execution_service
from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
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

START = datetime(2026, 2, 1, tzinfo=UTC)
END = START + timedelta(days=2)
SOURCE: dict[str, str] = {
    "sku": "BTL-SEASON-001",
    "product_name": "Insulated Bottle",
    "target_marketplace": "amazon_us",
    "source_text": "品牌: ExampleBrand\n材质: 304 stainless steel",
}
LEAK = (
    "Authorization: Bearer top-secret-token; Cookie: session=secret; "
    "DEEPSEEK_API_KEY=sk-secret; postgresql://user:pass@db/prod; 商品原文=机密"
)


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


def build_app(tmp_path: Path, adapter: SandboxPlatformAdapter | None = None) -> FastAPI:
    """构造使用临时数据库和指定平台适配器的测试应用."""
    database = tmp_path / "seasonal-execution.db"
    return create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=adapter or SandboxPlatformAdapter(),
        auth_enabled=False,
    )


async def request(
    app: FastAPI,
    method: str,
    path: str,
    json: dict[str, Any] | None = None,
) -> httpx.Response:
    """通过内存 ASGI 客户端发送请求."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path, json=json)


def set_now(monkeypatch: pytest.MonkeyPatch, value: datetime) -> None:
    """固定服务端 UTC 时钟, 让三个阶段测试可重复且不依赖机器时间."""
    monkeypatch.setattr(execution_service, "_utc_now", lambda: value)


def schedule_body(
    execution_ids: list[str],
    *,
    schedule_key: str = "summer-sale",
    starts_at: datetime = START,
    ends_at: datetime = END,
    actor: str = "季节运营",
) -> dict[str, Any]:
    """生成可直接提交给季节计划接口的默认请求."""
    return {
        "schedule_key": schedule_key,
        "starts_at": starts_at.isoformat(),
        "ends_at": ends_at.isoformat(),
        "execution_ids": execution_ids,
        "actor": actor,
    }


async def approved_task(app: FastAPI) -> str:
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


async def active_execution(app: FastAPI, submission_key: str) -> str:
    """创建并提交一条 active 执行任务, 返回执行编号."""
    task_id = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": task_id, "idempotency_key": submission_key, "actor": "准备运营"},
    )
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "active"
    return str(submitted.json()["id"])


@pytest.mark.parametrize(
    "case",
    [
        "empty_ids",
        "too_many_ids",
        "duplicate_ids",
        "unsafe_execution_id",
        "unsafe_schedule_key",
        "long_schedule_key",
        "naive_start",
        "empty_window",
    ],
)
async def test_seasonal_request_validation(tmp_path: Path, case: str) -> None:
    """空/超量/重复编号、非法计划键和无时区或空窗口均在进入服务前返回 422."""
    app = build_app(tmp_path)
    body = schedule_body(["execution-1"])
    if case == "empty_ids":
        body["execution_ids"] = []
    elif case == "too_many_ids":
        body["execution_ids"] = [f"execution-{index}" for index in range(101)]
    elif case == "duplicate_ids":
        body["execution_ids"] = ["execution-1", "execution-1"]
    elif case == "unsafe_execution_id":
        body["execution_ids"] = ["execution/with/slash"]
    elif case == "unsafe_schedule_key":
        body["schedule_key"] = "summer\ninjected"
    elif case == "long_schedule_key":
        body["schedule_key"] = "x" * 65
    elif case == "naive_start":
        body["starts_at"] = "2026-02-01T00:00:00"
    else:
        body["ends_at"] = body["starts_at"]

    response = await request(app, "POST", "/api/v1/executions/seasonal/apply", body)

    assert response.status_code == 422


async def test_one_and_hundred_execution_ids_are_accepted(tmp_path: Path) -> None:
    """接口接受 1 和 100 项边界; 不存在的编号逐项跳过而不让整批失败."""
    app = build_app(tmp_path)
    for execution_ids in (["missing-1"], [f"missing-{index}" for index in range(100)]):
        response = await request(
            app,
            "POST",
            "/api/v1/executions/seasonal/apply",
            schedule_body(execution_ids),
        )
        assert response.status_code == 200
        results = response.json()["results"]
        assert len(results) == len(execution_ids)
        assert all(item["decision"] == "skipped" for item in results)


async def test_before_start_does_not_touch_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """计划开始前只返回 unchanged, 不增加平台暂停效果."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app, "submit-before-start")
    set_now(monkeypatch, START - timedelta(seconds=1))

    response = await request(
        app,
        "POST",
        "/api/v1/executions/seasonal/apply",
        schedule_body([execution_id]),
    )

    assert response.status_code == 200
    assert response.json()["phase"] == "before_start"
    assert response.json()["results"][0] == {
        "execution_id": execution_id,
        "execution_status": "active",
        "decision": "unchanged",
        "message": "季节计划尚未开始, 未执行平台动作",
    }
    assert adapter.effect_count == 1


async def test_in_pause_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """窗口内首次暂停商品, 同计划同窗口重复调用不产生第二次平台效果."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app, "submit-in-pause")
    set_now(monkeypatch, START)
    body = schedule_body([execution_id])

    first = await request(app, "POST", "/api/v1/executions/seasonal/apply", body)
    second = await request(app, "POST", "/api/v1/executions/seasonal/apply", body)

    assert first.json()["phase"] == "in_pause"
    assert first.json()["results"][0]["decision"] == "paused"
    assert first.json()["results"][0]["execution_status"] == "paused"
    assert second.json()["results"][0]["decision"] == "unchanged"
    assert "幂等跳过" in second.json()["results"][0]["message"]
    assert adapter.effect_count == 2
    detail = (await request(app, "GET", f"/api/v1/executions/{execution_id}")).json()
    pause_action = detail["actions"][-1]
    assert pause_action["action_type"] == "pause_listing"
    assert pause_action["idempotency_key"].startswith("seasonal-pause-")


async def test_after_end_restores_only_current_schedule_owned_pause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """季末只恢复当前计划暂停的商品, 人工、库存和其他计划暂停均保持不动."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    seasonal_id = await active_execution(app, "submit-seasonal")
    manual_id = await active_execution(app, "submit-manual")
    inventory_id = await active_execution(app, "submit-inventory")
    other_schedule_id = await active_execution(app, "submit-other")
    set_now(monkeypatch, START + timedelta(hours=1))

    seasonal = await request(
        app,
        "POST",
        "/api/v1/executions/seasonal/apply",
        schedule_body([seasonal_id]),
    )
    other_schedule = await request(
        app,
        "POST",
        "/api/v1/executions/seasonal/apply",
        schedule_body([other_schedule_id], schedule_key="winter-sale"),
    )
    manual = await request(
        app,
        "POST",
        f"/api/v1/executions/{manual_id}/pause",
        {"idempotency_key": "manual-pause", "actor": "人工运营"},
    )
    inventory = await request(
        app,
        "POST",
        f"/api/v1/executions/{inventory_id}/inventory",
        {"quantity": 0, "idempotency_key": "stock-zero", "actor": "ERP同步"},
    )
    assert seasonal.json()["results"][0]["decision"] == "paused"
    assert other_schedule.json()["results"][0]["decision"] == "paused"
    assert manual.json()["status"] == "paused"
    assert inventory.json()["paused_by_inventory"] is True
    effects_before_end = adapter.effect_count

    set_now(monkeypatch, END)
    body = schedule_body([seasonal_id, manual_id, inventory_id, other_schedule_id])
    ended = await request(app, "POST", "/api/v1/executions/seasonal/apply", body)
    repeated = await request(app, "POST", "/api/v1/executions/seasonal/apply", body)

    assert ended.json()["phase"] == "after_end"
    results = {item["execution_id"]: item for item in ended.json()["results"]}
    assert results[seasonal_id]["decision"] == "resumed"
    assert results[seasonal_id]["execution_status"] == "active"
    assert results[manual_id]["decision"] == "unchanged"
    assert "人工或其他季节计划" in results[manual_id]["message"]
    assert results[inventory_id]["decision"] == "unchanged"
    assert "库存规则" in results[inventory_id]["message"]
    assert results[other_schedule_id]["decision"] == "unchanged"
    assert adapter.effect_count == effects_before_end + 1
    assert all(item["decision"] == "unchanged" for item in repeated.json()["results"])
    assert adapter.effect_count == effects_before_end + 1

    seasonal_detail = (await request(app, "GET", f"/api/v1/executions/{seasonal_id}")).json()
    assert seasonal_detail["status"] == "active"
    assert seasonal_detail["actions"][-1]["action_type"] == "resume_listing"
    assert seasonal_detail["actions"][-1]["idempotency_key"].startswith("seasonal-resume-")
    other_detail = (await request(app, "GET", f"/api/v1/executions/{other_schedule_id}")).json()
    assert other_detail["status"] == "paused"


async def test_low_inventory_blocks_seasonal_resume_until_restocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """季节暂停后若库存规则仍启用且低于阈值, 季末不得恢复, 补货后才可恢复."""
    adapter = SandboxPlatformAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app, "submit-low-stock")
    set_now(monkeypatch, START + timedelta(hours=1))
    await request(
        app,
        "POST",
        "/api/v1/executions/seasonal/apply",
        schedule_body([execution_id]),
    )
    await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 0, "idempotency_key": "stock-zero-paused", "actor": "ERP同步"},
    )
    effects_after_pause = adapter.effect_count

    set_now(monkeypatch, END)
    blocked = await request(
        app,
        "POST",
        "/api/v1/executions/seasonal/apply",
        schedule_body([execution_id]),
    )
    assert blocked.json()["results"][0]["decision"] == "unchanged"
    assert "不高于阈值" in blocked.json()["results"][0]["message"]
    assert adapter.effect_count == effects_after_pause

    await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/inventory",
        {"quantity": 5, "idempotency_key": "stock-restocked", "actor": "ERP同步"},
    )
    resumed = await request(
        app,
        "POST",
        "/api/v1/executions/seasonal/apply",
        schedule_body([execution_id]),
    )
    assert resumed.json()["results"][0]["decision"] == "resumed"
    assert adapter.effect_count == effects_after_pause + 1


class LeakyRejectPauseAdapter(SandboxPlatformAdapter):
    """明确拒绝暂停并在原始异常中故意携带敏感信息, 验证季节接口脱敏."""

    async def pause_listing(self, external_id: str) -> PlatformReceipt:
        """不产生平台效果并抛出包含令牌、连接串和商品原文的异常."""
        del external_id
        raise PlatformDefinitiveError(LEAK)


class SelectiveRejectPauseAdapter(SandboxPlatformAdapter):
    """只拒绝指定外部编号, 用于验证批量季节计划中的逐项隔离."""

    def __init__(self) -> None:
        """初始化可注入的拒绝外部编号."""
        super().__init__()
        self.rejected_external_id: str | None = None

    async def pause_listing(self, external_id: str) -> PlatformReceipt:
        """命中指定编号时明确拒绝, 其余编号继续使用模拟平台能力."""
        if external_id == self.rejected_external_id:
            raise PlatformDefinitiveError(LEAK)
        return await super().pause_listing(external_id)


async def test_single_definitive_failure_does_not_block_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """批量中一条明确失败不影响后续任务暂停, 且失败项不会携带敏感异常."""
    adapter = SelectiveRejectPauseAdapter()
    app = build_app(tmp_path, adapter)
    rejected_id = await active_execution(app, "submit-seasonal-rejected")
    accepted_id = await active_execution(app, "submit-seasonal-accepted")
    rejected_detail = await request(app, "GET", f"/api/v1/executions/{rejected_id}")
    adapter.rejected_external_id = str(rejected_detail.json()["external_id"])
    set_now(monkeypatch, START + timedelta(hours=1))

    response = await request(
        app,
        "POST",
        "/api/v1/executions/seasonal/apply",
        schedule_body([rejected_id, accepted_id]),
    )

    assert response.status_code == 200
    results = response.json()["results"]
    assert [item["decision"] for item in results] == ["failed", "paused"]
    assert [item["execution_status"] for item in results] == ["active", "paused"]
    assert "top-secret-token" not in response.text
    assert "sk-secret" not in response.text
    assert adapter.effect_count == 3
    accepted_detail = await request(app, "GET", f"/api/v1/executions/{accepted_id}")
    assert accepted_detail.json()["status"] == "paused"


async def test_definitive_failure_is_sanitized_in_response_and_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """明确失败返回固定中文说明, 响应、动作记录和统一审计都不保留底层异常."""
    app = build_app(tmp_path, LeakyRejectPauseAdapter())
    execution_id = await active_execution(app, "submit-leaky-pause")
    set_now(monkeypatch, START + timedelta(hours=1))

    response = await request(
        app,
        "POST",
        "/api/v1/executions/seasonal/apply",
        schedule_body([execution_id]),
    )
    detail = await request(app, "GET", f"/api/v1/executions/{execution_id}")
    audit = await request(app, "GET", "/api/v1/audit-events?domain=execution&limit=100")

    assert response.status_code == 200
    assert response.json()["results"][0]["decision"] == "failed"
    assert response.json()["results"][0]["execution_status"] == "active"
    assert "固定" not in response.json()["results"][0]["message"]
    assert "平台明确拒绝季节暂停" in response.json()["results"][0]["message"]
    assert detail.json()["last_error"] == "平台明确拒绝季节暂停, 请核对商品状态后人工处理"
    assert detail.json()["actions"][-1]["status"] == "failed"
    assert detail.json()["actions"][-1]["error"] == detail.json()["last_error"]
    for text in (response.text, detail.text, audit.text):
        assert "top-secret-token" not in text
        assert "sk-secret" not in text
        assert "postgresql://user:pass@db/prod" not in text
        assert "商品原文=机密" not in text


class LeakyRejectResumeAdapter(SandboxPlatformAdapter):
    """允许暂停但明确拒绝恢复, 并在异常中携带敏感信息."""

    async def resume_listing(self, external_id: str) -> PlatformReceipt:
        """明确拒绝恢复且不产生平台效果."""
        del external_id
        raise PlatformDefinitiveError(LEAK)


async def test_resume_failure_is_sanitized_and_not_retried_implicitly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """季末恢复明确失败时保持 paused, 重复应用不会隐式重试或泄露异常."""
    adapter = LeakyRejectResumeAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app, "submit-leaky-resume")
    set_now(monkeypatch, START + timedelta(hours=1))
    await request(
        app,
        "POST",
        "/api/v1/executions/seasonal/apply",
        schedule_body([execution_id]),
    )
    effects_after_pause = adapter.effect_count

    set_now(monkeypatch, END)
    body = schedule_body([execution_id])
    failed = await request(app, "POST", "/api/v1/executions/seasonal/apply", body)
    repeated = await request(app, "POST", "/api/v1/executions/seasonal/apply", body)

    assert failed.status_code == 200
    assert failed.json()["results"][0]["decision"] == "failed"
    assert failed.json()["results"][0]["execution_status"] == "paused"
    assert repeated.json()["results"][0]["decision"] == "failed"
    assert adapter.effect_count == effects_after_pause
    assert "top-secret-token" not in failed.text
    assert "sk-secret" not in failed.text


class AmbiguousSeasonalPauseAdapter(SandboxPlatformAdapter):
    """平台已经暂停商品但响应丢失, 用于验证未知结果不盲目重试."""

    async def pause_listing(self, external_id: str) -> PlatformReceipt:
        """先实际暂停, 再模拟连接中断."""
        await super().pause_listing(external_id)
        raise PlatformUnknownOutcomeError("secret-unknown-host")


async def test_unknown_outcome_requires_reconciliation_without_blind_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """暂停结果未知时返回 reconciling, 重复季节请求不重发, 只能显式读回对账."""
    adapter = AmbiguousSeasonalPauseAdapter()
    app = build_app(tmp_path, adapter)
    execution_id = await active_execution(app, "submit-unknown-seasonal")
    set_now(monkeypatch, START + timedelta(hours=1))
    body = schedule_body([execution_id])

    first = await request(app, "POST", "/api/v1/executions/seasonal/apply", body)
    repeated = await request(app, "POST", "/api/v1/executions/seasonal/apply", body)

    assert first.json()["results"][0]["decision"] == "reconciling"
    assert first.json()["results"][0]["execution_status"] == "reconciling"
    assert repeated.json()["results"][0]["decision"] == "reconciling"
    assert "不会自动重试" in first.json()["results"][0]["message"]
    assert "secret-unknown-host" not in first.text
    assert adapter.effect_count == 2

    reconciled = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/reconcile",
        {"idempotency_key": "seasonal-reconcile", "actor": "对账运营"},
    )
    assert reconciled.json()["status"] == "paused"
    assert adapter.effect_count == 2


async def test_seasonal_requires_execution_write_and_uses_trusted_actor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """审计员无执行写权限; 运营角色提交的伪造操作人被可信登录身份覆盖."""
    database = tmp_path / "seasonal-auth.db"
    task_store = ReviewTaskStore(database)
    execution_store = ExecutionStore(database)
    adapter = SandboxPlatformAdapter()
    setup_app = create_app(
        generator=FakeGenerator(),
        task_store=task_store,
        execution_store=execution_store,
        platform_adapter=adapter,
        auth_enabled=False,
    )
    execution_id = await active_execution(setup_app, "submit-seasonal-auth")
    auth = AuthStore(database)
    auth.create_user(
        "season-operator",
        "库存运营",
        "correct-horse-battery",
        Role.OPERATOR,
    )
    auth.create_user(
        "season-auditor",
        "只读审计",
        "correct-horse-battery",
        Role.AUDITOR,
    )
    app = create_app(
        generator=FakeGenerator(),
        task_store=task_store,
        execution_store=execution_store,
        platform_adapter=adapter,
        auth_enabled=True,
    )
    set_now(monkeypatch, START + timedelta(hours=1))
    payload = schedule_body([execution_id], actor="伪造管理员")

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
            json={"username": "season-auditor", "password": "correct-horse-battery"},
        )
        operator_login = await operator.post(
            "/api/v1/auth/login",
            json={"username": "season-operator", "password": "correct-horse-battery"},
        )
        forbidden = await auditor.post(
            "/api/v1/executions/seasonal/apply",
            json=payload,
            headers={"X-CSRF-Token": auditor_login.json()["csrf_token"]},
        )
        accepted = await operator.post(
            "/api/v1/executions/seasonal/apply",
            json=payload,
            headers={"X-CSRF-Token": operator_login.json()["csrf_token"]},
        )
        detail = await operator.get(f"/api/v1/executions/{execution_id}")

    trusted_actor = "库存运营 (season-operator)"
    assert forbidden.status_code == 403
    assert accepted.status_code == 200
    assert accepted.json()["actor"] == trusted_actor
    assert accepted.json()["results"][0]["decision"] == "paused"
    assert detail.json()["actions"][-1]["actor"] == trusted_actor
    assert detail.json()["events"][-1]["actor"] == trusted_actor
    assert adapter.effect_count == 2
