# src/bme_bot/handlers/ai_assistant.py
# مسیرهای /ask، /ai و دکمه پرسش از هوش مصنوعی.

from __future__ import annotations

import asyncio
import json
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatType, ParseMode
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from .. import config
from ..db import ai_usage_repository, feature_usage_repository
from ..services import ai_service
from ..utils import error_reporting, messages, rich_message, text_chunking
from ..utils.admin import is_admin
from ..utils.draft_stream import stream_preview
from ..utils.typing_indicator import send_typing
from ..utils.operation_lifecycle import cleanup_cancelled_operation
from ..utils.operation_manager import dispatch_user_operation

logger = logging.getLogger(__name__)

_PROMPT_FOR_QUESTION_MESSAGE = (
    "لطفاً سوال خود را از هوش مصنوعی بپرسید:\n"
    "برای لغو، /cancel را بفرستید."
)

_PROMPTS: dict | None = None


def _load_prompts() -> dict:
    global _PROMPTS
    if _PROMPTS is None:
        with open(f"{config.DATA_DIR}/ai_prompts.json", encoding="utf-8") as f:
            _PROMPTS = json.load(f)
    return _PROMPTS


def _public_system_prompt() -> str:
    return _load_prompts()["public"]


def _admin_system_prompt() -> str:
    return _load_prompts()["admin"]


async def send_error_to_admins(
    context: ContextTypes.DEFAULT_TYPE,
    error: Exception,
    command_name: str = "N/A",
    user_id: int | None = None,
):
    await error_reporting.report_error(
        context, error,
        context_label=f"/{command_name}",
        failure_feature="ai",
        user_id=user_id,
    )


async def _require_ai_key_configured(
    context: ContextTypes.DEFAULT_TYPE, chat_id, *, context_label: str,
    user_id: int | None = None, route_key: str = "general",
) -> bool:
    if not await ai_service.is_route_configured(route_key):
        try:
            await context.bot.send_message(chat_id=chat_id, text=messages.AI_UNAVAILABLE)
        except Exception as e:
            logger.debug("soft unavailable notice failed: %s", e)
        await error_reporting.report_service_issue(
            context, "هیچ AI provider پیکربندی‌شده‌ای کلید API قابل‌استفاده ندارد.",
            context_label=context_label, failure_feature="ai", user_id=user_id,
        )
        return False
    return True


async def _report_unexpected_error(
    context: ContextTypes.DEFAULT_TYPE,
    error: Exception,
    *,
    command_name: str,
    chat_id,
    user_id: int,
):
    await send_error_to_admins(context, error, command_name=command_name, user_id=user_id)
    try:
        await context.bot.send_message(chat_id=chat_id, text=messages.GENERIC_UNAVAILABLE)
    except Exception as e:
        logger.debug("soft unexpected notice failed: %s", e)


async def _safe_delete(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int) -> None:
    try:
        await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass


async def _send_reply_chunks(
    send_fn, full_text: str, *, bot, chat_id, reply_to_message_id: int | None = None,
):
    """هر چانک را اول با sendRichMessage (جدول/تیتر/لیست بومی، بدون نیاز
    به escape دستی MarkdownV2 — رجوع به utils/rich_message.py) امتحان
    می‌کند؛ روی هر مانعی (محتوای بیش از سقف ۳۲۷۶۸ بایتی، یا هر خطای
    واقعی API) rich_message.send_rich_message بی‌صدا False برمی‌گرداند و
    این تابع دقیقاً به همون مسیر قدیمی و همیشه-کارکرده (MarkdownV2 با
    fallback متن ساده روی BadRequest) برمی‌گرده — یعنی این تغییر عمداً
    فقط یه لایه‌ی *اضافه* روی رفتار قبلیه، نه جایگزینش؛ رفتار قبلی حتی
    یک خط هم عوض نشده، فقط قبلش یه تلاش اول اضافه شده.

    reply_to_message_id فقط برای مسیر /ai (پاسخ به یک پیام مشخص) لازمه —
    وقتی مقدار داره، به‌شکل reply_parameters به sendRichMessage پاس داده
    می‌شه تا رفتار reply-threading کنونی (original_message.reply_text)
    حتی روی مسیر جدید هم حفظ بشه."""
    extra = {"reply_parameters": {"message_id": reply_to_message_id}} if reply_to_message_id else {}
    for chunk in text_chunking.split_into_chunks(full_text):
        if await rich_message.send_rich_message(bot, chat_id, chunk, **extra):
            continue
        try:
            await send_fn(chunk, ParseMode.MARKDOWN_V2)
        except BadRequest as e:
            if "Can't parse entities" in str(e):
                logger.warning("markdown parse failed — plain text fallback")
                await send_fn(chunk, None)
            else:
                raise


