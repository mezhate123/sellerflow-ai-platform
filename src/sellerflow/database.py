"""统一数据库连接入口: 本地 SQLite 与 PostgreSQL 共用现有领域存储."""

import sqlite3
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

DatabaseTarget = Path | str


def is_postgres_target(target: DatabaseTarget) -> bool:
    """仅把显式 PostgreSQL URL 识别为远程数据库, 其他值继续作为本地 SQLite 路径."""
    return isinstance(target, str) and target.startswith(("postgresql://", "postgres://"))


def database_identity(target: DatabaseTarget) -> str:
    """生成不含密码的稳定数据库标识, 用于确认所有领域存储指向同一数据库."""
    if is_postgres_target(target):
        # 这里只用于相等比较, 不返回或记录 URL 中的凭据.
        return str(target)
    return str(Path(target).resolve())


@contextmanager
def database_connection(
    target: DatabaseTarget, *, read_only: bool = False
) -> Generator[Any, None, None]:
    """按目标类型打开连接并保证关闭; SQLite 保留原事务语义, PostgreSQL 使用统一适配器."""
    if is_postgres_target(target):
        connection = _PostgresConnection(str(target), read_only=read_only)
        try:
            yield connection
        finally:
            connection.close()
        return

    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    if read_only:
        connection.execute("PRAGMA query_only = ON")
    try:
        yield connection
    finally:
        connection.close()


class _NoOpCursor:
    """替代 PostgreSQL 不支持的 SQLite PRAGMA 返回, 让连接初始化语句保持无操作."""

    def fetchone(self) -> None:
        """PRAGMA 不产生查询行."""
        return None

    def fetchall(self) -> list[object]:
        """PRAGMA 不产生查询结果集."""
        return []


class _PostgresConnection:
    """把现有 SQLite 风格 SQL 轻量适配到 psycopg, 不改变领域层调用方式."""

    def __init__(self, url: str, *, read_only: bool) -> None:
        options = "-c default_transaction_read_only=on" if read_only else None
        # psycopg 的 row_factory 泛型无法表达运行时切换的 dict_row, 这里统一收敛到 Any 连接边界.
        connection_factory: Any = psycopg.connect
        self._connection: Any = connection_factory(
            url,
            autocommit=True,
            row_factory=dict_row,
            connect_timeout=5,
            options=options,
        )

    def execute(self, query: str, parameters: Sequence[object] = ()) -> Any:
        """翻译参数占位符和少量 SQLite 方言; 唯一约束错误继续表现为 sqlite3.IntegrityError."""
        if query.lstrip().upper().startswith("PRAGMA"):
            return _NoOpCursor()
        translated = _translate_sql(query)
        try:
            return self._connection.execute(translated, parameters)
        except psycopg.IntegrityError as exc:
            # 上层存储只依赖唯一约束这一抽象, 不向 API 泄露 psycopg 驱动细节.
            raise sqlite3.IntegrityError(str(exc)) from exc

    def executescript(self, script: str) -> None:
        """逐条执行建表脚本; 当前内部模式不包含带分号的数据字符串."""
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def close(self) -> None:
        """关闭 psycopg 连接, 未提交的显式事务由驱动回滚."""
        self._connection.close()

    @property
    def row_factory(self) -> Any:
        """兼容存储初始化时的 row_factory 访问."""
        return dict_row

    @row_factory.setter
    def row_factory(self, value: Any) -> None:
        """PostgreSQL 行工厂固定为 dict_row, 忽略重复赋值."""
        del value


def _translate_sql(query: str) -> str:
    """转换内部 SQLite 方言到 PostgreSQL; 所有调用值仍通过驱动参数绑定."""
    translated = query.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
    translated = translated.replace("BEGIN IMMEDIATE", "BEGIN")
    translated = translated.replace("instr(", "strpos(")
    if "INSERT OR IGNORE INTO" in translated:
        translated = translated.replace("INSERT OR IGNORE INTO", "INSERT INTO").rstrip()
        translated += " ON CONFLICT DO NOTHING"
    return translated.replace("?", "%s")
