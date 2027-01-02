"""登录会话管理测试: 验证活动会话列表、定向与批量撤销、权限边界、只读和审计."""

import hashlib
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

import sellerflow.auth.store as auth_store_module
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

USER_PASSWORD = "correct-horse-battery-staple"
SESSION_COOKIE = "sellerflow_session"


class FakeGenerator:
    """返回可核验固定草稿, 让会话管理测试不调用外部模型."""

    @property
    def model_name(self) -> str:
        """返回固定模型名称."""
        return "auth-sessions-fake-model"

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


def build_secure_app(tmp_path: Path) -> tuple[Any, Path]:
    """构造默认开启认证的应用并创建四种角色账号, 返回应用与数据库路径."""
    database = tmp_path / "auth-sessions-test.db"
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
    return app, database


async def login_client(
    app: Any,
    username: str,
    *,
    raise_app_exceptions: bool = True,
) -> tuple[httpx.AsyncClient, str]:
    """登录并返回携带 Cookie 的独立浏览器客户端与 CSRF 令牌."""
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    response = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": USER_PASSWORD},
    )
    assert response.status_code == 200
    return client, str(response.json()["csrf_token"])


def session_token(client: httpx.AsyncClient) -> str:
    """读取测试浏览器 Cookie 中的原始会话令牌, 仅用于派生公开编号与敏感排除断言."""
    token = client.cookies.get(SESSION_COOKIE)
    assert token is not None
    return token


def public_session_id(token: str) -> str:
    """按后端二次派生规则计算公开会话编号, 避免测试直接暴露数据库摘要."""
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return hashlib.sha256(f"sellerflow:auth-session:{token_hash}".encode()).hexdigest()[:32]


def snapshot_auth_tables(database: Path) -> dict[str, list[tuple[Any, ...]]]:
    """读取认证相关表完整行快照, 用于断言只读请求前后没有任何写入."""
    queries = {
        "auth_users": "SELECT * FROM auth_users ORDER BY id",
        "auth_sessions": "SELECT * FROM auth_sessions ORDER BY token_hash",
        "auth_events": "SELECT * FROM auth_events ORDER BY id",
        "auth_login_attempts": "SELECT * FROM auth_login_attempts ORDER BY attempt_key",
    }
    connection = sqlite3.connect(database)
    try:
        return {table: connection.execute(query).fetchall() for table, query in queries.items()}
    finally:
        connection.close()


def count_auth_events(database: Path, event_type: str) -> int:
    """统计指定认证事件数量, 用于断言失败路径和幂等路径不追加审计."""
    connection = sqlite3.connect(database)
    try:
        row = connection.execute(
            "SELECT COUNT(*) FROM auth_events WHERE event_type = ?",
            (event_type,),
        ).fetchone()
    finally:
        connection.close()
    assert row is not None
    return int(row[0])


def expire_session_row(database: Path, token: str) -> None:
    """把指定会话直接改为已过期, 用于验证过期目标按不存在处理."""
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    connection = sqlite3.connect(database)
    try:
        connection.execute(
            "UPDATE auth_sessions SET expires_at = ? WHERE token_hash = ?",
            ((datetime.now(UTC) - timedelta(minutes=5)).isoformat(), token_hash),
        )
        connection.commit()
    finally:
        connection.close()


