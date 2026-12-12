# tests/test_telegram_error_handler.py
#
# تست TelegramAdminErrorHandler: نادیده‌گرفتن لاگرهای exclude شده، throttle
# پیام‌های تکراری، زمان‌بندی ارسال async از دل emit سینک، و این‌که شکست
# خودِ ارسال هرگز به بیرون نشت نمی‌کند (محافظت در برابر حلقه).

import asyncio
import logging
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.utils import telegram_error_handler  # noqa: E402


def _make_record(name="some.module", msg="something broke", level=logging.ERROR, exc_info=None):
    return logging.LogRecord(
        name=name, level=level, pathname=__file__, lineno=1,
        msg=msg, args=(), exc_info=exc_info,
    )


async def _drain_pending_tasks():
    """emit() یک asyncio.Task زمان‌بندی می‌کند که خودش هم await دیگری
    (ارسال fake_bot.send_message) دارد. یک sleep(0) فقط یک چرخه از لوپ رو
    عبور می‌ده که ممکنه برای تسک‌های دو-مرحله‌ای کافی نباشه؛ این تابع همه‌ی
    تسک‌های در حال انتظار رو صریحاً منتظر می‌مونه تا کامل تموم بشن - جلوی
    هر ریسک «Event loop is closed» در پایان تست رو می‌گیره."""
    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


class _FakeApplication:
    def __init__(self, bot):
        self.bot = bot
        self.running = True
        self.tasks = []

    def create_task(self, coroutine, *, name=None):
        task = asyncio.create_task(coroutine, name=name)
        self.tasks.append(task)
        return task


@pytest.fixture(autouse=True)
def _reset_handler_state(monkeypatch):
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", "999")
    fake_bot = AsyncMock()
    fake_application = _FakeApplication(fake_bot)
    fake_bot.application = fake_application
    telegram_error_handler.set_application(fake_application)
    yield fake_bot
    telegram_error_handler.set_application(None)



def test_transient_network_error_detects_nested_httpx_read_error():
    import httpx

    wrapper = RuntimeError("telegram polling failed")
    wrapper.__cause__ = httpx.ReadError("connection reset")
    assert telegram_error_handler.is_transient_network_error(wrapper) is True


def test_updater_record_with_exception_chain_is_classified_as_network_retry():
    import httpx

    wrapper = RuntimeError("telegram polling failed")
    wrapper.__cause__ = httpx.ReadError("connection reset")
    record = _make_record(
        name="telegram.ext.Updater",
        msg="Error while getting Updates",
        exc_info=(RuntimeError, wrapper, None),
    )

    assert telegram_error_handler._is_transient_updater_network_retry(record) is True


@pytest.mark.asyncio
async def test_excluded_logger_names_are_never_forwarded(_reset_handler_state):
    fake_bot = _reset_handler_state
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))

    handler.emit(_make_record(name="bme_bot.utils.error_reporting"))
    handler.emit(_make_record(name=telegram_error_handler.__name__))
    await _drain_pending_tasks()

    fake_bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_alert_is_not_scheduled_before_application_starts(_reset_handler_state):
    fake_bot = _reset_handler_state
    fake_bot.application.running = False
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))

    handler.emit(_make_record(msg="startup error"))
    await _drain_pending_tasks()

    assert fake_bot.application.tasks == []
    fake_bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_error_from_normal_module_is_forwarded(_reset_handler_state):
    fake_bot = _reset_handler_state
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))

    handler.emit(_make_record(name="bme_bot.services.some_service", msg="یه خطای واقعی"))
    await _drain_pending_tasks()

    fake_bot.send_message.assert_awaited_once()
    assert len(fake_bot.application.tasks) == 1
    assert fake_bot.application.tasks[0].get_name() == (
        "telegram-admin-error-alert:bme_bot.services.some_service"
    )
    _, kwargs = fake_bot.send_message.call_args
    assert kwargs["chat_id"] == "999"
    assert "یه خطای واقعی" in kwargs["text"]
    assert "bme_bot.services.some_service" in kwargs["text"]


