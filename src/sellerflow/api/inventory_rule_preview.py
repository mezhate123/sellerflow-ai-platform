"""库存规则候选参数的只读批量预演 HTTP 接口."""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.responses import Response

from sellerflow.auth.access import AccessControl
from sellerflow.auth.models import Permission, User
from sellerflow.rules.preview import (
    InventoryRulePreviewRequest,
    InventoryRulePreviewResponse,
    InventoryRulePreviewService,
)

_VALIDATION_MESSAGES = {
    "bool_parsing": "字段必须是布尔值",
    "bool_type": "字段必须是布尔值",
    "extra_forbidden": "请求包含未允许的字段",
    "greater_than_equal": "数值低于允许下限",
    "int_parsing": "字段必须是整数",
    "int_type": "字段必须是整数",
    "json_invalid": "请求正文不是合法 JSON",
    "less_than_equal": "数值超过允许上限",
    "list_type": "字段必须是数组",
    "missing": "缺少必填字段",
    "model_attributes_type": "字段必须是对象",
    "model_type": "字段必须是对象",
    "string_too_long": "字符串长度超过上限",
    "string_too_short": "字符串长度不足",
    "string_type": "字段必须是字符串",
    "too_long": "数组超过长度上限",
    "too_short": "数组不能为空",
}


def _sanitized_validation_errors(
    exc: RequestValidationError,
) -> list[dict[str, object]]:
    """仅保留安全错误定位和固定中文说明, 不回显输入值或未知字段名."""
    details: list[dict[str, object]] = []
    for error in exc.errors():
        error_type = str(error.get("type", "value_error"))
        location = list(error.get("loc", ()))
        if error_type == "extra_forbidden" and location:
            # 未知字段名本身也可能被填入密钥或数据库地址, 连同值一起从错误定位中移除.
            location = location[:-1]
        message = _VALIDATION_MESSAGES.get(error_type, "请求参数不符合接口约束")
        if error.get("msg") == "Value error, SKU 不能包含控制字符":
            message = "SKU 不能包含控制字符"
        details.append({"type": error_type, "loc": location, "msg": message})
    return details


class _SanitizedValidationRoute(APIRoute):
    """为预演入口提供不泄露原始输入的标准 422 响应."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """包装默认路由处理器, 仅在参数校验失败时替换敏感错误上下文."""
        original_handler = super().get_route_handler()

        async def sanitized_handler(request: Request) -> Response:
            """执行默认校验并返回只含白名单错误字段的 422 JSON."""
            try:
                return await original_handler(request)
            except RequestValidationError as exc:
                return JSONResponse(
                    status_code=422,
                    content={"detail": _sanitized_validation_errors(exc)},
                )

        return sanitized_handler


def create_inventory_rule_preview_router(
    service: InventoryRulePreviewService,
    access: AccessControl,
) -> APIRouter:
    """创建只读预演路由; POST 用于承载批量输入, 不表示会修改规则数据."""
    router = APIRouter(
        prefix="/api/v1/inventory-rules",
        tags=["inventory-rules"],
        route_class=_SanitizedValidationRoute,
    )

    @router.post(
        "/sandbox-low-stock-pause/preview",
        response_model=InventoryRulePreviewResponse,
        summary="只读预演候选库存规则对批量 SKU 的影响",
    )
    def preview_inventory_rule(
        request: InventoryRulePreviewRequest,
        user: Annotated[User, Depends(access.require(Permission.RULE_WRITE))],
    ) -> InventoryRulePreviewResponse:
        """模拟候选规则并返回逐项决策; 不修改配置、库存、动作或审计记录."""
        del user
        return service.preview(request)

    return router
