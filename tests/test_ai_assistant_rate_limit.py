# tests/test_ai_assistant_rate_limit.py
#
# رگرسیون: دستور /ask باید هم ai_usage_repository.check_ai_limit/increment_ai_usage
# را صدا بزند — یعنی محدودیت ۱۰ سوال/روز + کول‌داون ۶۰ثانیه‌ای (که مسیر دکمه
# اعمالش می‌کند) از این مسیر هم قابل‌دورزدن نباشد. این فایل عمداً محدود و
# متمرکز است (تست پوشش جامع برای همه‌ی هندلرهای بی‌تست فعلاً در اولویت
# نیست) — فقط دقیقاً همین رگرسیون را پوشش می‌دهد، نه کل جریان
# ask_command/ai_command.
#
# منطق repository (check_ai_limit/record_attempt/increment_ai_usage) خودش در
# test_ai_usage_repository.py با دیتابیس واقعی تست شده؛ اینجا فقط «سیم‌کشی»
# هندلر به آن منطق را با mock بررسی می‌کنیم.

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.constants import ChatType

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import ai_conversation_repository, ai_usage_repository  # noqa: E402
from bme_bot.handlers import ai_assistant  # noqa: E402
from bme_bot.services import ai_service  # noqa: E402
from bme_bot.utils import draft_stream  # noqa: E402


@pytest.fixture(autouse=True)
def _fast_stream_preview(monkeypatch):
    # این فایل رفتار stream_preview رو تست نمی‌کنه (رجوع به
    # test_ai_assistant_streaming.py) — فقط جلوی کند شدن کاذب تست‌ها به
    # خاطر مکث واقعی ۰.۴ثانیه‌ای هر گام رو می‌گیره.
    monkeypatch.setattr(draft_stream, "_STEP_DELAY_SECONDS", 0)
    monkeypatch.setattr(
        ai_conversation_repository, "get_recent_messages",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        ai_conversation_repository, "save_exchange", AsyncMock(return_value=2),
    )


def _fake_update_and_context(question_text="یک سوال آزمایشی"):
    sent_messages = []

    class FakeBot:
        async def send_message(self, chat_id, text, **kwargs):
            sent_messages.append((chat_id, text))
            # این fixture باید یک آبجکت پیام واقعی‌نما برگرداند (نه None) —
            # ask_user_question (شاخه‌های AIResponseEmpty/AIServiceUnavailable)
            # به processing_message.message_id نیاز دارد؛ بدون آن یک
            # AttributeError پنهان می‌دهد که فقط چون outer except بی‌سروصدا
            # می‌قاپدش دیده نمی‌شود.
            return SimpleNamespace(message_id=1)

        async def delete_message(self, chat_id, message_id):
            pass

        async def do_api_request(self, endpoint, data=None, **kwargs):
            # برای stream_preview (utils/draft_stream.py) — این فایل عمداً
            # پوشش رفتار استریم رو نمی‌ده (رجوع به test_ai_assistant_streaming.py)،
            # فقط لازمه که وجود داشته باشه تا AttributeError کاذب نگیریم.
            return True

    update = SimpleNamespace(
        effective_chat=SimpleNamespace(id=555, type=ChatType.PRIVATE),
        effective_user=SimpleNamespace(id=4242),
    )
    context = SimpleNamespace(bot=FakeBot(), args=question_text.split())
    return update, context, sent_messages


@pytest.mark.asyncio
async def test_ask_command_is_rejected_when_daily_limit_reached(monkeypatch):
    """قلب رگرسیون: /ask دیگر نباید از محدودیت روزانه عبور کند."""
    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-key-for-test")
    update, context, sent_messages = _fake_update_and_context()

    monkeypatch.setattr(
        ai_usage_repository, "reserve_ai_usage",
        AsyncMock(return_value=(False, "شما از تمام 10 درخواست روزانه خود استفاده کرده‌اید.", None)),
    )
    ask_mock = AsyncMock(side_effect=AssertionError("ai_service.ask نباید صدا زده شود"))
    monkeypatch.setattr(ai_service, "ask", ask_mock)

    await ai_assistant.ask_command(update, context)

    ask_mock.assert_not_called()
    assert any("درخواست روزانه" in text for _, text in sent_messages)


@pytest.mark.asyncio
async def test_ask_command_records_attempt_but_not_success_on_ai_failure(monkeypatch):
    """تلاش (برای کول‌داون) باید حتی روی شکست AI ثبت شود، ولی سهمیه‌ی روزانه
    (increment_ai_usage) فقط باید با پاسخ *موفق* کم شود."""
    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-key-for-test")
    update, context, _ = _fake_update_and_context()

    monkeypatch.setattr(ai_usage_repository, "reserve_ai_usage", AsyncMock(return_value=(True, "OK", "reservation-1")))
    reserve_mock = ai_usage_repository.reserve_ai_usage
    complete_mock = AsyncMock()
    release_mock = AsyncMock()
    monkeypatch.setattr(ai_usage_repository, "complete_ai_reservation", complete_mock)
    monkeypatch.setattr(ai_usage_repository, "release_ai_reservation", release_mock)
    monkeypatch.setattr(ai_service, "ask", AsyncMock(side_effect=ai_service.AIResponseEmpty()))

    await ai_assistant.ask_command(update, context)

    reserve_mock.assert_awaited_once_with(4242)
    complete_mock.assert_not_called()
    release_mock.assert_awaited_once_with("reservation-1")


