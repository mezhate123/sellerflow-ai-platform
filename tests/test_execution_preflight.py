"""平台发布前确定性预检接口的结论、校验、权限、脱敏与只读边界测试."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from sellerflow.auth.models import Role
from sellerflow.auth.store import AuthStore
from sellerflow.execution.models import (
    ApprovedListingPayload,
    ExecutionPreflightIssueCode,
    ExecutionPreflightRequest,
    PlatformObservation,
    PlatformReceipt,
)
from sellerflow.execution.sandbox import PlatformAdapter, SandboxPlatformAdapter
from sellerflow.execution.service import PlatformExecutionService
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

PREFLIGHT_PATH = "/api/v1/executions/preflight"
PASSWORD = "correct-horse-battery-staple"
PRODUCT_NAME_SENTINEL = "SECRET_PRODUCT_NAME_DO_NOT_LEAK"
SOURCE_TEXT_SENTINEL = "SECRET_SOURCE_TEXT_DO_NOT_LEAK"
DRAFT_COPY_SENTINEL = "SECRET_DRAFT_COPY_DO_NOT_LEAK"
EXTRA_FIELD_NAME = "DATABASE_URL_SECRET_FIELD_DO_NOT_LEAK"
EXTRA_FIELD_VALUE = "postgresql://preflight:DB_PASSWORD_DO_NOT_LEAK@127.0.0.1/sellerflow"
AUTH_HEADER_SENTINEL = "Bearer AUTH_HEADER_SECRET_DO_NOT_LEAK"
COOKIE_SENTINEL = "session=COOKIE_SECRET_DO_NOT_LEAK"
BAD_TASK_ID_SENTINEL = "SECRET_TASK_ID_DO_NOT_LEAK!"

SOURCE: dict[str, Any] = {
    "sku": "BTL-PREFLIGHT-001",
    "product_name": PRODUCT_NAME_SENTINEL,
    "target_marketplace": "amazon_us",
    "source_text": ("品牌: ExampleBrand\n材质: 304 stainless steel\n" + SOURCE_TEXT_SENTINEL),
}


def make_content() -> GeneratedListingContent:
    """构造可通过审核的最小英文草稿, 不访问真实模型服务."""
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


class FakeGenerator:
    """返回固定可核验草稿的模拟模型, 让预检测试不依赖外部网络."""

    @property
    def model_name(self) -> str:
        """返回稳定的模拟模型名称."""
        return "preflight-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """忽略输入并返回可审核通过的标准草稿."""
        del source
        return make_content()


class SpyAdapter(SandboxPlatformAdapter):
    """记录四种适配器调用次数, 用于证明预检不触发任何平台操作."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: dict[str, int] = {
            "submit_listing": 0,
            "pause_listing": 0,
            "resume_listing": 0,
            "get_listing_state": 0,
        }

    async def submit_listing(
        self,
        *,
        operation_key: str,
        draft: ApprovedListingPayload,
    ) -> PlatformReceipt:
        """记录提交调用后转交沙箱实现."""
        self.calls["submit_listing"] += 1
        return await super().submit_listing(operation_key=operation_key, draft=draft)

    async def pause_listing(self, external_id: str) -> PlatformReceipt:
        """记录暂停调用后转交沙箱实现."""
        self.calls["pause_listing"] += 1
        return await super().pause_listing(external_id)

    async def resume_listing(self, external_id: str) -> PlatformReceipt:
        """记录恢复调用后转交沙箱实现."""
        self.calls["resume_listing"] += 1
        return await super().resume_listing(external_id)

    async def get_listing_state(
        self,
        *,
        operation_key: str,
        external_id: str | None,
    ) -> PlatformObservation:
        """记录状态读回调用后转交沙箱实现."""
        self.calls["get_listing_state"] += 1
        return await super().get_listing_state(
            operation_key=operation_key,
            external_id=external_id,
        )


