# src/bme_bot/db/quiz_usage_repository.py
#
# محدودیت روزانه و کول‌داون فیچر «کوییز از متن/فایل». سقف از جدول
# feature_limits خوانده می‌شود و از پنل ادمین قابل‌تغییر است. پیاده‌سازی
# SQL در db/usage_limit_helper.py است (بین این فایل و ai/ocr/jozve مشترک).

from typing import Tuple

from . import usage_limit_helper

_TABLE_NAME = "quiz_usage"
_FEATURE_NAME = "quiz"


async def check_quiz_limit(user_id: int) -> Tuple[bool, str]:
    return await usage_limit_helper.check_limit(_TABLE_NAME, _FEATURE_NAME, user_id)


async def record_attempt(user_id: int) -> None:
    await usage_limit_helper.record_attempt(_TABLE_NAME, user_id)


async def increment_quiz_usage(user_id: int) -> None:
    await usage_limit_helper.increment_usage(_TABLE_NAME, user_id)

async def reserve_quiz_usage(user_id: int):
    """Atomically reserve one daily use before starting provider work."""
    return await usage_limit_helper.reserve_usage("quiz_usage", "quiz", user_id)


async def complete_quiz_reservation(reservation_id: str) -> bool:
    return await usage_limit_helper.complete_usage_reservation(reservation_id)


async def release_quiz_reservation(reservation_id: str) -> bool:
    return await usage_limit_helper.release_usage_reservation(reservation_id)
