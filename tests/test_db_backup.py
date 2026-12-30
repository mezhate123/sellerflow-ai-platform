"""备份工具单元测试: 验证校验和、隔离库命名与保留参数在执行 Docker 前被检查."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sellerflow.db_backup import BackupError, BackupManifest, create_backup, restore_and_verify


def write_manifest(directory: Path, content: bytes = b"backup-content") -> Path:
    """写入测试备份和匹配清单, 返回清单路径."""
    backup = directory / "sellerflow-test.dump"
    backup.write_bytes(content)
    manifest = BackupManifest(
        created_at=datetime(2026, 12, 30, tzinfo=UTC),
        source_database="sellerflow",
        alembic_revision="20261230_0001",
        table_counts={"listing_tasks": 1},
        filename=backup.name,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    path = directory / "sellerflow-test.json"
    path.write_text(manifest.model_dump_json(), encoding="utf-8")
    return path


def test_restore_rejects_non_isolated_database_before_docker(tmp_path: Path) -> None:
    """恢复目标不是约定隔离前缀时立即拒绝, 不可能覆盖业务库."""
    manifest = write_manifest(tmp_path)

    with pytest.raises(BackupError, match="sellerflow_restore_"):
        restore_and_verify(
            manifest,
            "postgresql://sellerflow:admin@127.0.0.1:5432/sellerflow",
            target_database="sellerflow",
        )


def test_restore_rejects_tampered_backup_checksum(tmp_path: Path) -> None:
    """备份内容变化导致摘要不匹配时不调用 pg_restore."""
    manifest = write_manifest(tmp_path)
    (tmp_path / "sellerflow-test.dump").write_bytes(b"tampered")

    with pytest.raises(BackupError, match="SHA-256"):
        restore_and_verify(
            manifest,
            "postgresql://sellerflow:admin@127.0.0.1:5432/sellerflow",
            target_database="sellerflow_restore_safe",
        )


def test_backup_requires_positive_retention(tmp_path: Path) -> None:
    """保留数量为零时在运行 pg_dump 前拒绝, 防止误删所有恢复点."""
    with pytest.raises(BackupError, match="至少为 1"):
        create_backup(
            "postgresql://sellerflow:admin@127.0.0.1:5432/sellerflow",
            tmp_path,
            keep=0,
        )
