"""Export a read-only, structured snapshot for equipment taxonomy review."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
MAINTENANCE_TABLES = (
    "device_maintenance_status",
    "device_maintenance_items",
    "device_maintenance_sections",
    "device_maintenance_revisions",
)


def _menu_paths(menu: dict[str, Any]) -> dict[str, list[str]]:
    paths: dict[str, list[str]] = {}
    menus = menu.get("menus", {})

    def walk(menu_id: str, labels: list[str], stack: set[str]) -> None:
        if menu_id in stack:
            return
        for row in menus.get(menu_id, []):
            for button in row:
                device_id = button.get("id")
                label = str(button.get("label", "")).strip()
                if device_id in menu.get("device_line", {}):
                    paths.setdefault(device_id, [*labels, label])
                elif device_id in menus:
                    walk(device_id, [*labels, label], stack | {menu_id})

    for row in menu.get("main_menu", []):
        for button in row:
            menu_id = button.get("id")
            label = str(button.get("label", "")).strip()
            if menu_id in menus:
                walk(menu_id, [label], set())
            elif menu_id in menu.get("device_line", {}):
                paths.setdefault(menu_id, [label])
    return paths


def _photo_extension(photo: bytes) -> str | None:
    if photo.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if photo.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if photo.startswith(b"RIFF") and photo[8:12] == b"WEBP":
        return ".webp"
    if photo.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    return None


def export_snapshot(
    database: Path,
    menu_path: Path,
    taxonomy_path: Path,
    images_dir: Path | None = None,
) -> dict[str, Any]:
    if not database.is_file():
        raise FileNotFoundError(f"database not found: {database}")

    menu = json.loads(menu_path.read_text(encoding="utf-8"))
    taxonomy = json.loads(taxonomy_path.read_text(encoding="utf-8"))
    paths = _menu_paths(menu)
    assignments = {
        device_id: {
            "category_id": category["id"],
            "category_fa": category["name_fa"],
            "subcategory_id": subcategory["id"],
            "subcategory_fa": subcategory["name_fa"],
        }
        for category in taxonomy.get("categories", [])
        for subcategory in category.get("subcategories", [])
        for device_id in subcategory.get("device_ids", [])
    }

    uri = database.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"SQLite integrity check failed: {integrity}")

        columns = [
            row["name"]
            for row in connection.execute('PRAGMA table_info("information")')
        ]
        required = {
            "id", "name", "photo", "types", "definition", "structure",
            "operation", "related_technologies", "advantages_disadvantages", "safety",
        }
        missing = sorted(required - set(columns))
        if missing:
            raise ValueError(f"information table missing columns: {missing}")

        action_columns = sorted(required - {"id", "name", "photo"})
        rows = connection.execute(
            "SELECT * FROM information ORDER BY id"
        ).fetchall()
        records = []
        exported_images = 0
        unsupported_images = 0
        if images_dir is not None:
            images_dir.mkdir(parents=True, exist_ok=True)
        for row in rows:
            values = dict(row)
            photo = values.get("photo")
            photo_file = None
            if images_dir is not None and isinstance(photo, (bytes, bytearray)) and photo:
                extension = _photo_extension(bytes(photo))
                if extension:
                    device_id = str(values["name"])
                    if not re.fullmatch(r"[A-Za-z0-9_-]+", device_id):
                        raise ValueError(f"unsafe image filename for device ID: {device_id!r}")
                    photo_file = f"{device_id}{extension}"
                    (images_dir / photo_file).write_bytes(photo)
                    exported_images += 1
                else:
                    unsupported_images += 1
            content = {
                column: values.get(column)
                for column in action_columns
                if values.get(column) not in (None, "")
            }
            records.append({
                "id": values["id"],
                "name": values["name"],
                "menu_path": paths.get(values["name"], []),
                "taxonomy": assignments.get(values["name"]),
                "entity_review": taxonomy.get("record_metadata", {}).get(values["name"]),
                "content": content,
                "content_lengths": {
                    key: len(value) for key, value in content.items()
                    if isinstance(value, str)
                },
                "photo": {
                    "present": photo is not None,
                    "bytes": len(photo) if isinstance(photo, (bytes, bytearray)) else 0,
                    "sha256": hashlib.sha256(photo).hexdigest()
                    if isinstance(photo, (bytes, bytearray)) else None,
                    "file_name": photo_file,
                },
            })

        maintenance = {}
        for table in MAINTENANCE_TABLES:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if not exists:
                continue
            table_columns = {
                row["name"]
                for row in connection.execute(f'PRAGMA table_info("{table}")')
            }
            if "device_name" not in table_columns:
                maintenance[table] = {"rows": 0, "devices": {}}
                continue
            quoted = table.replace('"', '""')
            total = connection.execute(
                f'SELECT COUNT(*) FROM "{quoted}"'
            ).fetchone()[0]
            device_rows = connection.execute(
                f'SELECT device_name, COUNT(*) AS count FROM "{quoted}" '
                "WHERE device_name IS NOT NULL GROUP BY device_name ORDER BY device_name"
            ).fetchall()
            devices = {item["device_name"]: item["count"] for item in device_rows}
            item_keys = {}
            if "item_key" in table_columns:
                key_rows = connection.execute(
                    f'SELECT device_name, item_key, COUNT(*) AS count FROM "{quoted}" '
                    "GROUP BY device_name, item_key ORDER BY device_name, item_key"
                ).fetchall()
                for item in key_rows:
                    item_keys.setdefault(item["device_name"], {})[item["item_key"]] = item["count"]
            maintenance[table] = {
                "rows": total,
                "devices": devices,
                "item_keys": item_keys,
            }

    return {
        "snapshot": {
            "database": str(database),
            "database_bytes": database.stat().st_size,
            "information_rows": len(records),
            "menu_devices": len(menu.get("device_line", {})),
            "taxonomy_status": taxonomy.get("status"),
            "taxonomy_version": taxonomy.get("taxonomy_version"),
            "action_columns": action_columns,
            "photo_exports": {
                "exported": exported_images,
                "unsupported": unsupported_images,
            },
        },
        "records": records,
        "maintenance": maintenance,
        "legacy_unmapped": taxonomy.get("legacy_unmapped", []),
        "review_queue": taxonomy.get("review_queue", []),
        "asset_review_queue": taxonomy.get("asset_review_queue", []),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", nargs="?", type=Path, default=ROOT / "medical_device.db")
    parser.add_argument("--menu", type=Path, default=ROOT / "data/equipment_menu.json")
    parser.add_argument("--taxonomy", type=Path, default=ROOT / "data/equipment_taxonomy.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--images-dir", type=Path)
    args = parser.parse_args()

    report = export_snapshot(
        args.database, args.menu, args.taxonomy, images_dir=args.images_dir
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        "Equipment review export: "
        f"{report['snapshot']['information_rows']} devices | "
        f"{sum(1 for item in report['records'] if item['photo']['present'])} photos | "
        f"{len(report['review_queue'])} review items | "
        f"{report['snapshot']['photo_exports']['exported']} image files exported | "
        f"{report['snapshot']['photo_exports']['unsupported']} unsupported images"
    )
    print(f"Output: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
