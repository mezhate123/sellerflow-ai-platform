"""本地 Shopify 协议模拟器测试: 入口隔离、协议闭环、幂等、对账、权限与脱敏."""

import csv
import io
import json
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from sellerflow import main as main_module
from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.shopify_simulator import (
    SIMULATOR_ACCESS_TOKEN,
    SIMULATOR_GRAPHQL_URL,
    SIMULATOR_SHOP,
    SIMULATOR_SHOP_DOMAIN,
    ShopifySimulator,
    create_shopify_simulator_adapter,
    simulator_shopify_settings,
)
from sellerflow.execution.store import ExecutionStore
from sellerflow.listing.models import (
    DraftAttribute,
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingFact,
    ProductSource,
)
from sellerflow.listing.provider import LOCAL_MODEL_NAME
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app

SENSITIVE_SOURCE = "SECRET_SIM_SOURCE_9f3a"
SENSITIVE_FEEDBACK = "SECRET_SIM_FEEDBACK_9f3a"
SENSITIVE_DB_URL = "postgresql://reviewer:db-secret-9f3a@db.internal/sellerflow"
SENSITIVE_COOKIE = "sellerflow_session=SECRET_SIM_COOKIE_9f3a"
SENSITIVE_AUTH = "Bearer SECRET_SIM_AUTHORIZATION_9f3a"
ALLOWED_DRAFT_ONLY = "ALLOWED_SIM_DRAFT_BODY_9f3a"
SOURCE_TEXT_SNIPPET = "品牌: ExampleBrand"
ENV_SHOP_SENTINEL = "https://real-shop.invalid.example"
ENV_TOKEN_SENTINEL = "shpat_real_env_sentinel_9f3a"
ENV_CLIENT_ID_SENTINEL = "env-client-id-sentinel-9f3a"
ENV_CLIENT_SECRET_SENTINEL = "env-client-secret-sentinel-9f3a"
ENV_DEEPSEEK_SENTINEL = "env-deepseek-sentinel-9f3a"
PASSWORD = "correct-horse-battery"

SOURCE: dict[str, Any] = {
    "sku": "SIM-BTL-001",
    "product_name": "Shopify 模拟测试保温杯",
    "target_marketplace": "amazon_us",
    "source_text": (
        f"{SOURCE_TEXT_SNIPPET}\n材质: 304 stainless steel\n"
        f"内部原文: {SENSITIVE_SOURCE}\n数据库: {SENSITIVE_DB_URL}"
    ),
}


class FakeGenerator:
    """返回固定且可核验的草稿, 不调用真实模型服务."""

    @property
    def model_name(self) -> str:
        """返回固定模拟模型名, 不包含任何凭据或提示词内容."""
        return "simulator-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """生成包含可识别正文标记的英文草稿, 用于检查白名单边界."""
        del source
        return GeneratedListingContent(
            facts=[
                ListingFact(field="brand", value="ExampleBrand", evidence="品牌: ExampleBrand"),
                ListingFact(
                    field="material",
                    value="304 stainless steel",
                    evidence="材质: 304 stainless steel",
                ),
            ],
            draft=ListingDraft(
                title=GroundedText(
                    text="ExampleBrand Stainless Steel Bottle",
                    source_fields=["brand"],
                ),
                key_points=[
                    GroundedText(
                        text="Made with 304 stainless steel.",
                        source_fields=["material"],
                    )
                ],
                description=GroundedText(
                    text=f"A stainless steel bottle. {ALLOWED_DRAFT_ONLY}. <script>x</script>",
                    source_fields=["material"],
                ),
                search_terms=["stainless steel bottle"],
                attributes=[
                    DraftAttribute(
                        name="material",
                        value="304 stainless steel",
                        source_fields=["material"],
                    )
                ],
            ),
        )


def build_app(
    tmp_path: Path,
    *,
    shopify: Any = None,
    database: Path | None = None,
    auth_enabled: bool = False,
) -> Any:
    """构造共享临时数据库的完整应用, 只装配显式传入的 Shopify 适配器."""
    db_path = database if database is not None else tmp_path / "simulator-test.db"
    return create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(db_path),
        execution_store=ExecutionStore(db_path),
        platform_adapter=SandboxPlatformAdapter(),
        auth_enabled=auth_enabled,
        shopify_adapter=shopify,
    )


async def request(
    app: Any,
    method: str,
    path: str,
    json_body: dict[str, Any] | None = None,
    params: dict[str, str | int] | None = None,
) -> httpx.Response:
    """通过内存 ASGI 客户端发送请求, 不访问真实网络."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path, json=json_body, params=params)


