# src/studentsbme/infrastructure/sqlite_equipment_repository.py
#
# Read-only access to the existing information table for web/application
# use-cases. Database path and connection lifecycle are injected by the host;
# this module never imports bme_bot.config or Telegram adapters.

from __future__ import annotations

import re
from studentsbme.catalog.search import search_key
from studentsbme.catalog.models import EquipmentImageData, EquipmentRecord
from typing import Any, Callable, Iterable


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MAX_DEVICE_IDS = 500
_MAX_SEARCH_LENGTH = 120
_MAX_IMAGE_BYTES = 10 * 1024 * 1024

_IMAGE_SIGNATURES = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
)


class DuplicateEquipmentRowsError(RuntimeError):
    """Raised when one catalogue ID resolves to multiple database rows."""


def _quote_identifier(value: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"unsafe SQLite column identifier: {value!r}")
    return f'"{value}"'


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    return str(value)


def _normalize_device_ids(device_ids: Iterable[str]) -> tuple[str, ...]:
    if isinstance(device_ids, (str, bytes)):
        raise TypeError("device_ids must be an iterable of device ID strings")
    ids = tuple(dict.fromkeys(device_ids))
    if len(ids) > _MAX_DEVICE_IDS:
        raise ValueError(f"at most {_MAX_DEVICE_IDS} device IDs may be queried at once")
    if any(not isinstance(item, str) or not item.strip() for item in ids):
        raise ValueError("device IDs must be non-empty strings")
    return ids


def _normalize_search(query: str | None) -> str | None:
    if query is None:
        return None
    if not isinstance(query, str):
        raise TypeError("search query must be a string or None")
    query = query.strip()
    if not query:
        return None
    if len(query) > _MAX_SEARCH_LENGTH:
        raise ValueError(f"search query must not exceed {_MAX_SEARCH_LENGTH} characters")
    # Use ! as the SQL LIKE escape character so %, _ and ! are literal input.
    return search_key(query).replace("!", "!!").replace("%", "!%").replace("_", "!_")


def _image_payload(value: Any) -> tuple[bytes | None, str | None]:
    """Only return bounded, recognized image BLOBs; never expose Telegram IDs/URLs."""
    if not isinstance(value, (bytes, bytearray, memoryview)):
        return None, None
    payload = bytes(value)
    if not payload or len(payload) > _MAX_IMAGE_BYTES:
        return None, None
    for signature, media_type in _IMAGE_SIGNATURES:
        if payload.startswith(signature):
            return payload, media_type
    if len(payload) >= 12 and payload.startswith(b"RIFF") and payload[8:12] == b"WEBP":
        return payload, "image/webp"
    return None, None


class SQLiteEquipmentRepository:
    """Read-only repository for the existing medical_device.db information table.

    Args:
        connection_factory: callable returning an async SQLite connection
            context manager. The caller owns path selection and connection
            configuration (including read-only mode where appropriate).
        allowed_actions: trusted column names derived from the shared catalogue.
    """

    def __init__(self, connection_factory: Callable[[], Any], allowed_actions: Iterable[str]):
        if isinstance(allowed_actions, (str, bytes)):
            raise TypeError("allowed_actions must be an iterable of column names")
        actions = tuple(sorted(set(allowed_actions)))
        if any(not isinstance(action, str) or not _IDENTIFIER.fullmatch(action) for action in actions):
            raise ValueError("allowed_actions contains an invalid SQLite column name")
        if {"name", "photo"} & set(actions):
            raise ValueError("allowed_actions cannot override reserved name/photo columns")
        self._connection_factory = connection_factory
        self._allowed_actions = actions
        self._quoted_actions = tuple(_quote_identifier(action) for action in actions)

    async def find_existing_device_ids(
        self,
        device_ids: Iterable[str],
        *,
        search: str | None = None,
    ) -> set[str]:
        """Return matching known IDs; duplicate database names fail closed."""
        ids = _normalize_device_ids(device_ids)
        if not ids:
            return set()
        escaped_search = _normalize_search(search)
        placeholders = ", ".join("?" for _ in ids)
        where = f'"name" IN ({placeholders})'
        parameters: list[Any] = list(ids)

        async with self._connection_factory() as connection:
            duplicate_sql = (
                f'SELECT "name", COUNT(*) FROM "information" '
                f'WHERE "name" IN ({placeholders}) GROUP BY "name" '
                "HAVING COUNT(*) > 1 LIMIT 1"
            )
            async with connection.execute(duplicate_sql, ids) as cursor:
                duplicate = await cursor.fetchone()
            if duplicate is not None:
                raise DuplicateEquipmentRowsError(
                    f"multiple information rows exist for equipment device {duplicate[0]!r}"
                )

            if escaped_search is not None:
                if not escaped_search:
                    return set()
                await connection.create_function("catalog_key", 1, search_key)
                search_columns = ('"name"', *self._quoted_actions)
                clauses = [
                    f"catalog_key(CAST(COALESCE({column}, '') AS TEXT)) LIKE ? ESCAPE '!'"
                    for column in search_columns
                ]
                where += " AND (" + " OR ".join(clauses) + ")"
                pattern = f"%{escaped_search}%"
                parameters.extend([pattern] * len(clauses))

            sql = f'SELECT "name" FROM "information" WHERE {where} ORDER BY "name"'
            async with connection.execute(sql, parameters) as cursor:
                rows = await cursor.fetchall()

        return {row[0] for row in rows if isinstance(row[0], str)}

    async def get_equipment_image(self, device_id: str) -> EquipmentImageData | None:
        """Fetch only the image column for a dedicated image response."""
        if not isinstance(device_id, str) or not device_id.strip():
            raise ValueError("device_id must be a non-empty string")

        sql = (
            'SELECT "name", "photo" FROM "information" '
            'WHERE "name" = ? LIMIT 2'
        )
        async with self._connection_factory() as connection:
            async with connection.execute(sql, (device_id,)) as cursor:
                rows = await cursor.fetchall()

        if len(rows) > 1:
            raise DuplicateEquipmentRowsError(
                f"multiple information rows exist for equipment device {device_id!r}"
            )
        if not rows:
            return None

        payload, media_type = _image_payload(rows[0][1])
        if payload is None or media_type is None:
            return None
        return EquipmentImageData(content=payload, media_type=media_type)

    async def get_equipment(self, device_id: str) -> EquipmentRecord | None:
        """Fetch all allow-listed text fields and a safe local image BLOB."""
        if not isinstance(device_id, str) or not device_id.strip():
            raise ValueError("device_id must be a non-empty string")

        columns = ('"name"', '"photo"', *self._quoted_actions)
        sql = (
            f'SELECT {", ".join(columns)} FROM "information" '
            'WHERE "name" = ? LIMIT 2'
        )
        async with self._connection_factory() as connection:
            async with connection.execute(sql, (device_id,)) as cursor:
                rows = await cursor.fetchall()

        if len(rows) > 1:
            raise DuplicateEquipmentRowsError(
                f"multiple information rows exist for equipment device {device_id!r}"
            )
        if not rows:
            return None

        row = rows[0]
        fields = {
            action: _normalize_text(row[index + 2])
            for index, action in enumerate(self._allowed_actions)
        }
        image_bytes, image_media_type = _image_payload(row[1])
        return EquipmentRecord(
            device_id=str(row[0]),
            fields=fields,
            image_bytes=image_bytes,
            image_media_type=image_media_type,
        )


__all__ = [
    "DuplicateEquipmentRowsError",
    "EquipmentRecord",
    "SQLiteEquipmentRepository",
]
