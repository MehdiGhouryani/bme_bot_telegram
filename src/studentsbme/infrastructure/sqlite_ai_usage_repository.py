"""SQLite adapters for the shared AI quota and content-free usage telemetry."""

from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime
from typing import Any, Callable

import pytz

logger = logging.getLogger(__name__)
_USAGE_TIMEZONE = pytz.timezone("Asia/Tehran")
_RESERVATION_TTL_SECONDS = 60 * 60
_RESERVATION_RETENTION_SECONDS = 7 * 24 * 60 * 60


class SQLiteAIUsageRepository:
    """Use the bot's existing users.db tables without importing bot modules.

    The web and Telegram adapters share ai_usage, feature_limits,
    usage_reservations, feature_usage, and ai_token_usage_daily.
    """

    def __init__(self, connection_factory: Callable[[], Any]):
        self._connection_factory = connection_factory

    @staticmethod
    def _today() -> str:
        return datetime.now(_USAGE_TIMEZONE).date().isoformat()

    async def is_schema_ready(self) -> bool:
        required_tables = {
            "users",
            "ai_usage",
            "feature_limits",
            "usage_reservations",
            "feature_usage",
            "ai_token_usage_daily",
            "admins",
        }
        async with self._connection_factory() as connection:
            async with connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ) as cursor:
                existing = {row[0] for row in await cursor.fetchall()}
            if not required_tables.issubset(existing):
                return False
            async with connection.execute("PRAGMA table_info(ai_usage)") as cursor:
                usage_columns = {row[1] for row in await cursor.fetchall()}
            async with connection.execute("PRAGMA table_info(users)") as cursor:
                user_columns = {row[1] for row in await cursor.fetchall()}
        return {
            "request_count",
            "last_request_date",
            "last_request_timestamp",
        }.issubset(usage_columns) and {"is_banned"}.issubset(user_columns)

    async def get_dynamic_admin_ids(self) -> set[str]:
        async with self._connection_factory() as connection:
            async with connection.execute("SELECT user_id FROM admins") as cursor:
                rows = await cursor.fetchall()
        return {str(row[0]) for row in rows}

    @staticmethod
    async def _read_quota(connection, user_id: int, today: str) -> tuple[int, int, int, int, int]:
        async with connection.execute(
            "SELECT daily_limit, cooldown_seconds FROM feature_limits "
            "WHERE feature_name = 'ai'"
        ) as cursor:
            limits = await cursor.fetchone()
        if limits is None:
            raise RuntimeError("AI quota settings are missing from users.db")
        daily_limit, cooldown_seconds = int(limits[0]), int(limits[1])

        async with connection.execute(
            "SELECT request_count, last_request_date, last_request_timestamp "
            "FROM ai_usage WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            usage = await cursor.fetchone()

        used = 0
        last_timestamp = 0
        if usage is not None:
            count, last_date, last_timestamp = usage
            if last_date == today:
                used = int(count or 0)
        async with connection.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM usage_reservations "
            "WHERE feature_name = 'ai' AND user_id = ? AND usage_date = ? "
            "AND status = 'reserved'",
            (user_id, today),
        ) as cursor:
            pending = int((await cursor.fetchone())[0] or 0)

        return daily_limit, cooldown_seconds, used, pending, int(last_timestamp or 0)

    async def daily_quota(self, user_id: int) -> tuple[int, int]:
        async with self._connection_factory() as connection:
            await connection.execute("BEGIN")
            limit, _, used, pending, _ = await self._read_quota(connection, user_id, self._today())
        return limit, max(0, limit - used - pending)

    async def reserve_ai_usage(self, user_id: int) -> tuple[bool, str, str | None]:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")

        today = self._today()
        now = int(time.time())
        reservation_id = uuid.uuid4().hex

        async with self._connection_factory() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                async with connection.execute(
                    "SELECT reservation_id, user_id, usage_date, amount "
                    "FROM usage_reservations WHERE table_name = 'ai_usage' "
                    "AND status = 'reserved' AND reserved_at <= ?",
                    (now - _RESERVATION_TTL_SECONDS,),
                ) as cursor:
                    stale = await cursor.fetchall()

                for stale_id, stale_user_id, stale_date, stale_amount in stale:
                    if stale_date == today:
                        await connection.execute(
                            "INSERT INTO ai_usage "
                            "(user_id, request_count, last_request_date, last_request_timestamp) "
                            "VALUES (?, ?, ?, 0) "
                            "ON CONFLICT(user_id) DO UPDATE SET "
                            "request_count = CASE WHEN last_request_date = ? "
                            "THEN COALESCE(request_count, 0) + ? ELSE ? END, "
                            "last_request_date = ?",
                            (
                                stale_user_id, stale_amount, today,
                                today, stale_amount, stale_amount, today,
                            ),
                        )
                    await connection.execute(
                        "UPDATE usage_reservations SET status = 'expired' "
                        "WHERE reservation_id = ? AND status = 'reserved'",
                        (stale_id,),
                    )

                await connection.execute(
                    "DELETE FROM usage_reservations WHERE table_name = 'ai_usage' "
                    "AND reserved_at < ? AND status != 'reserved'",
                    (now - _RESERVATION_RETENTION_SECONDS,),
                )

                daily_limit, cooldown_seconds, used, pending, last_timestamp = await self._read_quota(
                    connection, user_id, today,
                )
                elapsed = now - int(last_timestamp or 0)
                if elapsed < cooldown_seconds:
                    remaining = cooldown_seconds - elapsed
                    await connection.commit()
                    return False, f"لطفاً {remaining} ثانیه دیگر دوباره تلاش کنید.", None

                if used + pending + 1 > daily_limit:
                    await connection.commit()
                    return False, (
                        f"شما از تمام {daily_limit} استفاده‌ی روزانه‌ی خود استفاده کرده‌اید. "
                        "دوباره از فردا در دسترس خواهد بود."
                    ), None

                await connection.execute(
                    "INSERT INTO ai_usage "
                    "(user_id, request_count, last_request_date, last_request_timestamp) "
                    "VALUES (?, 0, ?, ?) "
                    "ON CONFLICT(user_id) DO UPDATE SET "
                    "last_request_timestamp = excluded.last_request_timestamp",
                    (user_id, today, now),
                )
                await connection.execute(
                    "INSERT INTO usage_reservations "
                    "(reservation_id, feature_name, table_name, user_id, usage_date, "
                    "amount, reserved_at, status) "
                    "VALUES (?, 'ai', 'ai_usage', ?, ?, 1, ?, 'reserved')",
                    (reservation_id, user_id, today, now),
                )
                await connection.commit()
                return True, "OK", reservation_id
            except Exception:
                await connection.rollback()
                raise

    async def complete_ai_reservation(self, reservation_id: str) -> bool:
        if not reservation_id:
            return False
        today = self._today()
        async with self._connection_factory() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                async with connection.execute(
                    "SELECT user_id, usage_date, amount, status "
                    "FROM usage_reservations WHERE reservation_id = ? "
                    "AND table_name = 'ai_usage'",
                    (reservation_id,),
                ) as cursor:
                    row = await cursor.fetchone()
                if row is None or row[3] != "reserved":
                    await connection.commit()
                    return False

                user_id, usage_date, amount, _status = row
                if usage_date == today:
                    await connection.execute(
                        "UPDATE ai_usage SET request_count = CASE "
                        "WHEN last_request_date = ? THEN COALESCE(request_count, 0) + ? "
                        "ELSE ? END, last_request_date = ? WHERE user_id = ?",
                        (today, amount, amount, today, user_id),
                    )
                await connection.execute(
                    "UPDATE usage_reservations SET status = 'committed' "
                    "WHERE reservation_id = ? AND status = 'reserved'",
                    (reservation_id,),
                )
                await connection.commit()
                return True
            except Exception:
                await connection.rollback()
                raise

    async def release_ai_reservation(self, reservation_id: str) -> bool:
        if not reservation_id:
            return False
        async with self._connection_factory() as connection:
            async with connection.execute(
                "UPDATE usage_reservations SET status = 'released' "
                "WHERE reservation_id = ? AND table_name = 'ai_usage' "
                "AND status = 'reserved'",
                (reservation_id,),
            ) as cursor:
                released = cursor.rowcount == 1
            await connection.commit()
        return released

    async def log_usage(
        self,
        user_id: int,
        feature: str,
        detail: str | None = None,
    ) -> None:
        try:
            timestamp = datetime.now(_USAGE_TIMEZONE).astimezone(
                pytz.UTC
            ).strftime("%Y-%m-%d %H:%M:%S")
            async with self._connection_factory() as connection:
                await connection.execute(
                    "INSERT INTO feature_usage (user_id, feature, detail, timestamp) "
                    "VALUES (?, ?, ?, ?)",
                    (user_id, feature, detail, timestamp),
                )
                await connection.commit()
        except Exception as exc:
            logger.warning(
                "web feature usage tracking failed feature=%s error_type=%s",
                feature,
                type(exc).__name__,
            )

    async def record_daily_token_usage(
        self,
        *,
        feature: str,
        model: str,
        usage: Any,
        finish_reason: str | None,
    ) -> None:
        def read_count(field: str) -> int:
            value = usage.get(field) if isinstance(usage, dict) else getattr(usage, field, None)
            try:
                return max(0, int(value)) if value is not None else 0
            except (TypeError, ValueError):
                return 0

        prompt_tokens = read_count("prompt_tokens")
        completion_tokens = read_count("completion_tokens")
        total_tokens = read_count("total_tokens")
        missing = int(usage is None)
        truncated = int(str(finish_reason).casefold() in {
            "length", "max_tokens", "max_output_tokens",
        })
        now = datetime.now(pytz.UTC).strftime("%Y-%m-%d %H:%M:%S")
        try:
            async with self._connection_factory() as connection:
                await connection.execute(
                    "INSERT INTO ai_token_usage_daily "
                    "(usage_date, feature, model, request_count, prompt_tokens, "
                    "completion_tokens, total_tokens, usage_missing_count, "
                    "truncated_count, updated_at) "
                    "VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(usage_date, feature, model) DO UPDATE SET "
                    "request_count = request_count + 1, "
                    "prompt_tokens = prompt_tokens + excluded.prompt_tokens, "
                    "completion_tokens = completion_tokens + excluded.completion_tokens, "
                    "total_tokens = total_tokens + excluded.total_tokens, "
                    "usage_missing_count = usage_missing_count + excluded.usage_missing_count, "
                    "truncated_count = truncated_count + excluded.truncated_count, "
                    "updated_at = excluded.updated_at",
                    (
                        self._today(), feature, model, prompt_tokens,
                        completion_tokens, total_tokens, missing, truncated, now,
                    ),
                )
                await connection.commit()
        except Exception as exc:
            logger.warning(
                "web AI token telemetry failed error_type=%s",
                type(exc).__name__,
            )


__all__ = ["SQLiteAIUsageRepository"]
