"""Shopify 开发测试店连接器测试: 协议、白名单、对账、权限与脱敏."""

import asyncio
import csv
import io
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr

from sellerflow import main as main_module
from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution import shopify as shopify_module
from sellerflow.execution.errors import (
    PlatformDefinitiveError,
    PlatformNotConfiguredError,
    PlatformUnknownOutcomeError,
)
from sellerflow.execution.models import ApprovedListingAttribute, ApprovedListingPayload
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.shopify import ShopifyPlatformAdapter, ShopifySettings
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

SHOP = "demo-shop"
SHOP_DOMAIN = f"{SHOP}.myshopify.com"
GRAPHQL_URL = f"https://{SHOP_DOMAIN}/admin/api/2026-10/graphql.json"
TOKEN_URL = f"https://{SHOP_DOMAIN}/admin/oauth/access_token"
DIRECT_TOKEN = "shpat_direct_secret_token_9f3a"
DIRECT_TOKEN_SECRET = SecretStr(DIRECT_TOKEN)
CLIENT_ID = "client-id-sentinel-9f3a"
CLIENT_SECRET = "client-secret-sentinel-9f3a"
CACHED_TOKEN = "shpat_cached_secret_token_9f3a"
SENSITIVE_SOURCE = "SECRET_SOURCE_TEXT_9f3a"
SENSITIVE_FEEDBACK = "SECRET_FEEDBACK_REASON_9f3a"
SENSITIVE_THIRD_PARTY = "SECRET_THIRD_PARTY_ERROR_9f3a"
SENSITIVE_DB_URL = "postgresql://reviewer:db-secret-9f3a@db.internal/sellerflow"
SENSITIVE_COOKIE = "sellerflow_session=SECRET_COOKIE_9f3a"
SENSITIVE_AUTH = "Bearer SECRET_AUTHORIZATION_9f3a"
ALLOWED_DRAFT_ONLY = "ALLOWED_DRAFT_BODY_ONLY_9f3a"
FORMULA_ACTOR = "=cmd|' /C calc'!A0"

SOURCE: dict[str, Any] = {
    "sku": "SHOP-BTL-001",
    "product_name": "Shopify 测试保温杯",
    "target_marketplace": "amazon_us",
    "source_text": (
        "品牌: ExampleBrand\n材质: 304 stainless steel\n"
        f"内部原文: {SENSITIVE_SOURCE}\n数据库: {SENSITIVE_DB_URL}"
    ),
}


class FakeGenerator:
    """返回固定且可核验的草稿, 不调用真实模型服务."""

    @property
    def model_name(self) -> str:
        """返回固定模拟模型名, 不包含任何凭据或提示词内容."""
        return "shopify-fake-model"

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


def fake_shopify_settings(
    *,
    shop: str = SHOP,
    admin_access_token: SecretStr | None = DIRECT_TOKEN_SECRET,
    client_id: SecretStr | None = None,
    client_secret: SecretStr | None = None,
) -> ShopifySettings:
    """显式构造不读取进程环境变量的 Shopify 测试配置."""
    return ShopifySettings(
        shop=shop,
        admin_access_token=admin_access_token,
        client_id=client_id,
        client_secret=client_secret,
        timeout_seconds=1.0,
    )


def direct_shopify_adapter(
    transport: httpx.AsyncBaseTransport,
) -> ShopifyPlatformAdapter:
    """创建使用测试传输层的直连令牌适配器, 禁止真实网络访问."""
    return ShopifyPlatformAdapter(fake_shopify_settings(), transport=transport)


def client_credentials_shopify_adapter(
    transport: httpx.AsyncBaseTransport,
) -> ShopifyPlatformAdapter:
    """创建使用客户端凭据的测试适配器, 不读取进程环境变量."""
    return ShopifyPlatformAdapter(
        fake_shopify_settings(
            admin_access_token=None,
            client_id=SecretStr(CLIENT_ID),
            client_secret=SecretStr(CLIENT_SECRET),
        ),
        transport=transport,
    )


def approved_payload() -> ApprovedListingPayload:
    """构造适配器单元测试直接使用的白名单载荷."""
    return ApprovedListingPayload(
        sku="SHOP-BTL-001",
        title="ExampleBrand Stainless Steel Bottle",
        key_points=["Made with 304 stainless steel."],
        description=f"A stainless steel bottle. {ALLOWED_DRAFT_ONLY}.",
        search_terms=["stainless steel bottle"],
        attributes=[ApprovedListingAttribute(name="material", value="304 stainless steel")],
    )


