# src/bme_bot/handlers/admin_users.py
#
# جستجو، مشاهده‌ی پروفایل، بن/آنبن و ریست مصرف روزانه‌ی کاربران از پنل ادمین.
# ConversationHandler این workflow در همین ماژول تعریف می‌شود.

import logging
from datetime import datetime, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

from ..db import (
    admin_actions_repository,
    feature_limits_repository,
    stt_usage_repository,
    usage_limit_helper,
    users_repository,
)
from ..utils.admin import is_admin
from ..utils.button_style import DANGER, SUCCESS, styled_button
from ..utils.date_time_entity import date_time_entity
from ..utils.operation_manager import cancel_managed_user_operation
from .admin_common import (
    CONVERSATION_TIMEOUT_SECONDS as _CONVERSATION_TIMEOUT_SECONDS,
    NOT_ADMIN_MESSAGE as _NOT_ADMIN_MESSAGE,
)
from .admin_health import _FEATURE_DISPLAY_NAMES

logger = logging.getLogger(__name__)

SEARCH_AWAITING_QUERY = "admin_search_awaiting_query"


# ============================== جستجو + بن/آنبن کاربر ==============================

def _parse_stored_utc(value: str):
    """رشته‌ی ذخیره‌شده در users_repository.py (فرمت %Y-%m-%d %H:%M:%S،
    همیشه UTC — رجوع به users_repository._utc_now_str) را به یک datetime
    واقعاً timezone-aware تبدیل می‌کند. روی هر فرمت غیرمنتظره (داده‌ی خیلی
    قدیمی یا دستکاری‌شده) None برمی‌گرداند تا فراخواننده به متن ساده
    برگردد، نه این‌که کل پیام پروفایل با خطا شکست بخورد."""
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


_USAGE_TABLE_BY_FEATURE = {"ai": "ai_usage", "ocr": "ocr_usage", "quiz": "quiz_usage", "jozve": "jozve_usage"}


async def _format_usage_summary(user_id: int) -> str:
    """خلاصه‌ی مصرف *امروز* این کاربر از هر ۵ فیچر، در برابر سقف روزانه‌ی
    فعلی — برای پشتیبانی («چرا نمی‌تونم ازش استفاده کنم؟ / سقفم پر شده؟»)
    خیلی به‌درد می‌خوره؛ قبلاً پروفایل جستجوی ادمین فقط شناسه/یوزرنیم/
    وضعیت عضویت/بن رو نشون می‌داد، هیچ‌جا مصرف واقعی این کاربر دیده
    نمی‌شد. count-محور (ai/ocr/quiz/jozve، هر ۴ با یک مخزن مشترک) و
    ثانیه-محور (stt، مخزن کاملاً جدا — رجوع به کامنت بالای
    stt_usage_repository.py) جدا خونده می‌شن.

    last_date را با امروز مقایسه می‌کنیم چون request_count خودش خودکار
    صفر نمی‌شه — فقط وقتی check_limit/check_stt_limit واقعاً صدا زده بشه
    (دفعه‌ی بعدی که کاربر از اون فیچر استفاده کنه) ریست می‌شه؛ همون منطقی
    که خودِ آن توابع برای «روز عوض شده یا نه» دارند، اینجا هم باید تکرار
    بشه، وگرنه عدد دیروز به‌اشتباه «امروز» نشون داده می‌شه."""
    # Match quota accounting: the business day is defined in Tehran, not UTC.
    today = usage_limit_helper.get_usage_date()
    lines = ["📊 مصرف امروز:"]

    for feature, table in _USAGE_TABLE_BY_FEATURE.items():
        display = _FEATURE_DISPLAY_NAMES[feature]
        daily_limit, _, _ = await feature_limits_repository.get_limit(feature)
        row = await usage_limit_helper.get_usage_for_user(table, user_id)
        count = row["count"] if row and row["last_date"] == today else 0
        lines.append(f"{display}: {count} / {daily_limit}")

    stt_limit_seconds, _, _ = await feature_limits_repository.get_limit("stt")
    stt_row = await stt_usage_repository.get_usage_for_user(user_id)
    stt_seconds = stt_row["seconds"] if stt_row and stt_row["last_date"] == today else 0
    lines.append(
        f"{_FEATURE_DISPLAY_NAMES['stt']}: {stt_seconds // 60} از {stt_limit_seconds // 60} دقیقه"
    )

    return "\n".join(lines)


async def _format_profile(profile: dict) -> tuple[str, list]:
    """متن پروفایل + لیست MessageEntity های date_time برای تاریخ عضویت و
    آخرین فعالیت — کلاینت تلگرام خودش این‌ها را با تایم‌زون محلی کاربر
    نمایش می‌دهد، به‌جای رشته‌ی خام UTC. اگر مقدار خام قابل‌پارس نبود
    (یا اصلاً وجود نداشت)، همان‌طور که قبلاً بود به‌صورت متن ساده می‌ماند —
    entity برایش ساخته نمی‌شود، نه این‌که پیام را بشکند.

    async شد تا خلاصه‌ی مصرف (_format_usage_summary، چند کوئری دیتابیس)
    هم به همین متن اضافه بشه — بعد از ساخته‌شدن entityهای تاریخ، پس آفست
    اون‌ها با این افزودن به‌هم نمی‌خوره."""
    status = "🚫 مسدود" if profile["is_banned"] else "✅ فعال"
    username = f"@{profile['username']}" if profile["username"] else "—"

    header = f"👤 کاربر {profile['user_id']}\n"
    username_line = f"نام‌کاربری: {username}\n"
    status_line = f"وضعیت: {status}\n"
    joined_prefix = "تاریخ عضویت: "
    last_seen_prefix = "\nآخرین فعالیت: "

    entities = []

    joined_raw = profile["joined_at"]
    joined_dt = _parse_stored_utc(joined_raw) if joined_raw else None
    joined_text = joined_raw if joined_raw else "نامشخص"
    preceding = header + username_line + status_line + joined_prefix
    if joined_dt:
        entities.append(date_time_entity(preceding, joined_text, joined_dt))

    last_seen_raw = profile["last_seen_at"]
    last_seen_dt = _parse_stored_utc(last_seen_raw) if last_seen_raw else None
    last_seen_text = last_seen_raw if last_seen_raw else "نامشخص"
    preceding_for_last_seen = preceding + joined_text + last_seen_prefix
    if last_seen_dt:
        entities.append(date_time_entity(preceding_for_last_seen, last_seen_text, last_seen_dt))

    usage_text = await _format_usage_summary(profile["user_id"])
    text = (
        f"{header}{username_line}{status_line}{joined_prefix}{joined_text}"
        f"{last_seen_prefix}{last_seen_text}\n\n{usage_text}"
    )
    return text, entities


def _profile_markup(profile: dict) -> InlineKeyboardMarkup:
    if profile["is_banned"]:
        ban_button = styled_button(
            "✅ رفع مسدودی", SUCCESS, callback_data=f"admin_toggle_ban:{profile['user_id']}:unban"
        )
    else:
        ban_button = styled_button(
            "🚫 مسدود کردن", DANGER, callback_data=f"admin_toggle_ban:{profile['user_id']}:ban"
        )
    return InlineKeyboardMarkup([
        [ban_button],
        [InlineKeyboardButton(
            "🔄 ریست محدودیت‌های امروز", callback_data=f"admin_reset_usage:{profile['user_id']}",
        )],
        [InlineKeyboardButton("🏁 پایان جستجو", callback_data="admin_search_end")],
    ])


async def start_user_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer(_NOT_ADMIN_MESSAGE, show_alert=True)
        return ConversationHandler.END

    await query.answer()
    await query.edit_message_text(
        "شناسه‌ی عددی (user_id) یا نام‌کاربری فرد موردنظر را بفرستید.\n"
        "برای پایان، /cancel را بفرستید."
    )
    return SEARCH_AWAITING_QUERY


async def receive_search_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    results = await users_repository.search_user(update.message.text)

    if not results:
        await update.message.reply_text("کاربری با این مشخصات پیدا نشد. دوباره امتحان کنید یا /cancel بزنید.")
        return SEARCH_AWAITING_QUERY

    if len(results) > 1:
        lines = "\n".join(f"• {u['user_id']} — @{u['username'] or '—'}" for u in results)
        await update.message.reply_text(
            f"{len(results)} کاربر پیدا شد؛ لطفاً با شناسه‌ی دقیق‌تری جستجو کنید:\n{lines}"
        )
        return SEARCH_AWAITING_QUERY

    profile = results[0]
    text, entities = await _format_profile(profile)
    await update.message.reply_text(text, entities=entities, reply_markup=_profile_markup(profile))
    return SEARCH_AWAITING_QUERY


