"""Shopify 开发测试店的受控 GraphQL 执行适配器."""

import asyncio
import html
import json
import math
import re
from time import monotonic
from typing import Any, Literal, Self, cast

import httpx
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from sellerflow.execution.errors import (
    PlatformDefinitiveError,
    PlatformNotConfiguredError,
    PlatformUnknownOutcomeError,
)
from sellerflow.execution.models import (
    ApprovedListingPayload,
    PlatformObservation,
    PlatformReceipt,
)

_SHOPIFY_API_VERSION = "2026-10"
_SHOPIFY_SINGLE_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_SHOPIFY_HANDLE = re.compile(r"[a-z0-9][a-z0-9-]{0,254}")
_SHOPIFY_PRODUCT_GID = re.compile(r"gid://shopify/Product/[0-9]+")

_PRODUCT_FIELDS = """
  id
  handle
  status
"""

_CREATE_PRODUCT_MUTATION = f"""
mutation CreateSellerFlowListing($product: ProductCreateInput!) {{
  productCreate(product: $product) {{
    product {{
      {_PRODUCT_FIELDS}
    }}
    userErrors {{
      field
      message
    }}
  }}
}}
"""

_UPDATE_PRODUCT_MUTATION = f"""
mutation UpdateSellerFlowListing($product: ProductUpdateInput!) {{
  productUpdate(product: $product) {{
    product {{
      {_PRODUCT_FIELDS}
    }}
    userErrors {{
      field
      message
    }}
  }}
}}
"""

_PRODUCT_BY_ID_QUERY = f"""
query SellerFlowProductById($id: ID!) {{
  product(id: $id) {{
    {_PRODUCT_FIELDS}
  }}
}}
"""

_PRODUCT_BY_HANDLE_QUERY = f"""
query SellerFlowProductByHandle($identifier: ProductIdentifierInput!) {{
  productByIdentifier(identifier: $identifier) {{
    {_PRODUCT_FIELDS}
  }}
}}
"""


