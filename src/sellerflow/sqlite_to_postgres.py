"""一次性把已有 SQLite 业务数据完整迁移到 PostgreSQL."""

import argparse
import sqlite3
from pathlib import Path

import psycopg
from psycopg import sql

from sellerflow.auth.store import AuthStore
from sellerflow.database import is_postgres_target
from sellerflow.execution.store import ExecutionStore
from sellerflow.inventory_sync.store import InventorySyncStore
from sellerflow.listing.review_sla_store import ReviewSlaStore
from sellerflow.listing.task_store import ReviewTaskStore
from sellerflow.rules.store import InventoryRuleStore

# 固定表顺序既便于审计, 也让测试数据按依赖方向复制; 表名不接受命令行任意输入.
_TABLES = (
    "listing_tasks",
    "listing_task_versions",
    "listing_task_events",
    "review_sla_notifications",
    "platform_executions",
    "execution_actions",
    "execution_events",
    "inventory_observations",
    "inventory_sync_runs",
    "inventory_sync_items",
    "inventory_sync_events",
    "inventory_rule_versions",
    "auth_users",
    "auth_sessions",
    "auth_events",
    "auth_login_attempts",
)

_SERIAL_TABLES = frozenset(
    {
        "listing_task_events",
        "review_sla_notifications",
        "execution_events",
        "inventory_observations",
        "inventory_sync_items",
        "inventory_sync_events",
        "auth_events",
    }
)


class MigrationConflictError(Exception):
    """目标表已有数据时拒绝覆盖, 防止重复迁移或混合两套存储."""


def migrate_sqlite_to_postgres(source: Path, target_url: str) -> dict[str, int]:
    """单事务复制所有已有表并核对行数; 任一错误回滚, 源 SQLite 只读不修改."""
    if not is_postgres_target(target_url):
        raise ValueError("迁移目标必须是 PostgreSQL URL")
    if not source.is_file():
        raise FileNotFoundError(f"SQLite 数据库不存在: {source}")

    # 先通过领域存储创建完整目标结构, 避免迁移脚本复制一份容易过期的 DDL.
    ReviewTaskStore(target_url).ensure_schema()
    ReviewSlaStore(target_url).ensure_schema()
    ExecutionStore(target_url).ensure_schema()
    # 规则存储的 ensure_schema 会写默认数据, 迁移时只建空结构并由源库决定是否复制规则.
    InventoryRuleStore(target_url).create_schema()
    InventorySyncStore(target_url).create_schema()
    AuthStore(target_url).ensure_schema()

    counts: dict[str, int] = {}
    source_connection = sqlite3.connect(f"file:{source.resolve().as_posix()}?mode=ro", uri=True)
    source_connection.row_factory = sqlite3.Row
    try:
        with psycopg.connect(target_url) as target:
            for table in _TABLES:
                exists = source_connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
                ).fetchone()
                if exists is None:
                    continue
                # 表名只来自本模块固定白名单, 不接受命令行或外部输入.
                rows = source_connection.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608
                with target.cursor() as cursor:
                    cursor.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table)))
                    existing = cursor.fetchone()
                    target_count = int(existing[0]) if existing is not None else 0
                if target_count > 0:
                    raise MigrationConflictError(f"目标表 {table} 非空, 已中止且未覆盖任何数据")
                if not rows:
                    counts[table] = 0
                    continue
                columns = [
                    str(item[1])
                    for item in source_connection.execute(f"PRAGMA table_info({table})")
                ]
                statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    sql.Identifier(table),
                    sql.SQL(", ").join(sql.Identifier(column) for column in columns),
                    sql.SQL(", ").join(sql.Placeholder() for _ in columns),
                )
                with target.cursor() as cursor:
                    cursor.executemany(
                        statement, [tuple(row[column] for column in columns) for row in rows]
                    )
                    if table in _SERIAL_TABLES:
                        # SQLite 自增值必须显式写回; 同步序列可避免迁移后下一行主键冲突.
                        cursor.execute(
                            sql.SQL(
                                "SELECT setval(pg_get_serial_sequence(%s, 'id'), "
                                "MAX(id), true) FROM {}"
                            ).format(sql.Identifier(table)),
                            (table,),
                        )
                counts[table] = len(rows)
            # 提交前再次比较行数, 让部分复制无法被误报为成功.
            for table, expected in counts.items():
                with target.cursor() as cursor:
                    cursor.execute(sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table)))
                    actual_row = cursor.fetchone()
                actual = int(actual_row[0]) if actual_row is not None else 0
                if actual != expected:
                    raise MigrationConflictError(
                        f"表 {table} 校验失败: 源 {expected} 行, 目标 {actual} 行"
                    )
            target.commit()
    finally:
        source_connection.close()
    return counts


def main() -> None:
    """提供一次性迁移命令; 默认目标读取当前环境的数据库配置."""
    parser = argparse.ArgumentParser(description="将 SellerFlow SQLite 数据迁移到 PostgreSQL")
    parser.add_argument("--source", type=Path, default=Path("data/sellerflow.db"))
    parser.add_argument("--target-url", default=None, help="默认读取 SELLERFLOW_DATABASE_URL")
    args = parser.parse_args()
    target = args.target_url or ReviewTaskStore.from_environment().database_target
    if not isinstance(target, str):
        raise SystemExit(
            "未配置 PostgreSQL 目标, 请设置 SELLERFLOW_DATABASE_URL 或传入 --target-url"
        )
    counts = migrate_sqlite_to_postgres(args.source, target)
    print("迁移完成并已校验行数:")
    for table, count in counts.items():
        print(f"  {table}: {count}")


if __name__ == "__main__":
    main()
