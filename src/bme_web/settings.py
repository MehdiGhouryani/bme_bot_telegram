# src/bme_web/settings.py
#
# Web configuration is intentionally separate from bme_bot.config.
# Shared database paths can reuse the bot's environment variables, while
# WEB_* overrides allow independent deployment configuration.

from __future__ import annotations

import os
from dataclasses import dataclass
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
    telegram_bot_username: str | None = None
    cookie_secure: bool = True
    auth_link_ttl_seconds: int = 300
    session_ttl_seconds: int = 604800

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
        return cls(
            project_root=root,
            data_dir=data_dir,
            equipment_db_path=equipment_db_path,
            users_db_path=users_db_path,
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
        )


__all__ = ["WebSettings"]