class ShopifySettings(BaseSettings):
    """Shopify 开发测试店的进程配置; 缺省时不启用任何真实店铺连接."""

    model_config = SettingsConfigDict(
        env_prefix="SHOPIFY_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    shop: str = ""
    admin_access_token: SecretStr | None = None
    client_id: SecretStr | None = None
    client_secret: SecretStr | None = None
    timeout_seconds: float = Field(default=30.0, gt=0, le=300)


class ShopifyPlatformAdapter:
    """通过 Shopify Admin GraphQL 操作单个已授权开发测试店.

    适配器只接受白名单草稿载荷, 不回传第三方错误正文, 也不把访问令牌写入
    日志、异常消息或持久化存储. 每个实例应只绑定一个测试店铺.
    """

    def __init__(
        self,
        settings: ShopifySettings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._shop = _normalize_shop(settings.shop)
        direct_token = _secret_text(settings.admin_access_token)
        client_id = _secret_text(settings.client_id)
        client_secret = _secret_text(settings.client_secret)
        if direct_token and (client_id or client_secret):
            raise PlatformNotConfiguredError("Shopify 凭据配置冲突, 请只选择一种授权方式")
        if not direct_token and (not client_id or not client_secret):
            raise PlatformNotConfiguredError("Shopify 开发测试店配置不完整")
        self._direct_token = direct_token or None
        self._client_id = client_id
        self._client_secret = client_secret
        self._timeout_seconds = settings.timeout_seconds
        self._transport = transport
        self._cached_token: str | None = None
        self._cached_token_expires_at = 0.0
        self._token_lock = asyncio.Lock()

    @classmethod
    def from_environment(
        cls,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> Self:
        """从 SHOPIFY_ 前缀的环境变量或本地 .env 创建显式启用的适配器."""
        return cls(ShopifySettings(), transport=transport)

    @property
    def _shop_domain(self) -> str:
        """返回规范化的 myshopify.com 域名, 只用于拼接固定官方端点."""
        return f"{self._shop}.myshopify.com"

    @property
    def _token_url(self) -> str:
        """返回 Client Credentials Grant 的固定官方令牌端点."""
        return f"https://{self._shop_domain}/admin/oauth/access_token"

    @property
    def _graphql_url(self) -> str:
        """返回固定 API 版本的 Admin GraphQL 端点."""
        return f"https://{self._shop_domain}/admin/api/{_SHOPIFY_API_VERSION}/graphql.json"

    async def submit_listing(
        self,
        *,
        operation_key: str,
        draft: ApprovedListingPayload,
    ) -> PlatformReceipt:
        """创建确定性 handle 的 Shopify 商品, 并确认返回状态与请求一致."""
        handle = self._handle(operation_key)
        variables: dict[str, object] = {
            "product": {
                "title": draft.title,
                # 外部可控文本进入 HTML 前统一转义, 避免被解释为标签或脚本.
                "descriptionHtml": self._description_html(draft),
                "handle": handle,
                "status": "ACTIVE",
                "metafields": [self._listing_metafield(draft)],
            }
        }
        data = await self._graphql(_CREATE_PRODUCT_MUTATION, variables)
        product = self._mutation_product(data, "productCreate", "创建商品")
        external_id, state = self._product_identity(product, "创建商品")
        if product.get("handle") != handle:
            raise PlatformUnknownOutcomeError("Shopify 未确认商品标识, 请先对账")
        if state != "active":
            # 商品可能已经创建但未处于期望状态, 不能伪装成功, 留待读回对账.
            raise PlatformUnknownOutcomeError("Shopify 未确认新商品已上架, 请先对账")
        return PlatformReceipt(external_id=external_id, state=state)

    async def pause_listing(self, external_id: str) -> PlatformReceipt:
        """将商品状态更新为 DRAFT, 并在响应中确认已映射为 paused."""
        return await self._set_product_status(external_id, "DRAFT", "paused", "暂停商品")

    async def resume_listing(self, external_id: str) -> PlatformReceipt:
        """将商品状态更新为 ACTIVE, 并在响应中确认已映射为 active."""
        return await self._set_product_status(external_id, "ACTIVE", "active", "恢复商品")

    async def get_listing_state(
        self,
        *,
        operation_key: str,
        external_id: str | None,
    ) -> PlatformObservation:
        """优先按已保存商品 ID 读取状态, 否则按确定性 handle 查找."""
        expected_handle: str | None = None
        if external_id is not None:
            data = await self._graphql(
                _PRODUCT_BY_ID_QUERY,
                {"id": external_id},
            )
            if "product" not in data:
                raise PlatformUnknownOutcomeError("Shopify 返回的商品查询结构无效, 请稍后重试")
            product = data["product"]
        else:
            expected_handle = self._handle(operation_key)
            data = await self._graphql(
                _PRODUCT_BY_HANDLE_QUERY,
                {"identifier": {"handle": expected_handle}},
            )
            if "productByIdentifier" not in data:
                raise PlatformUnknownOutcomeError("Shopify 返回的商品查询结构无效, 请稍后重试")
            product = data["productByIdentifier"]
        if product is None:
            return PlatformObservation(exists=False)
        if not isinstance(product, dict):
            raise PlatformUnknownOutcomeError("Shopify 返回的商品结构无效, 请稍后重试")
        product_data = cast(dict[str, object], product)
        resolved_id, state = self._product_identity(product_data, "读取商品")
        if external_id is not None and resolved_id != external_id:
            raise PlatformUnknownOutcomeError("Shopify 返回的商品编号与请求不一致, 请先对账")
        if expected_handle is not None and product_data.get("handle") != expected_handle:
            raise PlatformUnknownOutcomeError("Shopify 返回的商品标识与请求不一致, 请先对账")
        return PlatformObservation(exists=True, external_id=resolved_id, state=state)

    async def _set_product_status(
        self,
        external_id: str,
        shopify_status: Literal["ACTIVE", "DRAFT"],
        expected_state: Literal["active", "paused"],
        action: str,
    ) -> PlatformReceipt:
        """发送状态更新并校验返回状态, 防止把未生效结果记录成成功."""
        data = await self._graphql(
            _UPDATE_PRODUCT_MUTATION,
            {"product": {"id": external_id, "status": shopify_status}},
        )
        product = self._mutation_product(data, "productUpdate", action)
        resolved_id, state = self._product_identity(product, action)
        if resolved_id != external_id:
            raise PlatformUnknownOutcomeError("Shopify 返回的商品编号与请求不一致, 请先对账")
        if state != expected_state:
            raise PlatformUnknownOutcomeError(f"Shopify 未确认{action}结果, 请先对账")
        return PlatformReceipt(external_id=resolved_id, state=state)

    async def _graphql(
        self,
        query: str,
        variables: dict[str, object],
    ) -> dict[str, object]:
        """调用 Admin GraphQL 并把网络与协议错误转换为安全业务异常."""
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_seconds,
                transport=self._transport,
            ) as client:
                token = await self._access_token(client)
                response = await client.post(
                    self._graphql_url,
                    headers={
                        "X-Shopify-Access-Token": token,
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                    },
                    json={"query": query, "variables": variables},
                )
        except httpx.TimeoutException as exc:
            raise PlatformUnknownOutcomeError("Shopify 请求超时, 平台结果待对账") from exc
        except httpx.HTTPError as exc:
            raise PlatformUnknownOutcomeError("无法连接 Shopify, 平台结果待对账") from exc

        if response.status_code == 401 and self._client_id:
            # 缓存令牌失效时仅清除内存缓存, 不自动重放写请求, 避免重复副作用.
            self._cached_token = None
            self._cached_token_expires_at = 0.0
        self._raise_for_http_status(response.status_code)
        parsed = _json_object(response, "Shopify 返回了无法解析的响应, 平台结果待对账")
        if parsed.get("errors"):
            # 顶层 GraphQL 错误可能发生在部分副作用之后, 统一要求先读回对账.
            raise PlatformUnknownOutcomeError("Shopify 返回 GraphQL 错误, 平台结果待对账")
        data = parsed.get("data")
        if not isinstance(data, dict):
            raise PlatformUnknownOutcomeError("Shopify 响应缺少数据, 平台结果待对账")
        return cast(dict[str, object], data)

    async def _access_token(self, client: httpx.AsyncClient) -> str:
        """返回直连令牌或缓存在进程内的 Client Credentials 令牌."""
        if self._direct_token is not None:
            return self._direct_token
        now = monotonic()
        if self._cached_token is not None and now < self._cached_token_expires_at:
            return self._cached_token
        async with self._token_lock:
            now = monotonic()
            if self._cached_token is not None and now < self._cached_token_expires_at:
                return self._cached_token
            token, expires_in = await self._request_client_credentials_token(client)
            # 提前刷新, 避免令牌恰好在写请求途中过期.
            refresh_margin = min(60.0, expires_in * 0.1)
            self._cached_token = token
            self._cached_token_expires_at = now + max(0.0, expires_in - refresh_margin)
            return token

    async def _request_client_credentials_token(
        self,
        client: httpx.AsyncClient,
    ) -> tuple[str, float]:
        """用 Client Credentials Grant 换取短期令牌, 不记录凭据或响应正文."""
        try:
            response = await client.post(
                self._token_url,
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "grant_type": "client_credentials",
                },
                headers={"Accept": "application/json"},
            )
        except httpx.TimeoutException as exc:
            raise PlatformUnknownOutcomeError("Shopify 授权请求超时, 平台结果待对账") from exc
        except httpx.HTTPError as exc:
            raise PlatformUnknownOutcomeError("无法连接 Shopify 授权服务, 平台结果待对账") from exc
        if response.status_code == 429:
            raise PlatformDefinitiveError("Shopify 授权请求被限流, 请稍后重试")
        if 400 <= response.status_code < 500:
            raise PlatformDefinitiveError("Shopify 授权被拒绝, 请检查测试店配置")
        if response.status_code != 200:
            raise PlatformUnknownOutcomeError("Shopify 授权服务返回异常, 平台结果待对账")
        body = _json_object(response, "Shopify 授权响应无法解析")
        token_value = body.get("access_token")
        expires_value = body.get("expires_in")
        if not isinstance(token_value, str) or not token_value.strip():
            raise PlatformUnknownOutcomeError("Shopify 授权响应格式无效")
        if not isinstance(expires_value, (int, float)) or isinstance(expires_value, bool):
            raise PlatformUnknownOutcomeError("Shopify 授权响应格式无效")
        if not math.isfinite(expires_value) or expires_value <= 0:
            raise PlatformUnknownOutcomeError("Shopify 授权响应格式无效")
        return token_value.strip(), float(expires_value)

    @staticmethod
    def _raise_for_http_status(status_code: int) -> None:
        """按固定规则区分 Shopify 明确拒绝与可能已产生副作用的异常."""
        if status_code == 429:
            raise PlatformDefinitiveError("Shopify 请求被限流, 请稍后重试")
        if status_code in {401, 403}:
            raise PlatformDefinitiveError("Shopify 授权失败, 请检查测试店配置")
        if 400 <= status_code < 500:
            raise PlatformDefinitiveError(f"Shopify 明确拒绝请求 (HTTP {status_code})")
        if status_code != 200:
            raise PlatformUnknownOutcomeError("Shopify 返回异常响应, 平台结果待对账")

    @staticmethod
    def _mutation_product(
        data: dict[str, object],
        field_name: str,
        action: str,
    ) -> dict[str, object]:
        """解析 mutation 包装层, 用户错误只返回固定安全文案."""
        payload_value = data.get(field_name)
        if not isinstance(payload_value, dict):
            raise PlatformUnknownOutcomeError("Shopify mutation 响应结构无效")
        payload = cast(dict[str, object], payload_value)
        user_errors = payload.get("userErrors")
        if not isinstance(user_errors, list):
            raise PlatformUnknownOutcomeError("Shopify mutation 缺少 userErrors 字段")
        if user_errors:
            # 第三方 message 可能回显输入或内部字段, 不透传到接口和审计.
            raise PlatformDefinitiveError(f"Shopify 明确拒绝{action}")
        product_value = payload.get("product")
        if not isinstance(product_value, dict):
            raise PlatformUnknownOutcomeError(f"Shopify 未返回{action}后的商品")
        return cast(dict[str, object], product_value)

    @staticmethod
    def _product_identity(
        product: dict[str, object],
        action: str,
    ) -> tuple[str, Literal["active", "paused"]]:
        """校验商品 ID 并把 Shopify 状态映射为内部可表示状态."""
        product_id = product.get("id")
        if not isinstance(product_id, str) or _SHOPIFY_PRODUCT_GID.fullmatch(product_id) is None:
            raise PlatformUnknownOutcomeError(f"Shopify {action}响应缺少商品编号")
        raw_status = product.get("status")
        if raw_status == "ACTIVE":
            return product_id, "active"
        if raw_status == "DRAFT":
            return product_id, "paused"
        # ARCHIVED 或其他新增状态没有内部安全映射, 不能猜测为 active/paused.
        raise PlatformUnknownOutcomeError("Shopify 返回了无法映射的商品状态")

    @staticmethod
    def _handle(operation_key: str) -> str:
        """由执行编号生成跨重试稳定的 Shopify 商品 handle."""
        candidate = f"sellerflow-{operation_key}".lower()
        if _SHOPIFY_HANDLE.fullmatch(candidate) is None:
            raise PlatformDefinitiveError("执行编号无法生成有效的 Shopify 商品标识")
        return candidate

    @staticmethod
    def _description_html(draft: ApprovedListingPayload) -> str:
        """仅使用已批准白名单字段组装 HTML, 并转义全部外部文本."""
        escaped_description = html.escape(draft.description, quote=True)
        points = "".join(f"<li>{html.escape(point, quote=True)}</li>" for point in draft.key_points)
        return f"<p>{escaped_description}</p><ul>{points}</ul>"

    @staticmethod
    def _listing_metafield(draft: ApprovedListingPayload) -> dict[str, str]:
        """把 SKU、搜索词和属性写入单个 JSON metafield."""
        value = json.dumps(
            {
                "sku": draft.sku,
                "search_terms": draft.search_terms,
                "attributes": [
                    {"name": attribute.name, "value": attribute.value}
                    for attribute in draft.attributes
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return {
            "namespace": "sellerflow",
            "key": "listing_payload",
            "type": "json",
            "value": value,
        }


def _normalize_shop(raw_shop: str) -> str:
    """只接受裸子域或单层 myshopify.com 域名, 拒绝 URL、端口和路径."""
    normalized = raw_shop.strip().lower()
    if not normalized:
        raise PlatformNotConfiguredError("Shopify 开发测试店配置不完整")
    suffix = ".myshopify.com"
    if normalized.endswith(suffix):
        normalized = normalized[: -len(suffix)]
    if _SHOPIFY_SINGLE_LABEL.fullmatch(normalized) is None:
        raise PlatformNotConfiguredError("Shopify 店铺域名配置无效")
    return normalized


def _secret_text(value: SecretStr | None) -> str:
    """读取并去除 SecretStr 首尾空白, 不对外暴露原值."""
    if value is None:
        return ""
    return value.get_secret_value().strip()


def _json_object(response: httpx.Response, error_message: str) -> dict[str, object]:
    """只接受 JSON 对象, 解析失败时使用固定文案且不读取响应正文."""
    try:
        value: Any = response.json()
    except ValueError as exc:
        raise PlatformUnknownOutcomeError(error_message) from exc
    if not isinstance(value, dict):
        raise PlatformUnknownOutcomeError(error_message)
    return cast(dict[str, object], value)
