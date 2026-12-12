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
from ..utils.text_chunking import utf16_len
from ..utils.operation_manager import cancel_managed_user_operation

logger = logging.getLogger(__name__)

MENU = "maint_admin_menu"
AWAITING_TEXT = "maint_admin_awaiting_text"
AWAITING_PHOTO = "maint_admin_awaiting_photo"
AWAITING_VIDEO = "maint_admin_awaiting_video"
AWAITING_EDIT_TEXT = "maint_admin_awaiting_edit_text"
AWAITING_EDIT_CONFIRM = "maint_admin_awaiting_edit_confirm"
AWAITING_ADD_CONFIRM = "maint_admin_awaiting_add_confirm"
AWAITING_DELETE_CONFIRM = "maint_admin_awaiting_delete_confirm"
AWAITING_SECTION_LABEL = "maint_admin_awaiting_section_label"
AWAITING_SECTION_CONFIRM = "maint_admin_awaiting_section_confirm"
AWAITING_SECTION_DELETE_CONFIRM = "maint_admin_awaiting_section_delete_confirm"
AWAITING_MEDIA = "maint_admin_awaiting_media"
AWAITING_MEDIA_CONFIRM = "maint_admin_awaiting_media_confirm"

_CONVERSATION_TIMEOUT_SECONDS = 300
_ITEMS_PER_PAGE = 12

_VALID_CONTENT_TYPES = frozenset({"text", "photo", "video"})

_ADD_PROMPTS = {
    "text": "متن این آیتم رو بفرستید (یا /cancel برای انصراف):",
    "photo": "عکس رو بفرستید؛ می‌تونید کپشن هم اضافه کنید (یا /cancel):",
    "video": "ویدیو رو بفرستید؛ می‌تونید کپشن هم اضافه کنید (یا /cancel):",
}


def _not_found_alert(query):
    return query.answer("اطلاعاتی یافت نشد.", show_alert=True)


async def _ensure_current_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Re-check permissions and keep one pending maintenance draft bound to its chat."""
    user = update.effective_user
    if user and is_admin(user.id):
        current_chat = getattr(update, "effective_chat", None)
        pending_states = (
            context.user_data.get("maint_admin_pending"),
            context.user_data.get("maint_admin_delete_pending"),
            context.user_data.get("maint_admin_section_delete_pending"),
        )
        for pending in pending_states:
            pending_chat_id = pending.get("chat_id") if isinstance(pending, dict) else None
            if (
                pending_chat_id is not None
                and current_chat is not None
                and pending_chat_id != current_chat.id
            ):
                message = "یک عملیات تعمیرات در گفت‌وگوی دیگری باز است؛ ابتدا همان را تکمیل یا لغو کنید."
                query = getattr(update, "callback_query", None)
                if query:
                    await query.answer(message, show_alert=True)
                else:
                    effective_message = getattr(update, "effective_message", None) or getattr(update, "message", None)
                    if effective_message:
                        await effective_message.reply_text(message)
                return False
        return True

    pending = context.user_data.get("maint_admin_pending")
    await _clear_pending_preview_keyboard(context, pending)
    context.user_data.pop("maint_admin_pending", None)
    context.user_data.pop("maint_admin_delete_pending", None)
    context.user_data.pop("maint_admin_section_delete_pending", None)
    message = "دسترسی ادمین شما برای این عملیات معتبر نیست. از ابتدا وارد شوید."
    query = getattr(update, "callback_query", None)
    if query:
        await query.answer(message, show_alert=True)
    else:
        effective_message = getattr(update, "effective_message", None) or getattr(update, "message", None)
        if effective_message:
            await effective_message.reply_text(message)
    return False


async def _section_label(item_key: str, device: str) -> str:
    section = await maintenance_repository.get_section(device, item_key)
    return section["label"] if section else item_key


def _checked_callback(value: str) -> str:
    if not 1 <= len(value.encode("utf-8")) <= 64:
        raise ValueError("maintenance callback_data exceeds Telegram's 64-byte limit")
    return value


def _section_callback(prefix: str, device: str, item_key: str, *suffix) -> str:
    """Build a compact callback and fail closed if it exceeds Telegram's byte limit."""
    value = ":".join(str(part) for part in (prefix, device, item_key, *suffix))
    return _checked_callback(value)


def _enabled_callback(device: str, desired: bool, version: int) -> str:
    verbose = f"maint_admin_set_enabled:{device}:{int(desired)}:{version}"
    if len(verbose.encode("utf-8")) <= 64:
        return verbose
    return _checked_callback(f"te:{device}:{int(desired)}:{version}")


async def _render_device_menu_text(device: str) -> tuple[str, InlineKeyboardMarkup]:
    enabled, status_version = await maintenance_repository.get_enabled_state(device)
    sections = await maintenance_repository.get_sections(device)
    status_text = "فعال ✅" if enabled else "غیرفعال ❌"
    text = f"🔧 مدیریت تعمیرات و نگهداری — {device}\n\nوضعیت: {status_text}\nزیربخش‌ها: {len(sections)}"
    rows = [[
        InlineKeyboardButton(
            "غیرفعال‌کردن" if enabled else "فعال‌کردن",
            callback_data=_enabled_callback(device, not enabled, status_version),
        )
    ]]
    for section in sections:
        count, label = section["item_count"], section["label"]
        rows.append([InlineKeyboardButton(
            f"{label} ({count} آیتم)" if count else f"{label} (خالی)",
            callback_data=_section_callback("mi", device, section["item_key"]),
        )])
    rows.append([InlineKeyboardButton("➕ افزودن زیربخش جدید", callback_data=f"maint_admin_section_add:{device}")])
    rows.append([InlineKeyboardButton("⬅️ بازگشت به دستگاه", callback_data=f"maint_admin_exit:{device}")])

    return text, InlineKeyboardMarkup(rows)


