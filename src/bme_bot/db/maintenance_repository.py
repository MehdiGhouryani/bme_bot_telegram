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

from . import equipment_connection, equipment_operation_ledger
from .. import maintenance_catalog, equipment_tree


def _validate_section(device_name: str, item_key: str) -> None:
    if not isinstance(device_name, str) or not device_name.strip():
        raise ValueError("device_name must be a non-empty string")
    if not equipment_tree.is_device(device_name):
        raise ValueError(f"unknown maintenance device: {device_name!r}")
    if item_key not in maintenance_catalog.ITEM_KEYS:
        raise ValueError(f"unknown maintenance item_key: {item_key!r}")


def _validate_new_item(
    device_name: str, item_key: str, content_type: str,
    text_content: str | None, file_id: str | None,
) -> None:
    _validate_section(device_name, item_key)
    if content_type == "text":
        if not isinstance(text_content, str) or not text_content.strip():
            raise ValueError("text items require non-empty text_content")
        if file_id is not None:
            raise ValueError("text items must not have a file_id")
        return
    if not isinstance(content_type, str) or content_type not in {"photo", "video"}:
        raise ValueError(f"unsupported maintenance content_type: {content_type!r}")
    if not isinstance(file_id, str) or not file_id.strip() or len(file_id) > 4096:
        raise ValueError("media items require a valid, non-empty Telegram file_id")
    if text_content is not None and not isinstance(text_content, str):
        raise ValueError("media caption must be a string or None")


async def _ensure_item_revisions_table(conn) -> None:
    """Create per-section content revisions for optimistic concurrency checks."""
    await conn.execute("""CREATE TABLE IF NOT EXISTS device_maintenance_revisions
                      (device_name TEXT NOT NULL,
                       item_key TEXT NOT NULL,
                       revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
                       PRIMARY KEY (device_name, item_key))""")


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
    """کلیدهای زیربخش‌هایی که واقعاً حداقل یک آیتم دارند، به همان ترتیب
    فهرست ثابت (maintenance_catalog) — برای نمایش به کاربر عادی، طبق تصمیم
    شما، زیربخش خالی اصلاً نشان داده نمی‌شود."""
    counts = await get_item_counts(device_name)
    return [key for key, _ in maintenance_catalog.MAINTENANCE_ITEMS if counts.get(key, 0) > 0]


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
            "WHERE device_name = ? AND item_key = ? ORDER BY display_order",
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
    if not isinstance(text_content, str) or not text_content.strip():
        raise ValueError("text_content must be a non-empty string")
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
        raise ValueError("expected_revision must be a non-negative integer")

    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_item_revisions_table(conn)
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
            async with conn.execute(
                "SELECT revision FROM device_maintenance_revisions "
                "WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            ) as cursor:
                revision_row = await cursor.fetchone()
            current_revision = int(revision_row[0]) if revision_row else 0
            if current_revision != expected_revision:
                await conn.rollback()
                return False

            async with conn.execute(
                "SELECT 1 FROM device_maintenance_items "
                "WHERE id = ? AND device_name = ? AND item_key = ?",
                (item_id, device_name, item_key),
            ) as cursor:
                item_exists = await cursor.fetchone()
            if not item_exists:
                await conn.rollback()
                return False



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


async def delete_single_item(
    device_name: str, item_key: str, item_id: int, *,
    expected_revision: int, operation_id: str | None = None, admin_id: int | None = None,
) -> bool:
    """Delete one item and close the display-order gap atomically."""
    _validate_section(device_name, item_key)
    if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
        raise ValueError("expected_revision must be a non-negative integer")

    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_item_revisions_table(conn)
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
            async with conn.execute(
                "SELECT revision FROM device_maintenance_revisions "
                "WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            ) as cursor:
                revision_row = await cursor.fetchone()
            current_revision = int(revision_row[0]) if revision_row else 0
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
    async with equipment_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_item_revisions_table(conn)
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
            async with conn.execute(
                "SELECT revision FROM device_maintenance_revisions "
                "WHERE device_name = ? AND item_key = ?",
                (device_name, item_key),
            ) as cursor:
                revision_row = await cursor.fetchone()
            current_revision = int(revision_row[0]) if revision_row else 0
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
