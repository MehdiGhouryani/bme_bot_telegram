import json
import sqlite3
from pathlib import Path

from tools.export_equipment_review import export_snapshot


def _fixture(tmp_path: Path, photo: bytes):
    database = tmp_path / "medical_device.db"
    menu_path = tmp_path / "menu.json"
    taxonomy_path = tmp_path / "taxonomy.json"

    with sqlite3.connect(database) as connection:
        connection.execute(
            """CREATE TABLE information (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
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
        connection.execute(
            "INSERT INTO information VALUES (1, 'xray', ?, 'types', 'definition', 'structure', 'operation', 'related', 'pros', 'safety')",
            (photo,),
        )

    menu_path.write_text(
        json.dumps({
            "main_menu": [[{"id": "diagnostics", "label": "تشخیصی"}]],
            "menus": {"diagnostics": [[{"id": "xray", "label": "X-Ray"}]]},
            "device_line": {"xray": {}},
        }),
        encoding="utf-8",
    )
    taxonomy_path.write_text(
        json.dumps({
            "categories": [{
                "id": "diagnostic",
                "name_fa": "تشخیصی",
                "subcategories": [{
                    "id": "radiography",
                    "name_fa": "رادیوگرافی",
                    "device_ids": ["xray"],
                }],
            }],
            "record_metadata": {},
            "legacy_unmapped": [],
            "review_queue": [],
        }),
        encoding="utf-8",
    )
    return database, menu_path, taxonomy_path


def test_export_snapshot_writes_photo_blob_without_modifying_database(tmp_path):
    photo = b"\xff\xd8\xff" + b"sample-jpeg"
    database, menu_path, taxonomy_path = _fixture(tmp_path, photo)
    images_dir = tmp_path / "images"

    report = export_snapshot(database, menu_path, taxonomy_path, images_dir)

    image_path = images_dir / "xray.jpg"
    assert image_path.read_bytes() == photo
    assert report["records"][0]["photo"]["file_name"] == "xray.jpg"
    assert report["snapshot"]["photo_exports"] == {"exported": 1, "unsupported": 0}
    assert report["asset_review_queue"] == []
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT photo FROM information").fetchone()[0] == photo


def test_export_snapshot_reports_unknown_photo_format_without_writing_it(tmp_path):
    database, menu_path, taxonomy_path = _fixture(tmp_path, b"not-an-image")
    images_dir = tmp_path / "images"

    report = export_snapshot(database, menu_path, taxonomy_path, images_dir)

    assert not list(images_dir.iterdir())
    assert report["records"][0]["photo"]["file_name"] is None
    assert report["snapshot"]["photo_exports"] == {"exported": 0, "unsupported": 1}
