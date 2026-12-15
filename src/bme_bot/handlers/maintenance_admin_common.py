"""Shared safety and pending-preview helpers for maintenance admin handlers."""

from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import ContextTypes

from ..utils.admin import is_admin

logger = logging.getLogger(__name__)


def _not_found_alert(query):
    return query.answer("اطلاعاتی یافت نشد.", show_alert=True)


async def _ensure_current_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Re-check permissions and keep one pending maintenance draft bound to its chat."""
    user = update.effective_user
    if user and is_admin(user.id):
        current_chat = getattr(update, "effective_chat", None)
        pending_states = (
            context.user_data.get("maint_admin_pending"),
            context.user_data.get("maint_admin_delete_pending"),
            context.user_data.get("maint_admin_section_delete_pending"),
        )
        for pending in pending_states:
            pending_chat_id = pending.get("chat_id") if isinstance(pending, dict) else None
            if (
                pending_chat_id is not None
                and current_chat is not None
                and pending_chat_id != current_chat.id
            ):
                message = "یک عملیات تعمیرات در گفت‌وگوی دیگری باز است؛ ابتدا همان را تکمیل یا لغو کنید."
                query = getattr(update, "callback_query", None)
                if query:
                    await query.answer(message, show_alert=True)
                else:
                    effective_message = getattr(update, "effective_message", None) or getattr(update, "message", None)
                    if effective_message:
                        await effective_message.reply_text(message)
                return False
        return True

    for pending in pending_states:
        await _clear_pending_preview_keyboard(context, pending)
    context.user_data.pop("maint_admin_pending", None)
    context.user_data.pop("maint_admin_delete_pending", None)
    context.user_data.pop("maint_admin_section_delete_pending", None)
    message = "دسترسی ادمین شما برای این عملیات معتبر نیست. از ابتدا وارد شوید."
    query = getattr(update, "callback_query", None)
    if query:
        await query.answer(message, show_alert=True)
    else:
        effective_message = getattr(update, "effective_message", None) or getattr(update, "message", None)
        if effective_message:
            await effective_message.reply_text(message)
    return False


async def _clear_pending_preview_keyboard(
    context: ContextTypes.DEFAULT_TYPE, pending: dict | None,
) -> None:
    """Disable the most recent preview buttons when a draft is retired or replaced."""
    if not isinstance(pending, dict):
        return
    message_id = pending.get("confirmation_message_id") or pending.get("message_id")
    chat_id = pending.get("confirmation_chat_id") or pending.get("chat_id")
    if type(message_id) is not int or chat_id is None:
        return
    try:
        await context.bot.edit_message_reply_markup(
            chat_id=chat_id, message_id=message_id, reply_markup=None,
        )
    except Exception as cleanup_error:
        logger.debug(
            "maintenance add confirmation cleanup skipped error_type=%s",
            type(cleanup_error).__name__,
        )
