"""Store sanitized connection-test outcomes without request or credential data."""

from __future__ import annotations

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


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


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
    """Persist only allowlisted error categories and display-name snapshots."""
    if not isinstance(provider_name, str) or not provider_name.strip():
        raise ValueError("provider_name is required")
    if not isinstance(model_name, str) or not model_name.strip():
        raise ValueError("model_name is required")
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

    item_id = uuid.uuid4().hex
    tested_at = _now_utc()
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
                tested_at, latency_ms, success, error_category, initiated_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
                      error_category, initiated_by
               FROM ai_provider_test_runs WHERE id = ?""",
            (item_id,),
        ) as cursor:
            row = await cursor.fetchone()
    return _test_run_dict(row)


def _test_run_dict(row) -> dict:
    item = dict(zip(
        (
            "id", "provider_id", "model_id", "provider_name", "model_name",
            "tested_at", "latency_ms", "success", "error_category", "initiated_by",
        ),
        row,
    ))
    item["success"] = bool(item["success"])
    return item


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
                    error_category, initiated_by
             FROM ai_provider_test_runs"""
    params: list = []
    if provider_id is not None:
        sql += " WHERE provider_id = ?"
        params.append(provider_id)
    sql += " ORDER BY tested_at DESC, id DESC LIMIT ?"
    params.append(limit)
    async with app_connection.get_connection() as conn:
        async with conn.execute(sql, tuple(params)) as cursor:
            rows = await cursor.fetchall()
    return [_test_run_dict(row) for row in rows]
