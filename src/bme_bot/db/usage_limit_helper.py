# src/bme_bot/db/usage_limit_helper.py
#
# منطق مشترک محدودیت شمارشی (نه بر مبنای مدت) بین AI/OCR/کوییز/جزوه — این
# چهارتا ساختار SQL کاملاً یکسانی دارند (فقط اسم جدول فرق می‌کند)؛ با
# خواندن سقف از feature_limits (به‌جای ثابت پایتون)، این تکرار بیشتر هم
# می‌شد. استخراج این منطق باعث نمی‌شود فیچرها جدول/فایل مستقل خود را از
# دست بدهند — هرکدام همچنان جدول و فایل خودشان را دارند
# (db/ai_usage_repository.py و ...)، فقط دیگر پیاده‌سازی SQL را کپی
# نمی‌کنند؛ امضای توابع عمومی هرکدام هم دست‌نخورده مانده، پس هیچ handler ای
# نیازی به تغییر فراخوانی ندارد.
#
# STT اینجا نیست: چون بر مبنای «مجموع ثانیه»‌ست نه شمارش، منطقش کاملاً
# متفاوت است — جدا و دستی در stt_usage_repository.py.
#
# نکته‌ی امنیتی: table_name هرگز از ورودی کاربر نمی‌آید (همیشه یک رشته‌ی
# هاردکد از خودِ چهار فایل repository است)، ولی چون در query با f-string
# ساخته می‌شود (SQLite پارامتر جای‌گذاری‌شده برای نام جدول/ستون پشتیبانی
# نمی‌کند)، یک allow-list صریح هم اینجا اضافه شده — همون الگوی امنیتی که در
# equipment_repository.py برای نام ستون/جدول اعتبارسنجی‌نشده لازم شد.

import time
import uuid
from datetime import date
from typing import Tuple

from . import app_connection, feature_limits_repository

_ALLOWED_TABLES = {"ai_usage", "ocr_usage", "quiz_usage", "jozve_usage"}
_RESERVABLE_TABLES = _ALLOWED_TABLES | {"stt_usage"}
_RESERVATION_TTL_SECONDS = 60 * 60


def _validate_table(table_name: str) -> None:
    if table_name not in _ALLOWED_TABLES:
        raise ValueError(f"جدول محدودیت غیرمجاز: {table_name!r}")



def _validate_reservable_table(table_name: str) -> None:
    if table_name not in _RESERVABLE_TABLES:
        raise ValueError(f"جدول رزرو سهمیه غیرمجاز: {table_name!r}")