class FakeShopify:
    """模拟 Shopify Admin GraphQL 开发测试店, 记录每个出站请求."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.graphql_requests: list[httpx.Request] = []
        self.token_requests: list[httpx.Request] = []
        self.products: dict[str, dict[str, object]] = {}
        self.handles: dict[str, str] = {}
        self.next_product_number = 1001
        self.token_response: dict[str, object] = {
            "access_token": CACHED_TOKEN,
            "expires_in": 3600,
        }
        self.next_graphql_error: tuple[int, str] | None = None
        self.drop_next_create_response = False
        self.drop_next_update_response = False

    def transport(self) -> httpx.MockTransport:
        """返回把全部 HTTP 调用路由到内存店铺的测试传输层."""
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        """按固定端点和 GraphQL 操作返回可预测的内存响应."""
        self.requests.append(request)
        if str(request.url) == TOKEN_URL:
            self.token_requests.append(request)
            return httpx.Response(200, json=self.token_response)
        self.graphql_requests.append(request)
        if request.method != "POST" or str(request.url) != GRAPHQL_URL:
            return httpx.Response(404, text=f"unexpected endpoint {SENSITIVE_THIRD_PARTY}")
        body = cast(dict[str, Any], json.loads(request.content))
        query = body.get("query")
        variables = body.get("variables")
        if not isinstance(query, str) or not isinstance(variables, dict):
            return httpx.Response(400, text=f"bad request {SENSITIVE_THIRD_PARTY}")
        if self.next_graphql_error is not None:
            status_code, text = self.next_graphql_error
            self.next_graphql_error = None
            return httpx.Response(status_code, text=text)
        variable_map = cast(dict[str, object], variables)
        if "productCreate(" in query:
            return self._create_product(variable_map)
        if "productUpdate(" in query:
            return self._update_product(variable_map)
        if "productByIdentifier(" in query:
            return self._product_by_handle(variable_map)
        if "SellerFlowProductById" in query:
            return self._product_by_id(variable_map)
        return httpx.Response(
            200,
            json={"errors": [{"message": f"unsupported operation {SENSITIVE_THIRD_PARTY}"}]},
        )

    def _create_product(self, variables: dict[str, object]) -> httpx.Response:
        """按输入创建内存商品; 可模拟已落库但响应丢失."""
        product_input = cast(dict[str, object], variables["product"])
        product_id = f"gid://shopify/Product/{self.next_product_number}"
        self.next_product_number += 1
        handle = str(product_input["handle"])
        product: dict[str, object] = {
            "id": product_id,
            "handle": handle,
            "status": str(product_input["status"]),
        }
        self.products[product_id] = product
        self.handles[handle] = product_id
        if self.drop_next_create_response:
            self.drop_next_create_response = False
            raise httpx.ReadTimeout("simulated lost create response")
        return self._mutation_response("productCreate", product)

    def _update_product(self, variables: dict[str, object]) -> httpx.Response:
        """按输入更新内存商品; 可模拟已生效但响应丢失."""
        product_input = cast(dict[str, object], variables["product"])
        product_id = str(product_input["id"])
        existing = self.products.get(product_id)
        if existing is None:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "productUpdate": {
                            "product": None,
                            "userErrors": [
                                {
                                    "field": ["id"],
                                    "message": f"not found {SENSITIVE_THIRD_PARTY}",
                                }
                            ],
                        }
                    }
                },
            )
        updated = {**existing, "status": str(product_input["status"])}
        self.products[product_id] = updated
        if self.drop_next_update_response:
            self.drop_next_update_response = False
            raise httpx.ReadTimeout("simulated lost update response")
        return self._mutation_response("productUpdate", updated)

    def _product_by_handle(self, variables: dict[str, object]) -> httpx.Response:
        """按确定性 handle 返回商品, 用于提交结果未知后的读回对账."""
        identifier = cast(dict[str, object], variables["identifier"])
        product_id = self.handles.get(str(identifier["handle"]))
        product = self.products.get(product_id) if product_id is not None else None
        return httpx.Response(200, json={"data": {"productByIdentifier": product}})

    def _product_by_id(self, variables: dict[str, object]) -> httpx.Response:
        """按已保存的外部编号返回商品, 用于暂停或恢复结果对账."""
        product = self.products.get(str(variables["id"]))
        return httpx.Response(200, json={"data": {"product": product}})

    @staticmethod
    def _mutation_response(field_name: str, product: dict[str, object]) -> httpx.Response:
        """构造成功 mutation 响应并保持 userErrors 为空."""
        return httpx.Response(
            200,
            json={
                "data": {
                    field_name: {
                        "product": product,
                        "userErrors": [],
                    }
                }
            },
        )


def build_app(
    tmp_path: Path,
    *,
    sandbox: SandboxPlatformAdapter | None = None,
    shopify: ShopifyPlatformAdapter | None = None,
    database: Path | None = None,
    auth_enabled: bool = False,
) -> Any:
    """构造共享临时数据库的完整应用, 只装配显式传入的适配器."""
    db_path = database if database is not None else tmp_path / "shopify-test.db"
    return create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(db_path),
        execution_store=ExecutionStore(db_path),
        platform_adapter=sandbox if sandbox is not None else SandboxPlatformAdapter(),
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


def _graphql_payload(request: httpx.Request) -> dict[str, Any]:
    """解析已记录的 GraphQL 请求正文, 供断言请求结构使用."""
    return cast(dict[str, Any], json.loads(request.content))


def _assert_no_sensitive_text(text: str) -> None:
    """断言所有外部可控敏感文本都没有进入响应、审计或导出."""
    for secret in (
        DIRECT_TOKEN,
        CACHED_TOKEN,
        CLIENT_SECRET,
        CLIENT_ID,
        SENSITIVE_SOURCE,
        SENSITIVE_FEEDBACK,
        SENSITIVE_THIRD_PARTY,
        SENSITIVE_DB_URL,
        SENSITIVE_COOKIE,
        SENSITIVE_AUTH,
        ALLOWED_DRAFT_ONLY,
        "source_fields",
    ):
        assert secret not in text


def test_shopify_settings_reject_invalid_shop_and_ambiguous_credentials() -> None:
    """非法店铺域名、缺失凭据和直连/客户端凭据混用都在启动时被拒绝."""
    for invalid_shop in (
        "",
        "https://demo-shop.myshopify.com",
        "demo-shop.myshopify.com.evil.example",
        "nested.demo-shop.myshopify.com",
        "demo-shop.myshopify.com/admin",
        "demo shop",
    ):
        with pytest.raises(PlatformNotConfiguredError):
            ShopifyPlatformAdapter(fake_shopify_settings(shop=invalid_shop))

    with pytest.raises(PlatformNotConfiguredError):
        ShopifyPlatformAdapter(
            fake_shopify_settings(
                admin_access_token=None,
                client_id=None,
                client_secret=None,
            )
        )
    with pytest.raises(PlatformNotConfiguredError):
        ShopifyPlatformAdapter(
            fake_shopify_settings(
                client_id=SecretStr(CLIENT_ID),
                client_secret=None,
            )
        )
    with pytest.raises(PlatformNotConfiguredError):
        ShopifyPlatformAdapter(
            fake_shopify_settings(
                client_id=SecretStr(CLIENT_ID),
                client_secret=SecretStr(CLIENT_SECRET),
            )
        )


async def test_shopify_settings_normalize_shop_domain_for_fixed_endpoint() -> None:
    """裸子域和完整 myshopify 域名都会归一化到同一固定 HTTPS 端点."""
    fake = FakeShopify()
    settings = fake_shopify_settings(shop=f"  {SHOP.upper()}.Myshopify.com  ")
    adapter = ShopifyPlatformAdapter(settings, transport=fake.transport())

    observation = await adapter.get_listing_state(operation_key="op-normalize", external_id=None)

    assert observation.exists is False
    assert len(fake.graphql_requests) == 1
    assert str(fake.graphql_requests[0].url) == GRAPHQL_URL
    assert fake.graphql_requests[0].url.scheme == "https"


async def test_default_platform_is_sandbox_and_shopify_routing_is_isolated(
    tmp_path: Path,
) -> None:
    """未指定平台时仍走 sandbox, sandbox 与 Shopify 互不触达对方适配器."""
    sandbox = SandboxPlatformAdapter()
    fake = FakeShopify()
    shopify = direct_shopify_adapter(fake.transport())
    app = build_app(tmp_path, sandbox=sandbox, shopify=shopify)
    default_task_id, _ = await approved_task(app)
    shopify_task_id, _ = await approved_task(app)

    default_submit = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {"listing_task_id": default_task_id, "idempotency_key": "default-sandbox", "actor": "运营"},
    )
    shopify_submit = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": shopify_task_id,
            "platform": "shopify",
            "idempotency_key": "explicit-shopify",
            "actor": "运营",
        },
    )
    cross_platform_conflict = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": default_task_id,
            "platform": "shopify",
            "idempotency_key": "default-sandbox",
            "actor": "运营",
        },
    )

    assert default_submit.status_code == 200
    assert default_submit.json()["platform"] == "sandbox"
    assert default_submit.json()["external_id"].startswith("sandbox-SHOP-BTL-001-")
    assert sandbox.effect_count == 1
    assert shopify_submit.status_code == 200
    assert shopify_submit.json()["platform"] == "shopify"
    assert shopify_submit.json()["external_id"] == "gid://shopify/Product/1001"
    assert sandbox.effect_count == 1
    assert len(fake.graphql_requests) == 1
    assert cross_platform_conflict.status_code == 409
    assert cross_platform_conflict.json()["detail"] == "提交幂等键已用于其他平台"


async def test_platform_capabilities_default_to_sandbox_only(tmp_path: Path) -> None:
    """普通入口不读取 Shopify 配置, 能力接口只能报告 sandbox 可用."""
    app = build_app(tmp_path)

    response = await request(app, "GET", "/api/v1/executions/platforms")

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {"platform": "sandbox", "available": True},
            {"platform": "shopify", "available": False},
        ]
    }


async def test_platform_capabilities_report_explicit_adapter_without_leaking_config(
    tmp_path: Path,
) -> None:
    """显式注入 Shopify 适配器后只报告可用, 响应不含店铺、令牌或配置细节."""
    fake = FakeShopify()
    app = build_app(tmp_path, shopify=client_credentials_shopify_adapter(fake.transport()))

    response = await request(app, "GET", "/api/v1/executions/platforms")

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {"platform": "sandbox", "available": True},
            {"platform": "shopify", "available": True},
        ]
    }
    serialized = json.dumps(response.json(), ensure_ascii=False)
    for secret in (
        DIRECT_TOKEN,
        CACHED_TOKEN,
        CLIENT_ID,
        CLIENT_SECRET,
        SHOP_DOMAIN,
        GRAPHQL_URL,
        TOKEN_URL,
        SENSITIVE_DB_URL,
        SENSITIVE_COOKIE,
        SENSITIVE_AUTH,
    ):
        assert secret not in serialized
    assert fake.requests == []


async def test_platform_capabilities_require_authenticated_read_permission(
    tmp_path: Path,
) -> None:
    """匿名读取能力接口返回固定 401; 已登录只读角色仍可按 execution:read 查询."""
    database = tmp_path / "platform-capabilities-auth.db"
    build_app(tmp_path, database=database, auth_enabled=True)
    auth = AuthStore(database)
    auth.create_user("capability-auditor", "能力审计", "correct-horse-battery", Role.AUDITOR)
    app = build_app(tmp_path, database=database, auth_enabled=True)

    anonymous = await request(app, "GET", "/api/v1/executions/platforms")
    auditor, _csrf = await login_client(app, "capability-auditor")
    try:
        accepted = await auditor.get("/api/v1/executions/platforms")
    finally:
        await auditor.aclose()

    assert anonymous.status_code == 401
    assert anonymous.json() == {"detail": "请先登录"}
    assert accepted.status_code == 200
    assert accepted.json()["items"] == [
        {"platform": "sandbox", "available": True},
        {"platform": "shopify", "available": False},
    ]


async def test_unconfigured_shopify_returns_503_without_creating_execution(
    tmp_path: Path,
) -> None:
    """未显式注入 Shopify 连接器时返回固定 503, 且不会留下本地执行意图."""
    app = build_app(tmp_path)
    task_id, _ = await approved_task(app)

    refused = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "unconfigured-shopify",
            "actor": "运营",
        },
    )
    executions = await request(app, "GET", "/api/v1/executions")

    assert refused.status_code == 503
    assert refused.json()["detail"] == "Shopify 开发测试店连接器未配置"
    assert executions.status_code == 200
    assert executions.json()["total"] == 0


async def test_restart_without_shopify_adapter_returns_503_before_new_action(
    tmp_path: Path,
) -> None:
    """已有 Shopify 执行在未装配连接器的进程中只能读历史, 新动作固定返回 503."""
    database = tmp_path / "shopify-restart.db"
    fake = FakeShopify()
    configured = build_app(
        tmp_path,
        shopify=direct_shopify_adapter(fake.transport()),
        database=database,
    )
    task_id, _ = await approved_task(configured)
    submitted = await request(
        configured,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "shopify-before-restart",
            "actor": "运营",
        },
    )
    execution_id = str(submitted.json()["id"])

    restarted = build_app(tmp_path, database=database)
    pause = await request(
        restarted,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "shopify-pause-after-restart", "actor": "运营"},
    )
    detail = await request(restarted, "GET", f"/api/v1/executions/{execution_id}")

    assert pause.status_code == 503
    assert pause.json()["detail"] == "Shopify 开发测试店连接器未配置"
    assert detail.status_code == 200
    assert detail.json()["status"] == "active"
    assert len(detail.json()["actions"]) == 1
    assert len(fake.graphql_requests) == 1


async def test_shopify_history_is_queryable_by_platform_filter_without_connector(
    tmp_path: Path,
) -> None:
    """重启后无 Shopify 连接器仍可按平台筛选历史执行, 响应不泄露凭据或原文."""
    database = tmp_path / "shopify-history-filter.db"
    fake = FakeShopify()
    configured = build_app(
        tmp_path,
        shopify=direct_shopify_adapter(fake.transport()),
        database=database,
    )
    shopify_task, _ = await approved_task(
        configured, feedback_note=f"误报理由: {SENSITIVE_FEEDBACK}"
    )
    submitted = await request(
        configured,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": shopify_task,
            "platform": "shopify",
            "idempotency_key": "shopify-history-filter",
            "actor": "运营",
        },
    )
    assert submitted.status_code == 200
    execution_id = str(submitted.json()["id"])

    sandbox_task, _ = await approved_task(configured)
    sandbox_submit = await request(
        configured,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": sandbox_task,
            "idempotency_key": "sandbox-history-filter",
            "actor": "运营",
        },
    )
    assert sandbox_submit.status_code == 200

    restarted = build_app(tmp_path, database=database)
    filtered = await request(
        restarted,
        "GET",
        "/api/v1/executions",
        params={"platform": "shopify", "status": "active", "limit": 20, "offset": 0},
    )
    capabilities = await request(restarted, "GET", "/api/v1/executions/platforms")

    assert filtered.status_code == 200
    payload = filtered.json()
    assert payload["total"] == 1
    assert payload["items"][0]["id"] == execution_id
    assert payload["items"][0]["platform"] == "shopify"
    assert capabilities.status_code == 200
    assert capabilities.json() == {
        "items": [
            {"platform": "sandbox", "available": True},
            {"platform": "shopify", "available": False},
        ]
    }
    _assert_no_sensitive_text(json.dumps(filtered.json(), ensure_ascii=False))
    assert len(fake.graphql_requests) == 1


async def test_direct_token_uses_fixed_endpoint_and_whitelist_only_payload(
    tmp_path: Path,
) -> None:
    """直连令牌只进官方请求头, 请求正文仅包含白名单草稿字段并做 HTML 转义."""
    fake = FakeShopify()
    shopify = direct_shopify_adapter(fake.transport())
    app = build_app(tmp_path, shopify=shopify)
    task_id, _ = await approved_task(app, feedback_note=f"误报理由: {SENSITIVE_FEEDBACK}")

    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "shopify-direct-success",
            "actor": "运营小王",
        },
    )

    assert submitted.status_code == 200
    execution = cast(dict[str, Any], submitted.json())
    assert execution["platform"] == "shopify"
    assert execution["status"] == "active"
    assert execution["external_id"] == "gid://shopify/Product/1001"
    assert execution["actor"] == "运营小王"
    assert len(fake.requests) == 1
    assert fake.token_requests == []
    outbound = fake.graphql_requests[0]
    assert str(outbound.url) == GRAPHQL_URL
    assert outbound.headers["x-shopify-access-token"] == DIRECT_TOKEN
    assert "authorization" not in outbound.headers
    assert "cookie" not in outbound.headers
    assert outbound.headers["content-type"].startswith("application/json")
    assert DIRECT_TOKEN not in str(outbound.url)

    raw_body = outbound.content.decode("utf-8")
    body = _graphql_payload(outbound)
    query = str(body["query"])
    variables = cast(dict[str, Any], body["variables"])
    product = cast(dict[str, Any], variables["product"])
    assert "productCreate(product: $product)" in query
    assert set(product) == {
        "title",
        "descriptionHtml",
        "handle",
        "status",
        "metafields",
    }
    assert product["title"] == "ExampleBrand Stainless Steel Bottle"
    assert product["handle"] == f"sellerflow-{execution['id']}"
    assert product["status"] == "ACTIVE"
    description_html = str(product["descriptionHtml"])
    assert (
        f"<p>A stainless steel bottle. {ALLOWED_DRAFT_ONLY}. &lt;script&gt;x&lt;/script&gt;</p>"
        in (description_html)
    )
    assert "<script>" not in description_html
    assert "<li>Made with 304 stainless steel.</li>" in description_html
    metafields = cast(list[dict[str, Any]], product["metafields"])
    assert len(metafields) == 1
    assert metafields[0]["namespace"] == "sellerflow"
    assert metafields[0]["key"] == "listing_payload"
    assert metafields[0]["type"] == "json"
    metafield_value = cast(dict[str, Any], json.loads(str(metafields[0]["value"])))
    assert metafield_value == {
        "sku": "SHOP-BTL-001",
        "search_terms": ["stainless steel bottle"],
        "attributes": [{"name": "material", "value": "304 stainless steel"}],
    }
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
        DIRECT_TOKEN,
        SENSITIVE_COOKIE,
        SENSITIVE_AUTH,
    ):
        assert forbidden not in raw_body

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
    assert audit.status_code == 200
    assert exported.status_code == 200
    _assert_no_sensitive_text(json.dumps(execution, ensure_ascii=False))
    _assert_no_sensitive_text(json.dumps(audit.json(), ensure_ascii=False))
    _assert_no_sensitive_text(exported.content.decode("utf-8-sig"))
    assert "平台提交已确认" in json.dumps(audit.json(), ensure_ascii=False)


async def test_pause_and_resume_use_product_update_and_confirm_states(tmp_path: Path) -> None:
    """暂停与恢复发送固定 ProductUpdateInput, 并以返回状态确认执行结果."""
    fake = FakeShopify()
    app = build_app(tmp_path, shopify=direct_shopify_adapter(fake.transport()))
    task_id, _ = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "shopify-lifecycle-submit",
            "actor": "运营",
        },
    )
    execution_id = str(submitted.json()["id"])

    paused = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "shopify-lifecycle-pause", "actor": "运营"},
    )
    resumed = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/resume",
        {"idempotency_key": "shopify-lifecycle-resume", "actor": "运营"},
    )

    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "active"
    assert len(fake.graphql_requests) == 3
    update_requests = fake.graphql_requests[1:]
    for graphql_request, expected_status in zip(update_requests, ("DRAFT", "ACTIVE"), strict=True):
        body = _graphql_payload(graphql_request)
        assert "productUpdate(product: $product)" in str(body["query"])
        variables = cast(dict[str, Any], body["variables"])
        assert variables == {
            "product": {"id": "gid://shopify/Product/1001", "status": expected_status}
        }


async def test_lost_submit_response_reconciles_by_deterministic_handle(tmp_path: Path) -> None:
    """提交已落库但响应丢失时进入待对账, 随后按确定性 handle 读回而不重复创建."""
    fake = FakeShopify()
    fake.drop_next_create_response = True
    app = build_app(tmp_path, shopify=direct_shopify_adapter(fake.transport()))
    task_id, _ = await approved_task(app)

    uncertain = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "shopify-lost-submit",
            "actor": "运营",
        },
    )

    assert uncertain.status_code == 200
    assert uncertain.json()["status"] == "reconciling"
    assert uncertain.json()["external_id"] is None
    assert uncertain.json()["actions"][-1]["status"] == "unknown"
    execution_id = str(uncertain.json()["id"])
    assert len(fake.products) == 1

    reconciled = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/reconcile",
        {"idempotency_key": "shopify-reconcile-handle", "actor": "主管"},
    )

    assert reconciled.status_code == 200
    assert reconciled.json()["status"] == "active"
    assert reconciled.json()["external_id"] == "gid://shopify/Product/1001"
    assert len(fake.products) == 1
    assert len(fake.graphql_requests) == 2
    readback = _graphql_payload(fake.graphql_requests[1])
    assert "productByIdentifier(identifier: $identifier)" in str(readback["query"])
    assert readback["variables"] == {"identifier": {"handle": f"sellerflow-{execution_id}"}}


async def test_lost_pause_response_reconciles_by_external_id(tmp_path: Path) -> None:
    """暂停已生效但响应丢失时按已保存商品编号读回, 不再次发送暂停写入."""
    fake = FakeShopify()
    app = build_app(tmp_path, shopify=direct_shopify_adapter(fake.transport()))
    task_id, _ = await approved_task(app)
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "shopify-pause-unknown-submit",
            "actor": "运营",
        },
    )
    execution_id = str(submitted.json()["id"])
    fake.drop_next_update_response = True

    uncertain = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "shopify-pause-unknown", "actor": "运营"},
    )
    reconciled = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/reconcile",
        {"idempotency_key": "shopify-pause-reconcile", "actor": "主管"},
    )

    assert uncertain.json()["status"] == "reconciling"
    assert reconciled.json()["status"] == "paused"
    assert reconciled.json()["external_id"] == "gid://shopify/Product/1001"
    assert len(fake.graphql_requests) == 3
    updates = [
        request_item
        for request_item in fake.graphql_requests
        if "productUpdate(" in str(_graphql_payload(request_item)["query"])
    ]
    assert len(updates) == 1
    readback = _graphql_payload(fake.graphql_requests[-1])
    assert "SellerFlowProductById" in str(readback["query"])
    assert readback["variables"] == {"id": "gid://shopify/Product/1001"}


def _error_response(status_code: int, text: str = SENSITIVE_THIRD_PARTY) -> httpx.Response:
    """构造带敏感第三方正文的固定 HTTP 错误响应."""
    return httpx.Response(status_code, text=text)


def _status_handler(status_code: int) -> Callable[[httpx.Request], httpx.Response]:
    """构造固定 HTTP 状态处理器, 避免参数化测试使用无类型 lambda."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return _error_response(status_code)

    return handler


