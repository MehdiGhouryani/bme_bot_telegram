# src/bme_bot/handlers/admin_broadcast.py
#
# جریان Broadcast پنل ادمین: دریافت عکس/کپشن، پیش‌نمایش، تایید و ارسال پس‌زمینه.
# ثبت ConversationHandler در همین ماژول انجام می‌شود تا کل چرخه‌ی این workflow
# از dispatcher اصلی admin.py جدا و یک‌جا نگهداری شود.

import asyncio
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import Forbidden
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

from ..db import admin_actions_repository, users_repository
from ..utils.admin import is_admin
from ..utils.button_style import SUCCESS, styled_button
from ..utils.operation_manager import cancel_managed_user_operation
from .admin_common import (
    CONVERSATION_TIMEOUT_SECONDS as _CONVERSATION_TIMEOUT_SECONDS,
    NOT_ADMIN_MESSAGE as _NOT_ADMIN_MESSAGE,
)

logger = logging.getLogger(__name__)

BROADCAST_AWAITING_PHOTO = "admin_broadcast_awaiting_photo"
BROADCAST_AWAITING_CONFIRMATION = "admin_broadcast_awaiting_confirmation"

# نرخ ارسال Broadcast: ~۲۵-۳۰ پیام/ثانیه، زیر سقف واقعی تلگرام برای جلوگیری از 429.
_BROADCAST_THROTTLE_SECONDS = 1 / 25


# ============================== Broadcast ==============================

async def start_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer(_NOT_ADMIN_MESSAGE, show_alert=True)
        return ConversationHandler.END

    await query.answer()
    await query.edit_message_text(
        "یک عکس همراه با کپشن دلخواه بفرستید — همین پیام عیناً به همه‌ی "
        "کاربران غیرمسدود فرستاده می‌شود.\nبرای لغو، /cancel را بفرستید."
    )
    return BROADCAST_AWAITING_PHOTO


async def receive_broadcast_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    photo = update.message.photo[-1]
    caption = update.message.caption or ""
    context.user_data["broadcast_photo_file_id"] = photo.file_id
    context.user_data["broadcast_caption"] = caption

    preview_caption = caption if caption else "(بدون کپشن)"
    await update.message.reply_photo(
        photo=photo.file_id,
        caption=f"پیش‌نمایش پیامی که به همه فرستاده می‌شود:\n\n{preview_caption}",
        reply_markup=InlineKeyboardMarkup([
            [styled_button("✅ ارسال به همه", SUCCESS, callback_data="admin_broadcast_confirm")],
            # لغو، رنگ نمی‌گیره: بازگشت/انصراف اکشن مخرب نیست که DANGER بخواد،
            # و "موفقیت" هم نیست که SUCCESS بخواد — خنثی می‌ماند.
            [InlineKeyboardButton("❌ لغو", callback_data="admin_broadcast_cancel")],
        ]),
    )
    return BROADCAST_AWAITING_CONFIRMATION


async def remind_photo_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("لطفاً یک عکس بفرستید (نه متن) یا /cancel را بزنید.")
    return BROADCAST_AWAITING_PHOTO


async def cancel_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await cancel_managed_user_operation(update, context)

    context.user_data.pop("broadcast_photo_file_id", None)
    context.user_data.pop("broadcast_caption", None)

    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_caption(caption="❌ لغو شد.", reply_markup=None)
    else:
        await update.effective_message.reply_text("❌ لغو شد.")
    return ConversationHandler.END


