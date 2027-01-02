"""平台执行发布前确定性预检 HTTP 接口."""

from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.responses import Response

from sellerflow.auth.access import AccessControl
from sellerflow.auth.models import Permission, User
from sellerflow.execution.models import (
    ExecutionPreflightRequest,
    ExecutionPreflightResponse,
)
from sellerflow.execution.service import PlatformExecutionService

_VALIDATION_MESSAGES = {
    "extra_forbidden": "请求包含未允许的字段",
    "json_invalid": "请求正文不是合法 JSON",
    "list_type": "字段必须是数组",
    "literal_error": "字段取值不在允许范围内",
    "missing": "缺少必填字段",
    "model_attributes_type": "字段必须是对象",
    "model_type": "字段必须是对象",
    "string_too_long": "字符串长度超过上限",
    "string_too_short": "字符串长度不足",
    "string_type": "字段必须是字符串",
    "too_long": "数组超过长度上限",
    "too_short": "数组不能为空",
}
_CUSTOM_VALIDATION_MESSAGES = {
    "审核任务编号只能包含 1 至 100 位字母、数字及 ._:-": (
        "审核任务编号只能包含 1 至 100 位字母、数字及 ._:-"
    ),
    "审核任务编号不能重复": "审核任务编号不能重复",
}


def _sanitized_validation_errors(
    exc: RequestValidationError,
) -> list[dict[str, object]]:
    """只返回安全定位和固定中文原因, 不回显输入值、未知字段或异常文本."""
    details: list[dict[str, object]] = []
    for error in exc.errors():
        error_type = str(error.get("type", "value_error"))
        location = list(error.get("loc", ()))
        if error_type == "extra_forbidden" and location:
            # 未知字段名可能本身就是密钥或连接地址, 因此连字段定位也移除.
            location = location[:-1]
        message = _VALIDATION_MESSAGES.get(error_type, "请求参数不符合接口约束")
        raw_message = str(error.get("msg", ""))
        if error_type == "value_error" and raw_message.startswith("Value error, "):
            custom_message = raw_message.removeprefix("Value error, ")
            message = _CUSTOM_VALIDATION_MESSAGES.get(custom_message, "请求参数不符合接口约束")
        details.append({"type": error_type, "loc": location, "msg": message})
    return details


class _SanitizedValidationRoute(APIRoute):
    """为预检入口提供不泄露原始请求内容的标准 422 响应."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """包装默认参数校验, 仅在 422 分支替换敏感错误上下文."""
        original_handler = super().get_route_handler()

        async def sanitized_handler(request: Request) -> Response:
            """执行默认校验并返回白名单结构的固定中文错误."""
            try:
                return await original_handler(request)
            except RequestValidationError as exc:
                return JSONResponse(
                    status_code=422,
                    content={"detail": _sanitized_validation_errors(exc)},
                )

        return sanitized_handler


def create_execution_preflight_router(
    service: PlatformExecutionService,
    access: AccessControl,
) -> APIRouter:
    """创建受可信会话、CSRF 与执行写权限保护的只读预检路由."""
    router = APIRouter(
        prefix="/api/v1/executions",
        tags=["platform-executions"],
        route_class=_SanitizedValidationRoute,
    )

    @router.post(
        "/preflight",
        response_model=ExecutionPreflightResponse,
        summary="批量判定已批准定稿能否提交到目标平台",
    )
    def preflight_listings(
        request: ExecutionPreflightRequest,
        user: Annotated[User, Depends(access.require(Permission.EXECUTION_WRITE))],
    ) -> ExecutionPreflightResponse:
        """只读返回逐项可提交结论和固定中文问题原因."""
        del user
        return service.preflight_listings(request)

    return router
