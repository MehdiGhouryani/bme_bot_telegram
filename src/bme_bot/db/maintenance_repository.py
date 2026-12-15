# src/bme_bot/db/maintenance_repository.py
#
# CRUD جدول‌های بخش «تعمیرات و نگهداری» (فاز M1/M2).
# در medical_device.db (نه users.db) چون این محتوا مال دانشنامه‌ی تجهیزاته، نه
# کاربر/مصرف — عیناً همان قانون جداسازی دو دیتابیسی که equipment_repository.py
# هم رعایت می‌کند؛ به همین دلیل از equipment_connection.py (نه app_connection.py)
# استفاده می‌شود.
#
# --- تصمیم کلیدی: ذخیره‌ی file_id تلگرام، نه بایت خام ---
# برخلاف ستون photo موجود در جدول information (که بایت خام JPEG را مستقیم در
# BLOB نگه می‌دارد — قابل قبول برای ۷۲ عکس ثابتِ import اولیه)، اینجا چون
# ادمین قرار است مدام و به‌مرور چندین عکس/ویدیو از *داخل تلگرام* بفرستد،
# طبق مستندات رسمی تلگرام (core.telegram.org/bots/api#sending-files):
# «اگر فایل قبلاً روی سرورهای تلگرام ذخیره شده، نیازی به آپلود دوباره نیست؛
# کافی‌ست file_id را پاس بدهید — برای فایل‌های ارسال‌شده به این روش هیچ
# محدودیتی وجود ندارد.» پس فقط همین رشته‌ی کوتاه ذخیره می‌شود، نه خودِ فایل —
# هم دیتابیس سبک می‌ماند (به‌خصوص برای ویدیو)، هم با فلسفه‌ی «رایگان» پروژه
# هم‌خوان است (خودِ تلگرام میزبان فایل می‌ماند).
#
# --- مدیریت آیتم تکی ---
# آیتم‌ها شناسهٔ پایدار دارند؛ ویرایش متن/کپشن و حذف تکی در تراکنش
# BEGIN IMMEDIATE و با revision مشترک زیربخش انجام می‌شوند. clear_item همچنان
# برای پاک‌سازی یک‌جای زیربخش باقی می‌ماند.
#
# --- display_order ---
# چون تنها راه حذف، پاک‌کردن کامل زیربخش است (نه حذف تک آیتم)، بعد از پاک‌کردن
# کامل order از صفر شروع می‌شود. در افزودن‌های هم‌زمان، BEGIN IMMEDIATE و
# MAX(display_order)+1 شماره‌ی یکتا و ترتیب پایدار را تضمین می‌کنند.

from __future__ import annotations

import base64
import re
import secrets

from ..utils.text_chunking import utf16_len
from . import equipment_connection, equipment_operation_ledger
from .. import maintenance_catalog, equipment_tree

def _validate_section(device_name: str, item_key: str) -> None:
    if not isinstance(device_name, str) or not device_name.strip():
        raise ValueError("device_name must be a non-empty string")
    if not equipment_tree.is_device(device_name):
        raise ValueError(f"unknown maintenance device: {device_name!r}")
    if not isinstance(item_key, str) or not (
        item_key in maintenance_catalog.ITEM_KEYS
        or re.fullmatch(r"c[A-Za-z0-9_-]{20}", item_key)
    ):
        raise ValueError(f"unknown maintenance item_key: {item_key!r}")

def _validate_item_id(item_id: int) -> None:
    if not isinstance(item_id, int) or isinstance(item_id, bool) or item_id < 1:
        raise ValueError("item_id must be a positive integer")

def _validate_section_label(label: str) -> str:
    if not isinstance(label, str):
        raise ValueError("section label must be text")
    normalized = " ".join(label.split()).strip()
    if not normalized or len(normalized) > 64 or utf16_len(normalized) > 64:
        raise ValueError("section label must contain 1 to 64 UTF-16 units")
    if any(ord(char) < 32 or ord(char) == 127 for char in normalized):
        raise ValueError("section label contains unsupported control characters")
    return normalized

async def _ensure_sections_table(conn) -> None:
    await conn.execute("""CREATE TABLE IF NOT EXISTS device_maintenance_sections
                      (device_name TEXT NOT NULL,
                       item_key TEXT NOT NULL,
                       label TEXT NOT NULL,
                       display_order INTEGER NOT NULL DEFAULT 0,
                       is_custom INTEGER NOT NULL DEFAULT 0 CHECK (is_custom IN (0, 1)),
                       version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
                       created_at TEXT NOT NULL DEFAULT (datetime('now')),
                       PRIMARY KEY (device_name, item_key))""")
    await conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_maintenance_sections_label "
        "ON device_maintenance_sections(device_name, lower(label))"
    )