async def _render_item_menu_text(
    device: str, item_key: str, *, page: int = 0,
) -> tuple[str, InlineKeyboardMarkup]:
    section = await maintenance_repository.get_section(device, item_key)
    if not section:
        return "این زیربخش وجود ندارد یا حذف شده است.", InlineKeyboardMarkup([
            [InlineKeyboardButton("⬅️ بازگشت", callback_data=f"maint_admin_open:{device}")]
        ])
    items = await maintenance_repository.get_items_with_ids(device, item_key)
    label = section["label"]
    page_count = max(1, (len(items) + _ITEMS_PER_PAGE - 1) // _ITEMS_PER_PAGE)
    page = max(0, min(int(page), page_count - 1))
    start = page * _ITEMS_PER_PAGE
    page_items = items[start:start + _ITEMS_PER_PAGE]

    text = (
        f"«{label}» — دستگاه: {device}\n\n"
        f"تعداد آیتم فعلی: {len(items)} | صفحه {page + 1} از {page_count}"
    )
    rows = [
        [InlineKeyboardButton("➕ افزودن متن", callback_data=_section_callback("a", device, item_key, "t"))],
        [InlineKeyboardButton("➕ افزودن عکس", callback_data=_section_callback("a", device, item_key, "p"))],
        [InlineKeyboardButton("➕ افزودن ویدیو", callback_data=_section_callback("a", device, item_key, "v"))],
    ]

    type_labels = {"text": "متن", "photo": "عکس", "video": "ویدیو"}
    for index, (item_id, content_type, text_content, file_id, _order, revision) in enumerate(page_items, start=start + 1):
        preview = (text_content or "").replace("\n", " ").strip()
        if not preview:
            preview = "بدون کپشن" if file_id else "محتوای خالی"
        if len(preview) > 30:
            preview = preview[:27] + "..."
        button_text = f"#{index} {type_labels.get(content_type, 'آیتم')} — {preview}"
        rows.append([
            InlineKeyboardButton(
                button_text,
                callback_data=f"maint_admin_select:{item_id}:{revision}",
            )
        ])

    if page_count > 1:
        navigation = []
        if page > 0:
            navigation.append(InlineKeyboardButton(
                "⬅️ قبلی", callback_data=_section_callback("p", device, item_key, page - 1),
            ))
        if page < page_count - 1:
            navigation.append(InlineKeyboardButton(
                "بعدی ➡️", callback_data=_section_callback("p", device, item_key, page + 1),
            ))
        rows.append(navigation)

    if items:
        rows.append([styled_button(
            "🗑 پاک‌کردن کل زیربخش", DANGER, callback_data=_section_callback("c", device, item_key),
        )])
    rows.append([InlineKeyboardButton(
        "✏️ تغییر نام زیربخش",
        callback_data=_section_callback("r", device, item_key, section["version"]),
    )])
    if section["is_custom"] and not items:
        rows.append([styled_button(
            "🗑 حذف زیربخش خالی", DANGER,
            callback_data=_section_callback("s", device, item_key, section["version"]),
        )])
    rows.append([InlineKeyboardButton("⬅️ بازگشت به فهرست زیربخش‌ها", callback_data=f"maint_admin_open:{device}")])

    return text, InlineKeyboardMarkup(rows)


async def _render_selected_item_menu_text(item_id: int):
    snapshot = await maintenance_repository.get_item_snapshot(item_id)
    if not snapshot:
        return None

    device, item_key, content_type, text_content, file_id, display_order, revision = snapshot
    section = await maintenance_repository.get_section(device, item_key)
    if not menu_builder.is_device(device) or not section:
        return None

    type_label = {"text": "متن", "photo": "عکس", "video": "ویدیو"}.get(content_type, content_type)
    preview = (text_content or "").strip() or "متن یا کپشنی ثبت نشده است."
    if len(preview) > 500:
        preview = preview[:497] + "..."
    media_line = f"\nشناسهٔ فایل تلگرام: ثبت شده" if file_id else ""
    text = (
        f"آیتم #{item_id} — {type_label}\n"
        f"دستگاه: {device} | زیربخش: {section['label']}\n"
        f"ترتیب نمایش: {display_order + 1}{media_line}\n\n"
        f"محتوا / کپشن فعلی:\n{preview}"
    )
    item_actions = [
        [InlineKeyboardButton(
            "✏️ ویرایش متن / کپشن",
            callback_data=f"maint_admin_edit_item:{item_id}:{revision}",
        )],
    ]
    if content_type in {"photo", "video"}:
        item_actions.append([InlineKeyboardButton(
            "🔄 جایگزینی فایل رسانه",
            callback_data=f"maint_admin_replace_media:{item_id}:{revision}",
        )])
    item_actions.extend([
        [styled_button(
            "🗑 حذف همین آیتم", DANGER,
            callback_data=f"maint_admin_delete_ask:{item_id}:{revision}",
        )],
        [InlineKeyboardButton(
            "⬅️ بازگشت به فهرست آیتم‌ها",
            callback_data=_section_callback("mi", device, item_key),
        )],
    ])
    markup = InlineKeyboardMarkup(item_actions)
    return snapshot, text, markup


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


async def start_edit_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start an edit after checking the item's current section revision."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    parts = query.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await _not_found_alert(query)
        return ConversationHandler.END

    item_id, expected_revision = int(parts[1]), int(parts[2])
    snapshot = await maintenance_repository.get_item_snapshot(item_id)
    if not snapshot or not menu_builder.is_device(snapshot[0]) or not await maintenance_repository.get_section(snapshot[0], snapshot[1]):
        await _not_found_alert(query)
        return MENU
    device, item_key, content_type = snapshot[0], snapshot[1], snapshot[2]
    if int(snapshot[6]) != expected_revision:
        await query.answer("این دکمه قدیمی است؛ منو را دوباره باز کنید.", show_alert=True)
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU

    await query.answer()
    await query.edit_message_text(
        text=(
            f"ویرایش آیتم #{item_id} از «{(await maintenance_repository.get_section(device, item_key))['label']}»\n\n"
            "متن جدید را بفرستید. برای آیتم رسانه‌ای، این متن جایگزین کپشن می‌شود.\n"
            "برای انصراف /cancel را بفرستید."
        )
    )
    context.user_data["maint_admin_pending"] = {
        "kind": "edit",
        "device": device,
        "item_key": item_key,
        "item_id": item_id,
        "content_type": content_type,
        "expected_revision": expected_revision,
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
    }
    return AWAITING_EDIT_TEXT


async def receive_edit_item_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "edit":
        await update.effective_message.reply_text("درخواست ویرایش منقضی شده است؛ از منوی تعمیرات دوباره شروع کنید.")
        return ConversationHandler.END

    new_text = entities_to_markdown(
        update.effective_message.text, getattr(update.effective_message, "entities", None), flavor=FLAVOR_RICH,
    )
    if new_text in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        await _clear_pending_preview_keyboard(context, pending)
        context.user_data.pop("maint_admin_pending", None)
        await update.effective_message.reply_text("ویرایش تعمیرات به‌خاطر انتخاب دکمهٔ منو لغو شد؛ تغییری ذخیره نشد.")
        text, markup = await _render_item_menu_text(pending["device"], pending["item_key"])
        try:
            await context.bot.edit_message_text(
                chat_id=pending["chat_id"], message_id=pending["message_id"],
                text=text, reply_markup=markup,
            )
        except Exception as refresh_error:
            logger.warning(
                "maintenance menu refresh after edit cancellation failed type=%s",
                type(refresh_error).__name__,
            )
            try:
                await context.bot.send_message(
                    chat_id=pending["chat_id"], text=text, reply_markup=markup,
                )
            except Exception as notice_error:
                logger.warning(
                    "maintenance menu fallback after edit cancellation failed type=%s",
                    type(notice_error).__name__,
                )
        return MENU
    if not isinstance(new_text, str) or not new_text.strip():
        await update.effective_message.reply_text("متن خالی قابل ثبت نیست؛ متن جدید را بفرستید یا /cancel کنید.")
        return AWAITING_EDIT_TEXT

    token = uuid.uuid4().hex
    preview_body = new_text
    if utf16_len(preview_body) > 3500:
        preview_body = preview_body[:1700] + "\n\n… ادامهٔ متن در پیش‌نمایش کوتاه شده است."
    preview = f"پیش‌نمایش ویرایش آیتم #{pending['item_id']}:\n\n{preview_body}\n\nتغییر هنوز ذخیره نشده است."
    try:
        reply = await update.effective_message.reply_text(
            preview,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ تأیید و ذخیره", callback_data=f"maint_admin_edit_confirm:{token}")],
                [InlineKeyboardButton("لغو ویرایش", callback_data=f"maint_admin_edit_cancel:{token}")],
            ]),
        )
    except Exception as preview_error:
        logger.warning(
            "maintenance edit preview failed item_id=%s error_type=%s",
            pending.get("item_id"), type(preview_error).__name__,
        )
        await update.effective_message.reply_text("پیش‌نمایش ارسال نشد؛ هیچ تغییری ذخیره نشده است. دوباره تلاش کنید.")
        return AWAITING_EDIT_TEXT

    old_confirmation = pending.get("confirmation_message_id")
    reply_id = getattr(reply, "message_id", None)
    pending["pending_text"] = new_text
    pending["confirmation_token"] = token
    pending["confirmation_message_id"] = reply_id if type(reply_id) is int else None
    pending["operation_id"] = uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-edit:{token}").hex
    if old_confirmation and old_confirmation != pending["confirmation_message_id"]:
        await _clear_pending_preview_keyboard(context, {
            "confirmation_message_id": old_confirmation,
            "confirmation_chat_id": pending["chat_id"],
        })
    return AWAITING_EDIT_CONFIRM


