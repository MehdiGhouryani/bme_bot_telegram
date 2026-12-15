# src/bme_bot/handlers/maintenance_callbacks.py
#
# فاز M2: نمایش بخش «تعمیرات و نگهداری» به
# کاربر عادی. بدون ConversationHandler — کاملاً stateless، هم‌الگو با
# equipment_callbacks.handle_device_click/handle_device_action (فقط تپ روی
# دکمه، بدون هیچ ورودی متنی از کاربر لازم).
#
# چرا فایل جدا از equipment_callbacks.py؟ طبق قانون ۲ («هر فیچر فایل مستقل
# خودش»)، این یک دامنه‌ی مفهومی جداست، هرچند with_maintenance_button باید از
# equipment_callbacks.handle_device_click فراخوانی شود (نقطه‌ی اتصال حداقلی،
# دقیقاً هم‌الگو با این‌که equipment_admin_edit.py هم از equipment_callbacks
# وارد می‌کند).

from __future__ import annotations

import asyncio
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from ..db import maintenance_repository
from ..keyboards import menu_builder
from ..utils.admin import is_admin
from ..utils import error_reporting
from ..utils.rich_message import send_rich_message_result
from ..utils.telegram_delivery import DeliveryResult, DeliveryStatus, call_telegram_once
from ..utils.operation_manager import get_operation_manager
from ..utils.equipment_delivery import (
    chat_send_interval_seconds,
    defer_equipment_chat_sends,
    equipment_chat_delivery_session,
    wait_for_equipment_chat_send,
)
from ..utils.text_chunking import split_into_chunks

logger = logging.getLogger(__name__)

_NOT_FOUND_MESSAGE = "اطلاعاتی یافت نشد."


def _view_section_callback(device: str, item_key: str) -> str:
    callback_data = f"maint_view_v:{device}:{item_key}"
    if len(callback_data.encode("utf-8")) > 64:
        raise ValueError("maintenance viewer callback_data exceeds Telegram's 64-byte limit")
    return callback_data


async def with_maintenance_button(
    reply_markup: InlineKeyboardMarkup, device: str, user_id: int,
) -> InlineKeyboardMarkup:
    """نمایش مسیر کاربر برای همه؛ ادمین علاوه بر آن دکمه‌ی ویرایش را می‌بیند."""
    rows = []
    try:
        if (
            await maintenance_repository.is_enabled(device)
            and await maintenance_repository.has_any_content(device)
        ):
            rows.append([InlineKeyboardButton(
                "🛠 تعمیرات و نگهداری", callback_data=f"maint_view_open:{device}",
            )])
    except Exception as lookup_error:
        # A temporary DB issue must not hide the admin's management entry point.
        logger.warning(
            "maintenance button visibility lookup failed device=%s error_type=%s",
            device, type(lookup_error).__name__,
        )

    if is_admin(user_id):
        rows.append([InlineKeyboardButton(
            "🔧 مدیریت تعمیرات و نگهداری", callback_data=f"maint_admin_open:{device}",
        )])

    if not rows:
        return reply_markup
    return InlineKeyboardMarkup(list(reply_markup.inline_keyboard) + rows)


async def _show_sub_item_list(update: Update, context: ContextTypes.DEFAULT_TYPE, device: str) -> None:
    query = update.callback_query
    if not await maintenance_repository.is_enabled(device):
        await query.answer("این بخش تعمیرات غیرفعال است.", show_alert=True)
        return
    sections = await maintenance_repository.get_sections(device)
    populated_sections = [section for section in sections if section["item_count"] > 0]
    if not populated_sections:
        await query.answer(_NOT_FOUND_MESSAGE, show_alert=True)
        return

    rows = [
        [InlineKeyboardButton(
            section["label"],
            callback_data=_view_section_callback(device, section["item_key"]),
        )]
        for section in populated_sections
    ]
    rows.append([InlineKeyboardButton("⬅️ بازگشت به دستگاه", callback_data=device)])

    await query.answer()
    menu_text = f"🛠 تعمیرات و نگهداری — {device}\n\nیه زیربخش رو انتخاب کنید:"
    markup = InlineKeyboardMarkup(rows)
    edit_result = await call_telegram_once(
        lambda: query.edit_message_text(text=menu_text, reply_markup=markup),
        label=f"maintenance_menu_edit:{device}",
    )
    if edit_result.status is DeliveryStatus.REJECTED:
        # Only a definite edit rejection permits replacing the old message.
        # A network timeout may mean the edit already happened, so sending a
        # second menu would create a duplicate screen.
        await wait_for_equipment_chat_send(
            query.message.chat_id,
            chat_send_interval_seconds(getattr(getattr(update, "effective_chat", None), "type", "private")),
        )
        send_result = await call_telegram_once(
            lambda: context.bot.send_message(
                chat_id=query.message.chat_id, text=menu_text, reply_markup=markup,
            ),
            label=f"maintenance_menu_fallback:{device}",
        )
        if send_result.status is not DeliveryStatus.SENT:
            logger.warning(
                "maintenance menu fallback failed device=%s status=%s",
                device, send_result.status.value,
            )
    elif edit_result.status is not DeliveryStatus.SENT:
        logger.warning(
            "maintenance menu edit outcome not confirmed device=%s status=%s",
            device, edit_result.status.value,
        )


