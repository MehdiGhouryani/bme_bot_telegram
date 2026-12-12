# src/bme_bot/handlers/admin_access.py
#
# افزودن ادمین جدید از پنل؛ این عملیات فقط برای ادمین اصلی مجاز است.
# فهرست و حذف ادمین‌ها در dispatcher پنل انجام می‌شود.

import logging

from telegram import Update
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

from ..db import admin_actions_repository
from ..utils import admin as admin_utils
from ..utils.admin import is_admin, is_main_admin
from ..utils.operation_manager import cancel_managed_user_operation
from .admin_common import (
    CONVERSATION_TIMEOUT_SECONDS as _CONVERSATION_TIMEOUT_SECONDS,
    NOT_ADMIN_MESSAGE as _NOT_ADMIN_MESSAGE,
)

logger = logging.getLogger(__name__)

ADMIN_ADD_AWAITING_ID = "admin_add_awaiting_id"


# ============================== مدیریت ادمین‌ها (فقط ادمین اصلی) ==============================
#
# افزودن ادمین از داخل بات، مکمل فهرست استاتیک .env — فقط ادمین اصلی
# (config.MAIN_ADMIN_CHAT_ID) دسترسی داره؛ تنها بخش پنل که این‌طوریه، بقیه‌ی
# همه‌چیز (کاربران، آمار، سلامت، Broadcast، محدودیت‌ها) برای هر ادمینی —
# چه از .env چه اضافه‌شده از همین‌جا — یکسان در دسترسه. جزئیات کامل تصمیم
# (چرا cache حافظه‌ای به‌جای async‌کردن is_admin) در utils/admin.py.

async def start_add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user = update.effective_user
    if not user or not is_main_admin(user.id):
        await query.answer(_NOT_ADMIN_MESSAGE, show_alert=True)
        return ConversationHandler.END

    await query.answer()
    await query.edit_message_text(
        "شناسه‌ی عددی (user_id) کاربری که می‌خواید ادمین بشه رو بفرستید.\n"
        "برای گرفتن شناسه‌ی عددی یه نفر، کافیه بگید یه پیام از @userinfobot "
        "براش بفرسته یا پیامش رو به یه ربات شناسه‌گیر فوروارد کنه.\n"
        "برای لغو، /cancel را بفرستید."
    )
    return ADMIN_ADD_AWAITING_ID


async def receive_new_admin_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip()
    if not text.isdigit():
        await update.message.reply_text(
            "این یه شناسه‌ی عددی معتبر نیست. لطفاً فقط عدد شناسه‌ی تلگرام رو بفرستید، "
            "یا /cancel برای لغو."
        )
        return ADMIN_ADD_AWAITING_ID

    new_admin_id = int(text)
    admin_user = update.effective_user

    if is_admin(new_admin_id):
        await update.message.reply_text("این کاربر همین الان هم ادمینه — کاری انجام نشد.")
        return ConversationHandler.END

    await admin_utils.add_dynamic_admin(new_admin_id, added_by=admin_user.id)
    await admin_actions_repository.log_action(admin_user.id, "admin_added", target=str(new_admin_id))

    try:
        await context.bot.send_message(
            chat_id=new_admin_id,
            text="🛡 شما به‌عنوان ادمین ربات اضافه شدید. برای دیدن پنل مدیریت، دستور /admin را بزنید.",
        )
    except Exception as e:
        # کاربر جدید ممکنه هیچ‌وقت با بات چت خصوصی شروع نکرده باشه —
        # تلگرام اجازه نمی‌ده بات پیام‌رسان اول باشه؛ افزودن خودش قبلاً با
        # موفقیت انجام و ذخیره شده، فقط این اطلاع‌رسانی جانبیه.
        logger.debug("notify new admin failed: %s", e)

    await update.message.reply_text(f"✅ کاربر {new_admin_id} به‌عنوان ادمین اضافه شد.")
    return ConversationHandler.END


async def remind_admin_id_needed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("لطفاً یک شناسه‌ی عددی بفرستید یا /cancel را بزنید.")
    return ADMIN_ADD_AWAITING_ID


async def cancel_add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await cancel_managed_user_operation(update, context)

    if update.callback_query:
        await update.callback_query.answer()
    await update.effective_message.reply_text("لغو شد.")
    return ConversationHandler.END


async def handle_add_admin_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⏳ زمان تمام شد و لغو شد. برای شروع دوباره /admin را بزنید.",
        )


admin_add_conversation = ConversationHandler(
    entry_points=[CallbackQueryHandler(start_add_admin, pattern="^admin_menu:admins_add$")],
    states={
        ADMIN_ADD_AWAITING_ID: [
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_new_admin_id),
            MessageHandler(~filters.COMMAND, remind_admin_id_needed),
        ],
        ConversationHandler.TIMEOUT: [TypeHandler(Update, handle_add_admin_timeout)],
    },
    fallbacks=[CommandHandler("cancel", cancel_add_admin)],
    conversation_timeout=_CONVERSATION_TIMEOUT_SECONDS,
    name="admin_add",
)
