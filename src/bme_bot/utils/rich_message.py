# src/bme_bot/utils/rich_message.py
#
# Helperهای Rich Message با حفظ مسیرهای fallback قدیمی.
# نکته‌ی حیاتی: ارسال پیام جدید پس از NetworkError/Timeout نباید خودکار تکرار
# شود؛ ممکن است تلگرام پیام را دریافت کرده باشد ولی پاسخ به کلاینت نرسیده باشد.
# برای همین نتیجه‌ی عملیات سه‌حالته است: موفق، رد قطعی (fallback امن)، یا
# نتیجه‌ی نامشخص (بدون ارسال دوباره).

import logging

from .telegram_delivery import (
    DeliveryOutcomeUnknown as DeliveryOutcomeUnknown,
    DeliveryRateLimited as DeliveryRateLimited,
    DeliveryResult,
    DeliveryStatus,
    call_telegram_once,
    raise_for_unsafe_fallback,
)

logger = logging.getLogger(__name__)

# سقف رسمی sendRichMessage. اگر محتوا از این بیشتر بود، مسیر جایگزین امن است.
RICH_MESSAGE_MAX_BYTES = 32768


async def send_rich_message_result(bot, chat_id, markdown_text: str, **extra) -> DeliveryResult:
    """ارسال یک‌باره و بازگرداندن نتیجه‌ی دقیق برای تصمیم‌گیری fallback."""
    if len(markdown_text.encode("utf-8")) > RICH_MESSAGE_MAX_BYTES:
        logger.info("send_rich_message: content exceeds %d bytes, skipping", RICH_MESSAGE_MAX_BYTES)
        return DeliveryResult(DeliveryStatus.REJECTED, error_type="ContentTooLarge")

    request = getattr(bot, "do_api_request", None)
    if not callable(request):
        return DeliveryResult(DeliveryStatus.REJECTED, error_type="RichApiUnavailable")

    return await call_telegram_once(
        lambda: request(
            "sendRichMessage",
            {"chat_id": chat_id, "rich_message": {"markdown": markdown_text}, **extra},
        ),
        label="send_rich_message",
    )


async def send_rich_message(bot, chat_id, markdown_text: str, **extra) -> bool:
    """سازگاری با مصرف‌کنندگان قدیمی.

    True فقط به معنی تأیید موفقیت از API است. False فقط وقتی برمی‌گردد که
    درخواست قطعاً ارسال نشده/رد شده باشد و fallback امن باشد. برای نتیجه‌ی
    نامشخص شبکه یا Rate Limit، exception اختصاصی می‌دهیم تا caller متن را
    کورکورانه دوباره ارسال نکند.
    """
    result = await send_rich_message_result(bot, chat_id, markdown_text, **extra)
    raise_for_unsafe_fallback(result, label="sendRichMessage")
    return result.status is DeliveryStatus.SENT


async def edit_rich_message_result(
    bot, chat_id, message_id, markdown_text: str, reply_markup=None, **extra,
) -> DeliveryResult:
    """ویرایش یک پیام موجود؛ بدون retry خودکار و با نتیجه‌ی دقیق."""
    if len(markdown_text.encode("utf-8")) > RICH_MESSAGE_MAX_BYTES:
        logger.info("edit_rich_message: content exceeds %d bytes, skipping", RICH_MESSAGE_MAX_BYTES)
        return DeliveryResult(DeliveryStatus.REJECTED, error_type="ContentTooLarge")

    request = getattr(bot, "do_api_request", None)
    if not callable(request):
        return DeliveryResult(DeliveryStatus.REJECTED, error_type="RichApiUnavailable")

    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "rich_message": {"markdown": markdown_text},
        **extra,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup

    return await call_telegram_once(
        lambda: request("editMessageText", payload),
        label="edit_rich_message",
    )


async def edit_rich_message(
    bot, chat_id, message_id, markdown_text: str, reply_markup=None, **extra,
) -> bool:
    """سازگاری با مصرف‌کنندگان قدیمی؛ fallback فقط روی رد قطعی مجاز است."""
    result = await edit_rich_message_result(
        bot, chat_id, message_id, markdown_text, reply_markup=reply_markup, **extra,
    )
    raise_for_unsafe_fallback(result, label="editMessageText")
    return result.status is DeliveryStatus.SENT
