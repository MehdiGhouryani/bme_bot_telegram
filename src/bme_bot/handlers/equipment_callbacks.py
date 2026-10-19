# src/bme_bot/handlers/equipment_callbacks.py
# مسیریابی درخت تجهیزات + نمایش جزئیات دستگاه.

from __future__ import annotations

import logging

from telegram import InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from ..db import equipment_repository, feature_usage_repository
from ..keyboards import menu_builder
from ..utils import messages
from ..utils.admin import is_admin
from ..utils.button_style import PRIMARY, styled_button
from ..utils.legacy_markdown import LEGACY_LIMIT, rich_to_legacy, split_legacy
from ..utils.retry import async_retry
from ..utils.rich_message import edit_rich_message, send_rich_message
from . import maintenance_callbacks

logger = logging.getLogger(__name__)


async def _safe_answer(query, text: str | None = None, *, alert: bool = False) -> None:
    """answer بی‌خطر؛ خطای query منقضی را می‌بلعد."""
    try:
        if text:
            await query.answer(text, show_alert=alert)
        else:
            await query.answer()
    except Exception:
        pass


async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reply_markup = menu_builder.get_main_menu_markup()
    await update.message.reply_text(text="یک گزینه را انتخاب کنید : ", reply_markup=reply_markup)


async def handle_menu_click(update: Update, context: ContextTypes.DEFAULT_TYPE, node_id: str):
    query = update.callback_query
    reply_markup = menu_builder.get_menu_markup(node_id)
    try:
        await async_retry(
            lambda: query.edit_message_reply_markup(reply_markup=reply_markup),
            label=f"menu_click:{node_id}",
        )
    except Exception as e:
        logger.warning("menu_click failed node=%s: %s", node_id, e)
        await _safe_answer(query)


async def handle_device_click(update: Update, context: ContextTypes.DEFAULT_TYPE, device: str):
    query = update.callback_query
    line = menu_builder.get_device_line(device)
    reply_markup = menu_builder.get_device_detail_markup(device, line)
    # فاز M2: دکمه‌ی «تعمیرات و نگهداری» — ادمین همیشه، کاربر عادی فقط اگر
    # این دستگاه فعال و محتوادار باشد (maintenance_callbacks.with_maintenance_button).
    reply_markup = await maintenance_callbacks.with_maintenance_button(
        reply_markup, device, update.effective_user.id,
    )
    try:
        await async_retry(
            lambda: query.edit_message_reply_markup(reply_markup=reply_markup),
            label=f"device_click:{device}",
        )
    except Exception as e:
        logger.warning("device_click failed device=%s: %s", device, e)
        await _safe_answer(query)
        return

    try:
        await feature_usage_repository.log_usage(
            update.effective_user.id, "equipment", detail=device,
        )
    except Exception as e:
        logger.warning("log_usage equipment failed: %s", e)


def with_admin_edit_button(
    reply_markup: InlineKeyboardMarkup, device: str, action: str, user_id: int,
) -> InlineKeyboardMarkup:
    if not is_admin(user_id):
        return reply_markup
    edit_row = [
        styled_button(
            "✏️ ویرایش این متن", PRIMARY,
            callback_data=f"admin_edit_field:{device}:{action}",
        )
    ]
    return InlineKeyboardMarkup(list(reply_markup.inline_keyboard) + [edit_row])


async def _send_definition_photo(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    device_info: str,
    device_photo,
    reply_markup: InlineKeyboardMarkup,
    device: str,
) -> bool:
    """ارسال عکس معرفی با retry. True = موفق."""
    try:
        await async_retry(
            lambda: context.bot.send_photo(
                chat_id=chat_id,
                caption=device_info,
                photo=device_photo,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=reply_markup,
            ),
            retries=2,
            base_delay=1.0,
            label=f"send_photo:{device}",
        )
        return True
    except Exception as e:
        logger.warning("send_photo failed device=%s: %s", device, e)
        return False


