"""库存健康只读接口测试: 汇总、问题筛选、权限、排序和无写入边界."""

import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.store import ExecutionStore
from sellerflow.listing.models import GeneratedListingContent, ProductSource
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app
from sellerflow.rules.store import InventoryRuleStore

USER_PASSWORD = "inventory-health-test-password"
BASE_TIME = "2026-01-01T00:00:00+00:00"


class UnusedGenerator:
    """阻止健康查询测试意外访问真实模型服务."""

    @property
    def model_name(self) -> str:
        """返回固定模型名称."""
        return "inventory-health-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """健康接口不应触发生成; 若调用则直接失败."""
        del source
        raise AssertionError("库存健康测试不应调用模型")


def build_app(database: Path, *, auth_enabled: bool = False) -> Any:
    """构造共享临时数据库的应用, 默认关闭认证便于聚焦查询语义."""
    return create_app(
        generator=UnusedGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=SandboxPlatformAdapter(),
        auth_enabled=auth_enabled,
    )


async def request(
    app: Any,
    path: str = "/api/v1/inventory-health",
    *,
    params: dict[str, str | int] | None = None,
) -> httpx.Response:
    """通过内存 ASGI 客户端发送 GET 请求."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.get(path, params=params)


def seed_execution(
    database: Path,
    execution_id: str,
    *,
    sku: str,
    status: str = "active",
    quantity: int | None = None,
    paused_by_inventory: bool = False,
    updated_at: str = BASE_TIME,
    actor: str = "SENSITIVE-ACTOR-MARKER",
    last_error: str = "postgresql://secret-user:secret-pass@db.example/prod",
) -> None:
    """直接写入一条完整执行记录, 用受控时间验证排序与严格白名单."""
    ExecutionStore(database).ensure_schema()
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            INSERT INTO platform_executions (
                id, listing_task_id, listing_version, sku, platform, external_id,
                status, actor, last_error, inventory_quantity, paused_by_inventory,
                idempotency_key, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                execution_id,
                f"listing-{execution_id}",
                2,
                sku,
                "sandbox",
                f"external-{execution_id}",
                status,
                actor,
                last_error,
                quantity,
                1 if paused_by_inventory else 0,
                f"SENSITIVE-IDEMPOTENCY-{execution_id}",
                BASE_TIME,
                updated_at,
            ),
        )


def seed_rule(database: Path, *, enabled: bool, threshold: int) -> None:
    """只创建规则表并写入一个受控当前版本, 保留真实版本读取语义."""
    store = InventoryRuleStore(database)
    store.create_schema()
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            INSERT INTO inventory_rule_versions (
                rule_key, version, enabled, threshold, actor, reason,
                idempotency_key, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "sandbox-low-stock-pause",
                1,
                1 if enabled else 0,
                threshold,
                "测试操作人",
                "测试规则",
                f"rule-{enabled}-{threshold}",
                BASE_TIME,
            ),
        )


def seed_issue_cases(database: Path) -> None:
    """写入覆盖五种问题标签及无问题对照的最小执行集合."""
    seed_rule(database, enabled=True, threshold=5)
    cases = [
        ("zero", "SKU-ZERO", "active", 0, False, 6),
        ("low", "SKU-LOW", "active", 2, False, 5),
        ("unreported", "SKU-UNREPORTED", "active", None, False, 4),
        ("auto", "SKU-AUTO", "paused", 0, True, 3),
        ("manual", "SKU-MANUAL", "paused", 10, False, 2),
        ("healthy", "SKU-HEALTHY", "active", 10, False, 1),
    ]
    for case_id, sku, status, quantity, paused_by_inventory, hour in cases:
        seed_execution(
            database,
            case_id,
            sku=sku,
            status=status,
            quantity=quantity,
            paused_by_inventory=paused_by_inventory,
            updated_at=f"2026-01-01T0{hour}:00:00+00:00",
        )


async def test_summary_sorting_pagination_and_whitelist(tmp_path: Path) -> None:
    """摘要统计全量记录, 列表固定倒序分页且只返回公开白名单字段."""
    database = tmp_path / "health.db"
    seed_rule(database, enabled=True, threshold=5)
    seed_execution(
        database,
        "auto",
        sku="SKU-AUTO",
        status="paused",
        quantity=0,
        paused_by_inventory=True,
        updated_at="2026-01-01T06:00:00+00:00",
    )
    seed_execution(
        database,
        "low",
        sku="SKU-LOW",
        quantity=2,
        updated_at="2026-01-01T05:00:00+00:00",
    )
    seed_execution(
        database,
        "high",
        sku="SKU-HIGH",
        quantity=10,
        updated_at="2026-01-01T04:00:00+00:00",
    )
    seed_execution(
        database,
        "manual",
        sku="SKU-MANUAL",
        status="paused",
        quantity=20,
        updated_at="2026-01-01T03:00:00+00:00",
    )
    seed_execution(
        database,
        "unreported",
        sku="SKU-UNREPORTED",
        updated_at="2026-01-01T02:00:00+00:00",
    )
    # active 上遗留的旧标记不应被误计为库存规则暂停或进入可售库存统计.
    seed_execution(
        database,
        "active-stale",
        sku="SKU-STALE",
        quantity=10,
        paused_by_inventory=True,
        updated_at="2026-01-01T01:00:00+00:00",
    )
    app = build_app(database)

    response = await request(app)
    assert response.status_code == 200
    payload = response.json()
    assert payload["rule_enabled"] is True
    assert payload["threshold"] == 5
    assert [item["id"] for item in payload["items"]] == [
        "auto",
        "low",
        "high",
        "manual",
        "unreported",
        "active-stale",
    ]
    assert payload["summary"] == {
        "total_executions": 6,
        "reported_inventory": 5,
        "unreported_inventory": 1,
        "zero_stock": 1,
        "active_stock_total": 22,
        "at_or_below_threshold": 2,
        "inventory_rule_paused": 1,
        "manual_paused": 1,
    }
    assert payload["total"] == 6
    assert payload["limit"] == 20
    assert payload["offset"] == 0

    expected_keys = {
        "id",
        "listing_task_id",
        "listing_version",
        "sku",
        "platform",
        "external_id",
        "status",
        "inventory_quantity",
        "paused_by_inventory",
        "updated_at",
        "issues",
    }
    assert set(payload["items"][0]) == expected_keys
    serialized = response.text
    assert "SENSITIVE-ACTOR-MARKER" not in serialized
    assert "SENSITIVE-IDEMPOTENCY" not in serialized
    assert "secret-pass" not in serialized

    filtered = await request(
        app,
        params={"issue_filter": "low_stock", "limit": 1, "offset": 1},
    )
    assert filtered.status_code == 200
    paged = filtered.json()
    assert paged["summary"] == payload["summary"]
    assert paged["total"] == 2
    assert paged["limit"] == 1
    assert paged["offset"] == 1
    assert [item["id"] for item in paged["items"]] == ["low"]


async def test_rule_absent_defaults_and_disabled_still_flags_low_stock(
    tmp_path: Path,
) -> None:
    """规则缺失时默认启用且阈值为零; 规则停用不影响低库存事实标签."""
    default_database = tmp_path / "default-rule.db"
    seed_execution(default_database, "zero", sku="SKU-ZERO", quantity=0)
    default_app = build_app(default_database)

    default_response = await request(default_app)
    assert default_response.status_code == 200
    default_payload = default_response.json()
    assert default_payload["rule_enabled"] is True
    assert default_payload["threshold"] == 0
    assert default_payload["items"][0]["issues"] == ["zero_stock", "low_stock"]

    disabled_database = tmp_path / "disabled-rule.db"
    seed_rule(disabled_database, enabled=False, threshold=5)
    seed_execution(disabled_database, "near-zero", sku="SKU-LOW", quantity=5)
    disabled_app = build_app(disabled_database)

    disabled_response = await request(disabled_app)
    assert disabled_response.status_code == 200
    disabled_payload = disabled_response.json()
    assert disabled_payload["rule_enabled"] is False
    assert disabled_payload["threshold"] == 5
    assert disabled_payload["items"][0]["issues"] == ["low_stock"]
    assert disabled_payload["summary"]["at_or_below_threshold"] == 1


@pytest.mark.parametrize(
    ("issue_filter", "expected_ids"),
    [
        ("zero_stock", ["zero", "auto"]),
        ("low_stock", ["zero", "low", "auto"]),
        ("unreported_inventory", ["unreported"]),
        ("inventory_rule_paused", ["auto"]),
        ("manual_paused", ["manual"]),
    ],
)
async def test_all_issue_filters_match_only_their_labeled_items(
    tmp_path: Path,
    issue_filter: str,
    expected_ids: list[str],
) -> None:
    """五种问题筛选只返回具有对应确定性标签的执行记录."""
    database = tmp_path / f"{issue_filter}.db"
    seed_issue_cases(database)
    response = await request(
        build_app(database),
        params={"issue_filter": issue_filter},
    )
    assert response.status_code == 200
    payload = response.json()
    assert [item["id"] for item in payload["items"]] == expected_ids
    assert payload["total"] == len(expected_ids)
    assert payload["summary"]["total_executions"] == 6