async def _edit_confirmation_matches(query, pending: dict, action: str) -> bool:
    token = pending.get("confirmation_token")
    if not token or query.data != f"maint_admin_edit_{action}:{token}":
        await query.answer("این دکمه مربوط به پیش‌نمایش قدیمی است.", show_alert=True)
        return False
    expected_message_id = pending.get("confirmation_message_id")
    actual_message_id = getattr(getattr(query, "message", None), "message_id", None)
    if expected_message_id is not None and actual_message_id != expected_message_id:
        await query.answer("این دکمه مربوط به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_edit_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "edit":
        await query.answer("پیش‌نمایش ویرایش منقضی شده است.", show_alert=True)
        return MENU
    if not await _edit_confirmation_matches(query, pending, "confirm"):
        return AWAITING_EDIT_CONFIRM

    try:
        applied = await maintenance_repository.update_item_text(
            pending["device"], pending["item_key"], pending["item_id"], pending["pending_text"],
            expected_revision=pending["expected_revision"],
            operation_id=pending["operation_id"],
            admin_id=update.effective_user.id,
        )
    except Exception:
        logger.exception(
            "maintenance item edit failed device=%s item=%s id=%s",
            pending.get("device"), pending.get("item_key"), pending.get("item_id"),
        )
        await query.answer("ذخیره انجام نشد؛ پیش‌نمایش را دوباره تأیید کنید.", show_alert=True)
        return AWAITING_EDIT_CONFIRM

    audit_result = {"pending": False}
    if not applied:
        # A duplicate callback for an already committed operation is not a stale edit.
        # The repository keeps its established False return for exact replays; consult
        # the durable ledger to distinguish that case from a rolled-back stale update.
        applied = await operation_exists(pending["operation_id"])
    if applied:
        try:
            audit_result = await flush_pending_admin_audits()
        except Exception as audit_error:
            logger.warning("maintenance edit audit flush deferred type=%s", type(audit_error).__name__)

    device, item_key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_pending", None)
    if not applied:
        await query.answer("محتوا از زمان بازشدن فرم تغییر کرده؛ ویرایش اعمال نشد.", show_alert=True)
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU

    answer = (
        "✅ متن ذخیره شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند."
        if audit_result.get("pending") else "✅ متن / کپشن با موفقیت ویرایش شد."
    )
    await query.answer(answer)
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _snapshot, text, markup = rendered
        await query.edit_message_text(text=text, reply_markup=markup)
    else:
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_edit_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "edit":
        await query.answer("پیش‌نمایش ویرایش منقضی شده است.", show_alert=True)
        return MENU
    if not await _edit_confirmation_matches(query, pending, "cancel"):
        return AWAITING_EDIT_CONFIRM

    device, item_key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_pending", None)
    await query.answer("ویرایش لغو شد.")
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _snapshot, text, markup = rendered
    else:
        text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def ask_delete_item_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    parts = query.data.split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await _not_found_alert(query)
        return ConversationHandler.END
    item_id, expected_revision = int(parts[1]), int(parts[2])
    snapshot = await maintenance_repository.get_item_snapshot(item_id)
    if not snapshot or not menu_builder.is_device(snapshot[0]) or not await maintenance_repository.get_section(snapshot[0], snapshot[1]):
        await _not_found_alert(query)
        return MENU
    device, item_key = snapshot[0], snapshot[1]
    if int(snapshot[6]) != expected_revision:
        await query.answer("این فهرست قدیمی است؛ هیچ آیتمی حذف نشد.", show_alert=True)
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU

    token = uuid.uuid4().hex
    context.user_data["maint_admin_delete_pending"] = {
        "token": token, "device": device, "item_key": item_key,
        "chat_id": query.message.chat_id if query.message else None,
        "item_id": item_id, "expected_revision": expected_revision,
        "message_id": getattr(query.message, "message_id", None),
        "operation_id": uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-delete:{token}").hex,
    }
    await query.answer()
    await query.edit_message_text(
        text=(
            f"⚠️ آیتم #{item_id} از «{(await maintenance_repository.get_section(device, item_key))['label']}» حذف شود؟\n"
            "این عملیات فقط همین آیتم را حذف می‌کند."
        ),
        reply_markup=InlineKeyboardMarkup([
            [styled_button("بله، فقط همین آیتم حذف شود", DANGER, callback_data=f"maint_admin_delete_confirm:{token}")],
            [InlineKeyboardButton("انصراف", callback_data=f"maint_admin_delete_cancel:{token}")],
        ]),
    )
    return AWAITING_DELETE_CONFIRM


async def _delete_confirmation_matches(query, pending: dict, action: str) -> bool:
    token = pending.get("token")
    if not token or query.data != f"maint_admin_delete_{action}:{token}":
        await query.answer("این تأییدیه قدیمی است.", show_alert=True)
        return False
    expected_message_id = pending.get("message_id")
    actual_message_id = getattr(getattr(query, "message", None), "message_id", None)
    if type(expected_message_id) is int and actual_message_id != expected_message_id:
        await query.answer("این تأییدیه متعلق به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_delete_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_delete_pending")
    if not isinstance(pending, dict):
        await query.answer("تأییدیه حذف منقضی شده است.", show_alert=True)
        return MENU
    if not await _delete_confirmation_matches(query, pending, "confirm"):
        return AWAITING_DELETE_CONFIRM

    try:
        applied = await maintenance_repository.delete_single_item(
            pending["device"], pending["item_key"], pending["item_id"],
            expected_revision=pending["expected_revision"],
            operation_id=pending["operation_id"],
            admin_id=update.effective_user.id,
        )
    except Exception:
        logger.exception(
            "maintenance item delete failed device=%s item=%s id=%s",
            pending.get("device"), pending.get("item_key"), pending.get("item_id"),
        )
        await query.answer("حذف انجام نشد؛ تأییدیه را دوباره بررسی کنید.", show_alert=True)
        return AWAITING_DELETE_CONFIRM

    audit_result = {"pending": False}
    if not applied:
        applied = await operation_exists(pending["operation_id"])
    if applied:
        try:
            audit_result = await flush_pending_admin_audits()
        except Exception as audit_error:
            logger.warning("maintenance delete audit flush deferred type=%s", type(audit_error).__name__)

    device, item_key = pending["device"], pending["item_key"]
    context.user_data.pop("maint_admin_delete_pending", None)
    if not applied:
        await query.answer("محتوا تغییر کرده یا آیتم حذف شده است؛ عملیات انجام نشد.", show_alert=True)
    elif audit_result.get("pending"):
        await query.answer("✅ آیتم حذف شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند.")
    else:
        await query.answer("✅ آیتم حذف شد.")

    text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_delete_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_delete_pending")
    if not isinstance(pending, dict):
        await query.answer("تأییدیه حذف منقضی شده است.", show_alert=True)
        return MENU
    if not await _delete_confirmation_matches(query, pending, "cancel"):
        return AWAITING_DELETE_CONFIRM

    device, item_key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_delete_pending", None)
    await query.answer("حذف لغو شد.")
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _snapshot, text, markup = rendered
    else:
        text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def start_add_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Add callback uses compact "a:{device}:{key}:{t|p|v}" (legacy prefix accepted)."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END


    query = update.callback_query
    parts = query.data.split(":", 3)
    if len(parts) != 4 or parts[0] not in {"maint_admin_add", "a"}:
        await _not_found_alert(query)
        return ConversationHandler.END
    _, device, item_key, content_type = parts
    content_type = {"t": "text", "p": "photo", "v": "video"}.get(content_type, content_type)

    if (
        not menu_builder.is_device(device)
        or not await maintenance_repository.get_section(device, item_key)
        or content_type not in _VALID_CONTENT_TYPES
    ):
        await _not_found_alert(query)
        return ConversationHandler.END

    previous_pending = context.user_data.get("maint_admin_pending")
    await _clear_pending_preview_keyboard(context, previous_pending)
    context.user_data.pop("maint_admin_pending", None)
    context.user_data.pop("maint_admin_delete_pending", None)

    await query.answer()
    section = await maintenance_repository.get_section(device, item_key)
    label = section["label"] if section else item_key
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
        "kind": "add",
        "content_type": content_type,
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "operation_id": operation_id,
    }
    return {"text": AWAITING_TEXT, "photo": AWAITING_PHOTO, "video": AWAITING_VIDEO}[content_type]


async def _clear_pending_preview_keyboard(
    context: ContextTypes.DEFAULT_TYPE, pending: dict | None,
) -> None:
    """Disable the most recent preview buttons when a draft is retired or replaced."""
    if not isinstance(pending, dict):
        return
    message_id = pending.get("confirmation_message_id")
    chat_id = pending.get("confirmation_chat_id") or pending.get("chat_id")
    if type(message_id) is not int or chat_id is None:
        return
    try:
        await context.bot.edit_message_reply_markup(
            chat_id=chat_id, message_id=message_id, reply_markup=None,
        )
    except Exception as cleanup_error:
        logger.debug(
            "maintenance add confirmation cleanup skipped error_type=%s",
            type(cleanup_error).__name__,
        )


def _add_confirmation_markup(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تأیید و افزودن", callback_data=f"maint_admin_add_confirm:{token}")],
        [InlineKeyboardButton("❌ لغو افزودن", callback_data=f"maint_admin_add_cancel:{token}")],
    ])


async def _cancel_add_on_menu_button(
    update: Update, context: ContextTypes.DEFAULT_TYPE, *,
    content_type: str, text_content: str | None,
) -> bool:
    """Treat reply-keyboard navigation as cancellation, never as maintenance content."""
    if content_type != "text" or not isinstance(text_content, str):
        return False
    if text_content not in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        return False
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "add":
        return False

    await _clear_pending_preview_keyboard(context, pending)
    context.user_data.pop("maint_admin_pending", None)
    await update.effective_message.reply_text("افزودن تعمیرات با انتخاب دکمهٔ منو لغو شد؛ چیزی ذخیره نشد.")
    text, markup = await _render_item_menu_text(pending["device"], pending["item_key"])
    try:
        await context.bot.edit_message_text(
            chat_id=pending["chat_id"], message_id=pending["message_id"],
            text=text, reply_markup=markup,
        )
    except Exception as refresh_error:
        logger.warning(
            "maintenance menu refresh after add cancellation failed type=%s",
            type(refresh_error).__name__,
        )
        try:
            await context.bot.send_message(
                chat_id=pending["chat_id"], text=text, reply_markup=markup,
            )
        except Exception as notice_error:
            logger.warning(
                "maintenance menu fallback after add cancellation failed type=%s",
                type(notice_error).__name__,
            )
    return True


async def _preview_add_item(
    update: Update, context: ContextTypes.DEFAULT_TYPE, *,
    content_type: str, text_content: str | None, file_id: str | None,
) -> int:
    """Show a draft and require an explicit, message-bound confirmation before INSERT."""
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    if await _cancel_add_on_menu_button(
        update, context, content_type=content_type, text_content=text_content,
    ):
        return MENU

    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "add":
        await update.effective_message.reply_text(
            "درخواست افزودن منقضی شده است؛ از منوی تعمیرات دوباره شروع کنید."
        )
        return ConversationHandler.END

    expected_type = pending.get("content_type")
    if content_type != expected_type:
        await update.effective_message.reply_text(
            "نوع محتوای ارسالی با نوع انتخاب‌شده یکی نیست. برای تغییر نوع، /cancel بزنید "
            "و افزودن را دوباره شروع کنید."
        )
        return AWAITING_ADD_CONFIRM if pending.get("confirmation_token") else {
            "text": AWAITING_TEXT, "photo": AWAITING_PHOTO, "video": AWAITING_VIDEO,
        }.get(expected_type, ConversationHandler.END)

    if content_type == "text":
        if not isinstance(text_content, str) or not text_content.strip():
            await update.effective_message.reply_text("متن خالی قابل ثبت نیست؛ متن را دوباره بفرستید.")
            return AWAITING_TEXT
        file_id = None
    else:
        if not isinstance(file_id, str) or not file_id.strip():
            await update.effective_message.reply_text("شناسهٔ رسانه دریافت نشد؛ فایل را دوباره ارسال کنید.")
            return AWAITING_PHOTO if content_type == "photo" else AWAITING_VIDEO
        if text_content is not None and not isinstance(text_content, str):
            await update.effective_message.reply_text("کپشن معتبر نیست؛ رسانه را دوباره ارسال کنید.")
            return AWAITING_PHOTO if content_type == "photo" else AWAITING_VIDEO

    device, item_key = pending["device"], pending["item_key"]
    section = await maintenance_repository.get_section(device, item_key)
    label = section["label"] if section else item_key
    type_label = {"text": "متن", "photo": "عکس", "video": "ویدیو"}[content_type]
    preview_body = text_content or ("بدون کپشن" if content_type != "text" else "")
    if utf16_len(preview_body) > 3500:
        preview_body = preview_body[:1700] + "\n\n… ادامهٔ محتوا در پیش‌نمایش کوتاه شده است."
    if content_type == "text":
        preview_source = preview_body
    else:
        preview_source = (
            "رسانهٔ ارسالی در پیام قبلی نمایش داده شده است.\n"
            f"کپشن:\n{preview_body}"
        )
    preview = (
        f"پیش‌نمایش افزودن آیتم جدید\n"
        f"دستگاه: {device}\n"
        f"زیربخش: {label}\n"
        f"نوع: {type_label}\n\n"
        f"{preview_source}\n\n"
        "هنوز در دیتابیس ذخیره نشده است. برای ثبت، تأیید کنید."
    )
    token = uuid.uuid4().hex
    try:
        confirmation_message = await update.effective_message.reply_text(
            preview, reply_markup=_add_confirmation_markup(token),
        )
    except Exception as preview_error:
        logger.warning(
            "maintenance add preview failed device=%s item_key=%s error_type=%s",
            device, item_key, type(preview_error).__name__,
        )
        await update.effective_message.reply_text(
            "پیش‌نمایش ارسال نشد؛ هیچ محتوایی ذخیره نشده است. دوباره ارسال کنید."
        )
        if pending.get("confirmation_token"):
            # The previously previewed draft is still valid. Keep its callback
            # state active when a replacement preview could not be delivered.
            return AWAITING_ADD_CONFIRM
        return AWAITING_TEXT if content_type == "text" else (
            AWAITING_PHOTO if content_type == "photo" else AWAITING_VIDEO
        )

    old_message_id = pending.get("confirmation_message_id")
    new_message_id = getattr(confirmation_message, "message_id", None)
    new_message_id = new_message_id if type(new_message_id) is int else None
    if old_message_id and old_message_id != new_message_id:
        await _clear_pending_preview_keyboard(context, pending)

    pending["pending_text"] = text_content
    pending["pending_file_id"] = file_id
    pending["confirmation_token"] = token
    pending["confirmation_message_id"] = new_message_id
    pending["confirmation_chat_id"] = update.effective_chat.id if update.effective_chat else pending["chat_id"]
    pending["operation_id"] = uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"maintenance-add:{token}:{update.effective_user.id}",
    ).hex
    return AWAITING_ADD_CONFIRM


async def receive_text_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text_content = entities_to_markdown(
        update.effective_message.text, getattr(update.effective_message, "entities", None), flavor=FLAVOR_RICH,
    )
    return await _preview_add_item(
        update, context, content_type="text", text_content=text_content, file_id=None,
    )


async def receive_photo_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    photos = getattr(update.effective_message, "photo", None) or []
    if not photos:
        await update.effective_message.reply_text("لطفاً عکس را به‌صورت Photo ارسال کنید.")
        return AWAITING_PHOTO
    photo = max(
        photos,
        key=lambda item: (
            int(getattr(item, "width", 0) or 0) * int(getattr(item, "height", 0) or 0),
            int(getattr(item, "file_size", 0) or 0),
        ),
    )
    return await _preview_add_item(
        update, context, content_type="photo",
        text_content=(
            entities_to_markdown(
                update.effective_message.caption, getattr(update.effective_message, "caption_entities", None), flavor=FLAVOR_RICH,
            ) if update.effective_message.caption is not None else None
        ), file_id=getattr(photo, "file_id", None),
    )


async def receive_video_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    video = getattr(update.effective_message, "video", None)
    return await _preview_add_item(
        update, context, content_type="video",
        text_content=(
            entities_to_markdown(
                update.effective_message.caption, getattr(update.effective_message, "caption_entities", None), flavor=FLAVOR_RICH,
            ) if update.effective_message.caption is not None else None
        ),
        file_id=getattr(video, "file_id", None) if video else None,
    )


