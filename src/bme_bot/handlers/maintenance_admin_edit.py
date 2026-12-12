# src/bme_bot/handlers/maintenance_admin_edit.py
#
# فاز M1: مدیریت بخش «تعمیرات و نگهداری» توسط
# ادمین — فعال/غیرفعال‌کردن per-device، افزودن، ویرایش متن/کپشن و حذف تکی/کلی آیتم‌ها.
#
# چرا یک منوی صریح (state-machine چندمرحله‌ای)، نه یک حلقه‌ی ضمنی؟
# طرح اولیه («بفرست تا بگی تمومه») رد شد چون ادمین همیشه دقیقاً نمی‌دانست در
# چه مرحله‌ای است. اینجا هر پیام یک «صفحه»ی روشن با دکمه‌های مشخص است: صفحه‌ی
# فهرست زیربخش‌ها → صفحه‌ی مدیریت آیتم‌ها → انتخاب یک آیتم، ویرایش متن/کپشن
# با پیش‌نمایش و تأیید، یا حذف تکی با تأیید؛ افزودن رسانه/متن و پاک‌سازی کلی هم
# همچنان در دسترس است.
#
# --- طراحی state ---
# تقریباً همه‌ی پیمایش (انتخاب زیربخش، افزودن، پاک‌کردن، toggle، خروج) در یک
# state واحد (MENU) زندگی می‌کند، چون هیچ‌کدام منتظر پیام متنی/رسانه‌ای از
# ادمین نیستند — فقط تپ روی دکمه. سه state جدا فقط برای «منتظر پیام واقعی
# هستیم» لازم است: افزودن متن/رسانه و ویرایش متن، همراه با stateهای تأیید.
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

from ..db import maintenance_repository
from ..db.equipment_operation_ledger import flush_pending_admin_audits, operation_exists
from ..keyboards import menu_builder, reply_keyboards
from ..utils.admin import is_admin
from ..utils.button_style import DANGER, styled_button
from ..utils.entities_to_markdown import FLAVOR_RICH, entities_to_markdown
from . import maintenance_callbacks
from .maintenance_admin_common import (
    _clear_pending_preview_keyboard,
    _ensure_current_admin,
    _not_found_alert,
)
from .maintenance_admin_add import (
    AWAITING_TEXT,
    AWAITING_PHOTO,
    AWAITING_VIDEO,
    AWAITING_ADD_CONFIRM,
    start_add_item,
    receive_text_item,
    receive_photo_item,
    receive_video_item,
    confirm_add_item,
    cancel_add_item,
    remind_add_confirmation_needed,
    remind_photo_needed,
    remind_video_needed,
)
from .maintenance_admin_items import (
    AWAITING_EDIT_TEXT,
    AWAITING_EDIT_CONFIRM,
    AWAITING_DELETE_CONFIRM,
    start_edit_item,
    receive_edit_item_text,
    confirm_edit_item,
    cancel_edit_item,
    ask_delete_item_confirm,
    confirm_delete_item,
    cancel_delete_item,
)
from .maintenance_admin_media import (
    AWAITING_MEDIA,
    AWAITING_MEDIA_CONFIRM,
    start_replace_media,
    receive_replacement_photo,
    receive_replacement_video,
    confirm_replace_media,
    cancel_replace_media,
    remind_media_needed,
    remind_media_confirmation_needed,
)
from .maintenance_admin_sections import (
    AWAITING_SECTION_LABEL,
    AWAITING_SECTION_CONFIRM,
    AWAITING_SECTION_DELETE_CONFIRM,
    start_add_section,
    start_rename_section,
    receive_section_label,
    confirm_section_change,
    cancel_section_change,
    ask_delete_section_confirm,
    confirm_delete_section,
    cancel_delete_section,
)
from .maintenance_admin_views import (
    _render_device_menu_text,
    _render_item_menu_text,
    _render_selected_item_menu_text,
    _section_callback,
)
from ..utils.text_chunking import utf16_len
from ..utils.operation_manager import cancel_managed_user_operation

logger = logging.getLogger(__name__)

