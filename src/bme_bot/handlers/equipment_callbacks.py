# src/bme_bot/handlers/equipment_callbacks.py
# مسیریابی درخت تجهیزات + نمایش جزئیات دستگاه.

from __future__ import annotations

import logging

from telegram import InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from ..db import equipment_repository, feature_usage_repository
from ..keyboards import menu_builder
from ..utils import messages
from ..utils.admin import is_admin
from ..utils.button_style import PRIMARY, styled_button
from ..utils.legacy_markdown import (
    LEGACY_LIMIT, legacy_to_plain, rich_to_legacy, split_legacy,
)
from ..utils.text_chunking import utf16_len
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
        await _safe_answer(query)
    except Exception as e:
        logger.warning("menu_click failed node=%s: %s", node_id, e)
        await _safe_answer(query, "باز کردن این بخش ممکن نشد. لطفاً دوباره تلاش کنید.", alert=True)


async def handle_device_click(update: Update, context: ContextTypes.DEFAULT_TYPE, device: str):
    query = update.callback_query
    try:
        line = menu_builder.get_device_line(device)
        reply_markup = menu_builder.get_device_detail_markup(device, line)
        # فاز M2: دکمه‌ی «تعمیرات و نگهداری» — ادمین همیشه، کاربر عادی فقط اگر
        # این دستگاه فعال و محتوادار باشد (maintenance_callbacks.with_maintenance_button).
        reply_markup = await maintenance_callbacks.with_maintenance_button(
            reply_markup, device, update.effective_user.id,
        )
        await async_retry(
            lambda: query.edit_message_reply_markup(reply_markup=reply_markup),
            label=f"device_click:{device}",
        )
        await _safe_answer(query)
    except Exception as e:
        logger.warning("device_click failed device=%s: %s", device, e)
        await _safe_answer(query, "باز کردن اطلاعات دستگاه ممکن نشد. دوباره تلاش کنید.", alert=True)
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
    *,
    use_rich: bool = True,
) -> bool:
    """ارسال متن با سه سطح سازگاری: Rich، Markdown قدیمی و متن ساده.

    برای definition از Markdown قدیمی استفاده می‌شود؛ سایر فیلدها ابتدا با
    Rich نمایش داده می‌شوند. اگر یک تکه Markdown رد شود فقط همان تکه به متن
    ساده تبدیل می‌شود تا تکه‌های قبلاً ارسال‌شده دوباره تکرار نشوند.
    """
    if use_rich and await send_rich_message(
        context.bot, chat_id, device_info, reply_markup=reply_markup,
    ):
        return True

    legacy_text = rich_to_legacy(device_info) if use_rich else device_info
    parts = split_legacy(legacy_text)
    sent_message_ids: list[int] = []
    try:
        for i, part in enumerate(parts):
            markup = reply_markup if i == len(parts) - 1 else None
            try:
                sent_message = await async_retry(
                    lambda part=part, markup=markup: context.bot.send_message(
                        chat_id=chat_id, text=part, parse_mode=ParseMode.MARKDOWN,
                        reply_markup=markup,
                    ),
                    label=f"send_text_markdown:{device}:{action}:{i}",
                )
            except BadRequest as markdown_error:
                logger.info(
                    "legacy markdown rejected device=%s action=%s chunk=%s error_type=%s",
                    device, action, i, type(markdown_error).__name__,
                )
                plain_part = legacy_to_plain(part)
                sent_message = await async_retry(
                    lambda plain_part=plain_part, markup=markup: context.bot.send_message(
                        chat_id=chat_id, text=plain_part, reply_markup=markup,
                    ),
                    label=f"send_text_plain:{device}:{action}:{i}",
                )

            message_id = getattr(sent_message, "message_id", None)
            if message_id is not None:
                sent_message_ids.append(message_id)
        return True
    except Exception as e:
        # Do not leave a partial device description in the chat. The caller
        # keeps the original message because it only deletes it after True.
        for message_id in reversed(sent_message_ids):
            try:
                await async_retry(
                    lambda message_id=message_id: context.bot.delete_message(
                        chat_id=chat_id, message_id=message_id,
                    ),
                    retries=1,
                    label=f"cleanup_partial_text:{device}:{action}",
                )
            except Exception as cleanup_error:
                logger.warning(
                    "partial_text_cleanup_failed device=%s action=%s error_type=%s",
                    device, action, type(cleanup_error).__name__,
                )
        logger.warning(
            "send_message failed device=%s action=%s error_type=%s",
            device, action, type(e).__name__,
        )
        return False

async def _show_text_action(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    device_info: str,
    reply_markup: InlineKeyboardMarkup,
    device: str,
    action: str,
    *,
    use_rich: bool = True,
) -> None:
    """متن را با مسیرهای Rich → Markdown قدیمی → متن ساده نمایش می‌دهد."""
    if use_rich and await edit_rich_message(
        context.bot, chat_id, query.message.message_id, device_info, reply_markup=reply_markup,
    ):
        return

    legacy = rich_to_legacy(device_info) if use_rich else device_info
    if utf16_len(legacy) <= LEGACY_LIMIT:
        try:
            await async_retry(
                lambda: query.edit_message_text(
                    text=legacy, parse_mode=ParseMode.MARKDOWN, reply_markup=reply_markup,
                ),
                label=f"edit_text:{device}:{action}",
            )
            return
        except Exception as e:
            logger.debug("edit_message_text markdown fallback device=%s action=%s: %s", device, action, e)

        # Markdown خراب یا ناسازگار نباید کل محتوای دستگاه را از دسترس خارج کند.
        try:
            await async_retry(
                lambda: query.edit_message_text(
                    text=legacy_to_plain(legacy), reply_markup=reply_markup,
                ),
                label=f"edit_text_plain:{device}:{action}",
            )
            return
        except Exception as e:
            logger.debug("edit_message_text plain fallback device=%s action=%s: %s", device, action, e)

    # پیام فعلی عکس است یا متن برای ویرایش بیش از حد بلند است. اول پیام جدید
    # را کامل ارسال می‌کنیم؛ فقط بعد از موفقیت پیام قبلی را حذف می‌کنیم.
    if not await _send_new_text_message(
        context, chat_id, device_info, reply_markup, device, action, use_rich=use_rich,
    ):
        try:
            await context.bot.send_message(chat_id=chat_id, text=messages.GENERIC_UNAVAILABLE)
        except Exception as e:
            logger.warning(
                "unavailable notice failed device=%s error_type=%s", device, type(e).__name__,
            )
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
                use_rich=True,
            )
            return

        ok = await _send_definition_photo(
            context, chat_id, device_info, device_photo, reply_markup, device,
        )
        if not ok:
            # خرابی/انقضای file_id نباید کل معرفی را از دسترس خارج کند؛ متن
            # معرفی را با Markdown قدیمی یا متن ساده نمایش می‌دهیم.
            logger.info("definition photo unavailable; falling back to text device=%s", device)
            await _show_text_action(
                query, context, chat_id, device_info or "", reply_markup, device, action,
                use_rich=True,
            )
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
        use_rich=True,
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