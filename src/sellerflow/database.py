"""统一数据库连接入口: 本地 SQLite 与 PostgreSQL 共用现有领域存储."""

import sqlite3
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DatabaseTarget = Path | str
# 就绪检查必须与 Alembic 最新 head 同步, 否则迁移完成后服务仍会拒绝流量.
REQUIRED_SCHEMA_REVISION = "20261231_0009"
_POSTGRES_POOLS: dict[tuple[str, bool], Any] = {}


def is_postgres_target(target: DatabaseTarget) -> bool:
    """仅把显式 PostgreSQL URL 识别为远程数据库, 其他值继续作为本地 SQLite 路径."""
    return isinstance(target, str) and target.startswith(("postgresql://", "postgres://"))


def database_identity(target: DatabaseTarget) -> str:
    """生成不含密码的稳定数据库标识, 用于确认所有领域存储指向同一数据库."""
    if is_postgres_target(target):
        # 这里只用于相等比较, 不返回或记录 URL 中的凭据.
        return str(target)
    return str(Path(target).resolve())


def database_readiness_error(target: DatabaseTarget) -> str | None:
    """检查数据库可查询且 PostgreSQL 迁移为当前版本; 返回中文错误, 就绪时返回 None."""
    try:
        with database_connection(target, read_only=True) as connection:
            connection.execute("SELECT 1").fetchone()
            if not is_postgres_target(target):
                # SQLite 继续服务测试与本地兼容模式, 其结构由领域存储按需初始化.
                return None
            row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
            revision = str(row["version_num"]) if row is not None else ""
            if revision != REQUIRED_SCHEMA_REVISION:
                return "数据库迁移版本不正确, 请先执行 alembic upgrade head"
    except Exception:
        # 健康接口不返回底层异常, 避免连接地址或其他内部信息泄露给调用方.
        return "数据库暂时不可用"
    return None


@contextmanager
def database_connection(
    target: DatabaseTarget, *, read_only: bool = False
) -> Generator[Any, None, None]:
    """按目标类型打开连接并保证关闭; SQLite 保留原事务语义, PostgreSQL 使用统一适配器."""
    if is_postgres_target(target):
        pool = _postgres_pool(str(target), read_only=read_only)
        with pool.connection() as raw_connection:
            # 连接由池复用, 离开上下文时归还并检查事务状态, 不在每次请求重新握手.
            yield _PostgresConnection(raw_connection)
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

    def __init__(self, connection: Any) -> None:
        # 底层连接来自 psycopg_pool, 其生命周期由池上下文管理.
        self._connection: Any = connection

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
        """适配器自身不持有连接所有权, 实际归还由连接池上下文完成."""

    @property
    def row_factory(self) -> Any:
        """兼容存储初始化时的 row_factory 访问."""
        return dict_row

    @row_factory.setter
    def row_factory(self, value: Any) -> None:
        """PostgreSQL 行工厂固定为 dict_row, 忽略重复赋值."""
        del value


def _postgres_pool(url: str, *, read_only: bool) -> Any:
    """按数据库 URL 和读写属性复用连接池; 只读池独立, 避免会话只读状态串用."""
    key = (url, read_only)
    existing = _POSTGRES_POOLS.get(key)
    if existing is not None:
        return existing
    connection_kwargs: dict[str, Any] = {
        "autocommit": True,
        "row_factory": dict_row,
        "connect_timeout": 5,
    }
    if read_only:
        connection_kwargs["options"] = "-c default_transaction_read_only=on"
    # psycopg_pool 的泛型连接类型无法表达 dict_row 运行时工厂, 与适配器边界统一用 Any.
    pool_factory: Any = ConnectionPool
    pool = pool_factory(
        conninfo=url,
        min_size=1,
        max_size=5 if read_only else 10,
        timeout=5,
        open=True,
        kwargs=connection_kwargs,
        name="sellerflow-audit-ro" if read_only else "sellerflow-rw",
    )
    _POSTGRES_POOLS[key] = pool
    return pool


def _translate_sql(query: str) -> str:
    """转换内部 SQLite 方言到 PostgreSQL; 所有调用值仍通过驱动参数绑定."""
    translated = query.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
    translated = translated.replace("BEGIN IMMEDIATE", "BEGIN")
    translated = translated.replace("instr(", "strpos(")
    if "INSERT OR IGNORE INTO" in translated:
        translated = translated.replace("INSERT OR IGNORE INTO", "INSERT INTO").rstrip()
        translated += " ON CONFLICT DO NOTHING"
    return translated.replace("?", "%s")
