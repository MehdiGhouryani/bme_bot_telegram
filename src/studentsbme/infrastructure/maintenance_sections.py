"""Shared maintenance sections with an injected connection and catalogue."""
from __future__ import annotations

import base64
import re
import secrets

from studentsbme.catalog import maintenance as maintenance_catalog
from . import equipment_ledger


def utf16_len(text):
    return len(text.encode("utf-16-le")) // 2


class Sections:
    def __init__(self, connection, is_device):
        self.connection = connection
        self.is_device = is_device

    def _validate_section(self, device_name: str, item_key: str) -> None:
        if not isinstance(device_name, str) or not device_name.strip():
            raise ValueError("device_name must be a non-empty string")
        if not self.is_device(device_name):
            raise ValueError(f"unknown maintenance device: {device_name!r}")
        if not isinstance(item_key, str) or not (
            item_key in maintenance_catalog.ITEM_KEYS
            or re.fullmatch(r"c[A-Za-z0-9_-]{20}", item_key)
        ):
            raise ValueError(f"unknown maintenance item_key: {item_key!r}")


    def _validate_section_label(self, label: str) -> str:
        if not isinstance(label, str):
            raise ValueError("section label must be text")
        normalized = " ".join(label.split()).strip()
        if not normalized or len(normalized) > 64 or utf16_len(normalized) > 64:
            raise ValueError("section label must contain 1 to 64 UTF-16 units")
        if any(ord(char) < 32 or ord(char) == 127 for char in normalized):
            raise ValueError("section label contains unsupported control characters")
        return normalized


    async def _ensure_sections_table(self, conn) -> None:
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


    async def _ensure_device_sections(self, conn, device_name: str) -> None:
        """Idempotently migrate the four legacy sections for one device."""
        await self._ensure_sections_table(conn)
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


    async def _assert_section_exists(self, conn, device_name: str, item_key: str) -> None:
        self._validate_section(device_name, item_key)
        await self._ensure_device_sections(conn, device_name)
        async with conn.execute(
            "SELECT 1 FROM device_maintenance_sections WHERE device_name = ? AND item_key = ?",
            (device_name, item_key),
        ) as cursor:
            if await cursor.fetchone() is None:
                raise ValueError(f"unknown maintenance section for device: {device_name}:{item_key}")


    async def _ensure_item_revisions_table(self, conn) -> None:
        """Create per-section content revisions for optimistic concurrency checks."""
        await conn.execute("""CREATE TABLE IF NOT EXISTS device_maintenance_revisions
                          (device_name TEXT NOT NULL,
                           item_key TEXT NOT NULL,
                           revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
                           PRIMARY KEY (device_name, item_key))""")


    async def get_sections(self, device_name: str) -> list[dict]:
        """Return device-specific sections in their stable display order."""
        if not self.is_device(device_name):
            raise ValueError(f"unknown maintenance device: {device_name!r}")
        async with self.connection() as conn:
            await self._ensure_device_sections(conn, device_name)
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


    async def get_section(self, device_name: str, item_key: str) -> dict | None:
        # Callback data is user-controlled. Treat unknown/malformed lookup keys as
        # an absent section; mutation methods still raise on invalid input.
        try:
            self._validate_section(device_name, item_key)
        except ValueError:
            return None
        async with self.connection() as conn:
            await self._ensure_device_sections(conn, device_name)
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
        self,
        device_name: str, label: str, *,
        operation_id: str, admin_id: int,
    ) -> str | None:
        """Create a custom section with an opaque stable key and durable audit entry."""
        if not self.is_device(device_name):
            raise ValueError(f"unknown maintenance device: {device_name!r}")
        label = self._validate_section_label(label)
        if not isinstance(operation_id, str) or not operation_id.strip():
            raise ValueError("operation_id is required")
        if not isinstance(admin_id, int) or isinstance(admin_id, bool):
            raise ValueError("admin_id is required")
        async with self.connection() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await self._ensure_device_sections(conn, device_name)
                is_new = await equipment_ledger.register_operation(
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
        self,
        device_name: str, item_key: str, label: str, *,
        expected_version: int, operation_id: str, admin_id: int,
    ) -> bool:
        self._validate_section(device_name, item_key)
        label = self._validate_section_label(label)
        if not isinstance(expected_version, int) or isinstance(expected_version, bool) or expected_version < 1:
            raise ValueError("expected_version must be a positive integer")
        async with self.connection() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await self._assert_section_exists(conn, device_name, item_key)
                is_new = await equipment_ledger.register_operation(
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
        self,
        device_name: str, item_key: str, *,
        expected_version: int, operation_id: str, admin_id: int,
    ) -> bool:
        """Delete only empty custom sections; built-ins and non-empty sections are protected."""
        self._validate_section(device_name, item_key)
        if (
            not isinstance(expected_version, int)
            or isinstance(expected_version, bool)
            or expected_version < 1
        ):
            raise ValueError("expected_version must be a positive integer")
        async with self.connection() as conn:
            await conn.execute("BEGIN IMMEDIATE")
            try:
                await self._assert_section_exists(conn, device_name, item_key)
                is_new = await equipment_ledger.register_operation(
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
                await self._ensure_item_revisions_table(conn)
                await conn.execute(
                    "DELETE FROM device_maintenance_revisions WHERE device_name = ? AND item_key = ?",
                    (device_name, item_key),
                )
                await conn.commit()
                return True
            except Exception:
                await conn.rollback()
                raise
