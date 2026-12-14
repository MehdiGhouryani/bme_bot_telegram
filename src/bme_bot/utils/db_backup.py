# src/bme_bot/utils/db_backup.py
#
# بکاپ خودکار هفتگی users.db.
#
# چرا SQLite backup API و نه کپی ساده‌ی فایل؟ users.db در حالت WAL است
# (db/_connection_factory.py): بخشی از داده‌های تازه ممکن است فقط در فایل
# -wal باشد و کپی خام .db در حین کار بات، نسخه‌ی ناقص/ناسازگار می‌دهد.
# sqlite3.Connection.backup یک snapshot سازگار می‌گیرد، حتی وقتی بات
# هم‌زمان می‌نویسد.
#
# جریان: backup API → فایل موقت → integrity_check → gzip → جابه‌جایی اتمی به
# users-YYYYmmdd-HHMMSS.db.gz → حذف نسخه‌های قدیمی‌تر از BACKUP_KEEP.
# کار سنگین (sync) داخل asyncio.to_thread اجرا می‌شود تا event loop بلاک نشود.
#
# ارسال به ادمین‌ها best-effort است: شکست یک ادمین بقیه را متوقف نمی‌کند و
# هیچ خطایی از job بیرون نمی‌زند (فقط لاگ + اطلاع به ادمین‌ها). فایل شامل
# شناسه‌ی کاربران است، پس *فقط* به چت خصوصی ادمین‌ها می‌رود، نه گروه.
#
# بازگردانی عمداً دستی است: بات را خاموش کن، فایل را gunzip کن و جای users.db
# بگذار (و -wal/-shm قدیمی را پاک کن).

import asyncio
import datetime
import glob
import gzip
import hashlib
import logging
import os
import shutil
import sqlite3
from pathlib import Path

from telegram.ext import ContextTypes

from .. import config
from . import admin as admin_utils
from .equipment_media import inspect_equipment_media

logger = logging.getLogger(__name__)

_BACKUP_PREFIX = "users-"
_BACKUP_SUFFIX = ".db.gz"
# سقف رسمی آپلود فایل توسط بات ۵۰MB است؛ کمی حاشیه‌ی امن.
_MAX_TELEGRAM_FILE_BYTES = 49 * 1024 * 1024


def _prepare_private_backup_directory(path: str) -> str:
    """Create/repair a backup directory with owner-only access on POSIX hosts."""
    absolute_path = os.path.abspath(path)
    if os.path.islink(absolute_path):
        raise ValueError("backup directory must not be a symlink")
    os.makedirs(absolute_path, mode=0o700, exist_ok=True)
    if not os.path.isdir(absolute_path):
        raise NotADirectoryError(absolute_path)
    # Existing directories are common on long-lived servers; tighten their
    # permissions too instead of relying only on the creation-time umask.
    os.chmod(absolute_path, 0o700)
    return absolute_path


def _create_private_file(path: str) -> None:
    """Create a new owner-readable/writable file without a permissive umask window."""
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)


def create_backup(
    src_path: str,
    dest_dir: str,
    keep: int,
    now: datetime.datetime | None = None,
    prefix: str = _BACKUP_PREFIX,
) -> str:
    """(sync) snapshot می‌گیرد، SQLite را بررسی و gzip را round-trip verify می‌کند.

    فایل نهایی فقط بعد از موفقیت integrity_check و تطبیق SHA-256 محتوای
    decompressشده با snapshot اصلی منتشر می‌شود؛ روی خطا فایل موقت پاک می‌شود.
    """
    if not os.path.isfile(src_path):
        raise FileNotFoundError(f"دیتابیس برای بکاپ پیدا نشد: {src_path}")

    now = now or datetime.datetime.now()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    dest_dir = _prepare_private_backup_directory(dest_dir)

    if not prefix or os.path.basename(prefix) != prefix:
        raise ValueError("backup prefix must be a non-empty filename prefix")

    tmp_db = os.path.join(dest_dir, f".{prefix}{stamp}.tmp.db")
    final_path = os.path.join(dest_dir, f"{prefix}{stamp}{_BACKUP_SUFFIX}")
    tmp_gz = final_path + ".tmp"

    try:
        # The uncompressed snapshot contains the same private rows as users.db.
        # Pre-create it with 0600 before SQLite opens it; relying on umask would
        # briefly expose a 0644 file on typical VPS configurations.
        _create_private_file(tmp_db)
        src = sqlite3.connect(src_path, timeout=30)
        try:
            dst = sqlite3.connect(tmp_db)
            try:
                src.backup(dst)
                result = dst.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise RuntimeError(f"integrity_check بکاپ ناموفق بود: {result}")
            finally:
                dst.close()
        finally:
            src.close()

        expected_digest = _sha256_file(tmp_db)
        _create_private_file(tmp_gz)
        with open(tmp_db, "rb") as f_in, gzip.open(tmp_gz, "wb", compresslevel=6) as f_out:
            shutil.copyfileobj(f_in, f_out)

        actual_digest = verify_backup_archive(tmp_gz)
        if actual_digest != expected_digest:
            raise RuntimeError("backup gzip round-trip verification failed: snapshot hash mismatch")
        os.replace(tmp_gz, final_path)
    finally:
        for leftover in (tmp_db, tmp_gz):
            try:
                os.remove(leftover)
            except FileNotFoundError:
                pass

    _rotate(dest_dir, keep, prefix=prefix)
    return final_path


