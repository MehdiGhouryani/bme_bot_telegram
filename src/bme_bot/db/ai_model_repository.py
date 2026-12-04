"""Persistence helpers for models registered against an AI provider."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from . import app_connection

_COLUMNS = (
    "id, provider_id, external_model_id, display_name, enabled, supports_chat, "
    "supports_vision, supports_audio_input, max_output_tokens, created_at, updated_at"
)


class ModelProviderNotReady(ValueError):
    """Raised when enabling a model whose provider connection is not active."""


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _required_text(value: str, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.strip()
    if not value or len(value) > maximum:
        raise ValueError(f"{field} must contain between 1 and {maximum} characters")
    return value


def _validate_capability_flags(*values: bool) -> None:
    if any(not isinstance(value, bool) for value in values):
        raise ValueError("model capability flags must be booleans")


def _validate_max_output_tokens(value: int | None) -> None:
    if value is not None and (
        isinstance(value, bool) or not isinstance(value, int) or value < 1
    ):
        raise ValueError("max_output_tokens must be a positive integer or None")


def _model_dict(row) -> dict:
    item = dict(zip(
        (
            "id", "provider_id", "external_model_id", "display_name", "enabled",
            "supports_chat", "supports_vision", "supports_audio_input",
            "max_output_tokens", "created_at", "updated_at",
        ),
        row,
    ))
    for key in ("enabled", "supports_chat", "supports_vision", "supports_audio_input"):
        item[key] = bool(item[key])
    return item


async def create_model(
    provider_id: str,
    *,
    external_model_id: str,
    display_name: str,
    supports_chat: bool = True,
    supports_vision: bool = False,
    supports_audio_input: bool = False,
    max_output_tokens: int | None = None,
) -> dict:
    external_model_id = _required_text(external_model_id, "external_model_id", 200)
    display_name = _required_text(display_name, "display_name", 100)
    _validate_capability_flags(supports_chat, supports_vision, supports_audio_input)
    _validate_max_output_tokens(max_output_tokens)

    model_id = uuid.uuid4().hex
    now = _now_utc()
    async with app_connection.get_connection() as conn:
        await conn.execute(
            """INSERT INTO ai_models
               (id, provider_id, external_model_id, display_name, enabled,
                supports_chat, supports_vision, supports_audio_input,
                max_output_tokens, created_at, updated_at)
               VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)""",
            (
                model_id, provider_id, external_model_id, display_name,
                int(bool(supports_chat)), int(bool(supports_vision)),
                int(bool(supports_audio_input)), max_output_tokens, now, now,
            ),
        )
        await conn.commit()
        async with conn.execute(
            f"SELECT {_COLUMNS} FROM ai_models WHERE id = ?",
            (model_id,),
        ) as cursor:
            row = await cursor.fetchone()
    return _model_dict(row)


async def get_model(model_id: str) -> dict | None:
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            f"SELECT {_COLUMNS} FROM ai_models WHERE id = ?",
            (model_id,),
        ) as cursor:
            row = await cursor.fetchone()
    return _model_dict(row) if row else None


async def list_models(
    *,
    provider_id: str | None = None,
    include_disabled: bool = True,
) -> list[dict]:
    clauses = []
    params: list = []
    if provider_id is not None:
        clauses.append("provider_id = ?")
        params.append(provider_id)
    if not include_disabled:
        clauses.append("enabled = 1")
    sql = f"SELECT {_COLUMNS} FROM ai_models"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY display_name COLLATE NOCASE, external_model_id"
    async with app_connection.get_connection() as conn:
        async with conn.execute(sql, tuple(params)) as cursor:
            rows = await cursor.fetchall()
    return [_model_dict(row) for row in rows]


async def update_model_details(
    model_id: str,
    *,
    display_name: str,
    supports_chat: bool,
    supports_vision: bool,
    supports_audio_input: bool,
    max_output_tokens: int | None,
) -> bool:
    display_name = _required_text(display_name, "display_name", 100)
    _validate_capability_flags(supports_chat, supports_vision, supports_audio_input)
    _validate_max_output_tokens(max_output_tokens)
    async with app_connection.get_connection() as conn:
        cursor = await conn.execute(
            """UPDATE ai_models SET display_name = ?, supports_chat = ?,
                      supports_vision = ?, supports_audio_input = ?,
                      max_output_tokens = ?, updated_at = ?
               WHERE id = ?""",
            (
                display_name, int(bool(supports_chat)), int(bool(supports_vision)),
                int(bool(supports_audio_input)), max_output_tokens,
                _now_utc(), model_id,
            ),
        )
        await conn.commit()
        return cursor.rowcount > 0


async def set_model_enabled(model_id: str, enabled: bool) -> bool:
    """Enable a model only when its provider and credential are currently usable."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a boolean")
    async with app_connection.get_connection() as conn:
        await conn.execute("BEGIN IMMEDIATE")
        try:
            if enabled:
                async with conn.execute(
                    """SELECT m.provider_id, p.enabled, p.secret_ciphertext,
                              p.secret_nonce, p.secret_key_version, p.secret_fingerprint
                       FROM ai_models m
                       JOIN ai_providers p ON p.id = m.provider_id
                       WHERE m.id = ?""",
                    (model_id,),
                ) as cursor:
                    provider = await cursor.fetchone()
                if provider is None:
                    await conn.rollback()
                    return False
                if not provider[1] or provider[2] is None:
                    raise ModelProviderNotReady(
                        "provider is disabled or has no stored credential"
                    )
                from ..services.ai_secret_store import _decrypt_provider_credential_record

                _decrypt_provider_credential_record(provider[0], tuple(provider[2:]))
            cursor = await conn.execute(
                "UPDATE ai_models SET enabled = ?, updated_at = ? WHERE id = ?",
                (int(enabled), _now_utc(), model_id),
            )
            await conn.commit()
            return cursor.rowcount > 0
        except BaseException:
            await conn.rollback()
            raise