async def _broadcast_worker(context: ContextTypes.DEFAULT_TYPE, admin_id: int, photo_file_id: str, caption: str):
    """تسک پس‌زمینه‌ی ارسال واقعی — عمداً از confirm_and_send_broadcast جدا
    شده تا ادمین منتظر اتمام کل ارسال (که برای چند صد کاربر می‌تواند چند
    دقیقه طول بکشد) نماند.

    اگر users_repository.get_all_active_chat_ids() یا
    admin_actions_repository.log_action (که عمداً خطا را قورت نمی‌دهد؛ طبق
    خودِ admin_actions_repository.py) با خطای غیرمنتظره مواجه شوند، هر سه
    بخش (دریافت مقصدها، لاگ اقدام، ارسال خلاصه) مستقل محافظت شده‌اند تا
    ادمین *همیشه* یک پیام نهایی دریافت کند — نه این‌که کل تابع پیش از
    رسیدن به پیام خلاصه‌ی نهایی متوقف شود و ادمین هیچ‌وقت نفهمد Broadcast
    چه سرنوشتی پیدا کرد.
    """
    success_count = 0
    failed_count = 0
    unexpected_failure = False

    try:
        chat_ids = await users_repository.get_all_active_chat_ids()
    except Exception:
        logger.exception("دریافت لیست مقصدهای Broadcast شکست خورد (ادمین %s).", admin_id)
        chat_ids = []
        unexpected_failure = True

    for chat_id in chat_ids:
        try:
            await context.bot.send_photo(chat_id=chat_id, photo=photo_file_id, caption=caption or None)
            success_count += 1
        except Forbidden:
            # کاربر ربات را بلاک کرده — این باید per-recipient گرفته شود تا
            # یک کاربر کل Broadcast را متوقف نکند.
            failed_count += 1
        except Exception:
            logger.exception("ارسال Broadcast به %s شکست خورد.", chat_id)
            failed_count += 1
        await asyncio.sleep(_BROADCAST_THROTTLE_SECONDS)

    try:
        await admin_actions_repository.log_action(
            admin_id, "broadcast_sent",
            target=f"{success_count} موفق / {failed_count} ناموفق از {len(chat_ids)}",
        )
    except Exception:
        logger.exception("ثبت لاگ اقدام Broadcast شکست خورد (ادمین %s).", admin_id)

    summary = f"📢 ارسال همگانی تمام شد.\n✅ موفق: {success_count}\n❌ ناموفق: {failed_count}"
    if unexpected_failure:
        summary += "\n\n⚠️ در دریافت لیست کاربران خطایی رخ داد؛ ممکن است ارسال ناقص بوده باشد. جزئیات در لاگ سرور."

    try:
        await context.bot.send_message(chat_id=admin_id, text=summary)
    except Exception:
        logger.exception("ارسال خلاصه‌ی Broadcast به ادمین %s شکست خورد.", admin_id)


async def confirm_and_send_broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    admin_user = update.effective_user
    await query.answer("ارسال آغاز شد...")
    await query.edit_message_caption(caption="⏳ در حال ارسال به همه‌ی کاربران... (خلاصه‌ی نهایی جداگانه می‌آید)", reply_markup=None)

    photo_file_id = context.user_data.pop("broadcast_photo_file_id", None)
    caption = context.user_data.pop("broadcast_caption", "")

    # Let PTB own the task so Application.stop() waits for in-flight work during
    # a graceful shutdown instead of leaving a broadcast detached from the bot
    # lifecycle. The returned task is tracked by Application itself.
    context.application.create_task(
        _broadcast_worker(context, admin_user.id, photo_file_id, caption),
        name=f"broadcast-{admin_user.id}",
    )

    return ConversationHandler.END


async def handle_broadcast_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """مشابه handle_search_timeout — علاوه‌بر اطلاع‌رسانی، عکس/کپشن نیم‌کاره‌ی
    احتمالی را هم از user_data پاک می‌کند تا اگر ادمین بعداً یک Broadcast
    تازه شروع کرد، داده‌ی قدیمی باقی نماند."""
    context.user_data.pop("broadcast_photo_file_id", None)
    context.user_data.pop("broadcast_caption", None)
    if update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⏳ زمان ارسال همگانی تمام شد و لغو شد. برای شروع دوباره /admin را بزنید.",
        )


broadcast_conversation = ConversationHandler(
    entry_points=[CallbackQueryHandler(start_broadcast, pattern="^admin_menu:broadcast$")],
    states={
        BROADCAST_AWAITING_PHOTO: [
            MessageHandler(filters.PHOTO, receive_broadcast_photo),
            MessageHandler(filters.TEXT & ~filters.COMMAND, remind_photo_needed),
        ],
        BROADCAST_AWAITING_CONFIRMATION: [
            CallbackQueryHandler(confirm_and_send_broadcast, pattern="^admin_broadcast_confirm$"),
            CallbackQueryHandler(cancel_broadcast, pattern="^admin_broadcast_cancel$"),
        ],
        ConversationHandler.TIMEOUT: [TypeHandler(Update, handle_broadcast_timeout)],
    },
    fallbacks=[CommandHandler("cancel", cancel_broadcast)],
    conversation_timeout=_CONVERSATION_TIMEOUT_SECONDS,
    name="admin_broadcast",
)