def _timeout_handler(_request: httpx.Request) -> httpx.Response:
    """抛出包含敏感文本的超时异常, 验证适配器改用固定安全文案."""
    raise httpx.ReadTimeout(f"timeout {SENSITIVE_THIRD_PARTY}")


def _disconnect_handler(_request: httpx.Request) -> httpx.Response:
    """抛出包含敏感文本的连接异常, 验证适配器改用固定安全文案."""
    raise httpx.ConnectError(f"disconnect {SENSITIVE_THIRD_PARTY}")


def _graphql_error_response() -> httpx.Response:
    """返回包含敏感文本的顶层 GraphQL 错误."""
    return httpx.Response(
        200,
        json={"errors": [{"message": f"top-level {SENSITIVE_THIRD_PARTY}"}]},
    )


def _user_error_response() -> httpx.Response:
    """返回包含敏感文本的 mutation userErrors."""
    return httpx.Response(
        200,
        json={
            "data": {
                "productCreate": {
                    "product": None,
                    "userErrors": [{"field": ["title"], "message": SENSITIVE_THIRD_PARTY}],
                }
            }
        },
    )


def _archived_product_response() -> httpx.Response:
    """返回无法映射到内部状态的新 Shopify 状态."""
    return httpx.Response(
        200,
        json={
            "data": {
                "productCreate": {
                    "product": {
                        "id": "gid://shopify/Product/1001",
                        "handle": "sellerflow-op-1",
                        "status": "ARCHIVED",
                    },
                    "userErrors": [],
                }
            }
        },
    )