async def reserve_usage(
    table_name: str, feature_name: str, user_id: int, *, amount: int = 1,
) -> Tuple[bool, str, str | None]:
    """Reserve quota and apply cooldown in one SQLite write transaction.

    Pending reservations count against the daily limit. The caller must
    complete successful work or release failed work. Abandoned reservations
    expire after one hour, which also recovers from process crashes.
    """
    _validate_reservable_table(table_name)
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise ValueError("amount must be a positive integer")

    today = date.today().isoformat()
    current_time = int(time.time())
    reservation_id = uuid.uuid4().hex

    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        await conn.execute(
            """CREATE TABLE IF NOT EXISTS usage_reservations (
                reservation_id TEXT PRIMARY KEY,
                feature_name TEXT NOT NULL,
                table_name TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                usage_date TEXT NOT NULL,
                amount INTEGER NOT NULL CHECK (amount > 0),
                reserved_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'reserved'
                    CHECK (status IN ('reserved', 'committed', 'released', 'expired'))
            )"""
        )
        await conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_usage_reservations_lookup
               ON usage_reservations(feature_name, user_id, usage_date, status)"""
        )
        async with conn.execute(
            """SELECT reservation_id, table_name, user_id, usage_date, amount
               FROM usage_reservations
               WHERE status = 'reserved' AND reserved_at <= ?""",
            (current_time - _RESERVATION_TTL_SECONDS,),
        ) as cursor:
            stale_reservations = await cursor.fetchall()

        # Conservative crash recovery: a provider call may already have been
        # sent before the process died. Charge stale reservations for today
        # rather than allowing a restart to reclaim that quota.
        for stale_id, stale_table, stale_user, stale_date, stale_amount in stale_reservations:
            _validate_reservable_table(stale_table)
            if stale_date == today:
                await conn.execute(
                    f"""UPDATE {stale_table}
                        SET request_count = CASE
                            WHEN last_request_date = ? THEN request_count + ?
                            ELSE ? END,
                            last_request_date = ?
                        WHERE user_id = ?""",
                    (today, stale_amount, stale_amount, today, stale_user),
                )
            await conn.execute(
                "UPDATE usage_reservations SET status = 'expired' "
                "WHERE reservation_id = ? AND status = 'reserved'",
                (stale_id,),
            )
        await conn.execute(
            """DELETE FROM usage_reservations
               WHERE reserved_at < ? AND status != 'reserved'""",
            (current_time - 7 * 24 * 60 * 60,),
        )

        async with conn.execute(
            "SELECT daily_limit, cooldown_seconds FROM feature_limits WHERE feature_name = ?",
            (feature_name,),
        ) as cursor:
            limit_row = await cursor.fetchone()
        if limit_row is None:
            await conn.rollback()
            raise ValueError(f"محدودیت برای قابلیت {feature_name!r} تعریف نشده است")
        daily_limit, cooldown_seconds = int(limit_row[0]), int(limit_row[1])

        async with conn.execute(
            f"SELECT request_count, last_request_date, last_request_timestamp "
            f"FROM {table_name} WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            usage_row = await cursor.fetchone()

        used_amount = 0
        last_timestamp = 0
        if usage_row:
            stored_amount, last_date, last_timestamp = usage_row
            if last_date == today:
                used_amount = int(stored_amount or 0)

        if current_time - int(last_timestamp or 0) < cooldown_seconds:
            remaining = cooldown_seconds - (current_time - int(last_timestamp or 0))
            await conn.commit()
            return False, f"لطفاً {remaining} ثانیه دیگر دوباره تلاش کنید.", None

        async with conn.execute(
            """SELECT COALESCE(SUM(amount), 0) FROM usage_reservations
               WHERE feature_name = ? AND user_id = ? AND usage_date = ?
                 AND status = 'reserved'""",
            (feature_name, user_id, today),
        ) as cursor:
            pending_amount = int((await cursor.fetchone())[0] or 0)

        if used_amount + pending_amount + amount > daily_limit:
            await conn.commit()
            if table_name == "stt_usage":
                remaining_minutes = max(0, daily_limit - used_amount - pending_amount) // 60
                return False, (
                    f"سقف روزانه‌ی {daily_limit // 60} دقیقه صدا پر شده "
                    f"(حدود {remaining_minutes} دقیقه باقی مانده). "
                    "سقف کامل از فردا دوباره در دسترسه."
                ), None
            return False, (
                f"شما از تمام {daily_limit} استفاده‌ی روزانه‌ی خود استفاده کرده‌اید. "
                "دوباره از فردا در دسترس خواهد بود."
            ), None

        await conn.execute(
            f"""INSERT INTO {table_name}
                   (user_id, request_count, last_request_date, last_request_timestamp)
               VALUES (?, 0, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET
                   last_request_timestamp = excluded.last_request_timestamp""",
            (user_id, today, current_time),
        )
        await conn.execute(
            """INSERT INTO usage_reservations
               (reservation_id, feature_name, table_name, user_id, usage_date,
                amount, reserved_at, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'reserved')""",
            (reservation_id, feature_name, table_name, user_id, today, amount, current_time),
        )
        await conn.commit()

    return True, "OK", reservation_id


async def complete_usage_reservation(reservation_id: str) -> bool:
    """Commit a successful reservation exactly once; safe to retry."""
    if not reservation_id:
        return False

    today = date.today().isoformat()
    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        async with conn.execute(
            """SELECT table_name, user_id, usage_date, amount, status
               FROM usage_reservations WHERE reservation_id = ?""",
            (reservation_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if row is None or row[4] != "reserved":
            await conn.commit()
            return False

        table_name, user_id, usage_date, amount, _status = row
        _validate_reservable_table(table_name)
        if usage_date == today:
            await conn.execute(
                f"""UPDATE {table_name}
                    SET request_count = CASE
                        WHEN last_request_date = ? THEN request_count + ?
                        ELSE ? END,
                        last_request_date = ?
                    WHERE user_id = ?""",
                (today, amount, amount, today, user_id),
            )
        await conn.execute(
            """UPDATE usage_reservations SET status = 'committed'
               WHERE reservation_id = ? AND status = 'reserved'""",
            (reservation_id,),
        )
        await conn.commit()
    return True


async def release_usage_reservation(reservation_id: str) -> bool:
    """Release failed work without undoing its cooldown."""
    if not reservation_id:
        return False
    async with app_connection.get_connection() as conn:
        cursor = await conn.execute(
            """UPDATE usage_reservations SET status = 'released'
               WHERE reservation_id = ? AND status = 'reserved'""",
            (reservation_id,),
        )
        await conn.commit()
        return cursor.rowcount == 1


async def check_limit(table_name: str, feature_name: str, user_id: int) -> Tuple[bool, str]:
    _validate_table(table_name)
    daily_limit, cooldown_seconds, _ = await feature_limits_repository.get_limit(feature_name)
    today = date.today().isoformat()
    current_time = int(time.time())

    async with app_connection.get_connection() as conn:
        async with conn.execute(
            f"SELECT request_count, last_request_date, last_request_timestamp "
            f"FROM {table_name} WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            result = await cursor.fetchone()

        if result:
            count, last_date, last_timestamp = result

            if current_time - last_timestamp < cooldown_seconds:
                remaining_time = cooldown_seconds - (current_time - last_timestamp)
                return False, f"لطفاً {remaining_time} ثانیه دیگر دوباره تلاش کنید."

            if last_date != today:
                await conn.execute(
                    f"UPDATE {table_name} SET request_count = 0 WHERE user_id = ?", (user_id,)
                )
                count = 0

            if count >= daily_limit:
                await conn.commit()
                # عمداً «فردا» (نه ساعت دقیق نیمه‌شب) — چون این تابع از
                # date.today() ساعت محلی *سرور* استفاده می‌کنه و منطقه‌زمانی
                # دقیق سرور این‌جا تأیید‌شده نیست؛ «فردا» درست و بدون ریسک
                # off-by-one می‌مونه، فارغ از این‌که سرور UTC باشه یا تهران.
                return False, (
                    f"شما از تمام {daily_limit} استفاده‌ی روزانه‌ی خود استفاده کرده‌اید. "
                    "دوباره از فردا در دسترس خواهد بود."
                )
        else:
            await conn.execute(
                f"INSERT INTO {table_name} (user_id, last_request_date, last_request_timestamp) "
                f"VALUES (?, ?, ?)",
                (user_id, today, 0),
            )

        await conn.commit()

    return True, "OK"


async def record_attempt(table_name: str, user_id: int) -> None:
    _validate_table(table_name)
    current_time = int(time.time())
    async with app_connection.get_connection() as conn:
        await conn.execute(
            f"""
            INSERT INTO {table_name} (user_id, last_request_timestamp)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
            last_request_timestamp = ?
            """,
            (user_id, current_time, current_time),
        )
        await conn.commit()


async def increment_usage(table_name: str, user_id: int) -> None:
    _validate_table(table_name)
    today = date.today().isoformat()
    async with app_connection.get_connection() as conn:
        await conn.execute(
            f"""
            INSERT INTO {table_name} (user_id, request_count, last_request_date)
            VALUES (?, 1, ?)
            ON CONFLICT(user_id) DO UPDATE SET
            request_count = request_count + 1,
            last_request_date = ?
            """,
            (user_id, today, today),
        )
        await conn.commit()


async def get_usage_for_user(table_name: str, user_id: int) -> dict | None:
    """(تعداد امروز, تاریخ آخرین درخواست) این کاربر برای یک فیچر — برای
    بخش «📊 مصرف امروز» تو پروفایل جستجوی ادمین (admin.py). None یعنی این
    کاربر تا الان اصلاً این فیچر رو امتحان نکرده. توجه: last_date را
    فراخواننده باید با امروز مقایسه کند — عدد count خودش خودکار صفر
    نمی‌شود مگر check_limit صدا زده شود (رجوع به منطق مشابه در آن تابع)."""
    _validate_table(table_name)
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            f"SELECT request_count, last_request_date FROM {table_name} WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
    if row is None:
        return None
    return {"count": row[0], "last_date": row[1]}


async def reset_all_usage_for_user(user_id: int) -> None:
    """شمارنده‌ی امروز هر ۴ فیچر مشترک (ai/ocr/quiz/jozve) را برای این
    کاربر صفر می‌کند — دکمه‌ی «🔄 ریست محدودیت‌های امروز» تو پروفایل
    جستجوی ادمین، برای پشتیبانی («سقفم پر شده، یه درخواست دیگه امروز
    بده»). STT اینجا نیست، جدول/منطق کاملاً جداگونه‌ای دارد — رجوع به
    stt_usage_repository.reset_usage_for_user که admin.py جدا صدا می‌زند."""
    async with app_connection.get_connection() as conn:
        for table in _ALLOWED_TABLES:
            await conn.execute(f"UPDATE {table} SET request_count = 0 WHERE user_id = ?", (user_id,))
        await conn.commit()
