# src/bme_bot/handlers/maintenance_admin_edit.py
#
# فاز M1: مدیریت بخش «تعمیرات و نگهداری» توسط
# ادمین — فعال/غیرفعال‌کردن per-device + افزودن/پاک‌کردن محتوای هر زیربخش.
#
# چرا یک منوی صریح (state-machine چندمرحله‌ای)، نه یک حلقه‌ی ضمنی؟
# طرح اولیه («بفرست تا بگی تمومه») رد شد چون ادمین همیشه دقیقاً نمی‌دانست در
# چه مرحله‌ای است. اینجا هر پیام یک «صفحه»ی روشن با دکمه‌های مشخص است: صفحه‌ی
# فهرست ۴ زیربخش (با تعداد آیتم فعلی جلوی هرکدوم) → صفحه‌ی مدیریت یک زیربخش
# (افزودن متن/عکس/ویدیو، پاک‌کردن، بازگشت) → پرامپت صریح موقع افزودن → تایید و
# بازگشت به همان صفحه با شمارش به‌روز.
#
# --- طراحی state ---
# تقریباً همه‌ی پیمایش (انتخاب زیربخش، افزودن، پاک‌کردن، toggle، خروج) در یک
# state واحد (MENU) زندگی می‌کند، چون هیچ‌کدام منتظر پیام متنی/رسانه‌ای از
# ادمین نیستند — فقط تپ روی دکمه. سه state جدا فقط برای «منتظر پیام واقعی
# هستیم» لازم است: AWAITING_TEXT/AWAITING_PHOTO/AWAITING_VIDEO.
#
# نکته‌ی حیاتی (هم‌الگو با equipment_admin_edit.py): این ConversationHandler
# باید *پیش از* CallbackQueryHandler(callback_handler) عمومی در app.py ثبت
# شود، وگرنه دکمه‌های این فیچر هیچ‌وقت به این‌جا نمی‌رسند.
#
# --- چرا «بازگشت به دستگاه» یک callback_data اختصاصی (maint_admin_exit) است،
# نه استفاده‌ی مجدد از callback_data خام دستگاه؟
# اگر دکمه‌ی بازگشت مستقیماً از callback_data برابر خودِ نام دستگاه استفاده
# می‌کرد (که equipment_callbacks.route عمومی آن را می‌فهمد)، تا وقتی این
# ConversationHandler هنوز به‌صورت فعال باز است (END نشده)، PTB آن تپ را به
# هندلر عمومی پایین‌تر عبور می‌داد و صفحه‌ی دستگاه درست نمایش داده می‌شد، ولی
# خودِ این ConversationHandler هرگز END نمی‌شد — دفعه‌ی بعد که ادمین دوباره
# روی «مدیریت تعمیرات» بزند، چون کلید مکالمه (chat,user) هنوز در state قبلی
# «گیر کرده»، الگوی ورودی (entry_points) دوباره چک نمی‌شود و دکمه بی‌اثر
# می‌ماند. راه‌حل: یک callback_data اختصاصی (maint_admin_exit) که *داخل خودِ*
# این ConversationHandler صریحاً صفحه‌ی ۸-دکمه‌ای دستگاه را دوباره می‌سازد و
# بعد ConversationHandler.END برمی‌گرداند — چرخه همیشه تمیز بسته می‌شود.

from __future__ import annotations

import logging
import uuid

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

from .. import maintenance_catalog
from ..db import maintenance_repository
from ..db.equipment_operation_ledger import flush_pending_admin_audits
from ..keyboards import menu_builder
from ..utils.admin import is_admin
from ..utils.button_style import DANGER, styled_button
from . import maintenance_callbacks

logger = logging.getLogger(__name__)

MENU = "maint_admin_menu"
AWAITING_TEXT = "maint_admin_awaiting_text"
AWAITING_PHOTO = "maint_admin_awaiting_photo"
AWAITING_VIDEO = "maint_admin_awaiting_video"

_CONVERSATION_TIMEOUT_SECONDS = 300

_VALID_CONTENT_TYPES = frozenset({"text", "photo", "video"})

