# src/bme_bot/handlers/equipment_admin_edit.py
#
# امکان ویرایش متن و تصویر معرفی دستگاه توسط ادمین، مستقیم از داخل تلگرام — بدون
# دست‌زدن مستقیم به دیتابیس. دکمه‌های ویرایش
# (equipment_callbacks.with_admin_edit_button) فقط برای ادمین و فقط روی صفحه‌ی
# نمایش خودِ متن (نه گرید اصلی ۷-اکشنی) ظاهر می‌شود.
#
# چرا یک فایل جدا، نه داخل admin.py: این فیچر مفهوماً به دامنه‌ی تجهیزات
# (equipment_callbacks/equipment_repository) نزدیک‌تر است تا به دامنه‌ی
# admin.py (مدیریت کاربر/Broadcast/سلامت سیستم). همان الگوی ConversationHandler
# رسمی PTB که admin.py استفاده می‌کند اینجا هم تکرار شده — برای یکدستی، و چون
# همان مزایا (state تمیز، conversation_timeout رایگان) صدق می‌کند.
#
# *** نکته‌ی حیاتی برای ثبت در app.py ***
# این ConversationHandler باید *پیش از* CallbackQueryHandler(callback_handler)
# عمومی ثبت شود — دقیقاً همان الزامی که admin.py برای دو ConversationHandler
# خودش رعایت می‌کند: callback_handler عمومی از طریق equipment_callbacks.route
# ابتدا menu_builder.decode_device_action(data) را چک می‌کند، که یک split با
# دو جداکننده‌ی ':' است — یعنی برای "admin_edit_field:device:action" هم
# بدون خطا (اشتباهاً) یک tuple سه‌تایی برمی‌گرداند. اگر این ConversationHandler
# دیرتر ثبت شود، callback_handler زودتر آن را (نادرست) به‌عنوان یک کلیک روی
# دستگاه/اکشن جزئیات پردازش می‌کند و دکمه‌ی ✏️ عملاً کار نمی‌کند.

import asyncio
import hashlib
import logging
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    filters,
)

from ..db import equipment_repository
from ..db.equipment_operation_ledger import flush_pending_admin_audits
from ..keyboards import menu_builder, reply_keyboards
from ..utils.admin import is_admin
from ..utils.entities_to_markdown import FLAVOR_LEGACY, FLAVOR_RICH, entities_to_markdown
from ..utils.rich_message import edit_rich_message
from ..utils.text_chunking import utf16_len
from ..utils.equipment_content import prepare_equipment_text
from ..utils.equipment_media import equipment_photo_filename, normalize_equipment_photo
from ..utils.telegram_delivery import DeliveryStatus, call_telegram_once
from ..utils.operation_manager import cancel_managed_user_operation
from . import equipment_callbacks

logger = logging.getLogger(__name__)

AWAITING_NEW_TEXT = "equipment_edit_awaiting_text"
# ادمین متن جدید رو فرستاده و پیش‌نمایش رو دیده، منتظر تپ رو ✅ تایید یا
# ❌ لغوئه — قبلاً همین‌جا (بلافاصله بعد از پیش‌نمایش موفق) مستقیم ذخیره
# می‌شد، بدون هیچ قدم تاییدیه‌ی جداگونه‌ای.
AWAITING_CONFIRMATION = "equipment_edit_awaiting_confirmation"
AWAITING_NEW_PHOTO = "equipment_edit_awaiting_photo"
AWAITING_PHOTO_CONFIRMATION = "equipment_edit_awaiting_photo_confirmation"

# بدون JobQueue فعال (python-telegram-bot[job-queue] extra)، این پارامتر
# بی‌اثر می‌ماند.
_CONVERSATION_TIMEOUT_SECONDS = 300

# سقف کپشن عکس در تلگرام. اکشن "definition" برخلاف بقیه‌ی اکشن‌های متنی (که
# با edit_message_text/۴۰۹۶ کاراکتر نمایش داده می‌شوند)، تنها اکشنیه که در
# equipment_callbacks._send_definition_photo به‌شکل کپشن یک عکس برای همه‌ی
# کاربران ارسال می‌شود — و کپشن تلگرام سقفش ۱۰۲۴ کاراکتره، نه ۴۰۹۶. بدون این
# چک، ذخیره‌ی یک معرفی طولانی‌تر این‌جا «موفق» به نظر می‌رسه ولی از همون لحظه
# send_photo برای همه‌ی کاربران با خطا مواجه می‌شه و صفحه‌ی معرفی اون دستگاه
# به‌جای محتوا فقط پیام «سرویس موقتاً در دسترس نیست» نشون می‌ده — بی‌صدا، تا
# کسی متوجه بشه.
_DEFINITION_CAPTION_MAX_LENGTH = 1024
# Telegram Bot API photo uploads are limited to 10 MB.
_MAX_TELEGRAM_PHOTO_BYTES = 10 * 1024 * 1024


