"""库存同步运行 CSV 导出的格式、上限、权限、脱敏和无副作用测试."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from sellerflow.auth.models import ROLE_PERMISSIONS, Permission, Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.store import ExecutionStore
from sellerflow.inventory_sync.export import safe_cell
from sellerflow.inventory_sync.models import InventorySourceItem
from sellerflow.inventory_sync.store import InventorySyncStore
from sellerflow.listing.provider import LocalListingGenerator
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app

CSV_HEADERS = [
    "运行编号",
    "重试原运行编号",
    "来源",
    "操作人",
    "状态",
    "总条目数",
    "已应用数",
    "无需动作数",
    "跳过数",
    "失败数",
    "结果说明",
    "创建时间(UTC)",
    "开始时间(UTC)",
    "完成时间(UTC)",
    "更新时间(UTC)",
]

USER_PASSWORD = "correct-horse-battery"
EXPORT_FILENAME_PATTERN = re.compile(
    r'attachment; filename="sellerflow-inventory-sync-runs-\d{8}T\d{6}Z\.csv"'
)


class StaticInventoryAdapter:
    """返回固定空快照并记录调用次数, 让导出测试不访问真实库存源."""

    def __init__(self, snapshot: list[InventorySourceItem] | None = None) -> None:
        self._snapshot = snapshot or []
        self.calls: list[str] = []

    async def fetch_inventory(self, *, sync_run_id: str) -> list[InventorySourceItem]:
        """记录运行编号并返回快照副本."""
        self.calls.append(sync_run_id)
        return list(self._snapshot)


class RaisingInventoryAdapter:
    """抛出携带模拟凭据的异常, 验证导出和审计不会扩散底层正文."""

    def __init__(self, error: Exception) -> None:
        self._error = error
        self.calls: list[str] = []

    async def fetch_inventory(self, *, sync_run_id: str) -> list[InventorySourceItem]:
        """记录调用后抛出受控测试异常."""
        self.calls.append(sync_run_id)
        raise self._error


def _build_app(
    database: Path,
    adapter: StaticInventoryAdapter | RaisingInventoryAdapter,
    *,
    auth_enabled: bool = False,
) -> Any:
    """用隔离数据库和确定性本地组件构建完整应用."""
    return create_app(
        generator=LocalListingGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=SandboxPlatformAdapter(),
        auth_enabled=auth_enabled,
        inventory_source_adapter=adapter,
    )


async def _request(app: Any, method: str, path: str) -> httpx.Response:
    """通过内存 ASGI 客户端发送单次请求并返回完整响应."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path)


def _insert_run(
    database: Path,
    run_id: str,
    *,
    retry_of_run_id: str | None = None,
    source: str = "erp-main",
    actor: str = "库存运营",
    idempotency_key: str | None = None,
    status: str = "pending",
    total_items: int = 0,
    applied_count: int = 0,
    unchanged_count: int = 0,
    skipped_count: int = 0,
    failed_count: int = 0,
    result_message: str | None = None,
    created_at: str = "2027-01-01T00:00:00+00:00",
    started_at: str | None = None,
    completed_at: str | None = None,
    updated_at: str = "2027-01-01T00:00:00+00:00",
) -> None:
    """按线上表结构写入一条受控运行记录, 用于固定时间和危险字符边界."""
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            INSERT INTO inventory_sync_runs (
                id, retry_of_run_id, source, actor, idempotency_key, status,
                total_items, applied_count, unchanged_count, skipped_count, failed_count,
                result_message, created_at, started_at, completed_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                retry_of_run_id,
                source,
                actor,
                idempotency_key or f"key-{run_id}",
                status,
                total_items,
                applied_count,
                unchanged_count,
                skipped_count,
                failed_count,
                result_message,
                created_at,
                started_at,
                completed_at,
                updated_at,
            ),
        )


