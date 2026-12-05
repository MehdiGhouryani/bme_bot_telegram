"""SQLite persistence helpers for one-time provider-secret intake sessions."""

from __future__ import annotations


async def purge_inactive_sessions(conn, *, now: int) -> None:
    """Remove expired and already consumed bearer-token hashes."""
    await conn.execute(
        """DELETE FROM ai_secret_intake_sessions
           WHERE expires_at <= ? OR consumed_at IS NOT NULL""",
        (int(now),),
    )


async def revoke_provider_sessions(conn, provider_id: str, *, now: int) -> None:
    """Invalidate every pending link for a provider before issuing/replacing one."""
    await conn.execute(
        """UPDATE ai_secret_intake_sessions
           SET consumed_at = ?
           WHERE provider_id = ? AND consumed_at IS NULL""",
        (int(now), provider_id),
    )


async def insert_session(
    conn,
    *,
    token_hash: str,
    provider_id: str,
    created_by: int,
    created_at: int,
    expires_at: int,
) -> None:
    await conn.execute(
        """INSERT INTO ai_secret_intake_sessions
           (token_hash, provider_id, created_by, created_at, expires_at, consumed_at)
           VALUES (?, ?, ?, ?, ?, NULL)""",
        (token_hash, provider_id, int(created_by), int(created_at), int(expires_at)),
    )


async def fetch_active_session(conn, token_hash: str, *, now: int):
    async with conn.execute(
        """SELECT provider_id, created_by
           FROM ai_secret_intake_sessions
           WHERE token_hash = ? AND consumed_at IS NULL AND expires_at > ?""",
        (token_hash, int(now)),
    ) as cursor:
        return await cursor.fetchone()
