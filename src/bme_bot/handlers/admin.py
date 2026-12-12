# src/bme_bot/handlers/admin.py
#
# پنل ادمین (ترکیبی). جایگزین کامل دو تابع قدیمی
# (handle_user_count/handle_broadcast_post که با تطبیق متن دقیق دو رشته‌ی
# فارسی تایپی فعال می‌شدند و Broadcast هرگز واقعاً کار نمی‌کرد). نقطه‌ی ورود
# واحد: دستور /admin.
#
# جریان‌های چندمرحله‌ای (جستجوی کاربر+بن، Broadcast عکس+کپشن+تایید) با
# ConversationHandler رسمی PTB پیاده شده‌اند، نه پرچم دستی (که بقیه‌ی پروژه
# استفاده می‌کند) — این یک انحراف آگاهانه از سبک غالب پروژه است.
#
# *** نکته‌ی حیاتی برای ثبت در app.py ***
# دو ConversationHandler پایین (user_search_conversation, broadcast_conversation)
# باید در app.py *قبل* از CallbackQueryHandler(callback_handler) عمومی و *قبل*
# از MessageHandler(filters.PHOTO, ocr.handle_photo_message) ثبت شوند — وگرنه
# آن دو handler عمومی (که فیلترشان محدود نیست) زودتر آپدیت را می‌قاپند و
# entry point های این‌جا هرگز اجرا نمی‌شوند.

import logging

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

from .. import config
from ..db import (
    admin_actions_repository,
    admins_repository,
    feature_limits_repository,
    feature_usage_repository,
    users_repository,
)
from ..utils import admin as admin_utils
from ..utils.admin import is_admin, is_main_admin, notify_admins
from ..utils.operation_manager import (
    cancel_managed_user_operation,
    dispatch_user_operation,
)
from ..utils.date_time_entity import date_time_entity
from .admin_common import (
    CONVERSATION_TIMEOUT_SECONDS as _CONVERSATION_TIMEOUT_SECONDS,
    NOT_ADMIN_MESSAGE as _NOT_ADMIN_MESSAGE,
)
from .admin_users import (
    SEARCH_AWAITING_QUERY,
    _USAGE_TABLE_BY_FEATURE,
    _parse_stored_utc,
    _format_usage_summary,
    _format_profile,
    _profile_markup,
    start_user_search,
    receive_search_query,
    toggle_ban,
    reset_user_usage,
    end_search,
    remind_text_needed,
    handle_search_timeout,
    user_search_conversation,
)
from .admin_limits import (
    LIMITS_AWAITING_VALUE,
    _format_limits_message,
    _limits_submenu_markup,
    start_limit_edit,
    receive_limit_value,
    cancel_limit_edit,
    handle_limits_edit_timeout,
    limits_edit_conversation,
)
from .admin_broadcast import (
    BROADCAST_AWAITING_PHOTO,
    BROADCAST_AWAITING_CONFIRMATION,
    _BROADCAST_THROTTLE_SECONDS,
    start_broadcast,
    receive_broadcast_photo,
    remind_photo_needed,
    cancel_broadcast,
    _broadcast_worker,
    confirm_and_send_broadcast,
    handle_broadcast_timeout,
    broadcast_conversation,
)
from .admin_health import (
    _FEATURE_DISPLAY_NAMES,
    _format_breakdown_section,
    _health_markup,
    _health_details_markup,
    _format_health_message,
    _format_health_details_message,
    _format_recent_errors_message,
    _service_test_result_lines,
    _format_service_test_message,
    _run_admin_service_test,
    ai_service,
    ocr_service,
    stt_service,
    error_log_repository,
)
from . import welcome

logger = logging.getLogger(__name__)

# اسم نمایشی فارسی هر action خام تو admin_actions (رجوع به همه‌ی
# فراخوانی‌های admin_actions_repository.log_action تو کل کدبیس) — برای
# «📜 آخرین اقدامات ادمین‌ها». اکشن ناشناخته (مثلاً بعد از افزودن یه
# log_action جدید که اینجا فراموش شده) به‌جای کرش، همون رشته‌ی خام رو نشون
# می‌ده (رجوع به _format_actions_log_message).
_ACTION_DISPLAY_NAMES = {
    "ban_user": "⛔️ مسدودسازی کاربر",
    "unban_user": "✅ رفع مسدودی کاربر",
    "broadcast_sent": "📢 ارسال همگانی",
    "limit_changed": "🎚 تغییر محدودیت",
    "toggle_maintenance": "🔧 تغییر وضعیت نگهداری دستگاه",
    "add_maintenance_item": "➕ افزودن آیتم نگهداری",
    "clear_maintenance_item": "🗑 حذف آیتم نگهداری",
    "edit_equipment_field": "✏️ ویرایش محتوای تجهیزات",
    "admin_added": "🛡➕ افزودن ادمین",
    "admin_removed": "🛡➖ حذف ادمین",
    "reset_user_usage": "🔄 ریست محدودیت مصرف کاربر",
}