async def test_session_list_is_read_only_sorted_and_excludes_sensitive_material(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """会话列表只读、按创建时间倒序和编号正序返回, 排除无效会话与令牌材料."""
    app, database = build_secure_app(tmp_path)
    clock = [datetime(2031, 1, 1, 8, 0, tzinfo=UTC)]
    monkeypatch.setattr(auth_store_module, "_now", lambda: clock[0])

    client_a, csrf_a = await login_client(app, "reviewer1")
    clock[0] = datetime(2031, 1, 1, 8, 1, tzinfo=UTC)
    client_b, _ = await login_client(app, "reviewer1")
    client_c, _ = await login_client(app, "reviewer1")
    clock[0] = datetime(2031, 1, 1, 8, 2, tzinfo=UTC)
    client_d, _ = await login_client(app, "reviewer1")
    other_user, _ = await login_client(app, "reviewer2")
    revoked_client, _ = await login_client(app, "reviewer1")
    revoked_token = session_token(revoked_client)

    store = AuthStore(database)
    store.revoke_session(revoked_token)
    reviewer = next(item for item in store.list_users() if item.username == "reviewer1")
    # 过期会话直接写入存储层, 证明列表按有效期过滤而不是依赖创建时清理.
    store.create_session(reviewer, ttl_seconds=-5)

    tokens = [
        session_token(client)
        for client in (client_a, client_b, client_c, client_d, revoked_client, other_user)
    ]
    token_hashes = [hashlib.sha256(token.encode("utf-8")).hexdigest() for token in tokens]
    original_connection = auth_store_module.database_connection
    read_only_flags: list[bool] = []

    def guarded_connection(target: Any, *, read_only: bool = False) -> Any:
        """记录会话列表请求使用的连接只读标记, 确保鉴权与列表都不写库."""
        read_only_flags.append(read_only)
        assert read_only is True
        return original_connection(target, read_only=read_only)

    monkeypatch.setattr(auth_store_module, "database_connection", guarded_connection)
    before = snapshot_auth_tables(database)
    response = await client_a.get("/api/v1/auth/sessions")
    after = snapshot_auth_tables(database)

    assert response.status_code == 200
    assert read_only_flags == [True, True]
    assert before == after

    items = response.json()
    assert [item["session_id"] for item in items] == [
        public_session_id(session_token(client_d)),
        *sorted(
            [
                public_session_id(session_token(client_b)),
                public_session_id(session_token(client_c)),
            ]
        ),
        public_session_id(session_token(client_a)),
    ]
    assert [item["is_current"] for item in items] == [False, False, False, True]
    assert all(
        set(item) == {"session_id", "created_at", "expires_at", "is_current"} for item in items
    )
    assert datetime.fromisoformat(str(items[0]["created_at"])) == datetime(
        2031, 1, 1, 8, 2, tzinfo=UTC
    )
    assert datetime.fromisoformat(str(items[0]["expires_at"])) == datetime(
        2031, 1, 1, 20, 2, tzinfo=UTC
    )

    raw_text = response.text
    assert "csrf" not in raw_text.lower()
    assert "token" not in raw_text.lower()
    assert "cookie" not in raw_text.lower()
    assert "authorization" not in raw_text.lower()
    assert str(database) not in raw_text
    for secret in [*tokens, *token_hashes, csrf_a]:
        assert secret not in raw_text
    for item in items:
        assert item["session_id"] not in tokens
        assert item["session_id"] not in token_hashes

    for client in (client_a, client_b, client_c, client_d, other_user, revoked_client):
        await client.aclose()


async def test_revoke_single_session_invalidates_target_and_writes_fixed_audit(
    tmp_path: Path,
) -> None:
    """撤销指定会话后目标浏览器返回 401, 当前会话保持有效并写入固定中文审计."""
    app, database = build_secure_app(tmp_path)
    client_a, csrf_a = await login_client(app, "reviewer1")
    client_b, csrf_b = await login_client(app, "reviewer1")
    auditor, _ = await login_client(app, "auditor")
    target_token = session_token(client_b)
    target_id = public_session_id(target_token)

    assert (await client_b.get("/api/v1/auth/session")).status_code == 200

    listed = await client_a.get("/api/v1/auth/sessions")
    assert listed.status_code == 200
    listed_items = listed.json()
    assert {item["session_id"] for item in listed_items} == {
        public_session_id(session_token(client_a)),
        target_id,
    }
    assert sum(1 for item in listed_items if item["is_current"]) == 1

    revoked = await client_a.delete(
        f"/api/v1/auth/sessions/{target_id}",
        headers={"X-CSRF-Token": csrf_a},
    )
    assert revoked.status_code == 200
    assert revoked.json() == {"message": "登录会话已撤销", "revoked_count": 1}
    assert (await client_b.get("/api/v1/auth/session")).status_code == 401
    assert (await client_a.get("/api/v1/auth/session")).status_code == 200

    audit = await auditor.get(
        "/api/v1/audit-events",
        params={"domain": "auth", "event_type": "session_revoked", "limit": 100},
    )
    assert audit.status_code == 200
    events = audit.json()["items"]
    assert len(events) == 1
    assert events[0]["actor"] == "审核一号 (reviewer1)"
    assert events[0]["summary"] == "撤销登录会话"
    assert events[0]["detail"] == "用户主动撤销指定登录会话"
    assert count_auth_events(database, "session_revoked") == 1
    for secret in (target_token, session_token(client_a), csrf_a, csrf_b):
        assert secret not in audit.text
        assert secret not in revoked.text

    for client in (client_a, client_b, auditor):
        await client.aclose()


async def test_revoke_other_sessions_is_idempotent_and_keeps_current_csrf(
    tmp_path: Path,
) -> None:
    """批量撤销保留当前会话与其他账号, 重复调用返回零且不追加审计."""
    app, database = build_secure_app(tmp_path)
    client_a, csrf_a = await login_client(app, "reviewer1")
    client_b, _ = await login_client(app, "reviewer1")
    client_c, _ = await login_client(app, "reviewer1")
    other_user, _ = await login_client(app, "reviewer2")
    auditor, _ = await login_client(app, "auditor")

    first = await client_a.post(
        "/api/v1/auth/sessions/revoke-others",
        headers={"X-CSRF-Token": csrf_a},
    )
    assert first.status_code == 200
    assert first.json() == {"message": "已撤销其他全部活动会话", "revoked_count": 2}
    assert (await client_b.get("/api/v1/auth/session")).status_code == 401
    assert (await client_c.get("/api/v1/auth/session")).status_code == 401
    assert (await client_a.get("/api/v1/auth/session")).status_code == 200
    assert (await other_user.get("/api/v1/auth/session")).status_code == 200

    # 复用同一 CSRF 再次调用成功, 证明撤销其他会话不会清除当前会话凭据.
    second = await client_a.post(
        "/api/v1/auth/sessions/revoke-others",
        headers={"X-CSRF-Token": csrf_a},
    )
    assert second.status_code == 200
    assert second.json() == {"message": "已撤销其他全部活动会话", "revoked_count": 0}
    assert count_auth_events(database, "other_sessions_revoked") == 1

    audit = await auditor.get(
        "/api/v1/audit-events",
        params={"domain": "auth", "event_type": "other_sessions_revoked", "limit": 100},
    )
    assert audit.status_code == 200
    events = audit.json()["items"]
    assert len(events) == 1
    assert events[0]["summary"] == "撤销其他登录会话"
    assert events[0]["detail"] == "用户主动撤销其他全部登录会话"

    for client in (client_a, client_b, client_c, other_user, auditor):
        await client.aclose()


async def test_revoke_session_rejects_current_cross_user_expired_and_invalid_targets(
    tmp_path: Path,
) -> None:
    """当前会话返回 409, 无效目标统一 404, 非法编号 422 且失败路径不写审计."""
    app, database = build_secure_app(tmp_path)
    client_a, csrf_a = await login_client(app, "reviewer1")
    client_b, _ = await login_client(app, "reviewer1")
    other_user, _ = await login_client(app, "reviewer2")
    expired_client, _ = await login_client(app, "reviewer1")

    current_id = public_session_id(session_token(client_a))
    target_id = public_session_id(session_token(client_b))
    other_id = public_session_id(session_token(other_user))
    expired_id = public_session_id(session_token(expired_client))
    expire_session_row(database, session_token(expired_client))

    current = await client_a.delete(
        f"/api/v1/auth/sessions/{current_id}",
        headers={"X-CSRF-Token": csrf_a},
    )
    assert current.status_code == 409
    assert current.json()["detail"] == "当前会话不能在此撤销, 请使用退出登录"

    for invalid_target in ("0" * 32, other_id, expired_id):
        missing = await client_a.delete(
            f"/api/v1/auth/sessions/{invalid_target}",
            headers={"X-CSRF-Token": csrf_a},
        )
        assert missing.status_code == 404
        assert missing.json()["detail"] == "登录会话不存在"

    for invalid_format in ("not-a-session-id", "A" * 32, "0" * 31, "0" * 33, "g" * 32):
        malformed = await client_a.delete(
            f"/api/v1/auth/sessions/{invalid_format}",
            headers={"X-CSRF-Token": csrf_a},
        )
        assert malformed.status_code == 422
        assert malformed.json()["detail"] == "会话编号格式无效"

    assert count_auth_events(database, "session_revoked") == 0
    revoked = await client_a.delete(
        f"/api/v1/auth/sessions/{target_id}",
        headers={"X-CSRF-Token": csrf_a},
    )
    assert revoked.status_code == 200
    assert count_auth_events(database, "session_revoked") == 1
    repeated = await client_a.delete(
        f"/api/v1/auth/sessions/{target_id}",
        headers={"X-CSRF-Token": csrf_a},
    )
    assert repeated.status_code == 404
    assert repeated.json()["detail"] == "登录会话不存在"
    assert count_auth_events(database, "session_revoked") == 1

    for client in (client_a, client_b, other_user, expired_client):
        await client.aclose()


async def test_session_management_requires_login_csrf_and_supports_all_roles(
    tmp_path: Path,
) -> None:
    """未登录返回 401, 写请求缺少或错误 CSRF 返回 403, 四种角色均可管理本人会话."""
    app, _ = build_secure_app(tmp_path)
    anonymous = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )
    valid_target = "0" * 32
    assert (await anonymous.get("/api/v1/auth/sessions")).status_code == 401
    assert (await anonymous.delete(f"/api/v1/auth/sessions/{valid_target}")).status_code == 401
    assert (await anonymous.post("/api/v1/auth/sessions/revoke-others")).status_code == 401
    await anonymous.aclose()

    reviewer, _ = await login_client(app, "reviewer1")
    missing_csrf = await reviewer.delete(f"/api/v1/auth/sessions/{valid_target}")
    assert missing_csrf.status_code == 403
    assert missing_csrf.json()["detail"] == "CSRF 校验失败, 请刷新会话后重试"
    wrong_csrf = await reviewer.delete(
        f"/api/v1/auth/sessions/{valid_target}",
        headers={"X-CSRF-Token": "wrong-csrf-token"},
    )
    assert wrong_csrf.status_code == 403
    assert wrong_csrf.json()["detail"] == "CSRF 校验失败, 请刷新会话后重试"
    assert (await reviewer.post("/api/v1/auth/sessions/revoke-others")).status_code == 403
    assert (
        await reviewer.post(
            "/api/v1/auth/sessions/revoke-others",
            headers={"X-CSRF-Token": "wrong-csrf-token"},
        )
    ).status_code == 403
    assert (await reviewer.get("/api/v1/auth/sessions")).status_code == 200
    await reviewer.aclose()

    for username in ("admin", "reviewer2", "operator", "auditor"):
        client, csrf = await login_client(app, username)
        listed = await client.get("/api/v1/auth/sessions")
        assert listed.status_code == 200
        items = listed.json()
        assert len(items) == 1
        assert items[0]["is_current"] is True
        revoked = await client.post(
            "/api/v1/auth/sessions/revoke-others",
            headers={"X-CSRF-Token": csrf},
        )
        assert revoked.status_code == 200
        assert revoked.json()["revoked_count"] == 0
        assert (await client.get("/api/v1/auth/session")).status_code == 200
        await client.aclose()


