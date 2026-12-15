import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from apply_equipment_rewrites import FIELDS, apply_rewrites


def _make_database(path: Path, photo: bytes):
    with sqlite3.connect(path) as db:
        db.execute(
            """CREATE TABLE information (
                id INTEGER PRIMARY KEY,
                name TEXT UNIQUE NOT NULL,
                photo BLOB,
                types TEXT,
                definition TEXT,
                structure TEXT,
                operation TEXT,
                related_technologies TEXT,
                advantages_disadvantages TEXT,
                safety TEXT
            )"""
        )
        db.execute(
            """INSERT INTO information VALUES
            (1, 'xray', ?, 'old types', 'old definition', 'old structure',
             'old operation', 'old related', 'old advantages', 'old safety')""",
            (photo,),
        )
        db.execute(
            "CREATE TABLE device_maintenance_items (id INTEGER PRIMARY KEY, device_name TEXT, item_key TEXT)"
        )
        db.execute(
            "INSERT INTO device_maintenance_items (device_name, item_key) VALUES ('xray', 'calibration')"
        )


def _rewrite_file(path: Path, device_id: str, values: dict[str, str]):
    (path / f"{device_id}.py").write_text("REWRITE = " + repr(values) + "\n", encoding="utf-8")


def test_applies_reviewed_text_and_preserves_photos_and_maintenance(tmp_path):
    database = tmp_path / "source.db"
    output = tmp_path / "updated.db"
    rewrites = tmp_path / "rewrites"
    rewrites.mkdir()
    photo = b"\xff\xd8\xffsample"
    _make_database(database, photo)
    values = {field: f"new {field}" for field in FIELDS}
    _rewrite_file(rewrites, "xray", values)
    _rewrite_file(rewrites, "legacy", values)

    summary = apply_rewrites(database, rewrites, output)

    assert summary["database_rows"] == 1
    assert summary["rows_changed"] == 1
    assert summary["fields_changed"] == len(FIELDS)
    assert summary["photos_preserved"] == 1
    assert summary["other_tables_preserved"] == 1
    assert summary["legacy_rewrites_skipped"] == ["legacy"]
    with sqlite3.connect(database) as original:
        assert original.execute("SELECT definition FROM information").fetchone()[0] == "old definition"
    with sqlite3.connect(output) as updated:
        row = updated.execute(
            "SELECT " + ", ".join(FIELDS) + ", photo FROM information WHERE name='xray'"
        ).fetchone()
        assert row[:len(FIELDS)] == tuple(values[field] for field in FIELDS)
        assert row[-1] == photo
        assert updated.execute("SELECT device_name, item_key FROM device_maintenance_items").fetchone() == ("xray", "calibration")


def test_fails_when_database_record_has_no_rewrite(tmp_path):
    database = tmp_path / "source.db"
    rewrites = tmp_path / "rewrites"
    rewrites.mkdir()
    _make_database(database, b"\xff\xd8\xffsample")
    with pytest.raises(ValueError, match="missing rewrite files"):
        apply_rewrites(database, rewrites, tmp_path / "updated.db")


def test_rewrite_parser_rejects_executable_expression(tmp_path):
    database = tmp_path / "source.db"
    rewrites = tmp_path / "rewrites"
    rewrites.mkdir()
    _make_database(database, b"\xff\xd8\xffsample")
    (rewrites / "xray.py").write_text("REWRITE = dict(definition='bad')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="literal dictionary"):
        apply_rewrites(database, rewrites, tmp_path / "updated.db")
