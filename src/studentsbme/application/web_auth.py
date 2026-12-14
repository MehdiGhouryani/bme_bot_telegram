# src/studentsbme/application/web_auth.py
#
# Framework-neutral Telegram-to-web linking and opaque session lifecycle.

from __future__ import annotations

import hashlib
import re
import secrets
import time
from dataclasses import dataclass
from typing import Literal, Protocol

from studentsbme.auth.models import WebSessionRecord


LinkStatus = Literal["pending", "linked", "completed", "expired"]
_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{40,48}$")
_BOT_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{5,32}$")


class WebAuthNotConfigured(RuntimeError):
    """Required Telegram bot identity is missing or invalid."""


@dataclass(frozen=True, slots=True)
class LinkStart:
    request_id: str
    deep_link: str
    expires_at: int


@dataclass(frozen=True, slots=True)
class SessionCreated:
    user_id: int
    session_token: str
    expires_at: int


class WebAuthRepository(Protocol):
    async def create_link_request(
        self,
        request_id_hash: str,
        token_hash: str,
        created_at: int,
        expires_at: int,
    ) -> None: ...

    async def consume_link_token(self, token_hash: str, user_id: int, now: int) -> bool: ...

    async def get_link_status(self, request_id_hash: str, now: int) -> LinkStatus: ...

    async def complete_link_request_and_create_session(
        self,
        request_id_hash: str,
        session_hash: str,
        now: int,
        session_expires_at: int,
    ) -> int | None: ...

    async def get_active_session(
        self,
        session_hash: str,
        now: int,
    ) -> WebSessionRecord | None: ...

    async def revoke_session(self, session_hash: str, now: int) -> bool: ...


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _valid_token(token: str) -> bool:
    return isinstance(token, str) and _TOKEN_PATTERN.fullmatch(token) is not None


class WebAuthService:
    def __init__(
        self,
        repository: WebAuthRepository,
        *,
        bot_username: str | None = None,
        link_ttl_seconds: int = 300,
        session_ttl_seconds: int = 604800,
    ):
        normalized_username = (bot_username or "").strip().lstrip("@") or None
        if normalized_username and not _BOT_USERNAME_PATTERN.fullmatch(normalized_username):
            raise WebAuthNotConfigured("Telegram bot username is invalid")
        if not 60 <= link_ttl_seconds <= 900:
            raise ValueError("link_ttl_seconds must be between 60 and 900")
        if not 3600 <= session_ttl_seconds <= 2592000:
            raise ValueError("session_ttl_seconds must be between 3600 and 2592000")

        self._repository = repository
        self._bot_username = normalized_username
        self._link_ttl_seconds = link_ttl_seconds
        self._session_ttl_seconds = session_ttl_seconds

    async def start_link(self, *, now: int | None = None) -> LinkStart:
        if self._bot_username is None:
            raise WebAuthNotConfigured("WEB_TELEGRAM_BOT_USERNAME is not configured")

        created_at = int(time.time()) if now is None else int(now)
        expires_at = created_at + self._link_ttl_seconds
        request_id = secrets.token_urlsafe(32)
        token = secrets.token_urlsafe(32)

        await self._repository.create_link_request(
            _hash_token(request_id),
            _hash_token(token),
            created_at,
            expires_at,
        )
        deep_link = f"https://t.me/{self._bot_username}?start=link_{token}"
        return LinkStart(
            request_id=request_id,
            deep_link=deep_link,
            expires_at=expires_at,
        )

    async def consume_link_token(
        self,
        token: str,
        user_id: int,
        *,
        now: int | None = None,
    ) -> bool:
        if not _valid_token(token):
            return False
        current_time = int(time.time()) if now is None else int(now)
        return await self._repository.consume_link_token(
            _hash_token(token),
            user_id,
            current_time,
        )

    async def get_link_status(
        self,
        request_id: str,
        *,
        now: int | None = None,
    ) -> LinkStatus:
        if not _valid_token(request_id):
            return "expired"
        current_time = int(time.time()) if now is None else int(now)
        return await self._repository.get_link_status(
            _hash_token(request_id),
            current_time,
        )

    async def complete_link(
        self,
        request_id: str,
        *,
        now: int | None = None,
    ) -> SessionCreated | None:
        if not _valid_token(request_id):
            return None
        current_time = int(time.time()) if now is None else int(now)
        expires_at = current_time + self._session_ttl_seconds
        session_token = secrets.token_urlsafe(32)
        user_id = await self._repository.complete_link_request_and_create_session(
            _hash_token(request_id),
            _hash_token(session_token),
            current_time,
            expires_at,
        )
        if user_id is None:
            return None
        return SessionCreated(
            user_id=user_id,
            session_token=session_token,
            expires_at=expires_at,
        )

    async def get_session(
        self,
        session_token: str,
        *,
        now: int | None = None,
    ) -> WebSessionRecord | None:
        if not _valid_token(session_token):
            return None
        current_time = int(time.time()) if now is None else int(now)
        return await self._repository.get_active_session(
            _hash_token(session_token),
            current_time,
        )

    async def logout(
        self,
        session_token: str,
        *,
        now: int | None = None,
    ) -> bool:
        if not _valid_token(session_token):
            return False
        current_time = int(time.time()) if now is None else int(now)
        return await self._repository.revoke_session(
            _hash_token(session_token),
            current_time,
        )


__all__ = [
    "LinkStart",
    "LinkStatus",
    "SessionCreated",
    "WebAuthNotConfigured",
    "WebAuthService",
]