async def ask_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update or not update.effective_chat:
        logger.error("ask_command: invalid update")
        return

    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    user_question = " ".join(context.args).strip() if context.args else ""

    if not user_question:
        await context.bot.send_message(
            chat_id=chat_id,
            text="لطفاً سوال خود را پس از دستور /ask بنویسید یا از دکمه هوش مصنوعی استفاده کنید.",
        )
        return

    await dispatch_user_operation(
        context,
        update,
        "ai",
        ask_user_question(
            context, chat_id, user_question, user_id,
            is_private_chat=update.effective_chat.type == ChatType.PRIVATE,
        ),
    )


async def ask_user_question(
    context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_question: str, user_id: int,
    is_private_chat: bool = False,
) -> bool:
    """True = تلاش انجام شد (موفق یا ناموفق با پیام نهایی). False = رد شد قبل از تلاش.
    is_private_chat: برای پیش‌نمایش تدریجی draft لازم است (sendRichMessageDraft
    فقط در چت خصوصی کار می‌کند) — رجوع به utils/draft_stream.py."""
    if not await _require_ai_key_configured(context, chat_id, context_label="/ask", user_id=user_id):
        return False

    reservation_id = None
    if not is_admin(user_id):
        can_ask, limit_message, reservation_id = await ai_usage_repository.reserve_ai_usage(user_id)
        if not can_ask:
            await context.bot.send_message(chat_id=chat_id, text=f"⚠️ {limit_message}")
            return False

    processing_message = None
    provider_started = False
    try:
        processing_message = await context.bot.send_message(
            chat_id=chat_id, text="⏳ در حال پردازش سوال شما...",
        )
        await send_typing(context.bot, chat_id)
        system_prompt = _public_system_prompt()

        try:
            provider_started = True
            full_text, model_used = await ai_service.ask(
                user_question, system_prompt, usage_label="ask", route_key="general",
            )
        except ai_service.AIResponseEmpty as e:
            if reservation_id:
                await ai_usage_repository.release_ai_reservation(reservation_id)
            await _safe_delete(context, chat_id, processing_message.message_id)
            processing_message = None
            msg = (
                "متاسفانه به دلیل محدودیت‌های ایمنی، امکان پاسخ به این سوال وجود ندارد."
                if e.blocked else
                "پاسخی دریافت نشد. لطفاً سوال خود را به شکل دیگری مطرح کنید."
            )
            await context.bot.send_message(chat_id=chat_id, text=msg)
            return True
        except ai_service.AIResponseIncomplete:
            if reservation_id:
                await ai_usage_repository.complete_ai_reservation(reservation_id)
            await _safe_delete(context, chat_id, processing_message.message_id)
            processing_message = None
            await context.bot.send_message(chat_id=chat_id, text="پاسخ به سقف خروجی مجاز رسید و کامل نیست؛ آن را نمایش ندادم. لطفاً سؤال را دقیق‌تر یا محدودتر بفرستید.")
            return True
        except ai_service.AIServiceUnavailable as e:
            if reservation_id:
                await ai_usage_repository.release_ai_reservation(reservation_id)
            await _safe_delete(context, chat_id, processing_message.message_id)
            processing_message = None
            await context.bot.send_message(chat_id=chat_id, text=messages.AI_UNAVAILABLE)
            await error_reporting.report_service_issue(
                context, str(e), context_label="/ask", failure_feature="ai", user_id=user_id,
            )
            return True

        if reservation_id:
            await ai_usage_repository.complete_ai_reservation(reservation_id)
        await feature_usage_repository.log_usage(user_id, "ai", detail=model_used)
        await _safe_delete(context, chat_id, processing_message.message_id)
        processing_message = None

        # پیش‌نمایش تدریجی (Bot API 9.5+، فقط چت خصوصی) — کاملاً افزوده،
        # روی هر مانع (چت گروهی، فلگ config، هر خطای واقعی API) بی‌سروصدا
        # False برمی‌گردونه و همون مسیر همیشگی زیر بدون تغییر اجرا می‌شه؛
        # پیام نهاییِ persist‌شده مستقل از نتیجه‌ی پیش‌نمایش همیشه ارسال
        # می‌شه.
        await stream_preview(context.bot, chat_id, full_text, is_private_chat)

        async def send_fn(chunk, parse_mode):
            await context.bot.send_message(chat_id=chat_id, text=chunk, parse_mode=parse_mode)

        await _send_reply_chunks(send_fn, full_text, bot=context.bot, chat_id=chat_id)
        return True

    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="ai",
            processing_message=processing_message,
            reservation_id=reservation_id,
            provider_started=provider_started,
            release_reservation=ai_usage_repository.release_ai_reservation,
            complete_reservation=ai_usage_repository.complete_ai_reservation,
        )
        raise
    except Exception as e:
        if reservation_id:
            await ai_usage_repository.release_ai_reservation(reservation_id)
        await _report_unexpected_error(
            context, e, command_name="ask", chat_id=chat_id, user_id=user_id,
        )
        return True


