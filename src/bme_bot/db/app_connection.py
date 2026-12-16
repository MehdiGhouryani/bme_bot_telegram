# src/bme_bot/db/app_connection.py
#
# اتصال مستقل و async-safe به users.db (کاربران + محدودیت استفاده از AI).
# این دیتابیس عمداً کاملاً از medical_device.db جدا نگه داشته می‌شود؛ به همین
# دلیل یک ماژول اتصال اختصاصی برای هرکدام وجود دارد (این فایل برای users.db،
# و equipment_connection.py برای medical_device.db).
#
# استفاده از aiosqlite (نه sqlite3 استاندارد/sync) برای این‌که کوئری‌ها حلقه‌ی
# رویداد async را در طول اجرا مسدود نکنند.
#
# get_connection از _connection_factory.py می‌آید تا کد باز/بستن اتصال با
# equipment_connection.py تکرار نشود؛ خودِ دیتابیس همچنان کاملاً جدا و مستقل
# است.

import aiosqlite

from ._connection_factory import make_connection_getter
from .. import config

get_connection = make_connection_getter(
    lambda: config.USERS_DB_PATH, wal=True, foreign_keys=True,
)


async def _apply_column_migration(conn, statement: str) -> None:
    """Apply an additive schema migration; ignore only an already-present column.

    SQLite also raises OperationalError for locking, I/O, permission, and
    corruption problems. Those must abort startup instead of leaving a
    partially migrated users database that fails later during normal traffic.
    """
    try:
        await conn.execute(statement)
    except aiosqlite.OperationalError as exc:
        if "duplicate column name" not in str(exc).casefold():
            raise


