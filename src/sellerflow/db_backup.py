"""PostgreSQL 逻辑备份、校验清单和隔离恢复演练工具."""

# 对外固定中文原因必须保留全角标点, 避免被误改为不一致的半角文案.
# ruff: noqa: RUF001

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Generator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, ValidationError

from sellerflow.database import database_connection, is_postgres_target
from sellerflow.listing.task_store import ReviewTaskStore

SNAPSHOT_TABLES = (
    "alembic_version",
    "listing_tasks",
    "listing_task_versions",
    "listing_task_events",
    "listing_task_issue_resolutions",
    "listing_issue_accuracy_feedback",
    "listing_missed_issue_reports",
    "listing_rule_feedback_dispositions",
    "listing_task_comments",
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
_RESTORE_NAME = re.compile(r"^sellerflow_restore_[a-z0-9_]{1,40}$")
_BACKUP_FILENAME = re.compile(r"^sellerflow-[A-Za-z0-9_-]+\.dump$")
RUN_LOCK_FILENAME = "backup-run.lock"
RUN_STATUS_FILENAME = "backup-status.json"
_UNEXPECTED_BACKUP_CODE = "unexpected_backup_failure"
_PUBLIC_ERROR_MESSAGES = {
    "backup_failed": "自动备份与恢复验证失败",
    "invalid_retention": "备份保留数量至少为 1",
    "output_directory_failed": "无法创建备份输出目录",
    "backup_empty": "pg_dump 未生成有效备份文件",
    "invalid_manifest": "备份清单不存在或格式无效",
    "invalid_manifest_filename": "备份清单包含非法文件名",
    "invalid_restore_target": "恢复目标必须是 sellerflow_restore_ 开头的小写隔离库名",
    "protected_restore_target": "恢复目标不能是原业务库或 postgres 维护库",
    "backup_file_missing": "清单对应的备份文件不存在",
    "backup_checksum_mismatch": "备份文件大小或 SHA-256 与清单不一致",
    "restore_database_exists": "隔离恢复库已存在，确认可替换时请显式传入 --replace",
    "restore_verification_mismatch": "恢复后的迁移版本或表行数与备份清单不一致，隔离库已保留供排查",
    "postgresql_required": "备份工具只支持 PostgreSQL",
    "database_identity_missing": "PostgreSQL 连接地址缺少用户或数据库名",
    "snapshot_failed": "无法读取数据库迁移版本或表行数",
    "docker_unavailable": "无法启动 Docker 命令",
    "docker_command_failed": "Docker 备份命令失败",
    "backup_already_running": "已有备份任务正在运行，本次未执行",
    "backup_lock_failed": "无法创建备份运行锁",
    "status_write_failed": "无法写入备份运行状态文件",
    _UNEXPECTED_BACKUP_CODE: "自动备份与恢复验证失败，请检查运行环境和备份目录",
}


class BackupError(Exception):
    """备份、校验或隔离恢复失败时抛出的安全业务异常, 错误码不包含底层敏感信息."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "backup_failed",
        restore_database_created: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        # 恢复流程只上报已确认创建的隔离库, 不把仅用于尝试的随机名字误写成遗留资源.
        self.restore_database_created = restore_database_created


class BackupManifest(BaseModel):
    """与备份文件配套的版本化清单, 不包含数据库密码或完整连接地址."""

    model_config = ConfigDict(extra="forbid")

    format_version: Literal[1] = 1
    created_at: datetime
    source_database: str
    alembic_revision: str
    table_counts: dict[str, int]
    filename: str
    size_bytes: int
    sha256: str


class RestoreReport(BaseModel):
    """一次隔离恢复核对结果."""

    restored_database: str
    alembic_revision: str
    table_counts: dict[str, int]
    checksum_verified: bool = True
    removed_after_verification: bool


class BackupRunReport(BaseModel):
    """自动备份与隔离恢复验证的安全运行报告, 只记录固定错误码和脱敏摘要."""

    model_config = ConfigDict(extra="forbid")

    format_version: Literal[1] = 1
    started_at: datetime
    finished_at: datetime
    status: Literal["succeeded", "failed"]
    backup_filename: str | None = None
    backup_size_bytes: int | None = None
    manifest_filename: str | None = None
    restore_database: str | None = None
    restore_removed: bool | None = None
    error_code: str | None = None
    error_message: str | None = None


def create_backup(
    target_url: str,
    output_dir: Path,
    *,
    container: str = "sellerflow-postgres",
    keep: int = 7,
    docker_executable: str = "docker",
) -> tuple[Path, BackupManifest]:
    """通过本机 Docker 中 pg_dump 生成自定义格式备份和 SHA-256 清单, 成功后按数量清理旧备份."""
    user, database = _database_identity(target_url)
    if keep < 1:
        raise BackupError("备份保留数量至少为 1", code="invalid_retention")
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise BackupError("无法创建备份输出目录", code="output_directory_failed") from None
    now = datetime.now(UTC)
    stem = f"sellerflow-{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    filename = f"{stem}.dump"
    container_tmp = f"/tmp/{filename}"  # noqa: S108 - 容器内固定受限目录, 文件名由服务端随机生成.
    final_path = output_dir / filename
    manifest_path = output_dir / f"{stem}.json"
    temp_host = output_dir / f".{filename}.partial"
    revision, counts = _snapshot(target_url)
    try:
        _docker(
            docker_executable,
            [
                "exec",
                container,
                "pg_dump",
                "--format=custom",
                "--compress=6",
                f"--username={user}",
                f"--dbname={database}",
                f"--file={container_tmp}",
            ],
        )
        _docker(docker_executable, ["cp", f"{container}:{container_tmp}", str(temp_host)])
        if not temp_host.is_file() or temp_host.stat().st_size == 0:
            raise BackupError("pg_dump 未生成有效备份文件", code="backup_empty")
        os.replace(temp_host, final_path)
        manifest = BackupManifest(
            created_at=now,
            source_database=database,
            alembic_revision=revision,
            table_counts=counts,
            filename=filename,
            size_bytes=final_path.stat().st_size,
            sha256=_sha256(final_path),
        )
        _write_json_atomic(manifest_path, manifest.model_dump(mode="json"))
        _apply_retention(output_dir, keep)
        return final_path, manifest
    except Exception:
        with suppress(OSError):
            temp_host.unlink(missing_ok=True)
        with suppress(OSError):
            final_path.unlink(missing_ok=True)
        with suppress(OSError):
            manifest_path.unlink(missing_ok=True)
        raise
    finally:
        # 容器内临时文件无论成功失败都不保留备份明文.
        _remove_container_file(docker_executable, container, container_tmp)


def restore_and_verify(
    manifest_path: Path,
    target_url: str,
    *,
    target_database: str,
    container: str = "sellerflow-postgres",
    replace: bool = False,
    keep_restored: bool = False,
    docker_executable: str = "docker",
) -> RestoreReport:
    """校准备份后恢复到隔离库并逐项核对; 目标名和原库相同或非隔离前缀时直接拒绝."""
    try:
        manifest = BackupManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        raise BackupError("备份清单不存在或格式无效", code="invalid_manifest") from None
    if not _BACKUP_FILENAME.fullmatch(manifest.filename):
        raise BackupError("备份清单包含非法文件名", code="invalid_manifest_filename")
    source_user, source_database = _database_identity(target_url)
    if not _RESTORE_NAME.fullmatch(target_database):
        raise BackupError(
            "恢复目标必须是 sellerflow_restore_ 开头的小写隔离库名",
            code="invalid_restore_target",
        )
    if target_database in {source_database, "postgres"}:
        raise BackupError(
            "恢复目标不能是原业务库或 postgres 维护库",
            code="protected_restore_target",
        )
    backup_path = manifest_path.parent / manifest.filename
    if not backup_path.is_file():
        raise BackupError("清单对应的备份文件不存在", code="backup_file_missing")
    try:
        backup_size = backup_path.stat().st_size
        backup_digest = _sha256(backup_path)
    except OSError:
        raise BackupError("清单对应的备份文件不存在", code="backup_file_missing") from None
    if backup_size != manifest.size_bytes or backup_digest != manifest.sha256:
        raise BackupError("备份文件大小或 SHA-256 与清单不一致", code="backup_checksum_mismatch")

    container_tmp = f"/tmp/sellerflow-restore-{uuid4().hex}.dump"  # noqa: S108
    removed = False
    database_created = False
    try:
        _docker(docker_executable, ["cp", str(backup_path), f"{container}:{container_tmp}"])
        exists = _database_exists(docker_executable, container, source_user, target_database)
        if exists and not replace:
            raise BackupError(
                "隔离恢复库已存在; 确认可替换时显式传入 --replace",
                code="restore_database_exists",
            )
        if exists:
            _docker(
                docker_executable,
                ["exec", container, "dropdb", "--force", "-U", source_user, target_database],
            )
        _docker(
            docker_executable, ["exec", container, "createdb", "-U", source_user, target_database]
        )
        database_created = True
        _docker(
            docker_executable,
            [
                "exec",
                container,
                "pg_restore",
                "--no-owner",
                "--no-privileges",
                "--exit-on-error",
                "-U",
                source_user,
                "-d",
                target_database,
                container_tmp,
            ],
        )
        restored_url = _replace_database(target_url, target_database)
        revision, counts = _snapshot(restored_url)
        if revision != manifest.alembic_revision or counts != manifest.table_counts:
            raise BackupError(
                "恢复后的迁移版本或表行数与备份清单不一致, 隔离库已保留供排查",
                code="restore_verification_mismatch",
            )
        if not keep_restored:
            _docker(
                docker_executable,
                ["exec", container, "dropdb", "--force", "-U", source_user, target_database],
            )
            removed = True
        return RestoreReport(
            restored_database=target_database,
            alembic_revision=revision,
            table_counts=counts,
            removed_after_verification=removed,
        )
    except Exception as exc:
        # 只有 createdb 成功后才把隔离库写入运行报告; 失败时库保留供人工核对或清理.
        if database_created and isinstance(exc, BackupError):
            exc.restore_database_created = True
        raise
    finally:
        _remove_container_file(docker_executable, container, container_tmp)


def run_backup_and_verify(
    target_url: str,
    output_dir: Path,
    *,
    container: str = "sellerflow-postgres",
    keep: int = 7,
    docker_executable: str = "docker",
) -> BackupRunReport:
    """创建备份并自动隔离恢复核对, 以原子状态文件和固定错误码记录每次运行."""
    started_at = datetime.now(UTC)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise BackupError("无法创建备份输出目录", code="output_directory_failed") from None

    with _run_lock(output_dir, started_at):
        status: Literal["succeeded", "failed"] = "succeeded"
        backup_filename: str | None = None
        backup_size_bytes: int | None = None
        manifest_filename: str | None = None
        restore_database: str | None = None
        restore_removed: bool | None = None
        error_code: str | None = None
        error_message: str | None = None
        restore_target: str | None = None
        try:
            backup_path, manifest = create_backup(
                target_url,
                output_dir,
                container=container,
                keep=keep,
                docker_executable=docker_executable,
            )
            backup_filename = backup_path.name
            backup_size_bytes = manifest.size_bytes
            manifest_filename = backup_path.with_suffix(".json").name
            # 每次恢复使用唯一隔离库名, 避免上次异常中断遗留库阻塞后续定时运行.
            restore_target = f"sellerflow_restore_auto_{uuid4().hex[:12]}"
            restore_report = restore_and_verify(
                backup_path.with_suffix(".json"),
                target_url,
                target_database=restore_target,
                container=container,
                docker_executable=docker_executable,
            )
            restore_database = restore_target
            restore_removed = restore_report.removed_after_verification
        except BackupError as exc:
            status = "failed"
            error_code, error_message = _public_error(exc.code)
            if exc.restore_database_created and restore_target is not None:
                restore_database = restore_target
                restore_removed = False
        except Exception:
            # 底层连接、文件系统或容器异常可能带 URL、请求头或路径, 不写入状态文件.
            status = "failed"
            error_code, error_message = _public_error(_UNEXPECTED_BACKUP_CODE)

        report = BackupRunReport(
            started_at=started_at,
            finished_at=datetime.now(UTC),
            status=status,
            backup_filename=backup_filename,
            backup_size_bytes=backup_size_bytes,
            manifest_filename=manifest_filename,
            restore_database=restore_database,
            restore_removed=restore_removed,
            error_code=error_code,
            error_message=error_message,
        )
        _write_status(output_dir, report)
        return report


@contextmanager
def _run_lock(output_dir: Path, started_at: datetime) -> Generator[None]:
    """用原子排他锁阻止自动任务重叠; 进程异常退出后由运维确认无任务再人工清理."""
    lock_path = output_dir / RUN_LOCK_FILENAME
    try:
        descriptor = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise BackupError(
            "已有备份任务正在运行, 本次未执行", code="backup_already_running"
        ) from None
    except OSError:
        raise BackupError("无法创建备份运行锁", code="backup_lock_failed") from None
    open_descriptor: int | None = descriptor
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            open_descriptor = None
            # 锁文件只保存本机进程号和开始时间, 方便人工确认遗留锁归属.
            json.dump({"pid": os.getpid(), "started_at": started_at.isoformat()}, stream)
    except Exception:
        if open_descriptor is not None:
            with suppress(OSError):
                os.close(open_descriptor)
        with suppress(OSError):
            lock_path.unlink(missing_ok=True)
        raise BackupError("无法创建备份运行锁", code="backup_lock_failed") from None
    try:
        yield
    finally:
        # 清理锁失败不能覆盖真正的备份业务结果; 遗留锁由运维按运行手册确认后处理.
        with suppress(OSError):
            lock_path.unlink(missing_ok=True)


def _public_error(code: str) -> tuple[str, str]:
    """把内部错误码映射为固定中文说明, 未知错误统一收敛, 避免回显底层异常文本."""
    public_code = code if code in _PUBLIC_ERROR_MESSAGES else _UNEXPECTED_BACKUP_CODE
    return public_code, _PUBLIC_ERROR_MESSAGES[public_code]


def _write_status(output_dir: Path, report: BackupRunReport) -> None:
    """原子写入最近一次自动备份状态, 写入失败时返回固定错误而不暴露路径细节."""
    try:
        _write_json_atomic(
            output_dir / RUN_STATUS_FILENAME,
            report.model_dump(mode="json"),
        )
    except Exception:
        raise BackupError("无法写入备份运行状态文件", code="status_write_failed") from None


def _snapshot(url: str) -> tuple[str, dict[str, int]]:
    """读取迁移版本和固定业务表行数, 作为备份与恢复的一致性证据."""
    try:
        with database_connection(url, read_only=True) as connection:
            row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
            revision = str(row["version_num"]) if row is not None else ""
            # 表名只来自本模块固定快照清单, 不接收调用方 SQL.
            counts = {
                table: int(
                    connection.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()[  # noqa: S608
                        "total"
                    ]
                )
                for table in SNAPSHOT_TABLES
            }
    except Exception:
        # 连接异常可能包含数据库地址或驱动细节, 对外只报告固定中文原因.
        raise BackupError("无法读取数据库迁移版本或表行数", code="snapshot_failed") from None
    return revision, counts


def _database_identity(url: str) -> tuple[str, str]:
    if not is_postgres_target(url):
        raise BackupError("备份工具只支持 PostgreSQL", code="postgresql_required")
    parsed = urlsplit(url)
    if not parsed.username or not parsed.path.lstrip("/"):
        raise BackupError(
            "PostgreSQL 连接地址缺少用户或数据库名",
            code="database_identity_missing",
        )
    return parsed.username, parsed.path.lstrip("/")


def _replace_database(url: str, database: str) -> str:
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{database}", parsed.query, parsed.fragment))


def _database_exists(docker: str, container: str, user: str, database: str) -> bool:
    # 调用前已由 _RESTORE_NAME 白名单限制数据库名, 不含引号或 SQL 控制字符.
    query = f"SELECT 1 FROM pg_database WHERE datname='{database}'"  # noqa: S608
    result = _docker(
        docker, ["exec", container, "psql", "-U", user, "-d", "postgres", "-tAc", query]
    )
    return result.stdout.strip() == "1"


def _docker(docker: str, arguments: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(  # noqa: S603 - Docker 参数列表由内部构造且不经过 shell.
            [docker, *arguments], capture_output=True, text=True, check=False
        )
    except OSError as exc:
        raise BackupError("无法启动 Docker 命令", code="docker_unavailable") from exc
    if result.returncode != 0:
        # 只返回工具名和退出码, 不把可能含连接信息的 stderr 暴露到前端或日志.
        raise BackupError(
            f"Docker 备份命令失败, 退出码 {result.returncode}",
            code="docker_command_failed",
        )
    return result


def _remove_container_file(docker: str, container: str, path: str) -> None:
    """尽力删除容器内临时备份; 清理命令失败不覆盖原始备份或恢复结果."""
    # 清理只是收尾, 无论子进程抛错与否都不能覆盖原始备份或恢复业务结果.
    with suppress(Exception):
        subprocess.run(  # noqa: S603 - 参数列表固定且不经过 shell.
            [docker, "exec", container, "rm", "-f", path],
            capture_output=True,
            check=False,
        )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json_atomic(path: Path, value: dict[str, object]) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent, delete=False
        ) as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            temporary = Path(stream.name)
        os.replace(temporary, path)
    except Exception:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
        raise


def _apply_retention(directory: Path, keep: int) -> None:
    manifests = sorted(
        directory.glob("sellerflow-*.json"), key=lambda item: item.stat().st_mtime, reverse=True
    )
    for old_manifest in manifests[keep:]:
        try:
            value = json.loads(old_manifest.read_text(encoding="utf-8"))
            filename = str(value.get("filename", ""))
            if _BACKUP_FILENAME.fullmatch(filename):
                (old_manifest.parent / filename).unlink(missing_ok=True)
            old_manifest.unlink(missing_ok=True)
        except (OSError, ValueError):
            continue


def main() -> None:
    """命令行入口: backup 创建备份, restore-verify 隔离恢复, scheduled-run 自动校验并记录状态."""
    parser = argparse.ArgumentParser(description="SellerFlow PostgreSQL 备份与恢复校验")
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup_parser = subparsers.add_parser("backup")
    backup_parser.add_argument("--output-dir", type=Path, default=Path("artifacts/backups"))
    backup_parser.add_argument("--keep", type=int, default=7)
    restore_parser = subparsers.add_parser("restore-verify")
    restore_parser.add_argument("manifest", type=Path)
    restore_parser.add_argument("--target-database", required=True)
    restore_parser.add_argument("--replace", action="store_true")
    restore_parser.add_argument("--keep-restored", action="store_true")
    scheduled_parser = subparsers.add_parser("scheduled-run")
    scheduled_parser.add_argument("--output-dir", type=Path, default=Path("artifacts/backups"))
    scheduled_parser.add_argument("--keep", type=int, default=7)
    args = parser.parse_args()
    try:
        target = ReviewTaskStore.from_environment().database_target
    except Exception:
        raise SystemExit("无法读取数据库配置") from None
    if not isinstance(target, str):
        raise SystemExit("SELLERFLOW_DATABASE_URL 未指向 PostgreSQL")
    try:
        if args.command == "backup":
            path, manifest = create_backup(target, args.output_dir, keep=args.keep)
            print(f"备份完成: {path} ({manifest.size_bytes} bytes), SHA-256 {manifest.sha256}")
        elif args.command == "restore-verify":
            report = restore_and_verify(
                args.manifest,
                target,
                target_database=args.target_database,
                replace=args.replace,
                keep_restored=args.keep_restored,
            )
            print(f"恢复校验通过: {report.restored_database}, revision {report.alembic_revision}")
        else:
            run_report = run_backup_and_verify(target, args.output_dir, keep=args.keep)
            if run_report.status != "succeeded":
                raise SystemExit(
                    f"自动备份与恢复校验失败: {run_report.error_code} - {run_report.error_message}"
                )
            print(
                "自动备份与恢复校验通过: "
                f"{run_report.backup_filename}, 隔离库 {run_report.restore_database} 已清理"
            )
    except BackupError as exc:
        _, public_message = _public_error(exc.code)
        raise SystemExit(public_message) from None


if __name__ == "__main__":
    main()
