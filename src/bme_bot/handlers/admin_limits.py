# src/bme_bot/handlers/admin_limits.py
#
# نمایش و ویرایش محدودیت‌های مصرف روزانه در پنل ادمین.
# واحد STT برای ورودی انسانی دقیقه است و هنگام ذخیره به ثانیه تبدیل می‌شود.

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

from ..db import admin_actions_repository, feature_limits_repository
from ..utils.admin import is_admin
from ..utils.operation_manager import cancel_managed_user_operation
from .admin_common import (
    CONVERSATION_TIMEOUT_SECONDS as _CONVERSATION_TIMEOUT_SECONDS,
    NOT_ADMIN_MESSAGE as _NOT_ADMIN_MESSAGE,
)
from .admin_health import _FEATURE_DISPLAY_NAMES

logger = logging.getLogger(__name__)

LIMITS_AWAITING_VALUE = "admin_limits_awaiting_value"


def _format_limits_message(limits: list) -> str:
    lines = ["🎚 محدودیت‌های فعلی:\n"]
    for item in limits:
        name = _FEATURE_DISPLAY_NAMES.get(item["feature_name"], item["feature_name"])
        if item["unit"] == "seconds":
            value_str = f"{item['daily_limit'] // 60} دقیقه در روز"
        else:
            value_str = f"{item['daily_limit']} بار در روز"
        lines.append(f"{name}: {value_str} (کول‌داون {item['cooldown_seconds']} ثانیه)")
    lines.append("\nادمین‌ها از همه‌ی این محدودیت‌ها معافن.")
    lines.append("برای ویرایش سقف روزانه‌ی یکی، دکمه‌ش رو بزن:")
    return "\n".join(lines)


def _limits_submenu_markup(limits: list) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            _FEATURE_DISPLAY_NAMES.get(item["feature_name"], item["feature_name"]),
            callback_data=f"admin_limits_edit:{item['feature_name']}",
        )]
        for item in limits
    ]
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data="admin_menu:main")])
    return InlineKeyboardMarkup(rows)


# ============================== محدودیت‌های قابل‌تنظیم ==============================
#
# ادمین یه فیچر رو از زیرمنوی «🎚 محدودیت‌ها» انتخاب می‌کنه، بات سقف فعلی
# رو نشون می‌ده و منتظر یه عدد جدید می‌مونه. برای STT عدد به *دقیقه* از
# ادمین گرفته می‌شه (نه ثانیه‌ی خام ذخیره‌شده تو دیتابیس) چون خواناتره؛
# قبل از ذخیره در ۶۰ ضرب می‌شه.

async def start_limit_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer(_NOT_ADMIN_MESSAGE, show_alert=True)
        return ConversationHandler.END

    await query.answer()
    feature_name = query.data.split(":", 1)[1]
    context.user_data["editing_limit_feature"] = feature_name

    daily_limit, _cooldown_seconds, unit = await feature_limits_repository.get_limit(feature_name)
    display_name = _FEATURE_DISPLAY_NAMES.get(feature_name, feature_name)

    if unit == "seconds":
        prompt = (
            f"سقف روزانه‌ی جدید «{display_name}» رو به دقیقه بفرست "
            f"(فعلی: {daily_limit // 60} دقیقه):"
        )
    else:
        prompt = f"سقف روزانه‌ی جدید «{display_name}» رو بفرست (فعلی: {daily_limit} بار):"

    await query.edit_message_text(prompt + "\n\nبرای لغو، /cancel را بفرستید.")
    return LIMITS_AWAITING_VALUE


async def receive_limit_value(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    feature_name = context.user_data.get("editing_limit_feature")
    text = (update.message.text or "").strip()

    if not text.isdigit() or int(text) <= 0:
        await update.message.reply_text("لطفاً یه عدد صحیح مثبت بفرست (یا /cancel برای لغو):")
        return LIMITS_AWAITING_VALUE

    new_value = int(text)
    _, _cooldown_seconds, unit = await feature_limits_repository.get_limit(feature_name)
    stored_value = new_value * 60 if unit == "seconds" else new_value

    await feature_limits_repository.set_daily_limit(feature_name, stored_value)
    try:
        await admin_actions_repository.log_action(
            update.effective_user.id, "limit_changed", target=f"{feature_name}={stored_value}",
        )
    except Exception:
        logger.exception("ثبت لاگ اقدام تغییر محدودیت شکست خورد.")

    context.user_data.pop("editing_limit_feature", None)
    display_name = _FEATURE_DISPLAY_NAMES.get(feature_name, feature_name)
    unit_label = "دقیقه در روز" if unit == "seconds" else "بار در روز"
    await update.message.reply_text(f"✅ سقف «{display_name}» به {new_value} {unit_label} تغییر کرد.")
    return ConversationHandler.END


async def cancel_limit_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await cancel_managed_user_operation(update, context)

    context.user_data.pop("editing_limit_feature", None)
    await update.message.reply_text("ویرایش محدودیت لغو شد.")
    return ConversationHandler.END


async def handle_limits_edit_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("editing_limit_feature", None)
    if update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⏳ زمان ویرایش محدودیت تمام شد و لغو شد. برای شروع دوباره /admin را بزنید.",
        )


limits_edit_conversation = ConversationHandler(
    entry_points=[
        CallbackQueryHandler(start_limit_edit, pattern=r"^admin_limits_edit:(ai|ocr|stt|quiz|jozve)$"),
    ],
    states={
        LIMITS_AWAITING_VALUE: [
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_limit_value),
        ],
        ConversationHandler.TIMEOUT: [TypeHandler(Update, handle_limits_edit_timeout)],
    },
    fallbacks=[CommandHandler("cancel", cancel_limit_edit)],
    conversation_timeout=_CONVERSATION_TIMEOUT_SECONDS,
    name="admin_limits_edit",
)
