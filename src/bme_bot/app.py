# src/bme_bot/app.py
# ساخت Application، ثبت handlerها، دو دیسپچر سطح‌بالا.

import asyncio
import datetime
import logging
import os

import pytz
from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from . import config, logging_setup
from .handlers import shop
from .db.app_connection import setup_users_database
from .db.maintenance_repository import setup_tables as setup_maintenance_tables
from .db.equipment_operation_ledger import flush_pending_admin_audits
from .handlers import (
    admin,
    ai_assistant,
    education,
    equipment_admin_edit,
    equipment_callbacks,
    global_gate,
    jozve,
    maintenance_admin_edit,
    maintenance_callbacks,
    membership,
    ocr,
    quiz,
    start,
    stt,
    suggestion,
    welcome,
)
from .keyboards import menu_builder, reply_keyboards
from .utils import admin as admin_utils
from .utils import db_backup, error_reporting, messages, system_health, telegram_error_handler
from .utils.log_context import with_update_correlation
from .utils.pending_user_state import clear_pending_user_state
from .utils.operation_manager import (
    OPERATION_MANAGER_KEY,
    ManagedOperationManager,
    get_operation_manager,
    cancel_managed_user_operation,
)

logger = logging.getLogger(__name__)

_CONNECT_TIMEOUT = 15.0
_READ_TIMEOUT = 40.0
_WRITE_TIMEOUT = 40.0
_POOL_TIMEOUT = 10.0

# PTB uses a separate HTTPXRequest for getUpdates. Its default read timeout
# (5s in python-telegram-bot 21.4) is shorter than the 10s long-poll window.
_GET_UPDATES_READ_TIMEOUT = 40.0
_POLLING_TIMEOUT_SECONDS = 10


class ManagedApplication(Application):
    """Cancel feature tasks before PTB drains its Application.create_task registry."""

    async def stop(self):
        manager = get_operation_manager(self)
        if manager is not None:
            await manager.shutdown()
        await super().stop()

_TEHRAN_TIMEZONE = pytz.timezone("Asia/Tehran")


def _tehran_time(hour: int, minute: int = 0) -> datetime.time:
    """Return a correctly localized Tehran wall-clock time for JobQueue.

    Do not pass pytz.timezone(...) directly as datetime.time.tzinfo: that
    attaches the zone's historical LMT offset (currently +03:26), not the
    applicable offset for the scheduled date.
    """
    today = datetime.datetime.now(_TEHRAN_TIMEZONE).date()
    local_datetime = _TEHRAN_TIMEZONE.localize(
        datetime.datetime.combine(today, datetime.time(hour=hour, minute=minute))
    )
    return local_datetime.timetz()


async def _clear_user_state(context: ContextTypes.DEFAULT_TYPE):
    clear_pending_user_state(context.user_data)