async def start_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """ورودی: تپ روی ✏️. callback_data به‌شکل admin_edit_field:device:action:line."""
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer("شما اجازه‌ی دسترسی به این بخش را ندارید.", show_alert=True)
        return ConversationHandler.END
    if not query.message:
        await query.answer("پیام مبدأ در دسترس نیست.", show_alert=True)
        return ConversationHandler.END
    active_edit = context.user_data.get("equipment_edit")
    if isinstance(active_edit, dict) and active_edit.get("chat_id") != query.message.chat_id:
        await query.answer("ویرایش دیگری در گفت‌وگوی دیگر باز است؛ ابتدا آن را لغو یا تکمیل کنید.", show_alert=True)
        return ConversationHandler.END

    decoded = menu_builder.decode_admin_edit_field(query.data)
    if decoded is None:
        await query.answer("فرمت درخواست نامعتبر است.", show_alert=True)
        return ConversationHandler.END
    device, action = decoded
    line = menu_builder.get_device_line(device)

    # اعتبارسنجی: device باید واقعاً در درخت باشد، action باید در همان
    # allow-list ای باشد که equipment_repository برای SELECT/UPDATE استفاده
    # می‌کند — همان دلیل امنیتی بند ۳.۱، این‌جا هم صدق می‌کند.
    if not menu_builder.is_device(device) or action not in equipment_repository.ALLOWED_ACTIONS:
        await query.answer("اطلاعاتی یافت نشد.", show_alert=True)
        return ConversationHandler.END

    await query.answer()

    current_text = await equipment_repository.get_action_text(device, action)
    context.user_data["equipment_edit"] = {
        "device": device,
        "action": action,
        "line": line,
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "original_text": current_text,
        "check_expected_text": True,
        "message_has_photo": bool(getattr(query.message, "photo", None)),
    }

    await context.bot.send_message(
        chat_id=query.message.chat_id,
        text=(
            f"در حال ویرایش «{device} / {action}».\n\n"
            f"متن فعلی:\n{current_text or '(خالی)'}\n\n"
            "متن جدید را بفرستید، یا /cancel برای انصراف."
        ),
    )
    return AWAITING_NEW_TEXT


async def start_photo_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start a photo-only edit for the device introduction; the text is preserved."""
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        await query.answer("شما اجازه‌ی دسترسی به این بخش را ندارید.", show_alert=True)
        return ConversationHandler.END
    active_edit = context.user_data.get("equipment_edit")
    if isinstance(active_edit, dict) and query.message and active_edit.get("chat_id") != query.message.chat_id:
        await query.answer("ویرایش دیگری در گفت‌وگوی دیگر باز است؛ ابتدا آن را لغو یا تکمیل کنید.", show_alert=True)
        return ConversationHandler.END

    prefix = "admin_edit_photo:"
    data = query.data or ""
    device = data[len(prefix):] if data.startswith(prefix) else ""
    if not device or not menu_builder.is_device(device):
        await query.answer("درخواست ویرایش تصویر نامعتبر است.", show_alert=True)
        return ConversationHandler.END
    if not query.message:
        await query.answer("پیام مبدأ در دسترس نیست.", show_alert=True)
        return ConversationHandler.END

    try:
        existing = await equipment_repository.get_definition_with_photo(device)
    except Exception:
        logger.exception("could not inspect current equipment photo device=%s", device)
        await query.answer("خواندن اطلاعات دستگاه ممکن نشد.", show_alert=True)
        return ConversationHandler.END

    line = menu_builder.get_device_line(device)
    has_photo = bool(existing and existing[1])
    raw_existing_photo = existing[1] if existing and existing[1] is not None else None
    if raw_existing_photo is None or raw_existing_photo == "" or raw_existing_photo == b"":
        existing_photo = None
    elif isinstance(raw_existing_photo, str):
        # Support legacy Telegram file_id values during the BLOB transition.
        existing_photo = raw_existing_photo.encode("utf-8")
    elif isinstance(raw_existing_photo, (bytes, bytearray, memoryview)):
        existing_photo = bytes(raw_existing_photo) or None
    else:
        existing_photo = str(raw_existing_photo).encode("utf-8")
    context.user_data["equipment_edit"] = {
        "device": device,
        "action": "definition",
        "line": line,
        "chat_id": query.message.chat_id,
        "message_id": query.message.message_id,
        "edit_mode": "photo",
        "expected_photo_sha256": hashlib.sha256(existing_photo).hexdigest() if existing_photo is not None else None,
        "check_expected_photo": True,
    }

    await query.answer()
    await context.bot.send_message(
        chat_id=query.message.chat_id,
        text=(
            f"در حال افزودن/تغییر تصویر معرفی «{device}».\n"
            f"وضعیت تصویر فعلی: {'دارای تصویر' if has_photo else 'بدون تصویر'}.\n\n"
            "تصویر جدید را به‌صورت Photo در همین گفت‌وگو ارسال کنید "
            "(نه به شکل File). متن معرفی فعلی حفظ می‌شود.\n"
            "برای انصراف /cancel را بفرستید."
        ),
    )
    return AWAITING_NEW_PHOTO


async def receive_new_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """متن جدید رو می‌گیره، پیش‌نمایشش می‌کنه، ولی *ذخیره نمی‌کنه* — فقط
    منتظر تایید صریح از دکمه‌ی confirm_edit می‌مونه. اگه ادمین (چه تو
    حالت AWAITING_NEW_TEXT چه بعد از دیدن یه پیش‌نمایش، تو
    AWAITING_CONFIRMATION) دوباره متن بفرسته، همینجا pending_text
    جایگزین و پیش‌نمایش دوباره نشون داده می‌شه — یعنی نیازی به لغو و
    شروع دوباره برای تصحیح یه تایپو نیست.

    رگرسیون واقعی: قبلاً اگه ادمین وسط ویرایش (به‌جای فرستادن متن جدید یا
    زدن دکمه‌ی تایید/لغو) رو یکی از دکمه‌های reply keyboard منو می‌زد
    (مثلاً «بازگشت به صفحه قبل ⬅️»)، اون متنِ دکمه به‌عنوان «محتوای جدید» به
    update_action_text پاس داده می‌شد — و چون این ConversationHandler تا
    /cancel صریح باز می‌مونه، هر تپ بعدی رو *هر* دکمه‌ی دیگه‌ای هم دوباره
    همین اتفاق می‌افتاد (یه چرخه‌ی کرش پشت‌سرهم؛ یک لاگ production واقعی
    این رو با ۳ دکمه‌ی متفاوت پشت‌سرهم تایید کرد). الان این متن‌ها رو
    می‌شناسیم و ویرایش رو تمیز لغو می‌کنیم، به‌جای تلاش برای ذخیره‌شون."""
    user = update.effective_user
    if not user or not is_admin(user.id):
        context.user_data.pop("equipment_edit", None)
        await update.message.reply_text("دسترسی ادمین شما برای این ویرایش معتبر نیست.")
        return ConversationHandler.END

    edit_state = context.user_data.get("equipment_edit")
    if (
        isinstance(edit_state, dict)
        and update.effective_chat
        and edit_state.get("chat_id") is not None
        and edit_state.get("chat_id") is not None
        and edit_state.get("chat_id") != update.effective_chat.id
    ):
        await update.message.reply_text("این ویرایش در گفت‌وگوی دیگری باز است؛ برای جلوگیری از تغییر اشتباه، این پیام نادیده گرفته شد.")
        return ConversationHandler.END

    if update.message.text in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        context.user_data.pop("equipment_edit", None)
        await update.message.reply_text(
            "ویرایش متن لغو شد (به‌خاطر زدن یکی از دکمه‌های منو). لطفاً دوباره روی "
            "همون دکمه بزنید."
        )
        return ConversationHandler.END

    if not edit_state:
        # نباید عملاً پیش بیاید (state فقط با start_edit ست می‌شود)، ولی یک
        # محافظ دفاعی ارزان است — بهتر از AttributeError خام.
        await update.message.reply_text("خطای داخلی — لطفاً دوباره از روی ✏️ شروع کنید.")
        return ConversationHandler.END

    action = edit_state["action"]
    # «معرفی» (کپشن عکس) با ParseMode.MARKDOWN قدیمی نشون داده می‌شه (بولد
    # تک‌ستاره)؛ بقیه با Rich Markdown (بولد دو-ستاره، تیتر ##). بدون این
    # تفکیک، بازسازی بولد از entity با سینتکس اشتباه به مقصد اشتباه می‌رسید.
    message_has_photo = bool(edit_state.get("message_has_photo", False))
    flavor = FLAVOR_LEGACY if action == "definition" and message_has_photo else FLAVOR_RICH
    # بازسازی فرمت‌دهی زنده‌ی تلگرام (وقتی ادمین از دکمه/میانبر B/I تلگرام
    # استفاده می‌کنه، کلاینت خودش */** رو از .text حذف و entity واقعی
    # می‌سازه — بدون این تبدیل، فرمت ادمین بی‌صدا گم می‌شد، نه فقط وقتی
    # دستی ** تایپ می‌کنه).
    new_text = entities_to_markdown(update.message.text, update.message.entities, flavor=flavor)
    # utf16_len، نه len() خام: سقف واقعی کپشن تلگرام بر پایه‌ی UTF-16
    # code unit است، نه تعداد کاراکتر پایتون — یه متنِ کمتر از ۱۰۲۴ از
    # نظر len() که چند ایموجی خارج از BMP هم داشته باشه، می‌تونه واقعاً
    # بیشتر از سقف واقعی تلگرام باشه (رجوع به توضیح در utils/text_chunking.py).
    # این طول باید *بعد* از entities_to_markdown اندازه‌گیری بشه چون
    # کاراکترهای ** اضافه‌شده هم واقعاً بخشی از چیزیه که نهایتاً ذخیره/ارسال
    # می‌شه.
    new_text_length = utf16_len(new_text)

    if action == "definition" and message_has_photo and new_text_length > _DEFINITION_CAPTION_MAX_LENGTH:
        await update.message.reply_text(
            "⚠️ متن «معرفی» به‌عنوان کپشن عکس برای کاربران نمایش داده می‌شود و تلگرام "
            f"کپشن عکس را حداکثر {_DEFINITION_CAPTION_MAX_LENGTH} کاراکتر می‌پذیرد "
            f"(متن شما {new_text_length} کاراکتر است). لطفاً کوتاه‌ترش کنید و دوباره "
            "بفرستید، یا /cancel برای انصراف."
        )
        return AWAITING_NEW_TEXT

    # اعتبارسنجی مارک‌داون *قبل* از پیش‌نمایش: equipment_callbacks بعداً همین
    # متن رو نشون می‌ده — definition با parse_mode=ParseMode.MARKDOWN
    # قدیمی، بقیه با Rich Markdown (edit_rich_message). اگه فرمت نامعتبر
    # باشه، تلگرام parse رو رد می‌کنه — و چون مسیر ذخیره‌ی نهایی هم از همین
    # متن استفاده می‌کنه، کل این بخش برای *همه‌ی کاربران* تا ویرایش بعدی از
    # کار می‌افته، بی‌سروصدا (فقط «اطلاعاتی یافت نشد»). به‌جای اینکه بعداً
    # کشف بشه، همین‌جا با یه پیش‌نمایش واقعی (همون سینتکسِ مقصد) چک می‌کنیم.
    confirmation_token = uuid.uuid4().hex
    confirm_markup = InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "✅ تایید و جایگزینی", callback_data=f"equipment_edit_confirm:{confirmation_token}",
        )],
        [InlineKeyboardButton(
            "❌ لغو", callback_data=f"equipment_edit_cancel:{confirmation_token}",
        )],
    ])
    confirmation_message = None
    preview_prefix = "📝 پیش‌نمایش (این متن دقیقاً همین‌طوری به کاربرها نشون داده می‌شه):\n\n"

    if action == "definition" and message_has_photo:
        try:
            confirmation_message = await update.message.reply_text(
                preview_prefix + new_text,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=confirm_markup,
            )
        except BadRequest as e:
            await update.message.reply_text(
                "⚠️ این متن فرمت مارک‌داون معتبری نداره (مثلاً یه `*`، `_` یا `` ` `` بدون "
                "جفتش) — دقیقاً همین چیزی بود که می‌تونست بعداً این بخش رو برای همه‌ی "
                "کاربران خراب کنه. لطفاً تصحیحش کنید و دوباره بفرستید، یا /cancel برای انصراف.\n\n"
                f"جزئیات فنی: {e}"
            )
            return AWAITING_NEW_TEXT
    else:
        # مستقیم روی sendRichMessage صدا می‌زنیم (نه از طریق
        # rich_message.send_rich_message که هر خطایی رو یکسان به False
        # تبدیل می‌کنه) چون اینجا فقط می‌خوایم «فرمت نامعتبره» (BadRequest
        # واقعی از تلگرام) رو از خطاهای گذرای دیگه (شبکه و غیره) جدا کنیم؛
        # قاطی‌کردنشون یعنی یه شکست موقت شبکه به ادمین به‌اشتباه «فرمتت
        # خرابه» نشون داده بشه.
        try:
            await context.bot.do_api_request(
                "sendRichMessage",
                {
                    "chat_id": update.effective_chat.id,
                    "rich_message": {"markdown": preview_prefix + new_text},
                },
            )
        except BadRequest as e:
            await update.message.reply_text(
                "⚠️ این متن فرمت Rich Markdown معتبری نداره (مثلاً یه `**`، `*` یا "
                "`##` بدون جفت/جای درست) — دقیقاً همین چیزی بود که می‌تونست بعداً این "
                "بخش رو برای همه‌ی کاربران خراب کنه. لطفاً تصحیحش کنید و دوباره "
                f"بفرستید، یا /cancel برای انصراف.\n\nجزئیات فنی: {e}"
            )
            return AWAITING_NEW_TEXT
        # پیام پیش‌نمایش (بالا) از طریق sendRichMessage خام رفت، پس دکمه
        # نداره — تایید/لغو رو جدا می‌فرستیم.
        confirmation_message = await update.message.reply_text(
            "برای ذخیره‌ی همین متن تایید کنید:", reply_markup=confirm_markup,
        )

    old_confirmation_message_id = edit_state.get("confirmation_message_id")
    confirmation_message_id = getattr(confirmation_message, "message_id", None)
    if not isinstance(confirmation_message_id, int):
        confirmation_message_id = None

    edit_state["pending_text"] = new_text
    edit_state["confirmation_token"] = confirmation_token
    edit_state["confirmation_message_id"] = confirmation_message_id
    if old_confirmation_message_id and old_confirmation_message_id != confirmation_message_id:
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=edit_state["chat_id"],
                message_id=old_confirmation_message_id,
                reply_markup=None,
            )
        except Exception as cleanup_error:
            logger.debug(
                "old equipment text confirmation cleanup skipped error_type=%s",
                type(cleanup_error).__name__,
            )

    update_id = getattr(update, "update_id", None)
    if update_id is not None:
        edit_state["operation_id"] = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"equipment-text-edit:{update_id}:{update.effective_user.id}",
        ).hex
    else:
        edit_state["operation_id"] = uuid.uuid4().hex
    return AWAITING_CONFIRMATION


def _photo_confirmation_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ تایید و ذخیره تصویر", callback_data="equipment_photo_confirm")],
        [InlineKeyboardButton("❌ لغو", callback_data="equipment_photo_cancel")],
    ])


async def receive_new_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Preview a Telegram photo and wait for explicit admin confirmation."""
    user = update.effective_user
    if not user or not is_admin(user.id):
        edit_state = context.user_data.pop("equipment_edit", None)
        await _clear_photo_preview_keyboard(context, edit_state)
        await update.message.reply_text("دسترسی ادمین شما برای این ویرایش معتبر نیست.")
        return ConversationHandler.END
    edit_state = context.user_data.get("equipment_edit")
    if (
        isinstance(edit_state, dict)
        and update.effective_chat
        and edit_state.get("chat_id") is not None
        and edit_state.get("chat_id") != update.effective_chat.id
    ):
        await update.message.reply_text("این ویرایش تصویر در گفت‌وگوی دیگری باز است؛ برای جلوگیری از تغییر اشتباه، این تصویر نادیده گرفته شد.")
        return ConversationHandler.END
    if not edit_state or edit_state.get("edit_mode") != "photo":
        await update.message.reply_text("وضعیت ویرایش تصویر منقضی شده است؛ دوباره از منوی دستگاه شروع کنید.")
        return ConversationHandler.END

    # If a previous preview is still active, keep its confirmation path alive
    # whenever a replacement upload fails before a new preview is accepted.
    retry_state = (
        AWAITING_PHOTO_CONFIRMATION
        if edit_state.get("pending_photo_data") and edit_state.get("preview_message_id")
        else AWAITING_NEW_PHOTO
    )

    photos = getattr(update.message, "photo", None) or []
    if not photos:
        await update.message.reply_text("لطفاً تصویر را به‌صورت Photo ارسال کنید.")
        return retry_state

    # Telegram supplies several resolutions; download the largest available variant.
    photo = max(
        photos,
        key=lambda item: (
            int(getattr(item, "width", 0) or 0) * int(getattr(item, "height", 0) or 0),
            int(getattr(item, "file_size", 0) or 0),
        ),
    )
    photo_file_id = getattr(photo, "file_id", None)
    file_size = getattr(photo, "file_size", None)
    if not photo_file_id:
        await update.message.reply_text("شناسه‌ی تصویر از تلگرام دریافت نشد. لطفاً تصویر را دوباره ارسال کنید.")
        return retry_state
    if file_size is not None and file_size > _MAX_TELEGRAM_PHOTO_BYTES:
        await update.message.reply_text(
            f"حجم تصویر بیشتر از سقف {_MAX_TELEGRAM_PHOTO_BYTES // (1024 * 1024)} مگابایت است. "
            "تصویر کوچک‌تری ارسال کنید."
        )
        return retry_state

    # Download and validate the actual image before showing a saveable preview.
    # Storing bytes in SQLite keeps the image independent from this bot's token.
    try:
        telegram_file = await context.bot.get_file(photo_file_id)
        photo_data = bytes(await telegram_file.download_as_bytearray())
    except Exception as download_error:
        logger.warning(
            "equipment photo download failed device=%s error_type=%s",
            edit_state["device"], type(download_error).__name__,
        )
        await update.message.reply_text(
            "دریافت فایل تصویر از تلگرام موفق نبود. لطفاً دوباره ارسال کنید."
        )
        return retry_state

    if not photo_data or len(photo_data) > _MAX_TELEGRAM_PHOTO_BYTES:
        await update.message.reply_text("فایل تصویر خالی یا بزرگ‌تر از ۱۰ مگابایت است.")
        return retry_state
    if not (
        photo_data.startswith(b"\xff\xd8\xff")
        or photo_data.startswith(b"\x89PNG\r\n\x1a\n")
    ):
        await update.message.reply_text("فرمت تصویر پشتیبانی نمی‌شود؛ لطفاً تصویر JPEG یا PNG ارسال کنید.")
        return retry_state

    try:
        # The exact normalized bytes shown here are the bytes later stored in SQLite.
        photo_data = await asyncio.to_thread(normalize_equipment_photo, photo_data)
    except ValueError as image_error:
        logger.info(
            "equipment photo rejected device=%s reason=%s",
            edit_state["device"], str(image_error),
        )
        await update.message.reply_text(
            "تصویر معتبر یا ایمن نیست، یا از محدودیت ابعاد/حجم عبور کرده است. "
            "لطفاً یک تصویر JPEG یا PNG استاندارد ارسال کنید."
        )
        return retry_state

    device = edit_state["device"]
    preview_result = await call_telegram_once(
        lambda: context.bot.send_photo(
            chat_id=update.effective_chat.id,
            photo=photo_data,
            filename=equipment_photo_filename(photo_data),
            caption=f"پیش‌نمایش تصویر معرفی «{device}» — متن فعلی تغییر نمی‌کند.",
            reply_markup=_photo_confirmation_markup(),
        ),
        label=f"equipment_photo_preview:{device}",
    )
    if preview_result.status is not DeliveryStatus.SENT:
        logger.warning(
            "equipment photo preview failed device=%s status=%s error_type=%s",
            device, preview_result.status.value, preview_result.error_type,
        )
        await update.message.reply_text(
            "پیش‌نمایش تصویر از تلگرام تأیید نشد. لطفاً کمی بعد تصویر را دوباره ارسال کنید."
        )
        return retry_state

    # Retire the previous preview so an old confirmation cannot save a stale image.
    old_preview_id = edit_state.get("preview_message_id")
    new_preview_id = getattr(preview_result.value, "message_id", None)
    if old_preview_id and old_preview_id != new_preview_id:
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=edit_state["chat_id"],
                message_id=old_preview_id,
                reply_markup=None,
            )
        except Exception as cleanup_error:
            logger.debug(
                "old photo preview cleanup skipped device=%s error_type=%s",
                device, type(cleanup_error).__name__,
            )

    edit_state["preview_message_id"] = new_preview_id
    edit_state["pending_photo_data"] = photo_data
    update_id = getattr(update, "update_id", None)
    if update_id is not None:
        edit_state["operation_id"] = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"equipment-photo-edit:{update_id}:{update.effective_user.id}",
        ).hex
    else:
        edit_state["operation_id"] = uuid.uuid4().hex
    return AWAITING_PHOTO_CONFIRMATION


async def _clear_photo_preview_keyboard(context: ContextTypes.DEFAULT_TYPE, edit_state: dict | None) -> None:
    """Disable obsolete confirm controls when a photo edit is cancelled or expires."""
    if not edit_state or edit_state.get("edit_mode") != "photo":
        return
    preview_id = edit_state.get("preview_message_id")
    chat_id = edit_state.get("chat_id")
    if not preview_id or not chat_id:
        return
    try:
        await context.bot.edit_message_reply_markup(
            chat_id=chat_id, message_id=preview_id, reply_markup=None,
        )
    except Exception as cleanup_error:
        logger.debug(
            "photo preview keyboard cleanup skipped error_type=%s",
            type(cleanup_error).__name__,
        )


async def remind_photo_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.text in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        edit_state = context.user_data.pop("equipment_edit", None)
        await _clear_photo_preview_keyboard(context, edit_state)
        await update.message.reply_text("ویرایش تصویر لغو شد. برای ادامه دوباره از منوی دستگاه اقدام کنید.")
        return ConversationHandler.END
    await update.message.reply_text("لطفاً تصویر را به‌صورت Photo ارسال کنید، یا /cancel بزنید.")
    return AWAITING_NEW_PHOTO


async def remind_photo_confirmation_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.message.text in reply_keyboards.ALL_MENU_BUTTON_TEXTS:
        edit_state = context.user_data.pop("equipment_edit", None)
        await _clear_photo_preview_keyboard(context, edit_state)
        await update.message.reply_text("ویرایش تصویر لغو شد. برای ادامه دوباره از منوی دستگاه اقدام کنید.")
        return ConversationHandler.END
    await update.message.reply_text(
        "تصویر پیش‌نمایش شده است. برای ذخیره، ✅ تایید یا برای انصراف، ❌ لغو را بزنید؛ "
        "برای جایگزینی پیش‌نمایش، تصویر دیگری ارسال کنید."
    )
    return AWAITING_PHOTO_CONFIRMATION


