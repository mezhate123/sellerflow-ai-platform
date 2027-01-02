"""用户、密码哈希和可撤销会话的 SQLite 持久化."""

import hashlib
import re
import secrets
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from sellerflow.auth.errors import (
    CurrentSessionRevocationError,
    InvalidCredentialsError,
    InvalidCurrentPasswordError,
    LastAdminProtectionError,
    PasswordUnchangedError,
    SelfPasswordResetError,
    SessionNotFoundError,
    UserAlreadyExistsError,
    UserNotFoundError,
)
from sellerflow.auth.models import (
    ActiveSession,
    Role,
    SessionGrant,
    SessionRecord,
    User,
    UserUpdateRequest,
)
from sellerflow.auth.password import hash_password, validate_password_strength, verify_password
from sellerflow.database import DatabaseTarget, database_connection, is_postgres_target

_USERNAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{2,49}$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'reviewer', 'operator', 'auditor')),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    csrf_token TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    FOREIGN KEY (user_id) REFERENCES auth_users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id, expires_at DESC);
CREATE TABLE IF NOT EXISTS auth_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    target_user_id TEXT,
    target_username TEXT NOT NULL,
    target_display_name TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_events_occurred ON auth_events(occurred_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS auth_login_attempts (
    attempt_key TEXT PRIMARY KEY,
    username TEXT,
    failure_count INTEGER NOT NULL,
    first_failed_at TEXT NOT NULL,
    locked_until TEXT
);
"""


def _now() -> datetime:
    """返回统一 UTC 时间."""
    return datetime.now(UTC)


def _digest(value: str) -> str:
    """只保存高熵会话与 CSRF 令牌的 SHA-256, 数据库泄露时不能直接复用令牌."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _public_session_id(token_hash: str) -> str:
    """从数据库摘要二次派生稳定公开编号, 避免把会话摘要本身返回给前端."""
    return hashlib.sha256(f"sellerflow:auth-session:{token_hash}".encode()).hexdigest()[:32]


class AuthStore:
    """维护本地账号、随机会话、过期与撤销状态."""

    def __init__(self, database_path: DatabaseTarget) -> None:
        self._database_target = database_path

    @property
    def database_path(self) -> Path:
        """返回数据库路径供统一存储检查."""
        return Path(self._database_target)

    @property
    def database_target(self) -> DatabaseTarget:
        """返回与其他领域共享的 SQLite 路径或 PostgreSQL URL."""
        return self._database_target

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        """确保认证表存在并返回启用外键的连接."""
        with database_connection(self._database_target) as connection:
            connection.executescript(_SCHEMA)
            if not is_postgres_target(self._database_target):
                self._migrate_sqlite(connection)
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_auth_login_attempts_username "
                "ON auth_login_attempts(username)"
            )
            yield connection

    @staticmethod
    def _migrate_sqlite(connection: sqlite3.Connection) -> None:
        """旧 SQLite 登录失败表补充可空用户名; 摘要仍是主键且不改写其他认证数据."""
        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(auth_login_attempts)").fetchall()
        }
        if "username" not in columns:
            connection.execute("ALTER TABLE auth_login_attempts ADD COLUMN username TEXT")
            # 旧摘要是用户名与来源的不可逆组合; 清空短期锁定可避免改密后仍被无法归属的旧锁挡住.
            connection.execute("DELETE FROM auth_login_attempts")

    def ensure_schema(self) -> None:
        """启动时显式初始化认证表, 不创建任何默认账号或密码."""
        with self._connection():
            pass

    def create_user(self, username: str, display_name: str, password: str, role: Role) -> User:
        """创建唯一账号并保存 scrypt 哈希; 用户名统一小写, 显示名用于审计可读性."""
        normalized = username.strip().lower()
        display = display_name.strip()
        if not _USERNAME_PATTERN.fullmatch(normalized):
            raise ValueError("用户名需为 3 到 50 位小写字母、数字、点、下划线或连字符")
        if not display or len(display) > 100:
            raise ValueError("显示名长度必须为 1 到 100 个字符")
        validate_password_strength(password)
        user_id = str(uuid4())
        now = _now().isoformat()
        with self._connection() as connection:
            try:
                connection.execute(
                    "INSERT INTO auth_users (id, username, display_name, password_hash, role, "
                    "active, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                    (
                        user_id,
                        normalized,
                        display,
                        hash_password(password),
                        role.value,
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise UserAlreadyExistsError("用户名或显示名已存在") from exc
        return self._get_user(user_id)

    def authenticate(self, username: str, password: str) -> User:
        """校验启用账号密码; 用户不存在时仍返回统一错误, 减少账号枚举."""
        normalized = username.strip().lower()
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM auth_users WHERE username = ?", (normalized,)
            ).fetchone()
        if (
            row is None
            or not bool(row["active"])
            or not verify_password(password, str(row["password_hash"]))
        ):
            raise InvalidCredentialsError("用户名或密码错误")
        return self._build_user(row)

    def create_session(self, user: User, ttl_seconds: int = 43_200) -> SessionGrant:
        """签发只在响应中出现一次的随机会话和 CSRF 令牌, 数据库只保存哈希."""
        now = _now()
        expires_at = now + timedelta(seconds=ttl_seconds)
        token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        with self._connection() as connection:
            # 清理本用户过期或已撤销会话, 避免长期试用数据库持续累积无效令牌.
            connection.execute(
                "DELETE FROM auth_sessions WHERE expires_at <= ?", (now.isoformat(),)
            )
            connection.execute(
                "INSERT INTO auth_sessions "
                "(token_hash, user_id, csrf_token, expires_at, created_at, revoked_at) "
                "VALUES (?, ?, ?, ?, ?, NULL)",
                (
                    _digest(token),
                    user.id,
                    csrf_token,
                    expires_at.isoformat(),
                    now.isoformat(),
                ),
            )
        return SessionGrant(
            token=token,
            csrf_token=csrf_token,
            user=user,
            expires_at=expires_at,
        )

    def resolve_session(self, token: str) -> SessionRecord | None:
        """只返回未撤销、未过期且账号仍启用的会话, 否则统一视为未登录."""
        # 普通请求解析会话只读取既有表, 不在每次鉴权时执行建表或兼容迁移.
        with database_connection(self._database_target, read_only=True) as connection:
            row = connection.execute(
                "SELECT s.token_hash, s.csrf_token, s.expires_at, u.* FROM auth_sessions s "
                "JOIN auth_users u ON u.id = s.user_id WHERE s.token_hash = ? "
                "AND s.revoked_at IS NULL",
                (_digest(token),),
            ).fetchone()
        if row is None or not bool(row["active"]):
            return None
        expires_at = datetime.fromisoformat(str(row["expires_at"]))
        if expires_at <= _now():
            return None
        return SessionRecord(
            user=self._build_user(row),
            csrf_token=str(row["csrf_token"]),
            expires_at=expires_at,
            session_id=_public_session_id(str(row["token_hash"])),
        )

    def verify_csrf(self, record: SessionRecord, token: str) -> bool:
        """比较 CSRF 令牌摘要, 防止跨站请求借用浏览器会话执行写操作."""
        return secrets.compare_digest(record.csrf_token, token)

    def revoke_session(self, token: str) -> None:
        """注销指定会话; 重复注销保持幂等."""
        with self._connection() as connection:
            connection.execute(
                "UPDATE auth_sessions SET revoked_at = ? WHERE token_hash = ? "
                "AND revoked_at IS NULL",
                (_now().isoformat(), _digest(token)),
            )

    def list_active_sessions(
        self, user_id: str, current_session_id: str | None
    ) -> list[ActiveSession]:
        """只读返回当前账号仍有效的会话, 按创建时间倒序再按公开编号正序稳定排序."""
        now = _now()
        # 会话列表绝不能触发建表或写入; 独立只读连接也防止误写认证证据.
        with database_connection(self._database_target, read_only=True) as connection:
            rows = connection.execute(
                "SELECT token_hash, created_at, expires_at FROM auth_sessions "
                "WHERE user_id = ? AND revoked_at IS NULL AND expires_at > ?",
                (user_id, now.isoformat()),
            ).fetchall()
        sessions = [
            ActiveSession(
                session_id=_public_session_id(str(row["token_hash"])),
                created_at=datetime.fromisoformat(str(row["created_at"])),
                expires_at=datetime.fromisoformat(str(row["expires_at"])),
                is_current=_public_session_id(str(row["token_hash"])) == current_session_id,
            )
            for row in rows
        ]
        # 公开编号由摘要派生, SQL 不直接具备相同列; 两次稳定排序保持约定顺序.
        sessions.sort(key=lambda item: item.session_id)
        sessions.sort(key=lambda item: item.created_at, reverse=True)
        return sessions

    def revoke_other_session(
        self,
        user_id: str,
        current_session_id: str | None,
        session_id: str,
        actor: str,
    ) -> None:
        """撤销当前账号的一条其他有效会话, 并在同一事务写入固定原因审计."""
        if current_session_id is not None and secrets.compare_digest(
            current_session_id, session_id
        ):
            raise CurrentSessionRevocationError("当前会话不能在此撤销, 请使用退出登录")
        now = _now()
        now_text = now.isoformat()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                account = connection.execute(
                    "SELECT username, display_name FROM auth_users WHERE id = ?",
                    (user_id,),
                ).fetchone()
                rows = connection.execute(
                    "SELECT token_hash FROM auth_sessions "
                    "WHERE user_id = ? AND revoked_at IS NULL AND expires_at > ?",
                    (user_id, now_text),
                ).fetchall()
                target_hash = next(
                    (
                        str(row["token_hash"])
                        for row in rows
                        if _public_session_id(str(row["token_hash"])) == session_id
                    ),
                    None,
                )
                if account is None or target_hash is None:
                    raise SessionNotFoundError("登录会话不存在")
                updated = connection.execute(
                    "UPDATE auth_sessions SET revoked_at = ? WHERE token_hash = ? "
                    "AND user_id = ? AND revoked_at IS NULL AND expires_at > ?",
                    (now_text, target_hash, user_id, now_text),
                )
                if updated.rowcount != 1:
                    raise SessionNotFoundError("登录会话不存在")
                self._insert_event(
                    connection,
                    "session_revoked",
                    actor,
                    user_id,
                    str(account["username"]),
                    str(account["display_name"]),
                    "用户主动撤销指定登录会话",
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise

    def revoke_other_sessions(
        self,
        user_id: str,
        current_session_id: str | None,
        actor: str,
    ) -> int:
        """撤销当前账号除当前会话外全部有效会话; 零项变更不写审计并支持幂等重试."""
        now_text = _now().isoformat()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                account = connection.execute(
                    "SELECT username, display_name FROM auth_users WHERE id = ?",
                    (user_id,),
                ).fetchone()
                rows = connection.execute(
                    "SELECT token_hash FROM auth_sessions "
                    "WHERE user_id = ? AND revoked_at IS NULL AND expires_at > ?",
                    (user_id, now_text),
                ).fetchall()
                revoked_count = 0
                for row in rows:
                    token_hash = str(row["token_hash"])
                    if (
                        current_session_id is not None
                        and _public_session_id(token_hash) == current_session_id
                    ):
                        continue
                    # 逐条执行以取得准确影响行数, 并发重复撤销时不会高估数量.
                    updated = connection.execute(
                        "UPDATE auth_sessions SET revoked_at = ? WHERE token_hash = ? "
                        "AND user_id = ? AND revoked_at IS NULL AND expires_at > ?",
                        (now_text, token_hash, user_id, now_text),
                    )
                    if updated.rowcount == 1:
                        revoked_count += 1
                if revoked_count > 0 and account is not None:
                    self._insert_event(
                        connection,
                        "other_sessions_revoked",
                        actor,
                        user_id,
                        str(account["username"]),
                        str(account["display_name"]),
                        "用户主动撤销其他全部登录会话",
                    )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        return revoked_count

    def list_users(self) -> list[User]:
        """按创建时间返回全部账号, 供管理员页面查看角色与启停状态."""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM auth_users ORDER BY created_at, username"
            ).fetchall()
        return [self._build_user(row) for row in rows]

    def update_user(self, user_id: str, update: UserUpdateRequest, actor: str) -> User:
        """更新角色、显示名或启停状态, 禁止停用或降级最后一个启用管理员."""
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM auth_users WHERE id = ?", (user_id,)
                ).fetchone()
                if row is None:
                    raise UserNotFoundError("账号不存在")
                old_role = Role(str(row["role"]))
                old_active = bool(row["active"])
                new_role = update.role if update.role is not None else old_role
                new_active = update.active if update.active is not None else old_active
                new_display = update.display_name or str(row["display_name"])
                if (
                    old_role is Role.ADMIN
                    and old_active
                    and (new_role is not Role.ADMIN or not new_active)
                ):
                    other_admins = connection.execute(
                        "SELECT COUNT(*) AS total FROM auth_users WHERE role = 'admin' "
                        "AND active = 1 AND id != ?",
                        (user_id,),
                    ).fetchone()
                    if other_admins is None or int(other_admins["total"]) == 0:
                        raise LastAdminProtectionError("不能停用或降级最后一个启用的管理员")
                try:
                    connection.execute(
                        "UPDATE auth_users SET display_name = ?, role = ?, active = ?, "
                        "updated_at = ? WHERE id = ?",
                        (
                            new_display,
                            new_role.value,
                            1 if new_active else 0,
                            _now().isoformat(),
                            user_id,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise UserAlreadyExistsError("显示名已存在") from exc
                active_label = "启用" if new_active else "停用"
                detail = f"显示名 {new_display}; 角色 {new_role.value}; {active_label}"
                self._insert_event(
                    connection,
                    "user_updated",
                    actor,
                    user_id,
                    str(row["username"]),
                    new_display,
                    detail,
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        return self._get_user(user_id)

    def change_password(self, user_id: str, current_password: str, new_password: str) -> None:
        """验证当前密码后更换本人密码, 并在同一事务撤销全部会话、清除旧锁定和写审计."""
        validate_password_strength(new_password)
        new_hash = hash_password(new_password)
        now = _now()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM auth_users WHERE id = ?", (user_id,)
                ).fetchone()
                if row is None:
                    raise UserNotFoundError("账号不存在")
                if not verify_password(current_password, str(row["password_hash"])):
                    raise InvalidCurrentPasswordError("当前密码不正确")
                if verify_password(new_password, str(row["password_hash"])):
                    raise PasswordUnchangedError("新密码不能与当前密码相同")

                username = str(row["username"])
                connection.execute(
                    "UPDATE auth_users SET password_hash = ?, updated_at = ? WHERE id = ?",
                    (new_hash, now.isoformat(), user_id),
                )
                connection.execute(
                    "UPDATE auth_sessions SET revoked_at = ? "
                    "WHERE user_id = ? AND revoked_at IS NULL",
                    (now.isoformat(), user_id),
                )
                connection.execute(
                    "DELETE FROM auth_login_attempts WHERE username = ?", (username,)
                )
                actor = self._build_user(row).audit_actor
                self._insert_event(
                    connection,
                    "password_changed",
                    actor,
                    user_id,
                    username,
                    str(row["display_name"]),
                    "用户自助修改本地密码; 已撤销全部会话并清除登录失败锁定",
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise

    def reset_password(
        self,
        user_id: str,
        new_password: str,
        reason: str,
        actor_user_id: str,
        actor: str,
    ) -> User:
        """管理员为其他账号重置密码; 不改变角色与启停状态, 不读取或回显旧密码."""
        validate_password_strength(new_password)
        normalized_reason = reason.strip()
        if len(normalized_reason) < 2:
            raise ValueError("重置原因至少需要 2 个字符")
        new_hash = hash_password(new_password)
        now = _now()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM auth_users WHERE id = ?", (user_id,)
                ).fetchone()
                if row is None:
                    raise UserNotFoundError("账号不存在")
                if user_id == actor_user_id:
                    # 管理员不能借重置入口跳过当前密码校验; 修改本人密码必须走自助改密.
                    raise SelfPasswordResetError(
                        "不能通过管理员重置入口修改自己的密码, 请使用修改密码并验证当前密码"
                    )
                if verify_password(new_password, str(row["password_hash"])):
                    raise PasswordUnchangedError("新密码不能与目标账号当前密码相同")

                username = str(row["username"])
                connection.execute(
                    "UPDATE auth_users SET password_hash = ?, updated_at = ? WHERE id = ?",
                    (new_hash, now.isoformat(), user_id),
                )
                connection.execute(
                    "UPDATE auth_sessions SET revoked_at = ? "
                    "WHERE user_id = ? AND revoked_at IS NULL",
                    (now.isoformat(), user_id),
                )
                connection.execute(
                    "DELETE FROM auth_login_attempts WHERE username = ?", (username,)
                )
                self._insert_event(
                    connection,
                    "password_reset",
                    actor,
                    user_id,
                    username,
                    str(row["display_name"]),
                    f"管理员重置本地密码; 原因: {normalized_reason}; "
                    "已撤销目标账号全部会话并清除登录失败锁定",
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        return self._get_user(user_id)

    def record_event(
        self,
        event_type: str,
        actor: str,
        target_user_id: str | None,
        target_username: str,
        target_display_name: str,
        detail: str,
    ) -> None:
        """追加认证或账号管理事件, 详情不得包含密码、Cookie 或原始令牌."""
        with self._connection() as connection:
            self._insert_event(
                connection,
                event_type,
                actor,
                target_user_id,
                target_username,
                target_display_name,
                detail,
            )

    def login_retry_after(self, attempt_key: str) -> int:
        """返回登录锁定的剩余秒数, 未锁定或已过期时返回零."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT locked_until FROM auth_login_attempts WHERE attempt_key = ?",
                (_digest(attempt_key),),
            ).fetchone()
        if row is None or row["locked_until"] is None:
            return 0
        remaining = (datetime.fromisoformat(str(row["locked_until"])) - _now()).total_seconds()
        return max(0, int(remaining))

    def record_login_failure(self, attempt_key: str, username: str) -> int:
        """记录失败次数并关联规范化用户名; 累计 5 次锁定 15 分钟, 供改密时精确清除."""
        key = _digest(attempt_key)
        now = _now()
        window_start = now - timedelta(minutes=15)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = connection.execute(
                    "SELECT * FROM auth_login_attempts WHERE attempt_key = ?", (key,)
                ).fetchone()
                count = 1
                if (
                    row is not None
                    and datetime.fromisoformat(str(row["first_failed_at"])) > window_start
                ):
                    count = int(row["failure_count"]) + 1
                locked_until = now + timedelta(minutes=15) if count >= 5 else None
                connection.execute(
                    "INSERT INTO auth_login_attempts "
                    "(attempt_key, username, failure_count, first_failed_at, locked_until) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT(attempt_key) DO UPDATE SET "
                    "username = excluded.username, "
                    "failure_count = excluded.failure_count, "
                    "first_failed_at = excluded.first_failed_at, "
                    "locked_until = excluded.locked_until",
                    (
                        key,
                        username,
                        count,
                        now.isoformat(),
                        locked_until.isoformat() if locked_until else None,
                    ),
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        return 900 if locked_until is not None else 0

    def clear_login_failures(self, attempt_key: str) -> None:
        """成功登录后清除该账号与来源组合的失败计数."""
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM auth_login_attempts WHERE attempt_key = ?", (_digest(attempt_key),)
            )

    @staticmethod
    def _insert_event(
        connection: sqlite3.Connection,
        event_type: str,
        actor: str,
        target_user_id: str | None,
        target_username: str,
        target_display_name: str,
        detail: str,
    ) -> None:
        """在当前连接中写入不可变认证事件."""
        connection.execute(
            "INSERT INTO auth_events (event_type, actor, target_user_id, target_username, "
            "target_display_name, occurred_at, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                event_type,
                actor,
                target_user_id,
                target_username,
                target_display_name,
                _now().isoformat(),
                detail,
            ),
        )

    @staticmethod
    def _build_user(row: sqlite3.Row) -> User:
        """把数据库行转为不含密码哈希的公开用户模型."""
        return User(
            id=str(row["id"]),
            username=str(row["username"]),
            display_name=str(row["display_name"]),
            role=Role(str(row["role"])),
            active=bool(row["active"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
        )

    def _get_user(self, user_id: str) -> User:
        """按编号读取用户, 供创建成功后返回完整公开字段."""
        with self._connection() as connection:
            row = connection.execute("SELECT * FROM auth_users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise RuntimeError("刚创建的用户不存在")
        return self._build_user(row)
