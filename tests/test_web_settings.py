# tests/test_web_settings.py

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_web.settings import WebSettings


def test_web_settings_use_repo_defaults_and_share_existing_database_paths(tmp_path):
    settings = WebSettings.from_env(project_root=tmp_path, environ={})

    assert settings.project_root == tmp_path.resolve()
    assert settings.data_dir == (tmp_path / "data").resolve()
    assert settings.equipment_db_path == (tmp_path / "medical_device.db").resolve()
    assert settings.users_db_path == (tmp_path / "users.db").resolve()
    assert settings.docs_enabled is True
    assert settings.telegram_bot_username is None
    assert settings.cookie_secure is True
    assert settings.auth_link_ttl_seconds == 300
    assert settings.session_ttl_seconds == 604800


def test_web_specific_environment_overrides_bot_database_paths(tmp_path):
    absolute_users_path = tmp_path / "external" / "users.db"
    settings = WebSettings.from_env(
        project_root=tmp_path,
        environ={
            "WEB_DATA_DIR": "web-data",
            "WEB_EQUIPMENT_DB_PATH": "db/equipment.sqlite",
            "WEB_USERS_DB_PATH": str(absolute_users_path),
            "WEB_DOCS_ENABLED": "false",
            "WEB_TELEGRAM_BOT_USERNAME": "@studentsbme_bot",
            "WEB_COOKIE_SECURE": "false",
            "WEB_AUTH_LINK_TTL_SECONDS": "180",
            "WEB_SESSION_TTL_SECONDS": "86400",
        },
    )

    assert settings.data_dir == (tmp_path / "web-data").resolve()
    assert settings.equipment_db_path == (tmp_path / "db" / "equipment.sqlite").resolve()
    assert settings.users_db_path == absolute_users_path.resolve()
    assert settings.docs_enabled is False
    assert settings.telegram_bot_username == "studentsbme_bot"
    assert settings.cookie_secure is False
    assert settings.auth_link_ttl_seconds == 180
    assert settings.session_ttl_seconds == 86400


def test_web_settings_fall_back_to_existing_bot_environment_variable_names(tmp_path):
    settings = WebSettings.from_env(
        project_root=tmp_path,
        environ={
            "DATA_DIR": "shared-data",
            "EQUIPMENT_DB_PATH": "shared/equipment.db",
            "USERS_DB_PATH": "shared/users.db",
        },
    )

    assert settings.data_dir == (tmp_path / "shared-data").resolve()
    assert settings.equipment_db_path == (tmp_path / "shared" / "equipment.db").resolve()
    assert settings.users_db_path == (tmp_path / "shared" / "users.db").resolve()


def test_web_auth_ttl_settings_reject_unsafe_ranges(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="WEB_AUTH_LINK_TTL_SECONDS"):
        WebSettings.from_env(
            project_root=tmp_path,
            environ={"WEB_AUTH_LINK_TTL_SECONDS": "5"},
        )
    with pytest.raises(ValueError, match="WEB_SESSION_TTL_SECONDS"):
        WebSettings.from_env(
            project_root=tmp_path,
            environ={"WEB_SESSION_TTL_SECONDS": "99999999"},
        )
