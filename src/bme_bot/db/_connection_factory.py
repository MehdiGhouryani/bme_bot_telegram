# src/bme_bot/db/_connection_factory.py
#
# کارخانه‌ی مشترک برای ساخت تابع get_connection() یک دیتابیس aiosqlite.
#
# چرا این فایل جدا اضافه شد؟
# app_connection.py و equipment_connection.py هرکدام دقیقاً همین الگو (باز کردن
# اتصال aiosqlite + finally بستن آن) را با فقط تفاوت مسیر فایل تکرار می‌کردند.
# این ماژول آن کد تکراری را یک‌بار می‌نویسد؛ دو
# دیتابیس همچنان کاملاً جدا می‌مانند (فایل‌های متفاوت، ماژول‌های متفاوت، هرکدام
# با متغیر پیکربندی مسیر خودشان) — فقط خودِ «باز/بستن اتصال» مشترک شده، نه
# دیتابیس‌ها یا داده‌های‌شان.
#
# نام این فایل با _ شروع می‌شود چون یک جزئیات پیاده‌سازی داخلی پکیج db است، نه
# چیزی که handlers/services مستقیماً از آن import کنند (آن‌ها همچنان از
# app_connection.get_connection() / equipment_connection.get_connection()
# استفاده می‌کنند — امضای بیرونی این دو ماژول تغییری نکرده است).

import asyncio
import logging
import os
import weakref
from urllib.parse import quote
from contextlib import asynccontextmanager
from typing import Callable

import aiosqlite

logger = logging.getLogger(__name__)

# مدت انتظار روی قفل SQLite قبل از خطای "database is locked". پیش‌فرض خودِ
# sqlite3 پایتون ۵ ثانیه است؛ این‌جا صریح و کمی بلندتر گذاشته شد تا هنگام
# هم‌زمانی گروه + چت خصوصی (+ broadcast/job روزانه) به‌جای خطا، کمی صبر شود.
_BUSY_TIMEOUT_SECONDS = 10.0

# مسیرهایی که WAL برایشان در این پردازش فعال شده. فعال‌سازی اولیه باید
# برای هر مسیر سریالی باشد: چند اتصال هم‌زمانِ اولین بار ممکن است همگی
# هم‌زمان PRAGMA journal_mode=WAL را اجرا کنند و روی SQLite خطای locked بدهند.
# Lockها به event loop وابسته‌اند، اما set مسیرها process-wide باقی می‌ماند؛
# وضعیت WAL پس از فعال‌سازی داخل خود فایل دیتابیس پایدار است.
_wal_enabled_paths: set[str] = set()
_wal_setup_locks: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _get_wal_setup_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _wal_setup_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _wal_setup_locks[loop] = lock
    return lock


def make_connection_getter(
    db_path_provider: Callable[[], str], *, wal: bool = False, must_exist: bool = False,
    foreign_keys: bool = False,
):
    """یک context manager async می‌سازد که هر بار فراخوانی، یک اتصال aiosqlite
    تازه به مسیر برگردانده‌شده از db_path_provider() باز و در پایان می‌بندد.

    db_path_provider یک تابع است (نه یک رشته‌ی مسیر ثابت) تا اگر مقدار
    config.USERS_DB_PATH/EQUIPMENT_DB_PATH در زمان اجرا تغییر کند (مثلاً در
    تست‌ها با monkeypatch)، هر اتصال جدید مسیر به‌روز را ببیند، نه مسیری که در
    لحظه‌ی import منجمد شده باشد.

    must_exist=True: از SQLite URI با mode=rw استفاده می‌کند؛ اگر فایل وجود
    نداشته باشد، اتصال شکست می‌خورد و هرگز دیتابیس خالی جدید ساخته نمی‌شود.

    wal=True: اولین اتصال به هر مسیر، journal_mode=WAL را فعال می‌کند تا
    خواننده‌ها نویسنده را بلاک نکنند (و برعکس). best-effort است: اگر SQLite
    فعال‌سازی را نپذیرد یا خطایی رخ دهد، هشدار ثبت می‌شود و اتصال با حالت
    موجود ادامه می‌دهد. توجه: در WAL کنار فایل .db فایل‌های -wal و -shm
    هم ساخته می‌شود؛ برای بکاپ باید از sqlite backup API (یا VACUUM INTO)
    استفاده کرد، نه کپی خام فقط خودِ .db در حین کار بات.
    """

    @asynccontextmanager
    async def get_connection():
        path = db_path_provider()
        if must_exist:
            # sqlite3.connect(path) silently creates a new empty database when
            # the configured file is missing. For reference data this is
            # dangerous: a typo or missing mount can look like an empty
            # catalogue. mode=rw refuses to create a replacement file.
            absolute_path = os.path.abspath(path)
            uri = f"file:{quote(absolute_path, safe='/')}?mode=rw"
            conn = await aiosqlite.connect(
                uri, uri=True, timeout=_BUSY_TIMEOUT_SECONDS,
            )
        else:
            conn = await aiosqlite.connect(path, timeout=_BUSY_TIMEOUT_SECONDS)
        try:
            # SQLite foreign-key enforcement is per connection, not per database file.
            if foreign_keys:
                await conn.execute("PRAGMA foreign_keys=ON")
            if wal and path not in _wal_enabled_paths:
                async with _get_wal_setup_lock():
                    # Re-check after acquiring the lock: another connection
                    # may have completed WAL initialization while we waited.
                    if path not in _wal_enabled_paths:
                        try:
                            async with conn.execute("PRAGMA journal_mode=WAL") as cursor:
                                row = await cursor.fetchone()
                            actual_mode = str(row[0]).casefold() if row else ""
                            if actual_mode == "wal":
                                _wal_enabled_paths.add(path)
                            else:
                                logger.warning(
                                    "could not enable WAL for %s: SQLite kept journal_mode=%s",
                                    path, actual_mode or "unknown",
                                )
                        except Exception as e:
                            logger.warning("could not enable WAL for %s: %s", path, e)
            yield conn
        finally:
            await conn.close()

    return get_connection