async def confirm_photo_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Persist the photo reference and its audit outbox entry exactly once."""
    query = update.callback_query
    user = update.effective_user
    edit_state = context.user_data.get("equipment_edit")
    if not user or not is_admin(user.id):
        await query.answer("شما اجازه‌ی دسترسی به این بخش را ندارید.", show_alert=True)
        return ConversationHandler.END
    if not edit_state or not edit_state.get("pending_photo_data"):
        await query.answer("این پیش‌نمایش دیگر معتبر نیست؛ از منوی دستگاه دوباره شروع کنید.", show_alert=True)
        return ConversationHandler.END
    expected_preview_id = edit_state.get("preview_message_id")
    if (
        not query.message
        or query.message.chat_id != edit_state.get("chat_id")
        or (expected_preview_id and query.message.message_id != expected_preview_id)
    ):
        await query.answer("این پیش‌نمایش قدیمی است؛ آخرین تصویر را از پیام جدید تایید کنید.", show_alert=True)
        return AWAITING_PHOTO_CONFIRMATION

    await query.answer()
    device = edit_state["device"]
    line = edit_state["line"]
    photo_data = edit_state["pending_photo_data"]
    operation_id = edit_state.setdefault("operation_id", uuid.uuid4().hex)

    try:
        await equipment_repository.update_definition_photo(
            device,
            photo_data,
            operation_id=operation_id,
            admin_id=user.id,
            expected_photo_sha256=edit_state.get("expected_photo_sha256"),
            check_expected_photo=edit_state.get("check_expected_photo", False),
        )
        audit_result = await flush_pending_admin_audits()
        current_definition = await equipment_repository.get_action_text(device, "definition") or ""
    except equipment_repository.ConcurrentEquipmentEditError:
        context.user_data.pop("equipment_edit", None)
        logger.info("stale equipment photo edit rejected device=%s", device)
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="تصویر دستگاه از زمان شروع ویرایش توسط ادمین دیگری تغییر کرده است؛ تصویر قدیمی ذخیره نشد. صفحهٔ دستگاه را دوباره باز کنید و در صورت نیاز مجدداً تصویر را جایگزین کنید.",
            )
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception as notice_error:
            logger.warning(
                "stale equipment photo edit notice failed type=%s",
                type(notice_error).__name__,
            )
        return ConversationHandler.END
    except Exception as exc:
        logger.exception(
            "equipment photo edit could not be committed device=%s operation_id=%s",
            device, operation_id,
        )
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="❌ ذخیره تصویر تأیید نشد. پیش‌نمایش نگه داشته شده؛ دوباره دکمه تایید را بزنید.",
            )
        except Exception as notice_error:
            logger.warning("equipment photo edit failure notice failed type=%s", type(notice_error).__name__)
        return AWAITING_PHOTO_CONFIRMATION

    context.user_data.pop("equipment_edit", None)
    prepared = prepare_equipment_text(current_definition)
    detail_markup = equipment_callbacks.with_admin_edit_button(
        menu_builder.get_device_detail_markup(device, line, hide_definition_row=True),
        device, "definition", user.id,
    )

    caption_too_long = utf16_len(prepared.legacy) > _DEFINITION_CAPTION_MAX_LENGTH
    preview_caption = (
        "✅ تصویر معرفی ذخیره شد؛ متن معرفی به‌دلیل طول زیاد جداگانه نمایش داده می‌شود."
        if caption_too_long
        else (prepared.legacy or f"تصویر معرفی {device}")
    )
    refreshed = False
    try:
        await query.edit_message_caption(
            caption=preview_caption,
            parse_mode=ParseMode.MARKDOWN if prepared.legacy and not caption_too_long else None,
            reply_markup=detail_markup,
        )
        refreshed = True
    except Exception as refresh_error:
        logger.warning(
            "equipment photo preview refresh failed device=%s error_type=%s",
            device, type(refresh_error).__name__,
        )
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="✅ تصویر ذخیره شد. برای مشاهده نسخه جدید، بخش معرفی دستگاه را دوباره باز کنید.",
            )
        except Exception as notice_error:
            logger.warning("equipment photo saved notice failed type=%s", type(notice_error).__name__)

    # Delete the old content only after the saved image preview is now the live device page.
    original_message_id = edit_state.get("message_id")
    if refreshed and original_message_id and original_message_id != query.message.message_id:
        try:
            await context.bot.delete_message(
                chat_id=edit_state["chat_id"],
                message_id=original_message_id,
            )
        except Exception as cleanup_error:
            logger.debug(
                "old equipment definition message cleanup skipped device=%s error_type=%s",
                device, type(cleanup_error).__name__,
            )

    # Long introductions are displayed as a separate text message because Telegram
    # photo captions have a shorter limit than normal messages.
    if caption_too_long and prepared.source.strip():
        text_result = await equipment_callbacks._send_new_text_message(
            context, query.message.chat_id, current_definition, None,
            device, "definition", use_rich=False,
        )
        if text_result.status is not DeliveryStatus.SENT:
            logger.warning(
                "equipment definition text after photo update failed device=%s status=%s",
                device, text_result.status.value,
            )

    if audit_result["pending"]:
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="ثبت گزارش ادمین در صف بازیابی باقی ماند و بعداً دوباره تلاش می‌شود.",
            )
        except Exception as notice_error:
            logger.warning("equipment photo audit notice failed type=%s", type(notice_error).__name__)

    return ConversationHandler.END


async def confirm_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """دکمه‌ی تایید — تغییر و ثبت Audit با یک operation_id پایدار و قابل replay."""
    query = update.callback_query
    user = update.effective_user
    if not user or not is_admin(user.id):
        context.user_data.pop("equipment_edit", None)
        await query.answer("دسترسی ادمین شما برای این ویرایش معتبر نیست.", show_alert=True)
        return ConversationHandler.END
    edit_state = context.user_data.get("equipment_edit")
    if not edit_state or "pending_text" not in edit_state:
        await query.answer("این تاییدیه دیگه معتبر نیست — از روی ✏️ دوباره شروع کنید.", show_alert=True)
        return ConversationHandler.END

    expected_token = edit_state.get("confirmation_token")
    expected_message_id = edit_state.get("confirmation_message_id")
    if (
        not query.message
        or query.message.chat_id != edit_state.get("chat_id")
        or not expected_token
        or query.data != f"equipment_edit_confirm:{expected_token}"
        or (
            expected_message_id is not None
            and (not query.message or query.message.message_id != expected_message_id)
        )
    ):
        await query.answer(
            "این دکمه متعلق به پیش‌نمایش قبلی است؛ آخرین پیش‌نمایش را تأیید کنید.",
            show_alert=True,
        )
        return AWAITING_CONFIRMATION

    await query.answer()
    device, action, line = edit_state["device"], edit_state["action"], edit_state["line"]
    new_text = edit_state["pending_text"]
    operation_id = edit_state.setdefault("operation_id", uuid.uuid4().hex)

    try:
        # The equipment mutation and its audit-outbox entry commit together.
        # Repeated confirm callbacks with this same ID do not apply the update twice.
        applied = await equipment_repository.update_action_text(
            device, action, new_text,
            operation_id=operation_id,
            admin_id=update.effective_user.id,
            expected_text=edit_state.get("original_text"),
            check_expected_text=edit_state.get("check_expected_text", False),
        )
        audit_result = await flush_pending_admin_audits()
    except equipment_repository.ConcurrentEquipmentEditError:
        context.user_data.pop("equipment_edit", None)
        logger.info("stale equipment text edit rejected device=%s action=%s", device, action)
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="متن این بخش از زمان شروع ویرایش توسط ادمین دیگری تغییر کرده است؛ نسخهٔ قدیمی ذخیره نشد. صفحهٔ دستگاه را دوباره باز کنید و تغییر را روی نسخهٔ جدید اعمال کنید.",
            )
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception as notice_error:
            logger.warning(
                "stale equipment text edit notice failed type=%s",
                type(notice_error).__name__,
            )
        return ConversationHandler.END
    except Exception as e:
        logger.exception(
            "equipment edit could not be committed device=%s action=%s operation_id=%s",
            device, action, operation_id,
        )
        try:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="❌ ذخیره تأیید نشد. اطلاعات ویرایش هنوز نگه داشته شده؛ دوباره دکمه تأیید را بزنید.",
            )
        except Exception as notice_error:
            logger.warning("equipment edit failure notice failed type=%s", type(notice_error).__name__)
        return AWAITING_CONFIRMATION

    context.user_data.pop("equipment_edit", None)
    if audit_result["pending"]:
        confirmation = "✅ ذخیره شد؛ ثبت گزارش ادمین در صف بازیابی باقی ماند و بعداً دوباره تلاش می‌شود."
    elif applied:
        confirmation = "✅ ذخیره شد."
    else:
        confirmation = "✅ این تغییر قبلاً ذخیره شده بود؛ از ایجاد عملیات تکراری جلوگیری شد."

    try:
        await query.edit_message_text(confirmation)
    except Exception as e:
        logger.warning("equipment edit confirmation message failed type=%s", type(e).__name__)
        try:
            await context.bot.send_message(chat_id=query.message.chat_id, text=confirmation)
        except Exception as notice_error:
            logger.warning("equipment edit confirmation fallback failed type=%s", type(notice_error).__name__)

    # تلاش برای زنده‌کردن همان پیامی که ادمین رویش ✏️ زده بود. این بخش
    # صرفاً refresh رابط کاربری است و هرگز نتیجه‌ی ذخیره‌ی دیتابیس را تغییر نمی‌دهد.
    try:
        reply_markup = equipment_callbacks.with_admin_edit_button(
            menu_builder.get_device_detail_markup(device, line, hide_definition_row=(action == "definition")),
            device, action, update.effective_user.id,
        )
        if action == "definition" and edit_state.get("message_has_photo", False):
            await context.bot.edit_message_caption(
                chat_id=edit_state["chat_id"], message_id=edit_state["message_id"],
                caption=new_text, parse_mode=ParseMode.MARKDOWN, reply_markup=reply_markup,
            )
        else:
            refreshed = await edit_rich_message(
                context.bot, edit_state["chat_id"], edit_state["message_id"], new_text,
                reply_markup=reply_markup,
            )
            if not refreshed:
                await context.bot.edit_message_text(
                    chat_id=edit_state["chat_id"], message_id=edit_state["message_id"],
                    text=new_text, reply_markup=reply_markup,
                )
    except Exception as e:
        logger.warning("Could not refresh original message after equipment edit: %s", e)

    return ConversationHandler.END


async def cancel_photo_edit_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    edit_state = context.user_data.get("equipment_edit")
    expected_preview_id = edit_state.get("preview_message_id") if edit_state else None
    if (
        edit_state
        and (
            not query.message
            or query.message.chat_id != edit_state.get("chat_id")
            or (expected_preview_id and query.message.message_id != expected_preview_id)
        )
    ):
        await query.answer("این پیش‌نمایش قدیمی است؛ وضعیت فعلی تغییر نکرد.", show_alert=True)
        return AWAITING_PHOTO_CONFIRMATION

    await query.answer()
    context.user_data.pop("equipment_edit", None)
    try:
        await query.edit_message_caption(caption="ویرایش تصویر لغو شد.", reply_markup=None)
    except Exception as exc:
        logger.debug("photo edit preview cleanup skipped type=%s", type(exc).__name__)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
    return ConversationHandler.END


async def cancel_edit_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """دکمه‌ی «❌ لغو» رو پیش‌نمایش — معادل /cancel ولی از طریق دکمه، نه
    دستور."""
    query = update.callback_query
    edit_state = context.user_data.get("equipment_edit")
    expected_token = edit_state.get("confirmation_token") if edit_state else None
    expected_message_id = edit_state.get("confirmation_message_id") if edit_state else None
    if (
        not edit_state
        or not expected_token
        or query.data != f"equipment_edit_cancel:{expected_token}"
        or not query.message
        or query.message.chat_id != edit_state.get("chat_id")
        or (
            expected_message_id is not None
            and (not query.message or query.message.message_id != expected_message_id)
        )
    ):
        await query.answer(
            "این دکمه متعلق به پیش‌نمایش قبلی است؛ وضعیت ویرایش تغییر نکرد.",
            show_alert=True,
        )
        return AWAITING_CONFIRMATION if edit_state else ConversationHandler.END

    await query.answer()
    context.user_data.pop("equipment_edit", None)
    await query.edit_message_text("لغو شد.")
    return ConversationHandler.END


async def remind_confirmation_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "لطفاً یکی از دکمه‌های ✅ تایید یا ❌ لغو رو بزنید، یا یه متن جدید بفرستید، یا /cancel."
    )


async def cancel_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    edit_state = context.user_data.get("equipment_edit")
    if (
        isinstance(edit_state, dict)
        and update.effective_chat
        and edit_state.get("chat_id") is not None
        and edit_state.get("chat_id") != update.effective_chat.id
    ):
        await update.message.reply_text("ویرایش در گفت‌وگوی دیگری باز است؛ این دستور آن را لغو نمی‌کند.")
        return ConversationHandler.END
    edit_state = context.user_data.pop("equipment_edit", None)    await cancel_managed_user_operation(update, context)

    await _clear_photo_preview_keyboard(context, edit_state)
    await update.message.reply_text("ویرایش لغو شد.")
    return ConversationHandler.END


async def remind_text_needed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("لطفاً متن جدید را ارسال کنید، یا /cancel بزنید.")


async def handle_edit_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """هم‌الگو با admin.handle_search_timeout/handle_broadcast_timeout (بند
    ۰.۴) — TypeHandler چون آخرین updateی که PTB اینجا پاس می‌دهد می‌تواند
    پیام متنی یا callback query باشد."""
    edit_state = context.user_data.get("equipment_edit")
    if (
        isinstance(edit_state, dict)
        and update.effective_chat
        and edit_state.get("chat_id") is not None
        and edit_state.get("chat_id") != update.effective_chat.id
    ):
        if update.effective_chat:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text="⏳ این گفت‌وگوی ویرایش منقضی شد؛ پیش‌نویسِ گفت‌وگوی دیگر بدون تغییر باقی ماند.",
            )
        return
    edit_state = context.user_data.pop("equipment_edit", None)
    await _clear_photo_preview_keyboard(context, edit_state)
    if update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="⏳ زمان ویرایش تمام شد. برای شروع دوباره روی ✏️ بزنید.",
        )


equipment_edit_conversation = ConversationHandler(
    entry_points=[
        CallbackQueryHandler(start_edit, pattern=r"^admin_edit_field:"),
        CallbackQueryHandler(start_photo_edit, pattern=r"^admin_edit_photo:"),
    ],
    states={
        AWAITING_NEW_PHOTO: [
            MessageHandler(filters.PHOTO, receive_new_photo),
            MessageHandler(~filters.COMMAND, remind_photo_needed),
        ],
        AWAITING_PHOTO_CONFIRMATION: [
            CallbackQueryHandler(confirm_photo_edit, pattern="^equipment_photo_confirm$"),
            CallbackQueryHandler(cancel_photo_edit_confirmation, pattern="^equipment_photo_cancel$"),
            MessageHandler(filters.PHOTO, receive_new_photo),
            MessageHandler(~filters.COMMAND, remind_photo_confirmation_needed),
        ],
        AWAITING_NEW_TEXT: [
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_new_text),
            MessageHandler(~filters.COMMAND, remind_text_needed),
        ],
        AWAITING_CONFIRMATION: [
            CallbackQueryHandler(confirm_edit, pattern=r"^equipment_edit_confirm(?::|$)"),
            CallbackQueryHandler(cancel_edit_confirmation, pattern=r"^equipment_edit_cancel(?::|$)"),
            # اگه به‌جای زدن دکمه دوباره متن بفرسته، همون‌جا pending_text
            # جایگزین و پیش‌نمایش دوباره نشون داده می‌شه (رجوع به
            # docstring خودِ receive_new_text) — نیازی به لغو و شروع
            # دوباره برای تصحیح یه تایپو نیست.
            MessageHandler(filters.TEXT & ~filters.COMMAND, receive_new_text),
            MessageHandler(~filters.COMMAND, remind_confirmation_needed),
        ],
        ConversationHandler.TIMEOUT: [TypeHandler(Update, handle_edit_timeout)],
    },
    fallbacks=[CommandHandler("cancel", cancel_edit)],
    conversation_timeout=_CONVERSATION_TIMEOUT_SECONDS,
    name="equipment_field_edit",
)