async def _ensure_device_sections(conn, device_name: str) -> None:
    """Idempotently migrate the four legacy sections for one device."""
    await _ensure_sections_table(conn)
    catalog_sections = maintenance_catalog.MAINTENANCE_ITEMS
    if not catalog_sections:
        return
    placeholders = ", ".join("(?, ?, ?, ?, 0, 1)" for _ in catalog_sections)
    parameters = tuple(
        value
        for order, (item_key, label) in enumerate(catalog_sections)
        for value in (device_name, item_key, label, order)
    )
    await conn.execute(
        "INSERT OR IGNORE INTO device_maintenance_sections "
        "(device_name, item_key, label, display_order, is_custom, version) "
        f"VALUES {placeholders}",
        parameters,
    )

async def _assert_section_exists(conn, device_name: str, item_key: str) -> None:
    _validate_section(device_name, item_key)
    await _ensure_device_sections(conn, device_name)
    async with conn.execute(
        "SELECT 1 FROM device_maintenance_sections WHERE device_name = ? AND item_key = ?",
        (device_name, item_key),
    ) as cursor:
        if await cursor.fetchone() is None:
            raise ValueError(f"unknown maintenance section for device: {device_name}:{item_key}")

def _validate_new_item(
    device_name: str, item_key: str, content_type: str,
    text_content: str | None, file_id: str | None,
) -> None:
    _validate_section(device_name, item_key)
    if content_type == "text":
        if not isinstance(text_content, str) or not text_content.strip():
            raise ValueError("text items require non-empty text_content")
        if utf16_len(text_content) > 4096:
            raise ValueError("text items must not exceed Telegram's 4096 UTF-16-unit limit")
        if file_id is not None:
            raise ValueError("text items must not have a file_id")
        return
    if not isinstance(content_type, str) or content_type not in {"photo", "video"}:
        raise ValueError(f"unsupported maintenance content_type: {content_type!r}")
    if not isinstance(file_id, str) or not file_id.strip() or len(file_id) > 4096:
        raise ValueError("media items require a valid, non-empty Telegram file_id")
    if text_content is not None and not isinstance(text_content, str):
        raise ValueError("media caption must be a string or None")
    if text_content is not None and utf16_len(text_content) > 1024:
        raise ValueError("media captions must not exceed Telegram's 1024 UTF-16-unit limit")

async def _ensure_item_revisions_table(conn) -> None:
    """Create per-section content revisions for optimistic concurrency checks."""
    await conn.execute("""CREATE TABLE IF NOT EXISTS device_maintenance_revisions
                      (device_name TEXT NOT NULL,
                       item_key TEXT NOT NULL,
                       revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
                       PRIMARY KEY (device_name, item_key))""")

async def get_sections(device_name: str) -> list[dict]:
    """Return device-specific sections in their stable display order."""
    if not equipment_tree.is_device(device_name):
        raise ValueError(f"unknown maintenance device: {device_name!r}")
    async with equipment_connection.get_connection() as conn:
        await _ensure_device_sections(conn, device_name)
        async with conn.execute(
            "SELECT s.item_key, s.label, s.display_order, s.is_custom, s.version, "
            "COUNT(i.id) AS item_count "
            "FROM device_maintenance_sections AS s "
            "LEFT JOIN device_maintenance_items AS i "
            "ON i.device_name = s.device_name AND i.item_key = s.item_key "
            "WHERE s.device_name = ? "
            "GROUP BY s.device_name, s.item_key "
            "ORDER BY s.display_order, s.item_key",
            (device_name,),
        ) as cursor:
            rows = await cursor.fetchall()
        await conn.commit()
    return [
        {
            "item_key": row[0], "label": row[1], "display_order": int(row[2]),
            "is_custom": bool(row[3]), "version": int(row[4]), "item_count": int(row[5]),
        }
        for row in rows
    ]

