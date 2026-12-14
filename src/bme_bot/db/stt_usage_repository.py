# src/bme_bot/db/stt_usage_repository.py
#
# محدودیت روزانه و کول‌داون فیچر «تبدیل ویس به متن». سقف بر مبنای «مجموع
# ثانیه‌ی صدای پردازش‌شده‌ی امروز» است، نه «تعداد درخواست» — چون هزینه‌ی
# واقعی این فیچر (سهمیه‌ی provider ها) بر مبنای audio-second حساب می‌شود،
# نه تعداد فایل. به همین دلیل این فایل برخلاف ai/ocr/quiz/jozve به
# بررسی مدت/پیام سقف همچنان این‌جا اختصاصی است؛ رزرو اتمیک از ledger
# مشترک استفاده می‌کند تا هم شمارنده و هم ثانیه‌ها تحت یک تراکنش SQLite
# سریالی شوند.
#
# ستون request_count همچنان همین نام را دارد ولی معنایش «ثانیه‌ی
# مصرف‌شده‌ی امروز» است، نه تعداد فایل.

import time
from typing import Tuple

from . import app_connection, feature_limits_repository, usage_limit_helper

_FEATURE_NAME = "stt"


async def check_stt_limit(user_id: int, duration_seconds: int) -> Tuple[bool, str]:
    """سقف روزانه (بر مبنای مجموع ثانیه) و کول‌داون کاربر را بررسی می‌کند.
    duration_seconds مدت *همین* فایلی است که می‌خواهد پردازش شود - قبل از
    پردازش چک می‌شود که اضافه‌شدنش سقف را رد نکند."""
    daily_limit_seconds, cooldown_seconds, _ = await feature_limits_repository.get_limit(_FEATURE_NAME)
    today = usage_limit_helper.get_usage_date()
    current_time = int(time.time())

    # This is an early, advisory check before the file is downloaded.
    # Keep it read-only: the authoritative reservation below the download is
    # serialized by BEGIN IMMEDIATE in usage_limit_helper.reserve_usage().
    # Inserting a first-use row here creates a SELECT-then-INSERT race when
    # two voice updates for the same user arrive concurrently.
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT request_count, last_request_date, last_request_timestamp "
            "FROM stt_usage WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            result = await cursor.fetchone()

    used_seconds = 0
    last_timestamp = 0
    if result:
        stored_seconds, last_date, stored_timestamp = result
        last_timestamp = int(stored_timestamp or 0)
        if last_date == today:
            used_seconds = int(stored_seconds or 0)

    elapsed = max(0, current_time - last_timestamp)
    if elapsed < cooldown_seconds:
        remaining_time = cooldown_seconds - elapsed
        return False, f"لطفاً {remaining_time} ثانیه دیگر دوباره تلاش کنید."

    if used_seconds + duration_seconds > daily_limit_seconds:
        remaining_minutes = max(0, daily_limit_seconds - used_seconds) // 60
        if used_seconds == 0 and duration_seconds > daily_limit_seconds:
            return False, f"این فایل از سقف روزانه‌ی {daily_limit_seconds // 60} دقیقه بیشتره."
        return False, (
            f"سقف روزانه‌ی {daily_limit_seconds // 60} دقیقه صدا پر شده "
            f"(این فایل جا نمی‌شه؛ حدود {remaining_minutes} دقیقه برای یه فایل کوتاه‌تر باقی مونده). "
            "سقف کامل از فردا دوباره در دسترسه."
        )

    return True, "OK"


async def record_attempt(user_id: int) -> None:
    """فقط last_request_timestamp را به‌روز می‌کند — کول‌داون حتی روی تلاشی
    که در ادامه با خطای واقعی provider مواجه می‌شود هم باید اعمال شود."""
    current_time = int(time.time())

    async with app_connection.get_connection() as conn:
        await conn.execute(
            """
            INSERT INTO stt_usage (user_id, last_request_timestamp)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
            last_request_timestamp = ?
            """,
            (user_id, current_time, current_time),
        )
        await conn.commit()


async def increment_stt_usage(user_id: int, duration_seconds: int) -> None:
    """مجموع ثانیه‌ی مصرف‌شده‌ی امروز را با مدت *واقعی* فایل پردازش‌شده
    جمع می‌زند (نه +۱ ثابت مثل قبل)."""
    today = usage_limit_helper.get_usage_date()

    async with app_connection.get_connection() as conn:
        await conn.execute(
            """
            INSERT INTO stt_usage (user_id, request_count, last_request_date)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
            request_count = CASE
                WHEN last_request_date = ? THEN COALESCE(request_count, 0) + ?
                ELSE ?
            END,
            last_request_date = ?
            """,
            (
                user_id, duration_seconds, today,
                today, duration_seconds, duration_seconds, today,
            ),
        )
        await conn.commit()


async def get_usage_for_user(user_id: int) -> dict | None:
    """(ثانیه‌ی مصرف‌شده‌ی امروز, تاریخ آخرین درخواست) این کاربر — برای
    بخش «📊 مصرف امروز» تو پروفایل جستجوی ادمین (admin.py). None یعنی این
    کاربر تا الان اصلاً STT رو امتحان نکرده."""
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT request_count, last_request_date FROM stt_usage WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
    if row is None:
        return None
    return {"seconds": row[0], "last_date": row[1]}


async def reset_usage_for_user(user_id: int) -> None:
    """Reset the STT seconds quota and release its pending reservations."""
    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        await conn.execute(
            "UPDATE stt_usage SET request_count = 0 WHERE user_id = ?",
            (user_id,),
        )
        await conn.execute(
            """UPDATE usage_reservations SET status = 'released'
               WHERE user_id = ? AND table_name = 'stt_usage'
                 AND status = 'reserved'""",
            (user_id,),
        )
        await conn.commit()

async def reserve_stt_usage(user_id: int, duration_seconds: int):
    """Atomically reserve the audio seconds against the shared quota ledger."""
    if duration_seconds <= 0:
        raise ValueError("duration_seconds must be positive")
    return await usage_limit_helper.reserve_usage(
        "stt_usage", _FEATURE_NAME, user_id, amount=duration_seconds,
    )


async def complete_stt_reservation(reservation_id: str) -> bool:
    return await usage_limit_helper.complete_usage_reservation(reservation_id)


async def release_stt_reservation(reservation_id: str) -> bool:
    return await usage_limit_helper.release_usage_reservation(reservation_id)
