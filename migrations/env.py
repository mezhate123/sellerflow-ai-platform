"""Alembic 运行环境: 数据库地址只读取本地环境配置, 不把密码写进配置文件."""

from alembic import context
from sqlalchemy import engine_from_config, pool

from sellerflow.listing.task_store import TaskStoreSettings

config = context.config


def _database_url() -> str:
    """读取 SELLERFLOW_DATABASE_URL 并转换为 SQLAlchemy psycopg 驱动地址."""
    target = TaskStoreSettings().database_url
    if not target or not target.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("数据库迁移只支持 SELLERFLOW_DATABASE_URL 指向 PostgreSQL")
    return target.replace("postgresql://", "postgresql+psycopg://", 1).replace(
        "postgres://", "postgresql+psycopg://", 1
    )


config.set_main_option("sqlalchemy.url", _database_url().replace("%", "%%"))
target_metadata = None


def run_migrations_offline() -> None:
    """离线模式只生成 SQL, 不连接数据库."""
    context.configure(url=config.get_main_option("sqlalchemy.url"), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式使用 psycopg 3 连接并执行当前版本迁移."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