async def cancel_pending_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Cancel a managed operation and one-shot input states; ConversationHandlers keep their own fallbacks."""
    cancelled_operation = await cancel_managed_user_operation(update, context)
    has_pending_action = clear_pending_user_state(context.user_data)
    if cancelled_operation:
        message = "✅ درخواست لغو عملیات جاری ارسال شد. پاک‌سازی آن در حال انجام است."
    elif has_pending_action:
        message = "✅ مرحلهٔ در انتظار لغو شد. هر زمان خواستید می‌توانید دوباره شروع کنید."
    else:
        message = "در حال حاضر عملیات منتظری برای لغو وجود ندارد."
    if update.effective_message:
        await update.effective_message.reply_text(message)


_BUTTON_HANDLERS = {
    reply_keyboards.EDUCATION_TEXT: education.handle_education,
    reply_keyboards.FAQ_TEXT: education.handle_faq,
    reply_keyboards.SUGGESTION_TEXT: suggestion.handle_suggestion,
    reply_keyboards.AI_ASK_TEXT: ai_assistant.handle_ai_ask,
    reply_keyboards.TOOLS_TEXT: ocr.handle_tools_menu,
    reply_keyboards.OCR_TOOL_TEXT: ocr.handle_ocr_tool_selected,
    reply_keyboards.STT_TOOL_TEXT: stt.handle_stt_tool_selected,
    reply_keyboards.QUIZ_TOOL_TEXT: quiz.handle_quiz_tool_selected,
    reply_keyboards.RANDOM_QUIZ_TOOL_TEXT: quiz.handle_random_quiz_selected,
    reply_keyboards.JOZVE_TOOL_TEXT: jozve.handle_jozve_tool_selected,
    reply_keyboards.MEDICAL_EQUIPMENT_TEXT: equipment_callbacks.show_main_menu,
    reply_keyboards.SENSORS_COMPONENTS_TEXT: education.handle_sensors_components,
    reply_keyboards.SENSORS_TEXT: education.handle_sensors,
    reply_keyboards.COMPONENTS_TEXT: education.handle_components,
    reply_keyboards.BACK_TO_MAIN_TEXT: start.handle_back_to_main,
    reply_keyboards.BACK_TO_EDUCATION_TEXT: education.handle_back_to_education,
}


if config.SHOP_TESTERS:
    _BUTTON_HANDLERS[reply_keyboards.SHOP_TEXT] = shop.handle


@with_update_correlation
@membership.membership_required
async def button_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    if config.SHOP_TESTERS and text.startswith("TEST-") and len(text) == 21 and str(update.effective_user.id) in config.SHOP_TESTERS:
        return await shop.handle(update, context)
    handler = _BUTTON_HANDLERS.get(text)

    if handler:
        await _clear_user_state(context)
        await handler(update, context)
    elif context.user_data.get("awaiting_request"):
        await suggestion.handle_suggestion_message(update, context)
    elif context.user_data.get("awaiting_ai_question"):
        await ai_assistant.handle_ai_confirmation(update, context)
    elif context.user_data.get("awaiting_quiz_text"):
        await quiz.handle_quiz_text_message(update, context)
    elif context.user_data.get("awaiting_quiz_count"):
        await update.message.reply_text(
            "لطفاً تعداد سوال را از دکمه‌های پیام قبلی انتخاب کنید یا /cancel را بفرستید."
        )
    elif context.user_data.get("awaiting_ocr_image"):
        await update.message.reply_text(
            "این مرحله منتظر عکس یا اسکرین‌شات است. برای لغو، /cancel را بفرستید."
        )
    elif context.user_data.get("awaiting_stt_voice"):
        await update.message.reply_text(
            "این مرحله منتظر پیام صوتی تلگرام است. برای لغو، /cancel را بفرستید."
        )
    elif context.user_data.get("awaiting_jozve_audio"):
        await update.message.reply_text(
            "این مرحله منتظر ویس یا فایل صوتی است. برای لغو، /cancel را بفرستید."
        )


@with_update_correlation
@membership.membership_required
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    if isinstance(data, str) and data.startswith("shop:"):
        return await shop.handle(update, context)

    # مسیریابی تجهیزات پیش از answer عمومی انجام می‌شود تا هندلر خودش بتواند
    # هشدار خطا/محتوای مفقود را به‌صورت callback alert برگرداند.
    try:
        if await equipment_callbacks.route(update, context, data):
            return
    except Exception as e:
        logger.exception("equipment_callback_unexpected_failure type=%s", type(e).__name__)
        try:
            await error_reporting.report_error(
                context, e, context_label="callback.equipment",
                failure_feature="equipment",
                user_id=update.effective_user.id if update.effective_user else None,
            )
        except Exception as report_error:
            logger.warning(
                "equipment callback error reporting failed type=%s",
                type(report_error).__name__,
            )
        try:
            await query.answer(
                "در باز کردن اطلاعات دستگاه مشکلی پیش آمد. لطفاً دوباره تلاش کنید.",
                show_alert=True,
            )
        except Exception:
            try:
                chat_id = update.effective_chat.id if update.effective_chat else query.message.chat_id
                await context.bot.send_message(
                    chat_id=chat_id,
                    text="در باز کردن اطلاعات دستگاه مشکلی پیش آمد. لطفاً دوباره تلاش کنید.",
                )
            except Exception as send_error:
                logger.warning(
                    "equipment_callback_failure_notice_failed type=%s", type(send_error).__name__,
                )
        return

    # The maintenance viewer owns its callback answer (some paths show an
    # alert, others acknowledge before editing). Route it before the generic
    # acknowledgement to avoid answering one callback twice.
    if data.startswith("maint_view_"):
        try:
            await maintenance_callbacks.route(update, context, data)
        except Exception as e:
            logger.exception(
                "maintenance viewer callback failed type=%s", type(e).__name__,
            )
            await error_reporting.report_error(
                context, e, context_label="callback.maintenance_view",
                failure_feature="equipment",
                user_id=update.effective_user.id if update.effective_user else None,
            )
            if update.effective_chat:
                try:
                    await context.bot.send_message(
                        chat_id=update.effective_chat.id,
                        text="بخش تعمیرات و نگهداری موقتاً در دسترس نیست؛ اطلاعات اصلی دستگاه همچنان قابل استفاده است.",
                    )
                except Exception as notice_error:
                    logger.warning(
                        "maintenance failure notice failed type=%s",
                        type(notice_error).__name__,
                    )
        return

    # Specialized handlers own callbacks that may show alerts or perform
    # multi-step work. Route them before the generic acknowledgement so each
    # Telegram callback id is answered at most once.
    if data.startswith("quiz_count:"):
        await quiz.handle_quiz_count_callback(update, context, data)
        return
    if data.startswith("ai_"):
        await ai_assistant.handle_ai_callback(update, context, data)
        return
    if data.startswith("admin_menu:"):
        await admin.handle_admin_menu_callback(update, context)
        return
    if data == "admin_settings_welcome_toggle":
        await welcome.handle_settings_toggle(update, context)
        return
    if data == "check_membership":
        await membership.check_membership(update, context)
        return

    # Only simple navigation callbacks are acknowledged by the dispatcher.
    # Unknown payloads receive one alert and are not answered a second time.
    if data not in {"back_to_main", "next_question", "previous_question"}:
        try:
            await query.answer("این بخش هنوز آماده نشده است.", show_alert=True)
        except Exception:
            pass
        return

    try:
        await query.answer()
    except Exception:
        pass

    if data == "back_to_main":
        reply_markup = menu_builder.get_main_menu_markup()
        try:
            await query.edit_message_reply_markup(reply_markup=reply_markup)
        except Exception as e:
            logger.warning("back_to_main edit failed: %s", e)
    elif data == "next_question":
        await education.show_next_question_page(update, context)
    elif data == "previous_question":
        await education.show_previous_question_page(update, context)


async def _describe_update(update: object, error: Exception | None = None) -> str:
    if not isinstance(update, Update):
        if update is None and error is not None:
            cause = error.__cause__ or error.__context__
            error_name = type(error).__name__
            cause_name = type(cause).__name__ if cause is not None else "unknown"
            if error_name in {"NetworkError", "TimedOut", "ConnectTimeout", "ReadTimeout"}:
                return f"telegram_network:{error_name}:{cause_name}"
            return f"update:{type(update).__name__}:{error_name}"
        return f"update:{type(update).__name__}"
    if update.callback_query:
        # Callback payloads and message bodies may contain user-controlled or
        # private data. Keep diagnostics useful without copying their content.
        return "callback_query"
    message = update.effective_message
    if message:
        for attribute, label in (
            ("text", "text"),
            ("photo", "photo"),
            ("voice", "voice"),
            ("audio", "audio"),
            ("document", "document"),
            ("video", "video"),
        ):
            if getattr(message, attribute, None):
                return f"message:{label}"
        return "message:other"
    return "update:other"


@with_update_correlation
async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """شبکه ایمنی سراسری: گزارش به ادمین + پیام نرم به کاربر (بدون جزئیات فنی)."""
    error = context.error
    label = await _describe_update(update, error)
    if update is None and telegram_error_handler.is_transient_network_error(error):
        # Keep the occurrence in the admin error log, but let the logging
        # handler aggregate polling retries into one actionable notification.
        await error_reporting.report_error(
            context, error, context_label=label, notify_admin=False,
        )
        logger.debug("transient_telegram_polling_network_error type=%s", type(error).__name__)
        return

    await error_reporting.report_error(context, error, context_label=label)

    try:
        if not isinstance(update, Update):
            return
        if update.callback_query:
            try:
                await update.callback_query.answer(messages.GENERIC_UNAVAILABLE, show_alert=True)
            except Exception:
                if update.effective_chat:
                    await context.bot.send_message(
                        chat_id=update.effective_chat.id, text=messages.GENERIC_UNAVAILABLE,
                    )
        elif update.effective_chat:
            await context.bot.send_message(
                chat_id=update.effective_chat.id, text=messages.GENERIC_UNAVAILABLE,
            )
    except Exception as e:
        logger.warning("user soft-notice failed: %s", e)


async def _flush_admin_audit_outbox_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Periodically recover audit rows left pending by an unavailable users.db."""
    result = await flush_pending_admin_audits()
    if result["pending"]:
        logger.warning(
            "equipment admin audit outbox remains pending count=%s",
            result["pending"],
        )


