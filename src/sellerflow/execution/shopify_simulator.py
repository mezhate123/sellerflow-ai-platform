"""本地 Shopify Admin GraphQL 协议模拟器, 供无真实店铺时跑通执行闭环."""

import json
from typing import Any, cast

import httpx
from pydantic import SecretStr

from sellerflow.execution.shopify import ShopifyPlatformAdapter, ShopifySettings

# 合成店铺与占位令牌只用于本地内存协议模拟, 不对应任何真实 Shopify 店铺或凭据.
SIMULATOR_SHOP = "sellerflow-local-simulator"
SIMULATOR_SHOP_DOMAIN = f"{SIMULATOR_SHOP}.myshopify.com"
# 该占位值不是密钥, 仅用于让真实适配器通过本地模拟器的固定令牌校验.
SIMULATOR_ACCESS_TOKEN = "shpat_sellerflow_local_simulator_placeholder"  # noqa: S105
SIMULATOR_GRAPHQL_URL = f"https://{SIMULATOR_SHOP_DOMAIN}/admin/api/2026-10/graphql.json"


class ShopifySimulator:
    """在进程内存中模拟单个 Shopify 开发测试店的 Admin GraphQL 行为.

    模拟器只保存商品编号、handle 与状态三种安全字段, 不保存标题、描述或
    metafield 正文; 请求仍由真实 ShopifyPlatformAdapter 按正式协议发出,
    因此可以验证白名单、状态映射、未知结果对账和审计. 故障开关只存在于
    Python 对象中, 不提供任何 HTTP 控制入口, 也不会打开真实网络连接.
    """

    def __init__(self, *, record_requests: bool = False) -> None:
        self._record_requests = record_requests
        # 默认不保留请求对象, 避免本地进程内存长期持有草稿正文和请求头.
        self.requests: list[httpx.Request] = []
        self.graphql_requests: list[httpx.Request] = []
        self._products: dict[str, dict[str, object]] = {}
        self._handles: dict[str, str] = {}
        self._next_product_number = 1001
        # 以下故障注入开关只在测试或本地演练中由 Python 侧显式设置.
        self.drop_next_create_response = False
        self.drop_next_update_response = False
        self.reject_next_with_graphql_error = False

    @property
    def products(self) -> dict[str, dict[str, object]]:
        """返回按商品编号索引的内存商品只读快照, 供测试与本地核对."""
        return {product_id: dict(product) for product_id, product in self._products.items()}

    def transport(self) -> httpx.AsyncBaseTransport:
        """返回把真实适配器请求路由到本模拟器的异步传输层."""
        return ShopifySimulatorTransport(self)

    def handle(self, request: httpx.Request) -> httpx.Response:
        """按固定端点、合成令牌和 GraphQL 操作返回可预测的内存响应."""
        if self._record_requests:
            self.requests.append(request)
        if request.method != "POST" or str(request.url) != SIMULATOR_GRAPHQL_URL:
            return httpx.Response(404, json={"errors": [{"message": "not found"}]})
        if request.headers.get("X-Shopify-Access-Token") != SIMULATOR_ACCESS_TOKEN:
            return httpx.Response(401, json={"errors": [{"message": "unauthorized"}]})
        if self._record_requests:
            self.graphql_requests.append(request)
        body = self._parse_body(request)
        if body is None:
            return httpx.Response(400, json={"errors": [{"message": "invalid request"}]})
        if self.reject_next_with_graphql_error:
            self.reject_next_with_graphql_error = False
            return _graphql_error("simulated unknown outcome")
        query = body.get("query")
        variables = body.get("variables")
        if not isinstance(query, str) or not isinstance(variables, dict):
            return _graphql_error("invalid request")
        variable_map = cast(dict[str, object], variables)
        if "productCreate(" in query:
            return self._create_product(variable_map)
        if "productUpdate(" in query:
            return self._update_product(variable_map)
        if "productByIdentifier(" in query:
            return self._product_by_handle(variable_map)
        if "SellerFlowProductById" in query:
            return self._product_by_id(variable_map)
        return _graphql_error("unsupported operation")

    def _create_product(self, variables: dict[str, object]) -> httpx.Response:
        """创建确定性 handle 的内存商品; 可模拟商品已写入但响应丢失."""
        product_input = variables.get("product")
        if not isinstance(product_input, dict):
            return _graphql_error("invalid product input")
        input_map = cast(dict[str, object], product_input)
        handle = input_map.get("handle")
        status = input_map.get("status")
        if not isinstance(handle, str) or not handle or status not in {"ACTIVE", "DRAFT"}:
            return _graphql_error("invalid product input")
        if handle in self._handles:
            # 与真实 Shopify 一致, 重复 handle 通过 userErrors 明确拒绝.
            return _mutation_response(
                "productCreate",
                None,
                [{"field": ["handle"], "message": "handle already exists"}],
            )
        product_id = f"gid://shopify/Product/{self._next_product_number}"
        self._next_product_number += 1
        product: dict[str, object] = {
            "id": product_id,
            "handle": handle,
            "status": str(status),
        }
        self._products[product_id] = product
        self._handles[handle] = product_id
        if self.drop_next_create_response:
            self.drop_next_create_response = False
            # 响应丢失发生在写入之后, 服务层必须进入待对账而不是伪造成功.
            raise httpx.ReadTimeout("simulated lost create response")
        return _mutation_response("productCreate", product, [])

    def _update_product(self, variables: dict[str, object]) -> httpx.Response:
        """更新内存商品状态; 可模拟更新已生效但响应丢失."""
        product_input = variables.get("product")
        if not isinstance(product_input, dict):
            return _graphql_error("invalid product input")
        input_map = cast(dict[str, object], product_input)
        product_id = input_map.get("id")
        status = input_map.get("status")
        if not isinstance(product_id, str) or status not in {"ACTIVE", "DRAFT"}:
            return _graphql_error("invalid product input")
        existing = self._products.get(product_id)
        if existing is None:
            return _mutation_response(
                "productUpdate",
                None,
                [{"field": ["id"], "message": "product not found"}],
            )
        updated = {**existing, "status": str(status)}
        self._products[product_id] = updated
        if self.drop_next_update_response:
            self.drop_next_update_response = False
            raise httpx.ReadTimeout("simulated lost update response")
        return _mutation_response("productUpdate", updated, [])

    def _product_by_handle(self, variables: dict[str, object]) -> httpx.Response:
        """按确定性 handle 返回商品, 用于提交结果未知后的读回对账."""
        identifier = variables.get("identifier")
        if not isinstance(identifier, dict):
            return _graphql_error("invalid identifier")
        handle = cast(dict[str, object], identifier).get("handle")
        if not isinstance(handle, str):
            return _graphql_error("invalid identifier")
        product_id = self._handles.get(handle)
        product = self._products.get(product_id) if product_id is not None else None
        return _graphql_response({"productByIdentifier": _copy_product(product)})

    def _product_by_id(self, variables: dict[str, object]) -> httpx.Response:
        """按已保存商品编号返回商品, 用于暂停或恢复结果的对账."""
        product_id = variables.get("id")
        if not isinstance(product_id, str):
            return _graphql_error("invalid product id")
        return _graphql_response({"product": _copy_product(self._products.get(product_id))})

    @staticmethod
    def _parse_body(request: httpx.Request) -> dict[str, object] | None:
        """只接受 JSON 对象请求体, 解析失败返回空以映射为固定 400."""
        try:
            parsed: Any = json.loads(request.content)
        except ValueError:
            return None
        if not isinstance(parsed, dict):
            return None
        return cast(dict[str, object], parsed)


class ShopifySimulatorTransport(httpx.AsyncBaseTransport):
    """把真实 Shopify 适配器的出站请求交给内存模拟器的传输层.

    该传输层不会打开任何真实网络连接, 也不接受外部 HTTP 控制指令.
    """

    def __init__(self, simulator: ShopifySimulator) -> None:
        self._simulator = simulator

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """读取完整请求后按模拟店铺协议返回响应, 不记录或转发到网络."""
        await request.aread()
        return self._simulator.handle(request)


def simulator_shopify_settings() -> ShopifySettings:
    """构造完全由合成值组成的 Shopify 配置, 不读取环境变量或 .env."""
    # 显式传入全部字段, 避免进程环境中已有的 SHOPIFY_* 配置影响本地模拟器.
    return ShopifySettings(
        shop=SIMULATOR_SHOP,
        admin_access_token=SecretStr(SIMULATOR_ACCESS_TOKEN),
        client_id=None,
        client_secret=None,
        timeout_seconds=5.0,
    )


def create_shopify_simulator_adapter(
    simulator: ShopifySimulator | None = None,
) -> ShopifyPlatformAdapter:
    """用合成配置和内存传输层构造真实 Shopify 适配器.

    传入同一个 simulator 实例可以在测试中注入响应丢失或 GraphQL 错误;
    不传时每次调用都会创建独立的内存店铺状态.
    """
    state = simulator if simulator is not None else ShopifySimulator()
    return ShopifyPlatformAdapter(simulator_shopify_settings(), transport=state.transport())


def _copy_product(product: dict[str, object] | None) -> dict[str, object] | None:
    """复制内存商品或返回空, 避免调用方修改模拟器内部状态."""
    return dict(product) if product is not None else None


def _graphql_response(data: dict[str, object]) -> httpx.Response:
    """构造带官方成本字段的 GraphQL 成功响应, 便于适配器校准配额预算."""
    return httpx.Response(
        200,
        json={
            "data": data,
            "extensions": {
                "cost": {
                    "requestedQueryCost": 10,
                    "actualQueryCost": 5,
                    "throttleStatus": {
                        "maximumAvailable": 1000.0,
                        "currentlyAvailable": 990.0,
                        "restoreRate": 50.0,
                    },
                }
            },
        },
    )


def _mutation_response(
    field_name: str,
    product: dict[str, object] | None,
    user_errors: list[dict[str, object]],
) -> httpx.Response:
    """构造与真实 Shopify mutation 一致的 product/userErrors 包装层."""
    return _graphql_response(
        {
            field_name: {
                "product": _copy_product(product),
                "userErrors": user_errors,
            }
        }
    )


def _graphql_error(message: str) -> httpx.Response:
    """构造顶层 GraphQL 错误, 适配器会将其映射为未知结果待对账."""
    return httpx.Response(200, json={"errors": [{"message": message}]})
