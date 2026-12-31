"""请求编号、结构化访问日志和敏感信息保护测试."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI

import sellerflow.main as main_module
from sellerflow.database import DatabaseTarget
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.store import ExecutionStore
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app
from sellerflow.observability import REQUEST_ID_HEADER, resolve_request_id

_GENERATED_REQUEST_ID = re.compile(r"^[0-9a-f]{32}$")
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def build_app(
    tmp_path: Path, *, raise_server_exceptions: bool = True
) -> tuple[FastAPI, httpx.AsyncClient]:
    """创建隔离数据库上的测试应用和内存客户端."""
    database = tmp_path / "observability-test.db"
    store = ReviewTaskStore(database)
    app = create_app(
        task_store=store,
        execution_store=ExecutionStore(database),
        platform_adapter=SandboxPlatformAdapter(),
        auth_enabled=False,
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_server_exceptions)
    return app, httpx.AsyncClient(transport=transport, base_url="http://testserver")


def parse_access_logs(output: str) -> list[dict[str, Any]]:
    """从标准输出中解析结构化 HTTP 访问日志."""
    records: list[dict[str, Any]] = []
    for line in output.splitlines():
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue
        record = cast(dict[str, Any], payload)
        if record.get("event") == "http_request":
            records.append(record)
    return records


@pytest.fixture
async def observability_client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """提供使用临时数据库的异步测试客户端."""
    _app, client = build_app(tmp_path)
    try:
        yield client
    finally:
        await client.aclose()


async def test_normal_request_generates_request_id_and_json_log(
    observability_client: httpx.AsyncClient,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """正常请求应生成关联编号, 返回响应头并记录完整白名单字段."""
    capsys.readouterr()

    response = await observability_client.get("/health/live")

    request_id = response.headers[REQUEST_ID_HEADER]
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert _GENERATED_REQUEST_ID.fullmatch(request_id)
    logs = parse_access_logs(capsys.readouterr().out)
    assert len(logs) == 1
    record = logs[0]
    assert record["request_id"] == request_id
    assert record["method"] == "GET"
    assert record["path"] == "/health/live"
    assert record["status_code"] == 200
    assert isinstance(record["duration_ms"], float)
    assert record["duration_ms"] >= 0


async def test_valid_external_request_id_is_preserved_in_header_and_log(
    observability_client: httpx.AsyncClient,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """合法的外部请求编号应同时复用于响应头和结构化日志."""
    capsys.readouterr()
    external_id = "Client_ABC-123.4:5"

    response = await observability_client.get(
        "/health/live",
        headers={REQUEST_ID_HEADER: external_id},
    )

    assert response.status_code == 200
    assert response.headers[REQUEST_ID_HEADER] == external_id
    record = parse_access_logs(capsys.readouterr().out)[0]
    assert record["request_id"] == external_id


@pytest.mark.parametrize(
    "external_id",
    [
        "~invalid",
        "contains space",
        "a" * 65,
        "a/b",
    ],
)
async def test_invalid_or_overlong_external_request_id_is_rejected(
    observability_client: httpx.AsyncClient,
    capsys: pytest.CaptureFixture[str],
    external_id: str,
) -> None:
    """超长或含非法字符的编号不得被回显或写入日志, 改用安全生成值."""
    capsys.readouterr()

    response = await observability_client.get(
        "/health/live",
        headers={REQUEST_ID_HEADER: external_id},
    )

    generated = response.headers[REQUEST_ID_HEADER]
    assert response.status_code == 200
    assert generated != external_id
    assert _GENERATED_REQUEST_ID.fullmatch(generated)
    output = capsys.readouterr().out
    record = parse_access_logs(output)[0]
    assert record["request_id"] == generated
    assert external_id not in output


def test_duplicate_or_control_character_request_id_is_rejected() -> None:
    """重复请求头、控制字符和非 ASCII 编号都必须在进入日志前被拒绝."""
    duplicate_scope = {
        "type": "http",
        "headers": [
            (b"x-request-id", b"first-safe"),
            (b"X-Request-ID", b"second-safe"),
        ],
    }
    injected_scope = {
        "type": "http",
        "headers": [(b"x-request-id", b"safe\nforged")],
    }
    non_ascii_scope = {
        "type": "http",
        "headers": [(b"x-request-id", "编号".encode())],
    }

    for scope in (duplicate_scope, injected_scope, non_ascii_scope):
        request_id = resolve_request_id(scope)
        assert _GENERATED_REQUEST_ID.fullmatch(request_id)
        assert _SAFE_REQUEST_ID.fullmatch(request_id)


async def test_unhandled_exception_is_logged_and_keeps_500_behavior(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """未处理异常仍返回原有 500 文本, 并记录状态、耗时和合法请求编号."""
    app, client = build_app(tmp_path, raise_server_exceptions=False)

    @app.get("/test/unhandled")
    async def unhandled() -> None:
        """模拟未捕获异常, 验证观测逻辑不吞改失败."""
        raise RuntimeError("SENSITIVE_EXCEPTION_DETAIL")

    capsys.readouterr()
    try:
        response = await client.get(
            "/test/unhandled",
            headers={REQUEST_ID_HEADER: "trace-unhandled-500"},
        )
    finally:
        await client.aclose()

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert response.headers[REQUEST_ID_HEADER] == "trace-unhandled-500"
    output = capsys.readouterr().out
    record = parse_access_logs(output)[0]
    assert record["path"] == "/test/unhandled"
    assert record["status_code"] == 500
    assert record["request_id"] == "trace-unhandled-500"
    assert "SENSITIVE_EXCEPTION_DETAIL" not in output


async def test_existing_http_error_status_and_body_are_preserved_and_logged(
    observability_client: httpx.AsyncClient,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """已有 404 响应保持原状态和正文, 同时仍写入请求编号与访问日志."""
    capsys.readouterr()

    response = await observability_client.get("/missing-route")

    request_id = response.headers[REQUEST_ID_HEADER]
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
    record = parse_access_logs(capsys.readouterr().out)[0]
    assert record["status_code"] == 404
    assert record["request_id"] == request_id


async def test_readiness_503_is_logged_without_changing_response(
    observability_client: httpx.AsyncClient,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """业务异常转换的 503 继续保持中文错误正文, 响应头和日志仍有关联编号."""

    def unavailable(_target: DatabaseTarget) -> str:
        """返回不含数据库连接串的就绪错误."""
        return "数据库暂时不可用"

    monkeypatch.setattr(main_module, "database_readiness_error", unavailable)
    capsys.readouterr()

    response = await observability_client.get(
        "/health/ready",
        headers={REQUEST_ID_HEADER: "readiness-check-503"},
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "数据库暂时不可用"}
    assert response.headers[REQUEST_ID_HEADER] == "readiness-check-503"
    record = parse_access_logs(capsys.readouterr().out)[0]
    assert record["status_code"] == 503
    assert record["request_id"] == "readiness-check-503"


async def test_sensitive_headers_query_body_and_prompt_never_enter_logs(
    observability_client: httpx.AsyncClient,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Authorization、Cookie、CSRF、密钥、商品原文、提示词和完整请求体均不得入日志."""
    secrets = {
        "authorization": "Bearer SECRET_DEEPSEEK_KEY",
        "cookie": "session=SECRET_COOKIE",
        "csrf": "SECRET_CSRF_TOKEN",
        "database": "postgresql://user:SECRET_DB_PASSWORD@database/sellerflow",
        "product": "SECRET_PRODUCT_SOURCE_TEXT",
        "prompt": "SECRET_PROMPT_BODY",
    }
    body = json.dumps(
        {
            "source_text": secrets["product"],
            "prompt": secrets["prompt"],
            "complete_request_body": "SECRET_COMPLETE_BODY",
        }
    )
    capsys.readouterr()

    response = await observability_client.post(
        "/health/live",
        params={"prompt": secrets["prompt"], "database_url": secrets["database"]},
        headers={
            REQUEST_ID_HEADER: "safe-redaction-check",
            "Authorization": secrets["authorization"],
            "Cookie": secrets["cookie"],
            "X-CSRF-Token": secrets["csrf"],
            "X-Database-URL": secrets["database"],
            "X-DeepSeek-Key": secrets["authorization"],
        },
        content=body,
    )

    output = capsys.readouterr().out
    record = parse_access_logs(output)[0]
    assert response.status_code == 405
    assert response.headers[REQUEST_ID_HEADER] == "safe-redaction-check"
    assert record["path"] == "/health/live"
    assert record["method"] == "POST"
    assert set(record) == {
        "duration_ms",
        "event",
        "level",
        "method",
        "path",
        "request_id",
        "status_code",
        "timestamp",
    }
    for secret in (
        *secrets.values(),
        "SECRET_COMPLETE_BODY",
        "SECRET_DB_PASSWORD",
    ):
        assert secret not in output
