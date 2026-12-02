"""Safe image normalization and read-only inventory for equipment media."""
from __future__ import annotations

from collections import defaultdict
from io import BytesIO
import hashlib
import os
import sqlite3
import warnings
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageOps, UnidentifiedImageError


MAX_EQUIPMENT_PHOTO_BYTES = 10 * 1024 * 1024
MAX_EQUIPMENT_PHOTO_PIXELS = 24_000_000
MAX_EQUIPMENT_PHOTO_DIMENSION = 1920
JPEG_QUALITY = 88


def equipment_photo_filename(photo: bytes | bytearray | memoryview) -> str:
    """Return a truthful filename for PTB MIME inference."""
    prefix = bytes(photo[:12])
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return "equipment-photo.png"
    if prefix.startswith(b"\xff\xd8\xff"):
        return "equipment-photo.jpg"
    raise ValueError("photo must be a JPEG or PNG image")


def normalize_equipment_photo(photo_data: bytes | bytearray | memoryview) -> bytes:
    """Validate, orient, resize and re-encode a JPEG/PNG image safely.

    JPEG is re-encoded at quality 88 with chroma subsampling disabled to retain
    legible labels. PNG remains lossless and keeps alpha. EXIF and other
    non-essential metadata are not copied.
    """
    if not isinstance(photo_data, (bytes, bytearray, memoryview)):
        raise ValueError("photo_data must be bytes")
    payload = bytes(photo_data)
    if not payload:
        raise ValueError("photo_data must not be empty")
    if len(payload) > MAX_EQUIPMENT_PHOTO_BYTES:
        raise ValueError("photo_data exceeds the 10 MB upload limit")

    image_format = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(payload)) as source:
                image_format = source.format
                if image_format not in {"JPEG", "PNG"}:
                    raise ValueError("only JPEG and PNG images are supported")
                if getattr(source, "is_animated", False) or getattr(source, "n_frames", 1) != 1:
                    raise ValueError("animated images are not supported")
                width, height = source.size
                if width <= 0 or height <= 0 or width * height > MAX_EQUIPMENT_PHOTO_PIXELS:
                    raise ValueError("image pixel count exceeds the allowed limit")
                source.verify()

            with Image.open(BytesIO(payload)) as source:
                image = ImageOps.exif_transpose(source)
                image.load()
                if image.width * image.height > MAX_EQUIPMENT_PHOTO_PIXELS:
                    raise ValueError("image pixel count exceeds the allowed limit")
                image.thumbnail(
                    (MAX_EQUIPMENT_PHOTO_DIMENSION, MAX_EQUIPMENT_PHOTO_DIMENSION),
                    Image.Resampling.LANCZOS,
                )
                icc_profile = image.info.get("icc_profile")
                output = BytesIO()

                if image_format == "JPEG":
                    if image.mode != "RGB":
                        image = image.convert("RGB")
                    save_options = {
                        "format": "JPEG",
                        "quality": JPEG_QUALITY,
                        "optimize": True,
                        "progressive": True,
                        "subsampling": 0,
                    }
                else:
                    if image.mode not in {"1", "L", "LA", "P", "RGB", "RGBA"}:
                        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
                    save_options = {
                        "format": "PNG",
                        "optimize": True,
                        "compress_level": 9,
                    }
                if icc_profile:
                    save_options["icc_profile"] = icc_profile
                image.save(output, **save_options)
                normalized = output.getvalue()
    except ValueError:
        raise
    except (
        OSError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
    ) as exc:
        raise ValueError("invalid or unsafe JPEG/PNG image") from exc

    if not normalized or len(normalized) > MAX_EQUIPMENT_PHOTO_BYTES:
        raise ValueError("normalized image exceeds the 10 MB storage limit")
    if image_format == "JPEG" and not normalized.startswith(b"\xff\xd8\xff"):
        raise ValueError("JPEG normalization failed")
    if image_format == "PNG" and not normalized.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("PNG normalization failed")
    return normalized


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