async def _add_confirmation_matches(query, pending: dict, action: str) -> bool:
    token = pending.get("confirmation_token")
    if not token or query.data != f"maint_admin_add_{action}:{token}":
        await query.answer("این دکمه مربوط به پیش‌نمایش قدیمی است.", show_alert=True)
        return False
    expected_message_id = pending.get("confirmation_message_id")
    actual_message_id = getattr(getattr(query, "message", None), "message_id", None)
    if type(expected_message_id) is int and actual_message_id != expected_message_id:
        await query.answer("این دکمه مربوط به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_add_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "add":
        await query.answer("پیش‌نمایش افزودن منقضی شده است.", show_alert=True)
        return MENU
    if not await _add_confirmation_matches(query, pending, "confirm"):
        return AWAITING_ADD_CONFIRM

    device, item_key = pending["device"], pending["item_key"]
    try:
        applied = await maintenance_repository.add_item(
            device, item_key, pending["content_type"],
            pending.get("pending_text"), pending.get("pending_file_id"),
            operation_id=pending["operation_id"],
            admin_id=update.effective_user.id,
        )
        audit_result = await flush_pending_admin_audits()
    except Exception as save_error:
        logger.exception(
            "maintenance add could not be committed device=%s item_key=%s operation_id=%s",
            device, item_key, pending.get("operation_id"),
        )
        await query.answer(
            "ذخیره تأیید نشد؛ پیش‌نمایش همچنان فعال است. دوباره تأیید کنید.",
            show_alert=True,
        )
        return AWAITING_ADD_CONFIRM

    context.user_data.pop("maint_admin_pending", None)
    if audit_result.get("pending"):
        answer = "✅ آیتم ذخیره شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند."
    elif applied:
        answer = "✅ آیتم با موفقیت ذخیره شد."
    else:
        answer = "✅ این آیتم قبلاً ذخیره شده بود؛ از درج تکراری جلوگیری شد."

    await query.answer(answer)
    text, markup = await _render_item_menu_text(device, item_key)
    try:
        await context.bot.edit_message_text(
            chat_id=pending["chat_id"], message_id=pending["message_id"],
            text=text, reply_markup=markup,
        )
    except Exception as refresh_error:
        logger.warning(
            "maintenance menu refresh after add failed device=%s type=%s",
            device, type(refresh_error).__name__,
        )
        try:
            await context.bot.send_message(
                chat_id=pending["chat_id"], text=text, reply_markup=markup,
            )
        except Exception as notice_error:
            logger.warning(
                "maintenance menu fallback after add failed type=%s",
                type(notice_error).__name__,
            )
    try:
        await query.edit_message_text(answer, reply_markup=None)
    except Exception as confirmation_error:
        logger.debug(
            "maintenance add confirmation cleanup skipped type=%s",
            type(confirmation_error).__name__,
        )
    return MENU


async def cancel_add_item(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END

    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "add":
        await query.answer("پیش‌نمایش افزودن منقضی شده است.", show_alert=True)
        return MENU
    if not await _add_confirmation_matches(query, pending, "cancel"):
        return AWAITING_ADD_CONFIRM

    device, item_key = pending["device"], pending["item_key"]
    context.user_data.pop("maint_admin_pending", None)
    await query.answer("افزودن لغو شد؛ چیزی ذخیره نشد.")
    text, markup = await _render_item_menu_text(device, item_key)
    try:
        await context.bot.edit_message_text(
            chat_id=pending["chat_id"], message_id=pending["message_id"],
            text=text, reply_markup=markup,
        )
    except Exception as refresh_error:
        logger.debug(
            "maintenance menu refresh after add cancel failed type=%s",
            type(refresh_error).__name__,
        )
        try:
            await context.bot.send_message(
                chat_id=pending["chat_id"], text=text, reply_markup=markup,
            )
        except Exception as notice_error:
            logger.warning(
                "maintenance menu fallback after add cancel failed type=%s",
                type(notice_error).__name__,
            )
    try:
        await query.edit_message_text("افزودن لغو شد؛ چیزی ذخیره نشد.", reply_markup=None)
    except Exception as confirmation_error:
        logger.debug(
            "maintenance add cancel confirmation cleanup skipped type=%s",
            type(confirmation_error).__name__,
        )
    return MENU


async def remind_add_confirmation_needed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "پیش‌نمایش منتظر تأیید است. برای اصلاح، همان نوع محتوا را دوباره بفرستید؛ "
        "برای ثبت، دکمهٔ تأیید و برای انصراف، لغو را بزنید."
    )


async def remind_text_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text("لطفاً متن مدنظرتون رو بفرستید، یا /cancel بزنید.")


async def remind_photo_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _cancel_add_on_menu_button(
        update, context, content_type="text", text_content=update.effective_message.text,
    ):
        return MENU
    await update.effective_message.reply_text("لطفاً یه عکس بفرستید، یا /cancel بزنید.")
    return AWAITING_PHOTO


async def remind_video_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await _cancel_add_on_menu_button(
        update, context, content_type="text", text_content=update.effective_message.text,
    ):
        return MENU
    await update.effective_message.reply_text("لطفاً یه ویدیو بفرستید، یا /cancel بزنید.")
    return AWAITING_VIDEO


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


async def start_add_section(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 2 or parts[0] != "maint_admin_section_add" or not menu_builder.is_device(parts[1]):
        await _not_found_alert(query)
        return MENU
    await query.answer()
    await query.edit_message_text(f"نام زیربخش جدید برای {parts[1]} را بفرستید (حداکثر ۶۴ نویسه). برای انصراف /cancel.")
    context.user_data["maint_admin_pending"] = {
        "kind": "section_add", "device": parts[1],
        "chat_id": query.message.chat_id, "message_id": query.message.message_id,
    }
    return AWAITING_SECTION_LABEL


async def start_rename_section(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 4 or parts[0] not in {"maint_admin_section_rename", "r"} or not parts[3].isdigit():
        await _not_found_alert(query)
        return MENU
    _, device, item_key, version_text = parts
    section = await maintenance_repository.get_section(device, item_key)
    if not menu_builder.is_device(device) or not section or section["version"] != int(version_text):
        await query.answer("این منو قدیمی است؛ زیربخش دوباره بارگذاری شد.", show_alert=True)
        if menu_builder.is_device(device):
            text, markup = await _render_item_menu_text(device, item_key)
            await query.edit_message_text(text=text, reply_markup=markup)
        return MENU
    await query.answer()
    await query.edit_message_text(f"نام جدید زیربخش «{section['label']}» را بفرستید (حداکثر ۶۴ نویسه). برای انصراف /cancel.")
    context.user_data["maint_admin_pending"] = {
        "kind": "section_rename", "device": device, "item_key": item_key,
        "expected_version": section["version"], "old_label": section["label"],
        "chat_id": query.message.chat_id, "message_id": query.message.message_id,
    }
    return AWAITING_SECTION_LABEL


async def receive_section_label(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") not in {"section_add", "section_rename"}:
        await update.effective_message.reply_text("درخواست مدیریت زیربخش منقضی شده است؛ دوباره شروع کنید.")
        return ConversationHandler.END
    label = " ".join((update.effective_message.text or "").split()).strip()
    if label in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        context.user_data.pop("maint_admin_pending", None)
        await update.effective_message.reply_text("عملیات زیربخش لغو شد؛ تغییری ذخیره نشد.")
        return MENU
    if not label or utf16_len(label) > 64 or any(ord(ch) < 32 or ord(ch) == 127 for ch in label):
        await update.effective_message.reply_text("نام باید بین ۱ تا ۶۴ واحد UTF-16 و بدون نویسهٔ کنترلی باشد.")
        return AWAITING_SECTION_LABEL
    token = uuid.uuid4().hex
    action = "ایجاد" if pending["kind"] == "section_add" else "تغییر نام"
    preview = f"پیش‌نمایش {action} زیربخش\nدستگاه: {pending['device']}\nنام جدید: {label}\n\nهنوز ذخیره نشده است."
    if pending["kind"] == "section_rename":
        preview = f"پیش‌نمایش تغییر نام زیربخش\nنام فعلی: {pending['old_label']}\nنام جدید: {label}\n\nهنوز ذخیره نشده است."
    reply = await update.effective_message.reply_text(
        preview,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ تأیید", callback_data=f"maint_admin_section_confirm:{token}")],
            [InlineKeyboardButton("لغو", callback_data=f"maint_admin_section_cancel:{token}")],
        ]),
    )
    pending["pending_label"] = label
    pending["confirmation_token"] = token
    pending["confirmation_message_id"] = getattr(reply, "message_id", None)
    pending["operation_id"] = uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-section:{token}").hex
    return AWAITING_SECTION_CONFIRM


async def _section_confirmation_matches(query, pending: dict, action: str) -> bool:
    if query.data != f"maint_admin_section_{action}:{pending.get('confirmation_token')}":
        await query.answer("این دکمه مربوط به پیش‌نمایش قدیمی است.", show_alert=True)
        return False
    expected = pending.get("confirmation_message_id")
    actual = getattr(getattr(query, "message", None), "message_id", None)
    if type(expected) is int and actual != expected:
        await query.answer("این تأییدیه متعلق به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_section_change(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") not in {"section_add", "section_rename"}:
        await query.answer("پیش‌نمایش زیربخش منقضی شده است.", show_alert=True)
        return MENU
    if not await _section_confirmation_matches(query, pending, "confirm"):
        return AWAITING_SECTION_CONFIRM
    try:
        if pending["kind"] == "section_add":
            result = await maintenance_repository.create_section(
                pending["device"], pending["pending_label"],
                operation_id=pending["operation_id"], admin_id=update.effective_user.id,
            )
            applied = result is not None
        else:
            applied = await maintenance_repository.rename_section(
                pending["device"], pending["item_key"], pending["pending_label"],
                expected_version=pending["expected_version"],
                operation_id=pending["operation_id"], admin_id=update.effective_user.id,
            )
    except ValueError as exc:
        await query.answer(str(exc)[:180], show_alert=True)
        return AWAITING_SECTION_CONFIRM
    except Exception as exc:
        logger.exception("maintenance section change failed type=%s", type(exc).__name__)
        await query.answer("ذخیره انجام نشد؛ پیش‌نمایش همچنان فعال است.", show_alert=True)
        return AWAITING_SECTION_CONFIRM
    device = pending["device"]
    context.user_data.pop("maint_admin_pending", None)
    if applied:
        try:
            await flush_pending_admin_audits()
        except Exception as exc:
            logger.warning("maintenance section audit flush deferred type=%s", type(exc).__name__)
    await query.answer("✅ زیربخش ذخیره شد." if applied else "این عملیات قبلاً انجام شده یا داده تغییر کرده است.")
    text, markup = await _render_device_menu_text(device)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_section_change(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") not in {"section_add", "section_rename"}:
        await query.answer("پیش‌نمایش زیربخش منقضی شده است.", show_alert=True)
        return MENU
    if not await _section_confirmation_matches(query, pending, "cancel"):
        return AWAITING_SECTION_CONFIRM
    device = pending["device"]
    context.user_data.pop("maint_admin_pending", None)
    await query.answer("تغییر لغو شد؛ چیزی ذخیره نشد.")
    text, markup = await _render_device_menu_text(device)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def ask_delete_section_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 4 or parts[0] not in {"maint_admin_section_delete_ask", "s"} or not parts[3].isdigit():
        await _not_found_alert(query)
        return MENU
    _, device, item_key, version_text = parts
    section = await maintenance_repository.get_section(device, item_key)
    if not menu_builder.is_device(device) or not section or not section["is_custom"]:
        await _not_found_alert(query)
        return MENU
    if section["version"] != int(version_text) or await maintenance_repository.get_items(device, item_key):
        await query.answer("فقط زیربخش سفارشیِ خالی قابل حذف است؛ منو به‌روز شد.", show_alert=True)
        text, markup = await _render_item_menu_text(device, item_key)
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU
    token = uuid.uuid4().hex
    context.user_data["maint_admin_section_delete_pending"] = {
        "token": token, "device": device, "item_key": item_key,
        "expected_version": section["version"], "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "operation_id": uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-section-delete:{token}").hex,
    }
    await query.answer()
    await query.edit_message_text(
        f"⚠️ زیربخش خالی «{section['label']}» حذف شود؟\nاین عملیات قابل بازگشت نیست.",
        reply_markup=InlineKeyboardMarkup([
            [styled_button("بله، حذف شود", DANGER, callback_data=_checked_callback(f"sdok:{token}"))],
            [InlineKeyboardButton("انصراف", callback_data=_checked_callback(f"sdno:{token}"))],
        ]),
    )
    return AWAITING_SECTION_DELETE_CONFIRM


async def _section_delete_matches(query, pending: dict, action: str) -> bool:
    expected_action = {"confirm": "sdok", "cancel": "sdno"}.get(action)
    compact = f"{expected_action}:{pending.get('token')}" if expected_action else None
    legacy = f"maint_admin_section_delete_{action}:{pending.get('token')}"
    if query.data not in {compact, legacy}:
        await query.answer("این تأییدیه قدیمی است.", show_alert=True)
        return False
    actual = getattr(getattr(query, "message", None), "message_id", None)
    if type(pending.get("message_id")) is int and actual != pending["message_id"]:
        await query.answer("این تأییدیه متعلق به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_delete_section(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_section_delete_pending")
    if not isinstance(pending, dict) or not await _section_delete_matches(query, pending, "confirm"):
        return AWAITING_SECTION_DELETE_CONFIRM
    try:
        applied = await maintenance_repository.delete_section(
            pending["device"], pending["item_key"],
            expected_version=pending["expected_version"],
            operation_id=pending["operation_id"], admin_id=update.effective_user.id,
        )
    except Exception as exc:
        logger.warning("maintenance section delete failed type=%s", type(exc).__name__)
        await query.answer("حذف انجام نشد؛ زیربخش ممکن است محتوا داشته باشد.", show_alert=True)
        return AWAITING_SECTION_DELETE_CONFIRM
    device = pending["device"]
    context.user_data.pop("maint_admin_section_delete_pending", None)
    if applied:
        try:
            await flush_pending_admin_audits()
        except Exception as exc:
            logger.warning("maintenance section delete audit flush deferred type=%s", type(exc).__name__)
    await query.answer("✅ زیربخش حذف شد." if applied else "این زیربخش تغییر کرده یا حذف شده است.")
    text, markup = await _render_device_menu_text(device)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_delete_section(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_section_delete_pending")
    if not isinstance(pending, dict) or not await _section_delete_matches(query, pending, "cancel"):
        return AWAITING_SECTION_DELETE_CONFIRM
    device, item_key = pending["device"], pending["item_key"]
    context.user_data.pop("maint_admin_section_delete_pending", None)
    await query.answer("حذف زیربخش لغو شد.")
    text, markup = await _render_item_menu_text(device, item_key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def start_replace_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    parts = (query.data or "").split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await _not_found_alert(query)
        return MENU
    item_id, revision = int(parts[1]), int(parts[2])
    snapshot = await maintenance_repository.get_item_snapshot(item_id)
    if not snapshot or snapshot[2] not in {"photo", "video"} or not await maintenance_repository.get_section(snapshot[0], snapshot[1]):
        await _not_found_alert(query)
        return MENU
    if int(snapshot[6]) != revision:
        await query.answer("فهرست رسانه قدیمی است؛ دوباره باز کنید.", show_alert=True)
        text, markup = await _render_item_menu_text(snapshot[0], snapshot[1])
        await query.edit_message_text(text=text, reply_markup=markup)
        return MENU
    context.user_data["maint_admin_pending"] = {
        "kind": "replace_media", "device": snapshot[0], "item_key": snapshot[1],
        "item_id": item_id, "content_type": snapshot[2], "expected_revision": revision,
        "old_caption": snapshot[3], "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
    }
    await query.answer()
    await query.edit_message_text(
        f"فایل جدید برای آیتم #{item_id} را به‌شکل {'عکس' if snapshot[2] == 'photo' else 'ویدیو'} بفرستید.\n"
        "کپشن ارسالی جایگزین قبلی می‌شود؛ بدون کپشن، کپشن قبلی حفظ می‌شود. برای انصراف /cancel."
    )
    return AWAITING_MEDIA


async def _preview_media_replacement(update: Update, context: ContextTypes.DEFAULT_TYPE, *, content_type: str, file_id: str | None, caption: str | None) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "replace_media":
        await update.effective_message.reply_text("درخواست جایگزینی رسانه منقضی شده است؛ دوباره شروع کنید.")
        return ConversationHandler.END
    if content_type != pending["content_type"] or not isinstance(file_id, str) or not file_id.strip():
        await update.effective_message.reply_text("نوع رسانه با آیتم انتخاب‌شده مطابقت ندارد؛ فایل درست را بفرستید.")
        return AWAITING_MEDIA
    new_caption = caption if caption is not None else pending.get("old_caption")
    if new_caption is not None and utf16_len(new_caption) > 1024:
        await update.effective_message.reply_text("کپشن بیش از ۱۰۲۴ واحد UTF-16 است.")
        return AWAITING_MEDIA
    token = uuid.uuid4().hex
    preview = (
        f"پیش‌نمایش جایگزینی فایل آیتم #{pending['item_id']}\n"
        f"نوع: {'عکس' if content_type == 'photo' else 'ویدیو'}\n"
        f"کپشن: {(new_caption or 'بدون کپشن')[:500]}\n\nفایل قبلی هنوز دست‌نخورده است."
    )
    reply = await update.effective_message.reply_text(
        preview,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ تأیید جایگزینی فایل", callback_data=f"maint_admin_media_confirm:{token}")],
            [InlineKeyboardButton("لغو", callback_data=f"maint_admin_media_cancel:{token}")],
        ]),
    )
    pending.update({
        "pending_file_id": file_id, "pending_caption": new_caption,
        "update_caption": caption is not None, "confirmation_token": token,
        "confirmation_message_id": getattr(reply, "message_id", None),
        "operation_id": uuid.uuid5(uuid.NAMESPACE_URL, f"maintenance-media:{token}").hex,
    })
    return AWAITING_MEDIA_CONFIRM


async def receive_replacement_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    photos = getattr(update.effective_message, "photo", None) or []
    if not photos:
        await update.effective_message.reply_text("لطفاً عکس را به‌شکل Photo بفرستید.")
        return AWAITING_MEDIA
    photo = max(photos, key=lambda p: int(getattr(p, "width", 0) or 0) * int(getattr(p, "height", 0) or 0))
    caption = update.effective_message.caption
    caption = entities_to_markdown(caption, getattr(update.effective_message, "caption_entities", None), flavor=FLAVOR_RICH) if caption is not None else None
    return await _preview_media_replacement(update, context, content_type="photo", file_id=getattr(photo, "file_id", None), caption=caption)


async def receive_replacement_video(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    video = getattr(update.effective_message, "video", None)
    caption = update.effective_message.caption
    caption = entities_to_markdown(caption, getattr(update.effective_message, "caption_entities", None), flavor=FLAVOR_RICH) if caption is not None else None
    return await _preview_media_replacement(update, context, content_type="video", file_id=getattr(video, "file_id", None) if video else None, caption=caption)


async def _media_confirmation_matches(query, pending: dict, action: str) -> bool:
    if query.data != f"maint_admin_media_{action}:{pending.get('confirmation_token')}":
        await query.answer("این دکمه مربوط به پیش‌نمایش قدیمی است.", show_alert=True)
        return False
    expected = pending.get("confirmation_message_id")
    actual = getattr(getattr(query, "message", None), "message_id", None)
    if type(expected) is int and actual != expected:
        await query.answer("این تأییدیه متعلق به پیام دیگری است.", show_alert=True)
        return False
    return True


async def confirm_replace_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "replace_media":
        await query.answer("پیش‌نمایش رسانه منقضی شده است.", show_alert=True)
        return MENU
    if not await _media_confirmation_matches(query, pending, "confirm"):
        return AWAITING_MEDIA_CONFIRM
    try:
        applied = await maintenance_repository.update_item_media(
            pending["device"], pending["item_key"], pending["item_id"],
            pending["content_type"], pending["pending_file_id"],
            expected_revision=pending["expected_revision"],
            caption=pending.get("pending_caption"), update_caption=pending.get("update_caption", False),
            operation_id=pending["operation_id"], admin_id=update.effective_user.id,
        )
    except Exception as exc:
        logger.exception("maintenance media replacement failed type=%s", type(exc).__name__)
        await query.answer("جایگزینی انجام نشد؛ فایل قبلی حفظ شده است.", show_alert=True)
        return AWAITING_MEDIA_CONFIRM
    device, key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_pending", None)
    if not applied:
        applied = await operation_exists(pending["operation_id"])
    if applied:
        try:
            await flush_pending_admin_audits()
        except Exception as exc:
            logger.warning("maintenance media audit flush deferred type=%s", type(exc).__name__)
    await query.answer("✅ فایل رسانه جایگزین شد." if applied else "آیتم تغییر کرده؛ فایل جایگزین نشد.", show_alert=not applied)
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _, text, markup = rendered
    else:
        text, markup = await _render_item_menu_text(device, key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def cancel_replace_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not await _ensure_current_admin(update, context):
        return ConversationHandler.END
    query = update.callback_query
    pending = context.user_data.get("maint_admin_pending")
    if not isinstance(pending, dict) or pending.get("kind") != "replace_media":
        await query.answer("پیش‌نمایش رسانه منقضی شده است.", show_alert=True)
        return MENU
    if not await _media_confirmation_matches(query, pending, "cancel"):
        return AWAITING_MEDIA_CONFIRM
    device, key, item_id = pending["device"], pending["item_key"], pending["item_id"]
    context.user_data.pop("maint_admin_pending", None)
    await query.answer("جایگزینی لغو شد؛ فایل قبلی حفظ شد.")
    rendered = await _render_selected_item_menu_text(item_id)
    if rendered:
        _, text, markup = rendered
    else:
        text, markup = await _render_item_menu_text(device, key)
    await query.edit_message_text(text=text, reply_markup=markup)
    return MENU


async def remind_media_needed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.effective_message.reply_text("این مرحله منتظر رسانه از همان نوع آیتم است؛ برای لغو /cancel.")
    return AWAITING_MEDIA


async def remind_media_confirmation_needed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.effective_message.reply_text("پیش‌نمایش منتظر تأیید است؛ دوباره فایل را بفرستید یا تأیید/لغو را بزنید.")
    return AWAITING_MEDIA_CONFIRM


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
