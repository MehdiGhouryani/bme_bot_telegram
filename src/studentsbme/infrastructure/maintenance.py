"""Maintenance operations used by both Telegram and the web admin."""
from __future__ import annotations

from . import equipment_ledger
from .maintenance_sections import Sections, utf16_len


class Maintenance(Sections):
    def _validate_item_id(self, item_id: int) -> None:
        if not isinstance(item_id, int) or isinstance(item_id, bool) or item_id < 1:
            raise ValueError("item_id must be a positive integer")


    def _validate_new_item(
        self,
        device_name: str, item_key: str, content_type: str,
        text_content: str | None, file_id: str | None,
    ) -> None:
        self._validate_section(device_name, item_key)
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
        if text_content is not None and utf16_len(text_content) > 4096:
            raise ValueError("stored maintenance text must not exceed Telegram's 4096 UTF-16-unit limit")


    async def _get_item_revision(self, conn, device_name: str, item_key: str) -> int:
        async with conn.execute(
            "SELECT revision FROM device_maintenance_revisions "
            "WHERE device_name = ? AND item_key = ?",
            (device_name, item_key),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row[0]) if row else 0


    async def _bump_item_revision(self, conn, device_name: str, item_key: str) -> None:
        await conn.execute(
            "INSERT INTO device_maintenance_revisions (device_name, item_key, revision) "
            "VALUES (?, ?, 1) ON CONFLICT(device_name, item_key) DO UPDATE SET "
            "revision = device_maintenance_revisions.revision + 1",
            (device_name, item_key),
        )


    async def setup_tables(self) -> None:
        """جدول‌های device_maintenance_status و device_maintenance_items را در
        صورت نبود می‌سازد (هم‌الگو با app_connection.setup_users_database؛ از
        app._post_init فراخوانی می‌شود)."""
        async with self.connection() as conn:
            await conn.execute('''CREATE TABLE IF NOT EXISTS device_maintenance_status
                              (device_name TEXT PRIMARY KEY,
                               enabled INTEGER NOT NULL DEFAULT 0,
                               version INTEGER NOT NULL DEFAULT 0)''')
            await self._ensure_status_version_column(conn)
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
            await self._ensure_item_revisions_table(conn)
            await self._ensure_sections_table(conn)
            await equipment_ledger.ensure_operation_ledger(conn)
            await conn.commit()


    async def _ensure_status_version_column(self, conn) -> None:
        async with conn.execute("PRAGMA table_info(device_maintenance_status)") as cursor:
            columns = {row[1] for row in await cursor.fetchall()}
        if "version" not in columns:
            await conn.execute(
                "ALTER TABLE device_maintenance_status "
                "ADD COLUMN version INTEGER NOT NULL DEFAULT 0"
            )


    async def get_enabled_state(self, device_name: str) -> tuple[bool, int]:
        """Return (enabled, version); version invalidates stale admin menus."""
        async with self.connection() as conn:
            await self._ensure_status_version_column(conn)
            async with conn.execute(
                "SELECT enabled, version FROM device_maintenance_status WHERE device_name = ?",
                (device_name,),
            ) as cursor:
                row = await cursor.fetchone()
            await conn.commit()
            return (bool(row[0]), int(row[1])) if row else (False, 0)


    async def is_enabled(self, device_name: str) -> bool:
        enabled, _version = await self.get_enabled_state(device_name)
        return enabled


    async def set_enabled(
        self,
        device_name: str, enabled: bool, *,
        operation_id: str | None = None, admin_id: int | None = None,
        expected_version: int | None = None,
    ) -> bool:
        if not isinstance(device_name, str) or not self.is_device(device_name):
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

        async with self.connection() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_status_version_column(conn)
                if operation_id is not None:
                    if admin_id is None:
                        raise ValueError("admin_id is required when operation_id is provided")
                    is_new_operation = await equipment_ledger.register_operation(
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


    async def get_item_counts(self, device_name: str) -> dict:
        """تعداد آیتم هر زیربخش برای یک دستگاه، فقط با یک کوئری (نه ۴ کوئری
        جدا). کلیدهایی که هیچ آیتمی ندارند اصلاً در دیکشنری برگشتی نیستند —
        فراخواننده باید برای آن‌ها ۰ فرض کند (get(item_key, 0))."""
        async with self.connection() as conn:
            async with conn.execute(
                "SELECT item_key, COUNT(*) FROM device_maintenance_items "
                "WHERE device_name = ? GROUP BY item_key",
                (device_name,),
            ) as cursor:
                rows = await cursor.fetchall()
                return {item_key: count for item_key, count in rows}


    async def get_populated_item_keys(self, device_name: str) -> list:
        """Return populated, device-specific sections in administrator-defined order."""
        sections = await self.get_sections(device_name)
        return [section["item_key"] for section in sections if section["item_count"] > 0]


    async def has_any_content(self, device_name: str) -> bool:
        async with self.connection() as conn:
            async with conn.execute(
                "SELECT 1 FROM device_maintenance_items WHERE device_name = ? LIMIT 1",
                (device_name,),
            ) as cursor:
                return (await cursor.fetchone()) is not None


    async def get_items(self, device_name: str, item_key: str) -> list:
        """آیتم‌های یک زیربخش به ترتیب نمایش. هر آیتم: (content_type,
        text_content, file_id)."""
        async with self.connection() as conn:
            async with conn.execute(
                "SELECT content_type, text_content, file_id FROM device_maintenance_items "
                "WHERE device_name = ? AND item_key = ? ORDER BY display_order, id",
                (device_name, item_key),
            ) as cursor:
                return await cursor.fetchall()


    async def get_items_with_ids(self, device_name: str, item_key: str) -> list[tuple]:
        """Return admin-facing item rows with stable IDs and the section revision.

        Shape: (id, content_type, text_content, file_id, display_order, revision).
        """
        async with self.connection() as conn:
            await self._ensure_item_revisions_table(conn)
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


    async def get_item_snapshot(self, item_id: int) -> tuple | None:
        """Return one item plus its owning section's revision in one SQL snapshot.

        Shape: (device_name, item_key, content_type, text_content, file_id,
        display_order, revision).
        """
        async with self.connection() as conn:
            await self._ensure_item_revisions_table(conn)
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
        self,
        device_name: str, item_key: str, item_id: int, text_content: str, *,
        expected_revision: int, operation_id: str | None = None, admin_id: int | None = None,
    ) -> bool:
        """Update an item's text/caption only if its section revision is current."""
        self._validate_section(device_name, item_key)
        self._validate_item_id(item_id)
        if not isinstance(text_content, str) or not text_content.strip():
            raise ValueError("text_content must be a non-empty string")
        if utf16_len(text_content) > 4096:
            raise ValueError("text content must not exceed Telegram's 4096 UTF-16-unit limit")
        if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
            raise ValueError("expected_revision must be a non-negative integer")

        async with self.connection() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_item_revisions_table(conn)
                await self._assert_section_exists(conn, device_name, item_key)
                if operation_id is not None:
                    if admin_id is None:
                        raise ValueError("admin_id is required when operation_id is provided")
                    is_new_operation = await equipment_ledger.register_operation(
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
                current_revision = await self._get_item_revision(conn, device_name, item_key)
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
                await self._bump_item_revision(conn, device_name, item_key)
                await conn.commit()
                return True
            except Exception:
                await conn.rollback()
                raise


    async def update_item_media(
        self,
        device_name: str, item_key: str, item_id: int, content_type: str, file_id: str, *,
        expected_revision: int, caption: str | None = None, update_caption: bool = False,
        operation_id: str, admin_id: int,
    ) -> bool:
        """Replace a stored Telegram media file without changing the stable item ID/order."""
        self._validate_section(device_name, item_key)
        self._validate_item_id(item_id)
        if not isinstance(content_type, str) or content_type not in {"photo", "video"}:
            raise ValueError("replacement media must be a photo or video")
        if not isinstance(file_id, str) or not file_id.strip() or len(file_id) > 4096:
            raise ValueError("replacement media requires a valid Telegram file_id")
        if not isinstance(update_caption, bool):
            raise ValueError("update_caption must be a boolean")
        if update_caption:
            if caption is not None and not isinstance(caption, str):
                raise ValueError("caption must be text or None")
            if caption is not None and utf16_len(caption) > 4096:
                raise ValueError("stored maintenance text must not exceed Telegram's 4096 UTF-16-unit limit")
        if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
            raise ValueError("expected_revision must be a non-negative integer")

        async with self.connection() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_item_revisions_table(conn)
                await self._assert_section_exists(conn, device_name, item_key)
                is_new = await equipment_ledger.register_operation(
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
                current_revision = await self._get_item_revision(conn, device_name, item_key)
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
                await self._bump_item_revision(conn, device_name, item_key)
                await conn.commit()
                return True
            except Exception:
                await conn.rollback()
                raise


    async def delete_single_item(
        self,
        device_name: str, item_key: str, item_id: int, *,
        expected_revision: int, operation_id: str | None = None, admin_id: int | None = None,
    ) -> bool:
        """Delete one item and close the display-order gap atomically."""
        self._validate_section(device_name, item_key)
        self._validate_item_id(item_id)
        if not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or expected_revision < 0:
            raise ValueError("expected_revision must be a non-negative integer")

        async with self.connection() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_item_revisions_table(conn)
                await self._assert_section_exists(conn, device_name, item_key)
                if operation_id is not None:
                    if admin_id is None:
                        raise ValueError("admin_id is required when operation_id is provided")
                    is_new_operation = await equipment_ledger.register_operation(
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
                current_revision = await self._get_item_revision(conn, device_name, item_key)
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
                await self._bump_item_revision(conn, device_name, item_key)
                await conn.commit()
                return True
            except Exception:
                await conn.rollback()
                raise


    async def get_item_clear_snapshot(self, device_name: str, item_key: str) -> tuple[int, int]:
        """Return (item_count, revision) from one SQLite statement snapshot."""
        async with self.connection() as conn:
            await self._ensure_item_revisions_table(conn)
            async with conn.execute(
                "SELECT COUNT(*), COALESCE((SELECT revision FROM device_maintenance_revisions "
                "WHERE device_name = ? AND item_key = ?), 0) "
                "FROM device_maintenance_items WHERE device_name = ? AND item_key = ?",
                (device_name, item_key, device_name, item_key),
            ) as cursor:
                row = await cursor.fetchone()
            return (int(row[0]), int(row[1])) if row else (0, 0)


    async def add_item(
        self,
        device_name: str, item_key: str, content_type: str, text_content: str | None, file_id: str | None,
        *, operation_id: str | None = None, admin_id: int | None = None, expected_revision: int | None = None,
    ) -> bool:
        """یک آیتم جدید را پس از اعتبارسنجی نوع و داده به انتهای زیربخش اضافه می‌کند."""
        self._validate_new_item(device_name, item_key, content_type, text_content, file_id)
        async with self.connection() as conn:
            # Serialize order allocation + insert. COUNT(*) outside a write
            # transaction can assign the same display_order to concurrent admins.
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_item_revisions_table(conn)
                await self._assert_section_exists(conn, device_name, item_key)
                if operation_id is not None:
                    if admin_id is None:
                        raise ValueError("admin_id is required when operation_id is provided")
                    is_new_operation = await equipment_ledger.register_operation(
                        conn,
                        operation_id=operation_id,
                        operation_type="add_maintenance_item",
                        target=f"{device_name}:{item_key}",
                        payload={
                            "device": device_name, "item_key": item_key,
                            "content_type": content_type, "text_content": text_content,
                            "file_id": file_id,
                            **({"revision": expected_revision} if expected_revision is not None else {}),
                        },
                        admin_id=admin_id,
                        audit_action="add_maintenance_item",
                        audit_target=f"{device_name}:{item_key}:{content_type}",
                    )
                    if not is_new_operation:
                        await conn.commit()
                        return False

                if expected_revision is not None and (
                    await self._get_item_revision(conn, device_name, item_key) != expected_revision
                ):
                    await conn.rollback()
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
                await self._bump_item_revision(conn, device_name, item_key)
                await conn.commit()
                return True
            except Exception:
                await conn.rollback()
                raise


    async def clear_item(
        self,
        device_name: str, item_key: str, *,
        operation_id: str | None = None, admin_id: int | None = None,
        expected_revision: int | None = None,
    ) -> bool:
        """همه‌ی آیتم‌های یک زیربخش را یکجا پاک می‌کند (تصمیم شما: نسخه‌ی ساده،
        نه حذف تک‌تک)."""
        self._validate_section(device_name, item_key)
        if (
            expected_revision is not None
            and (
                not isinstance(expected_revision, int)
                or isinstance(expected_revision, bool)
                or expected_revision < 0
            )
        ):
            raise ValueError("expected_revision must be a non-negative integer")
        async with self.connection() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_item_revisions_table(conn)
                await self._assert_section_exists(conn, device_name, item_key)
                if operation_id is not None:
                    if admin_id is None:
                        raise ValueError("admin_id is required when operation_id is provided")
                    is_new_operation = await equipment_ledger.register_operation(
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
                current_revision = await self._get_item_revision(conn, device_name, item_key)
                if expected_revision is not None and current_revision != expected_revision:
                    await conn.rollback()
                    return False

                await conn.execute(
                    "DELETE FROM device_maintenance_items WHERE device_name = ? AND item_key = ?",
                    (device_name, item_key),
                )
                await self._bump_item_revision(conn, device_name, item_key)
                await conn.commit()
                return True
            except Exception:
                await conn.rollback()
                raise

    async def overview(self, device):
        """Consistent read without seeding tables or exposing Telegram media IDs."""
        from studentsbme.catalog.maintenance import MAINTENANCE_ITEMS

        if not self.is_device(device):
            raise ValueError("unknown device")
        sections = {key: dict(key=key, label=label, custom=False, version=1, revision=0, items=[])
                    for key, label in MAINTENANCE_ITEMS}
        async with self.connection() as db:
            await db.execute("BEGIN")
            async with db.execute(
                "SELECT enabled,version FROM device_maintenance_status WHERE device_name=?", (device,)
            ) as cursor:
                enabled, version = await cursor.fetchone() or (0, 0)
            async with db.execute(
                """SELECT item_key,label,is_custom,version FROM device_maintenance_sections
                   WHERE device_name=? ORDER BY display_order,item_key""", (device,)
            ) as cursor:
                for key, label, custom, current in await cursor.fetchall():
                    sections[key] = dict(key=key, label=label, custom=bool(custom),
                                         version=current, revision=0, items=[])
            async with db.execute(
                "SELECT item_key,revision FROM device_maintenance_revisions WHERE device_name=?",
                (device,),
            ) as cursor:
                for key, revision in await cursor.fetchall():
                    if key in sections:
                        sections[key]["revision"] = revision
            async with db.execute(
                """SELECT item_key,id,content_type,text_content FROM device_maintenance_items
                   WHERE device_name=? ORDER BY display_order,id""", (device,)
            ) as cursor:
                async for key, item, kind, text in cursor:
                    if key in sections:
                        sections[key]["items"].append(dict(id=item, kind=kind, text=text or ""))
        return dict(enabled=bool(enabled), version=version, sections=list(sections.values()))

    async def move(self, device, key, item, direction, revision, *, operation_id, admin_id):
        self._validate_section(device, key)
        if direction not in (-1, 1):
            raise ValueError("invalid direction")
        async with self.connection() as db:
            await db.execute("BEGIN IMMEDIATE")
            try:
                await self._assert_section_exists(db, device, key)
                new = await equipment_ledger.register_operation(
                    db, operation_id=operation_id, operation_type="move_maintenance_item",
                    target=f"{device}:{key}:{item}", payload=[device, key, item, direction, revision],
                    admin_id=admin_id, audit_action="move_maintenance_item",
                    audit_target=f"{device}:{key}:{item}",
                )
                if not new or await self._get_item_revision(db, device, key) != revision:
                    await db.rollback()
                    return False
                async with db.execute(
                    """SELECT id FROM device_maintenance_items WHERE device_name=? AND item_key=?
                       ORDER BY display_order,id""", (device,key)
                ) as cursor:
                    ids = [row[0] for row in await cursor.fetchall()]
                index = ids.index(item)
                other = index + direction
                if not 0 <= other < len(ids):
                    raise ValueError("cannot move past boundary")
                ids[index], ids[other] = ids[other], ids[index]
                await db.executemany("UPDATE device_maintenance_items SET display_order=? WHERE id=?",
                                     enumerate(ids))
                await self._bump_item_revision(db, device, key)
                await db.commit()
                return True
            except Exception:
                await db.rollback()
                raise
