#!/usr/bin/env python3
"""Read-only equipment media inventory."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.utils.equipment_media import inspect_equipment_media  # noqa: E402


def _format_bytes(value: int) -> str:
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect equipment photos and SQLite media storage without modifying the database."
    )
    parser.add_argument(
        "database",
        nargs="?",
        default=config.EQUIPMENT_DB_PATH,
        help="path to medical_device.db (defaults to EQUIPMENT_DB_PATH)",
    )
    parser.add_argument("--top", type=int, default=10, help="number of largest images to list")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)

    try:
        report = inspect_equipment_media(args.database, top_n=args.top)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.error(str(exc))

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    db = report["database"]
    media = report["media"]
    print(f"Database file: {_format_bytes(db['file_bytes'])}")
    print(f"SQLite logical size: {_format_bytes(db['logical_bytes'])}")
    print(f"Freelist (potentially reclaimable after controlled VACUUM): {_format_bytes(db['freelist_bytes'])}")
    print(f"Image BLOBs: {media['blob_count']} ({_format_bytes(media['blob_bytes'])})")
    print(f"Legacy Telegram references: {media['legacy_reference_count']}")
    print(f"Empty photo fields: {media['empty_count']}")
    print(f"Duplicate groups: {media['duplicate_group_count']} "
          f"({_format_bytes(media['duplicate_extra_bytes'])} duplicate bytes)")
    if media["largest"]:
        print("\nLargest images:")
        for item in media["largest"]:
            print(f"  {item['device']}: {_format_bytes(item['bytes'])} "
                  f"(sha256 {item['sha256'][:12]}…)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
