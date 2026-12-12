"""Rendering helpers and compact callback builders for maintenance admin menus.

This module is intentionally limited to presentation and callback-data formatting.
Conversation state and write operations remain in maintenance_admin_edit.
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from ..db import maintenance_repository
from ..keyboards import menu_builder
from ..utils.button_style import DANGER, styled_button

_ITEMS_PER_PAGE = 12


def _checked_callback(value: str) -> str:
    if not 1 <= len(value.encode("utf-8")) <= 64:
        raise ValueError("maintenance callback_data exceeds Telegram's 64-byte limit")
    return value


def _section_callback(prefix: str, device: str, item_key: str, *suffix) -> str:
    """Build a compact callback and fail closed if it exceeds Telegram's byte limit."""
    value = ":".join(str(part) for part in (prefix, device, item_key, *suffix))
    return _checked_callback(value)


def _enabled_callback(device: str, desired: bool, version: int) -> str:
    verbose = f"maint_admin_set_enabled:{device}:{int(desired)}:{version}"
    if len(verbose.encode("utf-8")) <= 64:
        return verbose
    return _checked_callback(f"te:{device}:{int(desired)}:{version}")


async def _render_device_menu_text(device: str) -> tuple[str, InlineKeyboardMarkup]:
    enabled, status_version = await maintenance_repository.get_enabled_state(device)
    sections = await maintenance_repository.get_sections(device)
    status_text = "فعال ✅" if enabled else "غیرفعال ❌"
    text = f"🔧 مدیریت تعمیرات و نگهداری — {device}\n\nوضعیت: {status_text}\nزیربخش‌ها: {len(sections)}"
    rows = [[
        InlineKeyboardButton(
            "غیرفعال‌کردن" if enabled else "فعال‌کردن",
            callback_data=_enabled_callback(device, not enabled, status_version),
        )
    ]]
    for section in sections:
        count, label = section["item_count"], section["label"]
        rows.append([InlineKeyboardButton(
            f"{label} ({count} آیتم)" if count else f"{label} (خالی)",
            callback_data=_section_callback("mi", device, section["item_key"]),
        )])
    rows.append([InlineKeyboardButton("➕ افزودن زیربخش جدید", callback_data=f"maint_admin_section_add:{device}")])
    rows.append([InlineKeyboardButton("⬅️ بازگشت به دستگاه", callback_data=f"maint_admin_exit:{device}")])

    return text, InlineKeyboardMarkup(rows)


async def _render_item_menu_text(
    device: str, item_key: str, *, page: int = 0,
) -> tuple[str, InlineKeyboardMarkup]:
    section = await maintenance_repository.get_section(device, item_key)
    if not section:
        return "این زیربخش وجود ندارد یا حذف شده است.", InlineKeyboardMarkup([
            [InlineKeyboardButton("⬅️ بازگشت", callback_data=f"maint_admin_open:{device}")]
        ])
    items = await maintenance_repository.get_items_with_ids(device, item_key)
    label = section["label"]
    page_count = max(1, (len(items) + _ITEMS_PER_PAGE - 1) // _ITEMS_PER_PAGE)
    page = max(0, min(int(page), page_count - 1))
    start = page * _ITEMS_PER_PAGE
    page_items = items[start:start + _ITEMS_PER_PAGE]

    text = (
        f"«{label}» — دستگاه: {device}\n\n"
        f"تعداد آیتم فعلی: {len(items)} | صفحه {page + 1} از {page_count}"
    )
    rows = [
        [InlineKeyboardButton("➕ افزودن متن", callback_data=_section_callback("a", device, item_key, "t"))],
        [InlineKeyboardButton("➕ افزودن عکس", callback_data=_section_callback("a", device, item_key, "p"))],
        [InlineKeyboardButton("➕ افزودن ویدیو", callback_data=_section_callback("a", device, item_key, "v"))],
    ]

    type_labels = {"text": "متن", "photo": "عکس", "video": "ویدیو"}
    for index, (item_id, content_type, text_content, file_id, _order, revision) in enumerate(page_items, start=start + 1):
        preview = (text_content or "").replace("\n", " ").strip()
        if not preview:
            preview = "بدون کپشن" if file_id else "محتوای خالی"
        if len(preview) > 30:
            preview = preview[:27] + "..."
        button_text = f"#{index} {type_labels.get(content_type, 'آیتم')} — {preview}"
        rows.append([
            InlineKeyboardButton(
                button_text,
                callback_data=f"maint_admin_select:{item_id}:{revision}",
            )
        ])

    if page_count > 1:
        navigation = []
        if page > 0:
            navigation.append(InlineKeyboardButton(
                "⬅️ قبلی", callback_data=_section_callback("p", device, item_key, page - 1),
            ))
        if page < page_count - 1:
            navigation.append(InlineKeyboardButton(
                "بعدی ➡️", callback_data=_section_callback("p", device, item_key, page + 1),
            ))
        rows.append(navigation)

    if items:
        rows.append([styled_button(
            "🗑 پاک‌کردن کل زیربخش", DANGER, callback_data=_section_callback("c", device, item_key),
        )])
    rows.append([InlineKeyboardButton(
        "✏️ تغییر نام زیربخش",
        callback_data=_section_callback("r", device, item_key, section["version"]),
    )])
    if section["is_custom"] and not items:
        rows.append([styled_button(
            "🗑 حذف زیربخش خالی", DANGER,
            callback_data=_section_callback("s", device, item_key, section["version"]),
        )])
    rows.append([InlineKeyboardButton("⬅️ بازگشت به فهرست زیربخش‌ها", callback_data=f"maint_admin_open:{device}")])

    return text, InlineKeyboardMarkup(rows)


async def _render_selected_item_menu_text(item_id: int):
    snapshot = await maintenance_repository.get_item_snapshot(item_id)
    if not snapshot:
        return None

    device, item_key, content_type, text_content, file_id, display_order, revision = snapshot
    section = await maintenance_repository.get_section(device, item_key)
    if not menu_builder.is_device(device) or not section:
        return None

    type_label = {"text": "متن", "photo": "عکس", "video": "ویدیو"}.get(content_type, content_type)
    preview = (text_content or "").strip() or "متن یا کپشنی ثبت نشده است."
    if len(preview) > 500:
        preview = preview[:497] + "..."
    media_line = f"\nشناسهٔ فایل تلگرام: ثبت شده" if file_id else ""
    text = (
        f"آیتم #{item_id} — {type_label}\n"
        f"دستگاه: {device} | زیربخش: {section['label']}\n"
        f"ترتیب نمایش: {display_order + 1}{media_line}\n\n"
        f"محتوا / کپشن فعلی:\n{preview}"
    )
    item_actions = [
        [InlineKeyboardButton(
            "✏️ ویرایش متن / کپشن",
            callback_data=f"maint_admin_edit_item:{item_id}:{revision}",
        )],
    ]
    if content_type in {"photo", "video"}:
        item_actions.append([InlineKeyboardButton(
            "🔄 جایگزینی فایل رسانه",
            callback_data=f"maint_admin_replace_media:{item_id}:{revision}",
        )])
    item_actions.extend([
        [styled_button(
            "🗑 حذف همین آیتم", DANGER,
            callback_data=f"maint_admin_delete_ask:{item_id}:{revision}",
        )],
        [InlineKeyboardButton(
            "⬅️ بازگشت به فهرست آیتم‌ها",
            callback_data=_section_callback("mi", device, item_key),
        )],
    ])
    markup = InlineKeyboardMarkup(item_actions)
    return snapshot, text, markup