# --- states (رشته، نه عدد، برای خوانایی لاگ‌ها) ---
ADMIN_ADD_AWAITING_ID = "admin_add_awaiting_id"


# ============================== منوی اصلی ==============================

def _main_menu_markup(is_main: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("👥 مدیریت کاربران", callback_data="admin_menu:users")],
        [InlineKeyboardButton("📊 آمار", callback_data="admin_menu:stats")],
        [InlineKeyboardButton("🩺 سلامت سیستم", callback_data="admin_menu:health")],
        [InlineKeyboardButton("📢 ارسال همگانی", callback_data="admin_menu:broadcast")],
        [InlineKeyboardButton("🎚 محدودیت‌ها", callback_data="admin_menu:limits")],
        [InlineKeyboardButton("⚙️ تنظیمات بات", callback_data="admin_menu:settings")],
    ]
    # تنها دکمه‌ای که فقط برای ادمین اصلی (MAIN_ADMIN_CHAT_ID) رندر می‌شه —
    # بقیه‌ی ادمین‌ها (چه از .env چه اضافه‌شده از همین پنل) به همه‌ی دکمه‌های
    # بالا دسترسی کامل دارن، فقط این یکی نه. رندرنشدن دکمه صرفاً UX است؛
    # محافظت واقعی سمت سرور تو handle_admin_menu_callback/start_add_admin
    # با is_main_admin() انجام می‌شه.
    if is_main:
        rows.append([InlineKeyboardButton("🛡 مدیریت ادمین‌ها", callback_data="admin_menu:admins")])
    return InlineKeyboardMarkup(rows)


def _users_submenu_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔍 جستجوی کاربر", callback_data="admin_users_search_start")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_menu:main")],
    ])


async def _format_admins_message() -> str:
    static_ids = config.ADMIN_CHAT_ID if isinstance(config.ADMIN_CHAT_ID, (list, tuple)) else []
    dynamic_admins = await admins_repository.list_admins()

    lines = ["🛡 ادمین‌های ربات", ""]
    lines.append("از فایل .env (ثابت — فقط با ویرایش .env و ریستارت بات قابل تغییره):")
    for uid in static_ids:
        tag = " (اصلی)" if is_main_admin(uid) else ""
        lines.append(f"• {uid}{tag}")

    lines.append("")
    if dynamic_admins:
        lines.append("اضافه‌شده از همین پنل:")
        for row in dynamic_admins:
            lines.append(f"• {row['user_id']}")
    else:
        lines.append("هنوز هیچ ادمینی از داخل پنل اضافه نشده.")

    return "\n".join(lines)


def _admins_submenu_markup(dynamic_admins: list) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton("➕ افزودن ادمین", callback_data="admin_menu:admins_add")]]
    # فقط ادمین‌های دینامیک (اضافه‌شده از پنل) قابل حذف از اینجان — ردیف‌های
    # ADMIN_CHAT_ID استاتیک همچنان فقط با ویرایش .env قابل تغییرن، دقیقاً
    # مثل قبل، تا این پنل تناقضی با اون منبع ایجاد نکنه.
    for row in dynamic_admins:
        rows.append([InlineKeyboardButton(
            f"➖ حذف {row['user_id']}", callback_data=f"admin_menu:admins_remove:{row['user_id']}",
        )])
    rows.append([InlineKeyboardButton("🔙 بازگشت", callback_data="admin_menu:main")])
    return InlineKeyboardMarkup(rows)


def _back_to_main_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_menu:main")]])


