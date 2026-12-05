# src/bme_bot/handlers/stt.py
# هندلر ابزار «تبدیل ویس به متن». ساختار عیناً از handlers/ocr.py کپی شده.
#
# مدت ویس از متادیتای پیام پیش از دانلود محدود می‌شود؛ سهمیه‌ی ثانیه‌ای
# در زمان شروع پردازش با رزرو اتمیک (usage_reservations) نهایی می‌شود.
# ادمین‌ها کامل از این محدودیت معافند (utils.admin.is_admin).

import asyncio
import logging

from telegram import Update
from telegram.ext import ContextTypes

from ..db import feature_usage_repository, stt_usage_repository
from ..services import stt_service
from ..utils import admin as admin_utils
from ..utils import error_reporting, messages, persian_text, text_chunking
from ..utils.typing_indicator import send_typing
from ..utils.operation_lifecycle import cleanup_cancelled_operation
from ..utils.operation_manager import dispatch_user_operation

logger = logging.getLogger(__name__)

# زیر سقف ۲۵MB فایل Groq (تنگ‌ترین محدودیت میان تایرهای زنجیره)، با حاشیه.
_MAX_AUDIO_BYTES = 20 * 1024 * 1024
_MAX_AUDIO_DURATION_SECONDS = 20 * 60

_PROCESSING_MESSAGE = "⏳ در حال تبدیل ویس به متن... (ممکن است چند ثانیه طول بکشد)"
_NO_TEXT_FOUND_MESSAGE = "متنی در این ویس پیدا نشد. لطفاً یک ویس واضح‌تر امتحان کنید."
_PROVIDER_ERROR_MESSAGE = "مشکلی در سرویس تبدیل ویس به متن پیش آمد. لطفاً کمی بعد دوباره امتحان کنید."
_GENERIC_ERROR_MESSAGE = "متاسفانه در پردازش ویس مشکلی پیش آمد. لطفاً دوباره امتحان کنید."
_PROMPT_FOR_VOICE_MESSAGE = (
    "لطفاً پیام صوتی‌ای که می‌خواهید به متن تبدیل شود را ارسال کنید 🎙\n"
    "برای لغو، /cancel را بفرستید."
)


