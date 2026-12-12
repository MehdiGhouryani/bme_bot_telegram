"""Handlers for adding maintenance text and media items with explicit previews."""

from __future__ import annotations

import logging
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from ..db import maintenance_repository
from ..db.equipment_operation_ledger import flush_pending_admin_audits
from ..keyboards import menu_builder, reply_keyboards
from ..utils.entities_to_markdown import FLAVOR_RICH, entities_to_markdown
from ..utils.text_chunking import utf16_len
from .maintenance_admin_common import (
    _clear_pending_preview_keyboard,
    _ensure_current_admin,
    _not_found_alert,
)
from .maintenance_admin_views import _render_item_menu_text

logger = logging.getLogger(__name__)

# State values are shared with the parent maintenance ConversationHandler.
MENU = "maint_admin_menu"
AWAITING_TEXT = "maint_admin_awaiting_text"
AWAITING_PHOTO = "maint_admin_awaiting_photo"
AWAITING_VIDEO = "maint_admin_awaiting_video"
AWAITING_ADD_CONFIRM = "maint_admin_awaiting_add_confirm"

_VALID_CONTENT_TYPES = frozenset({"text", "photo", "video"})

_ADD_PROMPTS = {
    "text": "متن این آیتم رو بفرستید (یا /cancel برای انصراف):",
    "photo": "عکس رو بفرستید؛ می‌تونید کپشن هم اضافه کنید (یا /cancel):",
    "video": "ویدیو رو بفرستید؛ می‌تونید کپشن هم اضافه کنید (یا /cancel):",
}


async def start_add_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Add callback uses compact "a:{device}:{key}:{t|p|v}" (legacy prefix accepted)."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 3)
    if len(parts) != 4 or parts[0] not in {"maint_admin_add", "a"}:
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key, content_type = parts
    content_type = {"t": "text", "p": "photo", "v": "video"}.get(content_type, content_type)

    if (
        not menu_builder.is_device(device)
        or not await maintenance_repository.get_section(device, item_key)
        or content_type not in _VALID_CONTENT_TYPES
    ):
        await _not_found_alert(query)
        return ConversationHandler.END

    previous_pending = context.user_data.get("maint_admin_pending")
    await _clear_pending_preview_keyboard(context, previous_pending)
    context.user_data.pop("maint_admin_pending", None)
    context.user_data.pop("maint_admin_delete_pending", None)

    await query.answer()
    section = await maintenance_repository.get_section(device, item_key)
    label = section["label"] if section else item_key
    await query.edit_message_text(
        text=f"در حال افزودن آیتم برای «{device} / {label}».\n\n{_ADD_PROMPTS[content_type]}"
    )

    query_id = getattr(query, "id", None)
    operation_id = (
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"maintenance-add:{query_id}:{update.effective_user.id}:{device}:{item_key}:{content_type}",
        ).hex
        if query_id else uuid.uuid4().hex
    )
    context.user_data["maint_admin_pending"] = {
        "device": device,
        "item_key": item_key,
        "kind": "add",
        "content_type": content_type,
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "operation_id": operation_id,
    }
    return {"text": AWAITING_TEXT, "photo": AWAITING_PHOTO, "video": AWAITING_VIDEO}[content_type]


def _add_confirmation_markup(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تأیید و افزودن", callback_data=f"maint_admin_add_confirm:{token}")],
        [InlineKeyboardButton("❌ لغو افزودن", callback_data=f"maint_admin_add_cancel:{token}")],
    ])