async def approved_task(
    app: Any,
    *,
    feedback_note: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """创建并批准一条上架任务, 可选追加一条误报反馈."""
    created = await request(app, "POST", "/api/v1/listing-drafts", SOURCE)
    assert created.status_code == 200
    payload = cast(dict[str, Any], created.json())
    task_id = str(payload["id"])
    approved = await request(
        app,
        "POST",
        f"/api/v1/listing-drafts/{task_id}/review",
        {"action": "approve", "reviewer_name": "主管", "comment": "资料完整, 同意定稿"},
    )
    assert approved.status_code == 200
    if feedback_note is not None:
        issues = cast(list[dict[str, Any]], payload["review"]["issues"])
        assert issues
        feedback = await request(
            app,
            "POST",
            f"/api/v1/listing-drafts/{task_id}/feedback/issues",
            {
                "issue_id": str(issues[0]["id"]),
                "classification": "false_positive",
                "note": feedback_note,
            },
        )
        assert feedback.status_code == 200
    return task_id, payload


async def login_client(app: Any, username: str) -> tuple[httpx.AsyncClient, str]:
    """登录测试账号并返回带 Cookie 的异步客户端与 CSRF 令牌."""
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": PASSWORD},
    )
    assert response.status_code == 200
    return client, str(response.json()["csrf_token"])


def _graphql_payload(request_item: httpx.Request) -> dict[str, Any]:
    """解析已记录的 GraphQL 请求正文, 供断言请求结构使用."""
    return cast(dict[str, Any], json.loads(request_item.content))


def _assert_no_sensitive_text(text: str) -> None:
    """断言合成令牌、店铺域名与外部可控敏感文本都没有进入输出."""
    for secret in (
        SIMULATOR_ACCESS_TOKEN,
        SIMULATOR_SHOP_DOMAIN,
        SIMULATOR_GRAPHQL_URL,
        SENSITIVE_SOURCE,
        SENSITIVE_FEEDBACK,
        SENSITIVE_DB_URL,
        SENSITIVE_COOKIE,
        SENSITIVE_AUTH,
        ENV_DEEPSEEK_SENTINEL,
        PASSWORD,
        ALLOWED_DRAFT_ONLY,
        SOURCE_TEXT_SNIPPET,
        "source_fields",
    ):
        assert secret not in text


def test_simulator_settings_ignore_existing_shopify_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """进程环境中的 SHOPIFY_* 配置不会影响本地模拟器的合成配置."""
    monkeypatch.setenv("SHOPIFY_SHOP", ENV_SHOP_SENTINEL)
    monkeypatch.setenv("SHOPIFY_ADMIN_ACCESS_TOKEN", ENV_TOKEN_SENTINEL)
    monkeypatch.setenv("SHOPIFY_CLIENT_ID", ENV_CLIENT_ID_SENTINEL)
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", ENV_CLIENT_SECRET_SENTINEL)

    settings = simulator_shopify_settings()

    assert settings.shop == SIMULATOR_SHOP
    assert settings.admin_access_token is not None
    assert settings.admin_access_token.get_secret_value() == SIMULATOR_ACCESS_TOKEN
    assert settings.client_id is None
    assert settings.client_secret is None


async def test_default_app_keeps_shopify_unavailable(tmp_path: Path) -> None:
    """普通应用入口仍然只装配 sandbox, 不自带本地 Shopify 模拟器."""
    app = build_app(tmp_path)

    response = await request(app, "GET", "/api/v1/executions/platforms")

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {"platform": "sandbox", "available": True},
            {"platform": "shopify", "available": False},
        ]
    }