async def send_daily_summary(context: ContextTypes.DEFAULT_TYPE):
    """خلاصه‌ی روزانه به همه‌ی ادمین‌ها — تعداد تعامل هر فیچر در ۲۴ ساعت اخیر
    + شکست هر ۵ فیچر (نه فقط AI/OCR) بر اساس provider/نوع خطا. زمان‌بندی‌اش
    (run_daily) در app.py است؛ این تابع خودش فقط باید قابل فراخوانی با
    context یک Job باشد — یعنی فقط context.bot لازم دارد، نه هیچ‌چیز مخصوص
    یک آپدیت واقعی (notify_admins هم فقط context.bot می‌خواهد).

    همون حلقه‌ی _format_health_details_message را برای بازه‌ی ۱ روزه تکرار
    می‌کند — عمداً یک منبع مشترک (_FEATURE_DISPLAY_NAMES) دارند تا خلاصه‌ی
    فشرده‌ی push‌شده با نمای کامل داخل پنل ناهماهنگ نشود."""
    feature_counts = await feature_usage_repository.get_feature_counts(days=1)
    detail_features = [
        feature_name
        for feature in _FEATURE_DISPLAY_NAMES
        for feature_name in (feature, f"{feature}_failure")
    ]
    detail_breakdowns = await feature_usage_repository.get_detail_breakdowns(
        detail_features, days=1,
    )

    lines = ["📅 خلاصه‌ی روزانه‌ی ربات (۲۴ ساعت اخیر)", "", "📈 تعامل بر اساس فیچر"]
    if feature_counts:
        for feature, count in feature_counts.items():
            lines.append(f"• {feature}: {count}")
    else:
        lines.append("(هیچ تعاملی ثبت نشد)")
    lines.append("")

    for feature, display in _FEATURE_DISPLAY_NAMES.items():
        breakdown = detail_breakdowns.get(feature, {})
        failure = detail_breakdowns.get(f"{feature}_failure", {})
        lines += _format_breakdown_section(f"{display} — کدام لایه پاسخ داد", breakdown)
        if failure:
            lines += _format_breakdown_section(f"{display} — شکست‌ها", failure)
        lines.append("")

    await notify_admins(context, "\n".join(lines).rstrip())


