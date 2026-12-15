# src/bme_bot/handlers/equipment_callbacks.py
# مسیریابی درخت تجهیزات + نمایش جزئیات دستگاه.

from __future__ import annotations

import asyncio
import logging

from telegram import InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from ..db import equipment_repository, feature_usage_repository
from ..keyboards import menu_builder
from ..utils import error_reporting, messages
from ..utils.admin import is_admin
from ..utils.button_style import PRIMARY, styled_button
from ..utils.equipment_content import prepare_equipment_text
from ..utils.equipment_media import equipment_photo_filename
from ..utils.legacy_markdown import LEGACY_LIMIT, legacy_to_plain, split_legacy
from ..utils.text_chunking import utf16_len
from ..utils.retry import async_retry
from ..utils.rich_message import edit_rich_message_result, send_rich_message_result
from ..utils.telegram_delivery import DeliveryResult, DeliveryStatus, call_telegram_once
from ..utils.operation_manager import get_operation_manager
from ..utils.equipment_delivery import (
    chat_send_interval_seconds,
    defer_equipment_chat_sends,
    equipment_chat_delivery_session,
    wait_for_equipment_chat_send,
)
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
        # Maintenance is an optional capability. If its database is unavailable,
        # the seven core equipment actions must still remain usable.
        try:
            reply_markup = await maintenance_callbacks.with_maintenance_button(
                reply_markup, device, update.effective_user.id,
            )
        except Exception as maintenance_error:
            logger.warning(
                "maintenance button unavailable device=%s error_type=%s; preserving core menu",
                device, type(maintenance_error).__name__,
            )
            try:
                await error_reporting.report_service_issue(
                    context, type(maintenance_error).__name__,
                    context_label="equipment.menu.maintenance_button",
                    failure_feature="equipment", user_id=update.effective_user.id,
                )
            except Exception as report_error:
                logger.warning(
                    "maintenance degradation report failed type=%s",
                    type(report_error).__name__,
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
    if action == "definition":
        edit_row = [
            styled_button(
                "✏️ ویرایش متن معرفی", PRIMARY,
                callback_data=menu_builder.encode_admin_edit_field(device, action),
            ),
            styled_button(
                "🖼 افزودن/تغییر تصویر", PRIMARY,
                callback_data=f"admin_edit_photo:{device}",
            ),
        ]
    else:
        edit_row = [
            styled_button(
                "✏️ ویرایش این متن", PRIMARY,
                callback_data=menu_builder.encode_admin_edit_field(device, action),
            )
        ]
    return InlineKeyboardMarkup(list(reply_markup.inline_keyboard) + [edit_row])


async def _notify_delivery_problem(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    result: DeliveryResult,
    *,
    device: str,
    operation: str,
    user_id: int | None = None,
    min_interval_seconds: float = 1.1,
) -> None:
    """Tell the user what is known; never trigger a second content send."""
    if result.status is DeliveryStatus.RATE_LIMITED:
        delay = result.retry_after
        text = (
            "تلگرام موقتاً درخواست را محدود کرده است"
            + (f". حدود {int(delay)} ثانیه بعد دوباره تلاش کنید." if delay is not None else ". کمی بعد دوباره تلاش کنید.")
        )
    elif result.status is DeliveryStatus.UNKNOWN:
        text = (
            "وضعیت ارسال از تلگرام تأیید نشد. برای جلوگیری از نمایش تکراری، "
            "فعلاً دوباره روی دکمه نزنید؛ چند لحظه بعد وضعیت را بررسی کنید."
        )
    else:
        text = messages.GENERIC_UNAVAILABLE

    try:
        await error_reporting.report_service_issue(
            context, f"{operation}:{result.status.value}:{result.error_type or 'unknown'}",
            context_label="equipment.content_delivery",
            failure_feature="equipment", user_id=user_id,
        )
    except Exception as report_error:
        logger.warning(
            "equipment delivery failure report failed device=%s type=%s",
            device, type(report_error).__name__,
        )

    await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
    notice = await call_telegram_once(
        lambda: context.bot.send_message(chat_id=chat_id, text=text),
        label=f"equipment_delivery_notice:{device}:{operation}",
    )
    if notice.status is DeliveryStatus.RATE_LIMITED:
        await defer_equipment_chat_sends(chat_id, notice.retry_after, min_interval_seconds)
    if notice.status is not DeliveryStatus.SENT:
        logger.warning(
            "equipment delivery notice failed device=%s operation=%s status=%s",
            device, operation, notice.status.value,
        )


def _normalize_equipment_photo(photo, *, device: str):
    """Keep known Telegram file IDs or valid JPEG/PNG BLOBs; ignore malformed values."""
    if photo is None:
        return None
    if isinstance(photo, str):
        return photo if photo.strip() else None
    if isinstance(photo, (bytes, bytearray, memoryview)):
        raw = bytes(photo)
        if not raw:
            return None
        try:
            equipment_photo_filename(raw)
        except ValueError:
            logger.warning("ignoring unsupported equipment photo blob device=%s", device)
            return None
        return raw

    logger.warning(
        "ignoring malformed equipment photo device=%s type=%s",
        device, type(photo).__name__,
    )
    return None


def _equipment_photo_upload_filename(photo) -> str | None:
    """Provide a filename so PTB can infer the MIME type of stored image bytes."""
    if not isinstance(photo, (bytes, bytearray, memoryview)):
        return None
    try:
        return equipment_photo_filename(photo)
    except ValueError:
        return None

async def _send_definition_photo(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    device_info: str,
    device_photo,
    reply_markup: InlineKeyboardMarkup,
    device: str,
    *,
    min_interval_seconds: float = 1.1,
) -> DeliveryResult:
    """Send the definition photo once; ambiguous outcomes must not trigger text resend."""
    prepared = prepare_equipment_text(device_info)
    if utf16_len(prepared.legacy) > 1024:
        # Keep the image visible even when the legacy caption limit is exceeded:
        # send the photo first, then deliver the introduction as normal text.
        await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
        photo_result = await call_telegram_once(
            lambda: context.bot.send_photo(
                chat_id=chat_id,
                photo=device_photo,
                filename=_equipment_photo_upload_filename(device_photo),
                reply_markup=reply_markup,
            ),
            label=f"send_photo_without_caption:{device}",
        )
        if photo_result.status is DeliveryStatus.RATE_LIMITED:
            await defer_equipment_chat_sends(chat_id, photo_result.retry_after, min_interval_seconds)
        if photo_result.status is not DeliveryStatus.SENT:
            return photo_result
        # The shared per-chat limiter also reserves the following text slot.
        try:
            text_result = await _send_new_text_message(
                context, chat_id, device_info, None, device, "definition",
                use_rich=False, min_interval_seconds=min_interval_seconds,
            )
        except asyncio.CancelledError:
            photo_message_id = getattr(photo_result.value, "message_id", None)
            if photo_message_id is not None:
                await _cleanup_sent_messages(
                    context, chat_id, [photo_message_id],
                    label=f"cleanup_cancelled_definition_photo:{device}",
                )
            raise

        if text_result.status is not DeliveryStatus.SENT:
            photo_message_id = getattr(photo_result.value, "message_id", None)
            if photo_message_id is not None:
                await _cleanup_sent_messages(
                    context, chat_id, [photo_message_id],
                    label=f"cleanup_partial_definition_photo:{device}",
                )
            return DeliveryResult(
                text_result.status,
                retry_after=text_result.retry_after,
                error_type="DefinitionTextDeliveryFailedAfterPhoto",
            )
        return DeliveryResult(DeliveryStatus.SENT, value=photo_result.value)

    await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
    photo_result = await call_telegram_once(
        lambda: context.bot.send_photo(
            chat_id=chat_id,
            caption=prepared.legacy,
            photo=device_photo,
            filename=_equipment_photo_upload_filename(device_photo),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=reply_markup,
        ),
        label=f"send_photo:{device}",
    )
    if photo_result.status is DeliveryStatus.RATE_LIMITED:
        await defer_equipment_chat_sends(chat_id, photo_result.retry_after, min_interval_seconds)
    return photo_result


async def _cleanup_sent_messages(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    message_ids: list[int],
    *,
    label: str,
) -> None:
    """Best-effort removal of messages known to have been delivered."""
    for message_id in reversed(message_ids):
        try:
            await async_retry(
                lambda message_id=message_id: context.bot.delete_message(
                    chat_id=chat_id, message_id=message_id,
                ),
                retries=1,
                label=label,
            )
        except Exception as cleanup_error:
            logger.warning(
                "%s failed message_id=%s error_type=%s",
                label, message_id, type(cleanup_error).__name__,
            )


async def _send_new_text_message(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    device_info: str,
    reply_markup: InlineKeyboardMarkup,
    device: str,
    action: str,
    *,
    use_rich: bool = True,
    min_interval_seconds: float = 1.1,
) -> DeliveryResult:
    """Send equipment content using Rich -> legacy Markdown -> plain text.

    Every new-message API call is attempted once. Only an explicit rejection
    (e.g. invalid Markdown) permits a fallback; a network timeout is ambiguous
    and must not cause another copy of the same content to be sent.
    """
    prepared = prepare_equipment_text(device_info)
    if not prepared.source.strip():
        return DeliveryResult(DeliveryStatus.REJECTED, error_type="EmptyContent")

    if use_rich:
        await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
        rich_result = await send_rich_message_result(
            context.bot, chat_id, prepared.rich, reply_markup=reply_markup,
        )
        if rich_result.status is DeliveryStatus.SENT:
            return rich_result
        if rich_result.status is not DeliveryStatus.REJECTED:
            if rich_result.status is DeliveryStatus.RATE_LIMITED:
                await defer_equipment_chat_sends(
                    chat_id, rich_result.retry_after, min_interval_seconds,
                )
            return rich_result

    # Even when Rich API is skipped (e.g. definition sent after a separate photo),
    # the fallback must still convert Rich Markdown into Telegram legacy Markdown.
    legacy_text = prepared.legacy
    parts = tuple(split_legacy(legacy_text))
    sent_message_ids: list[int] = []

    try:
        for i, part in enumerate(parts):
            await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
            markup = reply_markup if i == len(parts) - 1 else None
            result = await call_telegram_once(
                lambda part=part, markup=markup: context.bot.send_message(
                    chat_id=chat_id, text=part, parse_mode=ParseMode.MARKDOWN,
                    reply_markup=markup,
                ),
                label=f"send_text_markdown:{device}:{action}:{i}",
            )

            if result.status is DeliveryStatus.REJECTED:
                plain_part = legacy_to_plain(part)
                await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
                result = await call_telegram_once(
                    lambda plain_part=plain_part, markup=markup: context.bot.send_message(
                        chat_id=chat_id, text=plain_part, reply_markup=markup,
                    ),
                    label=f"send_text_plain:{device}:{action}:{i}",
                )

            if result.status is DeliveryStatus.RATE_LIMITED:
                await defer_equipment_chat_sends(chat_id, result.retry_after, min_interval_seconds)
            if result.status is not DeliveryStatus.SENT:
                # The current chunk may have an unknown outcome; only remove
                # earlier chunks whose message IDs were confirmed by Telegram.
                await _cleanup_sent_messages(
                    context, chat_id, sent_message_ids,
                    label=f"cleanup_partial_text:{device}:{action}",
                )
                logger.warning(
                    "equipment text delivery stopped device=%s action=%s chunk=%d status=%s",
                    device, action, i, result.status.value,
                )
                return result

            message_id = getattr(result.value, "message_id", None)
            if message_id is not None:
                sent_message_ids.append(message_id)
    except asyncio.CancelledError:
        # A cancelled request may already have reached Telegram, so its ID is
        # unknown and must not be guessed. Remove only previously confirmed
        # chunks, then propagate cancellation to the managed operation owner.
        await _cleanup_sent_messages(
            context, chat_id, sent_message_ids,
            label=f"cleanup_cancelled_text:{device}:{action}",
        )
        raise

    return DeliveryResult(DeliveryStatus.SENT)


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
    user_id: int | None = None,
    min_interval_seconds: float = 1.1,
) -> None:
    """Use one normalized content contract for every equipment text action."""
    prepared = prepare_equipment_text(device_info)
    if not prepared.source.strip():
        await _notify_delivery_problem(
            context, chat_id,
            DeliveryResult(DeliveryStatus.REJECTED, error_type="EmptyContent"),
            device=device, operation=action, user_id=user_id,
            min_interval_seconds=min_interval_seconds,
        )
        return

    if use_rich:
        rich_result = await edit_rich_message_result(
            context.bot, chat_id, query.message.message_id, prepared.rich,
            reply_markup=reply_markup,
        )
        if rich_result.status is DeliveryStatus.SENT:
            return
        if rich_result.status is not DeliveryStatus.REJECTED:
            await _notify_delivery_problem(
                context, chat_id, rich_result, device=device, operation=action, user_id=user_id,
                min_interval_seconds=min_interval_seconds,
            )
            return

    legacy = prepared.legacy if use_rich else prepared.source
    if utf16_len(legacy) <= LEGACY_LIMIT:
        markdown_result = await call_telegram_once(
            lambda: query.edit_message_text(
                text=legacy, parse_mode=ParseMode.MARKDOWN, reply_markup=reply_markup,
            ),
            label=f"edit_text:{device}:{action}",
        )
        if markdown_result.status is DeliveryStatus.SENT:
            return
        if markdown_result.status is not DeliveryStatus.REJECTED:
            await _notify_delivery_problem(
                context, chat_id, markdown_result, device=device, operation=action, user_id=user_id,
                min_interval_seconds=min_interval_seconds,
            )
            return

        plain_result = await call_telegram_once(
            lambda: query.edit_message_text(
                text=prepared.plain if use_rich else legacy_to_plain(legacy),
                reply_markup=reply_markup,
            ),
            label=f"edit_text_plain:{device}:{action}",
        )
        if plain_result.status is DeliveryStatus.SENT:
            return
        if plain_result.status is not DeliveryStatus.REJECTED:
            await _notify_delivery_problem(
                context, chat_id, plain_result, device=device, operation=action, user_id=user_id,
                min_interval_seconds=min_interval_seconds,
            )
            return

    # Existing message is a photo, too long, or cannot be edited. Send first;
    # remove the old one only after the new content is definitely delivered.
    result = await _send_new_text_message(
        context, chat_id, device_info, reply_markup, device, action,
        use_rich=use_rich, min_interval_seconds=min_interval_seconds,
    )
    if result.status is not DeliveryStatus.SENT:
        await _notify_delivery_problem(
            context, chat_id, result, device=device, operation=action, user_id=user_id,
            min_interval_seconds=min_interval_seconds,
        )
        return

    try:
        await async_retry(lambda: query.delete_message(), retries=1, label=f"delete:{device}")
    except Exception as e:
        logger.debug("delete_message skipped device=%s: %s", device, e)


