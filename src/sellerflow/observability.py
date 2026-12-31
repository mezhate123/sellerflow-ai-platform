"""HTTP 请求上下文、结构化访问日志和敏感信息保护工具."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping
from typing import Any, Final, cast
from uuid import uuid4

import structlog
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

REQUEST_ID_HEADER: Final = "X-Request-ID"
REQUEST_ID_SCOPE_KEY: Final = "sellerflow.request_id"

# 外部编号只允许常见日志关联字符, 避免控制字符、换行和超长内容污染日志.
_MAX_REQUEST_ID_LENGTH: Final = 64
_REQUEST_ID_PATTERN: Final = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_MAX_LOGGED_PATH_LENGTH: Final = 512


def configure_structured_logging() -> None:
    """将访问日志配置为单行 JSON, 便于本地检查和后续集中采集."""
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(ensure_ascii=False, sort_keys=True),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )


configure_structured_logging()
_LOGGER = structlog.get_logger("sellerflow.http")


def _external_request_id(scope: Mapping[str, Any]) -> str | None:
    """读取并验证单个外部请求编号; 缺失、重复或非法时返回 None."""
    raw_headers = cast(list[tuple[bytes, bytes]], scope.get("headers", []))
    values = [
        value for name, value in raw_headers if name.lower() == REQUEST_ID_HEADER.lower().encode()
    ]
    if len(values) != 1:
        return None

    try:
        candidate = values[0].decode("ascii")
    except UnicodeDecodeError:
        return None
    if len(candidate) > _MAX_REQUEST_ID_LENGTH or _REQUEST_ID_PATTERN.fullmatch(candidate) is None:
        return None
    return candidate


def resolve_request_id(scope: Mapping[str, Any]) -> str:
    """安全复用外部请求编号, 无法信任时生成新的服务端编号."""
    return _external_request_id(scope) or uuid4().hex


def _safe_log_text(value: object, max_length: int) -> str:
    """限制日志文本长度并替换控制字符, 防止额外字段绕过 JSON 边界."""
    if not isinstance(value, str):
        return ""
    return "".join(character if character.isprintable() else "?" for character in value)[
        :max_length
    ]


def request_id_headers(scope: Mapping[str, Any]) -> dict[str, str]:
    """从 ASGI 作用域提取已验证的请求编号, 供异常响应复用."""
    request_id = scope.get(REQUEST_ID_SCOPE_KEY)
    if isinstance(request_id, str) and _REQUEST_ID_PATTERN.fullmatch(request_id) is not None:
        return {REQUEST_ID_HEADER: request_id}
    return {}


def internal_server_error_response(request: Request, exception: Exception) -> Response:
    """保持默认 500 响应内容, 仅补充已建立的请求编号响应头."""
    del exception
    return PlainTextResponse(
        "Internal Server Error",
        status_code=500,
        headers=request_id_headers(request.scope),
    )


class RequestObservabilityMiddleware:
    """为每个 HTTP 请求建立关联编号, 记录白名单访问字段并写入响应头."""

    def __init__(self, app: ASGIApp) -> None:
        """保存内层 ASGI 应用, 不读取或缓存请求正文."""
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """执行请求并在正常返回或抛出异常时都完成日志记录."""
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = resolve_request_id(scope)
        scope[REQUEST_ID_SCOPE_KEY] = request_id
        started_at = time.perf_counter()
        status_code: int | None = None

        async def send_with_request_id(message: Message) -> None:
            """在响应开始时写入统一编号, 不改变响应正文和已有状态码."""
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self._app(scope, receive, send_with_request_id)
        except BaseException:
            # 未形成响应即失败时按 500 记日志; 异常继续向上抛出以保留现有服务端行为.
            if status_code is None:
                status_code = 500
            raise
        finally:
            duration_ms = round(max(0.0, (time.perf_counter() - started_at) * 1000), 3)
            # 只记录固定白名单字段; 查询串、请求头、请求体和异常正文不会进入访问日志.
            _LOGGER.info(
                "http_request",
                request_id=request_id,
                method=_safe_log_text(scope.get("method"), 16),
                path=_safe_log_text(scope.get("path"), _MAX_LOGGED_PATH_LENGTH),
                status_code=status_code if status_code is not None else 500,
                duration_ms=duration_ms,
            )