async def test_session_revocation_rolls_back_when_audit_write_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """审计写入失败时必须回滚会话撤销与批量撤销, 不留下半完成状态."""
    app, database = build_secure_app(tmp_path)
    client_a, csrf_a = await login_client(app, "reviewer1", raise_app_exceptions=False)
    client_b, _ = await login_client(app, "reviewer1")
    client_c, _ = await login_client(app, "reviewer1")
    target_id = public_session_id(session_token(client_b))

    def fail_audit_write(*args: Any, **kwargs: Any) -> None:
        """模拟认证审计表写入失败, 验证事务回滚不会吞掉异常."""
        del args, kwargs
        raise RuntimeError("模拟审计写入失败")

    monkeypatch.setattr(AuthStore, "_insert_event", staticmethod(fail_audit_write))
    single = await client_a.delete(
        f"/api/v1/auth/sessions/{target_id}",
        headers={"X-CSRF-Token": csrf_a},
    )
    assert single.status_code == 500
    assert (await client_b.get("/api/v1/auth/session")).status_code == 200
    assert count_auth_events(database, "session_revoked") == 0

    batch = await client_a.post(
        "/api/v1/auth/sessions/revoke-others",
        headers={"X-CSRF-Token": csrf_a},
    )
    assert batch.status_code == 500
    assert (await client_b.get("/api/v1/auth/session")).status_code == 200
    assert (await client_c.get("/api/v1/auth/session")).status_code == 200
    assert count_auth_events(database, "other_sessions_revoked") == 0

    for client in (client_a, client_b, client_c):
        await client.aclose()


