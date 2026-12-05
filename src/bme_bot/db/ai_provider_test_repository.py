"""Store sanitized Provider connection-test runs with atomic per-provider cooldowns."""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone

from . import app_connection

_ALLOWED_ERROR_CATEGORIES = {
    "auth_error",
    "model_not_found",
    "rate_limited",
    "timeout",
    "network_error",
    "provider_error",
    "invalid_response",
    "secret_unavailable",
}


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec="microseconds")


def _parse_timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _validate_outcome(
    *,
    success: bool,
    latency_ms: int | None,
    error_category: str | None,
) -> None:
    if not isinstance(success, bool):
        raise ValueError("success must be a boolean")
    if latency_ms is not None and (
        isinstance(latency_ms, bool) or not isinstance(latency_ms, int) or latency_ms < 0
    ):
        raise ValueError("latency_ms must be a non-negative integer or None")
    if success:
        if error_category is not None:
            raise ValueError("successful test runs cannot have an error category")
    elif error_category not in _ALLOWED_ERROR_CATEGORIES:
        raise ValueError("failed test runs require an allowlisted error category")


def _test_run_dict(row) -> dict:
    item = dict(zip(
        (
            "id", "provider_id", "model_id", "provider_name", "model_name",
            "tested_at", "latency_ms", "success", "error_category", "initiated_by",
            "status",
        ),
        row,
    ))
    item["success"] = bool(item["success"])
    return item


async def claim_test_run(
    *,
    provider_id: str,
    model_id: str,
    provider_name: str,
    model_name: str,
    initiated_by: int,
    cooldown_seconds: int = 60,
) -> dict:
    """Atomically reserve a Provider test, enforcing cross-process cooldown.

    A pending row is inserted under BEGIN IMMEDIATE before any external request.
    A crashed task remains visible as pending but stops blocking after cooldown.
    The placeholder error category is never exposed by list_test_runs().
    """
    if not isinstance(provider_id, str) or not provider_id.strip():
        raise ValueError("provider_id is required")
    if not isinstance(model_id, str) or not model_id.strip():
        raise ValueError("model_id is required")
    if not isinstance(provider_name, str) or not provider_name.strip():
        raise ValueError("provider_name is required")
    if not isinstance(model_name, str) or not model_name.strip():
        raise ValueError("model_name is required")
    if isinstance(initiated_by, bool) or not isinstance(initiated_by, int):
        raise ValueError("initiated_by must be an integer")
    if (
        isinstance(cooldown_seconds, bool)
        or not isinstance(cooldown_seconds, int)
        or not 1 <= cooldown_seconds <= 3600
    ):
        raise ValueError("cooldown_seconds must be between 1 and 3600")

    now = _now_utc()
    tested_at = _timestamp(now)
    item_id = uuid.uuid4().hex

    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            async with conn.execute(
                "SELECT provider_id FROM ai_models WHERE id = ?",
                (model_id,),
            ) as cursor:
                model = await cursor.fetchone()
            if model is None:
                raise ValueError("model_id does not exist")
            if model[0] != provider_id:
                raise ValueError("model_id does not belong to provider_id")

            async with conn.execute(
                """SELECT tested_at FROM ai_provider_test_runs
                   WHERE provider_id = ?
                   ORDER BY julianday(tested_at) DESC, id DESC
                   LIMIT 1""",
                (provider_id,),
            ) as cursor:
                latest = await cursor.fetchone()

            if latest is not None:
                previous = _parse_timestamp(latest[0])
                if previous is not None:
                    elapsed = max(0.0, (now - previous).total_seconds())
                    remaining = cooldown_seconds - elapsed
                    if remaining > 0:
                        await conn.rollback()
                        return {
                            "claimed": False,
                            "run_id": None,
                            "retry_after_seconds": max(1, math.ceil(remaining)),
                        }

            await conn.execute(
                """INSERT INTO ai_provider_test_runs
                   (id, provider_id, model_id, provider_name_snapshot, model_name_snapshot,
                    tested_at, latency_ms, success, error_category, initiated_by, status)
                   VALUES (?, ?, ?, ?, ?, ?, NULL, 0, 'provider_error', ?, 'pending')""",
                (
                    item_id,
                    provider_id,
                    model_id,
                    provider_name.strip()[:80],
                    model_name.strip()[:100],
                    tested_at,
                    initiated_by,
                ),
            )
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise

    return {
        "claimed": True,
        "run_id": item_id,
        "retry_after_seconds": 0,
    }


async def finish_test_run(
    run_id: str,
    *,
    success: bool,
    latency_ms: int | None = None,
    error_category: str | None = None,
) -> bool:
    """Complete one pending reservation using only allowlisted result fields."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id is required")
    _validate_outcome(
        success=success,
        latency_ms=latency_ms,
        error_category=error_category,
    )
    async with app_connection.get_connection() as conn:
        cursor = await conn.execute(
            """UPDATE ai_provider_test_runs
               SET success = ?, latency_ms = ?, error_category = ?,
                   status = 'completed'
               WHERE id = ? AND status = 'pending'""",
            (int(success), latency_ms, error_category, run_id),
        )
        await conn.commit()
        return cursor.rowcount == 1


async def record_test_run(
    *,
    provider_id: str | None,
    model_id: str | None,
    provider_name: str,
    model_name: str,
    success: bool,
    initiated_by: int,
    latency_ms: int | None = None,
    error_category: str | None = None,
) -> dict:
    """Persist a completed, sanitized connection-test outcome."""
    if not isinstance(provider_name, str) or not provider_name.strip():
        raise ValueError("provider_name is required")
    if not isinstance(model_name, str) or not model_name.strip():
        raise ValueError("model_name is required")
    _validate_outcome(
        success=success,
        latency_ms=latency_ms,
        error_category=error_category,
    )

    item_id = uuid.uuid4().hex
    tested_at = _timestamp(_now_utc())
    async with app_connection.get_connection() as conn:
        if model_id is not None:
            async with conn.execute(
                "SELECT provider_id FROM ai_models WHERE id = ?",
                (model_id,),
            ) as cursor:
                model = await cursor.fetchone()
            if model is None:
                raise ValueError("model_id does not exist")
            if provider_id is not None and model[0] != provider_id:
                raise ValueError("model_id does not belong to provider_id")
            if provider_id is None:
                provider_id = model[0]
        await conn.execute(
            """INSERT INTO ai_provider_test_runs
               (id, provider_id, model_id, provider_name_snapshot, model_name_snapshot,
                tested_at, latency_ms, success, error_category, initiated_by, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed')""",
            (
                item_id, provider_id, model_id, provider_name.strip()[:80],
                model_name.strip()[:100], tested_at, latency_ms,
                int(success), error_category, int(initiated_by),
            ),
        )
        await conn.commit()
        async with conn.execute(
            """SELECT id, provider_id, model_id, provider_name_snapshot,
                      model_name_snapshot, tested_at, latency_ms, success,
                      error_category, initiated_by, status
               FROM ai_provider_test_runs WHERE id = ?""",
            (item_id,),
        ) as cursor:
            row = await cursor.fetchone()
    return _test_run_dict(row)


async def list_test_runs(
    *,
    provider_id: str | None = None,
    limit: int = 20,
) -> list[dict]:
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValueError("limit must be an integer")
    limit = max(1, min(limit, 100))
    sql = """SELECT id, provider_id, model_id, provider_name_snapshot,
                    model_name_snapshot, tested_at, latency_ms, success,
                    error_category, initiated_by, status
             FROM ai_provider_test_runs WHERE status = 'completed'"""
    params: list = []
    if provider_id is not None:
        sql += " AND provider_id = ?"
        params.append(provider_id)
    sql += " ORDER BY julianday(tested_at) DESC, id DESC LIMIT ?"
    params.append(limit)
    async with app_connection.get_connection() as conn:
        async with conn.execute(sql, tuple(params)) as cursor:
            rows = await cursor.fetchall()
    return [_test_run_dict(row) for row in rows]