async def handle_stt_tool_selected(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["awaiting_stt_voice"] = True
    await update.message.reply_text(_PROMPT_FOR_VOICE_MESSAGE)


def _declared_file_exceeds_limit(file_obj, max_bytes: int) -> bool:
    """Reject from Telegram metadata before downloading the file into memory."""
    size = getattr(file_obj, "file_size", None)
    return isinstance(size, int) and size > max_bytes


async def handle_voice_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Consume the one-shot prompt, then run transcription in a managed task."""
    if not context.user_data.get("awaiting_stt_voice"):
        return
    context.user_data.pop("awaiting_stt_voice", None)
    await dispatch_user_operation(
        context, update, "stt",
        _process_voice_message(update, context),
    )


async def _process_voice_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if not await stt_service.is_configured():
        await update.message.reply_text(messages.STT_UNAVAILABLE)
        # قبلاً هیچ گزارشی به ادمین نمی‌رفت این‌جا — همون الگوی
        # ai_assistant._require_ai_key_configured/ocr.py.
        await error_reporting.report_service_issue(
            context, "هیچ STT provider ای پیکربندی نشده است.",
            context_label="stt", failure_feature="stt", user_id=user_id,
        )
        return

    voice = update.message.voice
    # Telegram exposes whole-second duration; charge a minimum second for
    # unusually short clips instead of rejecting a valid zero-rounded value.
    duration_seconds = max(1, int(voice.duration or 0))
    if duration_seconds > _MAX_AUDIO_DURATION_SECONDS:
        await update.message.reply_text(
            "مدت هر فایل صوتی حداکثر ۲۰ دقیقه است. لطفاً فایل کوتاه‌تری ارسال کنید."
        )
        return
    is_admin_user = admin_utils.is_admin(user_id)

    if not is_admin_user:
        can_process, limit_message = await stt_usage_repository.check_stt_limit(
            user_id, duration_seconds,
        )
        if not can_process:
            await update.message.reply_text(f"⚠️ {limit_message}")
            return

    if _declared_file_exceeds_limit(voice, _MAX_AUDIO_BYTES):
        await update.message.reply_text(
            "حجم این ویس بیش‌ازحد بزرگ است. لطفاً یک پیام صوتی کوتاه‌تر ارسال کنید."
        )
        return

    telegram_file = await context.bot.get_file(voice.file_id)
    if _declared_file_exceeds_limit(telegram_file, _MAX_AUDIO_BYTES):
        await update.message.reply_text(
            "حجم این ویس بیش‌ازحد بزرگ است. لطفاً یک پیام صوتی کوتاه‌تر ارسال کنید."
        )
        return
    audio_bytes = bytes(await telegram_file.download_as_bytearray())

    if len(audio_bytes) > _MAX_AUDIO_BYTES:
        await update.message.reply_text(
            "حجم این ویس بیش‌ازحد بزرگ است. لطفاً یک پیام صوتی کوتاه‌تر ارسال کنید."
        )
        return

    reservation_id = None
    if not is_admin_user:
        can_process, limit_message, reservation_id = await stt_usage_repository.reserve_stt_usage(
            user_id, duration_seconds,
        )
        if not can_process:
            await update.message.reply_text(f"⚠️ {limit_message}")
            return
    processing_message = None
    try:
        processing_message = await update.message.reply_text(_PROCESSING_MESSAGE)
        await send_typing(context.bot, update.effective_chat.id)
    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="stt",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=False,
            release_reservation=stt_usage_repository.release_stt_reservation,
            complete_reservation=stt_usage_repository.complete_stt_reservation,
        )
        raise
    except Exception:
        if reservation_id:
            await stt_usage_repository.release_stt_reservation(reservation_id)
        raise

    try:
        result = await stt_service.transcribe(audio_bytes)
    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="stt",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=True,
            release_reservation=stt_usage_repository.release_stt_reservation,
            complete_reservation=stt_usage_repository.complete_stt_reservation,
        )
        raise
    except stt_service.SttServiceUnavailable as e:
        if reservation_id:
            await stt_usage_repository.release_stt_reservation(reservation_id)
        await processing_message.edit_text(messages.STT_UNAVAILABLE)
        await error_reporting.report_service_issue(
            context, str(e), context_label="stt", failure_feature="stt", user_id=user_id,
        )
        return
    except stt_service.SttProviderError as e:
        if reservation_id:
            await stt_usage_repository.release_stt_reservation(reservation_id)
        logger.warning("STT provider chain failed for user %s", user_id)
        await processing_message.edit_text(_PROVIDER_ERROR_MESSAGE)
        alert = str(e)
        if e.__cause__:
            alert = f"{alert}\nعلت: {e.__cause__}"
        await error_reporting.report_service_issue(
            context, alert, context_label="stt", failure_feature="stt", user_id=user_id,
        )
        return
    except Exception as e:
        if reservation_id:
            await stt_usage_repository.release_stt_reservation(reservation_id)
        logger.exception("STT unexpected error for user %s", user_id)
        await processing_message.edit_text(_GENERIC_ERROR_MESSAGE)
        await error_reporting.report_error(
            context, e, context_label="stt", failure_feature="stt", user_id=user_id,
        )
        return

    try:
        if reservation_id:
            await stt_usage_repository.complete_stt_reservation(reservation_id)
        await feature_usage_repository.log_usage(user_id, "stt", detail=result.provider)
    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="stt",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=True,
            release_reservation=stt_usage_repository.release_stt_reservation,
            complete_reservation=stt_usage_repository.complete_stt_reservation,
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

