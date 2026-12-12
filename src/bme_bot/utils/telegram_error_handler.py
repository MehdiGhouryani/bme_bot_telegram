# src/bme_bot/utils/telegram_error_handler.py
#
# logging.Handler که هر رکورد سطح ERROR+ را — از هرجای کد، مستقل از این‌که
# آن نقطه صراحتاً error_reporting.report_error را صدا زده یا نه — مستقیم به
# ادمین اصلی می‌فرستد. این یک شبکه‌ی ایمنی سراسری است، مکمل
# error_reporting.py (نه جایگزینش).
#
# چرا از error_reporting.py مجزاست: آن ماژول مخصوص شکست‌های شناخته‌شده‌ی
# فیچرهاست (context_label، failure_feature، پیام کاربرپسند به کاربر) —
# این ماژول برعکس، برای چیزهایی است که هیچ نقطه‌ای صراحتاً پیش‌بینی‌شان
# نکرده (یک exception ناگهانی جایی که کسی report_error را صدا نزده).
#
# نکات فنی حیاتی:
# ۱) logging.Handler.emit() سینک است ولی ارسال تلگرام async است؛ کار به
#    Application.create_task سپرده می‌شود تا PTB آن را در توقف منظم منتظر بماند.
# ۲) رکوردهای خودِ error_reporting.py و همین ماژول عمداً نادیده گرفته
#    می‌شوند - وگرنه هر خطایی که از مسیر report_error می‌رود، به ادمین
#    دوبار می‌رسید (یک‌بار از notify_admins خودِ آن ماژول، یک‌بار از اینجا).
# ۳) هرگز از logger.* داخل خودِ این هندلر استفاده نمی‌شود - ریسک حلقه‌ی
#    بی‌نهایت اگر ارسال تلگرام خودش خطا بدهد.

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict, deque

from .. import config

_ALERT_THROTTLE_SECONDS = 600  # هم‌راستا با error_reporting._should_send_alert
_MAX_MESSAGE_LENGTH = 3500  # حاشیه‌ی امن زیر سقف ۴۰۹۶ کاراکتر تلگرام
_ALERT_CACHE_MAX_ENTRIES = 512
_NETWORK_RETRY_THRESHOLD = 3
_NETWORK_RETRY_WINDOW_SECONDS = 300
_NETWORK_EXCEPTION_NAMES = {
    "NetworkError", "TimedOut", "ConnectTimeout", "ReadTimeout",
    "WriteTimeout", "PoolTimeout", "ConnectError", "ReadError",
    "WriteError", "RemoteProtocolError", "ProtocolError",
}
_UPDATER_LOGGER_NAMES = {"telegram.ext.Updater", "telegram.ext._updater"}
_EXCLUDED_LOGGER_NAMES = ("bme_bot.utils.error_reporting", __name__)


def is_transient_network_error(error: BaseException | None) -> bool:
    """Return whether an exception chain contains a retryable network failure."""
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if type(error).__name__ in _NETWORK_EXCEPTION_NAMES:
            return True
        error = error.__cause__ or error.__context__
    return False


def _is_transient_updater_network_retry(record: logging.LogRecord) -> bool:
    """Identify PTB's retry-loop network errors without hiding other updater failures."""
    if record.name not in _UPDATER_LOGGER_NAMES:
        return False
    message = record.getMessage()
    if "Error while getting Updates" not in message:
        return False

    exc_info = record.exc_info
    error = exc_info[1] if exc_info and len(exc_info) > 1 else None
    if is_transient_network_error(error):
        return True

    # PTB 21.4 logs retry-loop TelegramError instances with logger.error(),
    # not logger.exception(), so the LogRecord commonly has no exc_info.
    return any(name in message for name in _NETWORK_EXCEPTION_NAMES)

_application = None  # با set_application() در app.main() پس از build تنظیم می‌شود


def set_application(application) -> None:
    """Application فعال PTB را برای مدیریت چرخهٔ عمر اعلان‌های async ثبت می‌کند."""
    global _application
    _application = application


class TelegramAdminErrorHandler(logging.Handler):
    def __init__(self, level: int = logging.ERROR):
        super().__init__(level=level)
        self._last_sent_at: OrderedDict[str, float] = OrderedDict()
        self._network_retry_events: deque[float] = deque(maxlen=256)

    def _should_send(self, key: str) -> bool:
        """Throttle repeated alerts with bounded memory for unique error keys."""
        now = time.monotonic()
        expired = [
            cached_key
            for cached_key, sent_at in self._last_sent_at.items()
            if now - sent_at >= _ALERT_THROTTLE_SECONDS
        ]
        for cached_key in expired:
            self._last_sent_at.pop(cached_key, None)

        last = self._last_sent_at.get(key)
        if last is not None and (now - last) < _ALERT_THROTTLE_SECONDS:
            self._last_sent_at.move_to_end(key)
            return False

        self._last_sent_at[key] = now
        self._last_sent_at.move_to_end(key)
        while len(self._last_sent_at) > _ALERT_CACHE_MAX_ENTRIES:
            self._last_sent_at.popitem(last=False)
        return True

    def _should_alert_network_retry(self) -> bool:
        """Aggregate transient polling failures before alerting the admin."""
        now = time.monotonic()
        while (
            self._network_retry_events
            and now - self._network_retry_events[0] >= _NETWORK_RETRY_WINDOW_SECONDS
        ):
            self._network_retry_events.popleft()
        self._network_retry_events.append(now)
        if len(self._network_retry_events) < _NETWORK_RETRY_THRESHOLD:
            return False
        return self._should_send("telegram.ext.Updater|network-retry")

    def emit(self, record: logging.LogRecord) -> None:
        if record.name in _EXCLUDED_LOGGER_NAMES:
            return
        application = _application
        if application is None or not config.MAIN_ADMIN_CHAT_ID or not application.running:
            return

        network_retry = _is_transient_updater_network_retry(record)
        if network_retry:
            if not self._should_alert_network_retry():
                return
        else:
            key = f"{record.name}|{record.getMessage()[:80]}"
            if not self._should_send(key):
                return

        try:
            formatted = self.format(record)
        except Exception:
            formatted = record.getMessage()

        if network_retry:
            text = (
                "⚠️ اختلال تکرارشونده در ارتباط دریافت پیام‌های تلگرام\n\n"
                "در ۵ دقیقهٔ اخیر دست‌کم ۳ خطای شبکه رخ داده است. کتابخانهٔ تلگرام "
                "تلاش خودکار برای اتصال مجدد را ادامه می‌دهد؛ اگر اختلال پایدار ماند، "
                "اتصال شبکه و DNS سرور را بررسی کنید.\n\n"
                f"{formatted[:_MAX_MESSAGE_LENGTH - 500]}"
            )
        else:
            text = f"🚨 خطای خودکار در {record.name}\n\n{formatted[:_MAX_MESSAGE_LENGTH]}"

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # لوپی در حال اجرا نیست؛ ارسال async ممکن نیست.

        # Unlike a detached asyncio.create_task, PTB tracks this task while the
        # application is running and awaits it during Application.stop().
        coroutine = self._send(application.bot, text)
        try:
            application.create_task(
                coroutine,
                name=f"telegram-admin-error-alert:{record.name}",
            )
        except Exception:
            coroutine.close()  # Logging must never fail because alert scheduling failed.
    async def _send(self, bot, text: str) -> None:
        try:
            await bot.send_message(chat_id=config.MAIN_ADMIN_CHAT_ID, text=text)
        except Exception:
            pass  # عمداً logger.* صدا زده نمی‌شود - همان ریسک حلقه بالا
