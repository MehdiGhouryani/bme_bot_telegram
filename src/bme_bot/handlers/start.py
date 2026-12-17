# src/bme_bot/handlers/start.py
#
# start() از دو مسیر صدا زده می‌شود: (۱) دستور /start معمولی، (۲) از داخل
# membership.check_membership() بعد از تایید موفق عضویت — که خودش از یک
# callback_query می‌آید. در python-telegram-bot، برای آپدیت‌هایی که فقط
# callback_query دارند (نه پیام مستقل)، فیلد update.message برابر None است؛
# فقط update.callback_query.message / update.effective_message پر می‌شوند.
# اگر اینجا از update.message.reply_text استفاده شود، در مسیر (۲)
# AttributeError می‌دهد (کاربر به‌جای پیام خوش‌آمدگویی، خطای عمومی می‌بیند).
# update.effective_message در هر دو حالت به‌درستی resolve می‌شود، پس همین
# یک تغییر هر دو مسیر را پوشش می‌دهد بدون نیاز به شاخه‌بندی جداگانه برای
# callback_query.

import logging
import os
from urllib.parse import urlsplit

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update, WebAppInfo
from telegram.constants import ChatType
from telegram.ext import ContextTypes

from ..db import app_connection, users_repository
from ..keyboards import reply_keyboards
from ..utils.pending_user_state import clear_pending_user_state
from studentsbme.application.web_auth import WebAuthService
from studentsbme.infrastructure.sqlite_web_auth_repository import SQLiteWebAuthRepository

logger = logging.getLogger(__name__)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """با شروع ربات، اطلاعات کاربر را ذخیره کرده و منوی اصلی را نمایش می‌دهد."""
    user = update.effective_user

    # /start is also the user's explicit "go back to the beginning" action.
    # Do not let an unfinished one-shot prompt consume the next normal message.
    clear_pending_user_state(context.user_data)

    await users_repository.save_user(user.id, user.username, update.effective_chat.id)

    welcome_text = "سلام! به ربات دستیار مهندسی پزشکی خوش آمدید."
    args = getattr(context, "args", None) or []
    payload = args[0] if args and isinstance(args[0], str) else ""

    if payload.startswith("link_"):
        if update.effective_chat.type != ChatType.PRIVATE:
            welcome_text = (
                "برای امنیت، اتصال حساب وب فقط از طریق گفت‌وگوی خصوصی با ربات انجام می‌شود."
            )
        else:
            token = payload[len("link_"):]
            try:
                auth_repository = SQLiteWebAuthRepository(app_connection.get_connection)
                auth_service = WebAuthService(auth_repository)
                linked = await auth_service.consume_link_token(token, user.id)
            except Exception as exc:
                # Never log the one-time token or the full deep-link payload.
                logger.warning(
                    "web account link could not be processed error_type=%s",
                    type(exc).__name__,
                )
                welcome_text = (
                    "اتصال وب در حال حاضر آماده نیست. لطفاً کمی بعد دوباره تلاش کنید."
                )
            else:
                welcome_text = (
                    "حساب تلگرام شما با موفقیت به وب‌اپ StudentsBME متصل شد. "
                    "به مرورگر برگردید تا ورود را تکمیل کنید."
                    if linked else
                    "لینک اتصال نامعتبر یا منقضی شده است. از وب‌اپ لینک تازه دریافت کنید."
                )

    reply_markup = reply_keyboards.main_menu_keyboard(one_time=True, actor=getattr(update.effective_user, "id", None))
    await update.effective_message.reply_text(
        f"{welcome_text}\n\nلطفاً یک گزینه را انتخاب کنید:",
        reply_markup=reply_markup,
    )


async def handle_back_to_main(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reply_markup = reply_keyboards.main_menu_keyboard(one_time=False, actor=getattr(update.effective_user, "id", None))
    await update.message.reply_text("لطفا یکی از گزینه‌ها را انتخاب کنید:", reply_markup=reply_markup)


async def open_web(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type != ChatType.PRIVATE:
        return
    url = os.getenv("WEB_APP_URL", "").strip()
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.query or parts.fragment or parts.port not in (443, None)):
            raise ValueError
    except ValueError:
        await update.effective_message.reply_text("نشانی وب‌اپ تنظیم نشده است.")
        return
    button = InlineKeyboardButton("باز کردن وب‌اپ", web_app=WebAppInfo(url=url))
    await update.effective_message.reply_text(
        "کتابخانه تجهیزات و دستیار هوشمند",
        reply_markup=InlineKeyboardMarkup([[button]]),
    )