async def handle_device_action(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    data: str,
    *,
    callback_answered: bool = False,
):
    decoded = menu_builder.decode_device_action(data)
    query = update.callback_query

    if decoded is None:
        await _safe_answer(query, "درخواست نامعتبر است.", alert=True)
        return

    device, action, line = decoded
    chat_id = update.effective_chat.id
    min_interval_seconds = chat_send_interval_seconds(
        getattr(update.effective_chat, "type", "private")
    )

    if not menu_builder.is_device(device) or not menu_builder.is_menu(line):
        await _safe_answer(query, "اطلاعاتی یافت نشد.", alert=True)
        return

    # --- معرفی دستگاه (عکس) ---
    if action == "definition":
        result = await equipment_repository.get_definition_with_photo(device)
        if result:
            device_info, raw_device_photo = result
            device_photo = _normalize_equipment_photo(raw_device_photo, device=device)
            if not (device_info and device_info.strip()) and device_photo is None:
                result = None
            else:
                result = (device_info, device_photo)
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
                if not callback_answered:
                    await _safe_answer(query)
                await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
                await context.bot.send_message(
                    chat_id=chat_id,
                    text="این بخش هنوز محتوایی نداره. با دکمه‌ی زیر می‌تونید اضافه‌ش کنید.",
                    reply_markup=reply_markup,
                )
            else:
                if callback_answered:
                    await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
                    await context.bot.send_message(
                        chat_id=chat_id, text="اطلاعاتی یافت نشد.",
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

        if not callback_answered:
            await _safe_answer(query)

        if device_photo is None:
            # C-05: ردیف معرفی متن دارد ولی عکس ندارد. قبلاً با photo=None
            # send_photo می‌زد و کاربر «سرویس موقتاً در دسترس نیست» می‌دید.
            await _show_text_action(
                query, context, chat_id, device_info, reply_markup, device, action,
                use_rich=True, user_id=update.effective_user.id,
                min_interval_seconds=min_interval_seconds,
            )
            return

        photo_result = await _send_definition_photo(
            context, chat_id, device_info, device_photo, reply_markup, device,
            min_interval_seconds=min_interval_seconds,
        )
        if photo_result.status is not DeliveryStatus.SENT:
            if photo_result.error_type == "DefinitionTextDeliveryFailedAfterPhoto":
                await _notify_delivery_problem(
                    context, chat_id, photo_result,
                    device=device, operation="definition_text", user_id=update.effective_user.id,
                    min_interval_seconds=min_interval_seconds,
                )
            elif photo_result.status is DeliveryStatus.REJECTED:
                # A definite rejection (invalid file_id/legacy caption) permits
                # text fallback. Unknown network outcomes do not.
                logger.info("definition photo rejected; falling back to text device=%s", device)
                await _show_text_action(
                    query, context, chat_id, device_info or "", reply_markup, device, action,
                    use_rich=True, user_id=update.effective_user.id,
                    min_interval_seconds=min_interval_seconds,
                )
            else:
                await _notify_delivery_problem(
                    context, chat_id, photo_result, device=device, operation="definition_photo",
                    user_id=update.effective_user.id, min_interval_seconds=min_interval_seconds,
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
    if not device_info or not device_info.strip():
        # همون منطق بالا: ادمین باید بتونه فیلد خالی رو از همین‌جا پر کنه.
        if is_admin(update.effective_user.id):
            reply_markup = with_admin_edit_button(
                menu_builder.get_device_detail_markup(device, line),
                device, action, update.effective_user.id,
            )
            if not callback_answered:
                await _safe_answer(query)
            await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
            await context.bot.send_message(
                chat_id=chat_id,
                text="این بخش هنوز محتوایی نداره. با دکمه‌ی زیر می‌تونید اضافه‌ش کنید.",
                reply_markup=reply_markup,
            )
        else:
            if callback_answered:
                await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
                await context.bot.send_message(
                    chat_id=chat_id, text="اطلاعاتی برای این بخش یافت نشد.",
                )
            else:
                await _safe_answer(query, "اطلاعاتی برای این بخش یافت نشد.", alert=True)
        return

    reply_markup = menu_builder.get_device_detail_markup(device, line)
    reply_markup = with_admin_edit_button(
        reply_markup, device, action, update.effective_user.id,
    )

    if not callback_answered:
        await _safe_answer(query)
    await _show_text_action(
        query, context, chat_id, device_info, reply_markup, device, action,
        use_rich=True, user_id=update.effective_user.id,
        min_interval_seconds=min_interval_seconds,
    )


async def route(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str) -> bool:
    """اگر data مربوط به درخت تجهیزات بود True."""
    manager = get_operation_manager(context)
    user = update.effective_user
    is_equipment_callback = (
        menu_builder.is_device(data)
        or menu_builder.decode_device_action(data) is not None
        or menu_builder.is_menu(data)
    )
    if (
        is_equipment_callback
        and manager is not None
        and user is not None
        and manager.active_feature(user.id) == "equipment"
    ):
        await _safe_answer(
            update.callback_query,
            "نمایش اطلاعات قبلی هنوز در حال انجام است؛ پس از پایان آن دوباره از منو استفاده کنید.",
            alert=True,
        )
        return True

    if not is_equipment_callback:
        return False
    chat = update.effective_chat
    if chat is None:
        await _safe_answer(update.callback_query, "درخواست نامعتبر است.", alert=True)
        return True

    if menu_builder.is_device(data) or menu_builder.is_menu(data):
        async with equipment_chat_delivery_session(chat.id, wait=False) as acquired:
            if not acquired:
                await _safe_answer(update.callback_query, "نمایش اطلاعات در این چت در حال انجام است.", alert=True)
            elif menu_builder.is_device(data):
                await handle_device_click(update, context, data)
            else:
                await handle_menu_click(update, context, data)
        return True
    if menu_builder.decode_device_action(data) is not None:
        if manager is None:
            async with equipment_chat_delivery_session(chat.id, wait=False) as acquired:
                if acquired:
                    await handle_device_action(update, context, data)
                else:
                    await _safe_answer(update.callback_query, "نمایش اطلاعات در این چت در حال انجام است.", alert=True)
            return True

        if user is None:
            await _safe_answer(update.callback_query, "درخواست نامعتبر است.", alert=True)
            return True

        start_operation = asyncio.Event()

        async def run_device_action():
            await start_operation.wait()
            async with equipment_chat_delivery_session(chat.id):
                await handle_device_action(
                    update, context, data, callback_answered=True,
                )

        accepted = manager.submit(
            context.application,
            user_id=user.id,
            feature="equipment",
            operation=run_device_action(),
            update=update,
        )
        if not accepted:
            await _safe_answer(
                update.callback_query,
                "در حال حاضر عملیات دیگری برای شما در حال اجراست؛ پس از پایان آن دوباره تلاش کنید.",
                alert=True,
            )
        else:
            # Acknowledge the callback before any DB read or Telegram content send.
            await _safe_answer(update.callback_query)
            start_operation.set()
        return True
    return False