def _rotate(dest_dir: str, keep: int, prefix: str = _BACKUP_PREFIX) -> None:
    """Rotate only backups matching this database prefix; timestamp names sort chronologically."""
    files = sorted(glob.glob(os.path.join(dest_dir, f"{prefix}*{_BACKUP_SUFFIX}")), reverse=True)
    for old in files[max(1, keep):]:
        try:
            os.remove(old)
        except OSError as e:
            logger.warning("could not remove old backup %s: %s", old, e)


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_backup_archive(path: str) -> str:
    """Read the entire gzip stream (including CRC/footer) and return its payload SHA-256.

    create_backup compares this digest with the already integrity-checked
    SQLite snapshot before publishing the archive. This is a streaming check:
    it does not allocate the uncompressed database in memory or on disk.
    """
    digest = hashlib.sha256()
    with gzip.open(path, "rb") as archive:
        for chunk in iter(lambda: archive.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _format_size(num_bytes: int) -> str:
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


async def run_weekly_backup(context: ContextTypes.DEFAULT_TYPE) -> None:
    """callback مربوط به job هفتگی (app._post_init). فقط context.bot لازم دارد."""
    if not config.BACKUP_ENABLED:
        return

    try:
        path = await asyncio.to_thread(
            create_backup, config.USERS_DB_PATH, config.BACKUP_DIR, config.BACKUP_KEEP,
        )
    except Exception as e:
        logger.exception("weekly users.db backup failed")
        await admin_utils.notify_admins(
            context, f"⚠️ بکاپ هفتگی users.db ناموفق بود: {type(e).__name__}",
        )
        return

    size = os.path.getsize(path)
    if size > _MAX_TELEGRAM_FILE_BYTES:
        logger.warning("backup %s is %d bytes, too large for Telegram upload", path, size)
        await admin_utils.notify_admins(
            context,
            f"⚠️ بکاپ هفتگی users.db ساخته شد ({_format_size(size)}) ولی برای ارسال در "
            f"تلگرام بزرگ است. فقط روی سرور نگه داشته شد: {os.path.basename(path)}",
        )
        return

    admin_ids = admin_utils.get_all_admin_ids()
    if not admin_ids:
        logger.warning("backup created but no admin to send it to: %s", path)
        return

    data = await asyncio.to_thread(Path(path).read_bytes)
    caption = (
        "🗄 بکاپ هفتگی users.db\n"
        f"📅 {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"📦 {_format_size(size)}"
    )
    for admin_id in admin_ids:
        try:
            await context.bot.send_document(
                chat_id=admin_id, document=data, filename=os.path.basename(path), caption=caption,
            )
        except Exception as e:
            logger.error("failed to send backup to admin %s: %s", admin_id, e)



async def run_weekly_equipment_backup(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Create a local-only weekly backup of medical_device.db; never upload its contents."""
    if not config.EQUIPMENT_BACKUP_ENABLED:
        return

    try:
        path = await asyncio.to_thread(
            create_backup,
            config.EQUIPMENT_DB_PATH,
            config.EQUIPMENT_BACKUP_DIR,
            config.EQUIPMENT_BACKUP_KEEP,
            prefix="medical_device-",
        )
    except Exception as exc:
        logger.exception("weekly medical_device.db backup failed")
        try:
            await admin_utils.notify_admins(
                context,
                f"⚠️ بکاپ محلی medical_device.db ناموفق بود: {type(exc).__name__}",
            )
        except Exception:
            logger.exception("failed to notify admins about equipment database backup failure")
        return

    archive_bytes = os.path.getsize(path)

    media_report = None
    try:
        media_report = await asyncio.to_thread(
            inspect_equipment_media, config.EQUIPMENT_DB_PATH, top_n=0,
        )
    except Exception as stats_error:
        # Backup success must not be turned into a failure by an optional
        # inventory query (e.g. during a controlled schema transition).
        logger.warning(
            "equipment media inventory unavailable after backup error_type=%s",
            type(stats_error).__name__,
        )

    media = media_report["media"] if media_report else {}
    database = media_report["database"] if media_report else {}
    source_file_bytes = int(database.get("file_bytes", os.path.getsize(config.EQUIPMENT_DB_PATH)))
    source_logical_bytes = int(database.get("logical_bytes", source_file_bytes))
    compression_ratio = (archive_bytes / source_logical_bytes) if source_logical_bytes else 0.0
    logger.info(
        "weekly medical_device.db backup created locally: %s "
        "database_file_bytes=%d database_wal_bytes=%s database_total_on_disk_bytes=%s "
        "database_logical_bytes=%d archive_bytes=%d archive_to_logical_ratio=%.3f "
        "photo_blob_count=%s photo_blob_bytes=%s legacy_photo_refs=%s "
        "freelist_bytes=%s",
        os.path.basename(path),
        source_file_bytes,
        database.get("wal_bytes"),
        database.get("total_on_disk_bytes"),
        source_logical_bytes,
        archive_bytes,
        compression_ratio,
        media.get("blob_count"),
        media.get("blob_bytes"),
        media.get("legacy_reference_count"),
        database.get("freelist_bytes"),
    )

    warnings_to_send = []
    if media_report:
        photo_bytes = int(media.get("blob_bytes", 0))
        freelist_bytes = int(database.get("freelist_bytes", 0))
        if config.EQUIPMENT_MEDIA_WARN_BYTES and photo_bytes >= config.EQUIPMENT_MEDIA_WARN_BYTES:
            warnings_to_send.append(
                f"حجم عکس‌های تجهیزات: {_format_size(photo_bytes)} "
                f"(آستانه {_format_size(config.EQUIPMENT_MEDIA_WARN_BYTES)})"
            )
        if (
            config.EQUIPMENT_DB_FREELIST_WARN_BYTES
            and freelist_bytes >= config.EQUIPMENT_DB_FREELIST_WARN_BYTES
        ):
            warnings_to_send.append(
                f"فضای آزاد داخلی SQLite: {_format_size(freelist_bytes)} "
                f"(آستانه {_format_size(config.EQUIPMENT_DB_FREELIST_WARN_BYTES)})"
            )
    if config.EQUIPMENT_BACKUP_WARN_BYTES and archive_bytes >= config.EQUIPMENT_BACKUP_WARN_BYTES:
        warnings_to_send.append(
            f"حجم بکاپ فشرده: {_format_size(archive_bytes)} "
            f"(آستانه {_format_size(config.EQUIPMENT_BACKUP_WARN_BYTES)})"
        )

    if warnings_to_send:
        notice = (
            "⚠️ پایش رسانه و بکاپ تجهیزات از آستانه عبور کرد. "
            "بکاپ محلی ساخته شده و تغییری در دیتابیس زنده انجام نشده است.\n\n"
            + "\n".join(f"• {item}" for item in warnings_to_send)
            + f"\nنسبت حجم بکاپ به اندازهٔ منطقی دیتابیس: {compression_ratio:.1%}"
        )
        try:
            await admin_utils.notify_admins(context, notice)
        except Exception as notify_error:
            logger.warning(
                "equipment backup threshold notification failed error_type=%s",
                type(notify_error).__name__,
            )



async def run_monthly_equipment_backup(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Create a private local monthly snapshot of medical_device.db."""
    if not config.EQUIPMENT_MONTHLY_BACKUP_ENABLED:
        return

    try:
        path = await asyncio.to_thread(
            create_backup,
            config.EQUIPMENT_DB_PATH,
            config.EQUIPMENT_BACKUP_DIR,
            config.EQUIPMENT_MONTHLY_BACKUP_KEEP,
            prefix="medical_device-monthly-",
        )
    except Exception as exc:
        logger.exception("monthly medical_device.db backup failed")
        try:
            await admin_utils.notify_admins(
                context,
                f"⚠️ بکاپ ماهانه medical_device.db ناموفق بود: {type(exc).__name__}",
            )
        except Exception:
            logger.exception("failed to notify admins about monthly equipment backup failure")
        return

    logger.info(
        "monthly medical_device.db backup created locally filename=%s size_bytes=%d",
        os.path.basename(path),
        os.path.getsize(path),
    )
