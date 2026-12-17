"""Shared equipment text mutation and concurrency checks."""

import logging
from . import equipment_ledger

logger = logging.getLogger(__name__)


class DuplicateEquipmentRowsError(RuntimeError):
    """Raised when a device key resolves to more than one database row."""


class ConcurrentEquipmentEditError(RuntimeError):
    """The equipment content changed after an admin opened its edit preview."""


async def _fetch_unique_row(cursor, *, device: str):
    row = await cursor.fetchone()
    if row is not None and await cursor.fetchone() is not None:
        logger.error("duplicate equipment rows detected device=%s", device)
        raise DuplicateEquipmentRowsError(
            f"multiple information rows exist for equipment device {device!r}"
        )
    return row


def _normalize_text(value, *, device: str, action: str) -> str | None:
    """SQLite ستون‌های پویا ممکن است برخلاف affinity متن، BLOB/عدد برگردانند.

    متن UTF-8 را با جایگزینی بایت خراب decode می‌کنیم و مقادیر scalar را
    به رشته تبدیل می‌کنیم تا نوع داده‌ی غیرمنتظره، کل دکمه را از کار نیندازد.
    هرگز خود محتوا را در log ثبت نمی‌کنیم.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    logger.warning(
        "normalizing non-text equipment field device=%s action=%s type=%s",
        device,
        action,
        type(value).__name__,
    )
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    return str(value)


async def update_action_text(
    device: str,
    action: str,
    new_text: str,
    *,
    connection_factory,
    allowed_actions,
    operation_id: str | None = None,
    admin_id: int | None = None,
    expected_text: str | None = None,
    check_expected_text: bool = False,
) -> bool:
    if action not in allowed_actions:
        raise ValueError(f"'{action}' یک اکشن مجاز نیست.")
    if not isinstance(new_text, str):
        raise TypeError("new_text must be a string")
    if check_expected_text and expected_text is not None and not isinstance(expected_text, str):
        raise TypeError("expected_text must be a string or None")

    async with connection_factory() as conn:
        # Serialize the existence check + write. The production schema is not
        # guaranteed to have UNIQUE(name), so an ordinary SELECT-then-INSERT
        # allows two concurrent admins to create duplicate device rows.
        await conn.execute("BEGIN IMMEDIATE")
        try:
            if operation_id is not None:
                if admin_id is None:
                    raise ValueError("admin_id is required when operation_id is provided")
                is_new_operation = await equipment_ledger.register_operation(
                    conn,
                    operation_id=operation_id,
                    operation_type="update_equipment_text",
                    target=f"{device}:{action}",
                    payload={"device": device, "action": action, "new_text": new_text},
                    admin_id=admin_id,
                    audit_action="edit_equipment_field",
                    audit_target=f"{device}:{action}",
                )
                if not is_new_operation:
                    await conn.commit()
                    return False

            async with conn.execute(
                f"SELECT {action} FROM information WHERE name = ? LIMIT 2", (device,)
            ) as cursor:
                row = await _fetch_unique_row(cursor, device=device)

            current_text = (
                _normalize_text(row[0], device=device, action=action) if row is not None else None
            )
            if check_expected_text and current_text != expected_text:
                raise ConcurrentEquipmentEditError(
                    f"{device}:{action} changed after the edit was opened"
                )

            if row is not None:
                await conn.execute(
                    f"UPDATE information SET {action} = ? WHERE name = ?", (new_text, device)
                )
            else:
                await conn.execute(
                    f"INSERT INTO information (name, {action}) VALUES (?, ?)", (device, new_text)
                )
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise
