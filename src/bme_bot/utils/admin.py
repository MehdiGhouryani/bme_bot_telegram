# src/bme_bot/utils/admin.py
#
# نسخه‌ی یکپارچه‌ی is_admin — تنها جایی که چک عضویت در ADMIN_CHAT_ID انجام
# می‌شود، تا این منطق در فایل‌های مختلف تکرار/ناهماهنگ نشود.
#
# ادمین‌های دینامیک (اضافه‌شده از داخل بات توسط ادمین اصلی، نه از .env):
# is_admin() در ~۲۰ جای مختلف کدبیس به‌صورت sync صدا زده می‌شود
# (equipment_callbacks، quiz، ocr، stt، ai_assistant، admin.py خودش،
# equipment_admin_edit، maintenance_admin_edit، ...). async کردنش یعنی
# لمس همه‌ی اون ~۲۰ call site، با ریسک واقعی جا افتادن یکی‌شون. به‌جاش یک
# کش حافظه‌ای ساده (`_dynamic_admin_ids`) نگه می‌داریم که فقط موقع استارت
# بات (load_dynamic_admins، از app._post_init) و موقع افزودن/حذف ادمین
# (handlers/admin.py) به‌روز می‌شود — is_admin() همچنان sync و ارزان
# می‌ماند، درست مثل چک استاتیک config.ADMIN_CHAT_ID.
#
# notify_admins: بدون محافظت per-admin (زیر را ببینید)، یک ادمین بلاک‌کرده
# می‌تواند کل تابع فراخواننده را با یک Exception متوقف کند — نمونه‌اش
# handlers/suggestion.py.

import logging

from telegram.ext import ContextTypes

from .. import config
from ..db import admins_repository

logger = logging.getLogger(__name__)

_dynamic_admin_ids: set[str] = set()
_dynamic_main_admin_ids: set[str] = set()


async def load_dynamic_admins() -> None:
    """Load dynamic admin IDs and main-admin roles from the database at startup."""
    global _dynamic_admin_ids, _dynamic_main_admin_ids
    try:
        rows = await admins_repository.list_admins()
        _dynamic_admin_ids = {str(row["user_id"]) for row in rows}
        _dynamic_main_admin_ids = {
            str(row["user_id"]) for row in rows if row.get("role") == "main"
        }
    except Exception as e:
        logger.error("failed to load dynamic admins from db: %s", e)


def is_admin(user_id) -> bool:
    static_ids = config.ADMIN_CHAT_ID if isinstance(config.ADMIN_CHAT_ID, (list, tuple)) else []
    configured_main = (
        config.MAIN_ADMIN_CHAT_ID is not None
        and str(user_id) == str(config.MAIN_ADMIN_CHAT_ID)
    )
    return (
        configured_main
        or str(user_id) in {str(item) for item in static_ids}
        or str(user_id) in _dynamic_admin_ids
    )


def is_main_admin(user_id) -> bool:
    """True for the configured legacy main admin or any panel-created main admin."""
    configured_main = (
        config.MAIN_ADMIN_CHAT_ID is not None
        and str(user_id) == str(config.MAIN_ADMIN_CHAT_ID)
    )
    return configured_main or str(user_id) in _dynamic_main_admin_ids


async def add_dynamic_admin(user_id: int, added_by: int, role: str = "regular") -> None:
    await admins_repository.add_admin(user_id, added_by, role=role)
    admin_id = str(user_id)
    _dynamic_admin_ids.add(admin_id)
    if role == "main":
        _dynamic_main_admin_ids.add(admin_id)
    else:
        _dynamic_main_admin_ids.discard(admin_id)


async def update_dynamic_admin_role(user_id: int, role: str) -> bool:
    """Persist a dynamic role change and update authorization caches immediately."""
    if role not in {"regular", "main"}:
        raise ValueError("role must be 'regular' or 'main'")
    updated = await admins_repository.update_admin_role(
        user_id,
        role,
        allow_no_main=bool(config.MAIN_ADMIN_CHAT_ID),
    )
    if not updated:
        return False
    admin_id = str(user_id)
    _dynamic_admin_ids.add(admin_id)
    if role == "main":
        _dynamic_main_admin_ids.add(admin_id)
    else:
        _dynamic_main_admin_ids.discard(admin_id)
    return True


async def remove_dynamic_admin(user_id: int) -> bool:
    removed = await admins_repository.remove_admin(
        user_id,
        allow_no_main=bool(config.MAIN_ADMIN_CHAT_ID),
    )
    admin_id = str(user_id)
    _dynamic_admin_ids.discard(admin_id)
    _dynamic_main_admin_ids.discard(admin_id)
    return removed


def get_all_admin_ids() -> list:
    """Return all configured and dynamic admin IDs without duplicates."""
    static_ids = config.ADMIN_CHAT_ID if isinstance(config.ADMIN_CHAT_ID, (list, tuple)) else []
    configured_main = [str(config.MAIN_ADMIN_CHAT_ID)] if config.MAIN_ADMIN_CHAT_ID else []
    return list(dict.fromkeys([*static_ids, *configured_main, *_dynamic_admin_ids]))


def get_main_admin_ids() -> list[str]:
    """Return all main-admin recipients, with the configured legacy ID first."""
    configured = [str(config.MAIN_ADMIN_CHAT_ID)] if config.MAIN_ADMIN_CHAT_ID else []
    return list(dict.fromkeys([*configured, *sorted(_dynamic_main_admin_ids)]))


async def notify_admins(context: ContextTypes.DEFAULT_TYPE, text: str, parse_mode=None) -> None:
    """پیامی را به همه‌ی ادمین‌ها می‌فرستد — هم فهرست استاتیک ADMIN_CHAT_ID
    (از .env)، هم ادمین‌های دینامیک (اضافه‌شده از پنل). یک user_id که به هر
    دو شکل باشد (نباید عملاً پیش بیاید) دوبار پیام نمی‌گیرد.

    ارسال به هر ادمین جدا از بقیه محافظت می‌شود: اگر یکی شکست بخورد (مثلاً
    بلاک کرده باشد)، بقیه همچنان پیام را دریافت می‌کنند و فراخواننده هم هرگز
    به‌خاطر این شکست متوقف نمی‌شود.
    """
    static_ids = config.ADMIN_CHAT_ID if isinstance(config.ADMIN_CHAT_ID, (list, tuple)) else []
    configured_main = [str(config.MAIN_ADMIN_CHAT_ID)] if config.MAIN_ADMIN_CHAT_ID else []
    all_ids = dict.fromkeys([*static_ids, *configured_main, *_dynamic_admin_ids])

    if not all_ids:
        logger.warning("هیچ ادمینی (نه در ADMIN_CHAT_ID، نه دینامیک) پیدا نشد — پیام ارسال نشد.")
        return

    for admin_id in all_ids:
        try:
            await context.bot.send_message(chat_id=admin_id, text=text, parse_mode=parse_mode)
        except Exception as e:
            logger.error(f"Failed to send message to admin {admin_id}: {e}")
