# src/bme_bot/handlers/global_gate.py
#
# دروازه‌ی سراسری. membership_required فقط دور button_click/callback_handler
# است — CommandHandler("ask"...)، CommandHandler("ai"...)، CommandHandler("start"...)،
# و MessageHandler عکس OCR هرکدام مستقل ثبت شده‌اند و از آن عبور نمی‌کنند.
# یعنی اگر «بن» را فقط داخل membership_required بگذاریم، کاربر بن‌شده همچنان
# می‌تواند از این ۴ مسیر استفاده کند — بن ناقص می‌شود.
#
# رفع طبق الگوی رسمی مستندشده‌ی خودِ python-telegram-bot (ویکی «Frequently
# requested design patterns»): یک TypeHandler که در پایین‌ترین گروه ثبت
# می‌شود (باید *قبل* از همه‌ی گروه‌های دیگر اجرا شود؛ در app.py با
# app.add_handler(TypeHandler(Update, ...), group=-1) ثبت می‌شود) و با
# raise کردن ApplicationHandlerStop، از رسیدن آپدیت به *هر* handler دیگری
# (صرف‌نظر از گروه) جلوگیری می‌کند. همین مکانیزم برای ردیابی last_seen_at هم
# استفاده می‌شود — چون این تنها نقطه‌ای است که تضمین می‌کند برای *هر* تعامل
# (نه فقط آن‌هایی که از button_click/callback_handler رد می‌شوند) اجرا می‌شود.

import logging

from telegram import Update
from telegram.ext import ApplicationHandlerStop, ContextTypes

from ..db import users_repository

logger = logging.getLogger(__name__)

_BANNED_MESSAGE = "⛔ شما توسط ادمین مسدود شده‌اید و امکان استفاده از ربات را ندارید."
_ACCESS_CHECK_UNAVAILABLE = (
    "فعلاً امکان بررسی دسترسی شما وجود ندارد. لطفاً چند لحظه بعد دوباره تلاش کنید."
)


async def enforce_ban_and_track_activity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """باید در پایین‌ترین گروه (group=-1 یا کمتر) ثبت شود تا پیش از همه‌ی
    handler های دیگر اجرا شود."""
    user = update.effective_user
    if not user:
        return

    try:
        is_banned = await users_repository.is_banned(user.id)
    except Exception as exc:
        # Authorization state must be known before any command or callback is
        # allowed through. Application error handlers alone are not a safe
        # gate: PTB may continue processing other handler groups afterwards.
        logger.exception(
            "ban status lookup failed; stopping update user=%s error_type=%s",
            user.id,
            type(exc).__name__,
        )
        try:
            if update.callback_query:
                await update.callback_query.answer(
                    _ACCESS_CHECK_UNAVAILABLE, show_alert=True,
                )
            elif update.effective_chat:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=_ACCESS_CHECK_UNAVAILABLE,
                )
        except Exception:
            logger.warning(
                "access-check failure notice failed user=%s",
                user.id,
            )
        raise ApplicationHandlerStop from exc

    if is_banned:
        try:
            if update.callback_query:
                await update.callback_query.answer(_BANNED_MESSAGE, show_alert=True)
            elif update.effective_chat:
                await context.bot.send_message(chat_id=update.effective_chat.id, text=_BANNED_MESSAGE)
        except Exception:
            logger.exception("ارسال پیام «مسدود شده‌اید» به کاربر %s شکست خورد.", user.id)

        # پیام روشن، نه سکوت. صرف‌نظر از موفقیت ارسال پیام بالا، پردازش
        # آپدیت باید همیشه همین‌جا متوقف شود.
        raise ApplicationHandlerStop

    # Activity tracking is telemetry, not an authorization decision. Once
    # the ban check succeeded, a transient write failure must not block the
    # user's actual command or menu interaction.
    try:
        await users_repository.touch_last_seen(user.id)
    except Exception as exc:
        logger.warning(
            "last_seen tracking failed for user=%s error_type=%s",
            user.id,
            type(exc).__name__,
        )
