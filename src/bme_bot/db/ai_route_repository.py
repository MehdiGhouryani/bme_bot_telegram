"""Persistence helpers for AI route configuration and model priority."""

from __future__ import annotations

from datetime import datetime, timezone

from . import app_connection


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _route_dict(row) -> dict:
    item = dict(zip(
        ("route_key", "enabled", "timeout_seconds", "include_legacy_fallback", "updated_at"),
        row,
    ))
    item["enabled"] = bool(item["enabled"])
    item["include_legacy_fallback"] = bool(item["include_legacy_fallback"])
    return item


async def get_route(route_key: str) -> dict | None:
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            """SELECT route_key, enabled, timeout_seconds, include_legacy_fallback, updated_at
               FROM ai_routes WHERE route_key = ?""",
            (route_key,),
        ) as cursor:
            row = await cursor.fetchone()
    return _route_dict(row) if row else None


async def list_routes() -> list[dict]:
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            """SELECT route_key, enabled, timeout_seconds, include_legacy_fallback, updated_at
               FROM ai_routes ORDER BY route_key"""
        ) as cursor:
            rows = await cursor.fetchall()
    return [_route_dict(row) for row in rows]


async def set_route_options(
    route_key: str,
    *,
    enabled: bool,
    timeout_seconds: int,
    include_legacy_fallback: bool,
) -> bool:
    if not isinstance(enabled, bool) or not isinstance(include_legacy_fallback, bool):
        raise ValueError("route flags must be booleans")
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= 900:
        raise ValueError("timeout_seconds must be an integer between 1 and 900")
    async with app_connection.get_connection() as conn:
        cursor = await conn.execute(
            """UPDATE ai_routes
               SET enabled = ?, timeout_seconds = ?, include_legacy_fallback = ?, updated_at = ?
               WHERE route_key = ?""",
            (
                int(enabled), timeout_seconds,
                int(include_legacy_fallback), _now_utc(), route_key,
            ),
        )
        await conn.commit()
        return cursor.rowcount > 0


async def list_route_models(
    route_key: str,
    *,
    include_disabled: bool = True,
    capability: str = "chat",
) -> list[dict]:
    capability_column = {"chat": "supports_chat", "vision": "supports_vision", "audio": "supports_audio_input"}.get(capability)
    if capability_column is None:
        raise ValueError("capability must be 'chat', 'vision' or 'audio'")
    sql = """SELECT
                 arm.route_key, arm.model_id, arm.priority, arm.enabled AS route_model_enabled,
                 m.external_model_id, m.display_name AS model_display_name,
                 m.enabled AS model_enabled, m.supports_chat, m.supports_vision, m.supports_audio_input,
                 p.id AS provider_id, p.display_name AS provider_display_name,
                 p.enabled AS provider_enabled, p.provider_kind, p.protocol
             FROM ai_route_models arm
             JOIN ai_models m ON m.id = arm.model_id
             JOIN ai_providers p ON p.id = m.provider_id
             WHERE arm.route_key = ?"""
    params: list = [route_key]
    if not include_disabled:
        sql += f" AND arm.enabled = 1 AND m.enabled = 1 AND p.enabled = 1 AND m.{capability_column} = 1"
    sql += " ORDER BY arm.priority ASC"
    async with app_connection.get_connection() as conn:
        async with conn.execute(sql, tuple(params)) as cursor:
            rows = await cursor.fetchall()
    columns = (
        "route_key", "model_id", "priority", "route_model_enabled",
        "external_model_id", "model_display_name", "model_enabled", "supports_chat", "supports_vision", "supports_audio_input",
        "provider_id", "provider_display_name", "provider_enabled", "provider_kind", "protocol",
    )
    items = [dict(zip(columns, row)) for row in rows]
    for item in items:
        for key in ("route_model_enabled", "model_enabled", "supports_chat", "supports_vision", "supports_audio_input", "provider_enabled"):
            item[key] = bool(item[key])
    return items


async def replace_route_models(route_key: str, models: list[dict]) -> None:
    """Atomically replace route order; caller supplies model_id/priority/enabled."""
    if not isinstance(models, list):
        raise ValueError("models must be a list")
    normalized = []
    seen_models = set()
    seen_priorities = set()
    for item in models:
        if not isinstance(item, dict):
            raise ValueError("each route model must be an object")
        model_id = item.get("model_id")
        priority = item.get("priority")
        enabled = item.get("enabled", True)
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError("model_id is required")
        if isinstance(priority, bool) or not isinstance(priority, int) or priority < 0:
            raise ValueError("priority must be a non-negative integer")
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        if model_id in seen_models or priority in seen_priorities:
            raise ValueError("model IDs and priority values must be unique within a route")
        seen_models.add(model_id)
        seen_priorities.add(priority)
        normalized.append((route_key, model_id, priority, int(enabled)))
    if len(normalized) > 20:
        raise ValueError("a route cannot contain more than 20 models")

    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            async with conn.execute(
                "SELECT 1 FROM ai_routes WHERE route_key = ?",
                (route_key,),
            ) as cursor:
                if await cursor.fetchone() is None:
                    raise KeyError(f"unknown AI route: {route_key}")
            if normalized:
                model_ids = tuple(item[1] for item in normalized)
                placeholders = ",".join("?" for _ in model_ids)
                async with conn.execute(
                    f"SELECT COUNT(*) FROM ai_models WHERE id IN ({placeholders})",
                    model_ids,
                ) as cursor:
                    found = (await cursor.fetchone())[0]
                if found != len(model_ids):
                    raise ValueError("one or more route models do not exist")
            await conn.execute("DELETE FROM ai_route_models WHERE route_key = ?", (route_key,))
            if normalized:
                await conn.executemany(
                    """INSERT INTO ai_route_models
                       (route_key, model_id, priority, enabled) VALUES (?, ?, ?, ?)""",
                    normalized,
                )
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise
