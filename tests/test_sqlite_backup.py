"""Tests for private, verified equipment database backups."""

import gzip
import os
import sqlite3
import stat
from pathlib import Path

import pytest

from studentsbme.infrastructure.sqlite_backup import create_equipment_backup


def make_equipment_db(path: Path, *, wal: bool = False):
    connection = sqlite3.connect(path)
    if wal:
        connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        "CREATE TABLE information (name TEXT PRIMARY KEY, definition TEXT, photo BLOB)"
    )
    connection.executemany(
        "INSERT INTO information (name, definition, photo) VALUES (?, ?, ?)",
        [
            ("ECG", "electrocardiograph", b"image-1"),
            ("Xray", "x-ray system", b"image-2"),
        ],
    )
    connection.commit()
    return connection


def inspect_archive(path: Path, destination: Path) -> int:
    restored = destination / "restored.db"
    with gzip.open(path, "rb") as source, restored.open("wb") as target:
        target.write(source.read())
    connection = sqlite3.connect(restored)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return connection.execute("SELECT COUNT(*) FROM information").fetchone()[0]
    finally:
        connection.close()


def test_equipment_backup_is_verified_and_restorable(tmp_path):
    source = tmp_path / "medical_device.db"
    make_equipment_db(source).close()

    artifact = create_equipment_backup(
        source,
        tmp_path / "private-backups",
        keep=3,
    )

    archive = tmp_path / "private-backups" / artifact.filename
    assert artifact.filename.startswith("medical_device-manual-")
    assert artifact.filename.endswith(".db.gz")
    assert artifact.size_bytes == archive.stat().st_size
    assert len(artifact.sha256) == 64
    assert inspect_archive(archive, tmp_path) == 2


def test_equipment_backup_includes_uncheckpointed_wal_data(tmp_path):
    source = tmp_path / "medical_device.db"
    connection = make_equipment_db(source, wal=True)
    try:
        assert (tmp_path / "medical_device.db-wal").exists()
        artifact = create_equipment_backup(source, tmp_path / "backups")
    finally:
        connection.close()

    assert inspect_archive(tmp_path / "backups" / artifact.filename, tmp_path) == 2


def test_equipment_backup_rotates_only_its_own_prefix(tmp_path):
    source = tmp_path / "medical_device.db"
    make_equipment_db(source).close()
    destination = tmp_path / "backups"
    (destination / "notes.txt").parent.mkdir(parents=True, exist_ok=True)
    (destination / "notes.txt").write_text("keep", encoding="utf-8")

    for _ in range(3):
        create_equipment_backup(source, destination, keep=2)

    assert len(list(destination.glob("medical_device-manual-*.db.gz"))) == 2
    assert (destination / "notes.txt").read_text(encoding="utf-8") == "keep"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits are required")
def test_equipment_backup_files_and_directory_are_private(tmp_path):
    source = tmp_path / "medical_device.db"
    make_equipment_db(source).close()
    destination = tmp_path / "private-backups"

    artifact = create_equipment_backup(source, destination)
    archive = destination / artifact.filename

    assert stat.S_IMODE(destination.stat().st_mode) == 0o700
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600


def test_equipment_backup_rejects_missing_or_symlink_sources(tmp_path):
    with pytest.raises(FileNotFoundError):
        create_equipment_backup(tmp_path / "missing.db", tmp_path / "backups")

    source = tmp_path / "medical_device.db"
    make_equipment_db(source).close()
    link = tmp_path / "linked.db"
    link.symlink_to(source)

    with pytest.raises(ValueError, match="symlink"):
        create_equipment_backup(link, tmp_path / "backups")
