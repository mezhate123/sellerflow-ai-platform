"""本地库存源模拟器测试: 入口隔离、完整闭环、空快照、幂等、重试、权限与脱敏."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from sellerflow import main as main_module
from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.store import ExecutionStore
from sellerflow.inventory_sync import InventorySimulator, InventorySourceItem
from sellerflow.listing.provider import LOCAL_MODEL_NAME, LocalListingGenerator
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app

SOURCE: dict[str, Any] = {
    "sku": "SIM-BTL-001",
    "product_name": "库存模拟测试保温杯",
    "target_marketplace": "amazon_us",
    "source_text": (
        "品牌: ExampleBrand\n材质: 304 stainless steel\n内部原文: SECRET_INVENTORY_SOURCE_7c4b"
    ),
}

SENSITIVE_SOURCE = "SECRET_INVENTORY_SOURCE_7c4b"
SENSITIVE_DB_URL = "postgresql://inventory:db-secret-7c4b@db.internal/sellerflow"
SENSITIVE_DEEPSEEK_KEY = "sk-inventory-deepseek-7c4b"
SENSITIVE_ERP_URL = "https://erp.internal.invalid.example/api"
SENSITIVE_ERP_TOKEN = "erp-token-7c4b"
SENSITIVE_COOKIE = "sellerflow_session=SECRET_INVENTORY_COOKIE_7c4b"
SENSITIVE_AUTHORIZATION = "Bearer SECRET_INVENTORY_AUTH_7c4b"
PASSWORD = "correct-horse-battery"
SIMULATOR_ERROR_TEXT = "本地库存源模拟读取失败"


async def request(
    app: Any,
    method: str,
    path: str,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """通过内存 ASGI 客户端发送单次请求, 不访问真实网络."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path, json=json_body, headers=headers)


def sync_payload(
    idempotency_key: str,
    *,
    source: str = "erp-simulator",
    actor: str = "库存模拟运营",
) -> dict[str, str]:
    """构造合法同步请求, 测试可按需覆盖单个字段验证边界."""
    return {
        "idempotency_key": idempotency_key,
        "source": source,
        "actor": actor,
    }


async def prepare_active_execution(
    client: httpx.AsyncClient,
    *,
    sku: str,
    csrf: str | None = None,
    suffix: str = "sim",
) -> str:
    """创建、批准并提交一条 sandbox 执行任务, 返回可被库存规则操作的编号."""
    headers = {"X-CSRF-Token": csrf} if csrf is not None else None
    created = await client.post(
        "/api/v1/listing-drafts",
        json={**SOURCE, "sku": sku},
        headers=headers,
    )
    assert created.status_code == 200
    created_payload = cast(dict[str, Any], created.json())
    assert created_payload["generator_model"] == LOCAL_MODEL_NAME
    task_id = str(created_payload["id"])
    approved = await client.post(
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "approve", "reviewer_name": "模拟审核员"},
        headers=headers,
    )
    assert approved.status_code == 200
    submitted = await client.post(
        "/api/v1/executions/listings",
        json={
            "listing_task_id": task_id,
            "platform": "sandbox",
            "idempotency_key": f"submit-{suffix}",
            "actor": "伪造提交人",
        },
        headers=headers,
    )
    assert submitted.status_code == 200
    payload = cast(dict[str, Any], submitted.json())
    assert payload["status"] == "active"
    return str(payload["id"])


def assert_no_sensitive_text(text: str) -> None:
    """断言环境凭据、模拟器内部异常和外部原文片段均未进入输出."""
    for secret in (
        SENSITIVE_SOURCE,
        SENSITIVE_DB_URL,
        SENSITIVE_DEEPSEEK_KEY,
        SENSITIVE_ERP_URL,
        SENSITIVE_ERP_TOKEN,
        SENSITIVE_COOKIE,
        SENSITIVE_AUTHORIZATION,
        SIMULATOR_ERROR_TEXT,
        PASSWORD,
    ):
        assert secret not in text


async def test_default_app_keeps_inventory_source_unavailable(tmp_path: Path) -> None:
    """普通应用入口不装配模拟库存源, 发起同步仍返回固定中文 503."""
    database = tmp_path / "default-app.db"
    app = create_app(
        generator=LocalListingGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=SandboxPlatformAdapter(),
        auth_enabled=False,
    )

    response = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("default-app-sync"),
    )
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")

    assert response.status_code == 503
    assert "尚未配置库存源适配器" in response.json()["detail"]
    assert listed.status_code == 200
    assert listed.json()["total"] == 0


