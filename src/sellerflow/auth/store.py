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

from sellerflow.auth.errors import InvalidCredentialsError, UserAlreadyExistsError
from sellerflow.auth.models import Role, SessionGrant, SessionRecord, User
from sellerflow.auth.password import hash_password, validate_password_strength, verify_password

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
"""


def _now() -> datetime:
    """返回统一 UTC 时间."""
    return datetime.now(UTC)


def _digest(value: str) -> str:
    """只保存高熵会话与 CSRF 令牌的 SHA-256, 数据库泄露时不能直接复用令牌."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class AuthStore:
    """维护本地账号、随机会话、过期与撤销状态."""

    def __init__(self, database_path: Path) -> None:
        self._database_path = database_path

    @property
    def database_path(self) -> Path:
        """返回数据库路径供统一存储检查."""
        return self._database_path

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        """确保认证表存在并返回启用外键的连接."""
        self._database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self._database_path, timeout=5.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            connection.executescript(_SCHEMA)
            yield connection
        finally:
            connection.close()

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
        with self._connection() as connection:
            row = connection.execute(
                "SELECT s.csrf_token, s.expires_at, u.* FROM auth_sessions s "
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