async def get_section(device_name: str, item_key: str) -> dict | None:
    # Callback data is user-controlled. Treat unknown/malformed lookup keys as
    # an absent section; mutation methods still raise on invalid input.
    try:
        _validate_section(device_name, item_key)
    except ValueError:
        return None
    async with equipment_connection.get_connection() as conn:
        await _ensure_device_sections(conn, device_name)
        async with conn.execute(
            "SELECT s.item_key, s.label, s.display_order, s.is_custom, s.version, COUNT(i.id) "
            "FROM device_maintenance_sections AS s "
            "LEFT JOIN device_maintenance_items AS i "
            "ON i.device_name = s.device_name AND i.item_key = s.item_key "
            "WHERE s.device_name = ? AND s.item_key = ? "
            "GROUP BY s.device_name, s.item_key",
            (device_name, item_key),
        ) as cursor:
            row = await cursor.fetchone()
        await conn.commit()
    if row is None:
        return None
    return {
        "item_key": row[0], "label": row[1], "display_order": int(row[2]),
        "is_custom": bool(row[3]), "version": int(row[4]), "item_count": int(row[5]),
    }

async def create_section(
    device_name: str, label: str, *,
    operation_id: str, admin_id: int,
) -> str | None:
    """Create a custom section with an opaque stable key and durable audit entry."""
    if not equipment_tree.is_device(device_name):
        raise ValueError(f"unknown maintenance device: {device_name!r}")
    label = _validate_section_label(label)
    if not isinstance(operation_id, str) or not operation_id.strip():
        raise ValueError("operation_id is required")
    if not isinstance(admin_id, int) or isinstance(admin_id, bool):
        raise ValueError("admin_id is required")
    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_device_sections(conn, device_name)
            is_new = await equipment_operation_ledger.register_operation(
                conn,
                operation_id=operation_id,
                operation_type="create_maintenance_section",
                target=device_name,
                payload={"device": device_name, "label": label},
                admin_id=admin_id,
                audit_action="create_maintenance_section",
                audit_target=f"{device_name}:{label}",
            )
            if not is_new:
                await conn.commit()
                return None
            async with conn.execute(
                "SELECT 1 FROM device_maintenance_sections "
                "WHERE device_name = ? AND lower(label) = lower(?)",
                (device_name, label),
            ) as cursor:
                if await cursor.fetchone():
                    raise ValueError("a section with this label already exists")
            async with conn.execute(
                "SELECT COALESCE(MAX(display_order), -1) + 1 "
                "FROM device_maintenance_sections WHERE device_name = ?",
                (device_name,),
            ) as cursor:
                row = await cursor.fetchone()
            # 120 random bits encoded in 20 URL-safe characters keep section
            # keys compact enough for Telegram's 64-byte callback_data limit.
            item_key = "c" + base64.urlsafe_b64encode(secrets.token_bytes(15)).decode("ascii").rstrip("=")
            await conn.execute(
                "INSERT INTO device_maintenance_sections "
                "(device_name, item_key, label, display_order, is_custom, version) "
                "VALUES (?, ?, ?, ?, 1, 1)",
                (device_name, item_key, label, int(row[0] if row else 0)),
            )
            await conn.commit()
            return item_key
        except Exception:
            await conn.rollback()
            raise

