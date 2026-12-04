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

logger = logging.getLogger(__name__)
ALLOWED_ACTIONS = equipment_tree.get_allowed_actions()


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
        device, action, type(value).__name__,
    )
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    return str(value)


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
    device: str, action: str, new_text: str, *,
    operation_id: str | None = None, admin_id: int | None = None,
    expected_text: str | None = None, check_expected_text: bool = False,
) -> bool:
    """متن یک ستون/اکشن مشخص را برای یک دستگاه جایگزین می‌کند (دکمه‌ی
    ویرایش ادمین) — همیشه جایگزینی کامل، نه الحاق.

    برخلاف get_definition_with_photo، اینجا هم (مثل get_action_text) `action`
    مستقیماً نام ستون است، نه یک مقدار پارامتری — همان کلاس آسیب‌پذیری SQL
    injection بالا این‌جا هم صدق می‌کند و باید همان allow-list قبل از ساخت
    کوئری چک شود؛ عمداً یک ValueError raise می‌کند (نه یک بازگشت بی‌صدا مثل
    get_action_text) چون فراخواننده (یک ادمین که آگاهانه در حال ویرایش است)
    باید از رد شدن مطلع شود، نه این‌که فکر کند ذخیره موفق بوده.

    اگر device وجود نداشته باشد، ردیفش ساخته می‌شود (نه فقط UPDATE خالص):
    قبلاً اگر ردیف device اصلاً وجود نداشت، UPDATE بی‌سروصدا ۰ ردیف را
    تغییر می‌داد — ادمین پیام «✅ ذخیره شد» را می‌دید ولی هیچ‌چیز واقعاً
    ذخیره نشده بود. این حالت با UI فعلی (دکمه‌ی ✏️ حالا حتی برای فیلد
    خالی/بدون‌ردیف هم رندر می‌شود، equipment_callbacks.handle_device_action
    را ببینید) عملاً قابل‌دسترس شده، پس دیگر یک حالت نظری/غیرقابل‌وقوع نیست.

    عمداً SELECT-then-branch است، نه `INSERT ... ON CONFLICT ... DO UPDATE`:
    نسخه‌ی قبلی از ON CONFLICT استفاده می‌کرد که فرض می‌کرد ستون name یک
    PRIMARY KEY/UNIQUE واقعی دارد؛ رو دیتابیس production واقعی این فرض غلط
    از آب درآمد (جدول واقعی چنین قیدی روی name نداشت) و هر ویرایش با
    `sqlite3.OperationalError: ON CONFLICT clause does not match any
    PRIMARY KEY or UNIQUE constraint` کرش می‌کرد — یک لاگ production واقعی
    این را تایید کرد. این نسخه هیچ فرضی درباره‌ی قید دیتابیس نمی‌کند، پس
    مستقل از schema واقعی کار می‌کند."""
    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"'{action}' یک اکشن مجاز نیست.")
    if not isinstance(new_text, str):
        raise TypeError("new_text must be a string")
    if check_expected_text and expected_text is not None and not isinstance(expected_text, str):
        raise TypeError("expected_text must be a string or None")

    async with equipment_connection.get_connection() as conn:
        # Serialize the existence check + write. The production schema is not
        # guaranteed to have UNIQUE(name), so an ordinary SELECT-then-INSERT
        # allows two concurrent admins to create duplicate device rows.
        await conn.execute("BEGIN IMMEDIATE")
        try:
            if operation_id is not None:
                if admin_id is None:
                    raise ValueError("admin_id is required when operation_id is provided")
                is_new_operation = await equipment_operation_ledger.register_operation(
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



async def update_definition_photo(
    device: str, photo_data: bytes | bytearray | memoryview, *,
    operation_id: str | None = None, admin_id: int | None = None,
    expected_photo_sha256: str | None = None, check_expected_photo: bool = False,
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