_ADD_PROMPTS = {
    "text": "متن این آیتم رو بفرستید (یا /cancel برای انصراف):",
    "photo": "عکس رو بفرستید؛ می‌تونید کپشن هم اضافه کنید (یا /cancel):",
    "video": "ویدیو رو بفرستید؛ می‌تونید کپشن هم اضافه کنید (یا /cancel):",
}


def _not_found_alert(query):
    return query.answer("اطلاعاتی یافت نشد.", show_alert=True)


async def _ensure_current_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Re-check permissions on every state transition, not only conversation entry."""
    user = update.effective_user
    if user and is_admin(user.id):
        return True

    context.user_data.pop("maint_admin_pending", None)
    message = "دسترسی ادمین شما برای این عملیات معتبر نیست. از ابتدا وارد شوید."
    query = getattr(update, "callback_query", None)
    if query:
        await query.answer(message, show_alert=True)
    else:
        effective_message = getattr(update, "effective_message", None) or getattr(update, "message", None)
        if effective_message:
            await effective_message.reply_text(message)
    return False


async def _render_device_menu_text(device: str) -> tuple[str, InlineKeyboardMarkup]:
    enabled, status_version = await maintenance_repository.get_enabled_state(device)
    counts = await maintenance_repository.get_item_counts(device)

    status_text = "فعال ✅" if enabled else "غیرفعال ❌"
    text = f"🔧 مدیریت تعمیرات و نگهداری — {device}\n\nوضعیت: {status_text}"

    rows = [[
        InlineKeyboardButton(
            "غیرفعال‌کردن" if enabled else "فعال‌کردن",
            callback_data=f"maint_admin_set_enabled:{device}:{int(not enabled)}:{status_version}",
        )
    ]]
    for item_key, label in maintenance_catalog.MAINTENANCE_ITEMS:
        count = counts.get(item_key, 0)
        rows.append([
            InlineKeyboardButton(
                f"{label} ({count} آیتم)" if count else f"{label} (خالی)",
                callback_data=f"maint_admin_item:{device}:{item_key}",
            )
        ])
    rows.append([InlineKeyboardButton("⬅️ بازگشت به دستگاه", callback_data=f"maint_admin_exit:{device}")])

    return text, InlineKeyboardMarkup(rows)


async def _render_item_menu_text(device: str, item_key: str) -> tuple[str, InlineKeyboardMarkup]:
    items = await maintenance_repository.get_items(device, item_key)
    label = maintenance_catalog.get_label(item_key)

    text = f"«{label}» — دستگاه: {device}\n\nتعداد آیتم فعلی: {len(items)}"

    rows = [
        [InlineKeyboardButton("➕ افزودن متن", callback_data=f"maint_admin_add:{device}:{item_key}:text")],
        [InlineKeyboardButton("➕ افزودن عکس", callback_data=f"maint_admin_add:{device}:{item_key}:photo")],
        [InlineKeyboardButton("➕ افزودن ویدیو", callback_data=f"maint_admin_add:{device}:{item_key}:video")],
    ]
    if items:
        rows.append([
            styled_button(
                "🗑 پاک‌کردن این زیربخش", DANGER, callback_data=f"maint_admin_clear_ask:{device}:{item_key}",
            )
        ])
    rows.append([
        InlineKeyboardButton("⬅️ بازگشت به فهرست زیربخش‌ها", callback_data=f"maint_admin_open:{device}")
    ])

    return text, InlineKeyboardMarkup(rows)


async def start_admin_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """ورودی: تپ روی «🔧 مدیریت تعمیرات و نگهداری»، یا بازگشت از یک زیربخش.
    callback_data: maint_admin_open:{device}."""
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer("شما اجازه‌ی دسترسی به این بخش را ندارید.", show_alert=True)
        return ConversationHandler.END

    _, device = query.data.split(":", 1)
    if not menu_builder.is_device(device):
        await _not_found_alert(query)
        return ConversationHandler.END

    await query.answer()
    text, markup = await _render_device_menu_text(device)
    try:
        await query.edit_message_text(text=text, reply_markup=markup)
    except Exception as e:
        logger.debug("maint_admin_open edit failed device=%s: %s", device, e)
        await context.bot.send_message(chat_id=query.message.chat_id, text=text, reply_markup=markup)

    return MENU


async def toggle_enabled(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Set the desired state encoded in the menu and reject stale menu versions."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":")
    if len(parts) != 4 or parts[0] != "maint_admin_set_enabled":
        # Old toggle buttons carried no expected version and could reverse a
        # state twice after a double click. Refresh instead of applying them.
        if len(parts) == 2 and parts[0] == "maint_admin_toggle" and menu_builder.is_device(parts[1]):
            await query.answer("این دکمه قدیمی است؛ منو را دوباره باز کنید.")
            text, markup = await _render_device_menu_text(parts[1])
            await query.edit_message_text(text=text, reply_markup=markup)
            return MENU
        await _not_found_alert(query)
        return ConversationHandler.END

    _, device, desired_value, version_value = parts
    if (
        not menu_builder.is_device(device)
        or desired_value not in {"0", "1"}
        or not version_value.isdigit()
    ):
        await _not_found_alert(query)
        return ConversationHandler.END

    desired_enabled = desired_value == "1"
    expected_version = int(version_value)
    query_id = getattr(query, "id", None)
    operation_id = (
        uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-enabled:{query_id}:{update.effective_user.id}").hex
        if query_id else uuid.uuid4().hex
    )
    applied = await maintenance_repository.set_enabled(
        device, desired_enabled,
        operation_id=operation_id,
        admin_id=update.effective_user.id,
        expected_version=expected_version,
    )
    audit_result = await flush_pending_admin_audits()
    current_enabled, current_version = await maintenance_repository.get_enabled_state(device)

    if audit_result["pending"]:
        answer = "✅ وضعیت ذخیره شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند."
    elif applied:
        answer = "✅ به‌روزرسانی شد."
    elif current_version != expected_version:
        answer = "این منو قدیمی است؛ وضعیت جدید بارگذاری شد."
    else:
        answer = "✅ این تغییر قبلاً اعمال شده بود."

    await query.answer(answer)
    text, markup = await _render_device_menu_text(device)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def show_item_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """callback_data: maint_admin_item:{device}:{item_key}."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 2)
    if len(parts) != 3:
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key = parts

    if not menu_builder.is_device(device) or item_key not in maintenance_catalog.ITEM_KEYS:
        await _not_found_alert(query)
        return ConversationHandler.END

    await query.answer()
    text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def start_add_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """callback_data: maint_admin_add:{device}:{item_key}:{content_type}."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 3)
    if len(parts) != 4:
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key, content_type = parts

    if (
        not menu_builder.is_device(device)
        or item_key not in maintenance_catalog.ITEM_KEYS
        or content_type not in _VALID_CONTENT_TYPES
    ):
        await _not_found_alert(query)
        return ConversationHandler.END

    await query.answer()
    label = maintenance_catalog.get_label(item_key)
    await query.edit_message_text(
        text=f"در حال افزودن آیتم برای «{device} / {label}».\n\n{_ADD_PROMPTS[content_type]}"
    )

    query_id = getattr(query, "id", None)
    operation_id = (
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"maintenance-add:{query_id}:{update.effective_user.id}:{device}:{item_key}:{content_type}",
        ).hex
        if query_id else uuid.uuid4().hex
    )
    context.user_data["maint_admin_pending"] = {
        "device": device,
        "item_key": item_key,
        "content_type": content_type,
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "operation_id": operation_id,
    }
    return {"text": AWAITING_TEXT, "photo": AWAITING_PHOTO, "video": AWAITING_VIDEO}[content_type]


async def _save_and_return_to_item_menu(
    update: Update, context: ContextTypes.DEFAULT_TYPE, *, text_content: str | None, file_id: str | None,
) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    pending = context.user_data.get("maint_admin_pending")
    if not pending:
        await update.message.reply_text("خطای داخلی — لطفاً دوباره از روی «🔧 مدیریت تعمیرات» شروع کنید.")
        return ConversationHandler.END

    device, item_key, content_type = pending["device"], pending["item_key"], pending["content_type"]
    operation_id = pending.setdefault("operation_id", uuid.uuid4().hex)
    try:
        applied = await maintenance_repository.add_item(
            device, item_key, content_type, text_content, file_id,
            operation_id=operation_id,
            admin_id=update.effective_user.id,
        )
        audit_result = await flush_pending_admin_audits()
    except Exception as e:
        logger.exception(
            "maintenance add could not be committed device=%s item_key=%s operation_id=%s",
            device, item_key, operation_id,
        )
        await update.message.reply_text(
            "❌ ذخیره انجام نشد. درخواست شما نگه داشته شده؛ یک بار دیگر همان متن/رسانه را ارسال کنید."
        )
        return {
            "text": AWAITING_TEXT, "photo": AWAITING_PHOTO, "video": AWAITING_VIDEO,
        }[content_type]

    context.user_data.pop("maint_admin_pending", None)
    if audit_result["pending"]:
        confirmation = "✅ ذخیره شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند."
    elif applied:
        confirmation = "✅ ذخیره شد."
    else:
        confirmation = "✅ این آیتم قبلاً ذخیره شده بود؛ از درج تکراری جلوگیری شد."
    await update.message.reply_text(confirmation)

    text, markup = await _render_item_menu_text(device, item_key)
    try:
        await context.bot.edit_message_text(
            chat_id=pending["chat_id"], message_id=pending["message_id"], text=text, reply_markup=markup,
        )
    except Exception as e:
        logger.warning("Could not refresh item menu after add: %s", e)
        try:
            await context.bot.send_message(chat_id=pending["chat_id"], text=text, reply_markup=markup)
        except Exception as notice_error:
            logger.warning("maintenance menu refresh fallback failed type=%s", type(notice_error).__name__)

    return MENU


async def receive_text_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await _save_and_return_to_item_menu(update, context, text_content=update.message.text, file_id=None)


async def receive_photo_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    photo = update.message.photo[-1]
    return await _save_and_return_to_item_menu(
        update, context, text_content=update.message.caption, file_id=photo.file_id,
    )


async def receive_video_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    video = update.message.video
    return await _save_and_return_to_item_menu(
        update, context, text_content=update.message.caption, file_id=video.file_id,
    )


async def remind_text_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("لطفاً متن مدنظرتون رو بفرستید، یا /cancel بزنید.")


async def remind_photo_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("لطفاً یه عکس بفرستید، یا /cancel بزنید.")


async def remind_video_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("لطفاً یه ویدیو بفرستید، یا /cancel بزنید.")


async def ask_clear_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """callback_data: maint_admin_clear_ask:{device}:{item_key}."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 2)
    if len(parts) != 3:
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key = parts

    if not menu_builder.is_device(device) or item_key not in maintenance_catalog.ITEM_KEYS:
        await _not_found_alert(query)
        return ConversationHandler.END

    item_count, content_revision = await maintenance_repository.get_item_clear_snapshot(device, item_key)
    if item_count <= 0:
        await _not_found_alert(query)
        return MENU
    label = maintenance_catalog.get_label(item_key)

    await query.answer()
    await query.edit_message_text(
        text=(
            f"⚠️ مطمئنید می‌خواید همه‌ی {item_count} آیتم «{label}» رو پاک کنید؟\n"
            "این عمل قابل بازگشت نیست."
        ),
        reply_markup=InlineKeyboardMarkup([
            [styled_button(
                "بله، پاک کن", DANGER,
                callback_data=f"maint_admin_clear_do:{device}:{item_key}:{content_revision}",
            )],
            [InlineKeyboardButton("انصراف", callback_data=f"maint_admin_clear_no:{device}:{item_key}")],
        ]),
    )
    return MENU


