"""Atomic equipment photo writes shared between the two adapters."""

import hashlib

from . import equipment_ledger
from .equipment_text import ConcurrentEquipmentEditError, _fetch_unique_row
from .sqlite_equipment_repository import _image_payload


def revision(value):
    if value is None or value == "" or value == b"":
        return None
    if not isinstance(value, (bytes, bytearray, memoryview)):
        value = str(value).encode("utf-8")
    return hashlib.sha256(value).hexdigest()


async def snapshot(device, connection_factory):
    async with connection_factory() as conn:
        async with conn.execute(
            "SELECT photo FROM information WHERE name = ? LIMIT 2", (device,)
        ) as cursor:
            row = await _fetch_unique_row(cursor, device=device)
    if row is None:
        raise LookupError(device)
    return revision(row[0]), *_image_payload(row[0])


async def update_definition_photo(
    device: str,
    photo_data: bytes | bytearray | memoryview,
    *,
    connection_factory,
    operation_id: str | None = None,
    admin_id: int | None = None,
    expected_photo_sha256: str | None = None,
    check_expected_photo: bool = False,
) -> bool:
    """Replace only the device introduction image with validated JPEG/PNG bytes.

    Persisting the actual image BLOB (rather than a bot-scoped Telegram file_id)
    keeps the versioned equipment database portable when the bot token changes
    or the database is restored in another environment. The definition text is
    never touched, and the image change plus audit outbox row commit atomically.
    """

    if not isinstance(photo_data, (bytes, bytearray, memoryview)):
        raise ValueError("photo_data must be bytes")
    photo_data = bytes(photo_data)
    if not photo_data:
        raise ValueError("photo_data must not be empty")
    if len(photo_data) > 10 * 1024 * 1024:
        raise ValueError("photo_data exceeds the 10 MB Telegram photo limit")
    if not (photo_data.startswith(b"\xff\xd8\xff") or photo_data.startswith(b"\x89PNG\r\n\x1a\n")):
        raise ValueError("photo_data must be a JPEG or PNG image")

    async with connection_factory() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            if operation_id is not None:
                if admin_id is None:
                    raise ValueError("admin_id is required when operation_id is provided")
                is_new_operation = await equipment_ledger.register_operation(
                    conn,
                    operation_id=operation_id,
                    operation_type="update_equipment_photo",
                    target=f"{device}:photo",
                    payload={
                        "device": device,
                        "photo_sha256": hashlib.sha256(photo_data).hexdigest(),
                    },
                    admin_id=admin_id,
                    audit_action="edit_equipment_photo",
                    audit_target=f"{device}:photo",
                )
                if not is_new_operation:
                    await conn.commit()
                    return False

            async with conn.execute(
                "SELECT photo FROM information WHERE name = ? LIMIT 2", (device,)
            ) as cursor:
                row = await _fetch_unique_row(cursor, device=device)

            raw_photo = row[0] if row is not None else None
            current_photo_sha256 = revision(raw_photo)
            if check_expected_photo and current_photo_sha256 != expected_photo_sha256:
                raise ConcurrentEquipmentEditError(
                    f"{device}:photo changed after the edit was opened"
                )

            if row is not None:
                await conn.execute(
                    "UPDATE information SET photo = ? WHERE name = ?",
                    (photo_data, device),
                )
            else:
                await conn.execute(
                    "INSERT INTO information (name, photo) VALUES (?, ?)",
                    (device, photo_data),
                )
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise
