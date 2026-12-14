# Photo-only admin editing workflow.

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes, ConversationHandler

from ..db import equipment_repository
from ..db.equipment_operation_ledger import flush_pending_admin_audits
from ..keyboards import menu_builder, reply_keyboards
from ..utils.admin import is_admin
from ..utils.equipment_content import prepare_equipment_text
from ..utils.equipment_media import equipment_photo_filename, normalize_equipment_photo
from ..utils.telegram_delivery import DeliveryStatus, call_telegram_once
from ..utils.text_chunking import utf16_len
from . import equipment_callbacks
from .equipment_admin_edit_common import (
    AWAITING_NEW_PHOTO,
    AWAITING_PHOTO_CONFIRMATION,
    DEFINITION_CAPTION_MAX_LENGTH as _DEFINITION_CAPTION_MAX_LENGTH,
    MAX_TELEGRAM_PHOTO_BYTES as _MAX_TELEGRAM_PHOTO_BYTES,
    is_foreign_edit_chat as _is_foreign_edit_chat,
)

logger = logging.getLogger(__name__)


async def start_photo_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start a photo-only edit for the device introduction; the text is preserved."""
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer("شما اجازه‌ی دسترسی به این بخش را ندارید.", show_alert=True)
        return ConversationHandler.END
    active_edit = context.user_data.get("equipment_edit")
    if isinstance(active_edit, dict) and query.message and active_edit.get("chat_id") != query.message.chat_id:
        await query.answer("ویرایش دیگری در گفت‌وگوی دیگر باز است؛ ابتدا آن را لغو یا تکمیل کنید.", show_alert=True)
        return ConversationHandler.END

    prefix = "admin_edit_photo:"
    data = query.data or ""
    device = data[len(prefix):] if data.startswith(prefix) else ""
    if not device or not menu_builder.is_device(device):
        await query.answer("درخواست ویرایش تصویر نامعتبر است.", show_alert=True)
        return ConversationHandler.END
    if not query.message:
        await query.answer("پیام مبدأ در دسترس نیست.", show_alert=True)
        return ConversationHandler.END

    try:
        existing = await equipment_repository.get_definition_with_photo(device)
    except Exception:
        logger.exception("could not inspect current equipment photo device=%s", device)
        await query.answer("خواندن اطلاعات دستگاه ممکن نشد.", show_alert=True)
        return ConversationHandler.END

    line = menu_builder.get_device_line(device)
    has_photo = bool(existing and existing[1])
    raw_existing_photo = existing[1] if existing and existing[1] is not None else None
    if raw_existing_photo is None or raw_existing_photo == "" or raw_existing_photo == b"":
        existing_photo = None
    elif isinstance(raw_existing_photo, str):
        # Support legacy Telegram file_id values during the BLOB transition.
        existing_photo = raw_existing_photo.encode("utf-8")
    elif isinstance(raw_existing_photo, (bytes, bytearray, memoryview)):
        existing_photo = bytes(raw_existing_photo) or None
    else:
        existing_photo = str(raw_existing_photo).encode("utf-8")
    context.user_data["equipment_edit"] = {
        "device": device,
        "action": "definition",
        "line": line,
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "edit_mode": "photo",
        "expected_photo_sha256": hashlib.sha256(existing_photo).hexdigest() if existing_photo is not None else None,
        "check_expected_photo": True,
    }

    await query.answer()
    await context.bot.send_message(
        chat_id=query.message.chat_id,
        text=(
            f"در حال افزودن/تغییر تصویر معرفی «{device}».\n"
            f"وضعیت تصویر فعلی: {'دارای تصویر' if has_photo else 'بدون تصویر'}.\n\n"
            "تصویر جدید را به‌صورت Photo در همین گفت‌وگو ارسال کنید "
            "(نه به شکل File). متن معرفی فعلی حفظ می‌شود.\n"
            "برای انصراف /cancel را بفرستید."
        ),
    )
    return AWAITING_NEW_PHOTO

def _photo_confirmation_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تایید و ذخیره تصویر", callback_data="equipment_photo_confirm")],
        [InlineKeyboardButton("❌ لغو", callback_data="equipment_photo_cancel")],
    ])

async def receive_new_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Preview a Telegram photo and wait for explicit admin confirmation."""
    user = update.effective_user
    if not user or not is_admin(user.id):
        edit_state = context.user_data.pop("equipment_edit", None)
        await _clear_photo_preview_keyboard(context, edit_state)
        await update.message.reply_text("دسترسی ادمین شما برای این ویرایش معتبر نیست.")
        return ConversationHandler.END
    edit_state = context.user_data.get("equipment_edit")
    if _is_foreign_edit_chat(edit_state, getattr(update.effective_chat, "id", None)):
        await update.message.reply_text("این ویرایش تصویر در گفت‌وگوی دیگری باز است؛ برای جلوگیری از تغییر اشتباه، این تصویر نادیده گرفته شد.")
        return ConversationHandler.END
    if not edit_state or edit_state.get("edit_mode") != "photo":
        await update.message.reply_text("وضعیت ویرایش تصویر منقضی شده است؛ دوباره از منوی دستگاه شروع کنید.")
        return ConversationHandler.END

    # If a previous preview is still active, keep its confirmation path alive
    # whenever a replacement upload fails before a new preview is accepted.
    retry_state = (
        AWAITING_PHOTO_CONFIRMATION
        if edit_state.get("pending_photo_data") and edit_state.get("preview_message_id")
        else AWAITING_NEW_PHOTO
    )

    photos = getattr(update.message, "photo", None) or []
    if not photos:
        await update.message.reply_text("لطفاً تصویر را به‌صورت Photo ارسال کنید.")
        return retry_state

    # Telegram supplies several resolutions; download the largest available variant.
    photo = max(
        photos,
        key=lambda item: (
            int(getattr(item, "width", 0) or 0) * int(getattr(item, "height", 0) or 0),
            int(getattr(item, "file_size", 0) or 0),
        ),
    )
    photo_file_id = getattr(photo, "file_id", None)
    file_size = getattr(photo, "file_size", None)
    if not photo_file_id:
        await update.message.reply_text("شناسه‌ی تصویر از تلگرام دریافت نشد. لطفاً تصویر را دوباره ارسال کنید.")
        return retry_state
    if file_size is not None and file_size > _MAX_TELEGRAM_PHOTO_BYTES:
        await update.message.reply_text(
            f"حجم تصویر بیشتر از سقف {_MAX_TELEGRAM_PHOTO_BYTES // (1024 * 1024)} مگابایت است. "
            "تصویر کوچک‌تری ارسال کنید."
        )
        return retry_state

    # Download and validate the actual image before showing a saveable preview.
    # Storing bytes in SQLite keeps the image independent from this bot's token.
    try:
        telegram_file = await context.bot.get_file(photo_file_id)
        photo_data = bytes(await telegram_file.download_as_bytearray())
    except Exception as download_error:
        logger.warning(
            "equipment photo download failed device=%s error_type=%s",
            edit_state["device"], type(download_error).__name__,
        )
        await update.message.reply_text(
            "دریافت فایل تصویر از تلگرام موفق نبود. لطفاً دوباره ارسال کنید."
        )
        return retry_state

    if not photo_data or len(photo_data) > _MAX_TELEGRAM_PHOTO_BYTES:
        await update.message.reply_text("فایل تصویر خالی یا بزرگ‌تر از ۱۰ مگابایت است.")
        return retry_state
    if not (
        photo_data.startswith(b"\xff\xd8\xff")
        or photo_data.startswith(b"\x89PNG\r\n\x1a\n")
    ):
        await update.message.reply_text("فرمت تصویر پشتیبانی نمی‌شود؛ لطفاً تصویر JPEG یا PNG ارسال کنید.")
        return retry_state

    try:
        # The exact normalized bytes shown here are the bytes later stored in SQLite.
        photo_data = await asyncio.to_thread(normalize_equipment_photo, photo_data)
    except ValueError as image_error:
        logger.info(
            "equipment photo rejected device=%s reason=%s",
            edit_state["device"], str(image_error),
        )
        await update.message.reply_text(
            "تصویر معتبر یا ایمن نیست، یا از محدودیت ابعاد/حجم عبور کرده است. "
            "لطفاً یک تصویر JPEG یا PNG استاندارد ارسال کنید."
        )
        return retry_state

    device = edit_state["device"]
    preview_result = await call_telegram_once(
        lambda: context.bot.send_photo(
            chat_id=update.effective_chat.id,
            photo=photo_data,
            filename=equipment_photo_filename(photo_data),
            caption=f"پیش‌نمایش تصویر معرفی «{device}» — متن فعلی تغییر نمی‌کند.",
            reply_markup=_photo_confirmation_markup(),
        ),
        label=f"equipment_photo_preview:{device}",
    )
    if preview_result.status is not DeliveryStatus.SENT:
        logger.warning(
            "equipment photo preview failed device=%s status=%s error_type=%s",
            device, preview_result.status.value, preview_result.error_type,
        )
        await update.message.reply_text(
            "پیش‌نمایش تصویر از تلگرام تأیید نشد. لطفاً کمی بعد تصویر را دوباره ارسال کنید."
        )
        return retry_state

    # Retire the previous preview so an old confirmation cannot save a stale image.
    old_preview_id = edit_state.get("preview_message_id")
    new_preview_id = getattr(preview_result.value, "message_id", None)
    if old_preview_id and old_preview_id != new_preview_id:
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=edit_state["chat_id"],
                message_id=old_preview_id,
                reply_markup=None,
            )
        except Exception as cleanup_error:
            logger.debug(
                "old photo preview cleanup skipped device=%s error_type=%s",
                device, type(cleanup_error).__name__,
            )

    edit_state["preview_message_id"] = new_preview_id
    edit_state["pending_photo_data"] = photo_data
    update_id = getattr(update, "update_id", None)
    if update_id is not None:
        edit_state["operation_id"] = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"equipment-photo-edit:{update_id}:{update.effective_user.id}",
        ).hex
    else:
        edit_state["operation_id"] = uuid.uuid4().hex
    return AWAITING_PHOTO_CONFIRMATION

