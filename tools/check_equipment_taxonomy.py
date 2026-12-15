"""Read-only audit of the approved equipment taxonomy against the tracked snapshot."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from studentsbme.catalog.equipment_taxonomy import validate_equipment_taxonomy

ROOT = Path(__file__).resolve().parents[1]


def read_database(path):
    if not path.is_file():
        raise FileNotFoundError(f"database not found: {path}")
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"SQLite integrity check failed: {integrity}")
        tables = {
            row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "information" not in tables:
            raise ValueError("database has no information table")
        rows = db.execute(
            "SELECT name FROM information WHERE name IS NOT NULL"
        ).fetchall()
        device_ids = {row[0] for row in rows}
        if len(device_ids) != len(rows):
            raise ValueError("information.name contains duplicate IDs")

        maintenance_ids = set()
        for table, query in (
            ("device_maintenance_status", "SELECT DISTINCT device_name FROM device_maintenance_status"),
            ("device_maintenance_items", "SELECT DISTINCT device_name FROM device_maintenance_items"),
            ("device_maintenance_sections", "SELECT DISTINCT device_name FROM device_maintenance_sections"),
            ("device_maintenance_revisions", "SELECT DISTINCT device_name FROM device_maintenance_revisions"),
        ):
            if table in tables:
                maintenance_ids.update(
                    row[0] for row in db.execute(query) if row[0] is not None
                )
    return device_ids, maintenance_ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", nargs="?", type=Path, default=ROOT / "medical_device.db")
    parser.add_argument("--menu", type=Path, default=ROOT / "data/equipment_menu.json")
    parser.add_argument("--taxonomy", type=Path, default=ROOT / "data/equipment_taxonomy.json")
    args = parser.parse_args()

    with args.menu.open(encoding="utf-8") as stream:
        menu = json.load(stream)
    with args.taxonomy.open(encoding="utf-8") as stream:
        taxonomy = json.load(stream)

    database_ids, maintenance_ids = read_database(args.database)
    result = validate_equipment_taxonomy(
        taxonomy,
        database_ids,
        set(menu.get("device_line", {})),
        maintenance_ids,
    )
    print(
        f"Taxonomy audit: DB={result['database_devices']} | "
        f"mapped={result['assigned_devices']} | "
        f"categories={result['categories']} | "
        f"subcategories={result['subcategories']}"
    )
    print(
        f"Legacy coverage: menu-only={result['menu_only_legacy']} | "
        f"DB-only={result['database_only']} | "
        f"maintenance devices={result['maintenance_devices']}"
    )
    print(f"Status: {taxonomy['status'].upper()} | asset review items={result['asset_review_items']}")
    for item in taxonomy["legacy_unmapped"]:
        print(f"Pending: {item['id']} | {item['status']}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, sqlite3.Error, json.JSONDecodeError) as exc:
        print(f"Taxonomy audit failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
