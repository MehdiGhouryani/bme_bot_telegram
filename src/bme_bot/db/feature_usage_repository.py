# src/bme_bot/db/feature_usage_repository.py
#
# ثبت و تجمیع تعاملات کاربران با بخش‌های مختلف ربات — منبع خام بخش «آمار»
# پنل ادمین. عمداً فقط نام فیچر + جزئیات کوتاه اختیاری (مثلاً کدام لایه‌ی
# AI/OCR پاسخ داد) ذخیره می‌شود — به دلایل حریم خصوصی، هرگز متن کامل
# سوال/نتیجه‌ی OCR کاربر اینجا ذخیره نمی‌شود.

import logging
from datetime import datetime, timezone

from . import app_connection

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    """زمان فعلی UTC، هم‌فرمت با خروجی SQLite datetime() — رفع باگ مقایسه‌ی
    فرمت که در db/users_repository.py._now_iso به‌طور کامل مستند شده؛ همان
    دلیل اینجا هم صدق می‌کند چون get_feature_counts/get_detail_breakdown
    عیناً همان الگوی `timestamp >= datetime('now', ?)` را دارند."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


async def log_usage(user_id: int, feature: str, detail: str = None):
    """یک تعامل را به‌صورت best-effort ثبت می‌کند.

    خطای ثبت آمار نباید جریان اصلی هندلر (مثلاً پاسخ AI به کاربر) را متوقف
    کند؛ بااین‌حال شکست باید بدون ثبت شناسه/محتوای کاربر در لاگ قابل‌مشاهده
    باشد تا خرابی پایگاه‌داده بی‌صدا از دید ادمین پنهان نماند.
    """
    try:
        async with app_connection.get_connection() as conn:
            await conn.execute(
                "INSERT INTO feature_usage (user_id, feature, detail, timestamp) VALUES (?, ?, ?, ?)",
                (user_id, feature, detail, _now_iso()),
            )
            await conn.commit()
    except Exception as exc:
        # این اطلاعات صرفاً telemetry است؛ شکست آن نباید کاربر را متاثر کند.
        # فقط نام قابلیت و نوع خطا ثبت می‌شود، نه user_id یا detail خصوصی.
        logger.warning(
            "feature usage tracking failed feature=%s error_type=%s",
            feature,
            type(exc).__name__,
        )


async def get_feature_counts(days: int = None) -> dict:
    """تعداد تعامل هر فیچر را برمی‌گرداند (برای «پربازدیدترین بخش‌ها»).
    days=None یعنی کل تاریخچه؛ در غیر این صورت فقط N روز اخیر."""
    async with app_connection.get_connection() as conn:
        if days is None:
            sql = "SELECT feature, COUNT(*) FROM feature_usage GROUP BY feature ORDER BY COUNT(*) DESC"
            params = ()
        else:
            sql = (
                "SELECT feature, COUNT(*) FROM feature_usage "
                "WHERE timestamp >= datetime('now', ?) GROUP BY feature ORDER BY COUNT(*) DESC"
            )
            params = (f"-{days} days",)

        async with conn.execute(sql, params) as cursor:
            rows = await cursor.fetchall()

    return {feature: count for feature, count in rows}



async def get_detail_breakdowns(
    features: list[str], days: int = None,
) -> dict[str, dict]:
    """Fetch detail counts for several features with one read connection/query.

    The admin health screens need the same aggregation for multiple features.
    A single grouped query avoids opening a connection and scanning the usage
    table once per feature.
    """
    if not isinstance(features, (list, tuple)):
        raise TypeError("features must be a list or tuple of feature names")
    if any(not isinstance(feature, str) or not feature.strip() for feature in features):
        raise ValueError("features must contain non-empty strings")
    if days is not None and (
        not isinstance(days, int) or isinstance(days, bool) or days < 0
    ):
        raise ValueError("days must be a non-negative integer or None")

    unique_features = tuple(dict.fromkeys(features))
    if not unique_features:
        return {}

    placeholders = ", ".join("?" for _ in unique_features)
    sql = (
        "SELECT feature, detail, COUNT(*) FROM feature_usage "
        f"WHERE feature IN ({placeholders}) AND detail IS NOT NULL"
    )
    params: tuple = unique_features
    if days is not None:
        sql += " AND timestamp >= datetime('now', ?)"
        params += (f"-{days} days",)
    sql += " GROUP BY feature, detail ORDER BY feature, COUNT(*) DESC"

    async with app_connection.get_connection() as conn:
        async with conn.execute(sql, params) as cursor:
            rows = await cursor.fetchall()

    result = {feature: {} for feature in unique_features}
    for feature, detail, count in rows:
        result[feature][detail] = count
    return result


async def get_detail_breakdown(feature: str, days: int = None) -> dict:
    """تفکیک مقدار detail برای یک فیچر خاص (مثلاً کدام لایه‌ی AI/OCR چند بار
    پاسخ داده) — برای بخش «سلامت سیستم» پنل ادمین."""
    async with app_connection.get_connection() as conn:
        if days is None:
            sql = (
                "SELECT detail, COUNT(*) FROM feature_usage "
                "WHERE feature = ? AND detail IS NOT NULL GROUP BY detail ORDER BY COUNT(*) DESC"
            )
            params = (feature,)
        else:
            sql = (
                "SELECT detail, COUNT(*) FROM feature_usage "
                "WHERE feature = ? AND detail IS NOT NULL AND timestamp >= datetime('now', ?) "
                "GROUP BY detail ORDER BY COUNT(*) DESC"
            )
            params = (feature, f"-{days} days")

        async with conn.execute(sql, params) as cursor:
            rows = await cursor.fetchall()

    return {detail: count for detail, count in rows}