def _mismatched_handle_response() -> httpx.Response:
    """返回与请求 handle 不一致的商品, 不能伪装成提交成功."""
    return httpx.Response(
        200,
        json={
            "data": {
                "productCreate": {
                    "product": {
                        "id": "gid://shopify/Product/1001",
                        "handle": "sellerflow-other",
                        "status": "ACTIVE",
                    },
                    "userErrors": [],
                }
            }
        },
    )


def _invalid_product_id_response() -> httpx.Response:
    """返回非 Product GID 的编号, 验证外部标识格式被严格校验."""
    return httpx.Response(
        200,
        json={
            "data": {
                "productCreate": {
                    "product": {
                        "id": "not-a-shopify-product-id",
                        "handle": "sellerflow-op-1",
                        "status": "ACTIVE",
                    },
                    "userErrors": [],
                }
            }
        },
    )


_ERROR_CASES: list[
    tuple[
        str,
        Callable[[httpx.Request], httpx.Response],
        type[PlatformDefinitiveError] | type[PlatformUnknownOutcomeError],
        str,
    ]
] = [
    (
        "400",
        _status_handler(400),
        PlatformDefinitiveError,
        "Shopify 明确拒绝请求 (HTTP 400)",
    ),
    (
        "429",
        _status_handler(429),
        PlatformDefinitiveError,
        "Shopify 请求被限流",
    ),
    (
        "401",
        _status_handler(401),
        PlatformDefinitiveError,
        "Shopify 授权失败",
    ),
    (
        "403",
        _status_handler(403),
        PlatformDefinitiveError,
        "Shopify 授权失败",
    ),
    (
        "500",
        _status_handler(500),
        PlatformUnknownOutcomeError,
        "Shopify 返回异常响应",
    ),
    (
        "invalid_json",
        lambda _request: httpx.Response(200, content=f"not-json {SENSITIVE_THIRD_PARTY}".encode()),
        PlatformUnknownOutcomeError,
        "Shopify 返回了无法解析的响应",
    ),
    (
        "graphql_error",
        lambda _request: _graphql_error_response(),
        PlatformUnknownOutcomeError,
        "Shopify 返回 GraphQL 错误",
    ),
    (
        "timeout",
        _timeout_handler,
        PlatformUnknownOutcomeError,
        "Shopify 请求超时",
    ),
    (
        "disconnect",
        _disconnect_handler,
        PlatformUnknownOutcomeError,
        "无法连接 Shopify",
    ),
    (
        "user_errors",
        lambda _request: _user_error_response(),
        PlatformDefinitiveError,
        "Shopify 明确拒绝创建商品",
    ),
    (
        "archived_status",
        lambda _request: _archived_product_response(),
        PlatformUnknownOutcomeError,
        "无法映射的商品状态",
    ),
    (
        "mismatched_handle",
        lambda _request: _mismatched_handle_response(),
        PlatformUnknownOutcomeError,
        "未确认商品标识",
    ),
    (
        "invalid_product_id",
        lambda _request: _invalid_product_id_response(),
        PlatformUnknownOutcomeError,
        "响应缺少商品编号",
    ),
]


