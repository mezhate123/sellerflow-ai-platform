"""平台执行任务、幂等动作和审计事件的 SQLite 持久化."""

import sqlite3
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sellerflow.database import DatabaseTarget, database_connection, is_postgres_target
from sellerflow.execution.errors import (
    ExecutionNotFoundError,
    IdempotencyConflictError,
    InvalidExecutionStateError,
)
from sellerflow.execution.models import (
    ExecutionActionRecord,
    ExecutionActionStatus,
    ExecutionActionType,
    ExecutionAuditEvent,
    ExecutionDetail,
    ExecutionListResponse,
    ExecutionPlatform,
    ExecutionStatus,
    InventoryHealthRecord,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS platform_executions (
    id TEXT PRIMARY KEY,
    listing_task_id TEXT NOT NULL,
    listing_version INTEGER NOT NULL,
    sku TEXT NOT NULL,
    platform TEXT NOT NULL,
    external_id TEXT,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    last_error TEXT,
    inventory_quantity INTEGER,
    paused_by_inventory INTEGER NOT NULL DEFAULT 0,
    idempotency_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS execution_actions (
    id TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    actor TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (execution_id) REFERENCES platform_executions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS execution_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    actor TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    detail TEXT,
    FOREIGN KEY (execution_id) REFERENCES platform_executions(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS inventory_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (execution_id) REFERENCES platform_executions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_platform_executions_updated
    ON platform_executions(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_execution_actions_execution
    ON execution_actions(execution_id, created_at);
CREATE INDEX IF NOT EXISTS idx_execution_events_execution
    ON execution_events(execution_id, id);
CREATE INDEX IF NOT EXISTS idx_execution_events_occurred
    ON execution_events(occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_inventory_observations_created
    ON inventory_observations(created_at DESC, id DESC);
"""


def _now() -> str:
    """返回统一带时区的 UTC 时间字符串."""
    return datetime.now(UTC).isoformat()


def _retryable_action(
    status: ExecutionStatus, actions: list[ExecutionActionRecord]
) -> ExecutionActionType | None:
    """只把已确认没有平台副作用的失败动作标为可重试, 未知结果永不直接重试."""
    if not actions:
        return None
    last = actions[-1]
    if (
        status is ExecutionStatus.ACTIVE
        and last.action_type is ExecutionActionType.PAUSE
        and last.status is ExecutionActionStatus.FAILED
    ):
        return ExecutionActionType.PAUSE
    if (
        status is ExecutionStatus.PAUSED
        and last.action_type is ExecutionActionType.RESUME
        and last.status is ExecutionActionStatus.FAILED
    ):
        return ExecutionActionType.RESUME
    if status is not ExecutionStatus.FAILED:
        return None
    if (
        last.action_type is ExecutionActionType.SUBMIT
        and last.status is ExecutionActionStatus.FAILED
    ):
        return ExecutionActionType.SUBMIT
    if (
        last.action_type is ExecutionActionType.RECONCILE
        and last.status is ExecutionActionStatus.SUCCEEDED
    ):
        # 对账确认平台不存在对应商品时, 只有此前未知的是提交动作才可安全重试提交.
        previous = next(
            (
                action
                for action in reversed(actions[:-1])
                if action.action_type is not ExecutionActionType.RECONCILE
            ),
            None,
        )
        if (
            previous is not None
            and previous.action_type is ExecutionActionType.SUBMIT
            and previous.status is ExecutionActionStatus.UNKNOWN
        ):
            return ExecutionActionType.SUBMIT
    return None


@dataclass(frozen=True)
class RuleExecutionSnapshot:
    """库存规则只读预演所需的执行快照, 不携带商品原文或操作人信息."""

    id: str
    sku: str
    status: ExecutionStatus
    paused_by_inventory: bool


class ExecutionStore:
    """保存本地执行意图、每个幂等动作和不可变审计事件."""

    def __init__(self, database_path: DatabaseTarget) -> None:
        self._database_target = database_path

    @property
    def database_path(self) -> Path:
        """返回数据库路径供测试和运行手册确认存储位置."""
        return Path(self._database_target)

    @property
    def database_target(self) -> DatabaseTarget:
        """返回与其他领域共享的 SQLite 路径或 PostgreSQL URL."""
        return self._database_target

    def ensure_schema(self) -> None:
        """在只读审计查询前初始化执行、动作、事件和库存观察表."""
        with self._connection():
            pass

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        """打开连接并确保执行相关表存在."""
        with database_connection(self._database_target) as connection:
            connection.executescript(_SCHEMA)
            # PostgreSQL 新库由完整 CREATE TABLE 直接创建; 旧 SQLite 文件才需要补列迁移.
            if not is_postgres_target(self._database_target):
                self._migrate(connection)
            yield connection

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        """为非破坏升级补充库存规则字段."""
        columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(platform_executions)").fetchall()
        }
        if "inventory_quantity" not in columns:
            connection.execute(
                "ALTER TABLE platform_executions ADD COLUMN inventory_quantity INTEGER"
            )
        if "paused_by_inventory" not in columns:
            connection.execute(
                "ALTER TABLE platform_executions "
                "ADD COLUMN paused_by_inventory INTEGER NOT NULL DEFAULT 0"
            )

    @contextmanager
    def _transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """写操作使用立即事务, 保证状态、动作和事件原子提交."""
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            else:
                connection.execute("COMMIT")

    def get_by_submission_key(self, idempotency_key: str) -> ExecutionDetail | None:
        """按提交幂等键查询已有执行任务, 用于重复请求直接返回原结果."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT id FROM platform_executions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self.get_execution(str(row["id"])) if row is not None else None

    def get_action_identity(self, idempotency_key: str) -> tuple[str, ExecutionActionType] | None:
        """返回幂等键已绑定的执行任务与动作类型, 冲突时由服务层拒绝."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT execution_id, action_type FROM execution_actions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        if row is None:
            return None
        return str(row["execution_id"]), ExecutionActionType(str(row["action_type"]))

    def has_other_effective_execution(self, execution_id: str, listing_task_id: str) -> bool:
        """判断同一定稿是否已有另一条非失败执行, 防止重试旧任务时重复创建平台商品."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT 1 AS found FROM platform_executions "
                "WHERE listing_task_id = ? AND id != ? AND status != ? LIMIT 1",
                (listing_task_id, execution_id, ExecutionStatus.FAILED.value),
            ).fetchone()
        return row is not None

    def find_effective_listing_task_ids(self, listing_task_ids: Sequence[str]) -> set[str]:
        """只读返回已有跨平台有效执行的审核任务编号集合, 失败记录不算有效执行."""
        unique_ids = tuple(dict.fromkeys(listing_task_ids))
        if not unique_ids:
            return set()
        # 无数据库文件时不能通过只读连接创建一个空 SQLite 文件.
        if (
            not is_postgres_target(self._database_target)
            and not Path(self._database_target).exists()
        ):
            return set()

        placeholders = ", ".join("?" for _ in unique_ids)
        # 仅拼接受限占位符数量, 所有值仍由参数绑定.
        query = (
            "SELECT DISTINCT listing_task_id FROM platform_executions "  # noqa: S608
            f"WHERE listing_task_id IN ({placeholders}) AND status != ?"
        )
        with database_connection(self._database_target, read_only=True) as connection:
            if not self._execution_table_exists(connection):
                return set()
            columns = self._execution_columns(connection)
            # 旧库缺少判定列时按没有可确认的有效执行处理, 禁止预检顺手执行迁移.
            if not {"listing_task_id", "status"}.issubset(columns):
                return set()
            rows = connection.execute(
                query,
                (*unique_ids, ExecutionStatus.FAILED.value),
            ).fetchall()
        return {str(row["listing_task_id"]) for row in rows}

    def record_inventory(
        self, execution_id: str, quantity: int, idempotency_key: str, actor: str
    ) -> bool:
        """保存库存观察并追加审计事件; 重复幂等键返回 False 不重复触发规则."""
        now = _now()
        with self._transaction() as connection:
            self._fetch_row(connection, execution_id)
            existing = connection.execute(
                "SELECT execution_id FROM inventory_observations WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if str(existing["execution_id"]) != execution_id:
                    raise IdempotencyConflictError("库存幂等键已用于其他执行任务")
                return False
            connection.execute(
                """
                INSERT INTO inventory_observations (
                    execution_id, idempotency_key, quantity, actor, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (execution_id, idempotency_key, quantity, actor, now),
            )
            connection.execute(
                "UPDATE platform_executions "
                "SET inventory_quantity = ?, updated_at = ? WHERE id = ?",
                (quantity, now, execution_id),
            )
            self._insert_event(
                connection,
                execution_id,
                "inventory_reported",
                actor,
                now,
                f"库存上报为 {quantity}, 开始执行确定性上下架规则",
            )
        return True

    def find_rule_execution_ids_by_sku(self, sku: str) -> list[str]:
        """查找 SKU 对应的可售或已暂停执行任务; 多个结果表示归属不唯一需要跳过."""
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT id FROM platform_executions
                WHERE sku = ? AND status IN ('active', 'paused')
                ORDER BY updated_at DESC, id DESC
                """,
                (sku,),
            ).fetchall()
        return [str(row["id"]) for row in rows]

    def find_rule_snapshots_by_skus(
        self, skus: Sequence[str]
    ) -> dict[str, list[RuleExecutionSnapshot]]:
        """使用只读连接批量读取执行快照, 供规则预演判断归属和暂停来源."""
        unique_skus = tuple(dict.fromkeys(skus))
        if not unique_skus:
            return {}

        # 占位符数量由调用方已校验且最多 500 项的 SKU 集合决定, 值本身仍全部参数绑定。
        placeholders = ", ".join("?" for _ in unique_skus)
        query = (
            "SELECT id, sku, status, paused_by_inventory "  # noqa: S608 - 仅拼接受限占位符.
            "FROM platform_executions "
            f"WHERE sku IN ({placeholders}) "
            "ORDER BY sku ASC, updated_at DESC, id DESC"
        )
        try:
            # 预演不能通过初始化表结构或补列产生任何数据库写入, 因此这里使用只读连接。
            with database_connection(self._database_target, read_only=True) as connection:
                try:
                    rows = connection.execute(query, unique_skus).fetchall()
                except sqlite3.OperationalError as exc:
                    # 旧 SQLite 版本没有暂停来源列时按人工暂停处理; 正式库仍应由迁移补齐。
                    if (
                        not is_postgres_target(self._database_target)
                        and "no such column: paused_by_inventory" in str(exc).lower()
                    ):
                        fallback_query = (
                            "SELECT id, sku, status, 0 AS paused_by_inventory "  # noqa: S608
                            "FROM platform_executions "
                            f"WHERE sku IN ({placeholders}) "
                            "ORDER BY sku ASC, updated_at DESC, id DESC"
                        )
                        rows = connection.execute(fallback_query, unique_skus).fetchall()
                    else:
                        raise
        except sqlite3.OperationalError as exc:
            # 新库尚未创建执行表时等价于没有任何执行任务, 不能为了预演而写 DDL。
            if (
                not is_postgres_target(self._database_target)
                and "no such table: platform_executions" in str(exc).lower()
            ):
                return {}
            raise

        grouped: dict[str, list[RuleExecutionSnapshot]] = {sku: [] for sku in unique_skus}
        for row in rows:
            snapshot = RuleExecutionSnapshot(
                id=str(row["id"]),
                sku=str(row["sku"]),
                status=ExecutionStatus(str(row["status"])),
                paused_by_inventory=bool(row["paused_by_inventory"]),
            )
            grouped[snapshot.sku].append(snapshot)
        return grouped

    def mark_paused_by_inventory(self, execution_id: str, value: bool) -> None:
        """记录暂停是否由库存规则触发, 防止人工暂停被补货自动恢复."""
        with self._transaction() as connection:
            self._fetch_row(connection, execution_id)
            connection.execute(
                "UPDATE platform_executions "
                "SET paused_by_inventory = ?, updated_at = ? WHERE id = ?",
                (1 if value else 0, _now(), execution_id),
            )

    def create_execution(
        self,
        *,
        listing_task_id: str,
        listing_version: int,
        sku: str,
        platform: str,
        idempotency_key: str,
        actor: str,
    ) -> tuple[str, str]:
        """在调用平台前先持久化提交意图和待执行动作, 返回执行编号与动作编号."""
        execution_id = str(uuid4())
        action_id = str(uuid4())
        now = _now()
        with self._transaction() as connection:
            connection.execute(
                """
                INSERT INTO platform_executions (
                    id, listing_task_id, listing_version, sku, platform, status,
                    actor, idempotency_key, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    execution_id,
                    listing_task_id,
                    listing_version,
                    sku,
                    platform,
                    ExecutionStatus.SUBMITTING.value,
                    actor,
                    idempotency_key,
                    now,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO execution_actions (
                    id, execution_id, action_type, idempotency_key, status, actor,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action_id,
                    execution_id,
                    ExecutionActionType.SUBMIT.value,
                    idempotency_key,
                    ExecutionActionStatus.PENDING.value,
                    actor,
                    now,
                    now,
                ),
            )
            self._insert_event(
                connection,
                execution_id,
                "submission_requested",
                actor,
                now,
                f"提交已批准草稿版本 v{listing_version} 到 {platform}",
            )
        return execution_id, action_id

    def begin_action(
        self,
        *,
        execution_id: str,
        action_type: ExecutionActionType,
        idempotency_key: str,
        actor: str,
        allowed_status: ExecutionStatus,
        next_status: ExecutionStatus,
        event_type: str,
        detail: str,
    ) -> str:
        """校验状态并在外部调用前持久化动作意图和中间状态."""
        action_id = str(uuid4())
        now = _now()
        with self._transaction() as connection:
            row = self._fetch_row(connection, execution_id)
            current = ExecutionStatus(str(row["status"]))
            if current is not allowed_status:
                raise InvalidExecutionStateError(
                    f"执行任务当前状态为 {current.value}, 不允许 {action_type.value}"
                )
            existing = connection.execute(
                "SELECT execution_id, action_type FROM execution_actions WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if (
                    str(existing["execution_id"]) != execution_id
                    or str(existing["action_type"]) != action_type.value
                ):
                    raise IdempotencyConflictError("幂等键已用于其他执行任务或动作")
                return str(existing["id"])
            connection.execute(
                """
                INSERT INTO execution_actions (
                    id, execution_id, action_type, idempotency_key, status, actor,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action_id,
                    execution_id,
                    action_type.value,
                    idempotency_key,
                    ExecutionActionStatus.PENDING.value,
                    actor,
                    now,
                    now,
                ),
            )
            connection.execute(
                "UPDATE platform_executions SET status = ?, updated_at = ? WHERE id = ?",
                (next_status.value, now, execution_id),
            )
            self._insert_event(connection, execution_id, event_type, actor, now, detail)
        return action_id

    def finish_action(
        self,
        *,
        execution_id: str,
        action_id: str,
        status: ExecutionStatus,
        action_status: ExecutionActionStatus,
        event_type: str,
        actor: str,
        detail: str | None,
        external_id: str | None = None,
        last_error: str | None = None,
    ) -> ExecutionDetail:
        """在一次事务中写入外部结果、动作状态、任务状态和审计事件."""
        now = _now()
        with self._transaction() as connection:
            self._fetch_row(connection, execution_id)
            connection.execute(
                "UPDATE execution_actions SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                (action_status.value, last_error, now, action_id),
            )
            connection.execute(
                """
                UPDATE platform_executions
                SET status = ?, external_id = COALESCE(?, external_id), last_error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (status.value, external_id, last_error, now, execution_id),
            )
            self._insert_event(connection, execution_id, event_type, actor, now, detail)
        return self.get_execution(execution_id)

    def get_execution(self, execution_id: str) -> ExecutionDetail:
        """读取执行任务、动作历史和事件时间线."""
        with self._connection() as connection:
            row = self._fetch_row(connection, execution_id)
            action_rows = connection.execute(
                """
                SELECT id, action_type, idempotency_key, status, actor, error,
                       created_at, updated_at
                FROM execution_actions WHERE execution_id = ? ORDER BY created_at, id
                """,
                (execution_id,),
            ).fetchall()
            event_rows = connection.execute(
                """
                SELECT id, event_type, actor, occurred_at, detail
                FROM execution_events WHERE execution_id = ? ORDER BY id
                """,
                (execution_id,),
            ).fetchall()
        actions = [
            ExecutionActionRecord(
                id=str(item["id"]),
                action_type=ExecutionActionType(str(item["action_type"])),
                idempotency_key=str(item["idempotency_key"]),
                status=ExecutionActionStatus(str(item["status"])),
                actor=str(item["actor"]),
                error=str(item["error"]) if item["error"] is not None else None,
                created_at=datetime.fromisoformat(str(item["created_at"])),
                updated_at=datetime.fromisoformat(str(item["updated_at"])),
            )
            for item in action_rows
        ]
        events = [
            ExecutionAuditEvent(
                id=int(item["id"]),
                event_type=str(item["event_type"]),
                actor=str(item["actor"]),
                occurred_at=datetime.fromisoformat(str(item["occurred_at"])),
                detail=str(item["detail"]) if item["detail"] is not None else None,
            )
            for item in event_rows
        ]
        execution_status = ExecutionStatus(str(row["status"]))
        return ExecutionDetail(
            id=str(row["id"]),
            listing_task_id=str(row["listing_task_id"]),
            listing_version=int(row["listing_version"]),
            sku=str(row["sku"]),
            platform=str(row["platform"]),
            external_id=str(row["external_id"]) if row["external_id"] is not None else None,
            status=execution_status,
            actor=str(row["actor"]),
            last_error=str(row["last_error"]) if row["last_error"] is not None else None,
            retryable_action=_retryable_action(execution_status, actions),
            inventory_quantity=(
                int(row["inventory_quantity"]) if row["inventory_quantity"] is not None else None
            ),
            paused_by_inventory=bool(row["paused_by_inventory"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
            updated_at=datetime.fromisoformat(str(row["updated_at"])),
            actions=actions,
            events=events,
        )

    def list_executions(
        self,
        limit: int,
        offset: int,
        platform: ExecutionPlatform | None = None,
        status: ExecutionStatus | None = None,
    ) -> ExecutionListResponse:
        """按可选平台与状态筛选后分页返回执行任务, 最近更新的任务排在前面."""
        where_sql, params = self._execution_filters(platform, status)
        with self._connection() as connection:
            count_row = connection.execute(
                # where_sql 只由固定列名常量拼接, 所有值均通过参数绑定传入.
                f"SELECT COUNT(*) AS total FROM platform_executions{where_sql}",  # noqa: S608
                params,
            ).fetchone()
            rows = connection.execute(
                # where_sql 只由固定列名常量拼接, 所有值均通过参数绑定传入.
                f"SELECT id FROM platform_executions{where_sql} "  # noqa: S608
                "ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
        total = int(count_row["total"]) if count_row is not None else 0
        return ExecutionListResponse(
            items=[self.get_execution(str(row["id"])) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    def list_inventory_health_records(self) -> list[InventoryHealthRecord]:
        """只读返回库存健康计算所需的最小执行投影, 不创建或迁移任何表结构."""
        with database_connection(self._database_target, read_only=True) as connection:
            if not self._execution_table_exists(connection):
                return []
            columns = self._execution_columns(connection)
            # 旧 SQLite 执行表可能尚未包含库存字段; 查询时给出安全默认值, 禁止借机执行迁移.
            has_inventory = "inventory_quantity" in columns
            has_pause_source = "paused_by_inventory" in columns
            # 仅从四种固定 SQL 中选择, 不把数据库元数据拼入查询文本.
            if has_inventory and has_pause_source:
                rows = connection.execute(
                    """
                    SELECT id, listing_task_id, listing_version, sku, platform, external_id,
                           status, inventory_quantity, paused_by_inventory, updated_at
                    FROM platform_executions
                    ORDER BY updated_at DESC, id DESC
                    """
                ).fetchall()
            elif has_inventory:
                rows = connection.execute(
                    """
                    SELECT id, listing_task_id, listing_version, sku, platform, external_id,
                           status, inventory_quantity, 0 AS paused_by_inventory, updated_at
                    FROM platform_executions
                    ORDER BY updated_at DESC, id DESC
                    """
                ).fetchall()
            elif has_pause_source:
                rows = connection.execute(
                    """
                    SELECT id, listing_task_id, listing_version, sku, platform, external_id,
                           status, NULL AS inventory_quantity, paused_by_inventory, updated_at
                    FROM platform_executions
                    ORDER BY updated_at DESC, id DESC
                    """
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT id, listing_task_id, listing_version, sku, platform, external_id,
                           status, NULL AS inventory_quantity,
                           0 AS paused_by_inventory, updated_at
                    FROM platform_executions
                    ORDER BY updated_at DESC, id DESC
                    """
                ).fetchall()
        return [
            InventoryHealthRecord(
                id=str(row["id"]),
                listing_task_id=str(row["listing_task_id"]),
                listing_version=int(row["listing_version"]),
                sku=str(row["sku"]),
                platform=str(row["platform"]),
                external_id=str(row["external_id"]) if row["external_id"] is not None else None,
                status=ExecutionStatus(str(row["status"])),
                inventory_quantity=(
                    int(row["inventory_quantity"])
                    if row["inventory_quantity"] is not None
                    else None
                ),
                paused_by_inventory=bool(row["paused_by_inventory"]),
                updated_at=datetime.fromisoformat(str(row["updated_at"])),
            )
            for row in rows
        ]

    def _execution_table_exists(self, connection: sqlite3.Connection) -> bool:
        """只读确认执行主表存在; PostgreSQL 不依赖 SQLite 专有 PRAGMA."""
        if is_postgres_target(self._database_target):
            row = connection.execute(
                "SELECT to_regclass('public.platform_executions') AS table_name"
            ).fetchone()
            return row is not None and row["table_name"] is not None
        row = connection.execute(
            "SELECT 1 AS found FROM sqlite_master "
            "WHERE type = 'table' AND name = 'platform_executions'"
        ).fetchone()
        return row is not None

    def _execution_columns(self, connection: sqlite3.Connection) -> set[str]:
        """只读取得执行主表列名, 用于兼容尚未迁移库存字段的历史库."""
        if is_postgres_target(self._database_target):
            rows = connection.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'platform_executions'"
            ).fetchall()
            return {str(row["column_name"]) for row in rows}
        rows = connection.execute("PRAGMA table_info(platform_executions)").fetchall()
        return {str(row["name"]) for row in rows}

    @staticmethod
    def _execution_filters(
        platform: ExecutionPlatform | None,
        status: ExecutionStatus | None,
    ) -> tuple[str, tuple[str, ...]]:
        """构造参数化筛选条件, 列表与总数查询复用同一条件避免口径漂移."""
        clauses: list[str] = []
        params: list[str] = []
        # 所有用户输入都通过占位符绑定, 不拼接进 SQL 片段.
        if platform is not None:
            clauses.append("platform = ?")
            params.append(platform)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return where_sql, tuple(params)

    @staticmethod
    def _fetch_row(connection: sqlite3.Connection, execution_id: str) -> sqlite3.Row:
        """读取执行主记录, 不存在时抛出带编号的业务异常."""
        row = connection.execute(
            "SELECT * FROM platform_executions WHERE id = ?", (execution_id,)
        ).fetchone()
        if row is None:
            raise ExecutionNotFoundError(f"平台执行任务 {execution_id} 不存在")
        return row

    @staticmethod
    def _insert_event(
        connection: sqlite3.Connection,
        execution_id: str,
        event_type: str,
        actor: str,
        occurred_at: str,
        detail: str | None,
    ) -> None:
        """在当前事务中追加审计事件, 禁止后续更新或删除."""
        connection.execute(
            """
            INSERT INTO execution_events (execution_id, event_type, actor, occurred_at, detail)
            VALUES (?, ?, ?, ?, ?)
            """,
            (execution_id, event_type, actor, occurred_at, detail),
        )