async def _watchdog_pulse(context):
    updater = context.application.updater
    if updater and updater.running and context.application.running:
        from pathlib import Path

        await asyncio.to_thread(Path(os.environ["BME_PULSE_PATH"]).touch)


async def _post_init(application: Application):
    if os.getenv("BME_STACK") == "1":
        expected = os.environ["WEB_TELEGRAM_BOT_USERNAME"].lower()
        if application.bot.username.lower() != expected:
            raise RuntimeError("WEB_TELEGRAM_BOT_USERNAME does not match Token")
    await setup_users_database()

    # Equipment maintenance is an optional capability sharing the reference
    # equipment DB. A missing/corrupt equipment DB must not prevent unrelated
    # bot features (education, AI, OCR, etc.) from starting.
    try:
        await setup_maintenance_tables()
        audit_replay = await flush_pending_admin_audits()
        if audit_replay["pending"]:
            logger.warning(
                "equipment admin audit outbox still has pending entries count=%s",
                audit_replay["pending"],
            )
    except Exception as maintenance_error:
        logger.exception(
            "maintenance schema setup failed; maintenance capability will be unavailable"
        )
        try:
            await error_reporting.report_service_issue(
                application,
                type(maintenance_error).__name__,
                context_label="startup.maintenance_schema",
                failure_feature="equipment",
            )
        except Exception as report_error:
            logger.warning(
                "maintenance startup failure report failed type=%s",
                type(report_error).__name__,
            )
    # باید بعد از setup_users_database بیاد (جدول admins رو می‌سازه) — کش
    # حافظه‌ای is_admin() رو یه‌بار موقع استارت از دیتابیس پر می‌کنه؛
    # افزودن/حذف بعدی از پنل (utils/admin.add_dynamic_admin/remove_dynamic_admin)
    # همین کش رو بدون نیاز به ریستارت به‌روز نگه می‌داره.
    await admin_utils.load_dynamic_admins()
    application.job_queue.run_daily(
        admin.send_daily_summary,
        time=_tehran_time(9, 0),
        name="daily_summary",
    )
    if config.BACKUP_ENABLED:
        # بکاپ هفتگی users.db (utils/db_backup.py) — پیش‌فرض جمعه ۰۳:۰۰ تهران.
        application.job_queue.run_daily(
            db_backup.run_weekly_backup,
            time=_tehran_time(config.BACKUP_HOUR, 0),
            days=(config.BACKUP_WEEKDAY,),
            name="weekly_backup",
        )
    if config.EQUIPMENT_BACKUP_ENABLED:
        # بکاپ SQLite محلی از medical_device.db؛ پیش‌فرض یک ساعت بعد از بکاپ users.db.
        application.job_queue.run_daily(
            db_backup.run_weekly_equipment_backup,
            time=_tehran_time(config.EQUIPMENT_BACKUP_HOUR, 0),
            days=(config.EQUIPMENT_BACKUP_WEEKDAY,),
            name="weekly_equipment_backup",
        )
    if config.EQUIPMENT_MONTHLY_BACKUP_ENABLED:
        # نسخهٔ ماهانهٔ مستقل؛ روز اول ماه در ساعت ۰۴:۰۰ تهران، فقط روی سرور.
        application.job_queue.run_monthly(
            db_backup.run_monthly_equipment_backup,
            when=_tehran_time(config.EQUIPMENT_MONTHLY_BACKUP_HOUR, 0),
            day=config.EQUIPMENT_MONTHLY_BACKUP_DAY,
            name="monthly_equipment_backup",
        )

    # A startup replay alone cannot recover if users.db is temporarily
    # unavailable during startup. Retry the durable outbox periodically.
    if hasattr(application.job_queue, "run_repeating"):
        application.job_queue.run_repeating(
            _flush_admin_audit_outbox_job,
            interval=300,
            first=300,
            name="equipment_admin_audit_outbox",
        )
        if os.environ.get("BME_MAINTENANCE_UPLOADS") == "1" and config.MAIN_ADMIN_CHAT_ID:
            from .utils import maintenance_uploads
            application.job_queue.run_repeating(
                maintenance_uploads.tick, interval=5, first=8, name="maintenance_upload",
                job_kwargs={"max_instances": 1, "coalesce": True},
            )
        if os.environ.get("BME_WEB_BROADCAST") == "1" and config.MAIN_ADMIN_CHAT_ID:
            from .utils import broadcast_worker
            application.job_queue.run_repeating(
                broadcast_worker.tick, interval=5, first=10, name="web_broadcast",
                job_kwargs={"max_instances": 1, "coalesce": True},
            )
        if os.environ.get("BME_PULSE_PATH"):
            application.job_queue.run_repeating(
                _watchdog_pulse, interval=10, first=1, name="polling_watchdog",
            )
        # Read-only database/backup/outbox monitoring; first run shortly after startup.
        application.job_queue.run_repeating(
            system_health.run_system_health_check,
            interval=6 * 60 * 60,
            first=60,
            name="system_health_monitor",
        )



