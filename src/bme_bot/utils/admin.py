# src/bme_bot/utils/admin.py
#
# نسخه‌ی یکپارچه‌ی is_admin — تنها جایی که چک عضویت در ADMIN_CHAT_ID انجام
# می‌شود، تا این منطق در فایل‌های مختلف تکرار/ناهماهنگ نشود.
#
# نقش‌های پویا برای هر آپدیت در global_gate از دیتابیس خوانده می‌شوند.
# ContextVar تصویر مجزای هر درخواست را نگه می‌دارد. کش آغازین برای jobهاست.
# خطای خواندن نقش، پردازش آپدیت را متوقف می‌کند.
#
# notify_admins: بدون محافظت per-admin (زیر را ببینید)، یک ادمین بلاک‌کرده
# می‌تواند کل تابع فراخواننده را با یک Exception متوقف کند — نمونه‌اش
# handlers/suggestion.py.

import logging
from contextvars import ContextVar

from telegram.ext import ContextTypes

from .. import config
from ..db import admins_repository
from studentsbme.application.admin_policy import (
    combine_admin_ids,
    is_admin_user,
    is_main_admin_user,
)

logger = logging.getLogger(__name__)

_dynamic_admin_ids: set[str] = set()
_update_admin_ids: ContextVar[frozenset[str] | None] = ContextVar("update_admin_ids", default=None)


async def refresh_update_admins() -> None:
    rows = await admins_repository.list_admins()
    _update_admin_ids.set(frozenset(str(row["user_id"]) for row in rows))


async def load_dynamic_admins() -> None:
    """کش حافظه‌ای ادمین‌های دینامیک را از دیتابیس پر می‌کند — یک‌بار موقع
    استارت بات (app._post_init)، بعد از setup_users_database. تا قبل از این
    فراخوانی، is_admin() فقط config.ADMIN_CHAT_ID استاتیک را می‌بیند."""
    global _dynamic_admin_ids
    try:
        rows = await admins_repository.list_admins()
        _dynamic_admin_ids = {str(row["user_id"]) for row in rows}
    except Exception as e:
        logger.error("failed to load dynamic admins from db: %s", e)


def is_admin(user_id) -> bool:
    snapshot = _update_admin_ids.get()
    return is_admin_user(
        user_id, config.ADMIN_CHAT_ID, snapshot if snapshot is not None else _dynamic_admin_ids
    )


def is_main_admin(user_id) -> bool:
    """فقط ادمین اصلی اجازه افزودن یا حذف ادمین را دارد."""
    return is_main_admin_user(user_id, config.MAIN_ADMIN_CHAT_ID)


async def add_dynamic_admin(user_id: int, added_by: int) -> None:
    await admins_repository.add_admin(user_id, added_by)
    _dynamic_admin_ids.add(str(user_id))
    snapshot = _update_admin_ids.get()
    if snapshot is not None:
        _update_admin_ids.set(snapshot | {str(user_id)})


async def remove_dynamic_admin(user_id: int) -> bool:
    removed = await admins_repository.remove_admin(user_id)
    _dynamic_admin_ids.discard(str(user_id))
    snapshot = _update_admin_ids.get()
    if snapshot is not None:
        _update_admin_ids.set(snapshot - {str(user_id)})
    return removed


def get_all_admin_ids() -> list:
    """همه‌ی ادمین‌ها (استاتیک .env + دینامیک)، بدون تکرار و با حفظ ترتیب."""
    static_ids = config.ADMIN_CHAT_ID if isinstance(config.ADMIN_CHAT_ID, (list, tuple)) else []
    snapshot = _update_admin_ids.get()
    return combine_admin_ids(static_ids, snapshot if snapshot is not None else _dynamic_admin_ids)


async def notify_admins(context: ContextTypes.DEFAULT_TYPE, text: str, parse_mode=None) -> None:
    """پیامی را به همه‌ی ادمین‌ها می‌فرستد — هم فهرست استاتیک ADMIN_CHAT_ID
    (از .env)، هم ادمین‌های دینامیک (اضافه‌شده از پنل). یک user_id که به هر
    دو شکل باشد (نباید عملاً پیش بیاید) دوبار پیام نمی‌گیرد.

    ارسال به هر ادمین جدا از بقیه محافظت می‌شود: اگر یکی شکست بخورد (مثلاً
    بلاک کرده باشد)، بقیه همچنان پیام را دریافت می‌کنند و فراخواننده هم هرگز
    به‌خاطر این شکست متوقف نمی‌شود.
    """
    static_ids = config.ADMIN_CHAT_ID if isinstance(config.ADMIN_CHAT_ID, (list, tuple)) else []
    snapshot = _update_admin_ids.get()
    all_ids = dict.fromkeys(
        [*static_ids, *(snapshot if snapshot is not None else _dynamic_admin_ids)]
    )  # ترتیب حفظ می‌شود، تکراری حذف

    if not all_ids:
        logger.warning("هیچ ادمینی (نه در ADMIN_CHAT_ID، نه دینامیک) پیدا نشد — پیام ارسال نشد.")
        return

    for admin_id in all_ids:
        try:
            await context.bot.send_message(chat_id=admin_id, text=text, parse_mode=parse_mode)
        except Exception as e:
            logger.error(f"Failed to send message to admin {admin_id}: {e}")