@pytest.mark.asyncio
async def test_ask_command_increments_usage_only_after_successful_response(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-key-for-test")
    update, context, _ = _fake_update_and_context()

    monkeypatch.setattr(ai_usage_repository, "reserve_ai_usage", AsyncMock(return_value=(True, "OK", "reservation-1")))
    complete_mock = AsyncMock()
    release_mock = AsyncMock()
    monkeypatch.setattr(ai_usage_repository, "complete_ai_reservation", complete_mock)
    monkeypatch.setattr(ai_usage_repository, "release_ai_reservation", release_mock)
    monkeypatch.setattr(ai_service, "ask", AsyncMock(return_value=("پاسخ موفق آزمایشی", "gemini/gemini-2.5-flash")))

    await ai_assistant.ask_command(update, context)

    complete_mock.assert_awaited_once_with("reservation-1")
    release_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_ask_command_logs_feature_usage_only_on_success(monkeypatch):
    """آمار پنل ادمین فقط با پاسخ موفق ثبت شود، نه با تلاش ناموفق —
    هم‌راستا با اصل «سهمیه فقط با موفقیت کم شود»."""
    from bme_bot.db import feature_usage_repository

    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(ai_usage_repository, "reserve_ai_usage", AsyncMock(return_value=(True, "OK", "reservation-1")))
    monkeypatch.setattr(ai_usage_repository, "complete_ai_reservation", AsyncMock())
    monkeypatch.setattr(ai_usage_repository, "release_ai_reservation", AsyncMock())
    log_usage_mock = AsyncMock()
    monkeypatch.setattr(feature_usage_repository, "log_usage", log_usage_mock)

    # حالت شکست: نباید ثبت شود
    update, context, _ = _fake_update_and_context()
    monkeypatch.setattr(ai_service, "ask", AsyncMock(side_effect=ai_service.AIResponseEmpty()))
    await ai_assistant.ask_command(update, context)
    ai_usage_repository.release_ai_reservation.assert_awaited_once_with("reservation-1")
    log_usage_mock.assert_not_called()

    # حالت موفق: باید ثبت شود، این‌بار همراه با detail=مدلی که پاسخ داد
    # همراه با detail=مدلی که پاسخ داد
    monkeypatch.setattr(ai_service, "ask", AsyncMock(return_value=("پاسخ موفق", "groq/some-model")))
    await ai_assistant.ask_command(update, context)
    log_usage_mock.assert_awaited_once_with(4242, "ai", detail="groq/some-model")
    ai_usage_repository.complete_ai_reservation.assert_awaited_once_with("reservation-1")


@pytest.mark.asyncio
async def test_ask_command_alerts_admins_when_ai_service_unavailable(monkeypatch):
    """AIServiceUnavailable («کلید API تنظیم نشده») باید هم به کاربر پیام
    بدهد هم ادمین را باخبر کند. مدار این فایل عمداً محدود می‌ماند."""
    from bme_bot.utils import error_reporting

    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(ai_usage_repository, "reserve_ai_usage", AsyncMock(return_value=(True, "OK", "reservation-1")))
    monkeypatch.setattr(ai_usage_repository, "release_ai_reservation", AsyncMock())
    report_issue_mock = AsyncMock()
    monkeypatch.setattr(error_reporting, "report_service_issue", report_issue_mock)
    monkeypatch.setattr(ai_service, "ask", AsyncMock(side_effect=ai_service.AIServiceUnavailable()))

    update, context, _ = _fake_update_and_context()
    await ai_assistant.ask_command(update, context)

    report_issue_mock.assert_awaited_once()
    _, kwargs = report_issue_mock.call_args
    assert kwargs["failure_feature"] == "ai"
    assert kwargs["user_id"] == 4242


@pytest.mark.asyncio
async def test_ask_command_uses_recent_history_and_saves_successful_answer(monkeypatch):
    from bme_bot.db import feature_usage_repository

    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(ai_assistant, "is_admin", lambda _user_id: False)
    monkeypatch.setattr(
        ai_usage_repository, "reserve_ai_usage",
        AsyncMock(return_value=(True, "OK", "reservation-1")),
    )
    monkeypatch.setattr(ai_usage_repository, "complete_ai_reservation", AsyncMock())
    monkeypatch.setattr(feature_usage_repository, "log_usage", AsyncMock())
    monkeypatch.setattr(ai_assistant, "_send_reply_chunks", AsyncMock())

    history = [
        {"role": "user", "content": "موضوع قبلی"},
        {"role": "assistant", "content": "پاسخ قبلی"},
    ]
    get_history = AsyncMock(return_value=history)
    save_exchange = AsyncMock(return_value=2)
    monkeypatch.setattr(ai_conversation_repository, "get_recent_messages", get_history)
    monkeypatch.setattr(ai_conversation_repository, "save_exchange", save_exchange)
    ask_mock = AsyncMock(return_value=("پاسخ تازه", "groq/model"))
    monkeypatch.setattr(ai_service, "ask", ask_mock)

    update, context, _ = _fake_update_and_context()
    await ai_assistant.ask_command(update, context)

    get_history.assert_awaited_once_with(4242, 555)
    assert ask_mock.await_args.kwargs["conversation_history"] == history
    save_exchange.assert_awaited_once_with(4242, 555, "یک سوال آزمایشی", "پاسخ تازه")


@pytest.mark.asyncio
async def test_reset_ai_command_clears_only_current_user_and_chat(monkeypatch):
    clear_mock = AsyncMock(return_value=2)
    monkeypatch.setattr(ai_conversation_repository, "clear_conversation", clear_mock)
    update, context, sent_messages = _fake_update_and_context()

    await ai_assistant.reset_ai_conversation(update, context)

    clear_mock.assert_awaited_once_with(4242, 555)
    assert any("سابقه گفتگوی هوش مصنوعی" in text for _, text in sent_messages)


@pytest.mark.asyncio
async def test_context_storage_failure_does_not_block_ai_answer(monkeypatch):
    from bme_bot.db import feature_usage_repository

    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(config, "AI_STREAMING_ENABLED", False)
    monkeypatch.setattr(ai_assistant, "is_admin", lambda _user_id: False)
    monkeypatch.setattr(
        ai_usage_repository, "reserve_ai_usage",
        AsyncMock(return_value=(True, "OK", "reservation-1")),
    )
    complete_mock = AsyncMock()
    release_mock = AsyncMock()
    monkeypatch.setattr(ai_usage_repository, "complete_ai_reservation", complete_mock)
    monkeypatch.setattr(ai_usage_repository, "release_ai_reservation", release_mock)
    monkeypatch.setattr(feature_usage_repository, "log_usage", AsyncMock())
    monkeypatch.setattr(ai_assistant, "_send_reply_chunks", AsyncMock())

    get_history = AsyncMock(side_effect=RuntimeError("temporary database failure"))
    save_history = AsyncMock(side_effect=RuntimeError("temporary database failure"))
    monkeypatch.setattr(ai_conversation_repository, "get_recent_messages", get_history)
    monkeypatch.setattr(ai_conversation_repository, "save_exchange", save_history)
    ask_mock = AsyncMock(return_value=("پاسخ مستقل", "groq/model"))
    monkeypatch.setattr(ai_service, "ask", ask_mock)

    update, context, sent_messages = _fake_update_and_context()
    await ai_assistant.ask_command(update, context)

    assert ask_mock.await_args.kwargs["conversation_history"] == []
    complete_mock.assert_awaited_once_with("reservation-1")
    release_mock.assert_not_awaited()
    save_history.assert_awaited_once_with(4242, 555, "یک سوال آزمایشی", "پاسخ مستقل")
    assert not any("سرویس در دسترس نیست" in text for _, text in sent_messages)


# --- معافیت کامل ادمین (همون مدار محدود این فایل، فقط برای /ask) ---

@pytest.mark.asyncio
async def test_admin_skips_limit_check_entirely(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-key-for-test")
    # ai_assistant.py با `from ..utils.admin import is_admin` وارد شده - باید
    # همین نام bind‌شده تو خودِ ماژول patch بشه، نه admin_utils.is_admin.
    monkeypatch.setattr(ai_assistant, "is_admin", lambda user_id: True)
    check_mock = AsyncMock(side_effect=AssertionError("ادمین نباید رزرو بگیرد"))
    monkeypatch.setattr(ai_usage_repository, "reserve_ai_usage", check_mock)
    monkeypatch.setattr(ai_service, "ask", AsyncMock(return_value=("پاسخ", "gemini/gemini-2.5-flash")))

    update, context, _ = _fake_update_and_context()
    await ai_assistant.ask_command(update, context)

    check_mock.assert_not_called()


@pytest.mark.asyncio
async def test_admin_does_not_consume_usage_quota(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "fake-key-for-test")
    monkeypatch.setattr(ai_assistant, "is_admin", lambda user_id: True)
    reserve_mock = AsyncMock(side_effect=AssertionError("ادمین نباید سهمیه رزرو کند"))
    complete_mock = AsyncMock()
    monkeypatch.setattr(ai_usage_repository, "reserve_ai_usage", reserve_mock)
    monkeypatch.setattr(ai_usage_repository, "complete_ai_reservation", complete_mock)
    monkeypatch.setattr(ai_service, "ask", AsyncMock(return_value=("پاسخ", "gemini/gemini-2.5-flash")))

    update, context, _ = _fake_update_and_context()
    await ai_assistant.ask_command(update, context)

    reserve_mock.assert_not_called()
    complete_mock.assert_not_called()