def _build_application() -> Application:
    """Build the bot with bounded background operations and separate HTTP timeouts."""
    builder = (
        Application.builder()
        .token(config.TELEGRAM_BOT_TOKEN)
        .connect_timeout(_CONNECT_TIMEOUT)
        .read_timeout(_READ_TIMEOUT)
        .write_timeout(_WRITE_TIMEOUT)
        .pool_timeout(_POOL_TIMEOUT)
        .get_updates_connect_timeout(_CONNECT_TIMEOUT)
        .get_updates_read_timeout(_GET_UPDATES_READ_TIMEOUT)
        .get_updates_write_timeout(_WRITE_TIMEOUT)
        .get_updates_pool_timeout(_POOL_TIMEOUT)
        .post_init(_post_init)
    )
    if hasattr(builder, "application_class"):
        builder = builder.application_class(ManagedApplication)

    application = builder.build()
    bot_data = getattr(application, "bot_data", None)
    if bot_data is not None:
        bot_data[OPERATION_MANAGER_KEY] = ManagedOperationManager(max_active=6)
    return application

def main():
    logging_setup.configure_logging()

    if not config.TELEGRAM_BOT_TOKEN:
        raise RuntimeError(
            "متغیر محیطی Token تنظیم نشده است. فایل .env.example را ببینید."
        )
    if not config.ADMIN_CHAT_ID:
        logger.warning(
            "ADMIN_CHAT_ID خالی است — گزارش ادمین و دستورات /admin کار نخواهند کرد."
        )

    app = _build_application()

    # The logging handler schedules alerts through PTB so they are drained on stop.
    telegram_error_handler.set_application(app)

    app.add_handler(
        TypeHandler(Update, global_gate.enforce_ban_and_track_activity), group=-1,
    )

    app.add_handler(CommandHandler("ask", ai_assistant.ask_command))
    app.add_handler(CommandHandler("ai", ai_assistant.ai_command))
    app.add_handler(CommandHandler("start", start.start, filters=filters.ChatType.PRIVATE))
    if os.getenv("WEB_APP_URL"):
        app.add_handler(CommandHandler("web", start.open_web, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler("admin", admin.open_admin_panel, filters=filters.ChatType.PRIVATE))

    app.add_handler(admin.user_search_conversation)
    app.add_handler(admin.broadcast_conversation)
    app.add_handler(admin.limits_edit_conversation)
    app.add_handler(admin.admin_add_conversation)
    app.add_handler(equipment_admin_edit.equipment_edit_conversation)
    app.add_handler(maintenance_admin_edit.maintenance_admin_conversation)
    app.add_handler(welcome.welcome_edit_conversation)

    # ConversationHandlerها بالاتر ثبت شده‌اند تا fallbackهای /cancel خودشان
    # را اجرا کنند؛ این handler حالت‌های انتظار یک‌مرحله‌ای ابزارهای کاربران را لغو می‌کند.
    app.add_handler(CommandHandler(
        "cancel", cancel_pending_action, filters=filters.ChatType.PRIVATE,
    ))

    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, button_click)
    )
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & filters.PHOTO, ocr.handle_photo_message)
    )
    app.add_handler(
        MessageHandler(
            # محدود به همون گروه مشخص‌شده در config.GROUP_CHAT_ID، نه هر
            # گروهی که بات توش عضو باشه — رجوع به کامنت بالای
            # ocr.handle_group_ocr_request برای دلیل کامل.
            filters.Chat(username=config.GROUP_CHAT_ID)
            & filters.PHOTO
            & filters.CaptionRegex(ocr.GROUP_OCR_CAPTION_REGEX),
            ocr.handle_group_ocr_request,
        )
    )
    app.add_handler(
        MessageHandler(
            filters.Chat(username=config.GROUP_CHAT_ID) & filters.StatusUpdate.NEW_CHAT_MEMBERS,
            welcome.handle_new_chat_members,
        )
    )
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & filters.Document.ALL, quiz.handle_quiz_document_message)
    )
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & filters.VOICE, stt.handle_voice_message)
    )
    # group=1: بعد از handler های بالا (group پیش‌فرض ۰) پردازش می‌شود. لازم
    # چون stt.handle_voice_message هم دقیقاً همین filters.VOICE را می‌گیرد —
    # در یک group، تلگرام فقط اولین handler منطبق را اجرا می‌کند، نه همه را؛
    # پس این handler باید در یک group جدا باشد تا وقتی awaiting_stt_voice
    # ست نیست (یعنی پیام واقعاً برای جزوه‌سازی است)، نوبتش هم برسد.
    app.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & (filters.VOICE | filters.AUDIO),
            jozve.handle_jozve_audio_message,
        ),
        group=1,
    )
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_error_handler(global_error_handler)

    # Python 3.14: دیگر event loop پیش‌فرض ساخته نمی‌شود؛ PTB 21.4 در run_polling
    # به یک loop فعال نیاز دارد. این loop را صریحاً می‌سازیم و ست می‌کنیم تا
    # اجرا روی 3.14 هم درست کار کند (روی 3.13 بی‌اثر و بی‌ضرر است).
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    app.run_polling(timeout=_POLLING_TIMEOUT_SECONDS)


if __name__ == "__main__":
    main()