async def _cancel_add_on_menu_button(
    update: Update, context: ContextTypes.DEFAULT_TYPE, *,
    content_type: str, text_content: str | None,
) -> bool:
    """Treat reply-keyboard navigation as cancellation, never as maintenance content."""
    if content_type != "text" or not isinstance(text_content, str):
        return False
    if text_content not in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        return False
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "add":
        return False

    await _clear_pending_preview_keyboard(context, pending)
    context.user_data.pop("maint_admin_pending", None)
    await update.effective_message.reply_text("افزودن تعمیرات با انتخاب دکمهٔ منو لغو شد؛ چیزی ذخیره نشد.")
    text, markup = await _render_item_menu_text(pending["device"], pending["item_key"])
    try:
        await context.bot.edit_message_text(
            chat_id=pending["chat_id"], message_id=pending["message_id"],
            text=text, reply_markup=markup,
        )
    except Exception as refresh_error:
        logger.warning(
            "maintenance menu refresh after add cancellation failed type=%s",
            type(refresh_error).__name__,
        )
        try:
            await context.bot.send_message(
                chat_id=pending["chat_id"], text=text, reply_markup=markup,
            )
        except Exception as notice_error:
            logger.warning(
                "maintenance menu fallback after add cancellation failed type=%s",
                type(notice_error).__name__,
            )
    return True


