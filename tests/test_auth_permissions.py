"""认证与权限测试: 验证可信身份、Cookie 会话、CSRF、角色矩阵和审批分离."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

import sellerflow.listing.task_store as task_store_module
from sellerflow.auth.models import Role, SessionGrant
from sellerflow.auth.password import hash_password, verify_password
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

USER_PASSWORD = "correct-horse-battery-staple"
SOURCE = {
    "sku": "AUTH-BTL-001",
    "product_name": "权限测试保温杯",
    "target_marketplace": "amazon_us",
    "source_text": "品牌: ExampleBrand\n材质: 304 stainless steel",
}


class FakeGenerator:
    """返回可核验固定草稿, 让权限测试不调用外部模型."""

    @property
    def model_name(self) -> str:
        """返回固定模型名称."""
        return "auth-fake-model"

    async def generate(self, source: ProductSource) -> GeneratedListingContent:
        """生成与原文一致的简单事实和草稿."""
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
                key_points=[
                    GroundedText(text="Made with 304 stainless steel.", source_fields=["material"])
                ],
                description=GroundedText(text="A steel bottle.", source_fields=["material"]),
                search_terms=["steel bottle"],
                attributes=[
                    DraftAttribute(
                        name="material", value="304 stainless steel", source_fields=["material"]
                    )
                ],
            ),
        )


def build_secure_app(tmp_path: Path) -> Any:
    """构造默认开启认证的应用, 并创建四种角色账号."""
    database = tmp_path / "auth-test.db"
    app = create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=SandboxPlatformAdapter(),
    )
    store = AuthStore(database)
    store.create_user("admin", "平台管理员", USER_PASSWORD, Role.ADMIN)
    store.create_user("reviewer1", "审核一号", USER_PASSWORD, Role.REVIEWER)
    store.create_user("reviewer2", "审核二号", USER_PASSWORD, Role.REVIEWER)
    store.create_user("operator", "库存运营", USER_PASSWORD, Role.OPERATOR)
    store.create_user("auditor", "只读审计", USER_PASSWORD, Role.AUDITOR)
    return app


async def login_client(app: Any, username: str) -> tuple[httpx.AsyncClient, str]:
    """登录并返回携带 Cookie 的客户端与 CSRF 请求头, 模拟独立浏览器."""
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": USER_PASSWORD},
    )
    assert response.status_code == 200
    return client, response.json()["csrf_token"]


async def test_login_session_csrf_logout_and_forged_actor_is_overridden(tmp_path: Path) -> None:
    """未登录被拒绝, 登录 Cookie 不可由脚本读取, 写请求校验 CSRF 并忽略伪造操作人."""
    app = build_secure_app(tmp_path)
    anonymous = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    assert (await anonymous.get("/api/v1/listing-drafts")).status_code == 401
    wrong = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": "wrong-password"}
    )
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == "用户名或密码错误"
    await anonymous.aclose()

    client, csrf = await login_client(app, "reviewer1")
    # 重新登录一次以检查 Set-Cookie 属性, 新会话会替代客户端 Cookie Jar 中的旧令牌.
    login_response = await client.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": USER_PASSWORD}
    )
    csrf = login_response.json()["csrf_token"]
    set_cookie = login_response.headers["set-cookie"]
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    created = await client.post("/api/v1/listing-drafts", json=SOURCE)
    assert created.status_code == 403
    assert created.json()["detail"] == "CSRF 校验失败, 请刷新会话后重试"

    created = await client.post(
        "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": csrf}
    )
    assert created.status_code == 200
    task = created.json()
    edited_draft = dict(task["draft"])
    edited_draft["title"] = {"text": "ExampleBrand Updated Bottle", "source_fields": ["brand"]}
    edited = await client.patch(
        f"/api/v1/listing-drafts/{task['id']}",
        json={"editor_name": "平台管理员 (admin)", "draft": edited_draft},
        headers={"X-CSRF-Token": csrf},
    )
    assert edited.status_code == 200
    assert edited.json()["history"][-1]["actor"] == "审核一号 (reviewer1)"

    logout = await client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 204
    assert (await client.get("/api/v1/auth/session")).status_code == 401
    await client.aclose()


async def test_roles_and_four_eye_review_are_enforced_by_backend(tmp_path: Path) -> None:
    """角色只能执行授权动作, 编辑草稿的人不能自批, 另一名审核人可独立通过."""
    app = build_secure_app(tmp_path)
    reviewer_one, csrf_one = await login_client(app, "reviewer1")
    reviewer_two, csrf_two = await login_client(app, "reviewer2")
    operator, operator_csrf = await login_client(app, "operator")
    auditor, auditor_csrf = await login_client(app, "auditor")

    assert (
        await operator.post(
            "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": operator_csrf}
        )
    ).status_code == 403
    assert (await operator.get("/api/v1/audit-events")).status_code == 403
    assert (await operator.get("/api/v1/executions")).status_code == 200
    assert (await auditor.get("/api/v1/audit-events")).status_code == 200
    assert (
        await auditor.post(
            "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": auditor_csrf}
        )
    ).status_code == 403

    created = await reviewer_one.post(
        "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": csrf_one}
    )
    task = created.json()
    draft = dict(task["draft"])
    draft["title"] = {"text": "Reviewer One Revised Bottle", "source_fields": ["brand"]}
    edited = await reviewer_one.patch(
        f"/api/v1/listing-drafts/{task['id']}",
        json={"editor_name": "审核二号", "draft": draft},
        headers={"X-CSRF-Token": csrf_one},
    )
    assert edited.status_code == 200
    self_approval = await reviewer_one.post(
        f"/api/v1/listing-drafts/{task['id']}/review",
        json={"action": "approve", "reviewer_name": "审核二号", "comment": "自批"},
        headers={"X-CSRF-Token": csrf_one},
    )
    assert self_approval.status_code == 409
    assert "不能批准自己的修改" in self_approval.json()["detail"]
    approved = await reviewer_two.post(
        f"/api/v1/listing-drafts/{task['id']}/review",
        json={"action": "approve", "reviewer_name": "审核一号", "comment": "已独立复核"},
        headers={"X-CSRF-Token": csrf_two},
    )
    assert approved.status_code == 200
    assert approved.json()["history"][-1]["actor"] == "审核二号 (reviewer2)"
    for client in (reviewer_one, reviewer_two, operator, auditor):
        await client.aclose()


async def test_admin_only_rule_update_uses_authenticated_actor(tmp_path: Path) -> None:
    """运营和审计不能改规则, 管理员更新时审计操作人来自会话而非请求体."""
    app = build_secure_app(tmp_path)
    admin, admin_csrf = await login_client(app, "admin")
    operator, operator_csrf = await login_client(app, "operator")
    payload = {
        "expected_version": 1,
        "enabled": True,
        "threshold": 3,
        "actor": "伪造管理员",
        "reason": "验证可信操作人覆盖",
        "idempotency_key": "auth-rule-update",
    }
    forbidden = await operator.put(
        "/api/v1/inventory-rules/sandbox-low-stock-pause",
        json=payload,
        headers={"X-CSRF-Token": operator_csrf},
    )
    assert forbidden.status_code == 403
    updated = await admin.put(
        "/api/v1/inventory-rules/sandbox-low-stock-pause",
        json=payload,
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert updated.status_code == 200
    assert updated.json()["current"]["actor"] == "平台管理员 (admin)"
    await admin.aclose()
    await operator.aclose()


async def test_password_hash_and_session_expiry_never_store_plaintext_password(
    tmp_path: Path,
) -> None:
    """数据库只保存随机盐密码哈希和随机会话, 过期或已撤销会话不能解析."""
    database = tmp_path / "auth-store.db"
    store = AuthStore(database)
    user = store.create_user("hash-user", "哈希用户", USER_PASSWORD, Role.ADMIN)
    encoded = hash_password(USER_PASSWORD)
    assert encoded != hash_password(USER_PASSWORD)
    assert verify_password(USER_PASSWORD, encoded)
    assert not verify_password("wrong-password", encoded)
    grant: SessionGrant = store.create_session(user, ttl_seconds=60)
    connection = sqlite3.connect(database)
    password_value = connection.execute(
        "SELECT password_hash FROM auth_users WHERE id = ?", (user.id,)
    ).fetchone()[0]
    token_value = connection.execute(
        "SELECT token_hash FROM auth_sessions WHERE user_id = ?", (user.id,)
    ).fetchone()[0]
    connection.close()
    assert USER_PASSWORD not in password_value
    assert token_value != grant.token
    assert store.resolve_session(grant.token) is not None
    store.revoke_session(grant.token)
    assert store.resolve_session(grant.token) is None
    expired = store.create_session(user, ttl_seconds=-1)
    assert store.resolve_session(expired.token) is None


async def test_login_failures_are_rate_limited_and_audited(tmp_path: Path) -> None:
    """同一账号连续失败五次后返回 429, 正确密码在锁定期内也不能绕过, 失败事件可审计."""
    app = build_secure_app(tmp_path)
    anonymous = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    for _ in range(4):
        failed = await anonymous.post(
            "/api/v1/auth/login", json={"username": "reviewer1", "password": "wrong-password"}
        )
        assert failed.status_code == 401
    locked = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": "wrong-password"}
    )
    blocked_correct = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": USER_PASSWORD}
    )
    await anonymous.aclose()
    assert locked.status_code == 429
    assert int(locked.headers["retry-after"]) >= 1
    assert blocked_correct.status_code == 429

    admin, _ = await login_client(app, "admin")
    audit = await admin.get(
        "/api/v1/audit-events", params={"domain": "auth", "event_type": "login_failed"}
    )
    assert audit.status_code == 200
    assert audit.json()["total"] == 5
    assert all("wrong-password" not in item["detail"] for item in audit.json()["items"])
    await admin.aclose()


async def test_admin_manages_accounts_protects_last_admin_and_records_audit(tmp_path: Path) -> None:
    """仅管理员可管理账号, 最后管理员受保护, 创建和变更记录认证审计且不泄露密码."""
    app = build_secure_app(tmp_path)
    admin, csrf = await login_client(app, "admin")
    reviewer, _reviewer_csrf = await login_client(app, "reviewer1")
    forbidden = await reviewer.get("/api/v1/auth/users")
    assert forbidden.status_code == 403

    created_response = await admin.post(
        "/api/v1/auth/users",
        json={
            "username": "managed1",
            "display_name": "新运营",
            "password": USER_PASSWORD,
            "role": "operator",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert created_response.status_code == 201
    created = created_response.json()
    assert "password" not in created
    users = await admin.get("/api/v1/auth/users")
    assert any(item["username"] == "managed1" for item in users.json())

    updated = await admin.patch(
        f"/api/v1/auth/users/{created['id']}",
        json={"role": "auditor", "active": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert updated.status_code == 200
    assert updated.json()["role"] == "auditor"
    assert updated.json()["active"] is False
    disabled_login = await reviewer.post(
        "/api/v1/auth/login", json={"username": "managed1", "password": USER_PASSWORD}
    )
    assert disabled_login.status_code == 401

    admin_user = next(item for item in users.json() if item["username"] == "admin")
    last_admin = await admin.patch(
        f"/api/v1/auth/users/{admin_user['id']}",
        json={"active": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert last_admin.status_code == 409
    assert "最后一个启用的管理员" in last_admin.json()["detail"]

    audit = await admin.get(
        "/api/v1/audit-events", params={"domain": "auth", "q": "managed1", "limit": 100}
    )
    event_types = {item["event_type"] for item in audit.json()["items"]}
    assert {"user_created", "user_updated"}.issubset(event_types)
    assert all(USER_PASSWORD not in str(item) for item in audit.json()["items"])
    await admin.aclose()
    await reviewer.aclose()


async def test_reviewer_claim_admin_reassign_and_my_queue_filter(tmp_path: Path) -> None:
    """审核员只能认领空任务, 管理员可改派/取消, 我的待办按可信身份过滤."""
    app = build_secure_app(tmp_path)
    admin, admin_csrf = await login_client(app, "admin")
    reviewer1, csrf1 = await login_client(app, "reviewer1")
    reviewer2, csrf2 = await login_client(app, "reviewer2")
    auditor, auditor_csrf = await login_client(app, "auditor")
    users = (await admin.get("/api/v1/auth/users")).json()
    ids = {item["username"]: item["id"] for item in users}
    created = await admin.post(
        "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": admin_csrf}
    )
    task_id = created.json()["id"]

    claimed = await reviewer1.put(
        f"/api/v1/listing-drafts/{task_id}/assignment",
        json={"assignee_user_id": ids["reviewer1"], "reason": "我来处理"},
        headers={"X-CSRF-Token": csrf1},
    )
    assert claimed.status_code == 200
    assert claimed.json()["assigned_reviewer_name"] == "审核一号"
    assert claimed.json()["history"][-1]["event_type"] == "assigned"

    steal = await reviewer2.put(
        f"/api/v1/listing-drafts/{task_id}/assignment",
        json={"assignee_user_id": ids["reviewer2"]},
        headers={"X-CSRF-Token": csrf2},
    )
    assert steal.status_code == 403
    forbidden_role = await auditor.put(
        f"/api/v1/listing-drafts/{task_id}/assignment",
        json={"assignee_user_id": ids["auditor"]},
        headers={"X-CSRF-Token": auditor_csrf},
    )
    assert forbidden_role.status_code == 403

    reassigned = await admin.put(
        f"/api/v1/listing-drafts/{task_id}/assignment",
        json={"assignee_user_id": ids["reviewer2"], "reason": "改派复核"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert reassigned.status_code == 200
    assert reassigned.json()["assigned_reviewer_id"] == ids["reviewer2"]
    my_queue = await reviewer2.get("/api/v1/listing-drafts", params={"assignment": "mine"})
    assert my_queue.json()["total"] == 1
    assert my_queue.json()["items"][0]["id"] == task_id

    released = await admin.put(
        f"/api/v1/listing-drafts/{task_id}/assignment",
        json={"assignee_user_id": None, "reason": "暂时无人处理"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert released.status_code == 200
    assert released.json()["assigned_reviewer_id"] is None
    assert released.json()["history"][-1]["event_type"] == "unassigned"
    for client in (admin, reviewer1, reviewer2, auditor):
        await client.aclose()


async def test_task_plan_requires_reviewer_permission_and_uses_trusted_actor(
    tmp_path: Path,
) -> None:
    """只有管理员/审核员可改计划, 写入历史的操作人必须来自登录会话."""
    app = build_secure_app(tmp_path)
    admin, admin_csrf = await login_client(app, "admin")
    reviewer, reviewer_csrf = await login_client(app, "reviewer1")
    operator, operator_csrf = await login_client(app, "operator")
    auditor, auditor_csrf = await login_client(app, "auditor")
    created = await admin.post(
        "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": admin_csrf}
    )
    task_id = created.json()["id"]
    due_at = (datetime.now(UTC) + timedelta(days=5)).replace(microsecond=0).isoformat()

    forbidden_operator = await operator.patch(
        f"/api/v1/listing-drafts/{task_id}/plan",
        json={"priority": "urgent"},
        headers={"X-CSRF-Token": operator_csrf},
    )
    forbidden_auditor = await auditor.patch(
        f"/api/v1/listing-drafts/{task_id}/plan",
        json={"priority": "urgent"},
        headers={"X-CSRF-Token": auditor_csrf},
    )
    missing_csrf = await reviewer.patch(
        f"/api/v1/listing-drafts/{task_id}/plan", json={"priority": "urgent"}
    )
    assert forbidden_operator.status_code == 403
    assert forbidden_auditor.status_code == 403
    assert missing_csrf.status_code == 403

    reviewer_update = await reviewer.patch(
        f"/api/v1/listing-drafts/{task_id}/plan",
        json={"priority": "high", "due_at": due_at},
        headers={"X-CSRF-Token": reviewer_csrf},
    )
    assert reviewer_update.status_code == 200
    event = reviewer_update.json()["history"][-1]
    assert event["event_type"] == "plan_updated"
    assert event["actor"] == "审核一号 (reviewer1)"
    assert event["old_priority"] == "normal"
    assert event["new_priority"] == "high"

    admin_update = await admin.patch(
        f"/api/v1/listing-drafts/{task_id}/plan",
        json={"priority": "urgent"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert admin_update.status_code == 200
    admin_event = admin_update.json()["history"][-1]
    assert admin_event["actor"] == "平台管理员 (admin)"
    assert admin_event["old_due_at"] is not None
    assert admin_event["new_due_at"] == admin_event["old_due_at"]

    audit = await admin.get(
        "/api/v1/audit-events", params={"event_type": "plan_updated", "limit": 100}
    )
    assert audit.json()["total"] == 2
    assert {item["actor"] for item in audit.json()["items"]} == {
        "审核一号 (reviewer1)",
        "平台管理员 (admin)",
    }
    for client in (admin, reviewer, operator, auditor):
        await client.aclose()


async def test_task_comments_parse_active_mentions_and_resolve_once(tmp_path: Path) -> None:
    """跟进备注只解析启用 @username, 协作者可解决一次且重复解决冲突."""
    app = build_secure_app(tmp_path)
    admin, csrf = await login_client(app, "admin")
    reviewer, reviewer_csrf = await login_client(app, "reviewer2")
    created = await admin.post(
        "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": csrf}
    )
    task_id = created.json()["id"]
    comment = await admin.post(
        f"/api/v1/listing-drafts/{task_id}/comments",
        json={"body": "@reviewer2 请确认包装清单, @unknown 不存在"},
        headers={"X-CSRF-Token": csrf},
    )
    assert comment.status_code == 200
    record = comment.json()["comments"][0]
    assert [item["username"] for item in record["mentions"]] == ["reviewer2"]
    assert record["author_name"] == "平台管理员"
    resolved = await reviewer.post(
        f"/api/v1/listing-drafts/{task_id}/comments/{record['id']}/resolve",
        json={"note": "已核对包装清单"},
        headers={"X-CSRF-Token": reviewer_csrf},
    )
    assert resolved.status_code == 200
    assert resolved.json()["comments"][0]["resolved_by_name"] == "审核二号"
    assert resolved.json()["comments"][0]["resolution_note"] == "已核对包装清单"
    repeated = await reviewer.post(
        f"/api/v1/listing-drafts/{task_id}/comments/{record['id']}/resolve",
        json={"note": "重复"},
        headers={"X-CSRF-Token": reviewer_csrf},
    )
    assert repeated.status_code == 409
    await admin.aclose()
    await reviewer.aclose()


async def test_personal_work_collects_assigned_tasks_and_unresolved_mentions(
    tmp_path: Path,
) -> None:
    """个人工作台只返回当前用户的分配任务和未解决 @ 线索, 并统计未分配总数."""
    app = build_secure_app(tmp_path)
    admin, csrf = await login_client(app, "admin")
    reviewer, reviewer_csrf = await login_client(app, "reviewer2")
    other, _ = await login_client(app, "reviewer1")
    users = (await admin.get("/api/v1/auth/users")).json()
    ids = {item["username"]: item["id"] for item in users}
    created = await admin.post(
        "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": csrf}
    )
    task_id = created.json()["id"]
    assigned = await admin.put(
        f"/api/v1/listing-drafts/{task_id}/assignment",
        json={"assignee_user_id": ids["reviewer2"]},
        headers={"X-CSRF-Token": csrf},
    )
    assert assigned.status_code == 200
    commented = await admin.post(
        f"/api/v1/listing-drafts/{task_id}/comments",
        json={"body": "@reviewer2 请核对包装清单"},
        headers={"X-CSRF-Token": csrf},
    )
    assert commented.status_code == 200
    work = (await reviewer.get("/api/v1/listing-drafts/workbench/my-work")).json()
    assert [item["task_id"] for item in work["assigned_tasks"]] == [task_id]
    assert len(work["unresolved_mentions"]) == 1
    assert work["unresolved_mentions"][0]["author_name"] == "平台管理员"
    other_work = (await other.get("/api/v1/listing-drafts/workbench/my-work")).json()
    assert other_work["assigned_tasks"] == []
    assert other_work["unresolved_mentions"] == []
    resolved = await reviewer.post(
        f"/api/v1/listing-drafts/{task_id}/comments/{work['unresolved_mentions'][0]['comment_id']}/resolve",
        json={"note": "已核对"},
        headers={"X-CSRF-Token": reviewer_csrf},
    )
    assert resolved.status_code == 200
    work_after = (await reviewer.get("/api/v1/listing-drafts/workbench/my-work")).json()
    assert work_after["unresolved_mentions"] == []
    for client in (admin, reviewer, other):
        await client.aclose()


async def test_personal_work_exposes_sla_counts_and_orders_risk_first(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """个人工作台返回逾期/紧急数量, 逾期任务排在未逾期紧急任务之前."""
    now = [datetime(2030, 1, 1, 9, 0, tzinfo=UTC)]
    monkeypatch.setattr(task_store_module, "_utc_now", lambda: now[0])
    app = build_secure_app(tmp_path)
    admin, csrf = await login_client(app, "admin")
    reviewer, reviewer_csrf = await login_client(app, "reviewer2")
    users = (await admin.get("/api/v1/auth/users")).json()
    reviewer_id = next(item["id"] for item in users if item["username"] == "reviewer2")

    task_ids: list[str] = []
    for _ in range(3):
        created = await admin.post(
            "/api/v1/listing-drafts",
            json={**SOURCE, "sku": f"SLA-AUTH-{len(task_ids) + 1}"},
            headers={"X-CSRF-Token": csrf},
        )
        task_ids.append(created.json()["id"])
        assigned = await admin.put(
            f"/api/v1/listing-drafts/{task_ids[-1]}/assignment",
            json={"assignee_user_id": reviewer_id},
            headers={"X-CSRF-Token": csrf},
        )
        assert assigned.status_code == 200

    for task_id, payload in (
        (
            task_ids[0],
            {"priority": "urgent", "due_at": "2030-01-01T09:20:00+00:00"},
        ),
        (
            task_ids[1],
            {"priority": "low", "due_at": "2030-01-01T09:10:00+00:00"},
        ),
        (task_ids[2], {"priority": "urgent"}),
    ):
        planned = await reviewer.patch(
            f"/api/v1/listing-drafts/{task_id}/plan",
            json=payload,
            headers={"X-CSRF-Token": reviewer_csrf},
        )
        assert planned.status_code == 200

    now[0] = datetime(2030, 1, 1, 9, 30, tzinfo=UTC)
    work = (await reviewer.get("/api/v1/listing-drafts/workbench/my-work")).json()

    assert work["overdue_tasks"] == 2
    assert work["urgent_tasks"] == 2
    assert [item["task_id"] for item in work["assigned_tasks"]] == [
        task_ids[0],
        task_ids[1],
        task_ids[2],
    ]
    assert work["assigned_tasks"][0]["priority"] == "urgent"
    assert work["assigned_tasks"][0]["is_overdue"] is True
    assert work["assigned_tasks"][2]["is_overdue"] is False
    await admin.aclose()
    await reviewer.aclose()


async def test_only_admin_can_triage_rule_feedback(tmp_path: Path) -> None:
    """审核人可提交反馈但不能决定规则去向, 管理员处置保留可信身份并进入审计."""
    app = build_secure_app(tmp_path)
    reviewer, reviewer_csrf = await login_client(app, "reviewer1")
    admin, admin_csrf = await login_client(app, "admin")
    auditor, _ = await login_client(app, "auditor")

    created = await reviewer.post(
        "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": reviewer_csrf}
    )
    assert created.status_code == 200
    task = created.json()
    issue_id = task["review"]["issues"][0]["id"]
    feedback = await reviewer.post(
        f"/api/v1/listing-drafts/{task['id']}/feedback/issues",
        json={
            "issue_id": issue_id,
            "classification": "false_positive",
            "note": "审核人认为该提示在商品语境中属于误报",
        },
        headers={"X-CSRF-Token": reviewer_csrf},
    )
    assert feedback.status_code == 200
    item = (await reviewer.get("/api/v1/rule-feedback")).json()["items"][0]
    path = f"/api/v1/rule-feedback/{item['feedback_kind']}/{item['feedback_id']}/dispositions"

    forbidden = await reviewer.post(
        path,
        json={"decision": "accepted", "note": "审核人无权决定规则调整"},
        headers={"X-CSRF-Token": reviewer_csrf},
    )
    assert forbidden.status_code == 403
    accepted = await admin.post(
        path,
        json={"decision": "accepted", "note": "管理员确认需要复核该误报依据"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert accepted.status_code == 200
    assert accepted.json()["latest_disposition"]["actor"] == "平台管理员 (admin)"
    assert (await auditor.get("/api/v1/rule-feedback")).status_code == 200
    audit = (await auditor.get("/api/v1/audit-events")).json()
    assert any(
        event["event_type"] == "rule_feedback_triaged" and event["actor"] == "平台管理员 (admin)"
        for event in audit["items"]
    )
    await reviewer.aclose()
    await admin.aclose()
    await auditor.aclose()
