"""Conversation handlers for creating, renaming, and deleting maintenance sections."""

from __future__ import annotations

import logging
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from ..db import maintenance_repository
from ..db.equipment_operation_ledger import flush_pending_admin_audits
from ..keyboards import menu_builder, reply_keyboards
from ..utils.button_style import DANGER, styled_button
from ..utils.text_chunking import utf16_len
from .maintenance_admin_common import _ensure_current_admin, _not_found_alert
from .maintenance_admin_views import (
    _checked_callback,
    _render_device_menu_text,
    _render_item_menu_text,
)

MENU = "maint_admin_menu"
AWAITING_SECTION_LABEL = "maint_admin_awaiting_section_label"
AWAITING_SECTION_CONFIRM = "maint_admin_awaiting_section_confirm"
AWAITING_SECTION_DELETE_CONFIRM = "maint_admin_awaiting_section_delete_confirm"

logger = logging.getLogger(__name__)


async def start_add_section(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 2 or parts[0] != "maint_admin_section_add" or not menu_builder.is_device(parts[1]):
        await _not_found_alert(query)
        return MENU
    await query.answer()
    await query.edit_message_text(f"نام زیربخش جدید برای {parts[1]} را بفرستید (حداکثر ۶۴ نویسه). برای انصراف /cancel.")
    context.user_data["maint_admin_pending"] = {
        "kind": "section_add", "device": parts[1],
        "chat_id": query.message.chat_id, "message_id": query.message.message_id,
    }
    return AWAITING_SECTION_LABEL


async def start_rename_section(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 4 or parts[0] not in {"maint_admin_section_rename", "r"} or not parts[3].isdigit():
        await _not_found_alert(query)
        return MENU
    _, device, item_key, version_text = parts
    section = await maintenance_repository.get_section(device, item_key)
    if not menu_builder.is_device(device) or not section or section["version"] != int(version_text):
        await query.answer("این منو قدیمی است؛ زیربخش دوباره بارگذاری شد.", show_alert=True)
        if menu_builder.is_device(device):
            text, markup = await _render_item_menu_text(device, item_key)
            await query.edit_message_text(text=text, reply_markup=markup)
        return MENU
    await query.answer()
    await query.edit_message_text(f"نام جدید زیربخش «{section['label']}» را بفرستید (حداکثر ۶۴ نویسه). برای انصراف /cancel.")
    context.user_data["maint_admin_pending"] = {
        "kind": "section_rename", "device": device, "item_key": item_key,
        "expected_version": section["version"], "old_label": section["label"],
        "chat_id": query.message.chat_id, "message_id": query.message.message_id,
    }
    return AWAITING_SECTION_LABEL


async def receive_section_label(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") not in {"section_add", "section_rename"}:
        await update.effective_message.reply_text("درخواست مدیریت زیربخش منقضی شده است؛ دوباره شروع کنید.")
        return ConversationHandler.END
    label = " ".join((update.effective_message.text or "").split()).strip()
    if label in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        context.user_data.pop("maint_admin_pending", None)
        await update.effective_message.reply_text("عملیات زیربخش لغو شد؛ تغییری ذخیره نشد.")
        return MENU
    if not label or utf16_len(label) > 64 or any(ord(ch) < 32 or ord(ch) == 127 for ch in label):
        await update.effective_message.reply_text("نام باید بین ۱ تا ۶۴ واحد UTF-16 و بدون نویسهٔ کنترلی باشد.")
        return AWAITING_SECTION_LABEL
    token = uuid.uuid4().hex
    action = "ایجاد" if pending["kind"] == "section_add" else "تغییر نام"
    preview = f"پیش‌نمایش {action} زیربخش\nدستگاه: {pending['device']}\nنام جدید: {label}\n\nهنوز ذخیره نشده است."
    if pending["kind"] == "section_rename":
        preview = f"پیش‌نمایش تغییر نام زیربخش\nنام فعلی: {pending['old_label']}\nنام جدید: {label}\n\nهنوز ذخیره نشده است."
    reply = await update.effective_message.reply_text(
        preview,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ تأیید", callback_data=f"maint_admin_section_confirm:{token}")],
            [InlineKeyboardButton("لغو", callback_data=f"maint_admin_section_cancel:{token}")],
        ]),
    )
    pending["pending_label"] = label
    pending["confirmation_token"] = token
    pending["confirmation_message_id"] = getattr(reply, "message_id", None)
    pending["operation_id"] = uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-section:{token}").hex
    return AWAITING_SECTION_CONFIRM


async def _section_confirmation_matches(query, pending: dict, action: str) -> bool:
    if query.data != f"maint_admin_section_{action}:{pending.get('confirmation_token')}":
        await query.answer("این دکمه مربوط به پیش‌نمایش قدیمی است.", show_alert=True)
        return False
    expected = pending.get("confirmation_message_id")
    actual = getattr(getattr(query, "message", None), "message_id", None)
    if type(expected) is int and actual != expected:
        await query.answer("این تأییدیه متعلق به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_section_change(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") not in {"section_add", "section_rename"}:
        await query.answer("پیش‌نمایش زیربخش منقضی شده است.", show_alert=True)
        return MENU
    if not await _section_confirmation_matches(query, pending, "confirm"):
        return AWAITING_SECTION_CONFIRM
    try:
        if pending["kind"] == "section_add":
            result = await maintenance_repository.create_section(
                pending["device"], pending["pending_label"],
                operation_id=pending["operation_id"], admin_id=update.effective_user.id,
            )
            applied = result is not None
        else:
            applied = await maintenance_repository.rename_section(
                pending["device"], pending["item_key"], pending["pending_label"],
                expected_version=pending["expected_version"],
                operation_id=pending["operation_id"], admin_id=update.effective_user.id,
            )
    except ValueError as exc:
        await query.answer(str(exc)[:180], show_alert=True)
        return AWAITING_SECTION_CONFIRM
    except Exception as exc:
        logger.exception("maintenance section change failed type=%s", type(exc).__name__)
        await query.answer("ذخیره انجام نشد؛ پیش‌نمایش همچنان فعال است.", show_alert=True)
        return AWAITING_SECTION_CONFIRM
    device = pending["device"]
    context.user_data.pop("maint_admin_pending", None)
    if applied:
        try:
            await flush_pending_admin_audits()
        except Exception as exc:
            logger.warning("maintenance section audit flush deferred type=%s", type(exc).__name__)
    await query.answer("✅ زیربخش ذخیره شد." if applied else "این عملیات قبلاً انجام شده یا داده تغییر کرده است.")
    text, markup = await _render_device_menu_text(device)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_section_change(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") not in {"section_add", "section_rename"}:
        await query.answer("پیش‌نمایش زیربخش منقضی شده است.", show_alert=True)
        return MENU
    if not await _section_confirmation_matches(query, pending, "cancel"):
        return AWAITING_SECTION_CONFIRM
    device = pending["device"]
    context.user_data.pop("maint_admin_pending", None)
    await query.answer("تغییر لغو شد؛ چیزی ذخیره نشد.")
    text, markup = await _render_device_menu_text(device)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def ask_delete_section_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 4 or parts[0] not in {"maint_admin_section_delete_ask", "s"} or not parts[3].isdigit():
        await _not_found_alert(query)
        return MENU
    _, device, item_key, version_text = parts
    section = await maintenance_repository.get_section(device, item_key)
    if not menu_builder.is_device(device) or not section or not section["is_custom"]:
        await _not_found_alert(query)
        return MENU
    if section["version"] != int(version_text) or await maintenance_repository.get_items(device, item_key):
        await query.answer("فقط زیربخش سفارشیِ خالی قابل حذف است؛ منو به‌روز شد.", show_alert=True)
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU
    token = uuid.uuid4().hex
    context.user_data["maint_admin_section_delete_pending"] = {
        "token": token, "device": device, "item_key": item_key,
        "expected_version": section["version"], "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "operation_id": uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-section-delete:{token}").hex,
    }
    await query.answer()
    await query.edit_message_text(
        f"⚠️ زیربخش خالی «{section['label']}» حذف شود؟\nاین عملیات قابل بازگشت نیست.",
        reply_markup=InlineKeyboardMarkup([
            [styled_button("بله، حذف شود", DANGER, callback_data=_checked_callback(f"sdok:{token}"))],
            [InlineKeyboardButton("انصراف", callback_data=_checked_callback(f"sdno:{token}"))],
        ]),
    )
    return AWAITING_SECTION_DELETE_CONFIRM


async def _section_delete_matches(query, pending: dict, action: str) -> bool:
    expected_action = {"confirm": "sdok", "cancel": "sdno"}.get(action)
    compact = f"{expected_action}:{pending.get('token')}" if expected_action else None
    legacy = f"maint_admin_section_delete_{action}:{pending.get('token')}"
    if query.data not in {compact, legacy}:
        await query.answer("این تأییدیه قدیمی است.", show_alert=True)
        return False
    actual = getattr(getattr(query, "message", None), "message_id", None)
    if type(pending.get("message_id")) is int and actual != pending["message_id"]:
        await query.answer("این تأییدیه متعلق به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_delete_section(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_section_delete_pending")
    if not isinstance(pending, dict) or not await _section_delete_matches(query, pending, "confirm"):
        return AWAITING_SECTION_DELETE_CONFIRM
    try:
        applied = await maintenance_repository.delete_section(
            pending["device"], pending["item_key"],
            expected_version=pending["expected_version"],
            operation_id=pending["operation_id"], admin_id=update.effective_user.id,
        )
    except Exception as exc:
        logger.warning("maintenance section delete failed type=%s", type(exc).__name__)
        await query.answer("حذف انجام نشد؛ زیربخش ممکن است محتوا داشته باشد.", show_alert=True)
        return AWAITING_SECTION_DELETE_CONFIRM
    device = pending["device"]
    context.user_data.pop("maint_admin_section_delete_pending", None)
    if applied:
        try:
            await flush_pending_admin_audits()
        except Exception as exc:
            logger.warning("maintenance section delete audit flush deferred type=%s", type(exc).__name__)
    await query.answer("✅ زیربخش حذف شد." if applied else "این زیربخش تغییر کرده یا حذف شده است.")
    text, markup = await _render_device_menu_text(device)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_delete_section(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_section_delete_pending")
    if not isinstance(pending, dict) or not await _section_delete_matches(query, pending, "cancel"):
        return AWAITING_SECTION_DELETE_CONFIRM
    device, item_key = pending["device"], pending["item_key"]
    context.user_data.pop("maint_admin_section_delete_pending", None)
    await query.answer("حذف زیربخش لغو شد.")
    text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU
