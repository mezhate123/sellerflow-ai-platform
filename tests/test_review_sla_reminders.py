"""审核 SLA 站内提醒测试: 边界、接收人、幂等、权限、脱敏与统一审计."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from sellerflow.audit.models import AuditDomain, AuditEventQuery
from sellerflow.audit.service import AuditService
from sellerflow.auth.models import Role, User
from sellerflow.auth.store import AuthStore
from sellerflow.execution.sandbox import SandboxPlatformAdapter
from sellerflow.execution.store import ExecutionStore
from sellerflow.listing.models import (
    DraftAttribute,
    GeneratedListingContent,
    GroundedText,
    ListingDraft,
    ListingDraftResponse,
    ListingFact,
    ProductSource,
    ReviewReport,
)
from sellerflow.listing.review_sla_store import ReviewSlaStore
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.main import create_app

USER_PASSWORD = "sla-correct-horse-battery"
SOURCE = {
    "sku": "SLA-BTL-001",
    "product_name": "机密商品名称不可外泄",
    "target_marketplace": "amazon_us",
    "source_text": "SECRET_PRODUCT_SOURCE_TEXT 品牌: ExampleBrand\n材质: 304 stainless steel",
}
PRODUCT_NAME = "机密商品名称不可外泄"
SOURCE_TEXT = "SECRET_PRODUCT_SOURCE_TEXT"


class FakeGenerator:
    """返回固定草稿, 让 SLA 测试不访问外部模型或网络."""

    @property
    def model_name(self) -> str:
        """返回固定模型名称."""
        return "sla-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """生成与原文一致的最小事实和草稿."""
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
                title=GroundedText(text="ExampleBrand Bottle", source_fields=["brand"]),
                key_points=[GroundedText(text="Steel bottle.", source_fields=["material"])],
                description=GroundedText(text="A steel bottle.", source_fields=["material"]),
                search_terms=["steel bottle"],
                attributes=[
                    DraftAttribute(
                        name="material", value="304 stainless steel", source_fields=["material"]
                    )
                ],
            ),
        )


def make_generated(sku: str) -> ListingDraftResponse:
    """构造可直接写入任务表的固定草稿响应, 避免依赖模型调用."""
    return ListingDraftResponse(
        sku=sku,
        target_marketplace="amazon_us",
        generator_model="sla-fake-model",
        facts=[
            ListingFact(field="brand", value="ExampleBrand", evidence="品牌: ExampleBrand"),
            ListingFact(
                field="material",
                value="304 stainless steel",
                evidence="材质: 304 stainless steel",
            ),
        ],
        draft=ListingDraft(
            title=GroundedText(text="ExampleBrand Bottle", source_fields=["brand"]),
            key_points=[GroundedText(text="Steel bottle.", source_fields=["material"])],
            description=GroundedText(text="A steel bottle.", source_fields=["material"]),
            search_terms=["steel bottle"],
            attributes=[
                DraftAttribute(
                    name="material", value="304 stainless steel", source_fields=["material"]
                )
            ],
        ),
        review=ReviewReport(missing_fields=[], risk_findings=[]),
    )


def make_user(
    user_id: str,
    username: str,
    display_name: str,
    role: Role,
    *,
    active: bool = True,
) -> User:
    """构造存储层测试所需的用户快照, 不写入认证数据库."""
    return User(
        id=user_id,
        username=username,
        display_name=display_name,
        role=role,
        active=active,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def create_task(database: Path, sku: str) -> str:
    """在共享数据库创建一条待审核任务并返回任务编号."""
    detail = ReviewTaskStore(database).create_task(
        ProductSource(
            sku=sku,
            product_name=PRODUCT_NAME,
            source_text=SOURCE_TEXT,
        ),
        make_generated(sku),
        created_by="SLA 测试创建人",
    )
    return detail.id


def update_task_row(
    database: Path,
    task_id: str,
    *,
    status: str | None = None,
    due_at: datetime | None = None,
    assignee_user_id: str | None = None,
    clear_due_at: bool = False,
) -> None:
    """直接设置任务状态、截止时间和负责人, 用于构造精确的 SLA 边界样本."""
    connection = sqlite3.connect(database)
    try:
        if status is not None:
            connection.execute(
                "UPDATE listing_tasks SET status = ? WHERE id = ?",
                (status, task_id),
            )
        if clear_due_at:
            connection.execute(
                "UPDATE listing_tasks SET due_at = NULL WHERE id = ?",
                (task_id,),
            )
        elif due_at is not None:
            connection.execute(
                "UPDATE listing_tasks SET due_at = ? WHERE id = ?",
                (due_at.astimezone(UTC).isoformat(), task_id),
            )
        if assignee_user_id is not None:
            connection.execute(
                "UPDATE listing_tasks SET assigned_reviewer_id = ? WHERE id = ?",
                (assignee_user_id, task_id),
            )
        connection.commit()
    finally:
        connection.close()


def build_secure_app(tmp_path: Path) -> Any:
    """构造启用认证的测试应用, 并创建管理员、审核员、运营和审计账号."""
    database = tmp_path / "sla-test.db"
    app = create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=SandboxPlatformAdapter(),
    )
    store = AuthStore(database)
    store.create_user("admin", "平台管理员", USER_PASSWORD, Role.ADMIN)
    store.create_user("admin2", "平台管理员二", USER_PASSWORD, Role.ADMIN)
    store.create_user("reviewer1", "审核一号", USER_PASSWORD, Role.REVIEWER)
    store.create_user("reviewer2", "审核二号", USER_PASSWORD, Role.REVIEWER)
    store.create_user("operator", "库存运营", USER_PASSWORD, Role.OPERATOR)
    store.create_user("auditor", "只读审计", USER_PASSWORD, Role.AUDITOR)
    return app


async def login_client(app: Any, username: str) -> tuple[httpx.AsyncClient, str]:
    """登录并返回携带会话 Cookie 的客户端和 CSRF 令牌."""
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": USER_PASSWORD},
    )
    assert response.status_code == 200
    token: str = response.json()["csrf_token"]
    return client, token


def test_scan_classifies_boundaries_and_reuses_idempotency_keys(tmp_path: Path) -> None:
    """即将到期/逾期/升级边界准确, 重复扫描幂等且改截止时间开启新周期."""
    database = tmp_path / "sla-boundary.db"
    now = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    store = ReviewSlaStore(database)
    fallback = make_user("fallback", "fallback", "扫描操作人", Role.ADMIN)

    upcoming_boundary = create_task(database, "SLA-UPCOMING-BOUNDARY")
    due_now = create_task(database, "SLA-DUE-NOW")
    beyond_window = create_task(database, "SLA-BEYOND")
    overdue = create_task(database, "SLA-OVERDUE")
    before_escalation = create_task(database, "SLA-BEFORE-ESCALATION")
    escalated_boundary = create_task(database, "SLA-ESCALATED-BOUNDARY")
    approved = create_task(database, "SLA-APPROVED")
    without_due = create_task(database, "SLA-NO-DUE")

    update_task_row(
        database,
        upcoming_boundary,
        due_at=now + timedelta(minutes=1_440),
        assignee_user_id="reviewer-1",
    )
    update_task_row(database, due_now, due_at=now)
    update_task_row(database, beyond_window, due_at=now + timedelta(minutes=1_441))
    update_task_row(database, overdue, due_at=now - timedelta(minutes=1))
    update_task_row(
        database,
        before_escalation,
        due_at=now - timedelta(minutes=1_439),
    )
    update_task_row(
        database,
        escalated_boundary,
        due_at=now - timedelta(minutes=1_440),
    )
    update_task_row(database, approved, status="approved", due_at=now + timedelta(minutes=5))
    update_task_row(database, without_due, clear_due_at=True)

    first = store.scan(
        upcoming_minutes=1_440,
        escalation_minutes=1_440,
        users=[],
        fallback_user=fallback,
        auth_enabled=False,
        now=now,
    )

    assert first.scanned_tasks == 6
    assert first.created_notifications == 5
    assert first.skipped_notifications == 0
    assert first.upcoming_notifications == 2
    assert first.overdue_notifications == 2
    assert first.escalated_notifications == 1

    repeated = store.scan(
        upcoming_minutes=1_440,
        escalation_minutes=1_440,
        users=[],
        fallback_user=fallback,
        auth_enabled=False,
        now=now,
    )
    assert repeated.scanned_tasks == 6
    assert repeated.created_notifications == 0
    assert repeated.skipped_notifications == 5

    # 修改截止时间后同一任务应进入新提醒周期, 旧提醒仍作为历史保留.
    update_task_row(database, overdue, due_at=now + timedelta(minutes=30))
    moved = store.scan(
        upcoming_minutes=1_440,
        escalation_minutes=1_440,
        users=[],
        fallback_user=fallback,
        auth_enabled=False,
        now=now,
    )
    assert moved.scanned_tasks == 6
    assert moved.created_notifications == 1
    assert moved.skipped_notifications == 4
    assert moved.upcoming_notifications == 1

    listing = store.list_notifications(fallback.id, limit=100)
    assert listing.total == 6
    assert listing.unread_count == 6
    assert all(PRODUCT_NAME not in item.message for item in listing.items)
    assert all(SOURCE_TEXT not in item.message for item in listing.items)
    overdue_items = [item for item in listing.items if item.notification_type.value == "overdue"]
    assert {item.task_id for item in overdue_items} == {overdue, before_escalation}
    assert any(
        item.task_id == escalated_boundary
        and item.notification_type.value == "escalated"
        and "升级" in item.title
        for item in listing.items
    )
    # 未到期窗口外、已批准和无截止时间任务都不得生成提醒.
    notified_task_ids = {item.task_id for item in listing.items}
    assert beyond_window not in notified_task_ids
    assert approved not in notified_task_ids
    assert without_due not in notified_task_ids


def test_scan_resolves_assignees_admins_and_escalation_deduplication(tmp_path: Path) -> None:
    """普通提醒优先负责人, 无有效负责人回退管理员; 升级合并负责人和管理员并去重."""
    database = tmp_path / "sla-recipients.db"
    now = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    store = ReviewSlaStore(database)
    admin1 = make_user("admin-1", "admin1", "管理员一", Role.ADMIN)
    admin2 = make_user("admin-2", "admin2", "管理员二", Role.ADMIN)
    reviewer1 = make_user("reviewer-1", "reviewer1", "审核一号", Role.REVIEWER)
    reviewer2 = make_user("reviewer-2", "reviewer2", "审核二号", Role.REVIEWER, active=False)
    operator = make_user("operator-1", "operator", "库存运营", Role.OPERATOR)
    users = [admin1, admin2, reviewer1, reviewer2, operator]

    assigned = create_task(database, "SLA-ASSIGNED")
    unassigned = create_task(database, "SLA-UNASSIGNED")
    inactive_assignee = create_task(database, "SLA-INACTIVE")
    ineligible_assignee = create_task(database, "SLA-INELIGIBLE")
    escalated_admin = create_task(database, "SLA-ESCALATED-ADMIN")
    escalated_reviewer = create_task(database, "SLA-ESCALATED-REVIEWER")

    update_task_row(
        database,
        assigned,
        due_at=now + timedelta(minutes=10),
        assignee_user_id=reviewer1.id,
    )
    update_task_row(database, unassigned, due_at=now + timedelta(minutes=20))
    update_task_row(
        database,
        inactive_assignee,
        due_at=now - timedelta(minutes=10),
        assignee_user_id=reviewer2.id,
    )
    update_task_row(
        database,
        ineligible_assignee,
        due_at=now - timedelta(minutes=20),
        assignee_user_id=operator.id,
    )
    update_task_row(
        database,
        escalated_admin,
        due_at=now - timedelta(minutes=70),
        assignee_user_id=admin1.id,
    )
    update_task_row(
        database,
        escalated_reviewer,
        due_at=now - timedelta(minutes=80),
        assignee_user_id=reviewer1.id,
    )

    result = store.scan(
        upcoming_minutes=60,
        escalation_minutes=60,
        users=users,
        fallback_user=admin1,
        auth_enabled=True,
        now=now,
    )

    assert result.created_notifications == 12
    connection = sqlite3.connect(database)
    try:
        rows = connection.execute(
            "SELECT task_id, recipient_user_id, recipient_name FROM review_sla_notifications"
        ).fetchall()
    finally:
        connection.close()
    by_task: dict[str, set[str]] = {}
    names: dict[str, str] = {}
    for task_id, recipient_id, recipient_name in rows:
        by_task.setdefault(str(task_id), set()).add(str(recipient_id))
        names[str(recipient_id)] = str(recipient_name)
    assert by_task[assigned] == {reviewer1.id}
    assert by_task[unassigned] == {admin1.id, admin2.id}
    assert by_task[inactive_assignee] == {admin1.id, admin2.id}
    assert by_task[ineligible_assignee] == {admin1.id, admin2.id}
    assert by_task[escalated_admin] == {admin1.id, admin2.id}
    assert by_task[escalated_reviewer] == {reviewer1.id, admin1.id, admin2.id}
    assert len(rows) == 12
    assert names[reviewer1.id] == "审核一号"

    fallback_database = tmp_path / "sla-fallback.db"
    fallback_store = ReviewSlaStore(fallback_database)
    fallback_task = create_task(fallback_database, "SLA-FALLBACK")
    update_task_row(fallback_database, fallback_task, due_at=now + timedelta(minutes=10))
    fallback_result = fallback_store.scan(
        upcoming_minutes=60,
        escalation_minutes=60,
        users=[reviewer1],
        fallback_user=operator,
        auth_enabled=True,
        now=now,
    )
    assert fallback_result.created_notifications == 1
    fallback_notifications = fallback_store.list_notifications(operator.id)
    assert fallback_notifications.total == 1

    disabled_auth_database = tmp_path / "sla-disabled-auth.db"
    disabled_store = ReviewSlaStore(disabled_auth_database)
    disabled_task = create_task(disabled_auth_database, "SLA-DISABLED-AUTH")
    update_task_row(
        disabled_auth_database,
        disabled_task,
        due_at=now + timedelta(minutes=10),
        assignee_user_id=reviewer1.id,
    )
    disabled_result = disabled_store.scan(
        upcoming_minutes=60,
        escalation_minutes=60,
        users=users,
        fallback_user=operator,
        auth_enabled=False,
        now=now,
    )
    assert disabled_result.created_notifications == 1
    assert disabled_store.list_notifications(operator.id).total == 1
    assert disabled_store.list_notifications(reviewer1.id).total == 0


async def test_scan_api_notifications_read_audit_and_log_redaction(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """管理员扫描后生成个人提醒, 已读幂等, 任务不变, 审计和访问日志不泄露敏感信息."""
    app = build_secure_app(tmp_path)
    admin, admin_csrf = await login_client(app, "admin")
    reviewer1, reviewer1_csrf = await login_client(app, "reviewer1")
    reviewer2, reviewer2_csrf = await login_client(app, "reviewer2")
    try:
        users = (await admin.get("/api/v1/auth/users")).json()
        ids = {item["username"]: item["id"] for item in users}
        created = await admin.post(
            "/api/v1/listing-drafts",
            json=SOURCE,
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert created.status_code == 200
        task_id = created.json()["id"]
        due_at = (datetime.now(UTC) + timedelta(minutes=20)).replace(microsecond=0).isoformat()
        planned = await admin.patch(
            f"/api/v1/listing-drafts/{task_id}/plan",
            json={"priority": "urgent", "due_at": due_at},
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert planned.status_code == 200
        assigned = await admin.put(
            f"/api/v1/listing-drafts/{task_id}/assignment",
            json={"assignee_user_id": ids["reviewer1"]},
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert assigned.status_code == 200
        before = (await admin.get(f"/api/v1/listing-drafts/{task_id}")).json()

        capsys.readouterr()
        scan = await admin.post(
            "/api/v1/review-sla/scan",
            json={},
            headers={
                "X-CSRF-Token": admin_csrf,
                "Authorization": "Bearer SECRET_DEEPSEEK_KEY",
                "X-DeepSeek-Key": "SECRET_DEEPSEEK_KEY",
                "X-Database-URL": "postgresql://user:SECRET_DB_PASSWORD@db/sellerflow",
            },
        )
        output = capsys.readouterr().out
        assert scan.status_code == 200
        assert scan.json()["created_notifications"] == 1
        assert scan.json()["upcoming_notifications"] == 1
        logs = [json.loads(line) for line in output.splitlines() if line.strip().startswith("{")]
        access_logs = [item for item in logs if item.get("event") == "http_request"]
        assert len(access_logs) == 1
        assert access_logs[0]["path"] == "/api/v1/review-sla/scan"
        assert access_logs[0]["method"] == "POST"
        assert access_logs[0]["status_code"] == 200
        for secret in (
            PRODUCT_NAME,
            SOURCE_TEXT,
            "SECRET_DEEPSEEK_KEY",
            "SECRET_DB_PASSWORD",
            admin_csrf,
        ):
            assert secret not in output

        mine = await reviewer1.get("/api/v1/review-sla/notifications")
        assert mine.status_code == 200
        assert mine.json()["total"] == 1
        assert mine.json()["unread_count"] == 1
        notification = mine.json()["items"][0]
        assert notification["task_id"] == task_id
        assert notification["notification_type"] == "upcoming"
        assert notification["title"] == "审核任务即将到期"
        assert "SLA-BTL-001" in notification["message"]
        assert PRODUCT_NAME not in json.dumps(mine.json(), ensure_ascii=False)
        assert SOURCE_TEXT not in json.dumps(mine.json(), ensure_ascii=False)
        assert "idempotency_key" not in notification
        assert "recipient_user_id" not in notification

        other = await reviewer2.get("/api/v1/review-sla/notifications")
        assert other.status_code == 200
        assert other.json()["total"] == 0
        forbidden_read = await reviewer2.post(
            f"/api/v1/review-sla/notifications/{notification['id']}/read",
            headers={"X-CSRF-Token": reviewer2_csrf},
        )
        assert forbidden_read.status_code == 404
        assert forbidden_read.json()["detail"] == "站内提醒不存在"

        first_read = await reviewer1.post(
            f"/api/v1/review-sla/notifications/{notification['id']}/read",
            headers={"X-CSRF-Token": reviewer1_csrf},
        )
        assert first_read.status_code == 200
        read_at = first_read.json()["read_at"]
        assert read_at is not None
        repeated_read = await reviewer1.post(
            f"/api/v1/review-sla/notifications/{notification['id']}/read",
            headers={"X-CSRF-Token": reviewer1_csrf},
        )
        assert repeated_read.status_code == 200
        assert repeated_read.json()["read_at"] == read_at
        unread = await reviewer1.get(
            "/api/v1/review-sla/notifications", params={"unread_only": "true"}
        )
        assert unread.json()["total"] == 0
        assert unread.json()["unread_count"] == 0

        after = (await admin.get(f"/api/v1/listing-drafts/{task_id}")).json()
        assert after["status"] == before["status"]
        assert after["assigned_reviewer_id"] == before["assigned_reviewer_id"]
        assert after["current_version"] == before["current_version"]
        assert after["history"] == before["history"]

        audit = await admin.get(
            "/api/v1/audit-events",
            params={"event_type": "review_sla_notified", "limit": 100},
        )
        assert audit.status_code == 200
        assert audit.json()["total"] == 1
        item = audit.json()["items"][0]
        assert item["domain"] == "review"
        assert item["actor"] == "平台管理员 (admin)"
        assert item["resource_name"] == "审核 SLA 站内提醒"
        assert item["listing_task_id"] == task_id
        assert item["summary"] == "发送审核即将到期提醒"
        assert item["detail"] == notification["message"]
        assert item["id"] == "review:1000000000001"
        assert PRODUCT_NAME not in json.dumps(item, ensure_ascii=False)
        assert SOURCE_TEXT not in json.dumps(item, ensure_ascii=False)

        all_events = (await admin.get("/api/v1/audit-events", params={"limit": 100})).json()[
            "items"
        ]
        event_ids = [event["id"] for event in all_events]
        assert len(event_ids) == len(set(event_ids))
        assert "review:1" in event_ids
        assert item["id"] in event_ids
    finally:
        for client in (admin, reviewer1, reviewer2):
            await client.aclose()


async def test_sla_routes_enforce_roles_csrf_and_chinese_validation(tmp_path: Path) -> None:
    """匿名 401、审核员扫描 403、缺 CSRF 403, 非法阈值与未知字段返回中文 422."""
    app = build_secure_app(tmp_path)
    anonymous = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    admin, admin_csrf = await login_client(app, "admin")
    reviewer, reviewer_csrf = await login_client(app, "reviewer1")
    operator, operator_csrf = await login_client(app, "operator")
    auditor, auditor_csrf = await login_client(app, "auditor")
    try:
        assert (await anonymous.get("/api/v1/review-sla/notifications")).status_code == 401
        assert (await anonymous.post("/api/v1/review-sla/scan", json={})).status_code == 401

        assert (await reviewer.get("/api/v1/review-sla/notifications")).status_code == 200
        reviewer_scan = await reviewer.post(
            "/api/v1/review-sla/scan",
            json={},
            headers={"X-CSRF-Token": reviewer_csrf},
        )
        assert reviewer_scan.status_code == 403
        assert reviewer_scan.json()["detail"] == "只有管理员可以扫描审核 SLA 提醒"
        operator_scan = await operator.post(
            "/api/v1/review-sla/scan",
            json={},
            headers={"X-CSRF-Token": operator_csrf},
        )
        assert operator_scan.status_code == 403
        auditor_scan = await auditor.post(
            "/api/v1/review-sla/scan",
            json={},
            headers={"X-CSRF-Token": auditor_csrf},
        )
        assert auditor_scan.status_code == 403

        missing_csrf = await admin.post("/api/v1/review-sla/scan", json={})
        assert missing_csrf.status_code == 403
        assert "CSRF" in missing_csrf.json()["detail"]

        invalid_payloads: list[tuple[dict[str, Any], str]] = [
            ({"upcoming_minutes": 0}, "upcoming_minutes 必须在 1 到 10080 之间"),
            ({"upcoming_minutes": 10_081}, "upcoming_minutes 必须在 1 到 10080 之间"),
            ({"escalation_minutes": 0}, "escalation_minutes 必须在 1 到 43200 之间"),
            ({"escalation_minutes": 43_201}, "escalation_minutes 必须在 1 到 43200 之间"),
            ({"extra_field": 1}, "包含不支持的字段: extra_field"),
        ]
        for payload, expected in invalid_payloads:
            response = await admin.post(
                "/api/v1/review-sla/scan",
                json=payload,
                headers={"X-CSRF-Token": admin_csrf},
            )
            assert response.status_code == 422, payload
            assert expected in str(response.json())

        low = await admin.post(
            "/api/v1/review-sla/scan",
            json={"upcoming_minutes": 1, "escalation_minutes": 43_200},
            headers={"X-CSRF-Token": admin_csrf},
        )
        high = await admin.post(
            "/api/v1/review-sla/scan",
            json={"upcoming_minutes": 10_080, "escalation_minutes": 1},
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert low.status_code == 200
        assert high.status_code == 200

        assert (
            await reviewer.get("/api/v1/review-sla/notifications", params={"limit": 0})
        ).status_code == 422
        assert (
            await reviewer.get("/api/v1/review-sla/notifications", params={"limit": 101})
        ).status_code == 422
        assert (
            await reviewer.get("/api/v1/review-sla/notifications", params={"offset": -1})
        ).status_code == 422
    finally:
        await anonymous.aclose()
        for client in (admin, reviewer, operator, auditor):
            await client.aclose()


def test_legacy_sqlite_adds_sla_table_and_audit_service_initializes_schema(
    tmp_path: Path,
) -> None:
    """旧 SQLite 首次查询自动补建通知表且保留任务, 统一审计可读取 SLA 事件."""
    database = tmp_path / "legacy-sla.db"
    task_id = create_task(database, "SLA-LEGACY")
    now = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    update_task_row(database, task_id, due_at=now + timedelta(minutes=10))
    connection = sqlite3.connect(database)
    try:
        exists_before = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'review_sla_notifications'"
        ).fetchone()
    finally:
        connection.close()
    assert exists_before is None

    audit_service = AuditService(
        ReviewTaskStore(database),
        ExecutionStore(database),
    )
    initial = audit_service.list_events(AuditEventQuery(limit=100))
    assert initial.total >= 1
    assert all(item.event_type != "review_sla_notified" for item in initial.items)

    fallback = make_user("fallback", "fallback", "扫描操作人", Role.ADMIN)
    result = ReviewSlaStore(database).scan(
        upcoming_minutes=60,
        escalation_minutes=60,
        users=[],
        fallback_user=fallback,
        auth_enabled=False,
        now=now,
    )
    assert result.created_notifications == 1
    sla_events = audit_service.list_events(
        AuditEventQuery(event_type="review_sla_notified", limit=100)
    )
    assert sla_events.total == 1
    assert sla_events.items[0].domain is AuditDomain.REVIEW
    assert sla_events.items[0].detail is not None
    assert "SLA-LEGACY" in sla_events.items[0].detail
    connection = sqlite3.connect(database)
    try:
        preserved = connection.execute(
            "SELECT sku, status, due_at FROM listing_tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
    finally:
        connection.close()
    assert preserved is not None
    assert preserved[0] == "SLA-LEGACY"
    assert preserved[1] == "needs_review"
    assert preserved[2] == (now + timedelta(minutes=10)).isoformat()