def build_app(
    database: Path,
    *,
    adapter: PlatformAdapter | None = None,
    shopify_adapter: PlatformAdapter | None = None,
    auth_enabled: bool = False,
) -> FastAPI:
    """构造共享临时数据库的测试应用, 可显式注入适配器并切换认证开关."""
    return create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=adapter or SandboxPlatformAdapter(),
        shopify_adapter=shopify_adapter,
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


async def preflight(
    app: FastAPI,
    listing_task_ids: list[str],
    *,
    platform: str = "sandbox",
) -> httpx.Response:
    """向预检接口发送指定平台与任务编号列表并返回原始响应."""
    return await request(
        app,
        "POST",
        PREFLIGHT_PATH,
        json={"platform": platform, "listing_task_ids": listing_task_ids},
    )


async def approved_task(app: FastAPI) -> str:
    """创建并人工批准一条上架任务, 返回任务编号."""
    created = await request(app, "POST", "/api/v1/listing-drafts", json=SOURCE)
    assert created.status_code == 200
    task_id = str(created.json()["id"])
    approved = await request(
        app,
        "POST",
        f"/api/v1/listing-drafts/{task_id}/review",
        json={"action": "approve", "reviewer_name": "审核主管"},
    )
    assert approved.status_code == 200
    return task_id


def execute_sql(database: Path, statement: str, parameters: tuple[object, ...] = ()) -> None:
    """在测试准备阶段直接执行一条写 SQL, 用于构造损坏或历史状态."""
    connection = sqlite3.connect(database)
    try:
        connection.execute(statement, parameters)
        connection.commit()
    finally:
        connection.close()


def insert_execution(
    database: Path,
    *,
    task_id: str,
    status: str,
    suffix: str,
    platform: str = "sandbox",
) -> str:
    """直接写入一条执行记录, 用于验证预检对各状态与平台的判定."""
    execution_id = f"exec-{suffix}"
    connection = sqlite3.connect(database)
    try:
        connection.execute(
            """
            INSERT INTO platform_executions (
                id, listing_task_id, listing_version, sku, platform, external_id,
                status, actor, idempotency_key, created_at, updated_at
            ) VALUES (?, ?, 1, ?, ?, NULL, ?, '测试运营', ?, ?, ?)
            """,
            (
                execution_id,
                task_id,
                str(SOURCE["sku"]),
                platform,
                status,
                f"idem-{suffix}",
                "2026-12-31T00:00:00+00:00",
                "2026-12-31T00:00:00+00:00",
            ),
        )
        connection.commit()
    finally:
        connection.close()
    return execution_id


def database_snapshot(database: Path) -> tuple[dict[str, int], int]:
    """读取全部业务表行数与 schema_version, 用于证明预检没有写入或迁移."""
    connection = sqlite3.connect(database)
    try:
        tables = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        counts: dict[str, int] = {}
        for table in tables:
            # 表名来自测试库自身的 sqlite_master, 仍用双引号包裹以限定标识符边界.
            count_row = connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()  # noqa: S608
            assert count_row is not None
            counts[table] = int(count_row[0])
        schema_row = connection.execute("PRAGMA schema_version").fetchone()
        assert schema_row is not None
        return counts, int(schema_row[0])
    finally:
        connection.close()


