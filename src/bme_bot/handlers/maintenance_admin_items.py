"""Handlers for editing and deleting individual maintenance items."""

from __future__ import annotations

import logging
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from ..db import maintenance_repository
from ..db.equipment_operation_ledger import flush_pending_admin_audits, operation_exists
from ..keyboards import menu_builder, reply_keyboards
from ..utils.button_style import DANGER, styled_button
from ..utils.entities_to_markdown import FLAVOR_RICH, entities_to_markdown
from ..utils.text_chunking import utf16_len
from .maintenance_admin_common import (
    _clear_pending_preview_keyboard,
    _ensure_current_admin,
    _not_found_alert,
)
from .maintenance_admin_views import _render_item_menu_text, _render_selected_item_menu_text

logger = logging.getLogger(__name__)

# State values are shared with the parent maintenance ConversationHandler.
MENU = "maint_admin_menu"
AWAITING_EDIT_TEXT = "maint_admin_awaiting_edit_text"
AWAITING_EDIT_CONFIRM = "maint_admin_awaiting_edit_confirm"
AWAITING_DELETE_CONFIRM = "maint_admin_awaiting_delete_confirm"


async def start_edit_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start an edit after checking the item's current section revision."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    parts = query.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await _not_found_alert(query)
        return ConversationHandler.END

    item_id, expected_revision = int(parts[1]), int(parts[2])
    snapshot = await maintenance_repository.get_item_snapshot(item_id)
    if not snapshot or not menu_builder.is_device(snapshot[0]) or not await maintenance_repository.get_section(snapshot[0], snapshot[1]):
        await _not_found_alert(query)
        return MENU
    device, item_key, content_type = snapshot[0], snapshot[1], snapshot[2]
    if int(snapshot[6]) != expected_revision:
        await query.answer("این دکمه قدیمی است؛ منو را دوباره باز کنید.", show_alert=True)
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU

    await query.answer()
    await query.edit_message_text(
        text=(
            f"ویرایش آیتم #{item_id} از «{(await maintenance_repository.get_section(device, item_key))['label']}»\n\n"
            "متن جدید را بفرستید. برای آیتم رسانه‌ای، این متن جایگزین کپشن می‌شود.\n"
            "برای انصراف /cancel را بفرستید."
        )
    )
    context.user_data["maint_admin_pending"] = {
        "kind": "edit",
        "device": device,
        "item_key": item_key,
        "item_id": item_id,
        "content_type": content_type,
        "expected_revision": expected_revision,
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
    }
    return AWAITING_EDIT_TEXT


async def receive_edit_item_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "edit":
        await update.effective_message.reply_text("درخواست ویرایش منقضی شده است؛ از منوی تعمیرات دوباره شروع کنید.")
        return ConversationHandler.END

    new_text = entities_to_markdown(
        update.effective_message.text, getattr(update.effective_message, "entities", None), flavor=FLAVOR_RICH,
    )
    if new_text in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        await _clear_pending_preview_keyboard(context, pending)
        context.user_data.pop("maint_admin_pending", None)
        await update.effective_message.reply_text("ویرایش تعمیرات به‌خاطر انتخاب دکمهٔ منو لغو شد؛ تغییری ذخیره نشد.")
        text, markup = await _render_item_menu_text(pending["device"], pending["item_key"])
        try:
            await context.bot.edit_message_text(
                chat_id=pending["chat_id"], message_id=pending["message_id"],
                text=text, reply_markup=markup,
            )
        except Exception as refresh_error:
            logger.warning(
                "maintenance menu refresh after edit cancellation failed type=%s",
                type(refresh_error).__name__,
            )
            try:
                await context.bot.send_message(
                    chat_id=pending["chat_id"], text=text, reply_markup=markup,
                )
            except Exception as notice_error:
                logger.warning(
                    "maintenance menu fallback after edit cancellation failed type=%s",
                    type(notice_error).__name__,
                )
        return MENU
    if not isinstance(new_text, str) or not new_text.strip():
        await update.effective_message.reply_text("متن خالی قابل ثبت نیست؛ متن جدید را بفرستید یا /cancel کنید.")
        return AWAITING_EDIT_TEXT

    token = uuid.uuid4().hex
    preview_body = new_text
    if utf16_len(preview_body) > 3500:
        preview_body = preview_body[:1700] + "\n\n… ادامهٔ متن در پیش‌نمایش کوتاه شده است."
    preview = f"پیش‌نمایش ویرایش آیتم #{pending['item_id']}:\n\n{preview_body}\n\nتغییر هنوز ذخیره نشده است."
    try:
        reply = await update.effective_message.reply_text(
            preview,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ تأیید و ذخیره", callback_data=f"maint_admin_edit_confirm:{token}")],
                [InlineKeyboardButton("لغو ویرایش", callback_data=f"maint_admin_edit_cancel:{token}")],
            ]),
        )
    except Exception as preview_error:
        logger.warning(
            "maintenance edit preview failed item_id=%s error_type=%s",
            pending.get("item_id"), type(preview_error).__name__,
        )
        await update.effective_message.reply_text("پیش‌نمایش ارسال نشد؛ هیچ تغییری ذخیره نشده است. دوباره تلاش کنید.")
        return AWAITING_EDIT_TEXT

    old_confirmation = pending.get("confirmation_message_id")
    reply_id = getattr(reply, "message_id", None)
    pending["pending_text"] = new_text
    pending["confirmation_token"] = token
    pending["confirmation_message_id"] = reply_id if type(reply_id) is int else None
    pending["operation_id"] = uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-edit:{token}").hex
    if old_confirmation and old_confirmation != pending["confirmation_message_id"]:
        await _clear_pending_preview_keyboard(context, {
            "confirmation_message_id": old_confirmation,
            "confirmation_chat_id": pending["chat_id"],
        })
    return AWAITING_EDIT_CONFIRM


