"""One-time, main-admin-authorized intake of AI provider credentials.

The raw bearer token is returned only when a session is created. SQLite stores
its SHA-256 digest, never the token. Submission and token consumption share one
BEGIN IMMEDIATE transaction with credential replacement.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from datetime import datetime, timezone
from datetime import datetime, timezone

from ..db import ai_secret_intake_repository as intake_repository
from ..db import app_connection
from ..utils.admin import is_main_admin
from . import ai_secret_store


_SESSION_TTL_SECONDS = 10 * 60
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")


class SecretIntakeError(RuntimeError):
    """Base class for safe, user-presentable intake failures."""


class SecretIntakeInvalidToken(SecretIntakeError):
    """The token is unknown, expired, consumed, or revoked."""


class SecretIntakeProviderNotFound(SecretIntakeError):
    """The provider no longer exists."""


def _validate_provider_id(provider_id: str) -> str:
    if not isinstance(provider_id, str) or not provider_id.strip():
        raise ValueError("provider_id must be non-empty text")
    if len(provider_id) > 128:
        raise ValueError("provider_id is too long")
    return provider_id


def _token_digest(token: str) -> str:
    if not isinstance(token, str) or _TOKEN_RE.fullmatch(token) is None:
        raise SecretIntakeInvalidToken("intake link is invalid or expired")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


async def create_secret_intake_session(provider_id: str, *, created_by: int) -> str:
    """Create a ten-minute bearer link for an authenticated main admin.

    Only the hash is persisted. Issuing a new link revokes any older pending
    link for the same provider so an old browser tab cannot later overwrite a
    credential that was already replaced.
    """
    provider_id = _validate_provider_id(provider_id)
    if isinstance(created_by, bool) or not isinstance(created_by, int) or created_by <= 0:
        raise ValueError("created_by must be a positive Telegram user id")
    if not is_main_admin(created_by):
        raise PermissionError("only a main admin may create a credential intake session")

    # Fail before issuing a link that can never be used due to missing key material.
    ai_secret_store._active_master_key()

    token = secrets.token_urlsafe(32)
    token_hash = _token_digest(token)
    now = int(time.time())
    expires_at = now + _SESSION_TTL_SECONDS

    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            async with conn.execute(
                "SELECT 1 FROM ai_providers WHERE id = ?", (provider_id,),
            ) as cursor:
                provider_exists = await cursor.fetchone()
            if provider_exists is None:
                raise SecretIntakeProviderNotFound("provider does not exist")

            await intake_repository.purge_inactive_sessions(conn, now=now)
            await intake_repository.revoke_provider_sessions(conn, provider_id, now=now)
            await intake_repository.insert_session(
                conn,
                token_hash=token_hash,
                provider_id=provider_id,
                created_by=created_by,
                created_at=now,
                expires_at=expires_at,
            )
            await conn.execute(
                "INSERT INTO admin_actions (admin_id, action, target, timestamp) VALUES (?, ?, ?, ?)",
                (created_by, "ai_secret_intake_created", provider_id, _utc_timestamp()),
            )
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise

    return token


async def store_credential_from_intake(token: str, credential: str) -> str:
    """Consume a one-time token and replace its bound provider secret atomically.

    Returns the provider id (not the secret) only after the transaction commits.
    Invalid tokens are intentionally indistinguishable regardless of whether
    they are expired, previously consumed, or never existed.
    """
    token_hash = _token_digest(token)
    now = int(time.time())

    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            session = await intake_repository.fetch_active_session(
                conn, token_hash, now=now,
            )
            if session is None:
                raise SecretIntakeInvalidToken("intake link is invalid or expired")

            provider_id, created_by = session
            prepared = ai_secret_store.prepare_provider_credential(provider_id, credential)
            updated = await ai_secret_store.store_prepared_provider_credential(
                conn,
                provider_id,
                prepared,
                updated_by=int(created_by),
            )
            if not updated:
                raise SecretIntakeProviderNotFound("provider does not exist")

            # Revoke this token and any other still-pending link for the provider.
            await intake_repository.revoke_provider_sessions(conn, provider_id, now=now)
            await conn.execute(
                "INSERT INTO admin_actions (admin_id, action, target, timestamp) VALUES (?, ?, ?, ?)",
                (int(created_by), "ai_provider_credential_updated", provider_id, _utc_timestamp()),
            )
            await conn.commit()
            return provider_id
        except BaseException:
            await conn.rollback()
            raise
