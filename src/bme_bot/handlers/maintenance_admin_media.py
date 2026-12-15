"""Conversation handlers for replacing existing maintenance media safely."""

from __future__ import annotations

import logging
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from ..db import maintenance_repository
from ..db.equipment_operation_ledger import flush_pending_admin_audits, operation_exists
from ..utils.entities_to_markdown import FLAVOR_RICH, entities_to_markdown
from ..utils.text_chunking import utf16_len
from .maintenance_admin_common import _ensure_current_admin, _not_found_alert
from .maintenance_admin_views import _render_item_menu_text, _render_selected_item_menu_text

logger = logging.getLogger(__name__)

# These state values are shared with the parent maintenance ConversationHandler.
MENU = "maint_admin_menu"
AWAITING_MEDIA = "maint_admin_awaiting_media"
AWAITING_MEDIA_CONFIRM = "maint_admin_awaiting_media_confirm"


async def start_replace_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await _not_found_alert(query)
        return MENU
    item_id, revision = int(parts[1]), int(parts[2])
    snapshot = await maintenance_repository.get_item_snapshot(item_id)
    if not snapshot or snapshot[2] not in {"photo", "video"} or not await maintenance_repository.get_section(snapshot[0], snapshot[1]):
        await _not_found_alert(query)
        return MENU
    if int(snapshot[6]) != revision:
        await query.answer("فهرست رسانه قدیمی است؛ دوباره باز کنید.", show_alert=True)
        text, markup = await _render_item_menu_text(snapshot[0], snapshot[1])
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU
    context.user_data["maint_admin_pending"] = {
        "kind": "replace_media", "device": snapshot[0], "item_key": snapshot[1],
        "item_id": item_id, "content_type": snapshot[2], "expected_revision": revision,
        "old_caption": snapshot[3], "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
    }
    await query.answer()
    await query.edit_message_text(
        f"فایل جدید برای آیتم #{item_id} را به‌شکل {'عکس' if snapshot[2] == 'photo' else 'ویدیو'} بفرستید.\n"
        "کپشن ارسالی جایگزین قبلی می‌شود؛ بدون کپشن، کپشن قبلی حفظ می‌شود. برای انصراف /cancel."
    )
    return AWAITING_MEDIA


async def _preview_media_replacement(update: Update, context: ContextTypes.DEFAULT_TYPE, *, content_type: str, file_id: str | None, caption: str | None) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "replace_media":
        await update.effective_message.reply_text("درخواست جایگزینی رسانه منقضی شده است؛ دوباره شروع کنید.")
        return ConversationHandler.END
    if content_type != pending["content_type"] or not isinstance(file_id, str) or not file_id.strip():
        await update.effective_message.reply_text("نوع رسانه با آیتم انتخاب‌شده مطابقت ندارد؛ فایل درست را بفرستید.")
        return AWAITING_MEDIA
    new_caption = caption if caption is not None else pending.get("old_caption")
    if new_caption is not None and utf16_len(new_caption) > 4096:
        await update.effective_message.reply_text("متن رسانه بیش از ۴۰۹۶ واحد UTF-16 است.")
        return AWAITING_MEDIA
    token = uuid.uuid4().hex
    preview = (
        f"پیش‌نمایش جایگزینی فایل آیتم #{pending['item_id']}\n"
        f"نوع: {'عکس' if content_type == 'photo' else 'ویدیو'}\n"
        f"کپشن: {(new_caption or 'بدون کپشن')[:500]}\n\nفایل قبلی هنوز دست‌نخورده است."
    )
    reply = await update.effective_message.reply_text(
        preview,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ تأیید جایگزینی فایل", callback_data=f"maint_admin_media_confirm:{token}")],
            [InlineKeyboardButton("لغو", callback_data=f"maint_admin_media_cancel:{token}")],
        ]),
    )
    pending.update({
        "pending_file_id": file_id, "pending_caption": new_caption,
        "update_caption": caption is not None, "confirmation_token": token,
        "confirmation_message_id": getattr(reply, "message_id", None),
        "operation_id": uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-media:{token}").hex,
    })
    return AWAITING_MEDIA_CONFIRM


async def receive_replacement_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    photos = getattr(update.effective_message, "photo", None) or []
    if not photos:
        await update.effective_message.reply_text("لطفاً عکس را به‌شکل Photo بفرستید.")
        return AWAITING_MEDIA
    photo = max(photos, key=lambda p: int(getattr(p, "width", 0) or 0) * int(getattr(p, "height", 0) or 0))
    caption = update.effective_message.caption
    caption = entities_to_markdown(caption, getattr(update.effective_message, "caption_entities", None), flavor=FLAVOR_RICH) if caption is not None else None
    return await _preview_media_replacement(update, context, content_type="photo", file_id=getattr(photo, "file_id", None), caption=caption)


async def receive_replacement_video(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    video = getattr(update.effective_message, "video", None)
    caption = update.effective_message.caption
    caption = entities_to_markdown(caption, getattr(update.effective_message, "caption_entities", None), flavor=FLAVOR_RICH) if caption is not None else None
    return await _preview_media_replacement(update, context, content_type="video", file_id=getattr(video, "file_id", None) if video else None, caption=caption)


async def _media_confirmation_matches(query, pending: dict, action: str) -> bool:
    if query.data != f"maint_admin_media_{action}:{pending.get('confirmation_token')}":
        await query.answer("این دکمه مربوط به پیش‌نمایش قدیمی است.", show_alert=True)
        return False
    expected = pending.get("confirmation_message_id")
    actual = getattr(getattr(query, "message", None), "message_id", None)
    if type(expected) is int and actual != expected:
        await query.answer("این تأییدیه متعلق به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_replace_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "replace_media":
        await query.answer("پیش‌نمایش رسانه منقضی شده است.", show_alert=True)
        return MENU
    if not await _media_confirmation_matches(query, pending, "confirm"):
        return AWAITING_MEDIA_CONFIRM
    try:
        applied = await maintenance_repository.update_item_media(
            pending["device"], pending["item_key"], pending["item_id"],
            pending["content_type"], pending["pending_file_id"],
            expected_revision=pending["expected_revision"],
            caption=pending.get("pending_caption"), update_caption=pending.get("update_caption", False),
            operation_id=pending["operation_id"], admin_id=update.effective_user.id,
        )
    except Exception as exc:
        logger.exception("maintenance media replacement failed type=%s", type(exc).__name__)
        await query.answer("جایگزینی انجام نشد؛ فایل قبلی حفظ شده است.", show_alert=True)
        return AWAITING_MEDIA_CONFIRM
    device, key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_pending", None)
    if not applied:
        applied = await operation_exists(pending["operation_id"])
    if applied:
        try:
            await flush_pending_admin_audits()
        except Exception as exc:
            logger.warning("maintenance media audit flush deferred type=%s", type(exc).__name__)
    await query.answer("✅ فایل رسانه جایگزین شد." if applied else "آیتم تغییر کرده؛ فایل جایگزین نشد.", show_alert=not applied)
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _, text, markup = rendered
    else:
        text, markup = await _render_item_menu_text(device, key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_replace_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "replace_media":
        await query.answer("پیش‌نمایش رسانه منقضی شده است.", show_alert=True)
        return MENU
    if not await _media_confirmation_matches(query, pending, "cancel"):
        return AWAITING_MEDIA_CONFIRM
    device, key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_pending", None)
    await query.answer("جایگزینی لغو شد؛ فایل قبلی حفظ شد.")
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _, text, markup = rendered
    else:
        text, markup = await _render_item_menu_text(device, key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def remind_media_needed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.effective_message.reply_text("این مرحله منتظر رسانه از همان نوع آیتم است؛ برای لغو /cancel.")
    return AWAITING_MEDIA


async def remind_media_confirmation_needed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.effective_message.reply_text("پیش‌نمایش منتظر تأیید است؛ دوباره فایل را بفرستید یا تأیید/لغو را بزنید.")
    return AWAITING_MEDIA_CONFIRM
