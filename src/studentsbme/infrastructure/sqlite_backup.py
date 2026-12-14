"""Verified, private, on-demand SQLite backup for the equipment catalogue."""

from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

_TEHRAN = ZoneInfo("Asia/Tehran")


@dataclass(frozen=True, slots=True)
class BackupArtifact:
    filename: str
    size_bytes: int
    sha256: str
    created_at: str


def _create_private_file(path: Path) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)


def _private_directory(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError("backup directory must not be a symlink")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.is_dir():
        raise NotADirectoryError(str(path))
    if os.name == "posix":
        os.chmod(path, 0o700)
    return path.resolve()


def _digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _digest_gzip_payload(path: Path) -> str:
    digest = hashlib.sha256()
    with gzip.open(path, "rb") as archive:
        for chunk in iter(lambda: archive.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _rotate(directory: Path, prefix: str, keep: int) -> None:
    archives = sorted(
        directory.glob(f"{prefix}*.db.gz"),
        key=lambda item: item.name,
        reverse=True,
    )
    for old in archives[max(1, keep):]:
        old.unlink(missing_ok=True)


def create_equipment_backup(
    source_path: str | Path,
    destination_dir: str | Path,
    *,
    keep: int = 5,
    prefix: str = "medical_device-manual-",
) -> BackupArtifact:
    """Create a WAL-consistent SQLite snapshot and publish only a verified gzip."""
    if type(keep) is not int or keep < 1:
        raise ValueError("keep must be a positive integer")
    if not prefix or Path(prefix).name != prefix or "/" in prefix or "\\" in prefix:
        raise ValueError("prefix must be a non-empty filename prefix")

    source = Path(source_path).expanduser()
    if source.is_symlink():
        raise ValueError("source database must not be a symlink")
    source = source.resolve()
    if not source.is_file():
        raise FileNotFoundError("equipment database does not exist")

    destination = _private_directory(Path(destination_dir).expanduser())
    created = datetime.now(_TEHRAN)
    stamp = created.strftime("%Y%m%d-%H%M%S-%f")
    final_path = destination / f"{prefix}{stamp}.db.gz"
    snapshot_path = destination / f".{prefix}{stamp}.tmp.db"
    archive_tmp = destination / f".{prefix}{stamp}.tmp.gz"

    try:
        _create_private_file(snapshot_path)
        source_connection = sqlite3.connect(str(source), timeout=30)
        try:
            snapshot_connection = sqlite3.connect(str(snapshot_path), timeout=30)
            try:
                source_connection.backup(snapshot_connection, pages=256, sleep=0.1)
                check = snapshot_connection.execute("PRAGMA integrity_check").fetchone()
                if not check or str(check[0]).casefold() != "ok":
                    raise RuntimeError("equipment backup integrity_check failed")
                snapshot_connection.commit()
            finally:
                snapshot_connection.close()
        finally:
            source_connection.close()

        expected_digest = _digest_file(snapshot_path)
        _create_private_file(archive_tmp)
        with snapshot_path.open("rb") as source_file, gzip.open(
            archive_tmp, "wb", compresslevel=6
        ) as archive_file:
            shutil.copyfileobj(source_file, archive_file)

        actual_digest = _digest_gzip_payload(archive_tmp)
        if actual_digest != expected_digest:
            raise RuntimeError("equipment backup gzip verification failed")

        os.replace(archive_tmp, final_path)
        if os.name == "posix":
            os.chmod(final_path, 0o600)
        _rotate(destination, prefix, keep)
    finally:
        snapshot_path.unlink(missing_ok=True)
        archive_tmp.unlink(missing_ok=True)

    return BackupArtifact(
        filename=final_path.name,
        size_bytes=final_path.stat().st_size,
        sha256=expected_digest,
        created_at=created.isoformat(timespec="seconds"),
    )


__all__ = ["BackupArtifact", "create_equipment_backup"]