async def ai_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user is None or not is_admin(user.id):
        return
    await dispatch_user_operation(
        context,
        update,
        "ai_admin",
        _run_ai_command(update, context),
    )


async def _run_ai_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    admin_id = update.message.from_user.id
    if not is_admin(admin_id):
        return

    if not update.message.reply_to_message or not update.message.reply_to_message.text:
        await context.bot.send_message(
            chat_id=admin_id,
            text="لطفاً این دستور را در پاسخ به یک پیام متنی استفاده کنید.",
        )
        return

    user_question = update.message.reply_to_message.text
    original_message = update.message.reply_to_message

    if not await _require_ai_key_configured(context, admin_id, context_label="/ai", user_id=admin_id):
        return

    processing_message = None
    provider_started = False
    try:
        processing_message = await context.bot.send_message(
            chat_id=admin_id, text="⏳ در حال پردازش...",
        )
        await send_typing(context.bot, admin_id)
        system_prompt = _admin_system_prompt()
        try:
            provider_started = True
            full_text, _model_used = await ai_service.ask(
                user_question, system_prompt, usage_label="admin", route_key="general",
            )
        except ai_service.AIResponseEmpty:
            await _safe_delete(context, admin_id, processing_message.message_id)
            processing_message = None
            await context.bot.send_message(
                chat_id=admin_id,
                text="پاسخی دریافت نشد (احتمالاً فیلتر ایمنی).",
            )
            return
        except ai_service.AIResponseIncomplete:
            await _safe_delete(context, admin_id, processing_message.message_id)
            processing_message = None
            await context.bot.send_message(chat_id=admin_id, text="پاسخ مدل به سقف خروجی رسید و کامل نیست؛ نمایش داده نشد. سقف خروجی یا طول سؤال را بازبینی کنید.")
            return
        except ai_service.AIServiceUnavailable as e:
            await _safe_delete(context, admin_id, processing_message.message_id)
            await context.bot.send_message(chat_id=admin_id, text=messages.AI_UNAVAILABLE)
            await error_reporting.report_service_issue(
                context, str(e), context_label="/ai", failure_feature="ai", user_id=admin_id,
            )
            return

        await _safe_delete(context, admin_id, processing_message.message_id)
        processing_message = None

        async def send_fn(chunk, parse_mode):
            await original_message.reply_text(text=chunk, parse_mode=parse_mode)

        await _send_reply_chunks(
            send_fn, full_text,
            bot=context.bot, chat_id=admin_id, reply_to_message_id=original_message.message_id,
        )

    except asyncio.CancelledError:
        await cleanup_cancelled_operation(
            feature="ai_admin",
            processing_message=processing_message,
            reservation_id=None,
            provider_started=provider_started,
        )
        raise
    except Exception as e:
        await _report_unexpected_error(
            context, e, command_name="ai", chat_id=admin_id, user_id=admin_id,
        )