async def toggle_ban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    admin_user = update.effective_user
    if not admin_user or not is_admin(admin_user.id):
        await query.answer(_NOT_ADMIN_MESSAGE, show_alert=True)
        return SEARCH_AWAITING_QUERY

    _, target_user_id_str, new_state = query.data.split(":")
    target_user_id = int(target_user_id_str)
    banned = new_state == "ban"

    # دروازه‌ی سراسری (global_gate.py) بن را حتی روی /admin هم اعمال می‌کند —
    # یعنی اگر یک ادمین دیگری را بن کند، آن ادمین کاملاً از خودِ ربات (از جمله
    # /admin برای رفع‌بن خودش) قفل می‌شود، بدون هیچ راه بازگشتی جز دسترسی
    # مستقیم به دیتابیس. برای جلوگیری از این قفل‌شدگی، بن‌کردن یک ادمین دیگر
    # اینجا صراحتاً رد می‌شود.
    if banned and is_admin(target_user_id):
        await query.answer("نمی‌توانید یک ادمین دیگر را مسدود کنید.", show_alert=True)
        return SEARCH_AWAITING_QUERY

    await users_repository.set_banned(target_user_id, banned)
    await admin_actions_repository.log_action(
        admin_user.id, "ban_user" if banned else "unban_user", target=str(target_user_id)
    )
    await query.answer("✅ انجام شد.")

    refreshed = await users_repository.search_user(str(target_user_id))
    if refreshed:
        text, entities = await _format_profile(refreshed[0])
        await query.edit_message_text(text, entities=entities, reply_markup=_profile_markup(refreshed[0]))
    return SEARCH_AWAITING_QUERY


async def reset_user_usage(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دکمه‌ی «🔄 ریست محدودیت‌های امروز» تو پروفایل جستجوی ادمین — شمارنده‌ی
    امروز هر ۵ فیچر رو برای همین یک کاربر صفر می‌کنه (بدون دست‌زدن به سقف
    سراسری همه‌ی کاربران، که از قبل با «🎚 محدودیت‌ها» قابل‌تغییره). برای
    پشتیبانی («سقفم پر شده، می‌شه یه درخواست دیگه امروز بدید؟») است."""
    query = update.callback_query
    admin_user = update.effective_user
    if not admin_user or not is_admin(admin_user.id):
        await query.answer(_NOT_ADMIN_MESSAGE, show_alert=True)
        return SEARCH_AWAITING_QUERY

    target_user_id = int(query.data.split(":")[1])
    await usage_limit_helper.reset_all_usage_for_user(target_user_id)
    await stt_usage_repository.reset_usage_for_user(target_user_id)
    await admin_actions_repository.log_action(admin_user.id, "reset_user_usage", target=str(target_user_id))
    await query.answer("✅ محدودیت‌های امروز این کاربر ریست شد.")

    refreshed = await users_repository.search_user(str(target_user_id))
    if refreshed:
        text, entities = await _format_profile(refreshed[0])
        await query.edit_message_text(text, entities=entities, reply_markup=_profile_markup(refreshed[0]))
    return SEARCH_AWAITING_QUERY


async def end_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await cancel_managed_user_operation(update, context)

    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text("پایان جستجو.")
    else:
        await update.effective_message.reply_text("پایان جستجو.")
    return ConversationHandler.END


async def remind_text_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """اگر ادمین حین جستجو چیزی غیر از متن بفرستد (عکس، استیکر، ...)،
    ConversationHandler آن را ادعا نمی‌کند و بدون این هندلر آپدیت بی‌صدا به
    هندلر بعدی (مثلاً OCR) سُر می‌خورد — بدون هیچ بازخوردی به ادمین. مثل
    remind_photo_needed در Broadcast، یک یادآوری صریح نشان داده می‌شود."""
    await update.message.reply_text("لطفاً یک شناسه‌ی عددی یا نام‌کاربری متنی بفرستید یا /cancel را بزنید.")
    return SEARCH_AWAITING_QUERY


async def handle_search_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """وقتی جستجوی کاربر بدون فعالیت به conversation_timeout برسد.

    آخرین updateای که PTB اینجا پاس می‌دهد می‌تواند پیام متنی *یا* callback
    query باشد (رفتار داخلی ConversationHandler._trigger_timeout) — به
    همین دلیل عمداً از reply_text/edit_message_text استفاده نشده (که فقط
    روی یکی از این دو نوع update کار می‌کند)، بلکه از effective_chat +
    context.bot.send_message که روی هر دو یکسان کار می‌کند."""
    if update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⏳ زمان جستجو تمام شد. برای شروع دوباره /admin را بزنید.",
        )


user_search_conversation = ConversationHandler(
    entry_points=[CallbackQueryHandler(start_user_search, pattern="^admin_users_search_start$")],
    states={
        SEARCH_AWAITING_QUERY: [
            CallbackQueryHandler(toggle_ban, pattern=r"^admin_toggle_ban:\d+:(ban|unban)$"),
            CallbackQueryHandler(reset_user_usage, pattern=r"^admin_reset_usage:\d+$"),
            CallbackQueryHandler(end_search, pattern="^admin_search_end$"),
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_search_query),
            MessageHandler(~filters.COMMAND, remind_text_needed),
        ],
        ConversationHandler.TIMEOUT: [TypeHandler(Update, handle_search_timeout)],
    },
    fallbacks=[CommandHandler("cancel", end_search)],
    conversation_timeout=_CONVERSATION_TIMEOUT_SECONDS,
    name="admin_user_search",
)
