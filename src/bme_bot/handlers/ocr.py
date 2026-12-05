# src/bme_bot/handlers/ocr.py
# هندلر ابزار «تبدیل عکس به متن».

import asyncio
import logging
import re

from telegram import ReplyParameters, Update
from telegram.ext import ContextTypes

from ..db import feature_usage_repository, ocr_usage_repository
from ..keyboards import reply_keyboards
from ..services import ocr_service
from ..utils import admin as admin_utils
from ..utils import ephemeral, error_reporting, messages, persian_text, text_chunking
from ..utils.typing_indicator import send_typing
from ..utils.operation_lifecycle import cleanup_cancelled_operation
from ..utils.operation_manager import dispatch_user_operation
from .menus import make_submenu_handler

logger = logging.getLogger(__name__)

_MAX_IMAGE_BYTES = 15 * 1024 * 1024

# کپشن‌های /ocr یا /ocr@نام_بات (case-insensitive)؛ هرچی بعدش بیاد اهمیتی
# نداره، فقط خودِ کامند به‌عنوان اولین توکن کپشن باید باشه.
GROUP_OCR_CAPTION_REGEX = re.compile(r"(?i)^/ocr(@\w+)?\b")

_PROCESSING_MESSAGE = "⏳ در حال خواندن متن از عکس... (ممکن است چند ثانیه طول بکشد)"
# برخلاف نسخه‌ی خصوصی، این‌جا باید صریح بگیم نتیجه فقط برای خودِ فرستنده
# دیده می‌شه — چون Ephemeral Messages یه رفتار غیرعادی و تازه‌ست (رجوع به
# utils/ephemeral.py) و بدونش کاربر ممکنه فکر کنه چیزی اشتباه پیش رفته
# وقتی هیچی توی گروه (برای بقیه) ظاهر نمی‌شه.
_GROUP_PROCESSING_MESSAGE = (
    "⏳ در حال خواندن متن از عکس... (ممکن است چند ثانیه طول بکشد)\n"
    "نتیجه فقط برای شما ارسال می‌شه، نه کل گروه."
)
_NO_TEXT_FOUND_MESSAGE = "متنی در این عکس پیدا نشد. لطفاً یک عکس واضح‌تر امتحان کنید."
_PROVIDER_ERROR_MESSAGE = "مشکلی در سرویس تبدیل عکس به متن پیش آمد. لطفاً کمی بعد دوباره امتحان کنید."
_GENERIC_ERROR_MESSAGE = "متاسفانه در پردازش عکس مشکلی پیش آمد. لطفاً دوباره امتحان کنید."
_PROMPT_FOR_PHOTO_MESSAGE = (
    "لطفاً عکس یا اسکرین‌شاتِ متنِ فارسی‌ای که می‌خواهید تبدیل شود را ارسال کنید 📸\n"
    "برای لغو، /cancel را بفرستید."
)

handle_tools_menu = make_submenu_handler(
    reply_keyboards.tools_menu_keyboard,
    "یکی از ابزارهای زیر را انتخاب کنید:",
)