async def do_clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """callback_data: maint_admin_clear_do:{device}:{item_key}:{revision}."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 3)
    if len(parts) != 4 or not parts[3].isdigit():
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key, revision_value = parts

    if not menu_builder.is_device(device) or item_key not in maintenance_catalog.ITEM_KEYS:
        await _not_found_alert(query)
        return ConversationHandler.END

    expected_revision = int(revision_value)
    query_id = getattr(query, "id", None)
    operation_id = (
        uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-clear:{query_id}:{update.effective_user.id}").hex
        if query_id else uuid.uuid4().hex
    )
    applied = await maintenance_repository.clear_item(
        device, item_key,
        operation_id=operation_id,
        admin_id=update.effective_user.id,
        expected_revision=expected_revision,
    )
    if not applied:
        await query.answer(
            "این تأییدیه قدیمی است یا محتوا قبلاً تغییر کرده؛ چیزی حذف نشد. منو را دوباره باز کنید.",
            show_alert=True,
        )
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU

    audit_result = await flush_pending_admin_audits()

    if audit_result["pending"]:
        answer = "✅ پاک‌سازی انجام شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند."
    else:
        answer = "✅ پاک شد."

    await query.answer(answer)
    text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """callback_data: maint_admin_clear_no:{device}:{item_key}."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 2)
    if len(parts) != 3:
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key = parts

    if not menu_builder.is_device(device) or item_key not in maintenance_catalog.ITEM_KEYS:
        await _not_found_alert(query)
        return ConversationHandler.END

    await query.answer()
    text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def exit_to_device(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """callback_data: maint_admin_exit:{device}. بازگشت به صفحه‌ی ۸-دکمه‌ای
    دستگاه، با همان دکمه‌ی «مدیریت تعمیرات» که maintenance_callbacks.with_maintenance_button
    برای ادمین اضافه می‌کند (تا از همین‌جا دوباره بشود وارد این مکالمه شد)."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    _, device = query.data.split(":", 1)
    context.user_data.pop("maint_admin_pending", None)

    if not menu_builder.is_device(device):
        await _not_found_alert(query)
        return ConversationHandler.END

    line = menu_builder.get_device_line(device)
    reply_markup = menu_builder.get_device_detail_markup(device, line)
    reply_markup = await maintenance_callbacks.with_maintenance_button(
        reply_markup, device, update.effective_user.id,
    )

    await query.answer()
    try:
        await query.edit_message_reply_markup(reply_markup=reply_markup)
    except Exception as e:
        logger.debug("maint_admin_exit markup refresh failed device=%s: %s", device, e)

    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("maint_admin_pending", None)
    await update.message.reply_text("لغو شد.")
    return ConversationHandler.END


async def handle_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """هم‌الگو با equipment_admin_edit.handle_edit_timeout."""
    context.user_data.pop("maint_admin_pending", None)
    if update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⏳ زمان مدیریت تعمیرات تمام شد. برای شروع دوباره روی «🔧 مدیریت تعمیرات و نگهداری» بزنید.",
        )


maintenance_admin_conversation = ConversationHandler(
    entry_points=[CallbackQueryHandler(start_admin_menu, pattern=r"^maint_admin_open:")],
    states={
        MENU: [
            CallbackQueryHandler(start_admin_menu, pattern=r"^maint_admin_open:"),
            CallbackQueryHandler(toggle_enabled, pattern=r"^maint_admin_set_enabled:"),
            CallbackQueryHandler(toggle_enabled, pattern=r"^maint_admin_toggle:"),
            CallbackQueryHandler(show_item_menu, pattern=r"^maint_admin_item:"),
            CallbackQueryHandler(start_add_item, pattern=r"^maint_admin_add:"),
            CallbackQueryHandler(ask_clear_confirm, pattern=r"^maint_admin_clear_ask:"),
            CallbackQueryHandler(do_clear, pattern=r"^maint_admin_clear_do:"),
            CallbackQueryHandler(cancel_clear, pattern=r"^maint_admin_clear_no:"),
            CallbackQueryHandler(exit_to_device, pattern=r"^maint_admin_exit:"),
        ],
        AWAITING_TEXT: [
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_text_item),
            MessageHandler(~filters.COMMAND, remind_text_needed),
        ],
        AWAITING_PHOTO: [
            MessageHandler(filters.PHOTO, receive_photo_item),
            MessageHandler(~filters.COMMAND, remind_photo_needed),
        ],
        AWAITING_VIDEO: [
            MessageHandler(filters.VIDEO, receive_video_item),
            MessageHandler(~filters.COMMAND, remind_video_needed),
        ],
        ConversationHandler.TIMEOUT: [TypeHandler(Update, handle_timeout)],
    },
    fallbacks=[CommandHandler("cancel", cancel)],
    conversation_timeout=_CONVERSATION_TIMEOUT_SECONDS,
    name="maintenance_admin_edit",
)