async def _clear_photo_preview_keyboard(context: ContextTypes.DEFAULT_TYPE, edit_state: dict | None) -> None:
    """Disable obsolete confirm controls when a photo edit is cancelled or expires."""
    if not edit_state or edit_state.get("edit_mode") != "photo":
        return
    preview_id = edit_state.get("preview_message_id")
    chat_id = edit_state.get("chat_id")
    if not preview_id or not chat_id:
        return
    try:
        await context.bot.edit_message_reply_markup(
            chat_id=chat_id, message_id=preview_id, reply_markup=None,
        )
    except Exception as cleanup_error:
        logger.debug(
            "photo preview keyboard cleanup skipped error_type=%s",
            type(cleanup_error).__name__,
        )

async def remind_photo_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.text in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        edit_state = context.user_data.pop("equipment_edit", None)
        await _clear_photo_preview_keyboard(context, edit_state)
        await update.message.reply_text("ویرایش تصویر لغو شد. برای ادامه دوباره از منوی دستگاه اقدام کنید.")
        return ConversationHandler.END
    await update.message.reply_text("لطفاً تصویر را به‌صورت Photo ارسال کنید، یا /cancel بزنید.")
    return AWAITING_NEW_PHOTO

async def remind_photo_confirmation_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.text in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        edit_state = context.user_data.pop("equipment_edit", None)
        await _clear_photo_preview_keyboard(context, edit_state)
        await update.message.reply_text("ویرایش تصویر لغو شد. برای ادامه دوباره از منوی دستگاه اقدام کنید.")
        return ConversationHandler.END
    await update.message.reply_text(
        "تصویر پیش‌نمایش شده است. برای ذخیره، ✅ تایید یا برای انصراف، ❌ لغو را بزنید؛ "
        "برای جایگزینی پیش‌نمایش، تصویر دیگری ارسال کنید."
    )
    return AWAITING_PHOTO_CONFIRMATION

