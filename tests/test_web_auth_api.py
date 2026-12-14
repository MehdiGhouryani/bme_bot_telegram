# tests/test_web_auth_api.py

import asyncio
import sqlite3
import time
import sys
from pathlib import Path
from dataclasses import replace
from urllib.parse import parse_qs, urlparse

import aiosqlite
import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_web.app import create_app
from bme_web.migrations import WEB_AUTH_MIGRATIONS
from bme_web.settings import WebSettings
from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner
from studentsbme.infrastructure.sqlite_web_auth_repository import SQLiteWebAuthRepository
from studentsbme.application.web_auth import WebAuthService


def prepare_auth_database(path: Path, *, user_id: int = 42):
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE users (user_id INTEGER PRIMARY KEY, is_banned INTEGER NOT NULL DEFAULT 0)"
    )
    connection.execute(
        "INSERT INTO users (user_id, is_banned) VALUES (?, 0)",
        (user_id,),
    )
    connection.commit()
    connection.close()

    runner = SQLiteMigrationRunner(
        lambda: aiosqlite.connect(path, timeout=10),
        WEB_AUTH_MIGRATIONS,
        history_table="web_schema_migrations",
    )
    asyncio.run(runner.apply_pending())


def make_auth_settings(tmp_path):
    data_dir = PROJECT_ROOT / "data"
    equipment_db = tmp_path / "medical_device.db"
    connection = sqlite3.connect(equipment_db)
    connection.execute(
        """CREATE TABLE information (
            name TEXT,
            photo BLOB,
            definition TEXT,
            types TEXT,
            structure TEXT,
            operation TEXT,
            related_technologies TEXT,
            advantages_disadvantages TEXT,
            safety TEXT
        )"""
    )
    connection.execute(
        "INSERT INTO information (name, photo, definition) VALUES (?, ?, ?)",
        ("xray", b"\xff\xd8\xffjpeg", "X-ray imaging equipment"),
    )
    connection.commit()
    connection.close()

    users_db = tmp_path / "users.db"
    prepare_auth_database(users_db)
    return WebSettings(
        project_root=tmp_path,
        data_dir=data_dir,
        equipment_db_path=equipment_db,
        users_db_path=users_db,
        docs_enabled=False,
        telegram_bot_username="studentsbme_bot",
        cookie_secure=False,
        auth_link_ttl_seconds=300,
        session_ttl_seconds=7200,
    )


def test_telegram_link_flow_sets_http_only_cookie_and_supports_logout(tmp_path):
    settings = make_auth_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        started = client.post(
            "/api/v1/auth/telegram/link/start",
            headers={"Origin": "http://testserver"},
        )
        assert started.status_code == 200
        payload = started.json()
        assert payload["deep_link"].startswith("https://t.me/studentsbme_bot?start=link_")
        assert payload["request_id"]

        token = parse_qs(urlparse(payload["deep_link"]).query)["start"][0][len("link_"):]
        repository = SQLiteWebAuthRepository(
            lambda: aiosqlite.connect(settings.users_db_path, timeout=10)
        )
        auth_service = WebAuthService(repository, bot_username="studentsbme_bot")
        consumed = asyncio.run(auth_service.consume_link_token(token, 42, now=int(time.time())))
        assert consumed is True

        status = client.get(
            "/api/v1/auth/telegram/link/status",
            params={"request_id": payload["request_id"]},
        )
        assert status.json() == {"status": "linked"}

        completed = client.post(
            "/api/v1/auth/telegram/link/complete",
            json={"request_id": payload["request_id"]},
            headers={"Origin": "http://testserver"},
        )
        assert completed.status_code == 200
        assert completed.json()["user_id"] == 42
        cookie = completed.headers["set-cookie"].lower()
        assert "httponly" in cookie
        assert "samesite=lax" in cookie
        assert "secure" not in cookie
        assert "session_token" not in completed.text

        current = client.get("/api/v1/auth/me")
        assert current.status_code == 200
        assert current.json()["user_id"] == 42

        logout = client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "http://testserver"},
        )
        assert logout.status_code == 200
        assert logout.json() == {"ok": True}
        assert client.get("/api/v1/auth/me").status_code == 401


def test_banned_user_session_is_rejected_and_cookie_is_cleared(tmp_path):
    settings = make_auth_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        started = client.post(
            "/api/v1/auth/telegram/link/start",
            headers={"Origin": "http://testserver"},
        ).json()
        token = parse_qs(urlparse(started["deep_link"]).query)["start"][0][len("link_"):]
        repository = SQLiteWebAuthRepository(
            lambda: aiosqlite.connect(settings.users_db_path, timeout=10)
        )
        auth_service = WebAuthService(repository, bot_username="studentsbme_bot")
        assert asyncio.run(auth_service.consume_link_token(token, 42, now=int(time.time())))

        completed = client.post(
            "/api/v1/auth/telegram/link/complete",
            json={"request_id": started["request_id"]},
            headers={"Origin": "http://testserver"},
        )
        assert completed.status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 200

        connection = sqlite3.connect(settings.users_db_path)
        connection.execute("UPDATE users SET is_banned = 1 WHERE user_id = 42")
        connection.commit()
        connection.close()

        rejected = client.get("/api/v1/auth/me")
        assert rejected.status_code == 401
        assert "max-age=0" in rejected.headers.get("set-cookie", "").lower()


def test_auth_post_endpoints_reject_cross_origin_requests(tmp_path):
    settings = make_auth_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/v1/auth/telegram/link/start",
            headers={"Origin": "https://attacker.example"},
        )
        assert response.status_code == 403


def test_auth_endpoints_are_disabled_until_bot_user_and_web_schema_exist(tmp_path):
    settings = replace(make_auth_settings(tmp_path), telegram_bot_username=None)
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/v1/auth/telegram/link/start",
            headers={"Origin": "http://testserver"},
        )
        assert response.status_code == 503


def test_link_completion_rejects_unconfirmed_request(tmp_path):
    settings = make_auth_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/v1/auth/telegram/link/complete",
            json={"request_id": "A" * 43},
            headers={"Origin": "http://testserver"},
        )
        assert response.status_code == 409


def test_auth_request_model_rejects_malformed_request_id(tmp_path):
    settings = make_auth_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/v1/auth/telegram/link/complete",
            json={"request_id": "not-a-token"},
            headers={"Origin": "http://testserver"},
        )
        assert response.status_code == 422
