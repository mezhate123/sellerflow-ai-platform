"""PostgreSQL 备份自动化测试: 全程模拟 Docker 与数据库, 不连接真实环境."""

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from sellerflow import db_backup
from sellerflow.db_backup import (
    RUN_LOCK_FILENAME,
    RUN_STATUS_FILENAME,
    SNAPSHOT_TABLES,
    BackupError,
    BackupManifest,
    BackupRunReport,
    create_backup,
    restore_and_verify,
    run_backup_and_verify,
)

SOURCE_URL = "postgresql://sellerflow:super-secret@127.0.0.1:5432/sellerflow"
CONTAINER = "sellerflow-postgres"
REVISION = "20261231_0013"
DUMP_BYTES = b"deterministic-dump"
TABLE_COUNTS = {table: 0 for table in SNAPSHOT_TABLES}
TABLE_COUNTS["listing_tasks"] = 1
SENSITIVE_ERROR = (
    "postgresql://sellerflow:super-secret@127.0.0.1:5432/sellerflow "
    "Authorization: Bearer cookie Cookie Traceback"
)
SENSITIVE_TOKENS = (
    "super-secret",
    "postgresql://",
    "Authorization",
    "Bearer",
    "Cookie",
    "Traceback",
)


def assert_no_sensitive(value: object) -> None:
    """确认运行报告、状态或异常文本不含连接串、凭据、请求头或堆栈."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    for token in SENSITIVE_TOKENS:
        assert token not in text


def write_manifest(
    directory: Path,
    *,
    content: bytes = DUMP_BYTES,
    revision: str = REVISION,
    table_counts: dict[str, int] | None = None,
    backup_name: str | None = "sellerflow-test.dump",
    filename: str = "sellerflow-test.dump",
    manifest_name: str = "sellerflow-test.json",
) -> Path:
    """写入可控测试清单, 可选择不创建对应转储以验证缺失文件分支."""
    if backup_name is not None:
        (directory / backup_name).write_bytes(content)
    manifest = BackupManifest(
        created_at=datetime(2026, 12, 31, tzinfo=UTC),
        source_database="sellerflow",
        alembic_revision=revision,
        table_counts=table_counts or {"listing_tasks": 1},
        filename=filename,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    path = directory / manifest_name
    path.write_text(manifest.model_dump_json(), encoding="utf-8")
    return path


def snapshot_sequence(
    calls: list[str],
    *,
    restored_revision: str = REVISION,
    restored_counts: dict[str, int] | None = None,
) -> object:
    """返回记录原库与隔离库地址的确定性快照函数, 用于验证恢复核对."""

    def snapshot(url: str) -> tuple[str, dict[str, int]]:
        """按目标是否为隔离库返回一致或刻意不一致的迁移版本和行数."""
        calls.append(url)
        if "/sellerflow_restore_" in url:
            return restored_revision, dict(restored_counts or TABLE_COUNTS)
        return REVISION, dict(TABLE_COUNTS)

    return snapshot


def fail_if_docker_called(command: list[str], **options: object) -> None:
    """若代码在校验失败前仍尝试调用 Docker, 立即让测试失败."""
    del command, options
    raise AssertionError("Docker 不应在预校验失败时被调用")


class FakeDocker:
    """用内存行为模拟备份、恢复与清理命令, 并记录完整调用顺序."""

    def __init__(
        self,
        *,
        pg_dump_returncode: int = 0,
        cleanup_error: Exception | None = None,
    ) -> None:
        """配置备份命令退出码和容器临时文件清理异常."""
        self.calls: list[list[str]] = []
        self.pg_dump_returncode = pg_dump_returncode
        self.cleanup_error = cleanup_error

    def run(
        self,
        command: list[str],
        **options: object,
    ) -> subprocess.CompletedProcess[str]:
        """模拟 Docker CLI, 在容器向主机复制时写出确定性转储内容."""
        del options
        self.calls.append(command)
        if len(command) > 3 and command[1] == "exec" and command[3] == "rm":
            if self.cleanup_error is not None:
                raise self.cleanup_error
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        if (
            len(command) > 3
            and command[1] == "exec"
            and command[3] == "pg_dump"
            and self.pg_dump_returncode != 0
        ):
            return subprocess.CompletedProcess(
                command,
                self.pg_dump_returncode,
                stdout="",
                stderr=SENSITIVE_ERROR,
            )
        if len(command) > 3 and command[1] == "cp" and command[2].startswith(f"{CONTAINER}:"):
            Path(command[3]).write_bytes(DUMP_BYTES)
        stdout = "0\n" if len(command) > 3 and command[3] == "psql" else ""
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")


def normalized_operations(commands: list[list[str]]) -> list[str]:
    """把 Docker 命令压缩成稳定操作序列, 便于断言备份与恢复先后关系."""
    operations: list[str] = []
    for command in commands:
        if command[1] == "cp":
            operations.append("copy_out" if command[2].startswith(f"{CONTAINER}:") else "copy_in")
        elif command[3] == "rm":
            operations.append("cleanup")
        elif command[3] == "psql":
            operations.append("database_exists")
        else:
            operations.append(command[3])
    return operations


def test_snapshot_tables_match_all_migrations() -> None:
    """固定快照清单必须覆盖全部迁移表, 防止后续结构变更漏备份行数."""
    migration_dir = Path(__file__).resolve().parents[1] / "migrations" / "versions"
    migrated = {"alembic_version"}
    for migration in sorted(migration_dir.glob("*.py")):
        source = migration.read_text(encoding="utf-8")
        migrated.update(
            re.findall(
                r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-z_]+)",
                source,
                flags=re.IGNORECASE,
            )
        )
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "op"
                and node.func.attr == "create_table"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                migrated.add(node.args[0].value)

    assert set(SNAPSHOT_TABLES) == migrated
    assert len(SNAPSHOT_TABLES) == len(set(SNAPSHOT_TABLES))


def test_automatic_backup_run_writes_safe_status_and_removes_restore_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """自动任务应按顺序备份、恢复核对、删除隔离库并原子记录无敏感信息状态."""
    snapshot_urls: list[str] = []
    fake_docker = FakeDocker()
    monkeypatch.setattr(db_backup, "_snapshot", snapshot_sequence(snapshot_urls))
    monkeypatch.setattr(db_backup.subprocess, "run", fake_docker.run)
    output_dir = tmp_path / "backups"

    report = run_backup_and_verify(SOURCE_URL, output_dir, keep=7)

    assert report.status == "succeeded"
    assert report.backup_filename is not None
    assert report.manifest_filename is not None
    assert report.backup_size_bytes == len(DUMP_BYTES)
    assert report.error_code is None
    assert report.error_message is None
    assert report.restore_database is not None
    assert re.fullmatch(
        r"sellerflow_restore_auto_[0-9a-f]{12}",
        report.restore_database,
    )
    assert report.restore_removed is True
    assert report.finished_at >= report.started_at
    assert (output_dir / report.backup_filename).read_bytes() == DUMP_BYTES
    manifest_path = output_dir / report.manifest_filename
    assert manifest_path.is_file()
    assert len(snapshot_urls) == 2
    assert snapshot_urls[0] == SOURCE_URL
    assert urlsplit(snapshot_urls[1]).path == f"/{report.restore_database}"
    assert normalized_operations(fake_docker.calls) == [
        "pg_dump",
        "copy_out",
        "cleanup",
        "copy_in",
        "database_exists",
        "createdb",
        "pg_restore",
        "dropdb",
        "cleanup",
    ]
    assert not (output_dir / RUN_LOCK_FILENAME).exists()
    status_text = (output_dir / RUN_STATUS_FILENAME).read_text(encoding="utf-8")
    assert json.loads(status_text) == report.model_dump(mode="json")
    assert_no_sensitive(report.model_dump(mode="json"))
    assert_no_sensitive(status_text)
    assert_no_sensitive(manifest_path.read_text(encoding="utf-8"))


def test_restore_verification_mismatch_keeps_backup_and_restore_database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """恢复版本或行数不一致时应保留转储和隔离库, 并报告固定中文原因."""
    mismatched_counts = dict(TABLE_COUNTS)
    mismatched_counts["listing_tasks"] = 2
    snapshot_urls: list[str] = []
    fake_docker = FakeDocker()
    monkeypatch.setattr(
        db_backup,
        "_snapshot",
        snapshot_sequence(snapshot_urls, restored_counts=mismatched_counts),
    )
    monkeypatch.setattr(db_backup.subprocess, "run", fake_docker.run)
    output_dir = tmp_path / "backups"

    report = run_backup_and_verify(SOURCE_URL, output_dir)

    assert report.status == "failed"
    assert report.error_code == "restore_verification_mismatch"
    # 固定中文原因中的全角逗号属于稳定对外契约, 不得改成半角.
    assert report.error_message == (
        "恢复后的迁移版本或表行数与备份清单不一致，隔离库已保留供排查"  # noqa: RUF001
    )
    assert report.backup_filename is not None
    assert report.manifest_filename is not None
    assert (output_dir / report.backup_filename).is_file()
    assert (output_dir / report.manifest_filename).is_file()
    assert report.restore_database is not None
    assert report.restore_removed is False
    assert "dropdb" not in normalized_operations(fake_docker.calls)
    assert normalized_operations(fake_docker.calls)[-1] == "cleanup"
    status_text = (output_dir / RUN_STATUS_FILENAME).read_text(encoding="utf-8")
    assert json.loads(status_text)["error_code"] == "restore_verification_mismatch"
    assert_no_sensitive(status_text)


def test_docker_failure_returns_fixed_error_without_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Docker 失败时不能把包含连接串或凭据的 stderr 写入状态文件."""
    snapshot_urls: list[str] = []
    fake_docker = FakeDocker(pg_dump_returncode=7)
    monkeypatch.setattr(db_backup, "_snapshot", snapshot_sequence(snapshot_urls))
    monkeypatch.setattr(db_backup.subprocess, "run", fake_docker.run)
    output_dir = tmp_path / "backups"

    report = run_backup_and_verify(SOURCE_URL, output_dir)

    assert report.status == "failed"
    assert report.error_code == "docker_command_failed"
    assert report.error_message == "Docker 备份命令失败"
    assert report.backup_filename is None
    assert report.restore_database is None
    assert list(output_dir.glob("*.dump")) == []
    assert normalized_operations(fake_docker.calls) == ["pg_dump", "cleanup"]
    status_text = (output_dir / RUN_STATUS_FILENAME).read_text(encoding="utf-8")
    assert_no_sensitive(report.model_dump(mode="json"))
    assert_no_sensitive(status_text)