async def confirm_photo_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Persist the photo reference and its audit outbox entry exactly once."""
    query = update.callback_query
    user = update.effective_user
    edit_state = context.user_data.get("equipment_edit")
    if not user or not is_admin(user.id):
        await query.answer("شما اجازه‌ی دسترسی به این بخش را ندارید.", show_alert=True)
        return ConversationHandler.END
    if not edit_state or not edit_state.get("pending_photo_data"):
        await query.answer("این پیش‌نمایش دیگر معتبر نیست؛ از منوی دستگاه دوباره شروع کنید.", show_alert=True)
        return ConversationHandler.END
    expected_preview_id = edit_state.get("preview_message_id")
    if (
        not query.message
        or query.message.chat_id != edit_state.get("chat_id")
        or (expected_preview_id and query.message.message_id != expected_preview_id)
    ):
        await query.answer("این پیش‌نمایش قدیمی است؛ آخرین تصویر را از پیام جدید تایید کنید.", show_alert=True)
        return AWAITING_PHOTO_CONFIRMATION

    await query.answer()
    device = edit_state["device"]
    line = edit_state["line"]
    photo_data = edit_state["pending_photo_data"]
    operation_id = edit_state.setdefault("operation_id", uuid.uuid4().hex)

    try:
        await equipment_repository.update_definition_photo(
            device,
            photo_data,
            operation_id=operation_id,
            admin_id=user.id,
            expected_photo_sha256=edit_state.get("expected_photo_sha256"),
            check_expected_photo=edit_state.get("check_expected_photo", False),
        )
        audit_result = await flush_pending_admin_audits()
        current_definition = await equipment_repository.get_action_text(device, "definition") or ""
    except equipment_repository.ConcurrentEquipmentEditError:
        context.user_data.pop("equipment_edit", None)
        logger.info("stale equipment photo edit rejected device=%s", device)
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="تصویر دستگاه از زمان شروع ویرایش توسط ادمین دیگری تغییر کرده است؛ تصویر قدیمی ذخیره نشد. صفحهٔ دستگاه را دوباره باز کنید و در صورت نیاز مجدداً تصویر را جایگزین کنید.",
            )
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception as notice_error:
            logger.warning(
                "stale equipment photo edit notice failed type=%s",
                type(notice_error).__name__,
            )
        return ConversationHandler.END
    except Exception:
        logger.exception(
            "equipment photo edit could not be committed device=%s operation_id=%s",
            device, operation_id,
        )
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="❌ ذخیره تصویر تأیید نشد. پیش‌نمایش نگه داشته شده؛ دوباره دکمه تایید را بزنید.",
            )
        except Exception as notice_error:
            logger.warning("equipment photo edit failure notice failed type=%s", type(notice_error).__name__)
        return AWAITING_PHOTO_CONFIRMATION

    context.user_data.pop("equipment_edit", None)
    prepared = prepare_equipment_text(current_definition)
    detail_markup = equipment_callbacks.with_admin_edit_button(
        menu_builder.get_device_detail_markup(device, line, hide_definition_row=True),
        device, "definition", user.id,
    )

    caption_too_long = utf16_len(prepared.legacy) > _DEFINITION_CAPTION_MAX_LENGTH
    preview_caption = (
        "✅ تصویر معرفی ذخیره شد؛ متن معرفی به‌دلیل طول زیاد جداگانه نمایش داده می‌شود."
        if caption_too_long
        else (prepared.legacy or f"تصویر معرفی {device}")
    )
    refreshed = False
    try:
        await query.edit_message_caption(
            caption=preview_caption,
            parse_mode=ParseMode.MARKDOWN if prepared.legacy and not caption_too_long else None,
            reply_markup=detail_markup,
        )
        refreshed = True
    except Exception as refresh_error:
        logger.warning(
            "equipment photo preview refresh failed device=%s error_type=%s",
            device, type(refresh_error).__name__,
        )
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="✅ تصویر ذخیره شد. برای مشاهده نسخه جدید، بخش معرفی دستگاه را دوباره باز کنید.",
            )
        except Exception as notice_error:
            logger.warning("equipment photo saved notice failed type=%s", type(notice_error).__name__)

    # Delete the old content only after the saved image preview is now the live device page.
    original_message_id = edit_state.get("message_id")
    if refreshed and original_message_id and original_message_id != query.message.message_id:
        try:
            await context.bot.delete_message(
                chat_id=edit_state["chat_id"],
                message_id=original_message_id,
            )
        except Exception as cleanup_error:
            logger.debug(
                "old equipment definition message cleanup skipped device=%s error_type=%s",
                device, type(cleanup_error).__name__,
            )

    # Long introductions are displayed as a separate text message because Telegram
    # photo captions have a shorter limit than normal messages.
    if caption_too_long and prepared.source.strip():
        text_result = await equipment_callbacks._send_new_text_message(
            context, query.message.chat_id, current_definition, None,
            device, "definition", use_rich=False,
        )
        if text_result.status is not DeliveryStatus.SENT:
            logger.warning(
                "equipment definition text after photo update failed device=%s status=%s",
                device, text_result.status.value,
            )

    if audit_result["pending"]:
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="ثبت گزارش ادمین در صف بازیابی باقی ماند و بعداً دوباره تلاش می‌شود.",
            )
        except Exception as notice_error:
            logger.warning("equipment photo audit notice failed type=%s", type(notice_error).__name__)

    return ConversationHandler.END

async def cancel_photo_edit_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    edit_state = context.user_data.get("equipment_edit")
    expected_preview_id = edit_state.get("preview_message_id") if edit_state else None
    if (
        edit_state
        and (
            not query.message
            or query.message.chat_id != edit_state.get("chat_id")
            or (expected_preview_id and query.message.message_id != expected_preview_id)
        )
    ):
        await query.answer("این پیش‌نمایش قدیمی است؛ وضعیت فعلی تغییر نکرد.", show_alert=True)
        return AWAITING_PHOTO_CONFIRMATION

    await query.answer()
    context.user_data.pop("equipment_edit", None)
    try:
        await query.edit_message_caption(caption="ویرایش تصویر لغو شد.", reply_markup=None)
    except Exception as exc:
        logger.debug("photo edit preview cleanup skipped type=%s", type(exc).__name__)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
    return ConversationHandler.END
