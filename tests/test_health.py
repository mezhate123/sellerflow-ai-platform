"""服务健康检查接口的自动化测试."""

from collections.abc import AsyncIterator

import httpx
import pytest

from sellerflow.main import app


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    """提供直接连接内存应用的 HTTP 客户端, 测试不需要真正监听端口."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client


async def test_live_returns_ok(client: httpx.AsyncClient) -> None:
    """存活检查应返回 200 和正常状态."""
    response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_ready_returns_ok(client: httpx.AsyncClient) -> None:
    """就绪检查应返回 200 和正常状态."""
    response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
