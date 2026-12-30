# ADR 0006：使用 PostgreSQL 作为本机及后续生产存储

## 背景

审核版本、幂等动作、库存观察、规则版本和认证事件都以 SQLite 本地文件运行。单机演示够用，但生产部署需要受管数据库、备份恢复、并发连接和后续版本化迁移。用户要求用 Windows Docker 优先接入 MySQL 或 PostgreSQL。

## 决策

- 选择 PostgreSQL 16，使用本机 Docker Compose 管理容器，只监听 `127.0.0.1`，数据放在独立命名卷。
- 通过 `SELLERFLOW_DATABASE_URL` 配置目标；设置时全部领域存储使用同一个 PostgreSQL，未设置时保留 SQLite 作为测试和兼容后端。
- 引入 psycopg 3，并用 `database.py` 统一连接、只读审计连接和少量方言转换。该适配器让现有确定性 SQL 和事务语义逐步迁移，不引入 ORM 重写。
- 提供 `sellerflow.sqlite_to_postgres` 一次性工具，固定表清单、单事务复制、保留自增序列并逐表核对；目标非空时拒绝覆盖。
- 使用 Alembic 管理 PostgreSQL 版本化 DDL；首个 revision 以 `IF NOT EXISTS` 建立既有完整基线，Compose 中 API 启动前执行 `alembic upgrade head`。
- 使用 psycopg_pool 提供进程内读写和独立只读连接池；读写池最多 10 个、只读池最多 5 个连接，事务结束归还。

## 结果与限制

现有的 4 个审核任务、版本、执行、库存、审计和本地管理员已真实迁入 PostgreSQL，并通过正式应用入口完成登录、读取和注销验证。普通 CI 继续使用临时 SQLite；`tests/test_postgres_integration.py` 在显式提供隔离 PostgreSQL 时运行。

业务存储仍保留 `CREATE TABLE IF NOT EXISTS` 供 SQLite 测试和兼容，但 PostgreSQL 正式结构变更统一通过 Alembic。首个迁移已验证空库升级、完整降级和再次升级；连接复用由真实 PostgreSQL 全链路测试覆盖。尚无自动备份、恢复演练和生产 TLS，不能把本次接入称为生产数据库硬化全部完成。