def database_tables(database: Path) -> set[str]:
    """返回数据库中除 SQLite 内部表以外的全部表名."""
    connection = sqlite3.connect(database)
    try:
        return {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
    finally:
        connection.close()


def table_columns(database: Path, table: str) -> set[str]:
    """读取指定表的列名集合, 用于确认预检没有补列迁移."""
    connection = sqlite3.connect(database)
    try:
        return {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}
    finally:
        connection.close()


def direct_service(database: Path) -> PlatformExecutionService:
    """直接装配执行服务, 避免 create_app 的认证初始化提前创建数据库文件."""
    return PlatformExecutionService(
        ReviewTaskStore(database),
        ExecutionStore(database),
        SandboxPlatformAdapter(),
    )


def assert_zero_adapter_calls(adapter: SpyAdapter) -> None:
    """断言适配器四个方法均未被预检触发."""
    assert adapter.calls == {
        "submit_listing": 0,
        "pause_listing": 0,
        "resume_listing": 0,
        "get_listing_state": 0,
    }


async def login_client(app: FastAPI, username: str) -> tuple[httpx.AsyncClient, str]:
    """登录并返回携带会话 Cookie 的客户端与写请求所需 CSRF 令牌."""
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


async def test_preflight_submittable_single_task_returns_exact_contract(tmp_path: Path) -> None:
    """单个当前已批准任务返回精确可提交结构, 且平台适配器零调用."""
    database = tmp_path / "preflight-single.db"
    spy = SpyAdapter()
    app = build_app(database, adapter=spy)
    task_id = await approved_task(app)

    response = await preflight(app, [task_id])

    assert response.status_code == 200
    assert response.json() == {
        "platform": "sandbox",
        "submittable": True,
        "items": [
            {
                "listing_task_id": task_id,
                "submittable": True,
                "issues": [],
            }
        ],
    }
    assert_zero_adapter_calls(spy)


async def test_preflight_reports_missing_unapproved_and_stale_versions_in_order(
    tmp_path: Path,
) -> None:
    """缺失、未批准与批准版本失效按请求顺序给出固定代码和中文原因."""
    database = tmp_path / "preflight-order.db"
    app = build_app(database)
    approved_id = await approved_task(app)
    created = await request(app, "POST", "/api/v1/listing-drafts", json=SOURCE)
    assert created.status_code == 200
    unapproved_id = str(created.json()["id"])
    stale_id = await approved_task(app)
    execute_sql(
        database,
        "UPDATE listing_tasks SET current_version = current_version + 1 WHERE id = ?",
        (stale_id,),
    )
    missing_id = "missing-task-id"

    response = await preflight(
        app,
        [missing_id, stale_id, unapproved_id, approved_id],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["platform"] == "sandbox"
    assert body["submittable"] is False
    assert [item["listing_task_id"] for item in body["items"]] == [
        missing_id,
        stale_id,
        unapproved_id,
        approved_id,
    ]
    assert body["items"][0]["issues"] == [
        {"code": "listing_task_not_found", "message": "审核任务不存在"}
    ]
    assert body["items"][1]["issues"] == [
        {
            "code": "approved_version_not_current",
            "message": "已批准版本不是当前版本",
        }
    ]
    assert body["items"][2]["issues"] == [
        {"code": "listing_task_not_approved", "message": "审核任务尚未批准"}
    ]
    assert body["items"][3] == {
        "listing_task_id": approved_id,
        "submittable": True,
        "issues": [],
    }
    assert [item["submittable"] for item in body["items"]] == [False, False, False, True]


async def test_preflight_treats_approved_without_version_as_not_approved(
    tmp_path: Path,
) -> None:
    """状态为已批准但缺少批准版本号时按尚未批准阻断."""
    database = tmp_path / "preflight-no-version.db"
    app = build_app(database)
    task_id = await approved_task(app)
    execute_sql(
        database,
        "UPDATE listing_tasks SET approved_version = NULL WHERE id = ?",
        (task_id,),
    )

    response = await preflight(app, [task_id])

    assert response.status_code == 200
    assert response.json()["items"][0]["issues"] == [
        {"code": "listing_task_not_approved", "message": "审核任务尚未批准"}
    ]


@pytest.mark.parametrize(
    ("case", "expected_codes"),
    [
        ("missing_version_row", {"approved_payload_invalid"}),
        ("corrupt_json", {"approved_payload_invalid"}),
        ("invalid_structure", {"approved_payload_invalid"}),
        ("overlong_sku", {"approved_payload_invalid"}),
        ("overlong_draft_text", {"approved_payload_invalid"}),
    ],
)
async def test_preflight_flags_approved_payload_that_cannot_build_whitelist(
    tmp_path: Path,
    case: str,
    expected_codes: set[str],
) -> None:
    """批准版本缺失、JSON 损坏、结构非法或字段超长都统一阻断且不回显内容."""
    database = tmp_path / f"preflight-payload-{case}.db"
    app = build_app(database)
    task_id = await approved_task(app)
    if case == "missing_version_row":
        execute_sql(
            database,
            "UPDATE listing_tasks SET current_version = 99, approved_version = 99 WHERE id = ?",
            (task_id,),
        )
    elif case == "corrupt_json":
        execute_sql(
            database,
            "UPDATE listing_task_versions SET draft_json = ? WHERE task_id = ? AND version = 1",
            ("{broken-json-" + DRAFT_COPY_SENTINEL, task_id),
        )
    elif case == "invalid_structure":
        execute_sql(
            database,
            "UPDATE listing_task_versions SET draft_json = ? WHERE task_id = ? AND version = 1",
            ('{"title": "' + DRAFT_COPY_SENTINEL + '"}', task_id),
        )
    elif case == "overlong_sku":
        execute_sql(
            database,
            "UPDATE listing_tasks SET sku = ? WHERE id = ?",
            ("S" * 101, task_id),
        )
    else:
        # 先绕过模型校验拼出超长文案 JSON, 模拟持久化数据在模型约束收紧后不再合法.
        draft_payload = make_content().draft.model_dump(mode="json")
        draft_payload["description"]["text"] = "x" * 4_001
        execute_sql(
            database,
            "UPDATE listing_task_versions SET draft_json = ? WHERE task_id = ? AND version = 1",
            (json.dumps(draft_payload, ensure_ascii=False), task_id),
        )

    response = await preflight(app, [task_id])

    assert response.status_code == 200
    body = response.json()
    assert body["submittable"] is False
    assert body["items"][0]["submittable"] is False
    assert {issue["code"] for issue in body["items"][0]["issues"]} == expected_codes
    assert body["items"][0]["issues"] == [
        {
            "code": "approved_payload_invalid",
            "message": "定稿无法构造可提交的平台白名单载荷",
        }
    ]
    assert DRAFT_COPY_SENTINEL not in response.text
    assert "broken-json" not in response.text
    assert "x" * 20 not in response.text


@pytest.mark.parametrize(
    "status",
    ["submitting", "active", "pausing", "paused", "resuming", "reconciling"],
)
async def test_preflight_blocks_all_effective_execution_statuses(
    tmp_path: Path,
    status: str,
) -> None:
    """除明确失败外的所有执行状态都视为有效执行并阻断重复提交."""
    database = tmp_path / f"preflight-effective-{status}.db"
    app = build_app(database)
    task_id = await approved_task(app)
    ExecutionStore(database).ensure_schema()
    insert_execution(database, task_id=task_id, status=status, suffix=status)

    response = await preflight(app, [task_id])

    assert response.status_code == 200
    assert response.json()["submittable"] is False
    assert response.json()["items"][0]["issues"] == [
        {
            "code": "effective_execution_exists",
            "message": "该草稿已有有效执行任务",
        }
    ]


async def test_preflight_allows_failed_execution_and_blocks_other_platform_execution(
    tmp_path: Path,
) -> None:
    """明确失败不阻断重试, 其他平台的有效执行仍会阻断当前平台提交."""
    database = tmp_path / "preflight-failed-cross.db"
    app = build_app(database)
    failed_task_id = await approved_task(app)
    cross_platform_task_id = await approved_task(app)
    ExecutionStore(database).ensure_schema()
    insert_execution(
        database,
        task_id=failed_task_id,
        status="failed",
        suffix="failed",
    )
    insert_execution(
        database,
        task_id=cross_platform_task_id,
        status="active",
        suffix="shopify-active",
        platform="shopify",
    )

    response = await preflight(app, [failed_task_id, cross_platform_task_id], platform="sandbox")

    assert response.status_code == 200
    body = response.json()
    assert body["items"][0]["submittable"] is True
    assert body["items"][0]["issues"] == []
    assert body["items"][1]["issues"] == [
        {
            "code": "effective_execution_exists",
            "message": "该草稿已有有效执行任务",
        }
    ]


async def test_preflight_shopify_unavailable_without_adapter_and_available_when_injected(
    tmp_path: Path,
) -> None:
    """Shopify 未注入适配器时阻断, 显式注入后可用且适配器方法仍零调用."""
    unconfigured_database = tmp_path / "preflight-shopify-missing.db"
    unconfigured_app = build_app(unconfigured_database)
    task_id = await approved_task(unconfigured_app)

    unavailable = await preflight(unconfigured_app, [task_id], platform="shopify")

    assert unavailable.status_code == 200
    assert unavailable.json()["platform"] == "shopify"
    assert unavailable.json()["submittable"] is False
    assert unavailable.json()["items"][0]["issues"] == [
        {
            "code": "platform_unavailable",
            "message": "目标平台未装配可用适配器",
        }
    ]

    configured_database = tmp_path / "preflight-shopify-ready.db"
    spy = SpyAdapter()
    configured_app = build_app(
        configured_database,
        adapter=spy,
        shopify_adapter=spy,
    )
    ready_task_id = await approved_task(configured_app)

    ready = await preflight(configured_app, [ready_task_id], platform="shopify")

    assert ready.status_code == 200
    assert ready.json()["submittable"] is True
    assert ready.json()["items"][0]["issues"] == []
    assert_zero_adapter_calls(spy)


async def test_preflight_accepts_single_and_fifty_items_in_request_order(tmp_path: Path) -> None:
    """预检接受 1 项与上限 50 项, 并严格保持请求顺序."""
    database = tmp_path / "preflight-limit.db"
    app = build_app(database)
    task_ids = [await approved_task(app) for _ in range(50)]

    single = await preflight(app, [task_ids[0]])
    assert single.status_code == 200
    assert [item["listing_task_id"] for item in single.json()["items"]] == [task_ids[0]]
    assert single.json()["submittable"] is True

    ordered = list(reversed(task_ids))
    response = await preflight(app, ordered)

    assert response.status_code == 200
    body = response.json()
    assert body["submittable"] is True
    assert len(body["items"]) == 50
    assert [item["listing_task_id"] for item in body["items"]] == ordered
    assert all(item["submittable"] is True for item in body["items"])
    assert all(item["issues"] == [] for item in body["items"])


async def test_preflight_rejects_invalid_parameters_with_sanitized_422(tmp_path: Path) -> None:
    """非法边界、重复或空编号、非法平台与未知字段均返回不泄露输入的 422."""
    app = build_app(tmp_path / "preflight-invalid.db")
    over_limit = [f"OVER-{index:03d}" for index in range(51)]
    invalid_payloads: list[dict[str, Any]] = [
        {"listing_task_ids": []},
        {"listing_task_ids": over_limit},
        {},
        {"listing_task_ids": "not-a-list"},
        {"listing_task_ids": [123]},
        {"listing_task_ids": ["   "]},
        {"listing_task_ids": ["DUP-1", "DUP-1"]},
        {"listing_task_ids": ["DUP-2", " DUP-2 "]},
        {"listing_task_ids": ["BAD/ID"]},
        {"listing_task_ids": ["A\nB"]},
        {"listing_task_ids": ["A" * 101]},
        {"listing_task_ids": [BAD_TASK_ID_SENTINEL]},
        {"listing_task_ids": [{"secret": EXTRA_FIELD_VALUE}]},
        {"listing_task_ids": ["OK"], "platform": "amazon"},
        {"listing_task_ids": ["OK"], EXTRA_FIELD_NAME: EXTRA_FIELD_VALUE},
    ]
    headers = {
        "Authorization": AUTH_HEADER_SENTINEL,
        "Cookie": COOKIE_SENTINEL,
    }

    for payload in invalid_payloads:
        response = await request(
            app,
            "POST",
            PREFLIGHT_PATH,
            json=payload,
            headers=headers,
        )
        assert response.status_code == 422, payload
        assert EXTRA_FIELD_NAME not in response.text
        assert EXTRA_FIELD_VALUE not in response.text
        assert AUTH_HEADER_SENTINEL not in response.text
        assert COOKIE_SENTINEL not in response.text
        assert BAD_TASK_ID_SENTINEL not in response.text
        assert "not-a-list" not in response.text

    extra_response = await request(
        app,
        "POST",
        PREFLIGHT_PATH,
        json={"listing_task_ids": ["OK"], EXTRA_FIELD_NAME: EXTRA_FIELD_VALUE},
    )
    assert extra_response.status_code == 422
    assert any(item["msg"] == "请求包含未允许的字段" for item in extra_response.json()["detail"])

    duplicate_response = await request(
        app,
        "POST",
        PREFLIGHT_PATH,
        json={"listing_task_ids": ["DUP-3", " DUP-3 "]},
    )
    assert duplicate_response.status_code == 422
    assert any(
        item["msg"] == "审核任务编号不能重复" for item in duplicate_response.json()["detail"]
    )

    blank_response = await request(
        app,
        "POST",
        PREFLIGHT_PATH,
        json={"listing_task_ids": ["   "]},
    )
    assert blank_response.status_code == 422
    assert any(
        item["msg"] == "审核任务编号只能包含 1 至 100 位字母、数字及 ._:-"
        for item in blank_response.json()["detail"]
    )

    malformed_secret = "Authorization: Bearer MALFORMED_JSON_SECRET_DO_NOT_LEAK"
    malformed = await request(
        app,
        "POST",
        PREFLIGHT_PATH,
        content=(
            f'{{"platform": "sandbox", "listing_task_ids": ["OK"], "secret": "{malformed_secret}"'
        ),
        headers={"content-type": "application/json"},
    )
    assert malformed.status_code == 422
    assert malformed_secret not in malformed.text
    assert "MALFORMED_JSON_SECRET_DO_NOT_LEAK" not in malformed.text
    assert any(item["msg"] == "请求正文不是合法 JSON" for item in malformed.json()["detail"])


async def test_preflight_requires_session_csrf_and_execution_write_permission(
    tmp_path: Path,
) -> None:
    """匿名 401、缺 CSRF 403、评审与审计 403, 运营与管理员可读取预检结论."""
    database = tmp_path / "preflight-auth.db"
    app = build_app(database, auth_enabled=True)
    auth = AuthStore(database)
    auth.create_user("pf_reviewer", "预检评审", PASSWORD, Role.REVIEWER)
    auth.create_user("pf_auditor", "预检审计", PASSWORD, Role.AUDITOR)
    auth.create_user("pf_operator", "预检运营", PASSWORD, Role.OPERATOR)
    auth.create_user("pf_admin", "预检管理员", PASSWORD, Role.ADMIN)
    payload = {"platform": "sandbox", "listing_task_ids": ["AUTH-UNKNOWN"]}

    unauthorized = await request(app, "POST", PREFLIGHT_PATH, json=payload)
    assert unauthorized.status_code == 401
    assert unauthorized.json() == {"detail": "请先登录"}

    reviewer, reviewer_csrf = await login_client(app, "pf_reviewer")
    auditor, auditor_csrf = await login_client(app, "pf_auditor")
    operator, operator_csrf = await login_client(app, "pf_operator")
    admin, admin_csrf = await login_client(app, "pf_admin")
    try:
        missing_csrf = await operator.post(PREFLIGHT_PATH, json=payload)
        assert missing_csrf.status_code == 403
        assert missing_csrf.json()["detail"] == "CSRF 校验失败, 请刷新会话后重试"

        reviewer_forbidden = await reviewer.post(
            PREFLIGHT_PATH,
            json=payload,
            headers={"X-CSRF-Token": reviewer_csrf},
        )
        assert reviewer_forbidden.status_code == 403
        assert reviewer_forbidden.json()["detail"] == "当前角色 reviewer 无权执行此操作"

        auditor_forbidden = await auditor.post(
            PREFLIGHT_PATH,
            json=payload,
            headers={"X-CSRF-Token": auditor_csrf},
        )
        assert auditor_forbidden.status_code == 403

        operator_allowed = await operator.post(
            PREFLIGHT_PATH,
            json=payload,
            headers={"X-CSRF-Token": operator_csrf},
        )
        assert operator_allowed.status_code == 200
        assert operator_allowed.json()["items"][0]["issues"] == [
            {"code": "listing_task_not_found", "message": "审核任务不存在"}
        ]

        admin_allowed = await admin.post(
            PREFLIGHT_PATH,
            json=payload,
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert admin_allowed.status_code == 200
    finally:
        await reviewer.aclose()
        await auditor.aclose()
        await operator.aclose()
        await admin.aclose()


async def test_preflight_performs_zero_database_writes_and_adapter_calls(tmp_path: Path) -> None:
    """预检前后全部业务表行数与 schema_version 不变, 且四个适配器方法零调用."""
    database = tmp_path / "preflight-readonly.db"
    spy = SpyAdapter()
    app = build_app(database, adapter=spy)
    approved_id = await approved_task(app)
    created = await request(app, "POST", "/api/v1/listing-drafts", json=SOURCE)
    assert created.status_code == 200
    unapproved_id = str(created.json()["id"])
    ExecutionStore(database).ensure_schema()
    insert_execution(database, task_id=approved_id, status="active", suffix="active")
    counts_before, schema_before = database_snapshot(database)

    response = await preflight(
        app,
        [approved_id, unapproved_id, "missing-id"],
    )

    assert response.status_code == 200
    counts_after, schema_after = database_snapshot(database)
    assert counts_after == counts_before
    assert schema_after == schema_before
    assert_zero_adapter_calls(spy)


async def test_preflight_response_excludes_sensitive_source_facts_and_draft_copy(
    tmp_path: Path,
) -> None:
    """响应不包含商品名、原文、事实依据、草稿文案或请求头中的敏感资料."""
    database = tmp_path / "preflight-redaction.db"
    app = build_app(database)
    task_id = await approved_task(app)
    draft_with_sentinel = make_content().draft.model_copy(
        update={
            "description": GroundedText(
                text=DRAFT_COPY_SENTINEL,
                source_fields=["material"],
            )
        }
    )
    execute_sql(
        database,
        "UPDATE listing_task_versions SET draft_json = ? WHERE task_id = ? AND version = 1",
        (draft_with_sentinel.model_dump_json(), task_id),
    )

    response = await request(
        app,
        "POST",
        PREFLIGHT_PATH,
        json={"platform": "sandbox", "listing_task_ids": [task_id]},
        headers={
            "Authorization": AUTH_HEADER_SENTINEL,
            "Cookie": COOKIE_SENTINEL,
        },
    )

    assert response.status_code == 200
    assert response.json()["submittable"] is True
    for sentinel in (
        PRODUCT_NAME_SENTINEL,
        SOURCE_TEXT_SENTINEL,
        DRAFT_COPY_SENTINEL,
        AUTH_HEADER_SENTINEL,
        COOKIE_SENTINEL,
        EXTRA_FIELD_VALUE,
        "ExampleBrand",
        "source_text",
        "facts",
        "review",
    ):
        assert sentinel not in response.text


async def test_preflight_does_not_read_full_task_detail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """预检只读最小快照, 不调用会加载原文与事实的完整任务查询."""
    database = tmp_path / "preflight-no-detail.db"
    app = build_app(database)
    task_id = await approved_task(app)

    def fail_get_task(self: ReviewTaskStore, requested_id: str) -> Any:
        """若预检调用完整任务查询则立即失败."""
        raise AssertionError(f"预检不应读取完整任务详情: {requested_id}")

    monkeypatch.setattr(ReviewTaskStore, "get_task", fail_get_task)

    response = await preflight(app, [task_id])

    assert response.status_code == 200
    assert response.json()["submittable"] is True


def test_preflight_direct_service_does_not_create_missing_database_file(tmp_path: Path) -> None:
    """数据库文件尚不存在时按无任务处理, 且不创建空 SQLite 文件."""
    database = tmp_path / "preflight-missing-file.db"
    service = direct_service(database)

    response = service.preflight_listings(
        ExecutionPreflightRequest(listing_task_ids=["MISSING-TASK"])
    )

    assert response.submittable is False
    assert response.items[0].issues[0].code is ExecutionPreflightIssueCode.LISTING_TASK_NOT_FOUND
    assert not database.exists()


def test_preflight_direct_service_does_not_create_tables_in_empty_database(tmp_path: Path) -> None:
    """已有空数据库文件时预检只读返回未找到, 不顺带创建任何业务表."""
    database = tmp_path / "preflight-empty-file.db"
    sqlite3.connect(database).close()
    service = direct_service(database)

    response = service.preflight_listings(
        ExecutionPreflightRequest(listing_task_ids=["MISSING-TASK"])
    )

    assert response.items[0].issues[0].code is ExecutionPreflightIssueCode.LISTING_TASK_NOT_FOUND
    assert database_tables(database) == set()


def test_preflight_does_not_migrate_legacy_task_table_columns(tmp_path: Path) -> None:
    """旧审核任务表缺列时按无快照处理, 不补列也不新建版本表."""
    database = tmp_path / "preflight-legacy-task.db"
    connection = sqlite3.connect(database)
    try:
        connection.execute("CREATE TABLE listing_tasks (id TEXT PRIMARY KEY, status TEXT NOT NULL)")
        connection.execute(
            "INSERT INTO listing_tasks (id, status) VALUES ('legacy-task', 'approved')"
        )
        connection.commit()
    finally:
        connection.close()
    service = direct_service(database)

    response = service.preflight_listings(
        ExecutionPreflightRequest(listing_task_ids=["legacy-task"])
    )

    assert response.items[0].issues[0].code is ExecutionPreflightIssueCode.LISTING_TASK_NOT_FOUND
    assert table_columns(database, "listing_tasks") == {"id", "status"}
    assert database_tables(database) == {"listing_tasks"}


async def test_preflight_does_not_migrate_legacy_execution_table_columns(tmp_path: Path) -> None:
    """旧执行表缺判定列时不补列也不建动作表, 后续提交行为保持原样."""
    database = tmp_path / "preflight-legacy-execution.db"
    app = build_app(database)
    task_id = await approved_task(app)
    ExecutionStore(database).ensure_schema()
    connection = sqlite3.connect(database)
    try:
        connection.execute("DROP TABLE platform_executions")
        connection.execute(
            "CREATE TABLE platform_executions (id TEXT PRIMARY KEY, sku TEXT NOT NULL)"
        )
        connection.commit()
    finally:
        connection.close()
    before_tables = database_tables(database)

    response = await preflight(app, [task_id])

    assert response.status_code == 200
    assert response.json()["submittable"] is True
    assert table_columns(database, "platform_executions") == {"id", "sku"}
    assert database_tables(database) == before_tables
    assert "execution_actions" in before_tables
    assert "execution_events" in before_tables
