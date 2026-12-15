# src/studentsbme/infrastructure/sqlite_web_auth_repository.py
#
# SQLite persistence for one-time Telegram linking requests and opaque web
# sessions. Raw request/session tokens are never accepted or stored here;
# callers supply SHA-256 hashes.

from __future__ import annotations

from typing import Any, Callable

from studentsbme.auth.telegram_mini_app import MiniAppIdentity

from studentsbme.auth.models import WebSessionRecord


class SQLiteWebAuthRepository:
    def __init__(self, connection_factory: Callable[[], Any]):
        self._connection_factory = connection_factory

    async def is_schema_ready(self) -> bool:
        async with self._connection_factory() as connection:
            async with connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('web_auth_requests', 'web_sessions', "
                "'web_schema_migrations', 'users')"
            ) as cursor:
                names = {row[0] for row in await cursor.fetchall()}
            if names != {
                "web_auth_requests", "web_sessions", "web_schema_migrations", "users"
            }:
                return False
            async with connection.execute(
                "SELECT version, name FROM web_schema_migrations WHERE version = 1"
            ) as cursor:
                migration = await cursor.fetchone()
            async with connection.execute("PRAGMA table_info(users)") as cursor:
                user_columns = {row[1] for row in await cursor.fetchall()}
        return (
            migration == (1, "web_auth_links_and_sessions")
            and "is_banned" in user_columns
        )

    async def is_mini_app_schema_ready(self) -> bool:
        async with self._connection_factory() as connection:
            async with connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('web_telegram_profiles', 'web_telegram_proofs')"
            ) as cursor:
                names = {row[0] for row in await cursor.fetchall()}
        return names == {"web_telegram_profiles", "web_telegram_proofs"}

    async def get_mini_app_profile(self, user_id: int) -> dict | None:
        async with self._connection_factory() as connection:
            async with connection.execute(
                "SELECT first_name, last_name, username FROM web_telegram_profiles WHERE user_id=?",
                (user_id,),
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            return None
        return dict(zip(("first_name", "last_name", "username"), row))

    async def create_mini_app_session(
        self, identity: MiniAppIdentity, session_hash: str, now: int, expires_at: int,
    ) -> bool:
        async with self._connection_factory() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                await connection.execute(
                    "DELETE FROM web_telegram_proofs WHERE expires_at <= ?", (now,),
                )
                async with connection.execute(
                    "INSERT OR IGNORE INTO web_telegram_proofs(proof_hash, expires_at) VALUES (?, ?)",
                    (identity.proof_hash, identity.proof_expires_at),
                ) as cursor:
                    if cursor.rowcount != 1:
                        await connection.rollback()
                        return False
                await connection.execute(
                    "INSERT OR IGNORE INTO users(user_id) VALUES (?)", (identity.user_id,),
                )
                async with connection.execute(
                    "SELECT is_banned FROM users WHERE user_id=?", (identity.user_id,),
                ) as cursor:
                    row = await cursor.fetchone()
                if row is None or row[0] != 0:
                    await connection.rollback()
                    return False
                await connection.execute(
                    "INSERT INTO web_telegram_profiles(user_id,first_name,last_name,username,updated_at) "
                    "VALUES (?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                    "first_name=excluded.first_name,last_name=excluded.last_name,"
                    "username=excluded.username,updated_at=excluded.updated_at",
                    (identity.user_id, identity.first_name, identity.last_name, identity.username, now),
                )
                await connection.execute(
                    "INSERT INTO web_sessions(session_hash,user_id,created_at,expires_at,last_seen_at) "
                    "VALUES (?,?,?,?,?)",
                    (session_hash, identity.user_id, now, expires_at, now),
                )
                await connection.commit()
                return True
            except BaseException:
                await connection.rollback()
                raise

    async def create_link_request(
        self,
        request_id_hash: str,
        token_hash: str,
        created_at: int,
        expires_at: int,
    ) -> None:
        if expires_at <= created_at:
            raise ValueError("link request expiry must be after creation")
        async with self._connection_factory() as connection:
            await connection.execute(
                "INSERT INTO web_auth_requests "
                "(request_id_hash, token_hash, created_at, expires_at) "
                "VALUES (?, ?, ?, ?)",
                (request_id_hash, token_hash, created_at, expires_at),
            )
            await connection.commit()

    async def consume_link_token(
        self,
        token_hash: str,
        user_id: int,
        now: int,
    ) -> bool:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        async with self._connection_factory() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                async with connection.execute(
                    "SELECT is_banned FROM users WHERE user_id = ?",
                    (user_id,),
                ) as cursor:
                    user_row = await cursor.fetchone()
                if user_row is None or bool(user_row[0]):
                    await connection.rollback()
                    return False

                async with connection.execute(
                    "UPDATE web_auth_requests "
                    "SET consumed_at = ?, linked_user_id = ? "
                    "WHERE token_hash = ? AND consumed_at IS NULL "
                    "AND linked_user_id IS NULL AND completed_at IS NULL "
                    "AND expires_at > ?",
                    (now, user_id, token_hash, now),
                ) as cursor:
                    consumed = cursor.rowcount == 1
                await connection.commit()
                return consumed
            except Exception:
                await connection.rollback()
                raise

    async def get_link_status(self, request_id_hash: str, now: int) -> str:
        async with self._connection_factory() as connection:
            async with connection.execute(
                "SELECT expires_at, linked_user_id, completed_at "
                "FROM web_auth_requests WHERE request_id_hash = ?",
                (request_id_hash,),
            ) as cursor:
                row = await cursor.fetchone()

        if row is None or int(row[0]) <= now:
            return "expired"
        if row[2] is not None:
            return "completed"
        if row[1] is not None:
            return "linked"
        return "pending"

    async def complete_link_request_and_create_session(
        self,
        request_id_hash: str,
        session_hash: str,
        now: int,
        session_expires_at: int,
    ) -> int | None:
        if session_expires_at <= now:
            raise ValueError("session expiry must be after creation")

        async with self._connection_factory() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                async with connection.execute(
                    "SELECT linked_user_id, expires_at, completed_at "
                    "FROM web_auth_requests WHERE request_id_hash = ?",
                    (request_id_hash,),
                ) as cursor:
                    row = await cursor.fetchone()

                if (
                    row is None
                    or row[0] is None
                    or row[2] is not None
                    or int(row[1]) <= now
                ):
                    await connection.rollback()
                    return None

                user_id = int(row[0])
                async with connection.execute(
                    "SELECT is_banned FROM users WHERE user_id = ?",
                    (user_id,),
                ) as cursor:
                    user_row = await cursor.fetchone()
                if user_row is None or bool(user_row[0]):
                    await connection.rollback()
                    return None

                async with connection.execute(
                    "UPDATE web_auth_requests SET completed_at = ? "
                    "WHERE request_id_hash = ? AND linked_user_id = ? "
                    "AND completed_at IS NULL AND expires_at > ?",
                    (now, request_id_hash, user_id, now),
                ) as cursor:
                    if cursor.rowcount != 1:
                        await connection.rollback()
                        return None

                await connection.execute(
                    "INSERT INTO web_sessions "
                    "(session_hash, user_id, created_at, expires_at, last_seen_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (session_hash, user_id, now, session_expires_at, now),
                )
                await connection.commit()
                return user_id
            except Exception:
                await connection.rollback()
                raise

    async def get_active_session(
        self,
        session_hash: str,
        now: int,
    ) -> WebSessionRecord | None:
        async with self._connection_factory() as connection:
            async with connection.execute(
                "SELECT s.user_id, s.expires_at FROM web_sessions AS s "
                "JOIN users AS u ON u.user_id = s.user_id "
                "WHERE s.session_hash = ? AND s.revoked_at IS NULL "
                "AND s.expires_at > ? AND u.is_banned = 0",
                (session_hash, now),
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            return None
        return WebSessionRecord(user_id=int(row[0]), expires_at=int(row[1]))

    async def revoke_session(self, session_hash: str, now: int) -> bool:
        async with self._connection_factory() as connection:
            async with connection.execute(
                "UPDATE web_sessions SET revoked_at = ? "
                "WHERE session_hash = ? AND revoked_at IS NULL AND expires_at > ?",
                (now, session_hash, now),
            ) as cursor:
                revoked = cursor.rowcount == 1
            await connection.commit()
            return revoked

    async def cleanup_expired(self, now: int, *, revoked_retention_seconds: int = 86400) -> tuple[int, int]:
        if revoked_retention_seconds < 0:
            raise ValueError("revoked_retention_seconds cannot be negative")
        async with self._connection_factory() as connection:
            async with connection.execute(
                "DELETE FROM web_auth_requests WHERE expires_at <= ?",
                (now,),
            ) as cursor:
                deleted_requests = cursor.rowcount
            async with connection.execute(
                "DELETE FROM web_sessions WHERE expires_at <= ? "
                "OR revoked_at <= ?",
                (now, now - revoked_retention_seconds),
            ) as cursor:
                deleted_sessions = cursor.rowcount
            await connection.commit()
        return deleted_requests, deleted_sessions


__all__ = ["SQLiteWebAuthRepository"]
