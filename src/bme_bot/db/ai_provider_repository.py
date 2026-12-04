"""Persistence helpers for provider connections; never return encrypted secret bytes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from . import app_connection

_PUBLIC_COLUMNS = (
    "id, display_name, provider_kind, protocol, api_base, secret_fingerprint, "
    "enabled, created_by, updated_by, created_at, updated_at"
)


class ProviderCredentialMissing(ValueError):
    """Raised when an API-key provider is enabled before its Secret is stored."""


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _required_text(value: str, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.strip()
    if not value or len(value) > maximum:
        raise ValueError(f"{field} must contain between 1 and {maximum} characters")
    return value


def _provider_dict(row) -> dict:
    item = dict(zip(
        (
            "id", "display_name", "provider_kind", "protocol", "api_base",
            "secret_fingerprint", "enabled", "created_by", "updated_by",
            "created_at", "updated_at",
        ),
        row,
    ))
    item["enabled"] = bool(item["enabled"])
    return item


async def create_provider(
    *,
    display_name: str,
    provider_kind: str,
    protocol: str,
    created_by: int,
    api_base: str | None = None,
) -> dict:
    """Create a disabled connection. Secrets are written only by Secret Store."""
    display_name = _required_text(display_name, "display_name", 80)
    provider_kind = _required_text(provider_kind, "provider_kind", 64)
    if protocol not in {"litellm", "openai_compatible"}:
        raise ValueError("unsupported provider protocol")
    if api_base is not None:
        if not isinstance(api_base, str):
            raise ValueError("api_base must be text or None")
        api_base = api_base.strip() or None
        if api_base is not None and len(api_base) > 2048:
            raise ValueError("api_base is too long")

    provider_id = uuid.uuid4().hex
    now = _now_utc()
    async with app_connection.get_connection() as conn:
        await conn.execute(
            """INSERT INTO ai_providers
               (id, display_name, provider_kind, protocol, api_base, enabled,
                created_by, updated_by, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)""",
            (provider_id, display_name, provider_kind, protocol, api_base,
             int(created_by), int(created_by), now, now),
        )
        await conn.commit()
        async with conn.execute(
            f"SELECT {_PUBLIC_COLUMNS} FROM ai_providers WHERE id = ?",
            (provider_id,),
        ) as cursor:
            row = await cursor.fetchone()
    return _provider_dict(row)


async def get_provider(provider_id: str) -> dict | None:
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            f"SELECT {_PUBLIC_COLUMNS} FROM ai_providers WHERE id = ?",
            (provider_id,),
        ) as cursor:
            row = await cursor.fetchone()
    return _provider_dict(row) if row else None


async def list_providers(*, include_disabled: bool = True) -> list[dict]:
    sql = f"SELECT {_PUBLIC_COLUMNS} FROM ai_providers"
    if not include_disabled:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY display_name COLLATE NOCASE, id"
    async with app_connection.get_connection() as conn:
        async with conn.execute(sql) as cursor:
            rows = await cursor.fetchall()
    return [_provider_dict(row) for row in rows]


async def update_provider_details(
    provider_id: str,
    *,
    display_name: str,
    api_base: str | None,
    updated_by: int,
) -> bool:
    display_name = _required_text(display_name, "display_name", 80)
    if api_base is not None:
        if not isinstance(api_base, str):
            raise ValueError("api_base must be text or None")
        api_base = api_base.strip() or None
        if api_base is not None and len(api_base) > 2048:
            raise ValueError("api_base is too long")
    async with app_connection.get_connection() as conn:
        cursor = await conn.execute(
            """UPDATE ai_providers
               SET display_name = ?, api_base = ?, updated_by = ?, updated_at = ?
               WHERE id = ?""",
            (display_name, api_base, int(updated_by), _now_utc(), provider_id),
        )
        await conn.commit()
        return cursor.rowcount > 0


async def set_provider_enabled(provider_id: str, enabled: bool, *, updated_by: int) -> bool:
    """Enable only when the encrypted credential authenticates with its master key."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            async with conn.execute(
                """SELECT secret_ciphertext, secret_nonce, secret_key_version, secret_fingerprint
                   FROM ai_providers WHERE id = ?""",
                (provider_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                await conn.rollback()
                return False
            if enabled:
                if row[0] is None:
                    raise ProviderCredentialMissing("provider has no stored credential")
                from ..services.ai_secret_store import _decrypt_provider_credential_record

                _decrypt_provider_credential_record(provider_id, row)
            cursor = await conn.execute(
                """UPDATE ai_providers
                   SET enabled = ?, updated_by = ?, updated_at = ?
                   WHERE id = ?""",
                (int(enabled), int(updated_by), _now_utc(), provider_id),
            )
            await conn.commit()
            return cursor.rowcount > 0
        except BaseException:
            await conn.rollback()
            raise