async def rename_section(
    device_name: str, item_key: str, label: str, *,
    expected_version: int, operation_id: str, admin_id: int,
) -> bool:
    _validate_section(device_name, item_key)
    label = _validate_section_label(label)
    if not isinstance(expected_version, int) or isinstance(expected_version, bool) or expected_version < 1:
        raise ValueError("expected_version must be a positive integer")
    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _assert_section_exists(conn, device_name, item_key)
            is_new = await equipment_operation_ledger.register_operation(
                conn,
                operation_id=operation_id,
                operation_type="rename_maintenance_section",
                target=f"{device_name}:{item_key}",
                payload={
                    "device": device_name, "item_key": item_key,
                    "label": label, "expected_version": expected_version,
                },
                admin_id=admin_id,
                audit_action="rename_maintenance_section",
                audit_target=f"{device_name}:{item_key}:{label}",
            )
            if not is_new:
                await conn.commit()
                return False
            async with conn.execute(
                "SELECT version FROM device_maintenance_sections "
                "WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None or int(row[0]) != expected_version:
                await conn.rollback()
                return False
            async with conn.execute(
                "SELECT 1 FROM device_maintenance_sections "
                "WHERE device_name = ? AND lower(label) = lower(?) AND item_key <> ?",
                (device_name, label, item_key),
            ) as cursor:
                if await cursor.fetchone():
                    raise ValueError("a section with this label already exists")
            await conn.execute(
                "UPDATE device_maintenance_sections SET label = ?, version = version + 1 "
                "WHERE device_name = ? AND item_key = ? AND version = ?",
                (label, device_name, item_key, expected_version),
            )
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise

async def delete_section(
    device_name: str, item_key: str, *,
    expected_version: int, operation_id: str, admin_id: int,
) -> bool:
    """Delete only empty custom sections; built-ins and non-empty sections are protected."""
    _validate_section(device_name, item_key)
    if (
        not isinstance(expected_version, int)
        or isinstance(expected_version, bool)
        or expected_version < 1
    ):
        raise ValueError("expected_version must be a positive integer")
    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _assert_section_exists(conn, device_name, item_key)
            is_new = await equipment_operation_ledger.register_operation(
                conn,
                operation_id=operation_id,
                operation_type="delete_maintenance_section",
                target=f"{device_name}:{item_key}",
                payload={
                    "device": device_name, "item_key": item_key,
                    "expected_version": expected_version,
                },
                admin_id=admin_id,
                audit_action="delete_maintenance_section",
                audit_target=f"{device_name}:{item_key}",
            )
            if not is_new:
                await conn.commit()
                return False
            async with conn.execute(
                "SELECT is_custom, version FROM device_maintenance_sections "
                "WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            ) as cursor:
                section = await cursor.fetchone()
            if not section or not bool(section[0]) or int(section[1]) != expected_version:
                await conn.rollback()
                return False
            async with conn.execute(
                "SELECT COUNT(*) FROM device_maintenance_items "
                "WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            ) as cursor:
                item_count = int((await cursor.fetchone())[0])
            if item_count:
                await conn.rollback()
                raise ValueError("a section containing items cannot be deleted")
            await conn.execute(
                "DELETE FROM device_maintenance_sections WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            )
            # A section can be deleted before any item mutation has ever
            # created the lazy revision table.
            await _ensure_item_revisions_table(conn)
            await conn.execute(
                "DELETE FROM device_maintenance_revisions WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            )
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise

async def _get_item_revision(conn, device_name: str, item_key: str) -> int:
    async with conn.execute(
        "SELECT revision FROM device_maintenance_revisions "
        "WHERE device_name = ? AND item_key = ?",
        (device_name, item_key),
    ) as cursor:
        row = await cursor.fetchone()
    return int(row[0]) if row else 0

async def _bump_item_revision(conn, device_name: str, item_key: str) -> None:
    await conn.execute(
        "INSERT INTO device_maintenance_revisions (device_name, item_key, revision) "
        "VALUES (?, ?, 1) ON CONFLICT(device_name, item_key) DO UPDATE SET "
        "revision = device_maintenance_revisions.revision + 1",
        (device_name, item_key),
    )

async def setup_tables() -> None:
    """جدول‌های device_maintenance_status و device_maintenance_items را در
    صورت نبود می‌سازد (هم‌الگو با app_connection.setup_users_database؛ از
    app._post_init فراخوانی می‌شود)."""
    async with equipment_connection.get_connection() as conn:
        await conn.execute('''CREATE TABLE IF NOT EXISTS device_maintenance_status
                          (device_name TEXT PRIMARY KEY,
                           enabled INTEGER NOT NULL DEFAULT 0,
                           version INTEGER NOT NULL DEFAULT 0)''')
        await _ensure_status_version_column(conn)
        await conn.execute('''CREATE TABLE IF NOT EXISTS device_maintenance_items
                          (id INTEGER PRIMARY KEY AUTOINCREMENT,
                           device_name TEXT NOT NULL,
                           item_key TEXT NOT NULL,
                           content_type TEXT NOT NULL,
                           text_content TEXT,
                           file_id TEXT,
                           display_order INTEGER NOT NULL DEFAULT 0,
                           created_at TEXT NOT NULL DEFAULT (datetime('now')))''')
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_maintenance_items_lookup "
            "ON device_maintenance_items(device_name, item_key)"
        )
        await _ensure_item_revisions_table(conn)
        await _ensure_sections_table(conn)
        await equipment_operation_ledger.ensure_operation_ledger(conn)
        await conn.commit()

async def _ensure_status_version_column(conn) -> None:
    async with conn.execute("PRAGMA table_info(device_maintenance_status)") as cursor:
        columns = {row[1] for row in await cursor.fetchall()}
    if "version" not in columns:
        await conn.execute(
            "ALTER TABLE device_maintenance_status "
            "ADD COLUMN version INTEGER NOT NULL DEFAULT 0"
        )

async def get_enabled_state(device_name: str) -> tuple[bool, int]:
    """Return (enabled, version); version invalidates stale admin menus."""
    async with equipment_connection.get_connection() as conn:
        await _ensure_status_version_column(conn)
        async with conn.execute(
            "SELECT enabled, version FROM device_maintenance_status WHERE device_name = ?",
            (device_name,),
        ) as cursor:
            row = await cursor.fetchone()
        await conn.commit()
        return (bool(row[0]), int(row[1])) if row else (False, 0)

async def is_enabled(device_name: str) -> bool:
    enabled, _version = await get_enabled_state(device_name)
    return enabled

async def set_enabled(
    device_name: str, enabled: bool, *,
    operation_id: str | None = None, admin_id: int | None = None,
    expected_version: int | None = None,
) -> bool:
    if not isinstance(device_name, str) or not equipment_tree.is_device(device_name):
        raise ValueError(f"unknown maintenance device: {device_name!r}")
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    if expected_version is not None and (
        not isinstance(expected_version, int)
        or isinstance(expected_version, bool)
        or expected_version < 0
    ):
        raise ValueError("expected_version must be a non-negative integer")
    if operation_id is not None and (
        not isinstance(operation_id, str) or not operation_id.strip()
    ):
        raise ValueError("operation_id must be a non-empty string")
    if operation_id is not None and (
        not isinstance(admin_id, int) or isinstance(admin_id, bool)
    ):
        raise ValueError("admin_id must be an integer when operation_id is provided")

    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_status_version_column(conn)
            if operation_id is not None:
                if admin_id is None:
                    raise ValueError("admin_id is required when operation_id is provided")
                is_new_operation = await equipment_operation_ledger.register_operation(
                    conn,
                    operation_id=operation_id,
                    operation_type="set_maintenance_enabled",
                    target=device_name,
                    payload={
                        "device": device_name,
                        "enabled": bool(enabled),
                        "expected_version": expected_version,
                    },
                    admin_id=admin_id,
                    audit_action="set_maintenance_enabled",
                    audit_target=f"{device_name}:{'on' if enabled else 'off'}",
                )
                if not is_new_operation:
                    await conn.commit()
                    return False

            async with conn.execute(
                "SELECT enabled, version FROM device_maintenance_status WHERE device_name = ?",
                (device_name,),
            ) as cursor:
                row = await cursor.fetchone()
            current_version = int(row[1]) if row else 0

            # Check the durable operation ID first: an exact replay must be
            # acknowledged even though the successful first write bumped version.
            if expected_version is not None and current_version != expected_version:
                if operation_id is not None:
                    await conn.rollback()
                else:
                    await conn.commit()
                return False

            await conn.execute(
                "INSERT INTO device_maintenance_status (device_name, enabled, version) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(device_name) DO UPDATE SET "
                "enabled = excluded.enabled, version = excluded.version",
                (device_name, int(enabled), current_version + 1),
            )
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise

async def get_item_counts(device_name: str) -> dict:
    """تعداد آیتم هر زیربخش برای یک دستگاه، فقط با یک کوئری (نه ۴ کوئری
    جدا). کلیدهایی که هیچ آیتمی ندارند اصلاً در دیکشنری برگشتی نیستند —
    فراخواننده باید برای آن‌ها ۰ فرض کند (get(item_key, 0))."""
    async with equipment_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT item_key, COUNT(*) FROM device_maintenance_items "
            "WHERE device_name = ? GROUP BY item_key",
            (device_name,),
        ) as cursor:
            rows = await cursor.fetchall()
            return {item_key: count for item_key, count in rows}

async def get_populated_item_keys(device_name: str) -> list:
    """Return populated, device-specific sections in administrator-defined order."""
    sections = await get_sections(device_name)
    return [section["item_key"] for section in sections if section["item_count"] > 0]

async def has_any_content(device_name: str) -> bool:
    async with equipment_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT 1 FROM device_maintenance_items WHERE device_name = ? LIMIT 1",
            (device_name,),
        ) as cursor:
            return (await cursor.fetchone()) is not None

async def get_items(device_name: str, item_key: str) -> list:
    """آیتم‌های یک زیربخش به ترتیب نمایش. هر آیتم: (content_type,
    text_content, file_id)."""
    async with equipment_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT content_type, text_content, file_id FROM device_maintenance_items "
            "WHERE device_name = ? AND item_key = ? ORDER BY display_order, id",
            (device_name, item_key),
        ) as cursor:
            return await cursor.fetchall()

async def get_items_with_ids(device_name: str, item_key: str) -> list[tuple]:
    """Return admin-facing item rows with stable IDs and the section revision.

    Shape: (id, content_type, text_content, file_id, display_order, revision).
    """
    async with equipment_connection.get_connection() as conn:
        await _ensure_item_revisions_table(conn)
        async with conn.execute(
            "SELECT i.id, i.content_type, i.text_content, i.file_id, i.display_order, "
            "COALESCE(r.revision, 0) "
            "FROM device_maintenance_items AS i "
            "LEFT JOIN device_maintenance_revisions AS r "
            "ON r.device_name = i.device_name AND r.item_key = i.item_key "
            "WHERE i.device_name = ? AND i.item_key = ? "
            "ORDER BY i.display_order, i.id",
            (device_name, item_key),
        ) as cursor:
            rows = await cursor.fetchall()
        await conn.commit()
        return rows

async def get_item_snapshot(item_id: int) -> tuple | None:
    """Return one item plus its owning section's revision in one SQL snapshot.

    Shape: (device_name, item_key, content_type, text_content, file_id,
    display_order, revision).
    """
    async with equipment_connection.get_connection() as conn:
        await _ensure_item_revisions_table(conn)
        async with conn.execute(
            "SELECT i.device_name, i.item_key, i.content_type, i.text_content, "
            "i.file_id, i.display_order, COALESCE(r.revision, 0) "
            "FROM device_maintenance_items AS i "
            "LEFT JOIN device_maintenance_revisions AS r "
            "ON r.device_name = i.device_name AND r.item_key = i.item_key "
            "WHERE i.id = ?",
            (item_id,),
        ) as cursor:
            row = await cursor.fetchone()
        await conn.commit()
        return row

async def update_item_text(
    device_name: str, item_key: str, item_id: int, text_content: str, *,
    expected_revision: int, operation_id: str | None = None, admin_id: int | None = None,
) -> bool:
    """Update an item's text/caption only if its section revision is current."""
    _validate_section(device_name, item_key)
    _validate_item_id(item_id)
    if not isinstance(text_content, str) or not text_content.strip():
        raise ValueError("text_content must be a non-empty string")
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
        raise ValueError("expected_revision must be a non-negative integer")

    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_item_revisions_table(conn)
            await _assert_section_exists(conn, device_name, item_key)
            if operation_id is not None:
                if admin_id is None:
                    raise ValueError("admin_id is required when operation_id is provided")
                is_new_operation = await equipment_operation_ledger.register_operation(
                    conn,
                    operation_id=operation_id,
                    operation_type="edit_maintenance_item",
                    target=f"{device_name}:{item_key}:{item_id}",
                    payload={
                        "device": device_name, "item_key": item_key,
                        "item_id": item_id, "expected_revision": expected_revision,
                        "text_content": text_content,
                    },
                    admin_id=admin_id,
                    audit_action="edit_maintenance_item",
                    audit_target=f"{device_name}:{item_key}:{item_id}",
                )
                if not is_new_operation:
                    await conn.commit()
                    return False
            current_revision = await _get_item_revision(conn, device_name, item_key)
            if current_revision != expected_revision:
                await conn.rollback()
                return False

            async with conn.execute(
                "SELECT content_type FROM device_maintenance_items "
                "WHERE id = ? AND device_name = ? AND item_key = ?",
                (item_id, device_name, item_key),
            ) as cursor:
                item_row = await cursor.fetchone()
            if not item_row:
                await conn.rollback()
                return False

            content_type = item_row[0]
            if content_type == "text":
                max_length = 4096
            elif content_type in {"photo", "video"}:
                max_length = 1024
            else:
                raise ValueError(f"unsupported maintenance content_type: {content_type!r}")
            if utf16_len(text_content) > max_length:
                raise ValueError(
                    f"maintenance text/caption must not exceed Telegram's {max_length} UTF-16-unit limit"
                )

            await conn.execute(
                "UPDATE device_maintenance_items SET text_content = ? "
                "WHERE id = ? AND device_name = ? AND item_key = ?",
                (text_content, item_id, device_name, item_key),
            )
            await _bump_item_revision(conn, device_name, item_key)
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise

async def update_item_media(
    device_name: str, item_key: str, item_id: int, content_type: str, file_id: str, *,
    expected_revision: int, caption: str | None = None, update_caption: bool = False,
    operation_id: str, admin_id: int,
) -> bool:
    """Replace a stored Telegram media file without changing the stable item ID/order."""
    _validate_section(device_name, item_key)
    _validate_item_id(item_id)
    if not isinstance(content_type, str) or content_type not in {"photo", "video"}:
        raise ValueError("replacement media must be a photo or video")
    if not isinstance(file_id, str) or not file_id.strip() or len(file_id) > 4096:
        raise ValueError("replacement media requires a valid Telegram file_id")
    if update_caption:
        if caption is not None and not isinstance(caption, str):
            raise ValueError("caption must be text or None")
        if caption is not None and utf16_len(caption) > 1024:
            raise ValueError("media captions must not exceed Telegram's 1024 UTF-16-unit limit")
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
        raise ValueError("expected_revision must be a non-negative integer")

    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_item_revisions_table(conn)
            await _assert_section_exists(conn, device_name, item_key)
            is_new = await equipment_operation_ledger.register_operation(
                conn,
                operation_id=operation_id,
                operation_type="replace_maintenance_media",
                target=f"{device_name}:{item_key}:{item_id}",
                payload={
                    "device": device_name, "item_key": item_key, "item_id": item_id,
                    "content_type": content_type, "file_id": file_id,
                    "caption": caption if update_caption else None,
                    "update_caption": bool(update_caption),
                    "expected_revision": expected_revision,
                },
                admin_id=admin_id,
                audit_action="replace_maintenance_media",
                audit_target=f"{device_name}:{item_key}:{item_id}:{content_type}",
            )
            if not is_new:
                await conn.commit()
                return False
            current_revision = await _get_item_revision(conn, device_name, item_key)
            if current_revision != expected_revision:
                await conn.rollback()
                return False
            async with conn.execute(
                "SELECT content_type FROM device_maintenance_items "
                "WHERE id = ? AND device_name = ? AND item_key = ?",
                (item_id, device_name, item_key),
            ) as cursor:
                item_row = await cursor.fetchone()
            if not item_row or item_row[0] != content_type:
                await conn.rollback()
                return False
            if update_caption:
                await conn.execute(
                    "UPDATE device_maintenance_items SET file_id = ?, text_content = ? "
                    "WHERE id = ? AND device_name = ? AND item_key = ?",
                    (file_id, caption, item_id, device_name, item_key),
                )
            else:
                await conn.execute(
                    "UPDATE device_maintenance_items SET file_id = ? "
                    "WHERE id = ? AND device_name = ? AND item_key = ?",
                    (file_id, item_id, device_name, item_key),
                )
            await _bump_item_revision(conn, device_name, item_key)
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise

async def delete_single_item(
    device_name: str, item_key: str, item_id: int, *,
    expected_revision: int, operation_id: str | None = None, admin_id: int | None = None,
) -> bool:
    """Delete one item and close the display-order gap atomically."""
    _validate_section(device_name, item_key)
    _validate_item_id(item_id)
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
        raise ValueError("expected_revision must be a non-negative integer")

    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_item_revisions_table(conn)
            await _assert_section_exists(conn, device_name, item_key)
            if operation_id is not None:
                if admin_id is None:
                    raise ValueError("admin_id is required when operation_id is provided")
                is_new_operation = await equipment_operation_ledger.register_operation(
                    conn,
                    operation_id=operation_id,
                    operation_type="delete_maintenance_item",
                    target=f"{device_name}:{item_key}:{item_id}",
                    payload={
                        "device": device_name, "item_key": item_key,
                        "item_id": item_id, "expected_revision": expected_revision,
                    },
                    admin_id=admin_id,
                    audit_action="delete_maintenance_item",
                    audit_target=f"{device_name}:{item_key}:{item_id}",
                )
                if not is_new_operation:
                    await conn.commit()
                    return False
            current_revision = await _get_item_revision(conn, device_name, item_key)
            if current_revision != expected_revision:
                await conn.rollback()
                return False

            async with conn.execute(
                "SELECT display_order FROM device_maintenance_items "
                "WHERE id = ? AND device_name = ? AND item_key = ?",
                (item_id, device_name, item_key),
            ) as cursor:
                item_row = await cursor.fetchone()
            if not item_row:
                await conn.rollback()
                return False
            deleted_order = int(item_row[0])

            await conn.execute(
                "DELETE FROM device_maintenance_items "
                "WHERE id = ? AND device_name = ? AND item_key = ?",
                (item_id, device_name, item_key),
            )
            await conn.execute(
                "UPDATE device_maintenance_items SET display_order = display_order - 1 "
                "WHERE device_name = ? AND item_key = ? AND display_order > ?",
                (device_name, item_key, deleted_order),
            )
            await _bump_item_revision(conn, device_name, item_key)
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise

async def get_item_clear_snapshot(device_name: str, item_key: str) -> tuple[int, int]:
    """Return (item_count, revision) from one SQLite statement snapshot."""
    async with equipment_connection.get_connection() as conn:
        await _ensure_item_revisions_table(conn)
        async with conn.execute(
            "SELECT COUNT(*), COALESCE((SELECT revision FROM device_maintenance_revisions "
            "WHERE device_name = ? AND item_key = ?), 0) "
            "FROM device_maintenance_items WHERE device_name = ? AND item_key = ?",
            (device_name, item_key, device_name, item_key),
        ) as cursor:
            row = await cursor.fetchone()
        return (int(row[0]), int(row[1])) if row else (0, 0)

async def add_item(
    device_name: str, item_key: str, content_type: str, text_content: str | None, file_id: str | None,
    *, operation_id: str | None = None, admin_id: int | None = None,
) -> bool:
    """یک آیتم جدید را پس از اعتبارسنجی نوع و داده به انتهای زیربخش اضافه می‌کند."""
    _validate_new_item(device_name, item_key, content_type, text_content, file_id)
    async with equipment_connection.get_connection() as conn:
        # Serialize order allocation + insert. COUNT(*) outside a write
        # transaction can assign the same display_order to concurrent admins.
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_item_revisions_table(conn)
            await _assert_section_exists(conn, device_name, item_key)
            if operation_id is not None:
                if admin_id is None:
                    raise ValueError("admin_id is required when operation_id is provided")
                is_new_operation = await equipment_operation_ledger.register_operation(
                    conn,
                    operation_id=operation_id,
                    operation_type="add_maintenance_item",
                    target=f"{device_name}:{item_key}",
                    payload={
                        "device": device_name, "item_key": item_key,
                        "content_type": content_type, "text_content": text_content,
                        "file_id": file_id,
                    },
                    admin_id=admin_id,
                    audit_action="add_maintenance_item",
                    audit_target=f"{device_name}:{item_key}:{content_type}",
                )
                if not is_new_operation:
                    await conn.commit()
                    return False

            async with conn.execute(
                "SELECT COALESCE(MAX(display_order), -1) + 1 "
                "FROM device_maintenance_items WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            ) as cursor:
                row = await cursor.fetchone()
                next_order = row[0] if row else 0

            await conn.execute(
                "INSERT INTO device_maintenance_items "
                "(device_name, item_key, content_type, text_content, file_id, display_order) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (device_name, item_key, content_type, text_content, file_id, next_order),
            )
            await _bump_item_revision(conn, device_name, item_key)
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise

async def clear_item(
    device_name: str, item_key: str, *,
    operation_id: str | None = None, admin_id: int | None = None,
    expected_revision: int | None = None,
) -> bool:
    """همه‌ی آیتم‌های یک زیربخش را یکجا پاک می‌کند (تصمیم شما: نسخه‌ی ساده،
    نه حذف تک‌تک)."""
    _validate_section(device_name, item_key)
    if (
        expected_revision is not None
        and (
            not isinstance(expected_revision, int)
            or isinstance(expected_revision, bool)
            or expected_revision < 0
        )
    ):
        raise ValueError("expected_revision must be a non-negative integer")
    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_item_revisions_table(conn)
            await _assert_section_exists(conn, device_name, item_key)
            if operation_id is not None:
                if admin_id is None:
                    raise ValueError("admin_id is required when operation_id is provided")
                is_new_operation = await equipment_operation_ledger.register_operation(
                    conn,
                    operation_id=operation_id,
                    operation_type="clear_maintenance_item",
                    target=f"{device_name}:{item_key}",
                    payload={
                        "device": device_name, "item_key": item_key,
                        "expected_revision": expected_revision,
                    },
                    admin_id=admin_id,
                    audit_action="clear_maintenance_item",
                    audit_target=f"{device_name}:{item_key}",
                )
                if not is_new_operation:
                    await conn.commit()
                    return False
            current_revision = await _get_item_revision(conn, device_name, item_key)
            if expected_revision is not None and current_revision != expected_revision:
                await conn.rollback()
                return False

            await conn.execute(
                "DELETE FROM device_maintenance_items WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            )
            await _bump_item_revision(conn, device_name, item_key)
            await conn.commit()
            return True
        except Exception:
            await conn.rollback()
            raise