async def test_shopify_simulator_app_factory_ignores_real_shopify_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式模拟入口不读取模型或店铺凭据, 可在认证下跑通完整本地闭环."""
    database = tmp_path / "simulator-factory.db"
    auth = AuthStore(database)
    auth.ensure_schema()
    auth.create_user("simulator-admin", "模拟管理员", PASSWORD, Role.ADMIN)

    monkeypatch.setenv("SHOPIFY_SHOP", ENV_SHOP_SENTINEL)
    monkeypatch.setenv("SHOPIFY_ADMIN_ACCESS_TOKEN", ENV_TOKEN_SENTINEL)
    monkeypatch.setenv("SHOPIFY_CLIENT_ID", ENV_CLIENT_ID_SENTINEL)
    monkeypatch.setenv("SHOPIFY_CLIENT_SECRET", ENV_CLIENT_SECRET_SENTINEL)
    monkeypatch.setenv("DEEPSEEK_API_KEY", ENV_DEEPSEEK_SENTINEL)
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://deepseek.invalid.example")
    monkeypatch.setenv("SELLERFLOW_DATABASE_URL", SENSITIVE_DB_URL)

    simulator = ShopifySimulator(record_requests=True)
    simulator.drop_next_create_response = True
    app = main_module.create_shopify_simulator_app(
        task_store=ReviewTaskStore(database),
        auth_enabled=True,
        simulator=simulator,
    )
    client, csrf = await login_client(app, "simulator-admin")
    write_headers = {"X-CSRF-Token": csrf}
    try:
        capabilities = await client.get("/api/v1/executions/platforms")
        assert capabilities.status_code == 200
        assert capabilities.json() == {
            "items": [
                {"platform": "sandbox", "available": True},
                {"platform": "shopify", "available": True},
            ]
        }

        created = await client.post(
            "/api/v1/listing-drafts",
            json=SOURCE,
            headers=write_headers,
        )
        assert created.status_code == 200
        created_payload = cast(dict[str, Any], created.json())
        assert created_payload["generator_model"] == LOCAL_MODEL_NAME
        assert created_payload["status"] == "needs_review"
        task_id = str(created_payload["id"])
        facts = {
            str(item["field"]): str(item["value"])
            for item in cast(list[dict[str, Any]], created_payload["facts"])
        }
        assert facts == {
            "product_name": SOURCE["product_name"],
            "brand": "ExampleBrand",
            "material": "304 stainless steel",
        }
        approved = await client.post(
            f"/api/v1/listing-drafts/{task_id}/review",
            json={
                "action": "approve",
                "reviewer_name": "伪造审核人",
                "comment": "本地确定性草稿已人工核对",
            },
            headers=write_headers,
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"

        submitted = await client.post(
            "/api/v1/executions/listings",
            json={
                "listing_task_id": task_id,
                "platform": "shopify",
                "idempotency_key": "simulator-factory-submit",
                "actor": "伪造运营",
            },
            headers=write_headers,
        )
        assert submitted.status_code == 200
        execution = cast(dict[str, Any], submitted.json())
        assert execution["platform"] == "shopify"
        assert execution["status"] == "reconciling"
        assert execution["external_id"] is None
        assert execution["actor"] == "模拟管理员 (simulator-admin)"
        execution_id = str(execution["id"])
        assert len(simulator.products) == 1

        reconciled = await client.post(
            f"/api/v1/executions/{execution_id}/reconcile",
            json={"idempotency_key": "simulator-factory-reconcile", "actor": "伪造主管"},
            headers=write_headers,
        )
        paused = await client.post(
            f"/api/v1/executions/{execution_id}/pause",
            json={"idempotency_key": "simulator-factory-pause", "actor": "伪造运营"},
            headers=write_headers,
        )
        resumed = await client.post(
            f"/api/v1/executions/{execution_id}/resume",
            json={"idempotency_key": "simulator-factory-resume", "actor": "伪造运营"},
            headers=write_headers,
        )

        assert reconciled.status_code == 200
        assert reconciled.json()["status"] == "active"
        assert reconciled.json()["external_id"] == "gid://shopify/Product/1001"
        assert paused.status_code == 200
        assert paused.json()["status"] == "paused"
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "active"
        assert simulator.products["gid://shopify/Product/1001"]["status"] == "ACTIVE"

        audit = await client.get(
            "/api/v1/audit-events",
            params={"domain": "execution", "limit": 100},
        )
        exported = await client.get(
            "/api/v1/audit-events/export",
            params={"domain": "execution"},
        )
        assert audit.status_code == 200
        assert exported.status_code == 200
        assert exported.content.startswith(b"\xef\xbb\xbf")
        audit_payload = cast(dict[str, Any], audit.json())
        csv_text = exported.content.decode("utf-8-sig")

        serialized = json.dumps(
            {
                "capabilities": capabilities.json(),
                "submitted": submitted.json(),
                "reconciled": reconciled.json(),
                "paused": paused.json(),
                "resumed": resumed.json(),
                "audit": audit_payload,
            },
            ensure_ascii=False,
        )
        _assert_no_sensitive_text(serialized)
        _assert_no_sensitive_text(csv_text)
        for secret in (
            ENV_SHOP_SENTINEL,
            ENV_TOKEN_SENTINEL,
            ENV_CLIENT_ID_SENTINEL,
            ENV_CLIENT_SECRET_SENTINEL,
            ENV_DEEPSEEK_SENTINEL,
            SIMULATOR_ACCESS_TOKEN,
            SIMULATOR_SHOP_DOMAIN,
            SIMULATOR_GRAPHQL_URL,
        ):
            assert secret not in serialized
            assert secret not in csv_text
        for outbound in simulator.graphql_requests:
            outbound_text = outbound.content.decode("utf-8")
            for secret in (
                SENSITIVE_SOURCE,
                SENSITIVE_DB_URL,
                ENV_DEEPSEEK_SENTINEL,
                ENV_SHOP_SENTINEL,
                ENV_TOKEN_SENTINEL,
                SIMULATOR_ACCESS_TOKEN,
            ):
                assert secret not in outbound_text
    finally:
        await client.aclose()


async def test_simulator_runs_submit_pause_resume_with_idempotency(tmp_path: Path) -> None:
    """模拟器支持完整提交、幂等重放、暂停与恢复, 并写入安全审计与 CSV."""
    simulator = ShopifySimulator(record_requests=True)
    app = build_app(tmp_path, shopify=create_shopify_simulator_adapter(simulator))
    task_id, _ = await approved_task(app, feedback_note=f"误报理由: {SENSITIVE_FEEDBACK}")
    submit_payload: dict[str, Any] = {
        "listing_task_id": task_id,
        "platform": "shopify",
        "idempotency_key": "simulator-lifecycle-submit",
        "actor": "运营",
    }

    submitted = await request(app, "POST", "/api/v1/executions/listings", submit_payload)
    assert submitted.status_code == 200
    execution = cast(dict[str, Any], submitted.json())
    execution_id = str(execution["id"])
    assert execution["platform"] == "shopify"
    assert execution["status"] == "active"
    assert execution["external_id"] == "gid://shopify/Product/1001"
    assert len(simulator.products) == 1

    repeated = await request(app, "POST", "/api/v1/executions/listings", submit_payload)
    assert repeated.status_code == 200
    assert repeated.json()["id"] == execution_id
    assert len(simulator.products) == 1
    assert len(simulator.graphql_requests) == 1

    paused = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "simulator-lifecycle-pause", "actor": "运营"},
    )
    resumed = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/resume",
        {"idempotency_key": "simulator-lifecycle-resume", "actor": "运营"},
    )

    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "active"
    assert simulator.products["gid://shopify/Product/1001"]["status"] == "ACTIVE"
    assert len(simulator.graphql_requests) == 3

    outbound = simulator.graphql_requests[0]
    assert str(outbound.url) == SIMULATOR_GRAPHQL_URL
    assert outbound.headers["x-shopify-access-token"] == SIMULATOR_ACCESS_TOKEN
    assert "authorization" not in outbound.headers
    assert "cookie" not in outbound.headers
    body = _graphql_payload(outbound)
    assert "productCreate(product: $product)" in str(body["query"])
    variables = cast(dict[str, Any], body["variables"])
    product = cast(dict[str, Any], variables["product"])
    assert set(product) == {
        "title",
        "descriptionHtml",
        "handle",
        "status",
        "metafields",
    }
    assert product["handle"] == f"sellerflow-{execution_id}"
    assert product["status"] == "ACTIVE"
    description_html = str(product["descriptionHtml"])
    assert "<script>" not in description_html
    assert "&lt;script&gt;x&lt;/script&gt;" in description_html
    raw_body = outbound.content.decode("utf-8")
    for forbidden in (
        "source_fields",
        "evidence",
        "facts",
        "review_comment",
        "feedback",
        "source_text",
        SENSITIVE_SOURCE,
        SENSITIVE_FEEDBACK,
        SENSITIVE_DB_URL,
        SENSITIVE_COOKIE,
        SENSITIVE_AUTH,
        SIMULATOR_ACCESS_TOKEN,
    ):
        assert forbidden not in raw_body

    capabilities = await request(app, "GET", "/api/v1/executions/platforms")
    audit = await request(
        app,
        "GET",
        "/api/v1/audit-events",
        params={"domain": "execution", "limit": 100},
    )
    exported = await request(
        app,
        "GET",
        "/api/v1/audit-events/export",
        params={"domain": "execution"},
    )

    assert capabilities.status_code == 200
    assert capabilities.json() == {
        "items": [
            {"platform": "sandbox", "available": True},
            {"platform": "shopify", "available": True},
        ]
    }
    assert audit.status_code == 200
    audit_payload = cast(dict[str, Any], audit.json())
    audit_items = cast(list[dict[str, Any]], audit_payload["items"])
    event_types = {str(item["event_type"]) for item in audit_items}
    assert {"submission_confirmed", "pause_confirmed", "resume_confirmed"} <= event_types
    assert any(item["summary"] == "平台提交已确认" for item in audit_items)
    assert exported.status_code == 200
    assert exported.content.startswith(b"\xef\xbb\xbf")
    csv_text = exported.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert "事件时间(UTC)" in rows[0]
    assert "事件类型" in rows[0]
    for output in (
        json.dumps(execution, ensure_ascii=False),
        json.dumps(paused.json(), ensure_ascii=False),
        json.dumps(resumed.json(), ensure_ascii=False),
        json.dumps(capabilities.json(), ensure_ascii=False),
        json.dumps(audit_payload, ensure_ascii=False),
        csv_text,
    ):
        _assert_no_sensitive_text(output)


async def test_lost_create_response_reconciles_by_handle_without_duplicate(
    tmp_path: Path,
) -> None:
    """创建已写入内存但响应丢失时进入待对账, 按确定性 handle 读回且不重复创建."""
    simulator = ShopifySimulator(record_requests=True)
    simulator.drop_next_create_response = True
    app = build_app(tmp_path, shopify=create_shopify_simulator_adapter(simulator))
    task_id, _ = await approved_task(app)

    uncertain = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "simulator-lost-create",
            "actor": "运营",
        },
    )

    assert uncertain.status_code == 200
    assert uncertain.json()["status"] == "reconciling"
    assert uncertain.json()["external_id"] is None
    execution_id = str(uncertain.json()["id"])
    assert len(simulator.products) == 1

    reconciled = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/reconcile",
        {"idempotency_key": "simulator-reconcile-handle", "actor": "主管"},
    )

    assert reconciled.status_code == 200
    assert reconciled.json()["status"] == "active"
    assert reconciled.json()["external_id"] == "gid://shopify/Product/1001"
    assert len(simulator.products) == 1
    assert len(simulator.graphql_requests) == 2
    create_requests = [
        item
        for item in simulator.graphql_requests
        if "productCreate(" in str(_graphql_payload(item)["query"])
    ]
    assert len(create_requests) == 1
    readback = _graphql_payload(simulator.graphql_requests[1])
    assert "productByIdentifier(identifier: $identifier)" in str(readback["query"])
    assert readback["variables"] == {"identifier": {"handle": f"sellerflow-{execution_id}"}}


async def test_lost_update_responses_reconcile_by_external_id(tmp_path: Path) -> None:
    """暂停或恢复已生效但响应丢失时按商品编号读回, 对账不重发写命令."""
    simulator = ShopifySimulator(record_requests=True)
    app = build_app(tmp_path, shopify=create_shopify_simulator_adapter(simulator))
    task_id, _ = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "simulator-update-submit",
            "actor": "运营",
        },
    )
    assert submitted.status_code == 200
    execution_id = str(submitted.json()["id"])
    product_id = "gid://shopify/Product/1001"

    simulator.drop_next_update_response = True
    uncertain_pause = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "simulator-lost-pause", "actor": "运营"},
    )
    assert uncertain_pause.json()["status"] == "reconciling"
    reconciled_pause = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/reconcile",
        {"idempotency_key": "simulator-reconcile-pause", "actor": "主管"},
    )
    assert reconciled_pause.status_code == 200
    assert reconciled_pause.json()["status"] == "paused"
    assert simulator.products[product_id]["status"] == "DRAFT"

    simulator.drop_next_update_response = True
    uncertain_resume = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/resume",
        {"idempotency_key": "simulator-lost-resume", "actor": "运营"},
    )
    assert uncertain_resume.json()["status"] == "reconciling"
    reconciled_resume = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/reconcile",
        {"idempotency_key": "simulator-reconcile-resume", "actor": "主管"},
    )
    assert reconciled_resume.status_code == 200
    assert reconciled_resume.json()["status"] == "active"
    assert simulator.products[product_id]["status"] == "ACTIVE"

    update_requests = [
        item
        for item in simulator.graphql_requests
        if "productUpdate(" in str(_graphql_payload(item)["query"])
    ]
    assert len(update_requests) == 2
    readback = _graphql_payload(simulator.graphql_requests[-1])
    assert "SellerFlowProductById" in str(readback["query"])
    assert readback["variables"] == {"id": product_id}


async def test_graphql_error_enters_reconciling_and_unknown_operation_is_rejected(
    tmp_path: Path,
) -> None:
    """顶层 GraphQL 错误不能伪装成功, 模拟器也拒绝未知操作且不返回数据."""
    simulator = ShopifySimulator(record_requests=True)
    simulator.reject_next_with_graphql_error = True
    app = build_app(tmp_path, shopify=create_shopify_simulator_adapter(simulator))
    task_id, _ = await approved_task(app)

    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "simulator-graphql-error",
            "actor": "运营",
        },
    )

    assert submitted.status_code == 200
    assert submitted.json()["status"] == "reconciling"
    assert submitted.json()["external_id"] is None
    assert simulator.products == {}

    transport = simulator.transport()
    async with httpx.AsyncClient(transport=transport) as client:
        unsupported = await client.post(
            SIMULATOR_GRAPHQL_URL,
            headers={"X-Shopify-Access-Token": SIMULATOR_ACCESS_TOKEN},
            json={"query": "query Unsupported { shop { name } }", "variables": {}},
        )
        unauthorized = await client.post(
            SIMULATOR_GRAPHQL_URL,
            headers={"X-Shopify-Access-Token": "wrong-token"},
            json={"query": "query Unsupported { shop { name } }", "variables": {}},
        )

    assert unsupported.status_code == 200
    unsupported_payload = cast(dict[str, Any], unsupported.json())
    assert "errors" in unsupported_payload
    assert "data" not in unsupported_payload
    assert unauthorized.status_code == 401