async def handle_ocr_tool_selected(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["awaiting_ocr_image"] = True
    await update.message.reply_text(_PROMPT_FOR_PHOTO_MESSAGE)


def _declared_file_exceeds_limit(file_obj, max_bytes: int) -> bool:
    """Reject from Telegram metadata before downloading the file into memory."""
    size = getattr(file_obj, "file_size", None)
    return isinstance(size, int) and size > max_bytes


async def handle_photo_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Consume the one-shot prompt, then run OCR outside the update dispatcher."""
    if not context.user_data.get("awaiting_ocr_image"):
        return
    context.user_data.pop("awaiting_ocr_image", None)
    await dispatch_user_operation(
        context, update, "ocr",
        _process_photo_message(update, context),
    )


async def _process_photo_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await ocr_service.is_configured():
        await update.message.reply_text(messages.OCR_UNAVAILABLE)
        # قبلاً هیچ گزارشی به ادمین نمی‌رفت این‌جا — دقیقاً همون الگوی
        # ai_assistant._require_ai_key_configured (رجوع به کامنت اونجا):
        # شاخه‌ی except ocr_service.OcrServiceUnavailable پایین‌تر تنها
        # جای این کار بود ولی چون این چک همیشه زودتر برمی‌گرده، هیچ‌وقت
        # بهش نمی‌رسید.
        await error_reporting.report_service_issue(
            context, "هیچ OCR provider ای پیکربندی نشده است.",
            context_label="ocr", failure_feature="ocr", user_id=user_id,
        )
        return

    is_admin_user = admin_utils.is_admin(user_id)
    if not is_admin_user:
        can_process, limit_message = await ocr_usage_repository.check_ocr_limit(user_id)
        if not can_process:
            await update.message.reply_text(f"⚠️ {limit_message}")
            return

    photo = update.message.photo[-1]
    if _declared_file_exceeds_limit(photo, _MAX_IMAGE_BYTES):
        await update.message.reply_text(
            "حجم این عکس بیش‌ازحد بزرگ است. لطفاً یک عکس کوچک‌تر ارسال کنید."
        )
        return

    telegram_file = await context.bot.get_file(photo.file_id)
    if _declared_file_exceeds_limit(telegram_file, _MAX_IMAGE_BYTES):
        await update.message.reply_text(
            "حجم این عکس بیش‌ازحد بزرگ است. لطفاً یک عکس کوچک‌تر ارسال کنید."
        )
        return
    image_bytes = bytes(await telegram_file.download_as_bytearray())

    if len(image_bytes) > _MAX_IMAGE_BYTES:
        await update.message.reply_text(
            "حجم این عکس بیش‌ازحد بزرگ است. لطفاً یک عکس کوچک‌تر ارسال کنید."
        )
        return

    reservation_id = None
    if not is_admin_user:
        can_process, limit_message, reservation_id = await ocr_usage_repository.reserve_ocr_usage(user_id)
        if not can_process:
            await update.message.reply_text(f"⚠️ {limit_message}")
            return
    processing_message = None
    try:
        processing_message = await update.message.reply_text(_PROCESSING_MESSAGE)
        await send_typing(context.bot, update.effective_chat.id)
    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="ocr",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=False,
            release_reservation=ocr_usage_repository.release_ocr_reservation,
            complete_reservation=ocr_usage_repository.complete_ocr_reservation,
        )
        raise
    except Exception:
        if reservation_id:
            await ocr_usage_repository.release_ocr_reservation(reservation_id)
        raise

    try:
        result = await ocr_service.extract_text(image_bytes)
    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="ocr",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=True,
            release_reservation=ocr_usage_repository.release_ocr_reservation,
            complete_reservation=ocr_usage_repository.complete_ocr_reservation,
        )
        raise
    except ocr_service.OcrServiceUnavailable as e:
        if reservation_id:
            await ocr_usage_repository.release_ocr_reservation(reservation_id)
        await processing_message.edit_text(messages.OCR_UNAVAILABLE)
        await error_reporting.report_service_issue(
            context, str(e), context_label="ocr", failure_feature="ocr", user_id=user_id,
        )
        return
    except ocr_service.OcrProviderError as e:
        if reservation_id:
            await ocr_usage_repository.release_ocr_reservation(reservation_id)
        logger.warning("OCR provider chain failed for user %s", user_id)
        await processing_message.edit_text(_PROVIDER_ERROR_MESSAGE)
        alert = str(e)
        if e.__cause__:
            alert = f"{alert}\nعلت: {e.__cause__}"
        await error_reporting.report_service_issue(
            context, alert, context_label="ocr", failure_feature="ocr", user_id=user_id,
        )
        return
    except Exception as e:
        if reservation_id:
            await ocr_usage_repository.release_ocr_reservation(reservation_id)
        logger.exception("OCR unexpected error for user %s", user_id)
        await processing_message.edit_text(_GENERIC_ERROR_MESSAGE)
        await error_reporting.report_error(
            context, e, context_label="ocr", failure_feature="ocr", user_id=user_id,
        )
        return

    try:
        if reservation_id:
            await ocr_usage_repository.complete_ocr_reservation(reservation_id)
        await feature_usage_repository.log_usage(user_id, "ocr", detail=result.provider)
    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="ocr",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=True,
            release_reservation=ocr_usage_repository.release_ocr_reservation,
            complete_reservation=ocr_usage_repository.complete_ocr_reservation,
        )
        raise

    if not result.text:
        await processing_message.edit_text(_NO_TEXT_FOUND_MESSAGE)
        return

    cleaned = persian_text.normalize(result.text)
    if not cleaned:
        await processing_message.edit_text(_NO_TEXT_FOUND_MESSAGE)
        return

    chunks = text_chunking.split_into_chunks(cleaned)
    await processing_message.edit_text(chunks[0])
    for chunk in chunks[1:]:
        await update.message.reply_text(chunk)


async def handle_group_ocr_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Schedule group OCR without holding the sequential update dispatcher."""
    await dispatch_user_operation(
        context, update, "ocr",
        _process_group_ocr_request(update, context),
    )


async def _process_group_ocr_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """نسخه‌ی گروهیِ همون OCR — با کپشن /ocr روی یه عکس در گروه فعال
    می‌شه (رجوع به GROUP_OCR_CAPTION_REGEX و ثبت آن در app.py، محدود به
    همون گروه مشخص‌شده در config.GROUP_CHAT_ID، نه هر گروهی که بات توش
    عضو باشه). نتیجه فقط برای همون کاربر (نه کل گروه) با Ephemeral
    Messages نمایش داده می‌شه — رجوع به utils/ephemeral.py برای جزئیات و
    محدودیت‌های شناخته‌شده‌ی این قابلیت تازه.

    هیچ منطق OCR جدیدی این‌جا تکرار نشده — همون ocr_service.extract_text
    و همون سقف روزانه‌ی per-user (چون ocr_usage_repository با user_id کار
    می‌کنه، نه chat_id، این سقف بین نسخه‌ی خصوصی و گروهی به‌طور کامل
    مشترکه؛ کاربری که سهمیه‌ی امروزش رو در چت خصوصی مصرف کرده، همون‌جا هم
    توی گروه به سقف می‌خوره) — فقط مسیر دریافت عکس/ارسال جواب فرق داره.
    """
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    # bot.send_message یه پارامتر typed واقعی می‌خواد (ReplyParameters)، نه
    # یه دیکشنری خام — برخلاف utils/rich_message.py که چون از do_api_request
    # خام استفاده می‌کنه، دیکشنری ساده کافیه.
    reply_params = {"reply_parameters": ReplyParameters(message_id=update.message.message_id)}

    async def reply(text: str):
        await ephemeral.send_or_fallback(
            context.bot.send_message, chat_id=chat_id, user_id=user_id, text=text, **reply_params,
        )

    if not await ocr_service.is_configured():
        await reply(messages.OCR_UNAVAILABLE)
        await error_reporting.report_service_issue(
            context, "هیچ OCR provider ای پیکربندی نشده است.",
            context_label="ocr", failure_feature="ocr", user_id=user_id,
        )
        return

    is_admin_user = admin_utils.is_admin(user_id)
    if not is_admin_user:
        can_process, limit_message = await ocr_usage_repository.check_ocr_limit(user_id)
        if not can_process:
            await reply(f"⚠️ {limit_message}")
            return

    photo = update.message.photo[-1]
    if _declared_file_exceeds_limit(photo, _MAX_IMAGE_BYTES):
        await reply("حجم این عکس بیش‌ازحد بزرگ است. لطفاً یک عکس کوچک‌تر ارسال کنید.")
        return

    telegram_file = await context.bot.get_file(photo.file_id)
    if _declared_file_exceeds_limit(telegram_file, _MAX_IMAGE_BYTES):
        await reply("حجم این عکس بیش‌ازحد بزرگ است. لطفاً یک عکس کوچک‌تر ارسال کنید.")
        return
    image_bytes = bytes(await telegram_file.download_as_bytearray())

    if len(image_bytes) > _MAX_IMAGE_BYTES:
        await reply("حجم این عکس بیش‌ازحد بزرگ است. لطفاً یک عکس کوچک‌تر ارسال کنید.")
        return

    reservation_id = None
    if not is_admin_user:
        can_process, limit_message, reservation_id = await ocr_usage_repository.reserve_ocr_usage(user_id)
        if not can_process:
            await reply(f"⚠️ {limit_message}")
            return
    # برخلاف نسخه‌ی خصوصی، پیام «در حال پردازش» این‌جا عمداً *معمولی*
    # (نه ephemeral) است — چون فقط چند ثانیه دیده می‌شه و بلافاصله حذف
    # می‌شه، نیازی به زیرساخت edit/delete مخصوص ephemeral (که این پروژه
    # هنوز پیاده نکرده، رجوع به utils/ephemeral.py) نیست.
    processing_message = None
    try:
        processing_message = await update.message.reply_text(_GROUP_PROCESSING_MESSAGE)
        await send_typing(context.bot, chat_id)
    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="ocr_group",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=False,
            release_reservation=ocr_usage_repository.release_ocr_reservation,
            complete_reservation=ocr_usage_repository.complete_ocr_reservation,
        )
        raise
    except Exception:
        if reservation_id:
            await ocr_usage_repository.release_ocr_reservation(reservation_id)
        raise

    async def finish(text: str):
        await context.bot.delete_message(chat_id=chat_id, message_id=processing_message.message_id)
        await reply(text)

    try:
        result = await ocr_service.extract_text(image_bytes)
    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="ocr_group",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=True,
            release_reservation=ocr_usage_repository.release_ocr_reservation,
            complete_reservation=ocr_usage_repository.complete_ocr_reservation,
        )
        raise
    except ocr_service.OcrServiceUnavailable as e:
        if reservation_id:
            await ocr_usage_repository.release_ocr_reservation(reservation_id)
        await finish(messages.OCR_UNAVAILABLE)
        await error_reporting.report_service_issue(
            context, str(e), context_label="ocr", failure_feature="ocr", user_id=user_id,
        )
        return
    except ocr_service.OcrProviderError as e:
        if reservation_id:
            await ocr_usage_repository.release_ocr_reservation(reservation_id)
        logger.warning("OCR provider chain failed for user %s (group)", user_id)
        await finish(_PROVIDER_ERROR_MESSAGE)
        alert = str(e)
        if e.__cause__:
            alert = f"{alert}\nعلت: {e.__cause__}"
        await error_reporting.report_service_issue(
            context, alert, context_label="ocr", failure_feature="ocr", user_id=user_id,
        )
        return
    except Exception as e:
        if reservation_id:
            await ocr_usage_repository.release_ocr_reservation(reservation_id)
        logger.exception("OCR unexpected error for user %s (group)", user_id)
        await finish(_GENERIC_ERROR_MESSAGE)
        await error_reporting.report_error(
            context, e, context_label="ocr", failure_feature="ocr", user_id=user_id,
        )
        return

    try:
        if reservation_id:
            await ocr_usage_repository.complete_ocr_reservation(reservation_id)
        await feature_usage_repository.log_usage(user_id, "ocr_group", detail=result.provider)
    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="ocr_group",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=True,
            release_reservation=ocr_usage_repository.release_ocr_reservation,
            complete_reservation=ocr_usage_repository.complete_ocr_reservation,
        )
        raise
    # نام جداگانه‌ی «ocr_group» (نه «ocr») عمداً است — فقط برای آمار
    # «پربازدیدترین بخش‌ها» تا ادمین بتونه سهم گروه رو از چت خصوصی جدا
    # ببینه؛ سقف روزانه (بالاتر) کاملاً مستقل از این نام و مشترکه. مثل
    # «quiz_random»، این نام عمداً به _FEATURE_DISPLAY_NAMES در admin.py
    # اضافه نشده چون اون دیکشنری هم‌زمان پایه‌ی خلاصه‌ی سقف روزانه‌ی
    # per-user است و «ocr_group» سقف جداگانه‌ای نداره.

    if not result.text:
        await finish(_NO_TEXT_FOUND_MESSAGE)
        return

    cleaned = persian_text.normalize(result.text)
    if not cleaned:
        await finish(_NO_TEXT_FOUND_MESSAGE)
        return

    chunks = text_chunking.split_into_chunks(cleaned)
    await context.bot.delete_message(chat_id=chat_id, message_id=processing_message.message_id)
    for chunk in chunks:
        await reply(chunk)