async def _cleanup_known_messages(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    message_ids: list[int],
    *,
    label: str,
) -> None:
    """Best-effort removal of messages known to have been delivered."""
    for message_id in reversed(message_ids):
        result = await call_telegram_once(
            lambda message_id=message_id: context.bot.delete_message(
                chat_id=chat_id, message_id=message_id,
            ),
            label=label,
        )
        if result.status is not DeliveryStatus.SENT:
            logger.warning(
                "%s failed message_id=%s status=%s",
                label, message_id, result.status.value,
            )


async def _send_text_item(
    context: ContextTypes.DEFAULT_TYPE, chat_id: int, text_content: str,
    *, label: str, min_interval_seconds: float = 1.1,
) -> DeliveryResult:
    if not text_content or not text_content.strip():
        return DeliveryResult(DeliveryStatus.REJECTED, error_type="EmptyText")
    await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
    rich_result = await send_rich_message_result(context.bot, chat_id, text_content)
    if rich_result.status is DeliveryStatus.SENT:
        return rich_result
    if rich_result.status is not DeliveryStatus.REJECTED:
        # A network timeout may already have delivered the Rich message; never duplicate it.
        if rich_result.status is DeliveryStatus.RATE_LIMITED:
            await defer_equipment_chat_sends(
                chat_id, rich_result.retry_after, min_interval_seconds,
            )
        return rich_result
    chunks = split_into_chunks(text_content)
    if not chunks:
        return DeliveryResult(DeliveryStatus.REJECTED, error_type="EmptyText")
    sent_message_ids: list[int] = []
    try:
        for index, chunk in enumerate(chunks):
            await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
            result = await call_telegram_once(
                lambda chunk=chunk: context.bot.send_message(chat_id=chat_id, text=chunk),
                label=f"{label}:text:{index}",
            )
            if result.status is DeliveryStatus.RATE_LIMITED:
                await defer_equipment_chat_sends(
                    chat_id, result.retry_after, min_interval_seconds,
                )
            if result.status is not DeliveryStatus.SENT:
                await _cleanup_known_messages(
                    context, chat_id, sent_message_ids,
                    label=f"{label}:cleanup_partial",
                )
                return result
            message_id = getattr(result.value, "message_id", None)
            if message_id is not None:
                sent_message_ids.append(message_id)
    except asyncio.CancelledError:
        # The in-flight chunk may have an unknown outcome. Only delete earlier
        # chunks with a message ID confirmed by Telegram.
        await _cleanup_known_messages(
            context, chat_id, sent_message_ids,
            label=f"{label}:cleanup_cancelled",
        )
        raise
    return DeliveryResult(DeliveryStatus.SENT)


