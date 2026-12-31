"""服务健康检查接口的自动化测试."""

from collections.abc import AsyncIterator

import httpx
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

import sellerflow.main as main_module
from sellerflow.database import REQUIRED_SCHEMA_REVISION, DatabaseTarget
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


async def test_ready_returns_503_when_database_is_unavailable(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """数据库不可用时就绪接口返回 503, 存活接口仍保持正常."""

    def unavailable(_target: DatabaseTarget) -> str:
        """模拟数据库连接失败."""
        return "数据库暂时不可用"

    monkeypatch.setattr(main_module, "database_readiness_error", unavailable)

    response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["detail"] == "数据库暂时不可用"
    assert (await client.get("/health/live")).status_code == 200


def test_required_schema_revision_matches_latest_alembic_head() -> None:
    """新增迁移后必须同步就绪版本, 防止数据库升级完成但服务仍返回 503."""
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    assert script.get_heads() == [REQUIRED_SCHEMA_REVISION]