async def handle_ai_ask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id

    if is_admin(user_id):
        context.user_data["awaiting_ai_question"] = True
        await update.message.reply_text(_PROMPT_FOR_QUESTION_MESSAGE)
        return

    can_ask, message = await ai_usage_repository.check_ai_limit(user_id)
    if can_ask:
        context.user_data["awaiting_ai_question"] = True
        await update.message.reply_text(_PROMPT_FOR_QUESTION_MESSAGE)
    else:
        await update.message.reply_text(f"⚠️ {message}")


async def handle_ai_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    question_text = update.message.text
    context.user_data["ai_question_text"] = question_text
    context.user_data["awaiting_ai_question"] = False

    keyboard = [[
        InlineKeyboardButton("✅ تایید و ارسال", callback_data="ai_confirm_send"),
        InlineKeyboardButton("✏️ ویرایش", callback_data="ai_edit_question"),
    ]]
    await update.message.reply_text(
        text=f'❓سوال شما:\n\n "{question_text}"\n\nآیا تایید می‌کنید؟',
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def handle_ai_callback(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str):
    query = update.callback_query
    user_id = query.from_user.id
    chat_id = update.effective_chat.id

    if data == "ai_confirm_send":
        question = context.user_data.pop("ai_question_text", None)
        if not question:
            try:
                await query.answer()
            except Exception:
                pass
            await query.edit_message_text(
                "این پرسش لغو شده یا منقضی شده است. لطفاً دوباره از منو شروع کنید."
            )
            return

        try:
            await query.answer("در حال ارسال سوال...")
        except Exception:
            pass

        processed = await dispatch_user_operation(
            context,
            update,
            "ai",
            ask_user_question(
                context, chat_id, question, user_id,
                is_private_chat=update.effective_chat.type == ChatType.PRIVATE,
            ),
        )

        try:
            if processed:
                await query.edit_message_text(
                    "✅ سوال شما برای پردازش ارسال شد. لطفاً منتظر پاسخ بمانید...",
                )
            else:
                await query.delete_message()
        except Exception as e:
            logger.debug("ai_confirm_send cleanup: %s", e)

    elif data == "ai_edit_question":
        if not context.user_data.get("ai_question_text"):
            try:
                await query.answer()
            except Exception:
                pass
            await query.edit_message_text(
                "این پرسش لغو شده یا منقضی شده است. لطفاً دوباره از منو شروع کنید."
            )
            return
        try:
            await query.answer()
        except Exception:
            pass
        try:
            await query.edit_message_text("لطفا سوال جدید خود را بنویسید:")
        except Exception:
            pass

        if is_admin(user_id):
            context.user_data["awaiting_ai_question"] = True
            await context.bot.send_message(
                chat_id=chat_id, text=_PROMPT_FOR_QUESTION_MESSAGE,
            )
            return

        can_ask, message = await ai_usage_repository.check_ai_limit(user_id)
        if can_ask:
            context.user_data["awaiting_ai_question"] = True
            await context.bot.send_message(
                chat_id=chat_id, text=_PROMPT_FOR_QUESTION_MESSAGE,
            )
        else:
            await context.bot.send_message(chat_id=chat_id, text=f"⚠️ {message}")
    else:
        await query.answer("این انتخاب معتبر نیست یا منقضی شده است.", show_alert=True)