async def open_admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/admin — نقطه‌ی ورود واحد پنل ادمین (جایگزین دو دکمه‌ی تایپی قدیمی)."""
    user = update.effective_user
    if not user or not is_admin(user.id):
        await update.message.reply_text(_NOT_ADMIN_MESSAGE)
        return
    await update.message.reply_text("پنل مدیریت ربات:", reply_markup=_main_menu_markup(is_main_admin(user.id)))


def _stats_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📜 آخرین اقدامات ادمین‌ها", callback_data="admin_menu:actions_log")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_menu:main")],
    ])


def _actions_log_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 بازگشت به آمار", callback_data="admin_menu:stats")],
    ])


async def _format_actions_log_message() -> tuple[str, list]:
    """آخرین اقدامات ادمین‌ها — admin_actions_repository.get_recent_actions
    از قبل نوشته و تست شده بود (docstring خودش می‌گفت «برای بخش آمار/بازبینی
    پنل ادمین») ولی به هیچ‌جای پنل وصل نبود؛ یعنی هر بن/آنبن/Broadcast/تغییر
    محدودیت/افزودن-حذف ادمین ثبت می‌شد ولی دیدنش فقط از راه دسترسی مستقیم
    به دیتابیس ممکن بود.

    هر timestamp با یک date_time entity نشون داده می‌شه (دقیقاً مثل
    _format_profile برای تاریخ عضویت/آخرین فعالیت) تا کلاینت تلگرام با
    تایم‌زون محلی خودش نمایشش بده، نه رشته‌ی خام UTC."""
    actions = await admin_actions_repository.get_recent_actions(limit=20)

    text = "📜 آخرین اقدامات ادمین‌ها (۲۰ مورد اخیر)\n\n"
    entities = []

    if not actions:
        return text + "(هنوز هیچ اقدامی ثبت نشده)", entities

    for row in actions:
        raw_ts = row["timestamp"]
        ts_dt = _parse_stored_utc(raw_ts) if raw_ts else None
        ts_text = raw_ts if raw_ts else "نامشخص"

        if ts_dt:
            entities.append(date_time_entity(text, ts_text, ts_dt))
        text += f"🕐 {ts_text}\n"

        label = _ACTION_DISPLAY_NAMES.get(row["action"], row["action"])
        target_suffix = f" — {row['target']}" if row["target"] else ""
        text += f"👤 {row['admin_id']} • {label}{target_suffix}\n\n"

    return text.rstrip(), entities


async def _format_stats_message() -> str:
    user_stats = await users_repository.get_user_stats()
    feature_counts = await feature_usage_repository.get_feature_counts(days=7)

    lines = [
        "📊 آمار کلی کاربران",
        f"کل کاربران: {user_stats['total']}",
        f"جدید (۲۴ ساعت اخیر): {user_stats['new_today']}",
        f"جدید (۷ روز اخیر): {user_stats['new_week']}",
        f"جدید (۳۰ روز اخیر): {user_stats['new_month']}",
        f"فعال (۷ روز اخیر): {user_stats['active_7d']}",
        f"فعال (۳۰ روز اخیر): {user_stats['active_30d']}",
        f"مسدودشده: {user_stats['banned']}",
        "",
        "📈 پربازدیدترین بخش‌ها (۷ روز اخیر)",
    ]

    if feature_counts:
        for feature, count in feature_counts.items():
            lines.append(f"• {feature}: {count}")
    else:
        lines.append("(هنوز داده‌ای ثبت نشده)")

    return "\n".join(lines)


async def handle_admin_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دیسپچر بخش‌های *بدون حالت* منوی ادمین (آمار، زیرمنوی کاربران، بازگشت).
    از callback_handler عمومی (app.py) صدا زده می‌شود — برخلاف جستجو/Broadcast
    که ConversationHandler جدای خودشان را دارند و هرگز به این تابع نمی‌رسند
    (چون آن دو زودتر، پیش از callback_handler، ثبت شده‌اند)."""
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer(_NOT_ADMIN_MESSAGE, show_alert=True)
        return

    await query.answer()
    data = query.data

    if data == "admin_menu:stats":
        await query.edit_message_text(await _format_stats_message(), reply_markup=_stats_markup())
    elif data == "admin_menu:actions_log":
        text, entities = await _format_actions_log_message()
        await query.edit_message_text(text, entities=entities, reply_markup=_actions_log_markup())
    elif data == "admin_menu:health":
        await query.edit_message_text(await _format_health_message(), reply_markup=_health_markup())
    elif data == "admin_menu:health_details":
        await query.edit_message_text(await _format_health_details_message(), reply_markup=_health_details_markup())
    elif data == "admin_menu:recent_errors":
        await query.edit_message_text(await _format_recent_errors_message(), reply_markup=_health_details_markup())
    elif data == "admin_menu:health_test":
        # Provider checks can take many seconds; keep them off the update dispatcher.
        await dispatch_user_operation(
            context,
            update,
            "service_test",
            _run_admin_service_test(query),
        )
    elif data == "admin_menu:users":
        await query.edit_message_text("مدیریت کاربران:", reply_markup=_users_submenu_markup())
    elif data == "admin_menu:main":
        await query.edit_message_text("پنل مدیریت ربات:", reply_markup=_main_menu_markup(is_main_admin(user.id)))
    elif data == "admin_menu:limits":
        limits = await feature_limits_repository.get_all_limits()
        await query.edit_message_text(_format_limits_message(limits), reply_markup=_limits_submenu_markup(limits))
    elif data == "admin_menu:settings":
        text, markup = welcome.render_settings_menu(await welcome.is_welcome_enabled())
        await query.edit_message_text(text, reply_markup=markup)
    elif data == "admin_menu:admins":
        # دکمه فقط برای ادمین اصلی رندر می‌شه، ولی callback_data خودش
        # مخفی نیست — دفاع در عمق: سمت سرور هم صریح چک می‌کنیم، نه فقط
        # رندرنکردن دکمه.
        if not is_main_admin(user.id):
            await query.message.reply_text(_NOT_ADMIN_MESSAGE)
            return
        dynamic_admins = await admins_repository.list_admins()
        await query.edit_message_text(
            await _format_admins_message(), reply_markup=_admins_submenu_markup(dynamic_admins),
        )
    elif data.startswith("admin_menu:admins_remove:"):
        if not is_main_admin(user.id):
            await query.message.reply_text(_NOT_ADMIN_MESSAGE)
            return
        target_id = int(data.rsplit(":", 1)[-1])
        removed = await admin_utils.remove_dynamic_admin(target_id)
        if removed:
            await admin_actions_repository.log_action(user.id, "admin_removed", target=str(target_id))
            try:
                await context.bot.send_message(chat_id=target_id, text="دسترسی ادمین شما به ربات لغو شد.")
            except Exception as e:
                logger.debug("notify removed admin failed: %s", e)
        dynamic_admins = await admins_repository.list_admins()
        await query.edit_message_text(
            await _format_admins_message(), reply_markup=_admins_submenu_markup(dynamic_admins),
        )


