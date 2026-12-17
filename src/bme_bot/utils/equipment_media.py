"""Safe image normalization and read-only inventory for equipment media."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import os
import sqlite3
from pathlib import Path
from urllib.parse import quote

from studentsbme.infrastructure.equipment_media import (
    MAX_EQUIPMENT_PHOTO_BYTES as MAX_EQUIPMENT_PHOTO_BYTES,
    MAX_EQUIPMENT_PHOTO_PIXELS as MAX_EQUIPMENT_PHOTO_PIXELS,
    MAX_EQUIPMENT_PHOTO_DIMENSION as MAX_EQUIPMENT_PHOTO_DIMENSION,
    JPEG_QUALITY as JPEG_QUALITY,
    equipment_photo_filename as equipment_photo_filename,
    normalize_equipment_photo as _normalize,
)


def normalize_equipment_photo(photo_data: bytes | bytearray | memoryview) -> bytes:
    return _normalize(photo_data, max_pixels=MAX_EQUIPMENT_PHOTO_PIXELS)


def inspect_equipment_media(db_path: str | os.PathLike[str], *, top_n: int = 10) -> dict:
    """Return a read-only inventory; never exposes image bytes or modifies SQLite."""
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"equipment database not found: {path}")
    if top_n < 0:
        raise ValueError("top_n must be non-negative")

    uri = f"file:{quote(str(path), safe='/')}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    blob_count = 0
    blob_bytes = 0
    legacy_reference_count = 0
    empty_count = 0
    other_value_count = 0
    device_rows = 0
    hash_groups: dict[str, list[dict]] = defaultdict(list)
    try:
        connection.execute("PRAGMA query_only = ON")
        page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
        page_count = int(connection.execute("PRAGMA page_count").fetchone()[0])
        freelist_count = int(connection.execute("PRAGMA freelist_count").fetchone()[0])

        # Iterate instead of fetchall(): only one image BLOB is materialized at
        # a time, so a growing media library cannot create a second full-sized
        # in-memory copy during the audit.
        cursor = connection.execute(
            "SELECT name, photo FROM information ORDER BY name"
        )
        for device_name, photo in cursor:
            device_rows += 1
            device = str(device_name)
            if photo is None or photo == "":
                empty_count += 1
                continue
            if isinstance(photo, (bytes, bytearray, memoryview)):
                data = bytes(photo)
                digest = hashlib.sha256(data).hexdigest()
                size = len(data)
                blob_count += 1
                blob_bytes += size
                hash_groups[digest].append({
                    "device": device,
                    "bytes": size,
                    "sha256": digest,
                })
            elif isinstance(photo, str):
                legacy_reference_count += 1
            else:
                other_value_count += 1
    finally:
        connection.close()

    file_bytes = path.stat().st_size
    wal_path = Path(f"{path}-wal")
    shm_path = Path(f"{path}-shm")
    wal_bytes = wal_path.stat().st_size if wal_path.is_file() else 0
    shm_bytes = shm_path.stat().st_size if shm_path.is_file() else 0

    duplicate_groups = []
    duplicate_extra_bytes = 0
    for digest, items in hash_groups.items():
        if len(items) > 1:
            duplicate_extra_bytes += sum(item["bytes"] for item in items[1:])
            duplicate_groups.append({
                "sha256": digest,
                "bytes_each": items[0]["bytes"],
                "devices": [item["device"] for item in items],
                "count": len(items),
            })
    duplicate_groups.sort(key=lambda item: item["bytes_each"] * (item["count"] - 1), reverse=True)

    largest = sorted(
        (item for group in hash_groups.values() for item in group),
        key=lambda item: item["bytes"],
        reverse=True,
    )[:top_n]

    return {
        "database": {
            "path": str(path),
            "file_bytes": file_bytes,
            "wal_bytes": wal_bytes,
            "shm_bytes": shm_bytes,
            "total_on_disk_bytes": file_bytes + wal_bytes + shm_bytes,
            "page_size": page_size,
            "page_count": page_count,
            "freelist_pages": freelist_count,
            "freelist_bytes": freelist_count * page_size,
            "logical_bytes": page_count * page_size,
        },
        "media": {
            "device_rows": device_rows,
            "blob_count": blob_count,
            "blob_bytes": blob_bytes,
            "legacy_reference_count": legacy_reference_count,
            "empty_count": empty_count,
            "other_value_count": other_value_count,
            "duplicate_group_count": len(duplicate_groups),
            "duplicate_extra_bytes": duplicate_extra_bytes,
            "duplicates": duplicate_groups,
            "largest": largest,
        },
    }