async def test_simulator_factory_full_cycle_and_redaction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式模拟入口忽略真实配置, 在认证下跑通暂停与补货恢复且不泄露敏感信息."""
    database = tmp_path / "simulator-factory.db"
    auth = AuthStore(database)
    auth.ensure_schema()
    auth.create_user("sim-inventory-admin", "模拟库存管理员", PASSWORD, Role.ADMIN)
    monkeypatch.setenv("SELLERFLOW_DATABASE_URL", SENSITIVE_DB_URL)
    monkeypatch.setenv("DEEPSEEK_API_KEY", SENSITIVE_DEEPSEEK_KEY)
    monkeypatch.setenv("SELLERFLOW_ERP_BASE_URL", SENSITIVE_ERP_URL)
    monkeypatch.setenv("SELLERFLOW_WAREHOUSE_TOKEN", SENSITIVE_ERP_TOKEN)

    simulator = InventorySimulator()
    app = main_module.create_inventory_simulator_app(
        task_store=ReviewTaskStore(database),
        auth_enabled=True,
        simulator=simulator,
    )
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )
    try:
        login = await client.post(
            "/api/v1/auth/login",
            json={"username": "sim-inventory-admin", "password": PASSWORD},
        )
        assert login.status_code == 200
        csrf = str(login.json()["csrf_token"])
        write_headers = {
            "X-CSRF-Token": csrf,
            "Authorization": SENSITIVE_AUTHORIZATION,
        }
        client.cookies.set("extra_sensitive", SENSITIVE_COOKIE)

        capabilities = await client.get("/api/v1/executions/platforms")
        assert capabilities.status_code == 200
        assert capabilities.json() == {
            "items": [
                {"platform": "sandbox", "available": True},
                {"platform": "shopify", "available": False},
            ]
        }

        execution_id = await prepare_active_execution(
            client,
            sku="SIM-BTL-001",
            csrf=csrf,
            suffix="simulator-factory",
        )
        first_payload = sync_payload(
            "simulator-factory-first",
            source="sim-erp",
            actor="伪造运营",
        )
        depleted = await client.post(
            "/api/v1/inventory-sync/runs",
            json=first_payload,
            headers=write_headers,
        )
        replayed = await client.post(
            "/api/v1/inventory-sync/runs",
            json=first_payload,
            headers=write_headers,
        )

        assert depleted.status_code == 200
        depleted_payload = cast(dict[str, Any], depleted.json())
        assert depleted_payload["status"] == "completed"
        assert depleted_payload["actor"] == "模拟库存管理员 (sim-inventory-admin)"
        assert depleted_payload["actor"] != first_payload["actor"]
        assert depleted_payload["applied_count"] == 1
        depleted_items = {
            str(item["sku"]): item for item in cast(list[dict[str, Any]], depleted_payload["items"])
        }
        assert depleted_items["SIM-BTL-001"]["decision"] == "auto_paused"
        assert depleted_items["SIM-BTL-001"]["status"] == "applied"
        assert depleted_items["SIM-BTL-001"]["execution_status"] == "paused"
        assert depleted_items["SIM-BTL-002"]["decision"] == "skipped"
        assert replayed.status_code == 200
        assert replayed.json()["id"] == depleted_payload["id"]
        assert simulator.fetch_count == 1

        paused = await client.get(f"/api/v1/executions/{execution_id}")
        assert paused.status_code == 200
        assert paused.json()["status"] == "paused"
        assert paused.json()["paused_by_inventory"] is True

        restocked = await client.post(
            "/api/v1/inventory-sync/runs",
            json=sync_payload("simulator-factory-restock", source="sim-erp"),
            headers=write_headers,
        )
        assert restocked.status_code == 200
        restocked_payload = cast(dict[str, Any], restocked.json())
        assert restocked_payload["status"] == "completed"
        restocked_items = {
            str(item["sku"]): item
            for item in cast(list[dict[str, Any]], restocked_payload["items"])
        }
        assert restocked_items["SIM-BTL-001"]["decision"] == "auto_resumed"
        assert restocked_items["SIM-BTL-001"]["status"] == "applied"
        assert simulator.fetch_count == 2

        active = await client.get(f"/api/v1/executions/{execution_id}")
        assert active.status_code == 200
        assert active.json()["status"] == "active"
        assert active.json()["paused_by_inventory"] is False

        audit = await client.get(
            "/api/v1/audit-events",
            params={"domain": "inventory", "limit": 100},
        )
        exported = await client.get(
            "/api/v1/audit-events/export",
            params={"domain": "inventory"},
        )
        assert audit.status_code == 200
        assert exported.status_code == 200
        assert exported.content.startswith(b"\xef\xbb\xbf")
        csv_text = exported.content.decode("utf-8-sig")
        assert "事件时间(UTC)" in csv_text
        assert "事件类型" in csv_text

        serialized = json.dumps(
            {
                "capabilities": capabilities.json(),
                "depleted": depleted_payload,
                "replayed": replayed.json(),
                "restocked": restocked_payload,
                "paused": paused.json(),
                "active": active.json(),
                "audit": audit.json(),
            },
            ensure_ascii=False,
        )
        assert_no_sensitive_text(serialized)
        assert_no_sensitive_text(csv_text)
        raw_database = database.read_bytes()
        for secret in (
            SENSITIVE_DB_URL,
            SENSITIVE_DEEPSEEK_KEY,
            SENSITIVE_ERP_URL,
            SENSITIVE_ERP_TOKEN,
            SENSITIVE_AUTHORIZATION,
        ):
            assert secret.encode() not in raw_database
    finally:
        await client.aclose()


async def test_empty_snapshot_has_explicit_no_sample_semantics(tmp_path: Path) -> None:
    """空快照返回明确无样本说明, 不伪装为规则已应用或库存健康改善."""
    database = tmp_path / "empty-snapshot.db"
    simulator = InventorySimulator(snapshots=[[], []])
    app = main_module.create_inventory_simulator_app(
        task_store=ReviewTaskStore(database),
        auth_enabled=False,
        simulator=simulator,
    )
    payload = sync_payload("empty-snapshot")

    created = await request(app, "POST", "/api/v1/inventory-sync/runs", payload)
    replayed = await request(app, "POST", "/api/v1/inventory-sync/runs", payload)
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")

    assert created.status_code == 200
    created_payload = cast(dict[str, Any], created.json())
    assert created_payload["status"] == "completed"
    assert created_payload["total_items"] == 0
    assert created_payload["applied_count"] == 0
    assert created_payload["unchanged_count"] == 0
    assert created_payload["items"] == []
    assert created_payload["result_message"] == "库存快照为空, 未应用任何库存规则"
    assert replayed.status_code == 200
    assert replayed.json()["id"] == created_payload["id"]
    assert simulator.fetch_count == 1
    assert listed.status_code == 200
    assert listed.json()["total"] == 1


async def test_failed_fetch_redacts_internal_error_and_retry_applies_rule(
    tmp_path: Path,
) -> None:
    """故障注入只产生固定失败说明, 受控重试创建新运行并正常应用库存规则."""
    database = tmp_path / "failed-retry.db"
    platform = SandboxPlatformAdapter()
    simulator = InventorySimulator(
        snapshots=[
            [InventorySourceItem(sku="SIM-BTL-001", quantity=0)],
            [InventorySourceItem(sku="SIM-BTL-001", quantity=0)],
        ]
    )
    simulator.fail_next_fetch = True
    app = create_app(
        generator=LocalListingGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=platform,
        auth_enabled=False,
        inventory_source_adapter=simulator,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        execution_id = await prepare_active_execution(
            client,
            sku="SIM-BTL-001",
            suffix="failed-retry",
        )

    failed = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        sync_payload("simulator-failed-original"),
    )
    assert failed.status_code == 200
    failed_payload = cast(dict[str, Any], failed.json())
    assert failed_payload["status"] == "failed"
    assert failed_payload["result_message"] == "库存源读取失败, 未应用任何库存规则"
    assert failed_payload["items"] == []
    assert simulator.fetch_count == 1

    retried = await request(
        app,
        "POST",
        f"/api/v1/inventory-sync/runs/{failed_payload['id']}/retry",
        {
            "idempotency_key": "simulator-failed-retry",
            "actor": "库存模拟运营",
            "reason": "本地模拟读取失败后受控重试",
        },
    )
    detail = await request(
        app,
        "GET",
        f"/api/v1/inventory-sync/runs/{failed_payload['id']}",
    )
    audit = await request(
        app,
        "GET",
        "/api/v1/audit-events",
    )

    assert retried.status_code == 200
    retried_payload = cast(dict[str, Any], retried.json())
    assert retried_payload["status"] == "completed"
    assert retried_payload["retry_of_run_id"] == failed_payload["id"]
    retried_item = cast(list[dict[str, Any]], retried_payload["items"])[0]
    assert retried_item["decision"] == "auto_paused"
    assert retried_item["status"] == "applied"
    assert retried_item["execution_id"] == execution_id
    assert simulator.fetch_count == 2

    assert detail.status_code == 200
    assert detail.json()["status"] == "failed"
    assert detail.json()["result_message"] == failed_payload["result_message"]
    combined = failed.text + retried.text + detail.text + audit.text
    assert SIMULATOR_ERROR_TEXT not in combined
    assert SENSITIVE_DB_URL not in combined


async def test_idempotency_conflicts_and_invalid_requests(tmp_path: Path) -> None:
    """幂等重放不重复拉取, 来源或操作人冲突返回 409, 非法请求返回 422."""
    database = tmp_path / "idempotency.db"
    simulator = InventorySimulator(snapshots=[[]])
    app = main_module.create_inventory_simulator_app(
        task_store=ReviewTaskStore(database),
        auth_enabled=False,
        simulator=simulator,
    )
    original = sync_payload("simulator-idempotent", source="erp-sim", actor="运营甲")

    first = await request(app, "POST", "/api/v1/inventory-sync/runs", original)
    replay = await request(app, "POST", "/api/v1/inventory-sync/runs", original)
    source_conflict = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        {**original, "source": "erp-other"},
    )
    actor_conflict = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        {**original, "actor": "运营乙"},
    )
    invalid = await request(
        app,
        "POST",
        "/api/v1/inventory-sync/runs",
        {**sync_payload("simulator-invalid"), "source": "bad source"},
    )
    listed = await request(app, "GET", "/api/v1/inventory-sync/runs")

    assert first.status_code == 200
    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]
    assert source_conflict.status_code == 409
    assert "其他库存同步请求、来源或操作人" in source_conflict.json()["detail"]
    assert actor_conflict.status_code == 409
    assert invalid.status_code == 422
    assert simulator.fetch_count == 1
    assert listed.json()["total"] == 1


async def test_simulator_factory_permissions_csrf_and_trusted_actor(tmp_path: Path) -> None:
    """认证开启时未登录 401、角色不足或缺少 CSRF 403, 可信身份覆盖伪造操作人."""
    database = tmp_path / "simulator-permissions.db"
    auth = AuthStore(database)
    auth.ensure_schema()
    auth.create_user("sim-operator", "模拟运营员", PASSWORD, Role.OPERATOR)
    auth.create_user("sim-auditor", "模拟审计员", PASSWORD, Role.AUDITOR)
    simulator = InventorySimulator(snapshots=[[]])
    app = main_module.create_inventory_simulator_app(
        task_store=ReviewTaskStore(database),
        auth_enabled=True,
        simulator=simulator,
    )
    payload = sync_payload("simulator-permission-sync", actor="伪造管理员")

    anonymous = await request(app, "POST", "/api/v1/inventory-sync/runs", payload)

    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as auditor,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as operator,
    ):
        auditor_login = await auditor.post(
            "/api/v1/auth/login",
            json={"username": "sim-auditor", "password": PASSWORD},
        )
        operator_login = await operator.post(
            "/api/v1/auth/login",
            json={"username": "sim-operator", "password": PASSWORD},
        )
        assert auditor_login.status_code == 200
        assert operator_login.status_code == 200
        auditor_csrf = str(auditor_login.json()["csrf_token"])
        operator_csrf = str(operator_login.json()["csrf_token"])
        forbidden_role = await auditor.post(
            "/api/v1/inventory-sync/runs",
            json=payload,
            headers={"X-CSRF-Token": auditor_csrf},
        )
        missing_csrf = await operator.post(
            "/api/v1/inventory-sync/runs",
            json=payload,
        )
        created = await operator.post(
            "/api/v1/inventory-sync/runs",
            json=payload,
            headers={"X-CSRF-Token": operator_csrf},
        )

    assert anonymous.status_code == 401
    assert forbidden_role.status_code == 403
    assert missing_csrf.status_code == 403
    assert created.status_code == 200
    assert created.json()["actor"] == "模拟运营员 (sim-operator)"
    assert created.json()["actor"] != payload["actor"]
    assert simulator.fetch_count == 1


def test_simulator_validates_scenario_and_copies_items() -> None:
    """模拟器拒绝空场景和非库存事实对象, 并复制输入避免外部修改影响结果."""
    with pytest.raises(ValueError, match="至少需要一个快照"):
        InventorySimulator(snapshots=[])

    items = [InventorySourceItem(sku="SIM-COPY-001", quantity=3)]
    simulator = InventorySimulator(snapshots=[items])
    items[0] = InventorySourceItem(sku="SIM-COPY-001", quantity=99)
    items.append(InventorySourceItem(sku="SIM-COPY-002", quantity=1))

    snapshot = asyncio.run(simulator.fetch_inventory(sync_run_id="copy-run"))
    assert [(item.sku, item.quantity) for item in snapshot] == [("SIM-COPY-001", 3)]
    snapshot[0] = InventorySourceItem(sku="SIM-COPY-001", quantity=7)
    second = asyncio.run(simulator.fetch_inventory(sync_run_id="copy-run-2"))
    assert [(item.sku, item.quantity) for item in second] == [("SIM-COPY-001", 3)]

    with pytest.raises(TypeError, match="只接受 InventorySourceItem"):
        InventorySimulator(snapshots=cast(Any, [["not-an-item"]]))
