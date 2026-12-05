"""Private SQLite persistence boundary for encrypted provider credentials.

Only the Secret Store service should import this module. Ciphertext records are
never returned by the public provider registry repositories.
"""

from __future__ import annotations

from datetime import datetime, timezone


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


async def fetch_credential_record(conn, provider_id: str):
    async with conn.execute(
        """SELECT secret_ciphertext, secret_nonce, secret_key_version, secret_fingerprint
           FROM ai_providers WHERE id = ?""",
        (provider_id,),
    ) as cursor:
        return await cursor.fetchone()


async def list_credential_records(conn) -> list[tuple]:
    async with conn.execute(
        """SELECT id, secret_ciphertext, secret_nonce, secret_key_version, secret_fingerprint
           FROM ai_providers
           WHERE secret_ciphertext IS NOT NULL
           ORDER BY id"""
    ) as cursor:
        return await cursor.fetchall()


async def replace_credential_record(
    conn,
    provider_id: str,
    *,
    ciphertext: bytes,
    nonce: bytes,
    key_version: str,
    fingerprint: str,
    updated_by: int | None,
) -> bool:
    now = _now_utc()
    if updated_by is None:
        cursor = await conn.execute(
            """UPDATE ai_providers
               SET secret_ciphertext = ?, secret_nonce = ?, secret_key_version = ?,
                   secret_fingerprint = ?, updated_at = ?
               WHERE id = ?""",
            (ciphertext, nonce, key_version, fingerprint, now, provider_id),
        )
    else:
        cursor = await conn.execute(
            """UPDATE ai_providers
               SET secret_ciphertext = ?, secret_nonce = ?, secret_key_version = ?,
                   secret_fingerprint = ?, updated_by = ?, updated_at = ?
               WHERE id = ?""",
            (
                ciphertext, nonce, key_version, fingerprint,
                int(updated_by), now, provider_id,
            ),
        )
    return cursor.rowcount > 0