MENU = "maint_admin_menu"

_CONVERSATION_TIMEOUT_SECONDS = 300


async def _section_label(item_key: str, device: str) -> str:
    section = await maintenance_repository.get_section(device, item_key)
    return section["label"] if section else item_key


async def start_admin_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """ورودی: تپ روی «🔧 مدیریت تعمیرات و نگهداری»، یا بازگشت از یک زیربخش.
    callback_data: maint_admin_open:{device}."""
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer("شما اجازه‌ی دسترسی به این بخش را ندارید.", show_alert=True)
        return ConversationHandler.END
    if not query.message:
        await query.answer("پیام مبدأ در دسترس نیست.", show_alert=True)
        return ConversationHandler.END
    active_pending = (
        context.user_data.get("maint_admin_pending")
        or context.user_data.get("maint_admin_delete_pending")
        or context.user_data.get("maint_admin_section_delete_pending")
    )
    if isinstance(active_pending, dict) and active_pending.get("chat_id") != query.message.chat_id:
        await query.answer("عملیات دیگری در گفت‌وگوی دیگر باز است؛ ابتدا آن را لغو یا تکمیل کنید.", show_alert=True)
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
    if len(parts) != 4 or parts[0] not in {"maint_admin_set_enabled", "te"}:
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
    if not applied:
        applied = await operation_exists(operation_id)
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
    """Section menu callback (compact "mi" prefix; accepts the earlier long prefix)."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 2)
    if len(parts) != 3 or parts[0] not in {"maint_admin_item", "mi"}:
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key = parts

    if not menu_builder.is_device(device) or not await maintenance_repository.get_section(device, item_key):
        await _not_found_alert(query)
        return ConversationHandler.END

    await query.answer()
    text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def show_item_menu_page(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Render one bounded page of the admin item list."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    parts = (query.data or "").split(":")
    if (
        len(parts) != 4
        or parts[0] not in {"maint_admin_item_page", "p"}
        or not menu_builder.is_device(parts[1])
        or not await maintenance_repository.get_section(parts[1], parts[2])
        or not parts[3].isdigit()
    ):
        await _not_found_alert(query)
        return MENU

    page = int(parts[3])
    await query.answer()
    text, markup = await _render_item_menu_text(parts[1], parts[2], page=page)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU

async def show_selected_item_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """callback_data: maint_admin_select:{item_id}:{section_revision}."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    parts = query.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await _not_found_alert(query)
        return ConversationHandler.END

    item_id, expected_revision = int(parts[1]), int(parts[2])
    rendered = await _render_selected_item_menu_text(item_id)
    if not rendered:
        await _not_found_alert(query)
        return MENU
    snapshot, text, markup = rendered
    if int(snapshot[6]) != expected_revision:
        await query.answer("این فهرست قدیمی است؛ آیتم‌ها دوباره بارگذاری شدند.", show_alert=True)
        list_text, list_markup = await _render_item_menu_text(snapshot[0], snapshot[1])
        await query.edit_message_text(text=list_text, reply_markup=list_markup)
        return MENU

    await query.answer()
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def remind_text_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("لطفاً متن مدنظرتون رو بفرستید، یا /cancel بزنید.")


async def ask_clear_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Clear prompt callback uses compact "c:{device}:{key}" (legacy prefix accepted)."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 2)
    if len(parts) != 3 or parts[0] not in {"maint_admin_clear_ask", "c"}:
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key = parts

    if not menu_builder.is_device(device) or not await maintenance_repository.get_section(device, item_key):
        await _not_found_alert(query)
        return ConversationHandler.END

    item_count, content_revision = await maintenance_repository.get_item_clear_snapshot(device, item_key)
    if item_count <= 0:
        await _not_found_alert(query)
        return MENU
    label = await _section_label(item_key, device)

    await query.answer()
    await query.edit_message_text(
        text=(
            f"⚠️ مطمئنید می‌خواید همه‌ی {item_count} آیتم «{label}» رو پاک کنید؟\n"
            "این عمل قابل بازگشت نیست."
        ),
        reply_markup=InlineKeyboardMarkup([
            [styled_button(
                "بله، پاک کن", DANGER,
                callback_data=_section_callback("d", device, item_key, content_revision),
            )],
            [InlineKeyboardButton("انصراف", callback_data=_section_callback("n", device, item_key))],
        ]),
    )
    return MENU