async def _send_item(
    context: ContextTypes.DEFAULT_TYPE, chat_id: int, item: tuple, *,
    index: int = 0, min_interval_seconds: float = 1.1,
) -> DeliveryResult:
    """Send stored media once; deliver its caption as a Rich text message."""
    content_type, text_content, file_id = item
    caption = str(text_content) if text_content is not None else ""

    if content_type == "text":
        return await _send_text_item(
            context, chat_id, caption, label=f"maintenance_item:{index}",
            min_interval_seconds=min_interval_seconds,
        )

    if content_type not in {"photo", "video"}:
        return DeliveryResult(DeliveryStatus.REJECTED, error_type="UnsupportedContentType")
    if not file_id:
        if caption.strip():
            return await _send_text_item(
                context, chat_id, caption, label=f"maintenance_item:{index}:missing_media",
                min_interval_seconds=min_interval_seconds,
            )
        return DeliveryResult(DeliveryStatus.REJECTED, error_type="MissingFileId")

    await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
    if content_type == "photo":
        media_result = await call_telegram_once(
            lambda: context.bot.send_photo(chat_id=chat_id, photo=file_id),
            label=f"maintenance_item:{index}:photo",
        )
    else:
        media_result = await call_telegram_once(
            lambda: context.bot.send_video(chat_id=chat_id, video=file_id),
            label=f"maintenance_item:{index}:video",
        )

    if media_result.status is DeliveryStatus.RATE_LIMITED:
        await defer_equipment_chat_sends(
            chat_id, media_result.retry_after, min_interval_seconds,
        )
    if media_result.status is DeliveryStatus.REJECTED:
        if caption.strip():
            caption_result = await _send_text_item(
                context, chat_id, caption, label=f"maintenance_item:{index}:caption_fallback",
                min_interval_seconds=min_interval_seconds,
            )
            # The caption remains useful context, but the media itself failed.
            # Report the item as partial rather than counting it as fully delivered.
            if caption_result.status is DeliveryStatus.SENT:
                return DeliveryResult(
                    DeliveryStatus.REJECTED,
                    error_type="MediaRejectedCaptionDelivered",
                )
            return caption_result
        return media_result
    if media_result.status is not DeliveryStatus.SENT:
        return media_result

    if caption.strip():
        media_message_id = getattr(media_result.value, "message_id", None)
        try:
            caption_result = await _send_text_item(
                context, chat_id, caption, label=f"maintenance_item:{index}:caption",
                min_interval_seconds=min_interval_seconds,
            )
        except asyncio.CancelledError:
            if media_message_id is not None:
                await _cleanup_known_messages(
                    context, chat_id, [media_message_id],
                    label=f"maintenance_item:{index}:cleanup_cancelled_media",
                )
            raise

        if caption_result.status is not DeliveryStatus.SENT:
            if media_message_id is not None:
                await _cleanup_known_messages(
                    context, chat_id, [media_message_id],
                    label=f"maintenance_item:{index}:cleanup_partial_media",
                )
            return DeliveryResult(
                caption_result.status,
                retry_after=caption_result.retry_after,
                error_type="MediaCaptionDeliveryFailed",
            )
    return DeliveryResult(DeliveryStatus.SENT, value=media_result.value)


async def _show_items(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    device: str,
    item_key: str,
    *,
    callback_answered: bool = False,
) -> None:
    query = update.callback_query
    chat_id = query.message.chat_id
    min_interval_seconds = chat_send_interval_seconds(
        getattr(getattr(update, "effective_chat", None), "type", "private")
    )
    if not await maintenance_repository.is_enabled(device):
        if callback_answered:
            await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
            await context.bot.send_message(
                chat_id=chat_id, text="این بخش تعمیرات غیرفعال است.",
            )
        else:
            await query.answer("این بخش تعمیرات غیرفعال است.", show_alert=True)
        return
    items = await maintenance_repository.get_items(device, item_key)
    if not items:
        if callback_answered:
            await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
            await context.bot.send_message(
                chat_id=chat_id, text=_NOT_FOUND_MESSAGE,
            )
        else:
            await query.answer(_NOT_FOUND_MESSAGE, show_alert=True)
        return

    if not callback_answered:
        await query.answer()
    delivered = 0
    failed = 0

    for index, item in enumerate(items, start=1):
        try:
            result = await _send_item(
                context, chat_id, item, index=index,
                min_interval_seconds=min_interval_seconds,
            )
        except Exception as e:
            logger.exception(
                "maintenance item failed device=%s item_key=%s item=%d",
                device, item_key, index,
            )
            result = DeliveryResult(DeliveryStatus.UNKNOWN, error_type=type(e).__name__)

        if result.status is DeliveryStatus.SENT:
            delivered += 1
        else:
            failed += 1
            logger.warning(
                "maintenance item not fully delivered device=%s item_key=%s item=%d status=%s error_type=%s",
                device, item_key, index, result.status.value, result.error_type,
            )

    if failed:
        try:
            await error_reporting.report_service_issue(
                context, f"partial_delivery:{delivered}/{len(items)}",
                context_label="maintenance.items",
                failure_feature="equipment",
                user_id=update.effective_user.id if update.effective_user else None,
            )
        except Exception as report_error:
            logger.warning(
                "maintenance partial-delivery report failed type=%s",
                type(report_error).__name__,
            )

        # Successful delivery needs no extra confirmation message. The
        # section-selection message (including its back button) remains usable.
        # Only notify the user when at least one item could not be delivered.
        await wait_for_equipment_chat_send(chat_id, min_interval_seconds)
        notice = await call_telegram_once(
            lambda: context.bot.send_message(
                chat_id=chat_id,
                text="⚠️ بخشی از محتوای این زیربخش نمایش داده نشد. لطفاً کمی بعد دوباره تلاش کنید.",
            ),
            label=f"maintenance_partial_notice:{device}:{item_key}",
        )
        if notice.status is DeliveryStatus.RATE_LIMITED:
            await defer_equipment_chat_sends(chat_id, notice.retry_after, min_interval_seconds)
        if notice.status is not DeliveryStatus.SENT:
            logger.warning(
                "maintenance partial notice delivery failed device=%s item_key=%s status=%s",
                device, item_key, notice.status.value,
            )