async def setup_users_database():
    """Create users.db tables and apply additive schema migrations.

    Includes per-feature usage, the atomic usage_reservations ledger, limits,
    admin metadata, settings, and error records.
    """
    async with get_connection() as conn:
        await conn.execute('''CREATE TABLE IF NOT EXISTS users
                          (user_id INTEGER PRIMARY KEY,
                           username TEXT,
                           chat_id TEXT)''')
        await conn.execute('''CREATE TABLE IF NOT EXISTS ai_usage
                          (user_id INTEGER PRIMARY KEY,
                           request_count INTEGER DEFAULT 0,
                           last_request_date TEXT)''')
        # جدول مستقل محدودیت OCR — عیناً همان شکل ai_usage، جدول جدا چون
        # سقف روزانه/معنای مصرف این دو فیچر متفاوت است (db/ocr_usage_repository.py).
        await conn.execute('''CREATE TABLE IF NOT EXISTS ocr_usage
                          (user_id INTEGER PRIMARY KEY,
                           request_count INTEGER DEFAULT 0,
                           last_request_date TEXT,
                           last_request_timestamp INTEGER DEFAULT 0)''')

        # جدول مستقل محدودیت STT (تبدیل ویس به متن) — عیناً همان شکل
        # ocr_usage، جدول جدا چون این دو فیچر معنای مصرف و سقف متفاوتی
        # دارند (db/stt_usage_repository.py).
        await conn.execute('''CREATE TABLE IF NOT EXISTS stt_usage
                          (user_id INTEGER PRIMARY KEY,
                           request_count INTEGER DEFAULT 0,
                           last_request_date TEXT,
                           last_request_timestamp INTEGER DEFAULT 0)''')

        # جدول مستقل محدودیت کوییز از متن (db/quiz_usage_repository.py).
        await conn.execute('''CREATE TABLE IF NOT EXISTS quiz_usage
                          (user_id INTEGER PRIMARY KEY,
                           request_count INTEGER DEFAULT 0,
                           last_request_date TEXT,
                           last_request_timestamp INTEGER DEFAULT 0)''')

        # جدول مستقل محدودیت ویس‌استاد-به-جزوه، عمداً سقف پایین‌تر
        # (db/jozve_usage_repository.py — دلیل کامل همان‌جا مستند شده).
        await conn.execute('''CREATE TABLE IF NOT EXISTS jozve_usage
                          (user_id INTEGER PRIMARY KEY,
                           request_count INTEGER DEFAULT 0,
                           last_request_date TEXT,
                           last_request_timestamp INTEGER DEFAULT 0)''')

        # Reservation ledger for atomic daily quota enforcement. Pending
        # operations count against limits; only successful operations become
        # part of the visible request_count.
        await conn.execute('''CREATE TABLE IF NOT EXISTS usage_reservations
                          (reservation_id TEXT PRIMARY KEY,
                           feature_name TEXT NOT NULL,
                           table_name TEXT NOT NULL,
                           user_id INTEGER NOT NULL,
                           usage_date TEXT NOT NULL,
                           amount INTEGER NOT NULL CHECK (amount > 0),
                           reserved_at INTEGER NOT NULL,
                           status TEXT NOT NULL DEFAULT 'reserved'
                               CHECK (status IN ('reserved', 'committed', 'released', 'expired')))''')
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_usage_reservations_lookup "
            "ON usage_reservations(feature_name, user_id, usage_date, status)"
        )
        # reserve_usage sweeps stale reservations and prunes old settled rows
        # on every admission. Index the age column so those maintenance queries
        # do not scan the full ledger as its retained history grows.
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_usage_reservations_reserved_at "
            "ON usage_reservations(reserved_at)"
        )

        # منبع واحد سقف روزانه/کول‌داون هر فیچر، قابل‌تغییر از پنل ادمین
        # (db/feature_limits_repository.py). unit فقط برای stt برابر
        # 'seconds' است (بقیه 'count') — سقف STT بر مبنای مجموع مدت صدای
        # پردازش‌شده است، نه تعداد فایل.
        await conn.execute('''CREATE TABLE IF NOT EXISTS feature_limits
                          (feature_name TEXT PRIMARY KEY,
                           daily_limit INTEGER NOT NULL,
                           cooldown_seconds INTEGER NOT NULL,
                           unit TEXT NOT NULL DEFAULT 'count')''')
        # seed اولیه با INSERT OR IGNORE — اگر ادمین قبلاً از پنل مقداری را
        # عوض کرده، این‌جا هرگز رویش نوشته نمی‌شود (فقط ردیف نبود را پر می‌کند).
        for feature_name, daily_limit, cooldown_seconds, unit in (
            ("ai", 5, 60, "count"),
            ("ocr", 5, 60, "count"),
            ("stt", 300, 60, "seconds"),
            ("quiz", 5, 60, "count"),
            ("jozve", 1, 120, "count"),
        ):
            await conn.execute(
                "INSERT OR IGNORE INTO feature_limits "
                "(feature_name, daily_limit, cooldown_seconds, unit) VALUES (?, ?, ?, ?)",
                (feature_name, daily_limit, cooldown_seconds, unit),
            )

        # زیرساخت پنل ادمین.
        # feature_usage — یک ردیف به‌ازای هر تعامل مهم کاربر با یک بخش از ربات
        # (منبع خام برای بخش «آمار» پنل ادمین). detail برای جزئیات اختیاری است
        # (مثلاً کدام لایه‌ی AI/OCR پاسخ داد).
        await conn.execute('''CREATE TABLE IF NOT EXISTS feature_usage
                          (id INTEGER PRIMARY KEY AUTOINCREMENT,
                           user_id INTEGER NOT NULL,
                           feature TEXT NOT NULL,
                           detail TEXT,
                           timestamp TEXT NOT NULL)''')
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_feature_usage_feature ON feature_usage(feature)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_feature_usage_timestamp ON feature_usage(timestamp)"
        )
        # The admin health view filters by feature + time window and groups by detail.
        # This covering index avoids a full feature-history scan for each dashboard refresh.
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_feature_usage_feature_timestamp_detail "
            "ON feature_usage(feature, timestamp, detail)"
        )

        # admin_actions — لاگ اقدامات حساس ادمین (بن/آنبن، ارسال Broadcast) —
        # محافظت در برابر خطای انسانی (نه فقط ردیابی) است.
        await conn.execute('''CREATE TABLE IF NOT EXISTS admin_actions
                          (id INTEGER PRIMARY KEY AUTOINCREMENT,
                           admin_id INTEGER NOT NULL,
                           action TEXT NOT NULL,
                           target TEXT,
                           timestamp TEXT NOT NULL)''')

        # admins — ادمین‌های اضافه‌شده از داخل خودِ بات توسط ادمین اصلی
        # (config.MAIN_ADMIN_CHAT_ID)، مکمل فهرست استاتیک config.ADMIN_CHAT_ID
        # (که فقط با ویرایش .env + ریستارت عوض می‌شه). جزئیات کامل طراحی و
        # چرایی cache حافظه‌ای مجزا در utils/admin.py مستند شده.
        await conn.execute('''CREATE TABLE IF NOT EXISTS admins
                          (user_id INTEGER PRIMARY KEY,
                           added_by INTEGER NOT NULL,
                           added_at TEXT NOT NULL)''')

        # bot_settings — منبع واحد و عمومی (key→value) برای تنظیمات ساده‌ی
        # قابل‌تغییر از پنل ادمین بدون نیاز به دیپلوی مجدد (اولین مصرف‌کننده:
        # فعال/غیرفعال و متن خوشامدگویی اعضای جدید گروه — db/settings_repository.py).
        # عمداً عمومی (نه یک جدول اختصاصی مثل feature_limits) چون شکل
        # «فعال/غیرفعال + یک متن» با هیچ جدول موجودی هم‌شکل نیست، و تنظیمات
        # مشابه بعدی (مثلاً حالت «در حال به‌روزرسانی» که هنوز در تاریخچه‌ی
        # پروژه تصمیم‌گیری نشده) بدون نیاز به جدول/repository جدید همین‌جا جا
        # می‌گیرند.
        await conn.execute('''CREATE TABLE IF NOT EXISTS bot_settings
                          (key TEXT PRIMARY KEY,
                           value TEXT NOT NULL)''')

        # error_log — یک ردیف به‌ازای هر باگِ *یکتا* (اثرانگشت)، نه هر
        # رخداد — رجوع به db/error_log_repository.py و
        # utils/error_fingerprint.py برای طراحی کامل.
        await conn.execute('''CREATE TABLE IF NOT EXISTS error_log
                          (fingerprint TEXT PRIMARY KEY,
                           exception_type TEXT NOT NULL,
                           location TEXT NOT NULL,
                           count INTEGER NOT NULL DEFAULT 1,
                           first_seen TEXT NOT NULL,
                           last_seen TEXT NOT NULL,
                           sample_traceback TEXT NOT NULL)''')

        # Daily, content-free AI token aggregates (no prompt, answer, or user IDs).
        await conn.execute('''CREATE TABLE IF NOT EXISTS ai_token_usage_daily
                          (usage_date TEXT NOT NULL, feature TEXT NOT NULL, model TEXT NOT NULL,
                           request_count INTEGER NOT NULL DEFAULT 0,
                           prompt_tokens INTEGER NOT NULL DEFAULT 0,
                           completion_tokens INTEGER NOT NULL DEFAULT 0,
                           total_tokens INTEGER NOT NULL DEFAULT 0,
                           usage_missing_count INTEGER NOT NULL DEFAULT 0,
                           truncated_count INTEGER NOT NULL DEFAULT 0,
                           updated_at TEXT NOT NULL,
                           PRIMARY KEY (usage_date, feature, model))''')

        # ستون‌های جدید (اگر قبلاً اضافه نشده) — عیناً همان الگوی last_request_timestamp
        for alter_statement in (
            "ALTER TABLE ai_usage ADD COLUMN last_request_timestamp INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN is_banned INTEGER DEFAULT 0",
            "ALTER TABLE users ADD COLUMN joined_at TEXT",
            "ALTER TABLE users ADD COLUMN last_seen_at TEXT",
            "ALTER TABLE admin_actions ADD COLUMN operation_id TEXT",
        ):
            await _apply_column_migration(conn, alter_statement)

        # A partial unique index makes outbox replay safe while allowing
        # historical admin_actions rows to keep NULL operation_id.
        await conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_admin_actions_operation_id "
            "ON admin_actions(operation_id) WHERE operation_id IS NOT NULL"
        )

        await conn.commit()
