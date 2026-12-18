# src/bme_web/settings.py
#
# Web configuration is intentionally separate from bme_bot.config.
# Shared database paths can reuse the bot's environment variables, while
# WEB_* overrides allow independent deployment configuration.

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv


def _resolve_path(raw_value: str | None, *, default: Path, root: Path) -> Path:
    value = Path(raw_value).expanduser() if raw_value else default
    if not value.is_absolute():
        value = root / value
    return value.resolve()


def _as_bool(value: str | None, *, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(
    value: str | None,
    *,
    default: int,
    minimum: int,
    maximum: int,
    name: str,
) -> int:
    if value is None:
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= parsed <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return parsed


@dataclass(frozen=True, slots=True)
class WebSettings:
    project_root: Path
    data_dir: Path
    equipment_db_path: Path
    users_db_path: Path
    docs_enabled: bool
    equipment_backup_dir: Path = Path("backups/equipment")
    equipment_backup_keep: int = 5
    telegram_bot_username: str | None = None
    cookie_secure: bool = True
    auth_link_ttl_seconds: int = 300
    session_ttl_seconds: int = 604800
    ai_primary_model: str = "gemini/gemini-3.6-flash"
    ai_fallback_models: tuple[str, ...] = (
        "groq/openai/gpt-oss-120b",
        "groq/qwen/qwen3.8-27b",
        "openrouter/meta-llama/llama-3.3-70b-instruct:free",
    )
    gemini_api_key: str | None = field(default=None, repr=False)
    groq_api_key: str | None = field(default=None, repr=False)
    openrouter_api_key: str | None = field(default=None, repr=False)
    ai_request_timeout_seconds: int = 60
    ai_chain_timeout_seconds: int = 240
    ai_default_max_output_tokens: int = 600
    ai_max_output_tokens_cap: int = 4096
    admin_ids: tuple[str, ...] = ()
    main_admin_id: str | None = None
    daily_backup_dir: Path | None = None
    ai_concurrency: int = 8
    broadcast_enabled: bool = False
    maintenance_uploads: bool = False
    telegram_bot_token: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(
        cls,
        *,
        project_root: Path | None = None,
        environ: Mapping[str, str] | None = None,
    ) -> WebSettings:
        root = Path(project_root or Path(__file__).resolve().parents[2]).resolve()
        if environ is None:
            load_dotenv(dotenv_path=root / ".env", override=False)
            source: Mapping[str, str] = os.environ
        else:
            source = environ

        data_dir = _resolve_path(
            source.get("WEB_DATA_DIR") or source.get("DATA_DIR"),
            default=Path("data"),
            root=root,
        )
        equipment_db_path = _resolve_path(
            source.get("WEB_EQUIPMENT_DB_PATH") or source.get("EQUIPMENT_DB_PATH"),
            default=Path("medical_device.db"),
            root=root,
        )
        users_db_path = _resolve_path(
            source.get("WEB_USERS_DB_PATH") or source.get("USERS_DB_PATH"),
            default=Path("users.db"),
            root=root,
        )
        equipment_backup_dir = _resolve_path(
            source.get("WEB_EQUIPMENT_BACKUP_DIR") or source.get("EQUIPMENT_BACKUP_DIR"),
            default=Path("backups/equipment"),
            root=root,
        )
        fallback_models = tuple(
            model.strip()
            for model in source.get(
                "AI_FALLBACK_MODELS",
                "groq/openai/gpt-oss-120b,groq/qwen/qwen3.8-27b,"
                "openrouter/meta-llama/llama-3.3-70b-instruct:free",
            ).split(",")
            if model.strip()
        )
        request_timeout = _as_int(
            source.get("AI_REQUEST_TIMEOUT_SECONDS"),
            default=60,
            minimum=1,
            maximum=300,
            name="AI_REQUEST_TIMEOUT_SECONDS",
        )
        chain_timeout = _as_int(
            source.get("AI_CHAIN_TIMEOUT_SECONDS"),
            default=240,
            minimum=request_timeout,
            maximum=900,
            name="AI_CHAIN_TIMEOUT_SECONDS",
        )
        output_token_cap = _as_int(
            source.get("AI_MAX_OUTPUT_TOKENS_CAP"),
            default=4096,
            minimum=512,
            maximum=8192,
            name="AI_MAX_OUTPUT_TOKENS_CAP",
        )
        static_admin_ids = tuple(
            admin_id.strip()
            for admin_id in source.get("ADMIN_CHAT_ID", "").split(",")
            if admin_id.strip()
        )

        return cls(
            project_root=root,
            daily_backup_dir=_resolve_path(source.get("BACKUP_DIR"), default=Path("backups"), root=root) / "daily",
            ai_concurrency=max(1, min(128, int(source.get("WEB_AI_CONCURRENCY") or 8))),
            broadcast_enabled=source.get("BME_WEB_BROADCAST") == "1",
            maintenance_uploads=source.get("BME_MAINTENANCE_UPLOADS") == "1",
            data_dir=data_dir,
            equipment_db_path=equipment_db_path,
            users_db_path=users_db_path,
            equipment_backup_dir=equipment_backup_dir,
            equipment_backup_keep=_as_int(
                source.get("WEB_EQUIPMENT_BACKUP_KEEP"),
                default=5,
                minimum=1,
                maximum=100,
                name="WEB_EQUIPMENT_BACKUP_KEEP",
            ),
            docs_enabled=_as_bool(source.get("WEB_DOCS_ENABLED"), default=True),
            telegram_bot_username=(
                source.get("WEB_TELEGRAM_BOT_USERNAME", "").strip().lstrip("@") or None
            ),
            cookie_secure=_as_bool(source.get("WEB_COOKIE_SECURE"), default=True),
            auth_link_ttl_seconds=_as_int(
                source.get("WEB_AUTH_LINK_TTL_SECONDS"),
                default=300,
                minimum=60,
                maximum=900,
                name="WEB_AUTH_LINK_TTL_SECONDS",
            ),
            session_ttl_seconds=_as_int(
                source.get("WEB_SESSION_TTL_SECONDS"),
                default=604800,
                minimum=3600,
                maximum=2592000,
                name="WEB_SESSION_TTL_SECONDS",
            ),
            ai_primary_model=(
                source.get("AI_PRIMARY_MODEL", "gemini/gemini-3.6-flash").strip()
                or "gemini/gemini-3.6-flash"
            ),
            ai_fallback_models=fallback_models,
            gemini_api_key=source.get("GEMINI_API_KEY"),
            groq_api_key=source.get("GROQ_API_KEY"),
            openrouter_api_key=source.get("OPENROUTER_API_KEY"),
            ai_request_timeout_seconds=request_timeout,
            ai_chain_timeout_seconds=chain_timeout,
            ai_default_max_output_tokens=min(
                _as_int(
                    source.get("AI_DEFAULT_MAX_OUTPUT_TOKENS"),
                    default=600,
                    minimum=128,
                    maximum=8192,
                    name="AI_DEFAULT_MAX_OUTPUT_TOKENS",
                ),
                output_token_cap,
            ),
            ai_max_output_tokens_cap=output_token_cap,
            admin_ids=static_admin_ids,
            telegram_bot_token=source.get("Token") or None,
            main_admin_id=source.get("MAIN_ADMIN_CHAT_ID") or (
                static_admin_ids[0] if static_admin_ids else None
            ),
        )


__all__ = ["WebSettings"]
