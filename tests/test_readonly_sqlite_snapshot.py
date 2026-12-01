import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tools.create_readonly_sqlite_snapshot import create_readonly_snapshot  # noqa: E402


def _make_db(path, *, wal=False):
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT)")
    conn.executemany("INSERT INTO sample(value) VALUES (?)", [("one",), ("two",)])
    conn.commit()
    return conn


def test_snapshot_contains_wal_data_and_keeps_source_unchanged(tmp_path):
    source = tmp_path / "live.db"
    conn = _make_db(source, wal=True)
    snapshot = tmp_path / "snapshot.db"
    try:
        assert (tmp_path / "live.db-wal").exists()
        created = create_readonly_snapshot(str(source), str(snapshot))
        assert created == snapshot.resolve()
        assert conn.execute("SELECT COUNT(*) FROM sample").fetchone()[0] == 2
    finally:
        conn.close()

    with sqlite3.connect(snapshot) as restored:
        assert restored.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert restored.execute("SELECT COUNT(*) FROM sample").fetchone()[0] == 2


def test_snapshot_refuses_to_overwrite_existing_destination(tmp_path):
    source = tmp_path / "source.db"
    _make_db(source).close()
    destination = tmp_path / "snapshot.db"
    destination.write_bytes(b"keep existing data")

    with pytest.raises(FileExistsError):
        create_readonly_snapshot(str(source), str(destination))

    assert destination.read_bytes() == b"keep existing data"


def test_snapshot_missing_source_does_not_create_destination(tmp_path):
    destination = tmp_path / "snapshot.db"

    with pytest.raises(FileNotFoundError):
        create_readonly_snapshot(str(tmp_path / "missing.db"), str(destination))

    assert not destination.exists()


def test_snapshot_refuses_same_source_and_destination(tmp_path):
    source = tmp_path / "source.db"
    _make_db(source).close()

    with pytest.raises(ValueError, match="different files"):
        create_readonly_snapshot(str(source), str(source))

    with sqlite3.connect(source) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sample").fetchone()[0] == 2
