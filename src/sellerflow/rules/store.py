"""sandbox 库存规则的不可变版本 SQLite 存储."""

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sellerflow.database import DatabaseTarget, database_connection, is_postgres_target
from sellerflow.rules.errors import (
    RuleIdempotencyConflictError,
    RuleNotFoundError,
    RuleVersionConflictError,
)
from sellerflow.rules.models import (
    INVENTORY_RULE_KEY,
    InventoryRuleConfig,
    InventoryRuleHistory,
    InventoryRuleUpdateRequest,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS inventory_rule_versions (
    rule_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    threshold INTEGER NOT NULL CHECK (threshold >= 0),
    actor TEXT NOT NULL,
    reason TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (rule_key, version)
);
CREATE INDEX IF NOT EXISTS idx_inventory_rule_versions_created
    ON inventory_rule_versions(rule_key, version DESC);
"""


def _now() -> str:
    """返回统一 UTC ISO 时间, 让规则版本和审计时间可直接比较."""
    return datetime.now(UTC).isoformat()


class InventoryRuleStore:
    """保存规则版本并检查并发版本和幂等键, 配置历史只追加不覆盖."""

    def __init__(self, database_path: DatabaseTarget) -> None:
        self._database_target = database_path

    @property
    def database_path(self) -> Path:
        """返回数据库路径, 供应用装配时确认各存储使用同一文件."""
        return Path(self._database_target)

    @property
    def database_target(self) -> DatabaseTarget:
        """返回与其他领域共享的 SQLite 路径或 PostgreSQL URL."""
        return self._database_target

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        """确保规则版本表存在并返回启用外键的连接."""
        with database_connection(self._database_target) as connection:
            connection.executescript(_SCHEMA)
            yield connection

    def create_schema(self) -> None:
        """只创建规则表结构, 不写默认数据; 供数据迁移先建空目标表."""
        with self._connection():
            pass

    def ensure_schema(self) -> None:
        """初始化规则表并写入默认版本, 让空库也有明确且可审计的规则基线."""
        self.create_schema()
        with self._connection() as connection:
            existing = connection.execute(
                "SELECT version FROM inventory_rule_versions WHERE rule_key = ? LIMIT 1",
                (INVENTORY_RULE_KEY,),
            ).fetchone()
            if existing is None:
                # 并发首次访问时由主键保证默认版本只写一次, 不覆盖其他实例的初始化.
                connection.execute(
                    "INSERT OR IGNORE INTO inventory_rule_versions "
                    "(rule_key, version, enabled, threshold, actor, reason, idempotency_key, "
                    "created_at) "
                    "VALUES (?, 1, 1, 0, ?, ?, ?, ?)",
                    (
                        INVENTORY_RULE_KEY,
                        "系统默认",
                        "初始启用: sandbox 库存不高于 0 时自动暂停, 库存高于 0 时恢复规则暂停商品",
                        f"bootstrap:{INVENTORY_RULE_KEY}",
                        _now(),
                    ),
                )

    def get_current(self) -> InventoryRuleConfig:
        """读取当前规则版本; 首次调用会初始化版本 1."""
        self.ensure_schema()
        with self._connection() as connection:
            row = self._current_row(connection)
        return self._build(row)

    def get_current_read_only(self) -> InventoryRuleConfig | None:
        """只读查询当前规则; 表不存在或尚无版本时返回 None 且绝不写入默认版本."""
        with database_connection(self._database_target, read_only=True) as connection:
            if is_postgres_target(self._database_target):
                exists = connection.execute(
                    "SELECT to_regclass('public.inventory_rule_versions') AS table_name"
                ).fetchone()
                if exists is None or exists["table_name"] is None:
                    return None
            else:
                exists = connection.execute(
                    "SELECT 1 AS found FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'inventory_rule_versions'"
                ).fetchone()
                if exists is None:
                    return None
            row = connection.execute(
                "SELECT * FROM inventory_rule_versions WHERE rule_key = ? "
                "ORDER BY version DESC LIMIT 1",
                (INVENTORY_RULE_KEY,),
            ).fetchone()
        return self._build(row) if row is not None else None

    def get_history(self) -> InventoryRuleHistory:
        """返回当前版本及不可变历史, 最新版本在前."""
        self.ensure_schema()
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM inventory_rule_versions WHERE rule_key = ? ORDER BY version DESC",
                (INVENTORY_RULE_KEY,),
            ).fetchall()
        history = [self._build(row) for row in rows]
        if not history:
            raise RuleNotFoundError("sandbox 低库存暂停规则不存在")
        return InventoryRuleHistory(current=history[0], history=history)

    def update(self, request: InventoryRuleUpdateRequest) -> InventoryRuleHistory:
        """基于预期版本追加新版本; 同键同内容重试返回原版本, 冲突时不写入."""
        self.ensure_schema()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                existing = connection.execute(
                    "SELECT * FROM inventory_rule_versions WHERE idempotency_key = ?",
                    (request.idempotency_key,),
                ).fetchone()
                if existing is not None:
                    self._validate_idempotent_request(existing, request)
                    connection.execute("COMMIT")
                    return self.get_history()
                current = self._current_row(connection)
                current_version = int(current["version"])
                if request.expected_version != current_version:
                    raise RuleVersionConflictError(
                        f"规则当前版本为 v{current_version}, 请刷新后再提交, 本次未写入"
                    )
                connection.execute(
                    "INSERT INTO inventory_rule_versions "
                    "(rule_key, version, enabled, threshold, actor, reason, idempotency_key, "
                    "created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        INVENTORY_RULE_KEY,
                        current_version + 1,
                        1 if request.enabled else 0,
                        request.threshold,
                        request.actor,
                        request.reason,
                        request.idempotency_key,
                        _now(),
                    ),
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        return self.get_history()

    @staticmethod
    def _current_row(connection: sqlite3.Connection) -> sqlite3.Row:
        """读取最大版本号记录; 默认版本由 ensure_schema 保证存在."""
        row = connection.execute(
            "SELECT * FROM inventory_rule_versions WHERE rule_key = ? "
            "ORDER BY version DESC LIMIT 1",
            (INVENTORY_RULE_KEY,),
        ).fetchone()
        if row is None:
            raise RuleNotFoundError("sandbox 低库存暂停规则不存在")
        return row

    @staticmethod
    def _validate_idempotent_request(row: sqlite3.Row, request: InventoryRuleUpdateRequest) -> None:
        """同键必须对应同一规则内容, 防止跨请求复用幂等键造成语义混乱."""
        unchanged = (
            str(row["rule_key"]) == INVENTORY_RULE_KEY
            and bool(row["enabled"]) is request.enabled
            and int(row["threshold"]) == request.threshold
            and str(row["actor"]) == request.actor
            and str(row["reason"]) == request.reason
        )
        if not unchanged:
            raise RuleIdempotencyConflictError("该幂等键已用于其他规则配置内容")

    @staticmethod
    def _build(row: sqlite3.Row) -> InventoryRuleConfig:
        """把数据库行还原为强类型规则版本."""
        return InventoryRuleConfig(
            rule_key=str(row["rule_key"]),
            version=int(row["version"]),
            enabled=bool(row["enabled"]),
            threshold=int(row["threshold"]),
            actor=str(row["actor"]),
            reason=str(row["reason"]),
            updated_at=datetime.fromisoformat(str(row["created_at"])),
        )