# ============================== مدیریت ادمین‌ها (فقط ادمین اصلی) ==============================
#
# افزودن ادمین از داخل بات، مکمل فهرست استاتیک .env — فقط ادمین اصلی
# (config.MAIN_ADMIN_CHAT_ID) دسترسی داره؛ تنها بخش پنل که این‌طوریه، بقیه‌ی
# همه‌چیز (کاربران، آمار، سلامت، Broadcast، محدودیت‌ها) برای هر ادمینی —
# چه از .env چه اضافه‌شده از همین‌جا — یکسان در دسترسه. جزئیات کامل تصمیم
# (چرا cache حافظه‌ای به‌جای async‌کردن is_admin) در utils/admin.py.

async def start_add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    user = update.effective_user
    if not user or not is_main_admin(user.id):
        await query.answer(_NOT_ADMIN_MESSAGE, show_alert=True)
        return ConversationHandler.END

    await query.answer()
    await query.edit_message_text(
        "شناسه‌ی عددی (user_id) کاربری که می‌خواید ادمین بشه رو بفرستید.\n"
        "برای گرفتن شناسه‌ی عددی یه نفر، کافیه بگید یه پیام از @userinfobot "
        "براش بفرسته یا پیامش رو به یه ربات شناسه‌گیر فوروارد کنه.\n"
        "برای لغو، /cancel را بفرستید."
    )
    return ADMIN_ADD_AWAITING_ID


async def receive_new_admin_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip()
    if not text.isdigit():
        await update.message.reply_text(
            "این یه شناسه‌ی عددی معتبر نیست. لطفاً فقط عدد شناسه‌ی تلگرام رو بفرستید، "
            "یا /cancel برای لغو."
        )
        return ADMIN_ADD_AWAITING_ID

    new_admin_id = int(text)
    admin_user = update.effective_user

    if is_admin(new_admin_id):
        await update.message.reply_text("این کاربر همین الان هم ادمینه — کاری انجام نشد.")
        return ConversationHandler.END

    await admin_utils.add_dynamic_admin(new_admin_id, added_by=admin_user.id)
    await admin_actions_repository.log_action(admin_user.id, "admin_added", target=str(new_admin_id))

    try:
        await context.bot.send_message(
            chat_id=new_admin_id,
            text="🛡 شما به‌عنوان ادمین ربات اضافه شدید. برای دیدن پنل مدیریت، دستور /admin را بزنید.",
        )
    except Exception as e:
        # کاربر جدید ممکنه هیچ‌وقت با بات چت خصوصی شروع نکرده باشه —
        # تلگرام اجازه نمی‌ده بات پیام‌رسان اول باشه؛ افزودن خودش قبلاً با
        # موفقیت انجام و ذخیره شده، فقط این اطلاع‌رسانی جانبیه.
        logger.debug("notify new admin failed: %s", e)

    await update.message.reply_text(f"✅ کاربر {new_admin_id} به‌عنوان ادمین اضافه شد.")
    return ConversationHandler.END


async def remind_admin_id_needed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("لطفاً یک شناسه‌ی عددی بفرستید یا /cancel را بزنید.")
    return ADMIN_ADD_AWAITING_ID


async def cancel_add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await cancel_managed_user_operation(update, context)

    if update.callback_query:
        await update.callback_query.answer()
    await update.effective_message.reply_text("لغو شد.")
    return ConversationHandler.END


async def handle_add_admin_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⏳ زمان تمام شد و لغو شد. برای شروع دوباره /admin را بزنید.",
        )


admin_add_conversation = ConversationHandler(
    entry_points=[CallbackQueryHandler(start_add_admin, pattern="^admin_menu:admins_add$")],
    states={
        ADMIN_ADD_AWAITING_ID: [
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_new_admin_id),
            MessageHandler(~filters.COMMAND, remind_admin_id_needed),
        ],
        ConversationHandler.TIMEOUT: [TypeHandler(Update, handle_add_admin_timeout)],
    },
    fallbacks=[CommandHandler("cancel", cancel_add_admin)],
    conversation_timeout=_CONVERSATION_TIMEOUT_SECONDS,
    name="admin_add",
)