@pytest.mark.parametrize(
    ("case_name", "handler", "expected_type", "expected_message"),
    _ERROR_CASES,
    ids=lambda value: value if isinstance(value, str) else None,
)
async def test_shopify_errors_are_fixed_and_never_echo_remote_content(
    case_name: str,
    handler: Any,
    expected_type: type[PlatformDefinitiveError] | type[PlatformUnknownOutcomeError],
    expected_message: str,
) -> None:
    """网络、HTTP、GraphQL 和状态异常按固定规则分级, 不回显第三方敏感正文."""
    del case_name
    adapter = direct_shopify_adapter(httpx.MockTransport(handler))
    with pytest.raises(expected_type) as exc_info:
        await adapter.submit_listing(operation_key="op-1", draft=approved_payload())

    message = str(exc_info.value)
    assert expected_message in message
    assert SENSITIVE_THIRD_PARTY not in message
    for secret in (DIRECT_TOKEN, SENSITIVE_SOURCE, SENSITIVE_DB_URL, SENSITIVE_COOKIE):
        assert secret not in message


async def test_graphql_cost_budget_blocks_without_outbound_then_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """官方成本状态不足时在出站前拒绝, 按恢复速率补充后不自动重试本次请求."""
    now = 100.0
    request_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        return httpx.Response(
            200,
            headers={"Retry-After": "300"},
            json={
                "data": {"productByIdentifier": None},
                "extensions": {
                    "cost": {
                        "requestedQueryCost": 10,
                        "actualQueryCost": 10,
                        "throttleStatus": {
                            "maximumAvailable": 100,
                            "currentlyAvailable": 0,
                            "restoreRate": 2,
                        },
                    }
                },
            },
        )

    monkeypatch.setattr(shopify_module, "monotonic", lambda: now)
    adapter = direct_shopify_adapter(httpx.MockTransport(handler))

    first = await adapter.get_listing_state(operation_key="op-budget", external_id=None)
    assert first.exists is False
    assert request_count == 1

    with pytest.raises(PlatformDefinitiveError, match="Shopify GraphQL 配额不足"):
        await adapter.get_listing_state(operation_key="op-budget", external_id=None)
    assert request_count == 1

    # 2 点/秒的恢复速率在 5 秒后刚好补足上次估计的 10 点查询成本.
    now += 5.0
    second = await adapter.get_listing_state(operation_key="op-budget", external_id=None)
    assert second.exists is False
    assert request_count == 2


async def test_retry_after_429_caps_cooldown_without_replaying_submit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """429 后按 Retry-After 冷却且上限 300 秒, 冷却期间写入不会自动或人工重放."""
    now = 500.0
    request_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        if request_count == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "999999"},
                text=SENSITIVE_THIRD_PARTY,
            )
        return httpx.Response(200, json={"data": {"productByIdentifier": None}})

    monkeypatch.setattr(shopify_module, "monotonic", lambda: now)
    adapter = direct_shopify_adapter(httpx.MockTransport(handler))

    with pytest.raises(PlatformDefinitiveError, match="Shopify 请求被限流") as exc_info:
        await adapter.submit_listing(operation_key="op-retry-after", draft=approved_payload())
    assert request_count == 1
    assert SENSITIVE_THIRD_PARTY not in str(exc_info.value)

    with pytest.raises(PlatformDefinitiveError, match="Shopify 请求被限流"):
        await adapter.submit_listing(operation_key="op-retry-after", draft=approved_payload())
    assert request_count == 1

    now += 299.9
    with pytest.raises(PlatformDefinitiveError, match="Shopify 请求被限流"):
        await adapter.submit_listing(operation_key="op-retry-after", draft=approved_payload())
    assert request_count == 1

    now += 0.2
    observation = await adapter.get_listing_state(
        operation_key="op-retry-after",
        external_id=None,
    )
    assert observation.exists is False
    assert request_count == 2


