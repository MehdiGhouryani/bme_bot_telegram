# src/bme_bot/db/equipment_repository.py
#
# تمام کوئری‌های جدول information (محتوای تجهیزات) اینجا و فقط اینجا نوشته
# می‌شوند — یک نقطه‌ی واحد و قابل‌ممیزی برای دسترسی به این داده.
#
# *** یادداشت امنیتی: چرا action همیشه در برابر allow-list چک می‌شود ***
# `action` از callback_data کلاینت تلگرام می‌آید و بعداً مستقیماً به‌عنوان نام
# ستون با f-string در کوئری قرار می‌گیرد (SQLite پارامتر جای‌گذاری‌شده برای
# نام ستون پشتیبانی نمی‌کند). تلگرام هیچ تضمینی نمی‌دهد که callback_data
# واقعاً از دکمه‌ای که ربات ساخته آمده باشد — بدون این چک، این یک
# آسیب‌پذیری SQL Injection واقعی است، نه فرضی. رفع: `action` همیشه پیش از
# استفاده در برابر ALLOWED_ACTIONS اعتبارسنجی می‌شود؛ اگر مقدار در این لیست
# نباشد، هیچ کوئری‌ای ساخته یا اجرا نمی‌شود.
#
# ALLOWED_ACTIONS مستقیماً از equipment_tree.get_allowed_actions() می‌آید —
# تنها منبع حقیقت — نه یک frozenset جداگانه‌ی هاردکد اینجا، تا از
# device_detail_template در equipment_menu.json هیچ‌وقت out-of-sync نشود
# (یک اکشن جدید در JSON بدون به‌روزرسانی یک لیست جدا، همیشه بی‌صدا رد
# می‌شد). equipment_tree.py عمداً یک ماژول خالص (بدون telegram) است تا این
# لایه‌ی دیتابیس مجبور نباشد از لایه‌ی UI (keyboards/menu_builder.py)
# import کند.

import logging

from . import equipment_connection, equipment_operation_ledger
from .. import equipment_tree

from studentsbme.infrastructure import equipment_text
from studentsbme.infrastructure.equipment_text import (
    ConcurrentEquipmentEditError,
    DuplicateEquipmentRowsError as DuplicateEquipmentRowsError,
    _fetch_unique_row,
    _normalize_text,
)

logger = logging.getLogger(__name__)
ALLOWED_ACTIONS = equipment_tree.get_allowed_actions()


async def get_definition_with_photo(device: str):
    """برای اکشن 'definition' که علاوه بر متن، عکس هم برمی‌گرداند.

    ستون‌های این کوئری ثابت و در کد نوشته شده‌اند (نه از ورودی کاربر) پس نیازی
    به اعتبارسنجی allow-list ندارد؛ فقط `device` به‌صورت پارامتر (نه در متن
    کوئری) استفاده می‌شود.

    None برمی‌گرداند هم وقتی device اصلاً وجود ندارد، هم وقتی وجود دارد ولی
    definition و photo هردو خالی/NULL‌اند — قبلاً فقط حالت اول را در نظر
    می‌گرفت: fetchone() برای یک ردیف موجود با هر دو ستون NULL، تاپل
    (None, None) برمی‌گرداند که خودش truthy است، پس چک `if not result` در
    equipment_callbacks.handle_device_action هیچ‌وقت این حالت را نمی‌گرفت
    و به‌جایش سعی می‌کرد با photo=None یک عکس بفرستد (که در تلگرام واقعی
    شکست می‌خورد و به‌جای پیام «هنوز محتوایی نداره»، «سرویس موقتاً در
    دسترس نیست» نشان می‌داد — گمراه‌کننده، چون مشکل سرویس نبود، صرفاً
    محتوایی برای نشان‌دادن وجود نداشت)."""
    async with equipment_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT definition, photo FROM information WHERE name = ?", (device,)
        ) as cursor:
            row = await _fetch_unique_row(cursor, device=device)

    if row is None:
        return None
    definition = _normalize_text(row[0], device=device, action="definition")
    photo = row[1]
    if not (definition and definition.strip()) and not photo:
        return None
    return definition, photo


async def get_action_text(device: str, action: str):
    """متن یک ستون/اکشن مشخص را برای یک دستگاه برمی‌گرداند.

    اگر `action` در ALLOWED_ACTIONS نباشد، None برمی‌گردد بدون اینکه اصلاً
    کوئری‌ای ساخته شود.
    """
    if action not in ALLOWED_ACTIONS:
        return None

    async with equipment_connection.get_connection() as conn:
        async with conn.execute(
            f"SELECT {action} FROM information WHERE name = ? LIMIT 2", (device,)
        ) as cursor:
            row = await _fetch_unique_row(cursor, device=device)
            return _normalize_text(row[0], device=device, action=action) if row else None


async def update_action_text(
    device: str,
    action: str,
    new_text: str,
    *,
    operation_id: str | None = None,
    admin_id: int | None = None,
    expected_text: str | None = None,
    check_expected_text: bool = False,
) -> bool:
    return await equipment_text.update_action_text(
        device,
        action,
        new_text,
        connection_factory=equipment_connection.get_connection,
        allowed_actions=ALLOWED_ACTIONS,
        operation_id=operation_id,
        admin_id=admin_id,
        expected_text=expected_text,
        check_expected_text=check_expected_text,
    )


async def update_definition_photo(
    device: str,
    photo_data: bytes | bytearray | memoryview,
    *,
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
    import hashlib

    if not isinstance(photo_data, (bytes, bytearray, memoryview)):
        raise ValueError("photo_data must be bytes")
    photo_data = bytes(photo_data)
    if not photo_data:
        raise ValueError("photo_data must not be empty")
    if len(photo_data) > 10 * 1024 * 1024:
        raise ValueError("photo_data exceeds the 10 MB Telegram photo limit")
    if not (photo_data.startswith(b"\xff\xd8\xff") or photo_data.startswith(b"\x89PNG\r\n\x1a\n")):
        raise ValueError("photo_data must be a JPEG or PNG image")

    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            if operation_id is not None:
                if admin_id is None:
                    raise ValueError("admin_id is required when operation_id is provided")
                is_new_operation = await equipment_operation_ledger.register_operation(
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
            if raw_photo is None or raw_photo == "" or raw_photo == b"":
                current_photo = None
            elif isinstance(raw_photo, str):
                # Legacy databases may still contain a Telegram file_id string.
                current_photo = raw_photo.encode("utf-8")
            elif isinstance(raw_photo, (bytes, bytearray, memoryview)):
                current_photo = bytes(raw_photo) or None
            else:
                # A malformed legacy scalar should not cause bytes(int) allocation.
                current_photo = str(raw_photo).encode("utf-8")
            current_photo_sha256 = (
                hashlib.sha256(current_photo).hexdigest() if current_photo is not None else None
            )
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
