"""库存规则只读批量预演接口的决策、校验、权限与无写入边界测试."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI

from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.store import ExecutionStore
from sellerflow.listing.models import (
    DraftAttribute,
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingFact,
    ProductSource,
)
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app
from sellerflow.rules.models import INVENTORY_RULE_KEY
from sellerflow.rules.store import InventoryRuleStore

SOURCE: dict[str, str] = {
    "sku": "M3-PREVIEW-001",
    "product_name": "库存规则预演测试保温杯",
    "target_marketplace": "amazon_us",
    "source_text": "品牌: ExampleBrand\n材质: 304 stainless steel",
}
PREVIEW_PATH = "/api/v1/inventory-rules/sandbox-low-stock-pause/preview"
PASSWORD = "correct-horse-battery-staple"
_COUNT_QUERIES = {
    "inventory_rule_versions": "SELECT COUNT(*) FROM inventory_rule_versions",
    "inventory_observations": "SELECT COUNT(*) FROM inventory_observations",
    "execution_actions": "SELECT COUNT(*) FROM execution_actions",
    "execution_events": "SELECT COUNT(*) FROM execution_events",
    "platform_executions": "SELECT COUNT(*) FROM platform_executions",
}


class FakeGenerator:
    """返回固定英文草稿, 让预演测试不访问真实模型或网络."""

    @property
    def model_name(self) -> str:
        """返回稳定的模拟模型名称."""
        return "inventory-preview-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """忽略来源差异并返回与测试商品原文一致的结构化草稿."""
        del source
        return GeneratedListingContent(
            facts=[
                ListingFact(field="brand", value="ExampleBrand", evidence="品牌: ExampleBrand"),
                ListingFact(
                    field="material",
                    value="304 stainless steel",
                    evidence="材质: 304 stainless steel",
                ),
            ],
            draft=ListingDraft(
                title=GroundedText(
                    text="ExampleBrand Stainless Steel Bottle",
                    source_fields=["brand"],
                ),
                key_points=[
                    GroundedText(
                        text="Made with 304 stainless steel.",
                        source_fields=["material"],
                    )
                ],
                description=GroundedText(
                    text="A stainless steel bottle.",
                    source_fields=["material"],
                ),
                search_terms=["stainless steel bottle"],
                attributes=[
                    DraftAttribute(
                        name="material",
                        value="304 stainless steel",
                        source_fields=["material"],
                    )
                ],
            ),
        )


def build_app(
    database: Path,
    *,
    auth_enabled: bool = False,
    platform_adapter: SandboxPlatformAdapter | None = None,
) -> FastAPI:
    """构造共享临时数据库的后端, 可显式开启认证或注入 sandbox 适配器."""
    return create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=platform_adapter or SandboxPlatformAdapter(),
        auth_enabled=auth_enabled,
    )


async def request(
    app: FastAPI,
    method: str,
    path: str,
    *,
    json: Any = None,
    content: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """通过内存 ASGI 客户端发送请求, 可覆盖正文或请求头."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(
            method,
            path,
            json=json,
            content=content,
            headers=headers,
        )


async def create_active_execution(
    app: FastAPI,
    *,
    sku: str,
    suffix: str,
) -> str:
    """创建、批准并提交一条 sandbox 执行任务, 返回预演可读取的执行编号."""
    created = await request(
        app,
        "POST",
        "/api/v1/listing-drafts",
        json={**SOURCE, "sku": sku, "product_name": f"预演商品 {suffix}"},
    )
    assert created.status_code == 200
    task_id = str(created.json()["id"])
    approved = await request(
        app,
        "POST",
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "approve", "reviewer_name": "预演测试审核员"},
    )
    assert approved.status_code == 200
    submitted = await request(
        app,
        "POST",
        "/api/v1/executions/listings",
        json={
            "listing_task_id": task_id,
            "platform": "sandbox",
            "idempotency_key": f"preview-submit-{suffix}",
            "actor": "预演测试运营",
        },
    )
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "active"
    return str(submitted.json()["id"])


def preview_payload(
    skus: list[str],
    *,
    enabled: bool = True,
    threshold: int = 5,
    quantity: int = 0,
) -> dict[str, Any]:
    """构造预演请求, 默认值适合快速验证单个候选规则."""
    return {
        "enabled": enabled,
        "threshold": threshold,
        "items": [{"sku": sku, "quantity": quantity} for sku in skus],
    }


def table_counts(database: Path) -> dict[str, int]:
    """读取预演前后的五张相关业务表行数, 证明入口没有任何持久化副作用."""
    connection = sqlite3.connect(database)
    try:
        return {
            table: int(connection.execute(query).fetchone()[0])
            for table, query in _COUNT_QUERIES.items()
        }
    finally:
        connection.close()


async def login_client(app: FastAPI, username: str) -> tuple[httpx.AsyncClient, str]:
    """登录并返回携带 Cookie 的客户端与写请求所需 CSRF 令牌."""
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": PASSWORD},
    )
    assert response.status_code == 200
    return client, str(response.json()["csrf_token"])


async def test_preview_simulates_decisions_in_order_without_any_write(
    tmp_path: Path,
) -> None:
    """预演按输入顺序给出暂停、恢复、保持结论, 且数据库与平台效果均不变."""
    database = tmp_path / "preview-decisions.db"
    platform = SandboxPlatformAdapter()
    app = build_app(database, platform_adapter=platform)

    rule_paused_id = await create_active_execution(
        app,
        sku="PREVIEW-RULE-PAUSED",
        suffix="rule-paused",
    )
    active_low_id = await create_active_execution(
        app,
        sku="PREVIEW-ACTIVE-LOW",
        suffix="active-low",
    )
    active_high_id = await create_active_execution(
        app,
        sku="PREVIEW-ACTIVE-HIGH",
        suffix="active-high",
    )
    manual_paused_id = await create_active_execution(
        app,
        sku="PREVIEW-MANUAL-PAUSED",
        suffix="manual-paused",
    )

    depleted = await request(
        app,
        "POST",
        f"/api/v1/executions/{rule_paused_id}/inventory",
        json={"idempotency_key": "preview-rule-deplete", "actor": "库存运营", "quantity": 0},
    )
    assert depleted.status_code == 200
    assert depleted.json()["status"] == "paused"
    assert depleted.json()["paused_by_inventory"] is True

    manually_paused = await request(
        app,
        "POST",
        f"/api/v1/executions/{manual_paused_id}/pause",
        json={"idempotency_key": "preview-manual-pause", "actor": "库存运营"},
    )
    assert manually_paused.status_code == 200
    assert manually_paused.json()["status"] == "paused"
    assert manually_paused.json()["paused_by_inventory"] is False

    rule_store = InventoryRuleStore(database)
    rule_store.ensure_schema()
    rule_before = rule_store.get_current()
    counts_before = table_counts(database)
    effects_before = platform.effect_count

    response = await request(
        app,
        "POST",
        PREVIEW_PATH,
        json={
            "enabled": True,
            "threshold": 5,
            "items": [
                {"sku": "PREVIEW-RULE-PAUSED", "quantity": 10},
                {"sku": "PREVIEW-ACTIVE-LOW", "quantity": 5},
                {"sku": "PREVIEW-ACTIVE-HIGH", "quantity": 6},
                {"sku": "PREVIEW-MANUAL-PAUSED", "quantity": 10},
            ],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["rule_key"] == INVENTORY_RULE_KEY
    assert body["enabled"] is True
    assert body["threshold"] == 5
    assert body["read_only"] is True
    assert body["summary"] == {
        "total": 4,
        "would_pause": 1,
        "would_resume": 1,
        "unchanged": 2,
        "skipped": 0,
    }
    assert [item["sku"] for item in body["results"]] == [
        "PREVIEW-RULE-PAUSED",
        "PREVIEW-ACTIVE-LOW",
        "PREVIEW-ACTIVE-HIGH",
        "PREVIEW-MANUAL-PAUSED",
    ]
    assert [item["decision"] for item in body["results"]] == [
        "would_resume",
        "would_pause",
        "unchanged",
        "unchanged",
    ]
    assert [item["projected_status"] for item in body["results"]] == [
        "active",
        "paused",
        "active",
        "paused",
    ]
    assert [item["execution_status"] for item in body["results"]] == [
        "paused",
        "active",
        "active",
        "paused",
    ]
    assert [item["execution_id"] for item in body["results"]] == [
        rule_paused_id,
        active_low_id,
        active_high_id,
        manual_paused_id,
    ]
    assert all(len(item["execution_ids"]) == 1 for item in body["results"])
    assert "由库存规则暂停" in body["results"][0]["message"]
    assert "自动暂停" in body["results"][1]["message"]
    assert "人工暂停" in body["results"][3]["message"]

    assert table_counts(database) == counts_before
    assert platform.effect_count == effects_before
    assert rule_store.get_current() == rule_before


async def test_preview_honors_disabled_candidate_and_skips_ambiguous_inputs(
    tmp_path: Path,
) -> None:
    """候选停用不产生动作, 重复、未知、多任务和非目标状态均明确跳过."""
    database = tmp_path / "preview-skips.db"
    app = build_app(database)
    disabled_id = await create_active_execution(
        app,
        sku="PREVIEW-DISABLED-CANDIDATE",
        suffix="disabled-candidate",
    )
    ambiguous_one = await create_active_execution(
        app,
        sku="PREVIEW-AMBIGUOUS",
        suffix="ambiguous-one",
    )
    ambiguous_two = await create_active_execution(
        app,
        sku="PREVIEW-AMBIGUOUS",
        suffix="ambiguous-two",
    )
    failed_id = await create_active_execution(
        app,
        sku="PREVIEW-FAILED",
        suffix="failed",
    )

    connection = sqlite3.connect(database)
    try:
        connection.execute(
            "UPDATE platform_executions SET status = 'failed' WHERE id = ?",
            (failed_id,),
        )
        connection.commit()
    finally:
        connection.close()

    disabled_response = await request(
        app,
        "POST",
        PREVIEW_PATH,
        json=preview_payload(
            ["PREVIEW-DISABLED-CANDIDATE"],
            enabled=False,
            threshold=5,
            quantity=1,
        ),
    )
    assert disabled_response.status_code == 200
    disabled_result = disabled_response.json()["results"][0]
    assert disabled_result["decision"] == "unchanged"
    assert disabled_result["execution_id"] == disabled_id
    assert disabled_result["execution_status"] == "active"
    assert disabled_result["projected_status"] == "active"
    assert "候选规则已停用" in disabled_result["message"]

    response = await request(
        app,
        "POST",
        PREVIEW_PATH,
        json={
            "enabled": True,
            "threshold": 3,
            "items": [
                {"sku": "PREVIEW-UNKNOWN", "quantity": 1},
                {"sku": "PREVIEW-DUPLICATE", "quantity": 2},
                {"sku": "PREVIEW-DUPLICATE", "quantity": 3},
                {"sku": "PREVIEW-AMBIGUOUS", "quantity": 0},
                {"sku": "PREVIEW-FAILED", "quantity": 0},
                {"sku": "PREVIEW-DISABLED-CANDIDATE", "quantity": 1},
            ],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["summary"] == {
        "total": 6,
        "would_pause": 1,
        "would_resume": 0,
        "unchanged": 0,
        "skipped": 5,
    }
    results = body["results"]
    assert [item["sku"] for item in results] == [
        "PREVIEW-UNKNOWN",
        "PREVIEW-DUPLICATE",
        "PREVIEW-DUPLICATE",
        "PREVIEW-AMBIGUOUS",
        "PREVIEW-FAILED",
        "PREVIEW-DISABLED-CANDIDATE",
    ]
    assert results[0]["decision"] == "skipped"
    assert results[0]["execution_id"] is None
    assert "没有找到" in results[0]["message"]
    assert results[1]["decision"] == "skipped"
    assert results[2]["decision"] == "skipped"
    assert "重复出现" in results[1]["message"]
    assert results[3]["decision"] == "skipped"
    assert results[3]["execution_id"] is None
    assert set(results[3]["execution_ids"]) == {ambiguous_one, ambiguous_two}
    assert "归属不唯一" in results[3]["message"]
    assert results[4]["decision"] == "skipped"
    assert results[4]["execution_id"] == failed_id
    assert results[4]["execution_status"] == "failed"
    assert results[4]["projected_status"] == "failed"
    assert "仅 active 或 paused" in results[4]["message"]
    assert results[5]["decision"] == "would_pause"
    assert results[5]["projected_status"] == "paused"


async def test_preview_accepts_500_items_as_the_exact_upper_bound(tmp_path: Path) -> None:
    """500 条不同 SKU 可一次预演, 输入顺序和汇总计数保持稳定."""
    database = tmp_path / "preview-limit.db"
    ExecutionStore(database).ensure_schema()
    app = build_app(database)
    skus = [f"PREVIEW-LIMIT-{index:04d}" for index in range(500)]

    response = await request(
        app,
        "POST",
        PREVIEW_PATH,
        json=preview_payload(skus, quantity=1),
    )

    assert response.status_code == 200
    body = response.json()
    assert len(body["results"]) == 500
    assert [item["sku"] for item in body["results"]] == skus
    assert body["summary"] == {
        "total": 500,
        "would_pause": 0,
        "would_resume": 0,
        "unchanged": 0,
        "skipped": 500,
    }


async def test_preview_rejects_invalid_bounds_characters_and_sensitive_extra_fields(
    tmp_path: Path,
) -> None:
    """非法范围、控制字符和未知字段返回安全 422, 敏感值不进入错误响应."""
    app = build_app(tmp_path / "preview-invalid.db")
    over_limit = [{"sku": f"PREVIEW-OVER-{index:04d}", "quantity": 1} for index in range(501)]
    secret_value = "postgresql://preview:SUPER_SECRET@127.0.0.1/sellerflow"
    secret_field = "DEEPSEEK_API_KEY_SUPER_SECRET_FIELD"
    invalid_payloads: list[dict[str, Any]] = [
        {"enabled": True, "threshold": 0, "items": []},
        {"enabled": True, "threshold": 0, "items": over_limit},
        {"enabled": True, "threshold": -1, "items": [{"sku": "SKU", "quantity": 0}]},
        {
            "enabled": True,
            "threshold": 1_000_001,
            "items": [{"sku": "SKU", "quantity": 0}],
        },
        {"enabled": True, "threshold": 0, "items": [{"sku": "SKU", "quantity": -1}]},
        {
            "enabled": True,
            "threshold": 0,
            "items": [{"sku": "SKU", "quantity": 10_000_001}],
        },
        {"enabled": True, "threshold": 0, "items": [{"sku": "   ", "quantity": 0}]},
        {"enabled": True, "threshold": 0, "items": [{"sku": "S" * 101, "quantity": 0}]},
        {"enabled": True, "threshold": 0, "items": [{"sku": "\nSKU", "quantity": 0}]},
        {"enabled": True, "threshold": 0, "items": [{"sku": "SKU\n", "quantity": 0}]},
        {"enabled": True, "threshold": 0, "items": [{"sku": "\tSKU", "quantity": 0}]},
        {"enabled": True, "threshold": 0, "items": [{"sku": "SKU\x00X", "quantity": 0}]},
        {"enabled": True, "threshold": 0, "items": [{"sku": "SKU\x7fX", "quantity": 0}]},
        {"enabled": True, "threshold": 0, "items": "not-a-list"},
        {"enabled": True, "threshold": 0},
        {"threshold": 0, "items": [{"sku": "SKU", "quantity": 0}]},
        {
            "enabled": True,
            "threshold": 0,
            "items": [{"sku": "SKU", "quantity": 0}],
            secret_field: secret_value,
        },
        {
            "enabled": True,
            "threshold": 0,
            "items": [{"sku": "SKU", "quantity": 0, secret_field: secret_value}],
        },
    ]

    for payload in invalid_payloads:
        response = await request(app, "POST", PREVIEW_PATH, json=payload)
        assert response.status_code == 422, payload
        assert secret_value not in response.text
        assert secret_field not in response.text

    extra_response = await request(
        app,
        "POST",
        PREVIEW_PATH,
        json={**preview_payload(["SKU"]), secret_field: secret_value},
    )
    assert any(item["msg"] == "请求包含未允许的字段" for item in extra_response.json()["detail"])

    malformed_secret = "Authorization: Bearer MALFORMED_PREVIEW_SECRET"
    malformed = await request(
        app,
        "POST",
        PREVIEW_PATH,
        content=(
            '{"enabled": true, "threshold": 0, "items": [{"sku": "SKU", '
            f'"quantity": 0}}], "secret": "{malformed_secret}"'
        ),
    )
    assert malformed.status_code == 422
    assert malformed_secret not in malformed.text
    assert "MALFORMED_PREVIEW_SECRET" not in malformed.text


async def test_preview_requires_admin_session_and_csrf(tmp_path: Path) -> None:
    """匿名、缺 CSRF 和非管理员均被拒绝, 有效管理员会话可执行只读预演."""
    database = tmp_path / "preview-auth.db"
    app = build_app(database, auth_enabled=True)
    auth = AuthStore(database)
    auth.create_user("preview_admin", "预演管理员", PASSWORD, Role.ADMIN)
    auth.create_user("preview_operator", "预演运营", PASSWORD, Role.OPERATOR)
    payload = preview_payload(["PREVIEW-AUTH-UNKNOWN"])

    anonymous = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )
    admin, admin_csrf = await login_client(app, "preview_admin")
    operator, operator_csrf = await login_client(app, "preview_operator")
    try:
        unauthorized = await anonymous.post(PREVIEW_PATH, json=payload)
        missing_csrf = await admin.post(PREVIEW_PATH, json=payload)
        forbidden = await operator.post(
            PREVIEW_PATH,
            json=payload,
            headers={"X-CSRF-Token": operator_csrf},
        )
        allowed = await admin.post(
            PREVIEW_PATH,
            json=payload,
            headers={"X-CSRF-Token": admin_csrf},
        )
    finally:
        await anonymous.aclose()
        await admin.aclose()
        await operator.aclose()

    assert unauthorized.status_code == 401
    assert missing_csrf.status_code == 403
    assert missing_csrf.json()["detail"] == "CSRF 校验失败, 请刷新会话后重试"
    assert forbidden.status_code == 403
    assert allowed.status_code == 200
    assert allowed.json()["read_only"] is True


async def test_preview_handles_database_without_execution_table_without_creating_it(
    tmp_path: Path,
) -> None:
    """尚未初始化执行表的新库按无任务处理, 只读预演不得创建业务表."""
    database = tmp_path / "preview-no-table.db"
    app = build_app(database)

    response = await request(
        app,
        "POST",
        PREVIEW_PATH,
        json=preview_payload(["PREVIEW-NO-TABLE"]),
    )

    assert response.status_code == 200
    assert response.json()["results"][0]["decision"] == "skipped"
    assert response.json()["summary"]["skipped"] == 1
    connection = sqlite3.connect(database)
    try:
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            ("platform_executions",),
        ).fetchone()
    finally:
        connection.close()
    assert table is None


async def test_preview_reads_legacy_table_without_adding_or_inferring_rule_pause_column(
    tmp_path: Path,
) -> None:
    """旧 SQLite 执行表缺少暂停来源列时按人工暂停处理, 且预演不执行补列迁移."""
    database = tmp_path / "preview-legacy.db"
    connection = sqlite3.connect(database)
    try:
        connection.execute(
            """
            CREATE TABLE platform_executions (
                id TEXT PRIMARY KEY,
                sku TEXT NOT NULL,
                status TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO platform_executions (id, sku, status, updated_at) VALUES (?, ?, ?, ?)",
            ("legacy-paused", "PREVIEW-LEGACY", "paused", "2026-12-31T00:00:00+00:00"),
        )
        connection.commit()
    finally:
        connection.close()
    app = build_app(database)

    response = await request(
        app,
        "POST",
        PREVIEW_PATH,
        json=preview_payload(["PREVIEW-LEGACY"], threshold=5, quantity=10),
    )

    assert response.status_code == 200
    result = response.json()["results"][0]
    assert result["decision"] == "unchanged"
    assert result["execution_id"] == "legacy-paused"
    assert result["execution_status"] == "paused"
    assert result["projected_status"] == "paused"
    assert "人工暂停" in result["message"]

    connection = sqlite3.connect(database)
    try:
        columns = {
            str(row[1])
            for row in connection.execute("PRAGMA table_info(platform_executions)").fetchall()
        }
        table_names = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        row_count = int(
            connection.execute("SELECT COUNT(*) FROM platform_executions").fetchone()[0]
        )
    finally:
        connection.close()
    assert "paused_by_inventory" not in columns
    assert row_count == 1
    assert "inventory_rule_versions" not in table_names
    assert "inventory_observations" not in table_names
    assert "execution_actions" not in table_names
    assert "execution_events" not in table_names