async def test_invalid_retry_after_and_throttle_metadata_do_not_wedge_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非法 Retry-After 和结构错误的配额字段被忽略, 不泄漏正文也不永久阻塞后续请求."""
    now = 900.0
    request_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        if request_count == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": f"invalid-{SENSITIVE_THIRD_PARTY}"},
                text=SENSITIVE_THIRD_PARTY,
            )
        return httpx.Response(
            200,
            json={
                "data": {"productByIdentifier": None},
                "extensions": {
                    "cost": {
                        "actualQueryCost": True,
                        "throttleStatus": {
                            "maximumAvailable": 100,
                            "currentlyAvailable": "0",
                            "restoreRate": 2,
                        },
                    }
                },
            },
        )

    monkeypatch.setattr(shopify_module, "monotonic", lambda: now)
    adapter = direct_shopify_adapter(httpx.MockTransport(handler))

    with pytest.raises(PlatformDefinitiveError, match="Shopify 请求被限流"):
        await adapter.get_listing_state(operation_key="op-invalid-limit", external_id=None)

    observation = await adapter.get_listing_state(
        operation_key="op-invalid-limit",
        external_id=None,
    )
    second = await adapter.get_listing_state(operation_key="op-invalid-limit", external_id=None)

    assert observation.exists is False
    assert second.exists is False
    assert request_count == 3


async def test_retry_after_http_date_is_parsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Http 日期格式的 Retry-After 会转换为本地冷却, 过期后允许新的明确动作."""
    now = 1_500.0
    request_count = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        if request_count == 1:
            retry_at = datetime.now(UTC) + timedelta(seconds=120)
            return httpx.Response(
                503,
                headers={"Retry-After": format_datetime(retry_at, usegmt=True)},
            )
        return httpx.Response(200, json={"data": {"productByIdentifier": None}})

    monkeypatch.setattr(shopify_module, "monotonic", lambda: now)
    adapter = direct_shopify_adapter(httpx.MockTransport(handler))

    with pytest.raises(PlatformUnknownOutcomeError, match="Shopify 返回异常响应"):
        await adapter.get_listing_state(operation_key="op-http-date", external_id=None)
    now += 119.0
    with pytest.raises(PlatformDefinitiveError, match="Shopify 请求被限流"):
        await adapter.get_listing_state(operation_key="op-http-date", external_id=None)
    now += 2.0
    observation = await adapter.get_listing_state(
        operation_key="op-http-date",
        external_id=None,
    )

    assert observation.exists is False
    assert request_count == 2


async def test_budget_exhaustion_does_not_fetch_new_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """配额不足必须早于令牌刷新拒绝, 避免无意义的授权出站和凭据暴露面."""
    now = 2_000.0
    token_request_count = 0
    graphql_request_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_request_count, graphql_request_count
        if str(request.url) == TOKEN_URL:
            token_request_count += 1
            return httpx.Response(
                200,
                json={"access_token": CACHED_TOKEN, "expires_in": 1},
            )
        graphql_request_count += 1
        return httpx.Response(
            200,
            json={
                "data": {"productByIdentifier": None},
                "extensions": {
                    "cost": {
                        "actualQueryCost": 10,
                        "throttleStatus": {
                            "maximumAvailable": 100,
                            "currentlyAvailable": 0,
                            "restoreRate": 0.5,
                        },
                    }
                },
            },
        )

    monkeypatch.setattr(shopify_module, "monotonic", lambda: now)
    adapter = client_credentials_shopify_adapter(httpx.MockTransport(handler))

    first = await adapter.get_listing_state(operation_key="op-token-budget", external_id=None)
    assert first.exists is False
    assert token_request_count == 1
    assert graphql_request_count == 1

    now += 1.0
    with pytest.raises(PlatformDefinitiveError, match="Shopify GraphQL 配额不足"):
        await adapter.get_listing_state(operation_key="op-token-budget", external_id=None)
    assert token_request_count == 1
    assert graphql_request_count == 1


async def test_stale_concurrent_budget_snapshot_cannot_overwrite_newer_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """并发响应乱序完成时, 较旧配额快照不得覆盖较新的低余额状态."""

    class ControlledBudgetTransport(httpx.AsyncBaseTransport):
        """按调用顺序返回可控配额快照, 并允许测试延迟较旧响应."""

        def __init__(self) -> None:
            self.request_count = 0
            self.older_started = asyncio.Event()
            self.release_older = asyncio.Event()

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            """先建立有限预算, 再让旧请求延迟到新请求之后返回."""
            self.request_count += 1
            if self.request_count == 1:
                return httpx.Response(
                    200,
                    request=request,
                    json={
                        "data": {"productByIdentifier": None},
                        "extensions": {
                            "cost": {
                                "actualQueryCost": 10,
                                "throttleStatus": {
                                    "maximumAvailable": 100,
                                    "currentlyAvailable": 20,
                                    "restoreRate": 0.001,
                                },
                            }
                        },
                    },
                )
            if self.request_count == 2:
                self.older_started.set()
                await self.release_older.wait()
                available = 20
            else:
                available = 0
            return httpx.Response(
                200,
                request=request,
                json={
                    "data": {"productByIdentifier": None},
                    "extensions": {
                        "cost": {
                            "actualQueryCost": 10,
                            "throttleStatus": {
                                "maximumAvailable": 100,
                                "currentlyAvailable": available,
                                "restoreRate": 0.001,
                            },
                        }
                    },
                },
            )

    now = 3_000.0
    monkeypatch.setattr(shopify_module, "monotonic", lambda: now)
    transport = ControlledBudgetTransport()
    adapter = direct_shopify_adapter(transport)

    first = await adapter.get_listing_state(operation_key="op-concurrent", external_id=None)
    assert first.exists is False

    older = asyncio.create_task(
        adapter.get_listing_state(operation_key="op-concurrent", external_id=None)
    )
    await asyncio.wait_for(transport.older_started.wait(), timeout=1.0)
    newer = await adapter.get_listing_state(operation_key="op-concurrent", external_id=None)
    assert newer.exists is False
    transport.release_older.set()
    await older

    with pytest.raises(PlatformDefinitiveError, match="Shopify GraphQL 配额不足"):
        await adapter.get_listing_state(operation_key="op-concurrent", external_id=None)
    assert transport.request_count == 3


async def test_readback_rejects_mismatched_product_id() -> None:
    """按外部编号读回时若返回其他商品编号, 必须按未知结果处理而不能误更新本地状态."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "product": {
                        "id": "gid://shopify/Product/9999",
                        "handle": "sellerflow-op-1",
                        "status": "ACTIVE",
                    }
                }
            },
        )

    adapter = direct_shopify_adapter(httpx.MockTransport(handler))
    with pytest.raises(PlatformUnknownOutcomeError, match="商品编号与请求不一致"):
        await adapter.get_listing_state(
            operation_key="op-1",
            external_id="gid://shopify/Product/1001",
        )


async def test_readback_rejects_missing_query_field() -> None:
    """查询响应缺少字段时不能误判为商品不存在, 必须保留待对账语义."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {}})

    adapter = direct_shopify_adapter(httpx.MockTransport(handler))
    with pytest.raises(PlatformUnknownOutcomeError, match="商品查询结构无效"):
        await adapter.get_listing_state(operation_key="op-1", external_id=None)


async def test_readback_by_handle_rejects_mismatched_handle() -> None:
    """按 handle 读回时返回其他商品, 必须转未知结果而不能确认对账成功."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "productByIdentifier": {
                        "id": "gid://shopify/Product/1001",
                        "handle": "sellerflow-other",
                        "status": "ACTIVE",
                    }
                }
            },
        )

    adapter = direct_shopify_adapter(httpx.MockTransport(handler))
    with pytest.raises(PlatformUnknownOutcomeError, match="商品标识与请求不一致"):
        await adapter.get_listing_state(operation_key="op-1", external_id=None)


async def test_update_rejects_mismatched_product_id() -> None:
    """状态更新返回其他商品编号时不能记成成功, 必须进入未知结果对账."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": {
                    "productUpdate": {
                        "product": {
                            "id": "gid://shopify/Product/9999",
                            "handle": "sellerflow-op-1",
                            "status": "DRAFT",
                        },
                        "userErrors": [],
                    }
                }
            },
        )

    adapter = direct_shopify_adapter(httpx.MockTransport(handler))
    with pytest.raises(PlatformUnknownOutcomeError, match="商品编号与请求不一致"):
        await adapter.pause_listing("gid://shopify/Product/1001")