def _table_counts(database: Path) -> dict[str, int]:
    """读取固定业务表行数, 验证导出不会产生运行、事件或认证审计副作用."""
    with sqlite3.connect(database) as connection:
        return {
            "inventory_sync_runs": int(
                connection.execute("SELECT COUNT(*) FROM inventory_sync_runs").fetchone()[0]
            ),
            "inventory_sync_items": int(
                connection.execute("SELECT COUNT(*) FROM inventory_sync_items").fetchone()[0]
            ),
            "inventory_sync_events": int(
                connection.execute("SELECT COUNT(*) FROM inventory_sync_events").fetchone()[0]
            ),
            "auth_events": int(
                connection.execute("SELECT COUNT(*) FROM auth_events").fetchone()[0]
            ),
        }


async def test_empty_inventory_sync_export_returns_bom_and_chinese_headers(
    tmp_path: Path,
) -> None:
    """空库导出保留 UTF-8 BOM 和固定中文表头, 不伪造任何运行行."""
    response = await _request(
        _build_app(tmp_path / "empty-export.db", StaticInventoryAdapter()),
        "GET",
        "/api/v1/inventory-sync/runs/export",
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert EXPORT_FILENAME_PATTERN.fullmatch(response.headers["content-disposition"])
    assert response.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows == [CSV_HEADERS]


async def test_export_orders_runs_and_preserves_empty_optional_cells(tmp_path: Path) -> None:
    """导出按更新时间与编号倒序, UTC 归一且未开始或未完成时间保持空单元格."""
    database = tmp_path / "ordered-export.db"
    InventorySyncStore(database).ensure_schema()
    _insert_run(
        database,
        "run-a",
        source="erp-main",
        created_at="2027-01-02T08:00:00+08:00",
        updated_at="2027-01-02T00:00:01+00:00",
    )
    _insert_run(
        database,
        "run-b",
        retry_of_run_id="run-a",
        status="completed",
        total_items=2,
        applied_count=1,
        unchanged_count=1,
        result_message="库存同步完成",
        created_at="2027-01-01T23:59:58+00:00",
        started_at="2027-01-01T23:59:59+00:00",
        completed_at="2027-01-02T00:00:05+00:00",
        updated_at="2027-01-02T00:00:05+00:00",
    )
    _insert_run(
        database,
        "run-z",
        status="failed",
        failed_count=1,
        result_message="库存源读取失败, 未应用任何库存规则",
        started_at="2027-01-02T00:00:02+00:00",
        completed_at="2027-01-02T00:00:05+00:00",
        updated_at="2027-01-02T00:00:05+00:00",
    )

    response = await _request(
        _build_app(database, StaticInventoryAdapter()),
        "GET",
        "/api/v1/inventory-sync/runs/export",
    )

    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows[0] == CSV_HEADERS
    assert [row[0] for row in rows[1:]] == ["run-z", "run-b", "run-a"]
    by_id = {row[0]: row for row in rows[1:]}
    assert by_id["run-b"][1] == "run-a"
    assert by_id["run-b"][4:10] == ["completed", "2", "1", "1", "0", "0"]
    assert by_id["run-a"][11] == "2027-01-02T00:00:00+00:00"
    assert by_id["run-a"][12] == ""
    assert by_id["run-a"][13] == ""
    assert by_id["run-a"][10] == ""


async def test_export_neutralizes_formula_prefixes_and_escapes_csv_text(
    tmp_path: Path,
) -> None:
    """危险公式前缀先加单引号, 逗号、引号和换行再由 CSV 规则完整往返."""
    for dangerous in ("=1+1", "+SUM(A1)", "-1", "@cmd", "\tlead", "\rlead"):
        assert safe_cell(dangerous) == f"'{dangerous}"
    assert safe_cell(None) == ""
    assert safe_cell("普通文本") == "普通文本"

    database = tmp_path / "formula-export.db"
    InventorySyncStore(database).ensure_schema()
    _insert_run(
        database,
        "\tPARENT",
        source="=source",
        actor="库存运营",
        updated_at="2027-01-04T00:00:01+00:00",
    )
    _insert_run(
        database,
        "=CHILD",
        retry_of_run_id="\tPARENT",
        source="+source",
        actor="-actor",
        result_message='@SUM(A1), "quoted"\n第二行',
        updated_at="2027-01-04T00:00:02+00:00",
    )

    response = await _request(
        _build_app(database, StaticInventoryAdapter()),
        "GET",
        "/api/v1/inventory-sync/runs/export",
    )

    assert response.status_code == 200
    assert response.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows[0] == CSV_HEADERS
    assert rows[1][0] == "'=CHILD"
    assert rows[1][1] == "'\tPARENT"
    assert rows[1][2] == "'+source"
    assert rows[1][3] == "'-actor"
    assert rows[1][10] == '\'@SUM(A1), "quoted"\n第二行'
    assert rows[2][0] == "'\tPARENT"
    assert rows[2][2] == "'=source"


async def test_export_allows_10000_runs_and_rejects_10001_without_truncation(
    tmp_path: Path,
) -> None:
    """正好 10,000 条完整导出, 第 10,001 条返回固定中文 422 而不静默截断."""
    database = tmp_path / "limit-export.db"
    InventorySyncStore(database).ensure_schema()
    timestamp = "2027-01-03T00:00:00+00:00"
    rows = [
        (
            f"limit-run-{index:05d}",
            None,
            "erp-main",
            "批量测试",
            f"key-{index}",
            "completed",
            0,
            0,
            0,
            0,
            0,
            "库存同步完成",
            timestamp,
            timestamp,
            timestamp,
            timestamp,
        )
        for index in range(10_000)
    ]
    with sqlite3.connect(database) as connection:
        connection.executemany(
            """
            INSERT INTO inventory_sync_runs (
                id, retry_of_run_id, source, actor, idempotency_key, status,
                total_items, applied_count, unchanged_count, skipped_count, failed_count,
                result_message, created_at, started_at, completed_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
    app = _build_app(database, StaticInventoryAdapter())

    exported = await _request(app, "GET", "/api/v1/inventory-sync/runs/export")
    assert exported.status_code == 200
    parsed = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"))))
    assert len(parsed) == 10_001
    assert parsed[1][0] == "limit-run-09999"
    assert parsed[-1][0] == "limit-run-00000"

    _insert_run(
        database,
        "overflow",
        status="completed",
        result_message="库存同步完成",
        created_at=timestamp,
        started_at=timestamp,
        completed_at=timestamp,
        updated_at=timestamp,
    )
    rejected = await _request(app, "GET", "/api/v1/inventory-sync/runs/export")
    assert rejected.status_code == 422
    assert rejected.json() == {"detail": "库存同步运行超过 10000 条导出上限, 无法生成 CSV"}
    assert "text/csv" not in rejected.headers["content-type"]
    assert "content-disposition" not in rejected.headers


async def test_export_redacts_sensitive_details_and_has_no_side_effects(
    tmp_path: Path,
) -> None:
    """适配器异常凭据和幂等键不进入导出或审计, 导出前后业务与审计行数不变."""
    database = tmp_path / "safe-export.db"
    sensitive_markers = [
        "postgresql://db-user:SECRET_DB_PASSWORD@database.internal/sellerflow",
        "Bearer SECRET_AUTHORIZATION_TOKEN",
        "session=SECRET_COOKIE_VALUE",
        "DEEPSEEK_API_KEY=SECRET_MODEL_KEY",
        "SECRET_EXCEPTION_BODY",
    ]
    adapter = RaisingInventoryAdapter(RuntimeError("; ".join(sensitive_markers)))
    app = _build_app(database, adapter)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post(
            "/api/v1/inventory-sync/runs",
            json={
                "idempotency_key": "SECRET_IDEMPOTENCY_KEY",
                "source": "erp-main",
                "actor": "库存运营",
            },
        )
        audit_before = await client.get("/api/v1/audit-events", params={"limit": "100"})
        counts_before = _table_counts(database)
        exported = await client.get("/api/v1/inventory-sync/runs/export")
        counts_after = _table_counts(database)
        audit_after = await client.get("/api/v1/audit-events", params={"limit": "100"})

    assert created.status_code == 200
    assert created.json()["status"] == "failed"
    assert created.json()["result_message"] == "库存源读取失败, 未应用任何库存规则"
    assert exported.status_code == 200
    assert audit_before.status_code == 200
    assert audit_after.status_code == 200
    assert counts_after == counts_before
    assert audit_after.json()["total"] == audit_before.json()["total"]
    assert len(adapter.calls) == 1
    csv_text = exported.content.decode("utf-8-sig")
    for marker in sensitive_markers:
        assert marker not in created.text
        assert marker not in exported.text
        assert marker not in csv_text
        assert marker not in audit_after.text
    assert "SECRET_IDEMPOTENCY_KEY" not in exported.text
    assert "SECRET_IDEMPOTENCY_KEY" not in audit_after.text
    assert all("export" not in item["event_type"] for item in audit_after.json()["items"])


async def test_api_created_successful_run_exports_without_idempotency_key(
    tmp_path: Path,
) -> None:
    """真实 API 创建的成功运行可立即导出, 结果不泄露幂等键."""
    database = tmp_path / "success-export.db"
    adapter = StaticInventoryAdapter()
    app = _build_app(database, adapter)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post(
            "/api/v1/inventory-sync/runs",
            json={
                "idempotency_key": "success-idempotency-key",
                "source": "erp-main",
                "actor": "库存运营",
            },
        )
        exported = await client.get("/api/v1/inventory-sync/runs/export")

    assert created.status_code == 200
    assert exported.status_code == 200
    csv_text = exported.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert rows[0] == CSV_HEADERS
    assert len(rows) == 2
    assert rows[1][0] == created.json()["id"]
    assert rows[1][4] == "completed"
    assert rows[1][10] == "库存快照为空, 未应用任何库存规则"
    assert "success-idempotency-key" not in csv_text
    assert len(adapter.calls) == 1


async def test_export_requires_login_and_execution_read_permission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未登录返回固定 401, 缺少执行读取权限返回固定 403, 只读审计角色可导出."""
    database = tmp_path / "secure-export.db"
    auth_store = AuthStore(database)
    auth_store.ensure_schema()
    auth_store.create_user("operator", "库存运营", USER_PASSWORD, Role.OPERATOR)
    auth_store.create_user("auditor", "只读审计", USER_PASSWORD, Role.AUDITOR)
    app = _build_app(database, StaticInventoryAdapter(), auth_enabled=True)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as anonymous:
        unauthorized = await anonymous.get("/api/v1/inventory-sync/runs/export")
    assert unauthorized.status_code == 401
    assert unauthorized.json() == {"detail": "请先登录"}

    async with (
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as operator,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as auditor,
    ):
        operator_login = await operator.post(
            "/api/v1/auth/login",
            json={"username": "operator", "password": USER_PASSWORD},
        )
        auditor_login = await auditor.post(
            "/api/v1/auth/login",
            json={"username": "auditor", "password": USER_PASSWORD},
        )
        assert operator_login.status_code == 200
        assert auditor_login.status_code == 200
        monkeypatch.setitem(
            ROLE_PERMISSIONS,
            Role.OPERATOR,
            ROLE_PERMISSIONS[Role.OPERATOR] - {Permission.EXECUTION_READ},
        )
        forbidden = await operator.get("/api/v1/inventory-sync/runs/export")
        allowed = await auditor.get("/api/v1/inventory-sync/runs/export")

    assert forbidden.status_code == 403
    assert forbidden.json() == {"detail": "当前角色 operator 无权执行此操作"}
    assert allowed.status_code == 200
    assert EXPORT_FILENAME_PATTERN.fullmatch(allowed.headers["content-disposition"])
    assert allowed.content.startswith(b"\xef\xbb\xbf")
