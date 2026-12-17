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

from . import equipment_connection
from .. import equipment_tree

from studentsbme.infrastructure import equipment_photo, equipment_text
from studentsbme.infrastructure.equipment_text import (
    ConcurrentEquipmentEditError as ConcurrentEquipmentEditError,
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
    return await equipment_photo.update_definition_photo(
        device, photo_data, connection_factory=equipment_connection.get_connection,
        operation_id=operation_id, admin_id=admin_id,
        expected_photo_sha256=expected_photo_sha256, check_expected_photo=check_expected_photo,
    )