async def test_auth_disabled_mode_exposes_empty_sessions_without_writes(
    tmp_path: Path,
) -> None:
    """显式关闭认证时列表为空, 单条撤销 404, 批量撤销零项且不写认证事件."""
    database = tmp_path / "auth-disabled-sessions.db"
    app = create_app(
        generator=FakeGenerator(),
        task_store=ReviewTaskStore(database),
        execution_store=ExecutionStore(database),
        platform_adapter=SandboxPlatformAdapter(),
        auth_enabled=False,
    )
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )

    listed = await client.get("/api/v1/auth/sessions")
    assert listed.status_code == 200
    assert listed.json() == []
    missing = await client.delete(f"/api/v1/auth/sessions/{'0' * 32}")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "登录会话不存在"
    malformed = await client.delete("/api/v1/auth/sessions/not-a-session-id")
    assert malformed.status_code == 422
    assert malformed.json()["detail"] == "会话编号格式无效"
    revoked = await client.post("/api/v1/auth/sessions/revoke-others")
    assert revoked.status_code == 200
    assert revoked.json() == {"message": "已撤销其他全部活动会话", "revoked_count": 0}
    assert count_auth_events(database, "session_revoked") == 0
    assert count_auth_events(database, "other_sessions_revoked") == 0
    await client.aclose()