@pytest.mark.asyncio
async def test_throttle_blocks_duplicate_within_window(_reset_handler_state):
    fake_bot = _reset_handler_state
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))

    handler.emit(_make_record(msg="خطای تکراری"))
    handler.emit(_make_record(msg="خطای تکراری"))
    handler.emit(_make_record(msg="خطای تکراری"))
    await _drain_pending_tasks()

    fake_bot.send_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_updater_network_retries_are_aggregated_before_alerting(_reset_handler_state):
    fake_bot = _reset_handler_state
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    # PTB 21.4 emits this retry-loop log without exc_info.
    record = _make_record(
        name="telegram.ext._updater",
        msg="Error while getting Updates: httpx.ReadError",
    )

    handler.emit(record)
    handler.emit(record)
    await _drain_pending_tasks()
    fake_bot.send_message.assert_not_called()

    handler.emit(record)
    await _drain_pending_tasks()
    fake_bot.send_message.assert_awaited_once()
    alert = fake_bot.send_message.call_args.kwargs["text"]
    assert "اختلال تکرارشونده" in alert
    assert "تلاش خودکار" in alert

    handler.emit(record)
    await _drain_pending_tasks()
    fake_bot.send_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_non_network_updater_error_is_forwarded_immediately(_reset_handler_state):
    fake_bot = _reset_handler_state
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    error = ValueError("invalid updater configuration")
    handler.emit(_make_record(
        name="telegram.ext.Updater",
        msg="Error while getting Updates: invalid updater configuration",
        exc_info=(ValueError, error, None),
    ))
    await _drain_pending_tasks()

    fake_bot.send_message.assert_awaited_once()
    assert "خطای خودکار" in fake_bot.send_message.call_args.kwargs["text"]


@pytest.mark.asyncio
async def test_different_messages_are_not_throttled_together(_reset_handler_state):
    fake_bot = _reset_handler_state
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))

    handler.emit(_make_record(msg="خطای اول"))
    handler.emit(_make_record(msg="خطای کاملاً متفاوت دوم"))
    await _drain_pending_tasks()

    assert fake_bot.send_message.await_count == 2


@pytest.mark.asyncio
async def test_no_bot_set_does_not_crash():
    telegram_error_handler.set_application(None)
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))

    handler.emit(_make_record())  # نباید استثنا بندازه
    await _drain_pending_tasks()


@pytest.mark.asyncio
async def test_no_main_admin_configured_does_not_crash(monkeypatch, _reset_handler_state):
    fake_bot = _reset_handler_state
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", None)
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))

    handler.emit(_make_record())
    await _drain_pending_tasks()

    fake_bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_send_failure_is_swallowed_silently(_reset_handler_state):
    fake_bot = _reset_handler_state
    fake_bot.send_message.side_effect = RuntimeError("Telegram API down")
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))

    handler.emit(_make_record())
    await _drain_pending_tasks()  # نباید استثنای ناگرفته بندازه بیرون


@pytest.mark.asyncio
async def test_long_message_is_truncated(_reset_handler_state):
    fake_bot = _reset_handler_state
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))

    handler.emit(_make_record(msg="خ" * 10000))
    await _drain_pending_tasks()

    _, kwargs = fake_bot.send_message.call_args
    assert len(kwargs["text"]) < 4096


def test_emit_without_running_loop_does_not_raise(_reset_handler_state):
    """اگه هیچ event loop در حال اجرا نباشه (مثلاً یه logger.error خیلی
    زودهنگام قبل از شروع بات)، emit نباید کرش کنه، فقط بی‌صدا رد بشه."""
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    handler.emit(_make_record())  # sync، بدون asyncio.run/pytest.mark.asyncio



def test_error_alert_throttle_cache_is_bounded(_reset_handler_state):
    handler = telegram_error_handler.TelegramAdminErrorHandler()

    for index in range(telegram_error_handler._ALERT_CACHE_MAX_ENTRIES + 25):
        assert handler._should_send(f"unique-error-{index}") is True

    assert len(handler._last_sent_at) == telegram_error_handler._ALERT_CACHE_MAX_ENTRIES
    assert "unique-error-0" not in handler._last_sent_at
    assert f"unique-error-{telegram_error_handler._ALERT_CACHE_MAX_ENTRIES + 24}" in handler._last_sent_at


def test_expired_error_alert_keys_are_pruned(_reset_handler_state, monkeypatch):
    handler = telegram_error_handler.TelegramAdminErrorHandler()
    handler._last_sent_at["expired"] = 1.0
    handler._last_sent_at["fresh"] = 999.0
    monkeypatch.setattr(telegram_error_handler.time, "monotonic", lambda: 1000.0)

    assert handler._should_send("new-error") is True

    assert "expired" not in handler._last_sent_at
    assert "fresh" in handler._last_sent_at
    assert "new-error" in handler._last_sent_at
