# src/bme_bot/handlers/admin_health.py
#
# گزارش‌های سلامت و پایش سرویس‌های پنل ادمین.
# این ماژول فقط مسئول ساخت پیام‌های سلامت، آمار providerها و تست زنده سرویس‌هاست؛
# dispatch و مدیریت دسترسی callbackها در admin.py باقی می‌مانند.

import asyncio
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from ..db import error_log_repository, feature_usage_repository
from ..services import ai_service, ocr_service, stt_service

logger = logging.getLogger(__name__)


# اسم نمایشی فارسی هر فیچر تو پنل، تا متن خام feature_name (مثلاً "stt")
# مستقیم به ادمین نشون داده نشه.
_FEATURE_DISPLAY_NAMES = {
    "ai": "🤖 پرسش از AI",
    "ocr": "📸 تبدیل عکس به متن",
    "stt": "🎙 تبدیل ویس به متن",
    "quiz": "🧠 کوییز از متن",
    "jozve": "🎓 ویس استاد به جزوه",
}
# «quiz_random» عمداً به این دیکشنری اضافه نشده: این دیکشنری هم برای نام
# نمایشی «پربازدیدترین بخش‌ها» و هم — مهم‌تر — برای _format_usage_summary
# پایین‌تر استفاده می‌شود که فرض می‌کند هر کلید اینجا یک سقف روزانه‌ی
# متناظر در _USAGE_TABLE_BY_FEATURE دارد. چون «کوییز تصادفی» عمداً هیچ
# سقفی ندارد، اضافه‌کردنش اینجا (بدون افزودن به _USAGE_TABLE_BY_FEATURE هم)
# باعث AssertionError در تست‌های آن تابع می‌شد. در «پربازدیدترین بخش‌ها»،
# این فیچر مثل «faq»/«sensors»/«components» (که از قبل هم در این دیکشنری
# نیستند) با نام خام «quiz_random» نمایش داده می‌شود.


def _format_breakdown_section(title: str, breakdown: dict) -> list:
    """یک بخش «برچسب: تعداد (درصد)» می‌سازد — بین هر ۴ ترکیب فیچر/بازه در
    _format_health_message مشترک است تا فرمت‌شان یکی بماند."""
    lines = [title]
    total = sum(breakdown.values())
    if not breakdown:
        lines.append("(هنوز داده‌ای ثبت نشده)")
        return lines
    for detail, count in breakdown.items():
        percent = round(100 * count / total) if total else 0
        lines.append(f"• {detail}: {count} ({percent}%)")
    return lines


def _health_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📈 جزئیات کامل (۳۰ روز + شکست‌ها)", callback_data="admin_menu:health_details")],
        [InlineKeyboardButton("🩺 تست سرویس‌ها الان", callback_data="admin_menu:health_test")],
        [InlineKeyboardButton("🪲 خطاهای اخیر (فشرده)", callback_data="admin_menu:recent_errors")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_menu:main")],
    ])


def _health_details_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 بازگشت به سلامت سیستم", callback_data="admin_menu:health")],
    ])


async def _format_health_message() -> str:
    """نمای پیش‌فرض «سلامت سیستم» — سهم هر provider/مدل از هر ۵ فیچر
    (نه فقط AI/OCR) در ۷ روز اخیر. عمداً کوتاه نگه داشته شده (بدون بازه‌ی
    ۳۰ روزه، بدون بخش شکست‌ها — پشت دکمه‌ی «جزئیات کامل»ان) تا این پیام
    همیشه یه‌نگاهی و قابل‌اسکن بمونه.

    این دقیقاً همون فرمتیه (تفکیک provider/مدل، نه فقط تعداد کل) که اگه
    برای STT/کوییز/جزوه‌ساز هم از قبل فعال بود، خرابی کامل مدل
    gemini-2.5-flash رو (سهم ۰٪ از لایه‌ی اول، ۱۰۰٪ افتادن رو fallback)
    همون لحظه لو می‌داد — نه فقط از راه خوندن دستی لاگ production."""
    detail_breakdowns = await feature_usage_repository.get_detail_breakdowns(
        list(_FEATURE_DISPLAY_NAMES), days=7,
    )
    lines = ["🩺 سلامت سیستم (۷ روز اخیر)", ""]
    for feature, display in _FEATURE_DISPLAY_NAMES.items():
        breakdown = detail_breakdowns.get(feature, {})
        lines += _format_breakdown_section(display, breakdown)
        lines.append("")
    return "\n".join(lines).rstrip()


