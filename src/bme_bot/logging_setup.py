# src/bme_bot/logging_setup.py
#
# سیستم لاگ‌نویسی متمرکز ربات. جایگزین logging.basicConfig قدیمی که فرمتش
# فاقد %(message)s بود (فقط «زمان - نام‌ماژول - سطح» چاپ می‌شد، بدون خودِ
# متن پیام) و لاگ را فقط به stdout می‌فرستاد (با هر ری‌استارت از بین می‌رفت،
# روی دیسک ذخیره نمی‌شد).
#
# --- تصمیم‌های طراحی ---
# ۱) RotatingFileHandler استاندارد پایتون (بدون وابستگی جدید) به‌جای
#    TimedRotatingFileHandler — سقف دیسک باید حجم‌محور و قطعی باشد؛ چرخش
#    زمان‌محور (روزانه) نمی‌تواند یک روز پرترافیک را از سقف دور نگه دارد.
# ۲) فرمت تک‌خطی فشرده (سطح تک‌حرفی E/W/I، بدون میلی‌ثانیه، بدون سال) تا سقف
#    صرف حجم واقعی خطا شود نه قالب‌بندی. برای *اولین* رخداد هر باگ، traceback
#    کامل و بدون فشرده‌سازی لاگ می‌شود — حذف اطلاعات از ERRORها به قیمت
#    غیرقابل‌دیباگ‌شدن‌شان تمام می‌شود. برای رخدادهای *تکراریِ* یک باگ که قبلاً
#    دیده شده (اثرانگشت یکسان — رجوع به utils/error_fingerprint.py)،
#    error_reporting.report_error فقط یک خط فشرده‌ی «DEDUP repeat #N» می‌نویسد،
#    نه traceback کامل را دوباره — چون آن traceback همین الان هم به‌طور کامل و
#    پایدار در جدول error_log (db/error_log_repository.py، مستقل از سقف حجم
#    همین فایل) موجود است؛ نوشتن دوباره‌اش فقط حجم مصرف می‌کند بدون اطلاعات
#    جدید. یعنی این‌جا هم دیگه یه تناقضِ «فشرده‌سازی=غیرقابل‌دیباگ‌شدن» نیست:
#    فشرده‌سازی روی *تکرار* است، نه روی *محتوای یکتا*.
# ۳) خاموش‌کردن httpx/httpcore/telegram/LiteLLM در سطح INFO: طبق مستندات
#    رسمی python-telegram-bot، از httpx>=0.24.1 هر درخواست HTTP (یعنی هر
#    polling call) در سطح INFO لاگ می‌شود. بدون این خط، بیشتر سقف دیسک صرف
#    نویز HTTP می‌شد، نه لاگ واقعی خودِ ربات.
# ۴) سقف ۵MB (قبلاً ۱۰MB — کاهش داده شد چون فضای دیسک واقعی سرور تنگ‌تر از
#    فرض قبلی بود، و حالا که تکرار خطاها دیگه فایل رو پر نمی‌کنه، ۵MB برای
#    محتوای *یکتا* به‌مراتب کافیه) با _TruncatingRotatingFileHandler، نه
#    RotatingFileHandler استاندارد با backupCount=0. این یک گیر واقعی و مستند
#    پایتونه: وقتی backupCount==0، خودِ doRollover() هیچ rename/rotate‌ای
#    انجام نمی‌دهد (شرط `if self.backupCount > 0` کل بدنه را رد می‌کند) و فقط
#    استریم را می‌بندد و دوباره در همان حالت append باز می‌کند - یعنی فایل
#    هرگز واقعاً truncate نمی‌شود و بی‌نهایت رشد می‌کند. ساب‌کلاس زیر doRollover
#    را override می‌کند تا واقعاً فایل را خالی کند - سقف قطعی ۵MB، بدون
#    تاریخچه‌ی فایل‌های backup (که خودشون هم دیسک اضافه مصرف می‌کردن؛ تاریخچه‌ی
#    واقعاً مهم — هر باگِ یکتا — همین الان در error_log پایدار می‌مونه، جدا از
#    این فایل و جدا از این سقف).
# ۵) TelegramAdminErrorHandler (در utils/telegram_error_handler.py) به root
#    logger اضافه می‌شود تا هر ERROR+، از هرجای کد، مستقیم به ادمین اصلی برسد.

import logging
import os
from logging.handlers import RotatingFileHandler

from . import config
from .utils.telegram_error_handler import TelegramAdminErrorHandler
from .utils.log_context import CorrelationIdFilter

_LOG_FORMAT = "%(asctime)s|%(levelname).1s|%(correlation_id)s|%(name)s|%(message)s"
_DATE_FORMAT = "%m-%d %H:%M:%S"

_MAX_BYTES_PER_FILE = 5 * 1024 * 1024  # سقف قطعی ۵MB - بدون تاریخچه

# کتابخانه‌های ثالثی که در سطح INFO بیش‌ازحد پرحرف‌اند.
_NOISY_LOGGER_NAMES = ("httpx", "httpcore", "telegram", "LiteLLM")
_MANAGED_HANDLER_ATTRIBUTE = "_bme_bot_logging_managed"


class _TruncatingRotatingFileHandler(RotatingFileHandler):
    """مثل RotatingFileHandler استاندارد، ولی doRollover واقعاً فایل را
    خالی می‌کند (نه rename به .1/.2/...) — چون backupCount=0 در پیاده‌سازی
    استاندارد پایتون اصلاً rollover واقعی انجام نمی‌دهد (بالا توضیح داده شد).
    نتیجه: همیشه دقیقاً یک فایل، هرگز بیشتر از maxBytes، بدون تاریخچه."""

    def doRollover(self):
        if self.stream:
            self.stream.close()
            self.stream = None
        open(self.baseFilename, "w", encoding=self.encoding or "utf-8").close()
        if not self.delay:
            self.stream = self._open()


def configure_logging() -> None:
    """جایگزین logging.basicConfig قدیمی. باید یک‌بار، در ابتدای main()، پیش
    از هر فراخوانی logging.getLogger(__name__) واقعی دیگر صدا زده شود
    (خودِ getLogger مشکلی ندارد، فقط handler ها تا این تابع صدا زده نشوند
    ثبت نمی‌شوند)."""
    log_dir = os.path.abspath(config.LOG_DIR)
    if os.path.islink(log_dir):
        raise ValueError("log directory must not be a symlink")
    os.makedirs(log_dir, mode=0o700, exist_ok=True)
    os.chmod(log_dir, 0o700)

    log_path = os.path.join(log_dir, "bot.log")
    if os.path.islink(log_path):
        raise ValueError("log file must not be a symlink")
    descriptor = os.open(log_path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    os.close(descriptor)
    os.chmod(log_path, 0o600)

    formatter = logging.Formatter(fmt=_LOG_FORMAT, datefmt=_DATE_FORMAT)

    root_logger = logging.getLogger()
    # main() may be invoked more than once in tests or embedded deployments.
    # Replace only handlers owned by this module to prevent duplicate output
    # and duplicate Telegram alerts while preserving unrelated application handlers.
    for existing_handler in tuple(root_logger.handlers):
        if getattr(existing_handler, _MANAGED_HANDLER_ATTRIBUTE, False):
            root_logger.removeHandler(existing_handler)
            existing_handler.close()

    file_handler = _TruncatingRotatingFileHandler(
        filename=log_path,
        maxBytes=_MAX_BYTES_PER_FILE,
        backupCount=0,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    telegram_handler = TelegramAdminErrorHandler()
    telegram_handler.setFormatter(formatter)

    for handler in (file_handler, console_handler, telegram_handler):
        handler.addFilter(CorrelationIdFilter())
        setattr(handler, _MANAGED_HANDLER_ATTRIBUTE, True)
        root_logger.addHandler(handler)

    root_logger.setLevel(logging.INFO)

    for noisy_logger_name in _NOISY_LOGGER_NAMES:
        logging.getLogger(noisy_logger_name).setLevel(logging.WARNING)