def test_unexpected_backup_exception_is_sanitized(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未预期异常只能落为固定错误码和原因, 不能回显原始异常或路径."""

    def explode(*args: object, **kwargs: object) -> object:
        """模拟带敏感上下文的底层异常."""
        del args, kwargs
        raise RuntimeError(SENSITIVE_ERROR)

    monkeypatch.setattr(db_backup, "create_backup", explode)
    output_dir = tmp_path / "backups"

    report = run_backup_and_verify(SOURCE_URL, output_dir)

    assert report.status == "failed"
    assert report.error_code == "unexpected_backup_failure"
    # 该值是运行状态文件对外承诺的固定中文文案, 必须保留全角逗号.
    assert report.error_message == "自动备份与恢复验证失败，请检查运行环境和备份目录"  # noqa: RUF001
    assert report.backup_filename is None
    assert not (output_dir / RUN_LOCK_FILENAME).exists()
    status_text = (output_dir / RUN_STATUS_FILENAME).read_text(encoding="utf-8")
    assert_no_sensitive(report.model_dump(mode="json"))
    assert_no_sensitive(status_text)


def test_container_cleanup_failure_does_not_mask_original_backup_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """容器内临时文件清理异常不能覆盖导致备份失败的原始固定错误."""
    snapshot_urls: list[str] = []
    monkeypatch.setattr(db_backup, "_snapshot", snapshot_sequence(snapshot_urls))

    def fail_with_cleanup_error(
        command: list[str],
        **options: object,
    ) -> subprocess.CompletedProcess[str]:
        """让删除命令抛异常, 其余 Docker 命令返回明确失败."""
        del options
        if len(command) > 3 and command[3] == "rm":
            raise RuntimeError(SENSITIVE_ERROR)
        return subprocess.CompletedProcess(
            command,
            9,
            stdout="",
            stderr=SENSITIVE_ERROR,
        )

    monkeypatch.setattr(db_backup.subprocess, "run", fail_with_cleanup_error)

    with pytest.raises(BackupError) as error:
        create_backup(SOURCE_URL, tmp_path / "backups")

    assert error.value.code == "docker_command_failed"
    assert_no_sensitive(str(error.value))


def test_restore_rejects_invalid_or_original_database_before_docker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """恢复目标必须使用隔离前缀, 且不能指向当前业务库自身."""
    manifest = write_manifest(tmp_path)
    monkeypatch.setattr(db_backup.subprocess, "run", fail_if_docker_called)

    with pytest.raises(BackupError) as invalid:
        restore_and_verify(manifest, SOURCE_URL, target_database="sellerflow")
    assert invalid.value.code == "invalid_restore_target"

    source_as_restore = (
        "postgresql://sellerflow:super-secret@127.0.0.1:5432/sellerflow_restore_source"
    )
    with pytest.raises(BackupError) as protected:
        restore_and_verify(
            manifest,
            source_as_restore,
            target_database="sellerflow_restore_source",
        )
    assert protected.value.code == "protected_restore_target"


@pytest.mark.parametrize("manifest_state", ["missing", "corrupt"])
def test_restore_rejects_missing_or_corrupt_manifest_before_docker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    manifest_state: str,
) -> None:
    """清单缺失或不是合法 JSON 时应在任何 Docker 调用前拒绝."""
    manifest = tmp_path / "sellerflow-test.json"
    if manifest_state == "corrupt":
        manifest.write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr(db_backup.subprocess, "run", fail_if_docker_called)

    with pytest.raises(BackupError) as error:
        restore_and_verify(
            manifest,
            SOURCE_URL,
            target_database="sellerflow_restore_safe",
        )

    assert error.value.code == "invalid_manifest"


def test_restore_rejects_manifest_path_traversal_before_docker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """清单中的文件名不得借助父目录跳转读取或删除其他文件."""
    backups = tmp_path / "backups"
    backups.mkdir()
    protected = tmp_path / "protected.txt"
    protected.write_text("preserve-me", encoding="utf-8")
    manifest = write_manifest(
        backups,
        backup_name=None,
        filename="../protected.txt",
        manifest_name="sellerflow-traversal.json",
    )
    monkeypatch.setattr(db_backup.subprocess, "run", fail_if_docker_called)

    with pytest.raises(BackupError) as error:
        restore_and_verify(
            manifest,
            SOURCE_URL,
            target_database="sellerflow_restore_safe",
        )

    assert error.value.code == "invalid_manifest_filename"
    assert protected.read_text(encoding="utf-8") == "preserve-me"


def test_restore_rejects_missing_or_tampered_backup_before_docker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """对应转储缺失或摘要不匹配时不得启动恢复数据库流程."""
    missing_dir = tmp_path / "missing"
    missing_dir.mkdir()
    missing = write_manifest(missing_dir, backup_name=None)
    tampered_dir = tmp_path / "tampered"
    tampered_dir.mkdir()
    tampered = write_manifest(tampered_dir)
    (tampered_dir / "sellerflow-test.dump").write_bytes(b"tampered")
    monkeypatch.setattr(db_backup.subprocess, "run", fail_if_docker_called)

    with pytest.raises(BackupError) as missing_error:
        restore_and_verify(
            missing,
            SOURCE_URL,
            target_database="sellerflow_restore_safe",
        )
    assert missing_error.value.code == "backup_file_missing"

    with pytest.raises(BackupError) as tampered_error:
        restore_and_verify(
            tampered,
            SOURCE_URL,
            target_database="sellerflow_restore_safe",
        )
    assert tampered_error.value.code == "backup_checksum_mismatch"


def test_backup_requires_positive_retention_before_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """保留数量为零时在读取数据库或调用 Docker 前拒绝, 防止误删恢复点."""

    def unexpected_snapshot(url: str) -> tuple[str, dict[str, int]]:
        """若保留参数校验失效则立即让测试失败."""
        del url
        raise AssertionError("保留数量非法时不应读取数据库")

    monkeypatch.setattr(db_backup, "_snapshot", unexpected_snapshot)
    output_dir = tmp_path / "never-created"

    with pytest.raises(BackupError) as error:
        create_backup(SOURCE_URL, output_dir, keep=0)

    assert error.value.code == "invalid_retention"
    assert not output_dir.exists()


def test_retention_does_not_follow_manifest_path_traversal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """轮转旧清单时只接受受限备份文件名, 不能删除输出目录外文件."""
    output_dir = tmp_path / "backups"
    output_dir.mkdir()
    protected = tmp_path / "protected.txt"
    protected.write_text("preserve-me", encoding="utf-8")
    old_manifest = output_dir / "sellerflow-old.json"
    old_manifest.write_text(
        json.dumps({"filename": "../protected.txt"}),
        encoding="utf-8",
    )
    os.utime(old_manifest, (1, 1))
    snapshot_urls: list[str] = []
    fake_docker = FakeDocker()
    monkeypatch.setattr(db_backup, "_snapshot", snapshot_sequence(snapshot_urls))
    monkeypatch.setattr(db_backup.subprocess, "run", fake_docker.run)

    backup_path, _ = create_backup(SOURCE_URL, output_dir, keep=1)

    assert backup_path.is_file()
    assert protected.read_text(encoding="utf-8") == "preserve-me"
    assert not old_manifest.exists()


def test_scheduled_run_lock_conflict_preserves_existing_lock_and_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已有任务锁时不得覆盖既有状态、删除他人锁或启动备份恢复."""
    output_dir = tmp_path / "backups"
    output_dir.mkdir()
    lock_path = output_dir / RUN_LOCK_FILENAME
    status_path = output_dir / RUN_STATUS_FILENAME
    lock_path.write_text("existing-lock", encoding="utf-8")
    status_path.write_text("existing-status", encoding="utf-8")

    def unexpected_snapshot(url: str) -> tuple[str, dict[str, int]]:
        """锁冲突后不应读取数据库快照."""
        del url
        raise AssertionError("锁冲突时不应启动数据库快照")

    monkeypatch.setattr(db_backup, "_snapshot", unexpected_snapshot)
    monkeypatch.setattr(db_backup.subprocess, "run", fail_if_docker_called)

    with pytest.raises(BackupError) as error:
        run_backup_and_verify(SOURCE_URL, output_dir)

    assert error.value.code == "backup_already_running"
    assert lock_path.read_text(encoding="utf-8") == "existing-lock"
    assert status_path.read_text(encoding="utf-8") == "existing-status"


def test_lock_cleanup_failure_does_not_mask_failed_run_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """锁文件清理失败只能留下锁, 不能用异常覆盖已安全记录的备份失败."""
    output_dir = tmp_path / "backups"
    output_dir.mkdir()
    lock_path = output_dir / RUN_LOCK_FILENAME
    snapshot_urls: list[str] = []
    fake_docker = FakeDocker(pg_dump_returncode=5)
    monkeypatch.setattr(db_backup, "_snapshot", snapshot_sequence(snapshot_urls))
    monkeypatch.setattr(db_backup.subprocess, "run", fake_docker.run)
    real_unlink = Path.unlink

    def guarded_unlink(self: Path, missing_ok: bool = False) -> None:
        """只让本次运行锁的清理失败, 其余临时文件保持正常行为."""
        if self == lock_path:
            raise PermissionError(SENSITIVE_ERROR)
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", guarded_unlink)

    report = run_backup_and_verify(SOURCE_URL, output_dir)

    assert report.status == "failed"
    assert report.error_code == "docker_command_failed"
    assert lock_path.is_file()
    status_text = (output_dir / RUN_STATUS_FILENAME).read_text(encoding="utf-8")
    assert json.loads(status_text)["error_code"] == "docker_command_failed"
    assert_no_sensitive(status_text)


def test_status_write_failure_is_sanitized_and_keeps_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """状态文件写入失败应返回固定错误并保留已通过恢复校验的备份."""
    snapshot_urls: list[str] = []
    fake_docker = FakeDocker()
    monkeypatch.setattr(db_backup, "_snapshot", snapshot_sequence(snapshot_urls))
    monkeypatch.setattr(db_backup.subprocess, "run", fake_docker.run)
    real_replace = os.replace

    def guarded_replace(source: str | Path, destination: str | Path) -> None:
        """只让运行状态文件原子替换抛异常, 备份清单仍正常落盘."""
        if Path(destination).name == RUN_STATUS_FILENAME:
            raise RuntimeError(SENSITIVE_ERROR)
        real_replace(source, destination)

    monkeypatch.setattr(db_backup.os, "replace", guarded_replace)
    output_dir = tmp_path / "backups"

    with pytest.raises(BackupError) as error:
        run_backup_and_verify(SOURCE_URL, output_dir)

    assert error.value.code == "status_write_failed"
    assert str(error.value) == "无法写入备份运行状态文件"
    assert len(list(output_dir.glob("*.dump"))) == 1
    assert len(list(output_dir.glob("*.json"))) == 1
    assert not (output_dir / RUN_STATUS_FILENAME).exists()
    assert not (output_dir / RUN_LOCK_FILENAME).exists()
    assert_no_sensitive(str(error.value))


def test_cli_failed_scheduled_run_exits_with_fixed_reason(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """命令行自动运行失败必须非零退出, 且只输出固定错误码和中文原因."""

    def fake_from_environment(
        cls: type[db_backup.ReviewTaskStore],
    ) -> SimpleNamespace:
        """提供不读取真实环境变量的 PostgreSQL 存储替身."""
        del cls
        return SimpleNamespace(database_target=SOURCE_URL)

    def failed_run(
        target_url: str,
        output_dir: Path,
        *,
        keep: int,
    ) -> BackupRunReport:
        """返回已脱敏的失败运行报告, 验证 CLI 退出码和终端输出."""
        assert target_url == SOURCE_URL
        assert output_dir == Path("artifacts/backups")
        assert keep == 7
        now = datetime(2026, 12, 31, tzinfo=UTC)
        return BackupRunReport(
            started_at=now,
            finished_at=now,
            status="failed",
            error_code="docker_command_failed",
            error_message="Docker 备份命令失败",
        )

    monkeypatch.setattr(
        db_backup.ReviewTaskStore,
        "from_environment",
        classmethod(fake_from_environment),
    )
    monkeypatch.setattr(db_backup, "run_backup_and_verify", failed_run)
    monkeypatch.setattr(
        sys,
        "argv",
        ["sellerflow.db_backup", "scheduled-run"],
    )

    with pytest.raises(SystemExit) as exit_info:
        db_backup.main()

    output = str(exit_info.value.code)
    assert "docker_command_failed" in output
    assert "Docker 备份命令失败" in output
    assert_no_sensitive(output)
    captured = capsys.readouterr()
    assert_no_sensitive(captured.out)
    assert_no_sensitive(captured.err)