async def route(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str) -> None:
    query = update.callback_query
    manager = get_operation_manager(context)
    user = update.effective_user
    if (
        data.startswith(("maint_view_item:", "maint_view_v:", "maint_view_open:"))
        and manager is not None
        and user is not None
        and manager.active_feature(user.id) == "equipment"
    ):
        await query.answer(
            "نمایش اطلاعات قبلی هنوز در حال انجام است؛ پس از پایان آن دوباره از منو استفاده کنید.",
            show_alert=True,
        )
        return

    if data.startswith(("maint_view_item:", "maint_view_v:")):
        parts = data.split(":", 2)
        if len(parts) != 3:
            await query.answer(_NOT_FOUND_MESSAGE, show_alert=True)
            return
        _, device, item_key = parts
        if not menu_builder.is_device(device):
            await query.answer(_NOT_FOUND_MESSAGE, show_alert=True)
            return
        if manager is None:
            async with equipment_chat_delivery_session(query.message.chat_id, wait=False) as acquired:
                if not acquired:
                    await query.answer("نمایش اطلاعات در این چت در حال انجام است.", show_alert=True)
                elif not await maintenance_repository.get_section(device, item_key):
                    await query.answer(_NOT_FOUND_MESSAGE, show_alert=True)
                else:
                    await _show_items(update, context, device, item_key)
            return
        if user is None:
            await query.answer(_NOT_FOUND_MESSAGE, show_alert=True)
            return

        start_operation = asyncio.Event()

        async def run_maintenance_items():
            await start_operation.wait()
            async with equipment_chat_delivery_session(query.message.chat_id):
                # Keep even section validation off the sequential update dispatcher.
                if not await maintenance_repository.get_section(device, item_key):
                    interval = chat_send_interval_seconds(
                        getattr(getattr(update, "effective_chat", None), "type", "private")
                    )
                    await wait_for_equipment_chat_send(query.message.chat_id, interval)
                    await context.bot.send_message(
                        chat_id=query.message.chat_id, text=_NOT_FOUND_MESSAGE,
                    )
                    return
                await _show_items(
                    update, context, device, item_key, callback_answered=True,
                )

        accepted = manager.submit(
            context.application,
            user_id=user.id,
            feature="equipment",
            operation=run_maintenance_items(),
            update=update,
        )
        if not accepted:
            await query.answer(
                "در حال حاضر عملیات دیگری برای شما در حال اجراست؛ پس از پایان آن دوباره تلاش کنید.",
                show_alert=True,
            )
        else:
            # Acknowledge before the section lookup and any content DB reads.
            # Even if Telegram's callback acknowledgement fails, never leave
            # the accepted managed operation parked behind this gate forever.
            try:
                await query.answer()
            except Exception as answer_error:
                logger.warning(
                    "maintenance callback acknowledgement failed error_type=%s",
                    type(answer_error).__name__,
                )
            finally:
                start_operation.set()
        return

    if data.startswith("maint_view_open:"):
        _, device = data.split(":", 1)
        if not menu_builder.is_device(device):
            await query.answer(_NOT_FOUND_MESSAGE, show_alert=True)
            return
        async with equipment_chat_delivery_session(query.message.chat_id, wait=False) as acquired:
            if acquired:
                await _show_sub_item_list(update, context, device)
            else:
                await query.answer("نمایش اطلاعات در این چت در حال انجام است.", show_alert=True)
        return

    await query.answer(_NOT_FOUND_MESSAGE, show_alert=True)
