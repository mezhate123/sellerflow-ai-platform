"""认证与权限测试: 验证可信身份、Cookie 会话、CSRF、角色矩阵和审批分离."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

import sellerflow.listing.task_store as task_store_module
from sellerflow.auth.models import Role, SessionGrant, UserUpdateRequest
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
NEW_PASSWORD = "new-horse-battery-staple"
RESET_PASSWORD = "reset-horse-battery-staple"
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


async def create_secure_task(admin: httpx.AsyncClient, csrf: str, sku: str) -> dict[str, Any]:
    """用已登录管理员创建固定测试任务, 避免批量用例依赖外部模型或网络."""
    response = await admin.post(
        "/api/v1/listing-drafts",
        json={**SOURCE, "sku": sku},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    result: dict[str, Any] = response.json()
    return result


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


async def test_source_revision_requires_edit_permission_csrf_and_trusted_actor(
    tmp_path: Path,
) -> None:
    """资料更新派生仅审核员或管理员可执行, 写请求校验 CSRF 并忽略伪造操作人字段."""
    app = build_secure_app(tmp_path)
    reviewer, csrf = await login_client(app, "reviewer1")
    operator, operator_csrf = await login_client(app, "operator")
    auditor, auditor_csrf = await login_client(app, "auditor")
    created = await reviewer.post(
        "/api/v1/listing-drafts", json=SOURCE, headers={"X-CSRF-Token": csrf}
    )
    assert created.status_code == 200
    task_id = created.json()["id"]
    payload = {
        "reason": "供应商补充包装清单",
        "product_name": "权限测试保温杯 升级款",
        "source_text": SOURCE["source_text"] + "\n包装清单: 1 个杯体",
    }
    path = f"/api/v1/listing-drafts/{task_id}/source-revisions"

    missing_csrf = await reviewer.post(path, json=payload)
    assert missing_csrf.status_code == 403
    assert missing_csrf.json()["detail"] == "CSRF 校验失败, 请刷新会话后重试"
    assert (
        await operator.post(path, json=payload, headers={"X-CSRF-Token": operator_csrf})
    ).status_code == 403
    assert (
        await auditor.post(path, json=payload, headers={"X-CSRF-Token": auditor_csrf})
    ).status_code == 403
    forged = await reviewer.post(
        path,
        json={**payload, "actor": "伪造管理员"},
        headers={"X-CSRF-Token": csrf},
    )
    assert forged.status_code == 422

    derived = await reviewer.post(path, json=payload, headers={"X-CSRF-Token": csrf})
    assert derived.status_code == 200
    created_event = derived.json()["history"][0]
    assert created_event["actor"] == "审核一号 (reviewer1)"
    assert created_event["revision_of_task_id"] == task_id
    assert created_event["revision_kind"] == "source_update"
    for client in (reviewer, operator, auditor):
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


async def test_user_changes_own_password_revokes_all_sessions_and_audits_without_secrets(
    tmp_path: Path,
) -> None:
    """本人改密后旧密码失效、全部会话撤销, 审计只留操作人、目标和固定原因."""
    app = build_secure_app(tmp_path)
    admin, _ = await login_client(app, "admin")
    reviewer_one, csrf_one = await login_client(app, "reviewer1")
    reviewer_two, _ = await login_client(app, "reviewer1")
    users = (await admin.get("/api/v1/auth/users")).json()
    reviewer_id = next(item["id"] for item in users if item["username"] == "reviewer1")

    changed = await reviewer_one.post(
        "/api/v1/auth/change-password",
        json={"current_password": USER_PASSWORD, "new_password": NEW_PASSWORD},
        headers={"X-CSRF-Token": csrf_one},
    )

    assert changed.status_code == 200
    assert changed.json() == {"message": "密码已修改, 请使用新密码重新登录"}
    assert USER_PASSWORD not in changed.text
    assert NEW_PASSWORD not in changed.text
    assert (await reviewer_one.get("/api/v1/auth/session")).status_code == 401
    assert (await reviewer_two.get("/api/v1/auth/session")).status_code == 401

    connection = sqlite3.connect(tmp_path / "auth-test.db")
    active_sessions = connection.execute(
        "SELECT COUNT(*) FROM auth_sessions WHERE user_id = ? AND revoked_at IS NULL",
        (reviewer_id,),
    ).fetchone()[0]
    password_hash = connection.execute(
        "SELECT password_hash FROM auth_users WHERE id = ?", (reviewer_id,)
    ).fetchone()[0]
    audit_row = connection.execute(
        "SELECT event_type, actor, target_username, detail FROM auth_events "
        "WHERE event_type = 'password_changed'"
    ).fetchone()
    connection.close()
    assert active_sessions == 0
    assert password_hash.startswith("scrypt$")
    assert NEW_PASSWORD not in password_hash
    assert USER_PASSWORD not in password_hash
    assert audit_row == (
        "password_changed",
        "审核一号 (reviewer1)",
        "reviewer1",
        "用户自助修改本地密码; 已撤销全部会话并清除登录失败锁定",
    )

    anonymous = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    old_login = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": USER_PASSWORD}
    )
    new_login = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": NEW_PASSWORD}
    )
    await anonymous.aclose()
    assert old_login.status_code == 401
    assert new_login.status_code == 200

    audit = await admin.get(
        "/api/v1/audit-events",
        params={"domain": "auth", "event_type": "password_changed"},
    )
    item = audit.json()["items"][0]
    assert item["summary"] == "用户修改密码"
    assert item["actor"] == "审核一号 (reviewer1)"
    assert item["resource_name"] == "审核一号"
    assert "自助修改本地密码" in item["detail"]
    assert all(
        secret not in str(item) for secret in (USER_PASSWORD, NEW_PASSWORD, password_hash, csrf_one)
    )
    await admin.aclose()
    await reviewer_one.aclose()
    await reviewer_two.aclose()


async def test_self_password_change_rejects_wrong_weak_same_and_missing_csrf(
    tmp_path: Path,
) -> None:
    """自助改密必须校验当前密码、强度和不同值; 失败不撤销会话或产生成功审计."""
    app = build_secure_app(tmp_path)
    reviewer, csrf = await login_client(app, "reviewer1")

    wrong_current = await reviewer.post(
        "/api/v1/auth/change-password",
        json={"current_password": "wrong-current-password", "new_password": NEW_PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert wrong_current.status_code == 400
    assert wrong_current.json()["detail"] == "当前密码不正确"
    assert (await reviewer.get("/api/v1/auth/session")).status_code == 200

    same = await reviewer.post(
        "/api/v1/auth/change-password",
        json={"current_password": USER_PASSWORD, "new_password": USER_PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert same.status_code == 422
    assert "不能与当前密码相同" in str(same.json())
    short = await reviewer.post(
        "/api/v1/auth/change-password",
        json={"current_password": USER_PASSWORD, "new_password": "too-short"},
        headers={"X-CSRF-Token": csrf},
    )
    assert short.status_code == 422
    assert "12 到 128" in str(short.json())
    blank = await reviewer.post(
        "/api/v1/auth/change-password",
        json={"current_password": USER_PASSWORD, "new_password": "            "},
        headers={"X-CSRF-Token": csrf},
    )
    assert blank.status_code == 422
    assert "不能全部为空白" in str(blank.json())
    missing_csrf = await reviewer.post(
        "/api/v1/auth/change-password",
        json={"current_password": USER_PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert missing_csrf.status_code == 403
    assert (await reviewer.get("/api/v1/auth/session")).status_code == 200

    old_login = await reviewer.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": USER_PASSWORD}
    )
    assert old_login.status_code == 200
    await reviewer.aclose()


async def test_self_password_change_clears_only_target_account_login_lock(
    tmp_path: Path,
) -> None:
    """本人改密清除自己跨来源失败锁定, 不把其他账号的锁定当作代价."""
    app = build_secure_app(tmp_path)
    reviewer, csrf = await login_client(app, "reviewer1")
    anonymous = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    for attempt in range(1, 6):
        failure = await anonymous.post(
            "/api/v1/auth/login", json={"username": "reviewer1", "password": "wrong-password"}
        )
        assert failure.status_code == (429 if attempt == 5 else 401)
    for attempt in range(1, 6):
        other_failure = await anonymous.post(
            "/api/v1/auth/login", json={"username": "reviewer2", "password": "wrong-password"}
        )
        assert other_failure.status_code == (429 if attempt == 5 else 401)

    changed = await reviewer.post(
        "/api/v1/auth/change-password",
        json={"current_password": USER_PASSWORD, "new_password": NEW_PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert changed.status_code == 200
    still_locked_other = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer2", "password": USER_PASSWORD}
    )
    old_after_change = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": USER_PASSWORD}
    )
    new_login = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": NEW_PASSWORD}
    )
    assert still_locked_other.status_code == 429
    assert old_after_change.status_code == 401
    assert new_login.status_code == 200
    await anonymous.aclose()
    await reviewer.aclose()


async def test_admin_reset_revokes_target_sessions_clears_lock_and_audits_reason(
    tmp_path: Path,
) -> None:
    """管理员可重置他人密码, 目标旧会话失效且旧锁定清除, 新密码可登录."""
    app = build_secure_app(tmp_path)
    admin, admin_csrf = await login_client(app, "admin")
    target_one, _ = await login_client(app, "reviewer1")
    target_two, _ = await login_client(app, "reviewer1")
    reviewer, reviewer_csrf = await login_client(app, "reviewer2")
    users = (await admin.get("/api/v1/auth/users")).json()
    target_id = next(item["id"] for item in users if item["username"] == "reviewer1")
    reason = "用户忘记密码, 已完成线下身份核验"
    reset_payload = {"new_password": RESET_PASSWORD, "reason": reason}

    forbidden = await reviewer.post(
        f"/api/v1/auth/users/{target_id}/reset-password",
        json=reset_payload,
        headers={"X-CSRF-Token": reviewer_csrf},
    )
    missing_csrf = await admin.post(
        f"/api/v1/auth/users/{target_id}/reset-password", json=reset_payload
    )
    assert forbidden.status_code == 403
    assert missing_csrf.status_code == 403

    anonymous = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    for attempt in range(1, 6):
        failure = await anonymous.post(
            "/api/v1/auth/login", json={"username": "reviewer1", "password": "wrong-password"}
        )
        assert failure.status_code == (429 if attempt == 5 else 401)

    reset = await admin.post(
        f"/api/v1/auth/users/{target_id}/reset-password",
        json=reset_payload,
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert reset.status_code == 200
    assert RESET_PASSWORD not in reset.text
    assert USER_PASSWORD not in reset.text
    assert "全部会话已撤销并清除失败锁定" in reset.json()["message"]
    assert (await target_one.get("/api/v1/auth/session")).status_code == 401
    assert (await target_two.get("/api/v1/auth/session")).status_code == 401

    old_login = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": USER_PASSWORD}
    )
    new_login = await anonymous.post(
        "/api/v1/auth/login", json={"username": "reviewer1", "password": RESET_PASSWORD}
    )
    assert old_login.status_code == 401
    assert new_login.status_code == 200

    updated_users = await admin.get("/api/v1/auth/users")
    target = next(item for item in updated_users.json() if item["id"] == target_id)
    assert target["active"] is True
    assert target["role"] == "reviewer"
    audit = await admin.get(
        "/api/v1/audit-events",
        params={"domain": "auth", "event_type": "password_reset"},
    )
    item = audit.json()["items"][0]
    assert item["summary"] == "管理员重置密码"
    assert item["actor"] == "平台管理员 (admin)"
    assert item["resource_name"] == "审核一号"
    assert reason in item["detail"]
    assert all(
        secret not in str(item)
        for secret in (USER_PASSWORD, RESET_PASSWORD, admin_csrf, reviewer_csrf)
    )
    await anonymous.aclose()
    for client in (admin, target_one, target_two, reviewer):
        await client.aclose()


async def test_admin_reset_boundaries_protect_self_reason_disabled_and_admin_count(
    tmp_path: Path,
) -> None:
    """管理员不能绕过当前密码自重置; 停用目标仍停用且最后管理员保护不被削弱."""
    app = build_secure_app(tmp_path)
    admin, csrf = await login_client(app, "admin")
    target, _ = await login_client(app, "reviewer1")
    users = (await admin.get("/api/v1/auth/users")).json()
    ids = {item["username"]: item["id"] for item in users}
    reset_url = f"/api/v1/auth/users/{ids['reviewer1']}/reset-password"

    self_reset = await admin.post(
        f"/api/v1/auth/users/{ids['admin']}/reset-password",
        json={"new_password": RESET_PASSWORD, "reason": "试图绕过当前密码"},
        headers={"X-CSRF-Token": csrf},
    )
    assert self_reset.status_code == 409
    assert "并验证当前密码" in self_reset.json()["detail"]
    assert (await admin.get("/api/v1/auth/session")).status_code == 200

    missing = await admin.post(
        "/api/v1/auth/users/not-exists/reset-password",
        json={"new_password": RESET_PASSWORD, "reason": "不存在账号"},
        headers={"X-CSRF-Token": csrf},
    )
    assert missing.status_code == 404
    blank_reason = await admin.post(
        reset_url,
        json={"new_password": RESET_PASSWORD, "reason": "   "},
        headers={"X-CSRF-Token": csrf},
    )
    short_password = await admin.post(
        reset_url,
        json={"new_password": "short", "reason": "用户忘记密码"},
        headers={"X-CSRF-Token": csrf},
    )
    same_password = await admin.post(
        reset_url,
        json={"new_password": USER_PASSWORD, "reason": "误填当前密码"},
        headers={"X-CSRF-Token": csrf},
    )
    assert blank_reason.status_code == 422
    assert "至少需要 2 个字符" in str(blank_reason.json())
    assert short_password.status_code == 422
    assert "12 到 128" in str(short_password.json())
    assert same_password.status_code == 422
    assert "不能与目标账号当前密码相同" in str(same_password.json())
    assert (await target.get("/api/v1/auth/session")).status_code == 200

    last_admin = await admin.patch(
        f"/api/v1/auth/users/{ids['admin']}",
        json={"active": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert last_admin.status_code == 409

    disabled = await admin.patch(
        f"/api/v1/auth/users/{ids['reviewer2']}",
        json={"active": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert disabled.status_code == 200
    reset_disabled = await admin.post(
        f"/api/v1/auth/users/{ids['reviewer2']}/reset-password",
        json={"new_password": RESET_PASSWORD, "reason": "停用账号预先重置"},
        headers={"X-CSRF-Token": csrf},
    )
    assert reset_disabled.status_code == 200
    assert "账号仍为停用状态" in reset_disabled.json()["message"]
    disabled_login = await target.post(
        "/api/v1/auth/login",
        json={"username": "reviewer2", "password": RESET_PASSWORD},
    )
    assert disabled_login.status_code == 401
    refreshed = await admin.get("/api/v1/auth/users")
    reviewer_two = next(item for item in refreshed.json() if item["username"] == "reviewer2")
    assert reviewer_two["active"] is False
    reenabled = await admin.patch(
        f"/api/v1/auth/users/{ids['reviewer2']}",
        json={"active": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert reenabled.status_code == 200
    enabled_login = await target.post(
        "/api/v1/auth/login",
        json={"username": "reviewer2", "password": RESET_PASSWORD},
    )
    assert enabled_login.status_code == 200
    await admin.aclose()
    await target.aclose()


def test_old_sqlite_login_attempt_table_gains_username_and_clears_unowned_locks(
    tmp_path: Path,
) -> None:
    """旧限流摘要无法归属账号, 升级补列时清空短期锁定而不触碰认证审计."""
    database = tmp_path / "legacy-auth.db"
    connection = sqlite3.connect(database)
    connection.execute(
        "CREATE TABLE auth_login_attempts (attempt_key TEXT PRIMARY KEY, "
        "failure_count INTEGER NOT NULL, first_failed_at TEXT NOT NULL, locked_until TEXT)"
    )
    connection.execute(
        "INSERT INTO auth_login_attempts VALUES ('legacy-key', 2, "
        "'2026-12-30T00:00:00+00:00', NULL)"
    )
    connection.commit()
    connection.close()

    AuthStore(database).ensure_schema()

    connection = sqlite3.connect(database)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(auth_login_attempts)")}
    remaining = connection.execute("SELECT COUNT(*) FROM auth_login_attempts").fetchone()[0]
    indexes = {row[1] for row in connection.execute("PRAGMA index_list(auth_login_attempts)")}
    connection.close()
    assert "username" in columns
    assert remaining == 0
    assert "idx_auth_login_attempts_username" in indexes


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


async def test_batch_assignment_supports_admin_and_reviewer_flows_with_trusted_actor(
    tmp_path: Path,
) -> None:
    """管理员和审核员可批量调整负责人, 内容不变且每项只追加一条可信审计事件."""
    app = build_secure_app(tmp_path)
    admin, admin_csrf = await login_client(app, "admin")
    reviewer1, reviewer1_csrf = await login_client(app, "reviewer1")
    reviewer2, reviewer2_csrf = await login_client(app, "reviewer2")
    users = (await admin.get("/api/v1/auth/users")).json()
    ids = {item["username"]: item["id"] for item in users}

    first = await create_secure_task(admin, admin_csrf, "AUTH-BATCH-01")
    second = await create_secure_task(admin, admin_csrf, "AUTH-BATCH-02")
    third = await create_secure_task(admin, admin_csrf, "AUTH-BATCH-03")
    returned = await create_secure_task(admin, admin_csrf, "AUTH-BATCH-04")
    returned_review = await admin.post(
        f"/api/v1/listing-drafts/{returned['id']}/review",
        json={"action": "return", "reviewer_name": "管理员", "comment": "退回补充资料"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert returned_review.status_code == 200
    task_ids = (first["id"], second["id"], third["id"], returned["id"])

    # 保存批次前快照; 成功调整后只允许负责人字段、更新时间和历史变化.
    initial: dict[str, dict[str, Any]] = {}
    for task_id in task_ids:
        detail = await admin.get(f"/api/v1/listing-drafts/{task_id}")
        assert detail.status_code == 200
        initial[task_id] = detail.json()
    content_fields = (
        "source",
        "facts",
        "draft",
        "review",
        "original_draft",
        "original_review",
        "generator_model",
        "current_version",
        "approved_version",
        "status",
        "priority",
        "due_at",
        "reviewer_name",
        "reviewed_at",
        "review_comment",
    )

    assigned = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": [returned["id"], first["id"]],
            "assignee_user_id": ids["reviewer1"],
            "reason": "批量分配首轮审核",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert assigned.status_code == 200
    assigned_body = assigned.json()
    assert assigned_body["updated_count"] == 2
    assert [item["id"] for item in assigned_body["items"]] == [
        returned["id"],
        first["id"],
    ]
    for item in assigned_body["items"]:
        baseline = initial[item["id"]]
        for field in content_fields:
            assert item[field] == baseline[field]
        assert item["assigned_reviewer_id"] == ids["reviewer1"]
        assert item["assigned_reviewer_name"] == "审核一号"
        assert item["assigned_by"] == "平台管理员 (admin)"
        assert len(item["history"]) == len(baseline["history"]) + 1
        event = item["history"][-1]
        assert event["event_type"] == "assigned"
        assert event["actor"] == "平台管理员 (admin)"
        assert event["assignee_user_id"] == ids["reviewer1"]
        assert event["assignee_name"] == "审核一号"

    # 请求体不能伪造操作人; 被拒绝的批次连负责人和历史都不能变化.
    forged_actor = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": [first["id"]],
            "assignee_user_id": None,
            "actor": "伪造管理员",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert forged_actor.status_code == 422
    after_forged = (await admin.get(f"/api/v1/listing-drafts/{first['id']}")).json()
    assert after_forged["assigned_reviewer_id"] == ids["reviewer1"]
    assert len(after_forged["history"]) == len(initial[first["id"]]["history"]) + 1

    admin_unassigned = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": [first["id"], returned["id"]],
            "assignee_user_id": None,
            "reason": "管理员批量收回",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert admin_unassigned.status_code == 200
    assert admin_unassigned.json()["updated_count"] == 2
    assert [item["id"] for item in admin_unassigned.json()["items"]] == [
        first["id"],
        returned["id"],
    ]
    for item in admin_unassigned.json()["items"]:
        baseline = initial[item["id"]]
        for field in content_fields:
            assert item[field] == baseline[field]
        assert item["assigned_reviewer_id"] is None
        assert item["assigned_reviewer_name"] is None
        assert item["assigned_by"] is None
        assert item["history"][-1]["event_type"] == "unassigned"
        assert item["history"][-1]["actor"] == "平台管理员 (admin)"

    reviewer_claimed = await reviewer1.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": [returned["id"], second["id"]],
            "assignee_user_id": ids["reviewer1"],
            "reason": "审核员批量认领",
        },
        headers={"X-CSRF-Token": reviewer1_csrf},
    )
    assert reviewer_claimed.status_code == 200
    assert [item["id"] for item in reviewer_claimed.json()["items"]] == [
        returned["id"],
        second["id"],
    ]
    for item in reviewer_claimed.json()["items"]:
        assert item["assigned_reviewer_id"] == ids["reviewer1"]
        assert item["history"][-1]["event_type"] == "assigned"
        assert item["history"][-1]["actor"] == "审核一号 (reviewer1)"

    admin_reassigned = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": [second["id"], returned["id"]],
            "assignee_user_id": ids["reviewer2"],
            "reason": "管理员批量改派",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert admin_reassigned.status_code == 200
    assert all(
        item["assigned_reviewer_id"] == ids["reviewer2"]
        for item in admin_reassigned.json()["items"]
    )

    reviewer_released = await reviewer2.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": [returned["id"], second["id"]],
            "assignee_user_id": None,
            "reason": "审核员批量释放",
        },
        headers={"X-CSRF-Token": reviewer2_csrf},
    )
    assert reviewer_released.status_code == 200
    assert [item["id"] for item in reviewer_released.json()["items"]] == [
        returned["id"],
        second["id"],
    ]
    for item in reviewer_released.json()["items"]:
        baseline = initial[item["id"]]
        for field in content_fields:
            assert item[field] == baseline[field]
        assert item["assigned_reviewer_id"] is None
        assert item["history"][-1]["event_type"] == "unassigned"
        assert item["history"][-1]["actor"] == "审核二号 (reviewer2)"

    # 汇总核对每个任务新增事件数与统一审计记录, 防止某次操作重复或漏写.
    expected_added = {
        first["id"]: 2,
        second["id"]: 3,
        third["id"]: 0,
        returned["id"]: 5,
    }
    for task_id, added in expected_added.items():
        detail = (await admin.get(f"/api/v1/listing-drafts/{task_id}")).json()
        assert len(detail["history"]) == len(initial[task_id]["history"]) + added

    assigned_audit = await admin.get(
        "/api/v1/audit-events", params={"event_type": "assigned", "limit": 100}
    )
    unassigned_audit = await admin.get(
        "/api/v1/audit-events", params={"event_type": "unassigned", "limit": 100}
    )
    assert assigned_audit.status_code == 200
    assert unassigned_audit.status_code == 200
    assert assigned_audit.json()["total"] == 6
    assert len(assigned_audit.json()["items"]) == 6
    assert unassigned_audit.json()["total"] == 4
    assert len(unassigned_audit.json()["items"]) == 4
    assert {item["actor"] for item in assigned_audit.json()["items"]} == {
        "平台管理员 (admin)",
        "审核一号 (reviewer1)",
    }
    assert {item["actor"] for item in unassigned_audit.json()["items"]} == {
        "平台管理员 (admin)",
        "审核二号 (reviewer2)",
    }
    for task_id, added in {first["id"]: 1, second["id"]: 2, returned["id"]: 3}.items():
        assert (
            sum(item["listing_task_id"] == task_id for item in assigned_audit.json()["items"])
            == added
        )
    for task_id, added in {first["id"]: 1, second["id"]: 1, returned["id"]: 2}.items():
        assert (
            sum(item["listing_task_id"] == task_id for item in unassigned_audit.json()["items"])
            == added
        )

    for client in (admin, reviewer1, reviewer2):
        await client.aclose()


async def test_batch_assignment_enforces_roles_ownership_and_assignee_rules(
    tmp_path: Path,
) -> None:
    """无审核权限、越权认领释放和非法目标账号都整批拒绝且不留部分更新."""
    app = build_secure_app(tmp_path)
    admin, admin_csrf = await login_client(app, "admin")
    reviewer1, reviewer1_csrf = await login_client(app, "reviewer1")
    operator, operator_csrf = await login_client(app, "operator")
    auditor, auditor_csrf = await login_client(app, "auditor")
    users = (await admin.get("/api/v1/auth/users")).json()
    ids = {item["username"]: item["id"] for item in users}

    first = await create_secure_task(admin, admin_csrf, "AUTH-OWN-01")
    second = await create_secure_task(admin, admin_csrf, "AUTH-OWN-02")
    third = await create_secure_task(admin, admin_csrf, "AUTH-OWN-03")
    for task_id, assignee in (
        (first["id"], ids["reviewer2"]),
        (third["id"], ids["reviewer1"]),
    ):
        assigned = await admin.post(
            "/api/v1/listing-drafts/batch-assignment",
            json={"task_ids": [task_id], "assignee_user_id": assignee},
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert assigned.status_code == 200

    checkpoint: dict[str, dict[str, Any]] = {}
    for task_id in (first["id"], second["id"], third["id"]):
        checkpoint[task_id] = (await admin.get(f"/api/v1/listing-drafts/{task_id}")).json()

    # 运营和审计没有审核权限, 在进入业务事务前即被认证依赖拒绝.
    forbidden_operator = await operator.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [second["id"]], "assignee_user_id": ids["operator"]},
        headers={"X-CSRF-Token": operator_csrf},
    )
    forbidden_auditor = await auditor.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [second["id"]], "assignee_user_id": ids["auditor"]},
        headers={"X-CSRF-Token": auditor_csrf},
    )
    assert forbidden_operator.status_code == 403
    assert forbidden_auditor.status_code == 403

    # 混入他人任务或未分配任务时整批拒绝, 不得先释放批次中的自有任务.
    mixed_claim = await reviewer1.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": [second["id"], first["id"]],
            "assignee_user_id": ids["reviewer1"],
        },
        headers={"X-CSRF-Token": reviewer1_csrf},
    )
    unassigned_release = await reviewer1.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [second["id"]], "assignee_user_id": None},
        headers={"X-CSRF-Token": reviewer1_csrf},
    )
    mixed_release = await reviewer1.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [third["id"], second["id"]], "assignee_user_id": None},
        headers={"X-CSRF-Token": reviewer1_csrf},
    )
    claim_other = await reviewer1.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [second["id"]], "assignee_user_id": ids["reviewer2"]},
        headers={"X-CSRF-Token": reviewer1_csrf},
    )
    assert mixed_claim.status_code == 403
    assert unassigned_release.status_code == 403
    assert mixed_release.status_code == 403
    assert claim_other.status_code == 403

    missing_target = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [second["id"]], "assignee_user_id": "missing-user"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    ineligible_target = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [second["id"]], "assignee_user_id": ids["operator"]},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert missing_target.status_code == 404
    assert ineligible_target.status_code == 422

    AuthStore(tmp_path / "auth-test.db").update_user(
        ids["reviewer2"],
        UserUpdateRequest(active=False),
        "测试管理员",
    )
    inactive_target = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [second["id"]], "assignee_user_id": ids["reviewer2"]},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert inactive_target.status_code == 404

    # 所有失败请求后逐项比对快照, 确保负责人和历史完全未变化.
    for task_id, original in checkpoint.items():
        current = (await admin.get(f"/api/v1/listing-drafts/{task_id}")).json()
        assert current["assigned_reviewer_id"] == original["assigned_reviewer_id"]
        assert current["history"] == original["history"]
    unassigned_audit = await admin.get(
        "/api/v1/audit-events", params={"event_type": "unassigned", "limit": 100}
    )
    assert unassigned_audit.json()["total"] == 0

    for client in (admin, reviewer1, operator, auditor):
        await client.aclose()


async def test_batch_assignment_validates_bounds_and_rolls_back_rejected_batches(
    tmp_path: Path,
) -> None:
    """接口覆盖 1 至 50 项边界, 并对非法、缺失、已批准和无变化批次整批回滚."""
    app = build_secure_app(tmp_path)
    admin, admin_csrf = await login_client(app, "admin")
    users = (await admin.get("/api/v1/auth/users")).json()
    ids = {item["username"]: item["id"] for item in users}

    pending_ids: list[str] = []
    for index in range(50):
        created = await create_secure_task(admin, admin_csrf, f"AUTH-BOUND-{index:02d}")
        pending_ids.append(created["id"])
    approved_task = await create_secure_task(admin, admin_csrf, "AUTH-BOUND-APPROVED")
    approved = await admin.post(
        f"/api/v1/listing-drafts/{approved_task['id']}/review",
        json={"action": "approve", "reviewer_name": "管理员", "comment": "批量测试定稿"},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert approved.status_code == 200

    invalid_payloads: list[dict[str, Any]] = [
        {"task_ids": []},
        {"task_ids": [pending_ids[0], pending_ids[0]]},
        {"task_ids": [f"not-found-{index}" for index in range(51)]},
        {"task_ids": ["   "], "assignee_user_id": None},
        {"task_ids": [pending_ids[0]], "assignee_user_id": "   "},
        {"task_ids": [pending_ids[0]], "reason": "超长原因" * 126},
        {"task_ids": "not-a-list", "assignee_user_id": None},
        {"task_ids": [pending_ids[0]], "actor": "伪造操作人"},
    ]
    for payload in invalid_payloads:
        response = await admin.post(
            "/api/v1/listing-drafts/batch-assignment",
            json=payload,
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert response.status_code == 422, payload

    # 单任务边界成功, 随后相同目标的重复调整必须整批返回冲突.
    one_item = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [pending_ids[0]], "assignee_user_id": ids["reviewer1"]},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert one_item.status_code == 200
    assert one_item.json()["updated_count"] == 1
    first_before_failure = (await admin.get(f"/api/v1/listing-drafts/{pending_ids[0]}")).json()
    no_change = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={"task_ids": [pending_ids[0]], "assignee_user_id": ids["reviewer1"]},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert no_change.status_code == 409
    first_after_failure = (await admin.get(f"/api/v1/listing-drafts/{pending_ids[0]}")).json()
    assert first_after_failure["assigned_reviewer_id"] == ids["reviewer1"]
    assert first_after_failure["history"] == first_before_failure["history"]

    # 混入不存在任务优先返回 404, 不更新同一批中的合法未分配任务.
    second_before_missing = (await admin.get(f"/api/v1/listing-drafts/{pending_ids[1]}")).json()
    missing = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": [pending_ids[1], "missing-task"],
            "assignee_user_id": ids["reviewer2"],
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert missing.status_code == 404
    second_after_missing = (await admin.get(f"/api/v1/listing-drafts/{pending_ids[1]}")).json()
    assert second_after_missing["assigned_reviewer_id"] is None
    assert second_after_missing["history"] == second_before_missing["history"]

    # 混入已批准任务时返回 409, 其他合法任务也不能先被分配或写入事件.
    approved_before = (await admin.get(f"/api/v1/listing-drafts/{approved_task['id']}")).json()
    mixed_approved = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": [pending_ids[1], approved_task["id"]],
            "assignee_user_id": ids["reviewer1"],
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert mixed_approved.status_code == 409
    approved_after = (await admin.get(f"/api/v1/listing-drafts/{approved_task['id']}")).json()
    second_after_approved = (await admin.get(f"/api/v1/listing-drafts/{pending_ids[1]}")).json()
    assert approved_after["assigned_reviewer_id"] is None
    assert approved_after["history"] == approved_before["history"]
    assert second_after_approved["assigned_reviewer_id"] is None
    assert second_after_approved["history"] == second_before_missing["history"]

    # 50 项刚好达到上限; 首项从审核一号改派给审核二号, 其余从未分配改为审核二号.
    boundary = await admin.post(
        "/api/v1/listing-drafts/batch-assignment",
        json={
            "task_ids": pending_ids,
            "assignee_user_id": ids["reviewer2"],
            "reason": "达到批量上限的整批分配",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert boundary.status_code == 200
    boundary_body = boundary.json()
    assert boundary_body["updated_count"] == 50
    assert [item["id"] for item in boundary_body["items"]] == pending_ids
    assert all(
        item["assigned_reviewer_id"] == ids["reviewer2"]
        and item["history"][-1]["event_type"] == "assigned"
        for item in boundary_body["items"]
    )

    await admin.aclose()


async def test_batch_reopen_requires_review_permission_csrf_and_trusted_actor(
    tmp_path: Path,
) -> None:
    """匿名、无审核权限、缺 CSRF 和伪造操作人均被拒绝, 成功时记录可信账号."""
    app = build_secure_app(tmp_path)
    anonymous = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    )
    admin, admin_csrf = await login_client(app, "admin")
    reviewer, reviewer_csrf = await login_client(app, "reviewer1")
    operator, operator_csrf = await login_client(app, "operator")
    auditor, auditor_csrf = await login_client(app, "auditor")

    returned_tasks: list[dict[str, Any]] = []
    for sku in ("AUTH-REOPEN-01", "AUTH-REOPEN-02", "AUTH-REOPEN-03"):
        created = await create_secure_task(admin, admin_csrf, sku)
        returned = await admin.post(
            f"/api/v1/listing-drafts/{created['id']}/review",
            json={
                "action": "return",
                "reviewer_name": "管理员",
                "comment": "等待批量重开权限验证",
            },
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert returned.status_code == 200
        returned_tasks.append(returned.json())

    payload = {
        "task_ids": [returned_tasks[0]["id"], returned_tasks[1]["id"]],
        "reason": "复核资料后重新修订",
    }
    anonymous_response = await anonymous.post("/api/v1/listing-drafts/batch-reopen", json=payload)
    assert anonymous_response.status_code == 401

    operator_response = await operator.post(
        "/api/v1/listing-drafts/batch-reopen",
        json=payload,
        headers={"X-CSRF-Token": operator_csrf},
    )
    auditor_response = await auditor.post(
        "/api/v1/listing-drafts/batch-reopen",
        json=payload,
        headers={"X-CSRF-Token": auditor_csrf},
    )
    assert operator_response.status_code == 403
    assert auditor_response.status_code == 403

    missing_csrf = await reviewer.post("/api/v1/listing-drafts/batch-reopen", json=payload)
    assert missing_csrf.status_code == 403
    assert missing_csrf.json()["detail"] == "CSRF 校验失败, 请刷新会话后重试"

    forged_actor = await reviewer.post(
        "/api/v1/listing-drafts/batch-reopen",
        json={**payload, "actor": "伪造管理员"},
        headers={"X-CSRF-Token": reviewer_csrf},
    )
    assert forged_actor.status_code == 422

    unchanged = await admin.get(f"/api/v1/listing-drafts/{returned_tasks[0]['id']}")
    assert unchanged.json()["status"] == "returned"
    assert unchanged.json()["history"] == returned_tasks[0]["history"]

    reviewer_reopened = await reviewer.post(
        "/api/v1/listing-drafts/batch-reopen",
        json=payload,
        headers={"X-CSRF-Token": reviewer_csrf},
    )
    assert reviewer_reopened.status_code == 200
    reviewer_body = reviewer_reopened.json()
    assert reviewer_body["updated_count"] == 2
    assert [item["id"] for item in reviewer_body["items"]] == payload["task_ids"]
    assert all(
        item["history"][-1]["actor"] == "审核一号 (reviewer1)"
        and item["history"][-1]["event_type"] == "reopened"
        for item in reviewer_body["items"]
    )

    admin_reopened = await admin.post(
        "/api/v1/listing-drafts/batch-reopen",
        json={
            "task_ids": [returned_tasks[2]["id"]],
            "reason": "管理员补充复核",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert admin_reopened.status_code == 200
    assert admin_reopened.json()["items"][0]["history"][-1]["actor"] == ("平台管理员 (admin)")

    for client in (anonymous, admin, reviewer, operator, auditor):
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