async def test_client_credentials_token_is_cached_and_never_enters_outputs(
    tmp_path: Path,
) -> None:
    """客户端凭据只发送到固定令牌端点, 短期令牌进程内缓存且不进入响应或审计."""
    fake = FakeShopify()
    shopify = client_credentials_shopify_adapter(fake.transport())
    app = build_app(tmp_path, shopify=shopify)
    task_id, _ = await approved_task(app)

    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "shopify-client-credentials-submit",
            "actor": "运营",
        },
    )
    execution_id = str(submitted.json()["id"])
    paused = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/pause",
        {"idempotency_key": "shopify-client-credentials-pause", "actor": "运营"},
    )

    assert submitted.status_code == 200
    assert paused.status_code == 200
    assert len(fake.token_requests) == 1
    assert len(fake.graphql_requests) == 2
    token_request = fake.token_requests[0]
    assert token_request.method == "POST"
    assert str(token_request.url) == TOKEN_URL
    token_form = parse_qs(token_request.content.decode("utf-8"))
    assert token_form == {
        "client_id": [CLIENT_ID],
        "client_secret": [CLIENT_SECRET],
        "grant_type": ["client_credentials"],
    }
    for graphql_request in fake.graphql_requests:
        assert graphql_request.headers["x-shopify-access-token"] == CACHED_TOKEN
        assert "authorization" not in graphql_request.headers
        assert "cookie" not in graphql_request.headers
        raw_graphql = graphql_request.content.decode("utf-8")
        assert CLIENT_ID not in raw_graphql
        assert CLIENT_SECRET not in raw_graphql
        assert CACHED_TOKEN not in raw_graphql
        assert CLIENT_SECRET not in str(graphql_request.url)
        assert CACHED_TOKEN not in str(graphql_request.url)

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
    _assert_no_sensitive_text(json.dumps(paused.json(), ensure_ascii=False))
    _assert_no_sensitive_text(json.dumps(audit.json(), ensure_ascii=False))
    _assert_no_sensitive_text(exported.content.decode("utf-8-sig"))


async def test_retry_after_definitive_failure_resends_whitelist_only_and_audits_safely(
    tmp_path: Path,
) -> None:
    """首次明确失败后可重试, 两次请求都只含白名单正文, 第三方错误不进入审计 CSV."""
    fake = FakeShopify()
    fake.next_graphql_error = (400, f"provider rejected {SENSITIVE_THIRD_PARTY}")
    app = build_app(tmp_path, shopify=direct_shopify_adapter(fake.transport()))
    task_id, _ = await approved_task(app, feedback_note=f"误报理由: {SENSITIVE_FEEDBACK}")

    failed = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "shopify-retry-submit",
            "actor": FORMULA_ACTOR,
        },
    )

    assert failed.status_code == 200
    assert failed.json()["status"] == "failed"
    assert failed.json()["retryable_action"] == "submit_listing"
    assert failed.json()["last_error"] == "Shopify 明确拒绝请求 (HTTP 400)"
    execution_id = str(failed.json()["id"])
    assert len(fake.products) == 0

    retried = await request(
        app,
        "POST",
        f"/api/v1/executions/{execution_id}/retry",
        {
            "idempotency_key": "shopify-retry-after-400",
            "actor": "运营主管",
            "reason": "已确认平台明确拒绝且没有创建商品",
        },
    )

    assert retried.status_code == 200
    assert retried.json()["id"] == execution_id
    assert retried.json()["status"] == "active"
    assert retried.json()["external_id"] == "gid://shopify/Product/1001"
    assert len(fake.products) == 1
    assert len(fake.graphql_requests) == 2
    for graphql_request in fake.graphql_requests:
        body = _graphql_payload(graphql_request)
        variables = cast(dict[str, Any], body["variables"])
        product = cast(dict[str, Any], variables["product"])
        assert set(product) == {
            "title",
            "descriptionHtml",
            "handle",
            "status",
            "metafields",
        }
        raw_body = graphql_request.content.decode("utf-8")
        for forbidden in (
            "source_fields",
            "evidence",
            "facts",
            "review_comment",
            "feedback",
            "source_text",
            SENSITIVE_SOURCE,
            SENSITIVE_FEEDBACK,
            SENSITIVE_THIRD_PARTY,
            SENSITIVE_DB_URL,
            DIRECT_TOKEN,
        ):
            assert forbidden not in raw_body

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
    assert exported.status_code == 200
    assert exported.content.startswith(b"\xef\xbb\xbf")
    csv_text = exported.content.decode("utf-8-sig")
    assert "事件时间(UTC)" in csv_text
    for forbidden in (
        SENSITIVE_SOURCE,
        SENSITIVE_FEEDBACK,
        SENSITIVE_THIRD_PARTY,
        SENSITIVE_DB_URL,
        SENSITIVE_COOKIE,
        SENSITIVE_AUTH,
        ALLOWED_DRAFT_ONLY,
        DIRECT_TOKEN,
    ):
        assert forbidden not in csv_text
    assert SENSITIVE_THIRD_PARTY not in json.dumps(audit.json(), ensure_ascii=False)
    assert SENSITIVE_SOURCE not in json.dumps(retried.json(), ensure_ascii=False)
    assert SENSITIVE_FEEDBACK not in json.dumps(retried.json(), ensure_ascii=False)
    assert ALLOWED_DRAFT_ONLY not in json.dumps(retried.json(), ensure_ascii=False)

    rows = list(csv.reader(io.StringIO(csv_text)))
    header = rows[0]
    actor_index = header.index("操作人")
    event_index = header.index("事件类型")
    failed_rows = [row for row in rows[1:] if row[event_index] == "submission_failed"]
    assert failed_rows
    assert failed_rows[0][actor_index] == f"'{FORMULA_ACTOR}"