async def _format_health_details_message() -> str:
    """جزئیات کامل: هر ۵ فیچر، هم ۷ هم ۳۰ روز، هم موفق (به تفکیک
    provider/مدل) هم ناموفق (به تفکیک نوع خطا — feature_failure، رجوع به
    error_reporting._log_persistent_failure). بخش شکست‌ها فقط وقتی نشون
    داده می‌شه که واقعاً شکستی ثبت شده — برای این‌که حالت خوب (بدون خطا)
    این پیام رو با «بدون داده» های تکراری شلوغ نکنه."""
    lines = ["📈 جزئیات کامل سلامت سیستم", ""]
    _PERSIAN_DAYS = {7: "۷", 30: "۳۰"}  # همون قرارداد بقیه‌ی پیام‌های این فایل (اعداد فارسی برای بازه‌های ثابت)
    detail_features = [
        feature_name
        for feature in _FEATURE_DISPLAY_NAMES
        for feature_name in (feature, f"{feature}_failure")
    ]
    breakdowns_by_days = {
        days: await feature_usage_repository.get_detail_breakdowns(detail_features, days=days)
        for days in (7, 30)
    }
    for feature, display in _FEATURE_DISPLAY_NAMES.items():
        for days in (7, 30):
            days_fa = _PERSIAN_DAYS[days]
            success = breakdowns_by_days[days].get(feature, {})
            lines += _format_breakdown_section(f"{display} — {days_fa} روز اخیر", success)
            failure = breakdowns_by_days[days].get(f"{feature}_failure", {})
            if failure:
                lines.append("")
                lines += _format_breakdown_section(f"{display} — شکست‌ها ({days_fa} روز اخیر)", failure)
            lines.append("")
    return "\n".join(lines).rstrip()


async def _format_recent_errors_message() -> str:
    """نمای فشرده‌ی خطاهای غیرمنتظره — یک خط به‌ازای هر باگِ *یکتا*
    (رجوع به db/error_log_repository.py/utils/error_fingerprint.py)، نه
    هر رخداد. تعداد و آخرین‌بارِ دیده‌شدن هست، ولی خودِ traceback کامل
    عمداً این‌جا نیست — این نما برای یه‌نگاهِ سریع طراحی شده، نه دیباگ
    عمیق (اگه لازم شد، traceback نمونه‌ی هر اثرانگشت همین الان هم در خودِ
    فایل لاگ سرور موجوده، از همون سرچ با متن اثرانگشت)."""
    errors = await error_log_repository.get_recent_errors(limit=15)
    if not errors:
        return "🪲 خطاهای اخیر\n\nهیچ خطای غیرمنتظره‌ای ثبت نشده. 🎉"
    lines = ["🪲 خطاهای اخیر (فشرده — جدیدترین اول)", ""]
    for e in errors:
        last_line = (e["sample_traceback"].strip().splitlines() or [""])[-1][:120]
        # last_seen به دقت میکروثانیه ذخیره می‌شه (برای مرتب‌سازی درست —
        # رجوع به کامنت db/error_log_repository.record_error)، ولی برای
        # نمایش فشرده فقط تا دقیقه لازمه.
        last_seen_display = e["last_seen"][:16].replace("T", " ")
        lines.append(f"🔴 {e['exception_type']} — {e['count']}× (آخرین: {last_seen_display})")
        lines.append(f"   📍 {e['location']}")
        lines.append(f"   {last_line}")
        lines.append("")
    return "\n".join(lines).rstrip()


def _service_test_result_lines(results: list[tuple[str, bool | None, str]]) -> list[str]:
    lines = []
    for name, ok, message in results:
        icon = "⚪️" if ok is None else ("✅" if ok else "❌")
        lines.append(f"{icon} {name}: {message}")
    return lines


async def _format_service_test_message() -> str:
    """نتیجه‌ی زنده‌ی تست هر مدل/provider AI/OCR/STT، *مستقل از هم* (نه
    فقط تا اولین موفقیت مثل مسیر واقعی درخواست کاربر) — دکمه‌ی «🩺 تست
    سرویس‌ها الان» تو «🩺 سلامت سیستم». دقیقاً همون چیزیه که اگه از قبل
    بود، خرابی مدل gemini-2.5-flash (۴۰۴ روی *هر* درخواست، بی‌سروصدا
    افتادن رو fallback) رو با یه تست دستی همون لحظه لو می‌داد، نه فقط از
    راه خوندن دستی لاگ production چند روز بعد.

    ⚪️ یعنی provider اصلاً پیکربندی نشده (نه یه شکست واقعی) — کلید API‌اش
    تنظیم نیست، پس جدا از ✅/❌ نگه داشته شده تا با یه خطای واقعی قاطی
    نشه."""
    lines = ["🩺 نتیجه‌ی تست سرویس‌ها (همین الان)", "", "🤖 AI:"]
    lines += _service_test_result_lines(await ai_service.test_all_models())
    lines += ["", "📸 OCR:"]
    lines += _service_test_result_lines(await ocr_service.test_all_providers())
    lines += ["", "🎙 STT:"]
    lines += _service_test_result_lines(await stt_service.test_all_providers())
    return "\n".join(lines)


async def _run_admin_service_test(query) -> None:
    """Perform provider checks after the callback handler has returned."""
    await query.edit_message_text(
        "⏳ در حال تست همه‌ی مدل‌ها و provider ها... (چند ثانیه طول می‌کشه)"
    )
    try:
        result = await _format_service_test_message()
    except asyncio.CancelledError:
        try:
            await query.edit_message_text(
                "❌ تست سرویس‌ها لغو شد.",
                reply_markup=_health_details_markup(),
            )
        except Exception as cleanup_error:
            logger.debug(
                "admin service test cancellation notice failed type=%s",
                type(cleanup_error).__name__,
            )
        raise
    await query.edit_message_text(result, reply_markup=_health_details_markup())