@pytest.mark.parametrize(
    "params",
    [
        {"issue_filter": "unknown_issue"},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
    ],
)
async def test_invalid_query_parameters_return_422(
    tmp_path: Path, params: dict[str, str | int]
) -> None:
    """非法问题标签、分页上限和负偏移由接口校验拒绝."""
    response = await request(build_app(tmp_path / "invalid.db"), params=params)
    assert response.status_code == 422


async def test_anonymous_is_rejected_and_all_roles_can_read(tmp_path: Path) -> None:
    """健康接口要求登录, 并复用四种内置角色均具备的执行只读权限."""
    database = tmp_path / "permissions.db"
    app = build_app(database, auth_enabled=True)
    auth_store = AuthStore(database)
    for username, role in [
        ("admin", Role.ADMIN),
        ("reviewer", Role.REVIEWER),
        ("operator", Role.OPERATOR),
        ("auditor", Role.AUDITOR),
    ]:
        auth_store.create_user(username, f"{username} 用户", USER_PASSWORD, role)

    anonymous = await request(app)
    assert anonymous.status_code == 401

    for username, _ in [
        ("admin", Role.ADMIN),
        ("reviewer", Role.REVIEWER),
        ("operator", Role.OPERATOR),
        ("auditor", Role.AUDITOR),
    ]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={"username": username, "password": USER_PASSWORD},
            )
            assert login.status_code == 200
            response = await client.get("/api/v1/inventory-health")
            assert response.status_code == 200


async def test_health_query_uses_only_read_only_connections_and_creates_no_tables(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """空库查询不创建执行或规则表, 服务层与存储层连接都显式声明只读."""
    database = tmp_path / "empty.db"
    app = build_app(database)
    read_only_calls: list[bool] = []

    import sellerflow.execution.store as execution_store_module
    import sellerflow.rules.store as rule_store_module

    original = execution_store_module.database_connection

    def guarded_connection(target: Any, *, read_only: bool = False) -> Any:
        """记录只读标记并拒绝任何意外写连接."""
        read_only_calls.append(read_only)
        assert read_only is True
        return original(target, read_only=read_only)

    monkeypatch.setattr(execution_store_module, "database_connection", guarded_connection)
    monkeypatch.setattr(rule_store_module, "database_connection", guarded_connection)

    response = await request(app)
    assert response.status_code == 200
    assert response.json()["summary"]["total_executions"] == 0
    assert response.json()["items"] == []
    assert read_only_calls == [True, True]
    with sqlite3.connect(database) as connection:
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    assert "platform_executions" not in tables
    assert "inventory_rule_versions" not in tables


async def test_empty_rule_table_is_not_backfilled_during_health_query(
    tmp_path: Path,
) -> None:
    """只存在空规则表时返回默认基线, 且不会擅自写入版本记录."""
    database = tmp_path / "empty-rule-table.db"
    InventoryRuleStore(database).create_schema()
    app = build_app(database)

    response = await request(app)
    assert response.status_code == 200
    assert response.json()["rule_enabled"] is True
    assert response.json()["threshold"] == 0
    with sqlite3.connect(database) as connection:
        rule_count = connection.execute("SELECT COUNT(*) FROM inventory_rule_versions").fetchone()
        execution_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'platform_executions'"
        ).fetchone()
    assert rule_count == (0,)
    assert execution_table is None


async def test_legacy_sqlite_table_without_inventory_columns_is_read_without_migration(
    tmp_path: Path,
) -> None:
    """历史执行表缺库存列时按未上报和人工来源读取, 不执行补列迁移."""
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            CREATE TABLE platform_executions (
                id TEXT PRIMARY KEY,
                listing_task_id TEXT NOT NULL,
                listing_version INTEGER NOT NULL,
                sku TEXT NOT NULL,
                platform TEXT NOT NULL,
                external_id TEXT,
                status TEXT NOT NULL,
                actor TEXT NOT NULL,
                last_error TEXT,
                idempotency_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO platform_executions (
                id, listing_task_id, listing_version, sku, platform, external_id,
                status, actor, last_error, idempotency_key, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "legacy",
                "legacy-listing",
                1,
                "SKU-LEGACY",
                "sandbox",
                None,
                "paused",
                "历史操作人",
                None,
                "legacy-key",
                BASE_TIME,
                BASE_TIME,
            ),
        )

    response = await request(build_app(database))
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["inventory_quantity"] is None
    assert item["paused_by_inventory"] is False
    assert item["issues"] == ["unreported_inventory", "manual_paused"]
    with sqlite3.connect(database) as connection:
        columns = {
            str(row[1])
            for row in connection.execute("PRAGMA table_info(platform_executions)").fetchall()
        }
    assert "inventory_quantity" not in columns
    assert "paused_by_inventory" not in columns
