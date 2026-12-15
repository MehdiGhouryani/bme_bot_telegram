"""Lifecycle handlers for maintenance-admin conversations."""

from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes, ConversationHandler

from ..keyboards import menu_builder
from ..utils.operation_manager import cancel_managed_user_operation
from . import maintenance_callbacks
from .maintenance_admin_common import (
    _clear_pending_keyboard,
    _ensure_current_admin,
    _not_found_alert,
)

logger = logging.getLogger(__name__)


async def exit_to_device(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """callback_data: maint_admin_exit:{device}. بازگشت به صفحه‌ی ۸-دکمه‌ای
    دستگاه، با همان دکمه‌ی «مدیریت تعمیرات» که maintenance_callbacks.with_maintenance_button
    برای ادمین اضافه می‌کند (تا از همین‌جا دوباره بشود وارد این مکالمه شد)."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    _, device = query.data.split(":", 1)
    pending_states = (
        context.user_data.get("maint_admin_pending"),
        context.user_data.get("maint_admin_delete_pending"),
        context.user_data.get("maint_admin_section_delete_pending"),
    )
    for pending in pending_states:
        await _clear_pending_keyboard(context, pending)
    context.user_data.pop("maint_admin_pending", None)
    context.user_data.pop("maint_admin_delete_pending", None)
    context.user_data.pop("maint_admin_section_delete_pending", None)

    if not menu_builder.is_device(device):
        await _not_found_alert(query)
        return ConversationHandler.END

    line = menu_builder.get_device_line(device)
    reply_markup = menu_builder.get_device_detail_markup(device, line)
    reply_markup = await maintenance_callbacks.with_maintenance_button(
        reply_markup, device, update.effective_user.id,
    )

    await query.answer()
    try:
        await query.edit_message_reply_markup(reply_markup=reply_markup)
    except Exception as e:
        logger.debug("maint_admin_exit markup refresh failed device=%s: %s", device, e)

    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    current_chat_id = update.effective_chat.id if update.effective_chat else None
    pending_states = (
        context.user_data.get("maint_admin_pending"),
        context.user_data.get("maint_admin_delete_pending"),
        context.user_data.get("maint_admin_section_delete_pending"),
    )
    if any(
        isinstance(pending, dict)
        and pending.get("chat_id") is not None
        and current_chat_id is not None
        and pending["chat_id"] != current_chat_id
        for pending in pending_states
    ):
        await update.effective_message.reply_text(
            "یک عملیات تعمیرات در گفت‌وگوی دیگری باز است؛ این لغو روی آن تأثیری ندارد."
        )
        return ConversationHandler.END

    await cancel_managed_user_operation(update, context)
    pending_states = (
        context.user_data.get("maint_admin_pending"),
        context.user_data.get("maint_admin_delete_pending"),
        context.user_data.get("maint_admin_section_delete_pending"),
    )
    for pending in pending_states:
        await _clear_pending_keyboard(context, pending)
    context.user_data.pop("maint_admin_pending", None)
    context.user_data.pop("maint_admin_delete_pending", None)
    context.user_data.pop("maint_admin_section_delete_pending", None)
    await update.effective_message.reply_text("لغو شد.")
    return ConversationHandler.END


async def handle_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """هم‌الگو با equipment_admin_edit.handle_edit_timeout."""
    current_chat_id = update.effective_chat.id if update.effective_chat else None
    pending = context.user_data.get("maint_admin_pending")
    delete_pending = context.user_data.get("maint_admin_delete_pending")
    section_delete_pending = context.user_data.get("maint_admin_section_delete_pending")

    pending_matches_chat = (
        isinstance(pending, dict)
        and (pending.get("chat_id") is None or current_chat_id is None or pending.get("chat_id") == current_chat_id)
    )
    delete_matches_chat = (
        isinstance(delete_pending, dict)
        and (delete_pending.get("chat_id") is None or current_chat_id is None or delete_pending.get("chat_id") == current_chat_id)
    )
    if pending_matches_chat:
        await _clear_pending_keyboard(context, pending)
        context.user_data.pop("maint_admin_pending", None)
    if delete_matches_chat:
        await _clear_pending_keyboard(context, delete_pending)
        context.user_data.pop("maint_admin_delete_pending", None)

    section_delete_matches_chat = (
        isinstance(section_delete_pending, dict)
        and (section_delete_pending.get("chat_id") is None or current_chat_id is None or section_delete_pending.get("chat_id") == current_chat_id)
    )
    if section_delete_matches_chat:
        await _clear_pending_keyboard(context, section_delete_pending)
        context.user_data.pop("maint_admin_section_delete_pending", None)

    if update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⏳ زمان مدیریت تعمیرات تمام شد. برای شروع دوباره روی «🔧 مدیریت تعمیرات و نگهداری» بزنید.",
        )