async def _send_new_text_message(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    device_info: str,
    reply_markup: InlineKeyboardMarkup,
    device: str,
    action: str,
) -> bool:
    """پیام متنی تازه می‌فرستد: اول Rich (تیتر/جدول واقعی)، و اگر نشد Markdown
    قدیمی با retry. True = موفق. خودش پیام قبلی را حذف نمی‌کند — حذف با
    فراخواننده است و فقط بعد از موفقیت این تابع انجام می‌شود."""
    if await send_rich_message(context.bot, chat_id, device_info, reply_markup=reply_markup):
        return True
    # fallback: متن Rich خام با Markdown قدیمی خراب نشان داده می‌شود (##، جدول، **)
    # و بالای ۴۰۹۶ کاراکتر رد می‌شود → تبدیل + تکه‌تکه؛ کیبورد فقط روی آخرین تکه.
    parts = split_legacy(rich_to_legacy(device_info))
    try:
        for i, part in enumerate(parts):
            markup = reply_markup if i == len(parts) - 1 else None
            await async_retry(
                lambda part=part, markup=markup: context.bot.send_message(
                    chat_id=chat_id,
                    text=part,
                    parse_mode=ParseMode.MARKDOWN,
                    reply_markup=markup,
                ),
                label=f"send_text:{device}:{action}:{i}",
            )
        return True
    except Exception as e:
        logger.warning("send_message failed device=%s action=%s: %s", device, action, e)
        return False


async def _show_text_action(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    device_info: str,
    reply_markup: InlineKeyboardMarkup,
    device: str,
    action: str,
) -> None:
    """ویرایش پیام؛ سه لایه:
    ۱) Rich Markdown (تیتر/بولد واقعی — editMessageText+rich_message،
       Bot API 10.1) روی همون پیام موجود.
    ۲) اگه لایه‌ی اول شکست خورد (مثلاً سرور قدیمی/فرمت رد شد)، همون
       edit_message_text قدیمی با parse_mode=Markdown (بدون تیتر بزرگ، ولی
       حداقل بولد/ایتالیک ساده کار می‌کنه).
    ۳) اگه اون هم شکست خورد → اول ارسال پیام جدید، بعد حذف پیام قبلی (هر دو با retry؛ حذف فقط بعد از موفقیت ارسال)."""
    if await edit_rich_message(
        context.bot, chat_id, query.message.message_id, device_info, reply_markup=reply_markup,
    ):
        return

    legacy = rich_to_legacy(device_info)
    try:
        if len(legacy) > LEGACY_LIMIT:
            raise ValueError("legacy text too long for a single edit")
        await async_retry(
            lambda: query.edit_message_text(
                text=legacy,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=reply_markup,
            ),
            label=f"edit_text:{device}:{action}",
        )
        return
    except Exception as e:
        logger.debug("edit_message_text fallback device=%s action=%s: %s", device, action, e)

    # پیام فعلی عکس است (یا ویرایش شکست خورد). ترتیب مهم است: اول پیام جدید را
    # بفرست، فقط بعد از موفقیت پیام قبلی را حذف کن. قبلاً برعکس بود: پیام حذف
    # می‌شد و اگر ارسال بعدی شکست می‌خورد، کاربر هیچ صفحه‌ای نداشت.
    if not await _send_new_text_message(context, chat_id, device_info, reply_markup, device, action):
        await _safe_answer(query, messages.GENERIC_UNAVAILABLE, alert=True)
        return

    try:
        await async_retry(lambda: query.delete_message(), retries=1, label=f"delete:{device}")
    except Exception as e:
        logger.debug("delete_message skipped device=%s: %s", device, e)