def _token_json_handler(payload: dict[str, object]) -> Callable[[httpx.Request], httpx.Response]:
    """构造返回指定令牌正文的测试处理器."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    return handler


_TOKEN_ERROR_CASES: list[
    tuple[
        str,
        Callable[[httpx.Request], httpx.Response],
        type[PlatformDefinitiveError] | type[PlatformUnknownOutcomeError],
        str,
    ]
] = [
    (
        "unauthorized",
        _status_handler(401),
        PlatformDefinitiveError,
        "Shopify 授权被拒绝",
    ),
    (
        "forbidden",
        _status_handler(403),
        PlatformDefinitiveError,
        "Shopify 授权被拒绝",
    ),
    (
        "rate_limited",
        _status_handler(429),
        PlatformDefinitiveError,
        "Shopify 授权请求被限流",
    ),
    (
        "server_error",
        _status_handler(500),
        PlatformUnknownOutcomeError,
        "Shopify 授权服务返回异常",
    ),
    (
        "timeout",
        _timeout_handler,
        PlatformUnknownOutcomeError,
        "Shopify 授权请求超时",
    ),
    (
        "disconnect",
        _disconnect_handler,
        PlatformUnknownOutcomeError,
        "无法连接 Shopify 授权服务",
    ),
    (
        "invalid_json",
        lambda _request: httpx.Response(
            200,
            content=f"not-json {SENSITIVE_THIRD_PARTY}".encode(),
        ),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应无法解析",
    ),
    (
        "missing_token",
        _token_json_handler({"expires_in": 3600}),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应格式无效",
    ),
    (
        "blank_token",
        _token_json_handler({"access_token": "   ", "expires_in": 3600}),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应格式无效",
    ),
    (
        "missing_expiry",
        _token_json_handler({"access_token": CACHED_TOKEN}),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应格式无效",
    ),
    (
        "bool_expiry",
        _token_json_handler({"access_token": CACHED_TOKEN, "expires_in": True}),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应格式无效",
    ),
    (
        "string_expiry",
        _token_json_handler({"access_token": CACHED_TOKEN, "expires_in": "3600"}),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应格式无效",
    ),
    (
        "zero_expiry",
        _token_json_handler({"access_token": CACHED_TOKEN, "expires_in": 0}),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应格式无效",
    ),
    (
        "negative_expiry",
        _token_json_handler({"access_token": CACHED_TOKEN, "expires_in": -1}),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应格式无效",
    ),
    (
        "nan_expiry",
        lambda _request: httpx.Response(
            200,
            content=(f'{{"access_token":"{CACHED_TOKEN}","expires_in":NaN}}'.encode()),
        ),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应格式无效",
    ),
    (
        "infinite_expiry",
        lambda _request: httpx.Response(
            200,
            content=(f'{{"access_token":"{CACHED_TOKEN}","expires_in":Infinity}}'.encode()),
        ),
        PlatformUnknownOutcomeError,
        "Shopify 授权响应格式无效",
    ),
]


@pytest.mark.parametrize(
    ("case_name", "handler", "expected_type", "expected_message"),
    _TOKEN_ERROR_CASES,
    ids=lambda value: value if isinstance(value, str) else None,
)
async def test_client_credentials_token_errors_are_fixed_and_redacted(
    case_name: str,
    handler: Callable[[httpx.Request], httpx.Response],
    expected_type: type[PlatformDefinitiveError] | type[PlatformUnknownOutcomeError],
    expected_message: str,
) -> None:
    """令牌端点状态、网络和响应格式异常均使用固定文案且不泄露凭据或第三方正文."""
    del case_name
    adapter = client_credentials_shopify_adapter(httpx.MockTransport(handler))

    with pytest.raises(expected_type) as exc_info:
        await adapter.submit_listing(operation_key="op-1", draft=approved_payload())

    message = str(exc_info.value)
    assert expected_message in message
    for forbidden in (
        CLIENT_ID,
        CLIENT_SECRET,
        CACHED_TOKEN,
        SENSITIVE_THIRD_PARTY,
        SENSITIVE_DB_URL,
        SENSITIVE_COOKIE,
    ):
        assert forbidden not in message


async def test_client_credentials_401_clears_cache_without_replaying_write() -> None:
    """写请求遇 401 只清除进程内令牌, 不自动重放; 后续人工动作才重新取令牌."""
    token_requests = 0
    graphql_requests = 0
    seen_tokens: list[str] = []

    def sequenced_handler(request: httpx.Request) -> httpx.Response:
        nonlocal token_requests, graphql_requests
        if str(request.url) == TOKEN_URL:
            token_requests += 1
            token = f"short-lived-token-{token_requests}"
            return httpx.Response(
                200,
                json={"access_token": token, "expires_in": 3600},
            )
        graphql_requests += 1
        seen_tokens.append(request.headers["x-shopify-access-token"])
        if graphql_requests == 1:
            return httpx.Response(401, text=SENSITIVE_THIRD_PARTY)
        return httpx.Response(
            200,
            json={
                "data": {
                    "productByIdentifier": {
                        "id": "gid://shopify/Product/1001",
                        "handle": "sellerflow-op-auth-retry",
                        "status": "ACTIVE",
                    }
                }
            },
        )

    adapter = client_credentials_shopify_adapter(httpx.MockTransport(sequenced_handler))

    with pytest.raises(PlatformDefinitiveError, match="Shopify 授权失败"):
        await adapter.get_listing_state(operation_key="op-auth-retry", external_id=None)

    assert token_requests == 1
    assert graphql_requests == 1
    assert seen_tokens == ["short-lived-token-1"]

    observation = await adapter.get_listing_state(
        operation_key="op-auth-retry",
        external_id=None,
    )

    assert observation.exists is True
    assert observation.external_id == "gid://shopify/Product/1001"
    assert token_requests == 2
    assert graphql_requests == 2
    assert seen_tokens == ["short-lived-token-1", "short-lived-token-2"]


def test_create_shopify_dev_app_uses_explicit_shopify_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """只有显式调用开发入口才从环境创建 Shopify 适配器, 普通模块级 app 不变."""
    adapter = SandboxPlatformAdapter()
    captured: dict[str, object] = {}
    sentinel = object()

    def fake_from_environment(
        cls: type[ShopifyPlatformAdapter],
    ) -> SandboxPlatformAdapter:
        del cls
        return adapter

    def fake_create_app(**kwargs: object) -> object:
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(
        ShopifyPlatformAdapter,
        "from_environment",
        classmethod(fake_from_environment),
    )
    monkeypatch.setattr(main_module, "create_app", fake_create_app)

    created = main_module.create_shopify_dev_app()

    assert created is sentinel
    assert captured == {"shopify_adapter": adapter}


async def login_client(app: Any, username: str) -> tuple[httpx.AsyncClient, str]:
    """登录测试账号并返回带 Cookie 的异步客户端与 CSRF 令牌."""
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": "correct-horse-battery"},
    )
    assert response.status_code == 200
    return client, str(response.json()["csrf_token"])


async def test_authenticated_auditor_is_forbidden_and_operator_actor_is_trusted(
    tmp_path: Path,
) -> None:
    """审计员提交 Shopify 动作返回 403; 运营提交成功且服务端覆盖伪造操作人."""
    database = tmp_path / "shopify-auth.db"
    fake = FakeShopify()
    shopify = direct_shopify_adapter(fake.transport())
    setup_app = build_app(
        tmp_path,
        shopify=shopify,
        database=database,
    )
    task_id, _ = await approved_task(setup_app)

    auth = AuthStore(database)
    auth.create_user("shopify-operator", "店铺运营", "correct-horse-battery", Role.OPERATOR)
    auth.create_user("shopify-auditor", "只读审计", "correct-horse-battery", Role.AUDITOR)
    app = build_app(
        tmp_path,
        shopify=shopify,
        database=database,
        auth_enabled=True,
    )
    auditor, auditor_csrf = await login_client(app, "shopify-auditor")
    operator, operator_csrf = await login_client(app, "shopify-operator")
    try:
        payload = {
            "listing_task_id": task_id,
            "platform": "shopify",
            "idempotency_key": "shopify-auth-submit",
            "actor": "伪造管理员",
        }
        forbidden = await auditor.post(
            "/api/v1/executions/listings",
            json=payload,
            headers={"X-CSRF-Token": auditor_csrf},
        )
        assert forbidden.status_code == 403
        assert "无权执行此操作" in forbidden.json()["detail"]
        assert fake.requests == []

        accepted = await operator.post(
            "/api/v1/executions/listings",
            json=payload,
            headers={"X-CSRF-Token": operator_csrf},
        )
        assert accepted.status_code == 200
        execution = cast(dict[str, Any], accepted.json())
        assert execution["actor"] == "店铺运营 (shopify-operator)"
        assert all(
            action["actor"] == "店铺运营 (shopify-operator)" for action in execution["actions"]
        )
        assert all(event["actor"] == "店铺运营 (shopify-operator)" for event in execution["events"])
        assert len(fake.graphql_requests) == 1

        audit = await auditor.get(
            "/api/v1/audit-events",
            params={"domain": "execution", "limit": 100},
        )
        assert audit.status_code == 200
        audit_items = cast(list[dict[str, Any]], audit.json()["items"])
        assert audit_items
        assert all(item["actor"] == "店铺运营 (shopify-operator)" for item in audit_items)
        assert "伪造管理员" not in json.dumps(audit.json(), ensure_ascii=False)
    finally:
        await auditor.aclose()
        await operator.aclose()