async def _edit_confirmation_matches(query, pending: dict, action: str) -> bool:
    token = pending.get("confirmation_token")
    if not token or query.data != f"maint_admin_edit_{action}:{token}":
        await query.answer("این دکمه مربوط به پیش‌نمایش قدیمی است.", show_alert=True)
        return False
    expected_message_id = pending.get("confirmation_message_id")
    actual_message_id = getattr(getattr(query, "message", None), "message_id", None)
    if expected_message_id is not None and actual_message_id != expected_message_id:
        await query.answer("این دکمه مربوط به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_edit_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "edit":
        await query.answer("پیش‌نمایش ویرایش منقضی شده است.", show_alert=True)
        return MENU
    if not await _edit_confirmation_matches(query, pending, "confirm"):
        return AWAITING_EDIT_CONFIRM

    try:
        applied = await maintenance_repository.update_item_text(
            pending["device"], pending["item_key"], pending["item_id"], pending["pending_text"],
            expected_revision=pending["expected_revision"],
            operation_id=pending["operation_id"],
            admin_id=update.effective_user.id,
        )
    except Exception:
        logger.exception(
            "maintenance item edit failed device=%s item=%s id=%s",
            pending.get("device"), pending.get("item_key"), pending.get("item_id"),
        )
        await query.answer("ذخیره انجام نشد؛ پیش‌نمایش را دوباره تأیید کنید.", show_alert=True)
        return AWAITING_EDIT_CONFIRM

    audit_result = {"pending": False}
    if not applied:
        # A duplicate callback for an already committed operation is not a stale edit.
        # The repository keeps its established False return for exact replays; consult
        # the durable ledger to distinguish that case from a rolled-back stale update.
        applied = await operation_exists(pending["operation_id"])
    if applied:
        try:
            audit_result = await flush_pending_admin_audits()
        except Exception as audit_error:
            logger.warning("maintenance edit audit flush deferred type=%s", type(audit_error).__name__)

    device, item_key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_pending", None)
    if not applied:
        await query.answer("محتوا از زمان بازشدن فرم تغییر کرده؛ ویرایش اعمال نشد.", show_alert=True)
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU

    answer = (
        "✅ متن ذخیره شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند."
        if audit_result.get("pending") else "✅ متن / کپشن با موفقیت ویرایش شد."
    )
    await query.answer(answer)
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _snapshot, text, markup = rendered
        await query.edit_message_text(text=text, reply_markup=markup)
    else:
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_edit_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "edit":
        await query.answer("پیش‌نمایش ویرایش منقضی شده است.", show_alert=True)
        return MENU
    if not await _edit_confirmation_matches(query, pending, "cancel"):
        return AWAITING_EDIT_CONFIRM

    device, item_key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_pending", None)
    await query.answer("ویرایش لغو شد.")
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _snapshot, text, markup = rendered
    else:
        text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def ask_delete_item_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    parts = query.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await _not_found_alert(query)
        return ConversationHandler.END
    item_id, expected_revision = int(parts[1]), int(parts[2])
    snapshot = await maintenance_repository.get_item_snapshot(item_id)
    if not snapshot or not menu_builder.is_device(snapshot[0]) or not await maintenance_repository.get_section(snapshot[0], snapshot[1]):
        await _not_found_alert(query)
        return MENU
    device, item_key = snapshot[0], snapshot[1]
    if int(snapshot[6]) != expected_revision:
        await query.answer("این فهرست قدیمی است؛ هیچ آیتمی حذف نشد.", show_alert=True)
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU

    token = uuid.uuid4().hex
    context.user_data["maint_admin_delete_pending"] = {
        "token": token, "device": device, "item_key": item_key,
        "chat_id": query.message.chat_id if query.message else None,
        "item_id": item_id, "expected_revision": expected_revision,
        "message_id": getattr(query.message, "message_id", None),
        "operation_id": uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-delete:{token}").hex,
    }
    await query.answer()
    await query.edit_message_text(
        text=(
            f"⚠️ آیتم #{item_id} از «{(await maintenance_repository.get_section(device, item_key))['label']}» حذف شود؟\n"
            "این عملیات فقط همین آیتم را حذف می‌کند."
        ),
        reply_markup=InlineKeyboardMarkup([
            [styled_button("بله، فقط همین آیتم حذف شود", DANGER, callback_data=f"maint_admin_delete_confirm:{token}")],
            [InlineKeyboardButton("انصراف", callback_data=f"maint_admin_delete_cancel:{token}")],
        ]),
    )
    return AWAITING_DELETE_CONFIRM


async def _delete_confirmation_matches(query, pending: dict, action: str) -> bool:
    token = pending.get("token")
    if not token or query.data != f"maint_admin_delete_{action}:{token}":
        await query.answer("این تأییدیه قدیمی است.", show_alert=True)
        return False
    expected_message_id = pending.get("message_id")
    actual_message_id = getattr(getattr(query, "message", None), "message_id", None)
    if type(expected_message_id) is int and actual_message_id != expected_message_id:
        await query.answer("این تأییدیه متعلق به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_delete_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_delete_pending")
    if not isinstance(pending, dict):
        await query.answer("تأییدیه حذف منقضی شده است.", show_alert=True)
        return MENU
    if not await _delete_confirmation_matches(query, pending, "confirm"):
        return AWAITING_DELETE_CONFIRM

    try:
        applied = await maintenance_repository.delete_single_item(
            pending["device"], pending["item_key"], pending["item_id"],
            expected_revision=pending["expected_revision"],
            operation_id=pending["operation_id"],
            admin_id=update.effective_user.id,
        )
    except Exception:
        logger.exception(
            "maintenance item delete failed device=%s item=%s id=%s",
            pending.get("device"), pending.get("item_key"), pending.get("item_id"),
        )
        await query.answer("حذف انجام نشد؛ تأییدیه را دوباره بررسی کنید.", show_alert=True)
        return AWAITING_DELETE_CONFIRM

    audit_result = {"pending": False}
    if not applied:
        applied = await operation_exists(pending["operation_id"])
    if applied:
        try:
            audit_result = await flush_pending_admin_audits()
        except Exception as audit_error:
            logger.warning("maintenance delete audit flush deferred type=%s", type(audit_error).__name__)

    device, item_key = pending["device"], pending["item_key"]
    context.user_data.pop("maint_admin_delete_pending", None)
    if not applied:
        await query.answer("محتوا تغییر کرده یا آیتم حذف شده است؛ عملیات انجام نشد.", show_alert=True)
    elif audit_result.get("pending"):
        await query.answer("✅ آیتم حذف شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند.")
    else:
        await query.answer("✅ آیتم حذف شد.")

    text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_delete_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_delete_pending")
    if not isinstance(pending, dict):
        await query.answer("تأییدیه حذف منقضی شده است.", show_alert=True)
        return MENU
    if not await _delete_confirmation_matches(query, pending, "cancel"):
        return AWAITING_DELETE_CONFIRM

    device, item_key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_delete_pending", None)
    await query.answer("حذف لغو شد.")
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _snapshot, text, markup = rendered
    else:
        text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU
