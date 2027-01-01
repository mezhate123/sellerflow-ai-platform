"""PostgreSQL 逻辑备份、校验清单和隔离恢复演练工具."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from sellerflow.database import database_connection, is_postgres_target
from sellerflow.listing.task_store import ReviewTaskStore

SNAPSHOT_TABLES = (
    "alembic_version",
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
_RESTORE_NAME = re.compile(r"^sellerflow_restore_[a-z0-9_]{1,40}$")


class BackupError(Exception):
    """备份、校验或隔离恢复失败时抛出的业务异常."""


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
        raise BackupError("备份保留数量至少为 1")
    output_dir.mkdir(parents=True, exist_ok=True)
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
            raise BackupError("pg_dump 未生成有效备份文件")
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
        temp_host.unlink(missing_ok=True)
        final_path.unlink(missing_ok=True)
        manifest_path.unlink(missing_ok=True)
        raise
    finally:
        # 容器内临时文件无论成功失败都不保留备份明文.
        subprocess.run(  # noqa: S603 - 参数列表固定且不经过 shell.
            [docker_executable, "exec", container, "rm", "-f", container_tmp],
            capture_output=True,
            check=False,
        )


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
    manifest = BackupManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    source_user, source_database = _database_identity(target_url)
    if not _RESTORE_NAME.fullmatch(target_database):
        raise BackupError("恢复目标必须是 sellerflow_restore_ 开头的小写隔离库名")
    if target_database in {source_database, "postgres"}:
        raise BackupError("恢复目标不能是原业务库或 postgres 维护库")
    backup_path = manifest_path.parent / manifest.filename
    if not backup_path.is_file():
        raise BackupError("清单对应的备份文件不存在")
    if backup_path.stat().st_size != manifest.size_bytes or _sha256(backup_path) != manifest.sha256:
        raise BackupError("备份文件大小或 SHA-256 与清单不一致")

    container_tmp = f"/tmp/sellerflow-restore-{uuid4().hex}.dump"  # noqa: S108
    removed = False
    try:
        _docker(docker_executable, ["cp", str(backup_path), f"{container}:{container_tmp}"])
        exists = _database_exists(docker_executable, container, source_user, target_database)
        if exists and not replace:
            raise BackupError("隔离恢复库已存在; 确认可替换时显式传入 --replace")
        if exists:
            _docker(
                docker_executable,
                ["exec", container, "dropdb", "--force", "-U", source_user, target_database],
            )
        _docker(
            docker_executable, ["exec", container, "createdb", "-U", source_user, target_database]
        )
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
            raise BackupError("恢复后的迁移版本或表行数与备份清单不一致, 隔离库已保留供排查")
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
    finally:
        subprocess.run(  # noqa: S603 - 参数列表固定且不经过 shell.
            [docker_executable, "exec", container, "rm", "-f", container_tmp],
            capture_output=True,
            check=False,
        )


def _snapshot(url: str) -> tuple[str, dict[str, int]]:
    """读取迁移版本和固定业务表行数, 作为备份与恢复的一致性证据."""
    with database_connection(url, read_only=True) as connection:
        row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        revision = str(row["version_num"]) if row is not None else ""
        # 表名只来自本模块固定快照清单, 不接收调用方 SQL.
        counts = {
            table: int(
                connection.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()["total"]  # noqa: S608
            )
            for table in SNAPSHOT_TABLES
        }
    return revision, counts


def _database_identity(url: str) -> tuple[str, str]:
    if not is_postgres_target(url):
        raise BackupError("备份工具只支持 PostgreSQL")
    parsed = urlsplit(url)
    if not parsed.username or not parsed.path.lstrip("/"):
        raise BackupError("PostgreSQL 连接地址缺少用户或数据库名")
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
        raise BackupError("无法启动 Docker 命令") from exc
    if result.returncode != 0:
        # 只返回工具名和退出码, 不把可能含连接信息的 stderr 暴露到前端或日志.
        raise BackupError(f"Docker 备份命令失败, 退出码 {result.returncode}")
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json_atomic(path: Path, value: dict[str, object]) -> None:
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        temporary = Path(stream.name)
    os.replace(temporary, path)


def _apply_retention(directory: Path, keep: int) -> None:
    manifests = sorted(
        directory.glob("sellerflow-*.json"), key=lambda item: item.stat().st_mtime, reverse=True
    )
    for old_manifest in manifests[keep:]:
        try:
            value = json.loads(old_manifest.read_text(encoding="utf-8"))
            filename = str(value.get("filename", ""))
            if filename.startswith("sellerflow-") and filename.endswith(".dump"):
                (old_manifest.parent / filename).unlink(missing_ok=True)
            old_manifest.unlink(missing_ok=True)
        except (OSError, ValueError):
            continue


def main() -> None:
    """命令行入口: backup 创建备份, restore-verify 执行隔离恢复演练."""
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
    args = parser.parse_args()
    target = ReviewTaskStore.from_environment().database_target
    if not isinstance(target, str):
        raise SystemExit("SELLERFLOW_DATABASE_URL 未指向 PostgreSQL")
    try:
        if args.command == "backup":
            path, manifest = create_backup(target, args.output_dir, keep=args.keep)
            print(f"备份完成: {path} ({manifest.size_bytes} bytes), SHA-256 {manifest.sha256}")
        else:
            report = restore_and_verify(
                args.manifest,
                target,
                target_database=args.target_database,
                replace=args.replace,
                keep_restored=args.keep_restored,
            )
            print(f"恢复校验通过: {report.restored_database}, revision {report.alembic_revision}")
    except BackupError as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