async def do_clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Clear confirmation callback uses compact "d:{device}:{key}:{revision}"."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 3)
    if len(parts) != 4 or parts[0] not in {"maint_admin_clear_do", "d"} or not parts[3].isdigit():
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key, revision_value = parts

    if not menu_builder.is_device(device) or not await maintenance_repository.get_section(device, item_key):
        await _not_found_alert(query)
        return ConversationHandler.END

    expected_revision = int(revision_value)
    query_id = getattr(query, "id", None)
    operation_id = (
        uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-clear:{query_id}:{update.effective_user.id}").hex
        if query_id else uuid.uuid4().hex
    )
    try:
        applied = await maintenance_repository.clear_item(
            device, item_key,
            operation_id=operation_id,
            admin_id=update.effective_user.id,
            expected_revision=expected_revision,
        )
    except Exception as save_error:
        logger.exception("maintenance clear failed device=%s item_key=%s", device, item_key)
        await query.answer("پاک‌سازی انجام نشد؛ هیچ تغییری تأیید نشده است. دوباره تلاش کنید.", show_alert=True)
        return MENU
    if not applied:
        applied = await operation_exists(operation_id)
    if not applied:
        await query.answer(
            "این تأییدیه قدیمی است یا محتوا قبلاً تغییر کرده؛ چیزی حذف نشد. منو را دوباره باز کنید.",
            show_alert=True,
        )
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU

    try:
        audit_result = await flush_pending_admin_audits()
    except Exception as audit_error:
        logger.warning("maintenance clear audit flush deferred type=%s", type(audit_error).__name__)
        audit_result = {"pending": True}

    if audit_result["pending"]:
        answer = "✅ پاک‌سازی انجام شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند."
    else:
        answer = "✅ پاک شد."

    await query.answer(answer)
    text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Clear cancellation callback uses compact "n:{device}:{key}"."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 2)
    if len(parts) != 3 or parts[0] not in {"maint_admin_clear_no", "n"}:
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key = parts

    if not menu_builder.is_device(device) or not await maintenance_repository.get_section(device, item_key):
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
    pending = context.user_data.get("maint_admin_pending")
    await _clear_pending_preview_keyboard(context, pending)
    context.user_data.pop("maint_admin_pending", None)
    context.user_data.pop("maint_admin_delete_pending", None)
    section_delete_pending = context.user_data.pop("maint_admin_section_delete_pending", None)
    if isinstance(section_delete_pending, dict) and section_delete_pending.get("message_id"):
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=section_delete_pending.get("chat_id", query.message.chat_id),
                message_id=section_delete_pending["message_id"], reply_markup=None,
            )
        except Exception as cleanup_error:
            logger.debug("maintenance section exit cleanup skipped type=%s", type(cleanup_error).__name__)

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
    current_chat_id = update.effective_chat.id if update.effective_chat else None
    pending_states = (
        context.user_data.get("maint_admin_pending"),
        context.user_data.get("maint_admin_delete_pending"),
        context.user_data.get("maint_admin_section_delete_pending"),
    )
    if any(
        isinstance(pending, dict)
        and pending.get("chat_id") is not None
        and current_chat_id is not None
        and pending["chat_id"] != current_chat_id
        for pending in pending_states
    ):
        await update.effective_message.reply_text(
            "یک عملیات تعمیرات در گفت‌وگوی دیگری باز است؛ این لغو روی آن تأثیری ندارد."
        )
        return ConversationHandler.END

    await cancel_managed_user_operation(update, context)
    pending = context.user_data.get("maint_admin_pending")
    delete_pending = context.user_data.get("maint_admin_delete_pending")
    section_delete_pending = context.user_data.get("maint_admin_section_delete_pending")
    await _clear_pending_preview_keyboard(context, pending)
    if isinstance(delete_pending, dict) and delete_pending.get("message_id"):
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=delete_pending.get("chat_id", current_chat_id),
                message_id=delete_pending["message_id"],
                reply_markup=None,
            )
        except Exception as cleanup_error:
            logger.debug("maintenance delete cancel cleanup skipped type=%s", type(cleanup_error).__name__)
    context.user_data.pop("maint_admin_pending", None)
    context.user_data.pop("maint_admin_delete_pending", None)
    if isinstance(section_delete_pending, dict) and section_delete_pending.get("message_id"):
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=section_delete_pending.get("chat_id", current_chat_id),
                message_id=section_delete_pending["message_id"], reply_markup=None,
            )
        except Exception as cleanup_error:
            logger.debug("maintenance section delete cancel cleanup skipped type=%s", type(cleanup_error).__name__)
    context.user_data.pop("maint_admin_section_delete_pending", None)
    await update.effective_message.reply_text("لغو شد.")
    return ConversationHandler.END


async def handle_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """هم‌الگو با equipment_admin_edit.handle_edit_timeout."""
    current_chat_id = update.effective_chat.id if update.effective_chat else None
    pending = context.user_data.get("maint_admin_pending")
    delete_pending = context.user_data.get("maint_admin_delete_pending")
    section_delete_pending = context.user_data.get("maint_admin_section_delete_pending")

    pending_matches_chat = (
        isinstance(pending, dict)
        and (pending.get("chat_id") is None or current_chat_id is None or pending.get("chat_id") == current_chat_id)
    )
    delete_matches_chat = (
        isinstance(delete_pending, dict)
        and (delete_pending.get("chat_id") is None or current_chat_id is None or delete_pending.get("chat_id") == current_chat_id)
    )
    if pending_matches_chat:
        await _clear_pending_preview_keyboard(context, pending)
        context.user_data.pop("maint_admin_pending", None)
    if delete_matches_chat:
        if delete_pending.get("message_id"):
            try:
                await context.bot.edit_message_reply_markup(
                    chat_id=delete_pending.get("chat_id", current_chat_id),
                    message_id=delete_pending["message_id"],
                    reply_markup=None,
                )
            except Exception as cleanup_error:
                logger.debug("maintenance delete timeout cleanup skipped type=%s", type(cleanup_error).__name__)
        context.user_data.pop("maint_admin_delete_pending", None)

    section_delete_matches_chat = (
        isinstance(section_delete_pending, dict)
        and (section_delete_pending.get("chat_id") is None or current_chat_id is None or section_delete_pending.get("chat_id") == current_chat_id)
    )
    if section_delete_matches_chat:
        if section_delete_pending.get("message_id"):
            try:
                await context.bot.edit_message_reply_markup(
                    chat_id=section_delete_pending.get("chat_id", current_chat_id),
                    message_id=section_delete_pending["message_id"], reply_markup=None,
                )
            except Exception as cleanup_error:
                logger.debug("maintenance section delete timeout cleanup skipped type=%s", type(cleanup_error).__name__)
        context.user_data.pop("maint_admin_section_delete_pending", None)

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
            CallbackQueryHandler(toggle_enabled, pattern=r"^(?:maint_admin_set_enabled|te):"),
            CallbackQueryHandler(toggle_enabled, pattern=r"^maint_admin_toggle:"),
            CallbackQueryHandler(show_item_menu, pattern=r"^(?:maint_admin_item|mi):"),
            CallbackQueryHandler(show_item_menu_page, pattern=r"^(?:maint_admin_item_page|p):"),
            CallbackQueryHandler(show_selected_item_menu, pattern=r"^maint_admin_select:"),
            CallbackQueryHandler(start_edit_item, pattern=r"^maint_admin_edit_item:"),
            CallbackQueryHandler(ask_delete_item_confirm, pattern=r"^maint_admin_delete_ask:"),
            CallbackQueryHandler(start_add_item, pattern=r"^(?:maint_admin_add|a):"),
            CallbackQueryHandler(ask_clear_confirm, pattern=r"^(?:maint_admin_clear_ask|c):"),
            CallbackQueryHandler(do_clear, pattern=r"^(?:maint_admin_clear_do|d):"),
            CallbackQueryHandler(cancel_clear, pattern=r"^(?:maint_admin_clear_no|n):"),
            CallbackQueryHandler(exit_to_device, pattern=r"^maint_admin_exit:"),
            CallbackQueryHandler(start_add_section, pattern=r"^maint_admin_section_add:"),
            CallbackQueryHandler(start_rename_section, pattern=r"^(?:maint_admin_section_rename|r):"),
            CallbackQueryHandler(ask_delete_section_confirm, pattern=r"^(?:maint_admin_section_delete_ask|s):"),
            CallbackQueryHandler(start_replace_media, pattern=r"^maint_admin_replace_media:"),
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
        AWAITING_EDIT_TEXT: [
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_edit_item_text),
            MessageHandler(~filters.COMMAND, remind_text_needed),
        ],
        AWAITING_ADD_CONFIRM: [
            CallbackQueryHandler(confirm_add_item, pattern=r"^maint_admin_add_confirm:"),
            CallbackQueryHandler(cancel_add_item, pattern=r"^maint_admin_add_cancel:"),
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_text_item),
            MessageHandler(filters.PHOTO, receive_photo_item),
            MessageHandler(filters.VIDEO, receive_video_item),
            MessageHandler(~filters.COMMAND, remind_add_confirmation_needed),
        ],
        AWAITING_EDIT_CONFIRM: [
            CallbackQueryHandler(confirm_edit_item, pattern=r"^maint_admin_edit_confirm:"),
            CallbackQueryHandler(cancel_edit_item, pattern=r"^maint_admin_edit_cancel:"),
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_edit_item_text),
            MessageHandler(~filters.COMMAND, remind_text_needed),
        ],
        AWAITING_DELETE_CONFIRM: [
            CallbackQueryHandler(confirm_delete_item, pattern=r"^maint_admin_delete_confirm:"),
            CallbackQueryHandler(cancel_delete_item, pattern=r"^maint_admin_delete_cancel:"),
        ],
        AWAITING_SECTION_LABEL: [
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_section_label),
            MessageHandler(~filters.COMMAND, remind_text_needed),
        ],
        AWAITING_SECTION_CONFIRM: [
            CallbackQueryHandler(confirm_section_change, pattern=r"^maint_admin_section_confirm:"),
            CallbackQueryHandler(cancel_section_change, pattern=r"^maint_admin_section_cancel:"),
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_section_label),
        ],
        AWAITING_SECTION_DELETE_CONFIRM: [
            CallbackQueryHandler(confirm_delete_section, pattern=r"^(?:maint_admin_section_delete_confirm|sdok):"),
            CallbackQueryHandler(cancel_delete_section, pattern=r"^(?:maint_admin_section_delete_cancel|sdno):"),
        ],
        AWAITING_MEDIA: [
            MessageHandler(filters.PHOTO, receive_replacement_photo),
            MessageHandler(filters.VIDEO, receive_replacement_video),
            MessageHandler(~filters.COMMAND, remind_media_needed),
        ],
        AWAITING_MEDIA_CONFIRM: [
            CallbackQueryHandler(confirm_replace_media, pattern=r"^maint_admin_media_confirm:"),
            CallbackQueryHandler(cancel_replace_media, pattern=r"^maint_admin_media_cancel:"),
            MessageHandler(filters.PHOTO, receive_replacement_photo),
            MessageHandler(filters.VIDEO, receive_replacement_video),
            MessageHandler(~filters.COMMAND, remind_media_confirmation_needed),
        ],
        ConversationHandler.TIMEOUT: [TypeHandler(Update, handle_timeout)],
    },
    fallbacks=[CommandHandler("cancel", cancel)],
    conversation_timeout=_CONVERSATION_TIMEOUT_SECONDS,
    name="maintenance_admin_edit",
)