async def _preview_add_item(
    update: Update, context: ContextTypes.DEFAULT_TYPE, *,
    content_type: str, text_content: str | None, file_id: str | None,
) -> int:
    """Show a draft and require an explicit, message-bound confirmation before INSERT."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    if await _cancel_add_on_menu_button(
        update, context, content_type=content_type, text_content=text_content,
    ):
        return MENU

    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "add":
        await update.effective_message.reply_text(
            "درخواست افزودن منقضی شده است؛ از منوی تعمیرات دوباره شروع کنید."
        )
        return ConversationHandler.END

    expected_type = pending.get("content_type")
    if content_type != expected_type:
        await update.effective_message.reply_text(
            "نوع محتوای ارسالی با نوع انتخاب‌شده یکی نیست. برای تغییر نوع، /cancel بزنید "
            "و افزودن را دوباره شروع کنید."
        )
        return AWAITING_ADD_CONFIRM if pending.get("confirmation_token") else {
            "text": AWAITING_TEXT, "photo": AWAITING_PHOTO, "video": AWAITING_VIDEO,
        }.get(expected_type, ConversationHandler.END)

    if content_type == "text":
        if not isinstance(text_content, str) or not text_content.strip():
            await update.effective_message.reply_text("متن خالی قابل ثبت نیست؛ متن را دوباره بفرستید.")
            return AWAITING_TEXT
        file_id = None
    else:
        if not isinstance(file_id, str) or not file_id.strip():
            await update.effective_message.reply_text("شناسهٔ رسانه دریافت نشد؛ فایل را دوباره ارسال کنید.")
            return AWAITING_PHOTO if content_type == "photo" else AWAITING_VIDEO
        if text_content is not None and not isinstance(text_content, str):
            await update.effective_message.reply_text("کپشن معتبر نیست؛ رسانه را دوباره ارسال کنید.")
            return AWAITING_PHOTO if content_type == "photo" else AWAITING_VIDEO

    device, item_key = pending["device"], pending["item_key"]
    section = await maintenance_repository.get_section(device, item_key)
    label = section["label"] if section else item_key
    type_label = {"text": "متن", "photo": "عکس", "video": "ویدیو"}[content_type]
    preview_body = text_content or ("بدون کپشن" if content_type != "text" else "")
    if utf16_len(preview_body) > 3500:
        preview_body = preview_body[:1700] + "\n\n… ادامهٔ محتوا در پیش‌نمایش کوتاه شده است."
    if content_type == "text":
        preview_source = preview_body
    else:
        preview_source = (
            "رسانهٔ ارسالی در پیام قبلی نمایش داده شده است.\n"
            f"کپشن:\n{preview_body}"
        )
    preview = (
        f"پیش‌نمایش افزودن آیتم جدید\n"
        f"دستگاه: {device}\n"
        f"زیربخش: {label}\n"
        f"نوع: {type_label}\n\n"
        f"{preview_source}\n\n"
        "هنوز در دیتابیس ذخیره نشده است. برای ثبت، تأیید کنید."
    )
    token = uuid.uuid4().hex
    try:
        confirmation_message = await update.effective_message.reply_text(
            preview, reply_markup=_add_confirmation_markup(token),
        )
    except Exception as preview_error:
        logger.warning(
            "maintenance add preview failed device=%s item_key=%s error_type=%s",
            device, item_key, type(preview_error).__name__,
        )
        await update.effective_message.reply_text(
            "پیش‌نمایش ارسال نشد؛ هیچ محتوایی ذخیره نشده است. دوباره ارسال کنید."
        )
        if pending.get("confirmation_token"):
            # The previously previewed draft is still valid. Keep its callback
            # state active when a replacement preview could not be delivered.
            return AWAITING_ADD_CONFIRM
        return AWAITING_TEXT if content_type == "text" else (
            AWAITING_PHOTO if content_type == "photo" else AWAITING_VIDEO
        )

    old_message_id = pending.get("confirmation_message_id")
    new_message_id = getattr(confirmation_message, "message_id", None)
    new_message_id = new_message_id if type(new_message_id) is int else None
    if old_message_id and old_message_id != new_message_id:
        await _clear_pending_preview_keyboard(context, pending)

    pending["pending_text"] = text_content
    pending["pending_file_id"] = file_id
    pending["confirmation_token"] = token
    pending["confirmation_message_id"] = new_message_id
    pending["confirmation_chat_id"] = update.effective_chat.id if update.effective_chat else pending["chat_id"]
    pending["operation_id"] = uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"maintenance-add:{token}:{update.effective_user.id}",
    ).hex
    return AWAITING_ADD_CONFIRM


async def receive_text_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text_content = entities_to_markdown(
        update.effective_message.text, getattr(update.effective_message, "entities", None), flavor=FLAVOR_RICH,
    )
    return await _preview_add_item(
        update, context, content_type="text", text_content=text_content, file_id=None,
    )


async def receive_photo_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    photos = getattr(update.effective_message, "photo", None) or []
    if not photos:
        await update.effective_message.reply_text("لطفاً عکس را به‌صورت Photo ارسال کنید.")
        return AWAITING_PHOTO
    photo = max(
        photos,
        key=lambda item: (
            int(getattr(item, "width", 0) or 0) * int(getattr(item, "height", 0) or 0),
            int(getattr(item, "file_size", 0) or 0),
        ),
    )
    return await _preview_add_item(
        update, context, content_type="photo",
        text_content=(
            entities_to_markdown(
                update.effective_message.caption, getattr(update.effective_message, "caption_entities", None), flavor=FLAVOR_RICH,
            ) if update.effective_message.caption is not None else None
        ), file_id=getattr(photo, "file_id", None),
    )


async def receive_video_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    video = getattr(update.effective_message, "video", None)
    return await _preview_add_item(
        update, context, content_type="video",
        text_content=(
            entities_to_markdown(
                update.effective_message.caption, getattr(update.effective_message, "caption_entities", None), flavor=FLAVOR_RICH,
            ) if update.effective_message.caption is not None else None
        ),
        file_id=getattr(video, "file_id", None) if video else None,
    )


async def _add_confirmation_matches(query, pending: dict, action: str) -> bool:
    token = pending.get("confirmation_token")
    if not token or query.data != f"maint_admin_add_{action}:{token}":
        await query.answer("این دکمه مربوط به پیش‌نمایش قدیمی است.", show_alert=True)
        return False
    expected_message_id = pending.get("confirmation_message_id")
    actual_message_id = getattr(getattr(query, "message", None), "message_id", None)
    if type(expected_message_id) is int and actual_message_id != expected_message_id:
        await query.answer("این دکمه مربوط به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_add_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "add":
        await query.answer("پیش‌نمایش افزودن منقضی شده است.", show_alert=True)
        return MENU
    if not await _add_confirmation_matches(query, pending, "confirm"):
        return AWAITING_ADD_CONFIRM

    device, item_key = pending["device"], pending["item_key"]
    try:
        applied = await maintenance_repository.add_item(
            device, item_key, pending["content_type"],
            pending.get("pending_text"), pending.get("pending_file_id"),
            operation_id=pending["operation_id"],
            admin_id=update.effective_user.id,
        )
        audit_result = await flush_pending_admin_audits()
    except Exception as save_error:
        logger.exception(
            "maintenance add could not be committed device=%s item_key=%s operation_id=%s",
            device, item_key, pending.get("operation_id"),
        )
        await query.answer(
            "ذخیره تأیید نشد؛ پیش‌نمایش همچنان فعال است. دوباره تأیید کنید.",
            show_alert=True,
        )
        return AWAITING_ADD_CONFIRM

    context.user_data.pop("maint_admin_pending", None)
    if audit_result.get("pending"):
        answer = "✅ آیتم ذخیره شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند."
    elif applied:
        answer = "✅ آیتم با موفقیت ذخیره شد."
    else:
        answer = "✅ این آیتم قبلاً ذخیره شده بود؛ از درج تکراری جلوگیری شد."

    await query.answer(answer)
    text, markup = await _render_item_menu_text(device, item_key)
    try:
        await context.bot.edit_message_text(
            chat_id=pending["chat_id"], message_id=pending["message_id"],
            text=text, reply_markup=markup,
        )
    except Exception as refresh_error:
        logger.warning(
            "maintenance menu refresh after add failed device=%s type=%s",
            device, type(refresh_error).__name__,
        )
        try:
            await context.bot.send_message(
                chat_id=pending["chat_id"], text=text, reply_markup=markup,
            )
        except Exception as notice_error:
            logger.warning(
                "maintenance menu fallback after add failed type=%s",
                type(notice_error).__name__,
            )
    try:
        await query.edit_message_text(answer, reply_markup=None)
    except Exception as confirmation_error:
        logger.debug(
            "maintenance add confirmation cleanup skipped type=%s",
            type(confirmation_error).__name__,
        )
    return MENU


async def cancel_add_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "add":
        await query.answer("پیش‌نمایش افزودن منقضی شده است.", show_alert=True)
        return MENU
    if not await _add_confirmation_matches(query, pending, "cancel"):
        return AWAITING_ADD_CONFIRM

    device, item_key = pending["device"], pending["item_key"]
    context.user_data.pop("maint_admin_pending", None)
    await query.answer("افزودن لغو شد؛ چیزی ذخیره نشد.")
    text, markup = await _render_item_menu_text(device, item_key)
    try:
        await context.bot.edit_message_text(
            chat_id=pending["chat_id"], message_id=pending["message_id"],
            text=text, reply_markup=markup,
        )
    except Exception as refresh_error:
        logger.debug(
            "maintenance menu refresh after add cancel failed type=%s",
            type(refresh_error).__name__,
        )
        try:
            await context.bot.send_message(
                chat_id=pending["chat_id"], text=text, reply_markup=markup,
            )
        except Exception as notice_error:
            logger.warning(
                "maintenance menu fallback after add cancel failed type=%s",
                type(notice_error).__name__,
            )
    try:
        await query.edit_message_text("افزودن لغو شد؛ چیزی ذخیره نشد.", reply_markup=None)
    except Exception as confirmation_error:
        logger.debug(
            "maintenance add cancel confirmation cleanup skipped type=%s",
            type(confirmation_error).__name__,
        )
    return MENU


async def remind_add_confirmation_needed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "پیش‌نمایش منتظر تأیید است. برای اصلاح، همان نوع محتوا را دوباره بفرستید؛ "
        "برای ثبت، دکمهٔ تأیید و برای انصراف، لغو را بزنید."
    )


async def remind_photo_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _cancel_add_on_menu_button(
        update, context, content_type="text", text_content=update.effective_message.text,
    ):
        return MENU
    await update.effective_message.reply_text("لطفاً یه عکس بفرستید، یا /cancel بزنید.")
    return AWAITING_PHOTO


async def remind_video_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _cancel_add_on_menu_button(
        update, context, content_type="text", text_content=update.effective_message.text,
    ):
        return MENU
    await update.effective_message.reply_text("لطفاً یه ویدیو بفرستید، یا /cancel بزنید.")
    return AWAITING_VIDEO