async def handle_device_action(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str):
    decoded = menu_builder.decode_device_action(data)
    query = update.callback_query

    if decoded is None:
        await _safe_answer(query, "درخواست نامعتبر است.", alert=True)
        return

    device, action, line = decoded
    chat_id = update.effective_chat.id

    if not menu_builder.is_device(device) or not menu_builder.is_menu(line):
        await _safe_answer(query, "اطلاعاتی یافت نشد.", alert=True)
        return

    # --- معرفی دستگاه (عکس) ---
    if action == "definition":
        result = await equipment_repository.get_definition_with_photo(device)
        if not result:
            # برای کاربر عادی همون پیام قبلی؛ برای ادمین دکمه‌ی ✏️ رو هم
            # نشون بده تا بتونه این فیلد خالی رو برای بار اول پر کنه —
            # قبلاً این مسیر هیچ‌وقت به with_admin_edit_button نمی‌رسید،
            # یعنی تنها راه پر کردن یه فیلد کاملاً خالی، دستکاری مستقیم
            # دیتابیس بود.
            if is_admin(update.effective_user.id):
                reply_markup = with_admin_edit_button(
                    menu_builder.get_device_detail_markup(device, line, hide_definition_row=True),
                    device, action, update.effective_user.id,
                )
                await _safe_answer(query)
                await context.bot.send_message(
                    chat_id=chat_id,
                    text="این بخش هنوز محتوایی نداره. با دکمه‌ی زیر می‌تونید اضافه‌ش کنید.",
                    reply_markup=reply_markup,
                )
            else:
                await _safe_answer(query, "اطلاعاتی یافت نشد.", alert=True)
            return

        device_info, device_photo = result
        reply_markup = menu_builder.get_device_detail_markup(
            device, line, hide_definition_row=True,
        )
        reply_markup = with_admin_edit_button(
            reply_markup, device, action, update.effective_user.id,
        )

        await _safe_answer(query)

        if device_photo is None:
            # C-05: ردیف معرفی متن دارد ولی عکس ندارد. قبلاً با photo=None
            # send_photo می‌زد و کاربر «سرویس موقتاً در دسترس نیست» می‌دید.
            await _show_text_action(
                query, context, chat_id, device_info, reply_markup, device, action,
            )
            return

        ok = await _send_definition_photo(
            context, chat_id, device_info, device_photo, reply_markup, device,
        )
        if not ok:
            try:
                await context.bot.send_message(chat_id=chat_id, text=messages.GENERIC_UNAVAILABLE)
            except Exception as e:
                logger.debug("soft notice failed device=%s: %s", device, e)
            return

        try:
            await async_retry(
                lambda: query.delete_message(),
                retries=1,
                label=f"delete_after_photo:{device}",
            )
        except Exception as e:
            logger.debug("delete after photo skipped device=%s: %s", device, e)
        return

    # --- سایر اکشن‌های متنی ---
    device_info = await equipment_repository.get_action_text(device, action)
    if not device_info:
        # همون منطق بالا: ادمین باید بتونه فیلد خالی رو از همین‌جا پر کنه.
        if is_admin(update.effective_user.id):
            reply_markup = with_admin_edit_button(
                menu_builder.get_device_detail_markup(device, line),
                device, action, update.effective_user.id,
            )
            await _safe_answer(query)
            await context.bot.send_message(
                chat_id=chat_id,
                text="این بخش هنوز محتوایی نداره. با دکمه‌ی زیر می‌تونید اضافه‌ش کنید.",
                reply_markup=reply_markup,
            )
        else:
            await _safe_answer(query, "اطلاعاتی برای این بخش یافت نشد.", alert=True)
        return

    reply_markup = menu_builder.get_device_detail_markup(device, line)
    reply_markup = with_admin_edit_button(
        reply_markup, device, action, update.effective_user.id,
    )

    await _safe_answer(query)
    await _show_text_action(
        query, context, chat_id, device_info, reply_markup, device, action,
    )


async def route(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str) -> bool:
    """اگر data مربوط به درخت تجهیزات بود True."""
    if menu_builder.is_device(data):
        await handle_device_click(update, context, data)
        return True
    if menu_builder.decode_device_action(data) is not None:
        await handle_device_action(update, context, data)
        return True
    if menu_builder.is_menu(data):
        await handle_menu_click(update, context, data)
        return True
    return False