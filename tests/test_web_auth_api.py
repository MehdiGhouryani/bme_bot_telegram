# tests/test_web_auth_api.py

import asyncio
import gzip
import hashlib
import hmac
import json
import os
import subprocess
import sqlite3
import time
import sys
from pathlib import Path
from dataclasses import replace
from urllib.parse import parse_qs, urlencode, urlparse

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
from studentsbme.infrastructure.sqlite_ai_usage_repository import SQLiteAIUsageRepository
from studentsbme.application.web_auth import WebAuthService


def prepare_auth_database(path: Path, *, user_id: int = 42):
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        "CREATE TABLE users (user_id INTEGER PRIMARY KEY, is_banned INTEGER NOT NULL DEFAULT 0)"
    )
    connection.execute(
        "INSERT INTO users (user_id, is_banned) VALUES (?, 0)",
        (user_id,),
    )
    connection.execute(
        "CREATE TABLE admins (user_id INTEGER PRIMARY KEY, added_by INTEGER NOT NULL, added_at TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE ai_usage (user_id INTEGER PRIMARY KEY, request_count INTEGER DEFAULT 0, "
        "last_request_date TEXT, last_request_timestamp INTEGER DEFAULT 0)"
    )
    connection.execute(
        "CREATE TABLE feature_limits (feature_name TEXT PRIMARY KEY, daily_limit INTEGER NOT NULL, "
        "cooldown_seconds INTEGER NOT NULL, unit TEXT NOT NULL DEFAULT 'count')"
    )
    connection.execute(
        "INSERT INTO feature_limits (feature_name, daily_limit, cooldown_seconds) "
        "VALUES ('ai', 5, 0)"
    )
    connection.execute(
        "CREATE TABLE usage_reservations (reservation_id TEXT PRIMARY KEY, feature_name TEXT NOT NULL, "
        "table_name TEXT NOT NULL, user_id INTEGER NOT NULL, usage_date TEXT NOT NULL, "
        "amount INTEGER NOT NULL, reserved_at INTEGER NOT NULL, status TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE feature_usage (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
        "feature TEXT NOT NULL, detail TEXT, timestamp TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE ai_token_usage_daily (usage_date TEXT NOT NULL, feature TEXT NOT NULL, "
        "model TEXT NOT NULL, request_count INTEGER NOT NULL DEFAULT 0, "
        "prompt_tokens INTEGER NOT NULL DEFAULT 0, completion_tokens INTEGER NOT NULL DEFAULT 0, "
        "total_tokens INTEGER NOT NULL DEFAULT 0, usage_missing_count INTEGER NOT NULL DEFAULT 0, "
        "truncated_count INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL, "
        "PRIMARY KEY (usage_date, feature, model))"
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
        unauthenticated = client.get("/api/v1/auth/me")
        assert unauthenticated.status_code == 401
        assert unauthenticated.headers["cache-control"] == "no-store"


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



class FakeAIProvider:
    def __init__(self):
        self.calls = []

    def is_configured(self):
        return True

    async def ask(self, user_question, system_prompt, *, usage_label="general"):
        self.calls.append((user_question, system_prompt, usage_label))
        return "پاسخ آموزشی آزمایشی", "test/fake-model"


def login_web_client(client, settings):
    started_response = client.post(
        "/api/v1/auth/telegram/link/start",
        headers={"Origin": "http://testserver"},
    )
    assert started_response.status_code == 200
    started = started_response.json()
    token = parse_qs(urlparse(started["deep_link"]).query)["start"][0][len("link_"):]
    repository = SQLiteWebAuthRepository(
        lambda: aiosqlite.connect(settings.users_db_path, timeout=10)
    )
    auth_service = WebAuthService(repository, bot_username="studentsbme_bot")
    assert asyncio.run(
        auth_service.consume_link_token(token, 42, now=int(time.time()))
    )
    completed = client.post(
        "/api/v1/auth/telegram/link/complete",
        json={"request_id": started["request_id"]},
        headers={"Origin": "http://testserver"},
    )
    assert completed.status_code == 200


def test_ai_endpoint_requires_a_valid_web_session(tmp_path):
    settings = make_auth_settings(tmp_path)
    with TestClient(create_app(settings, ai_provider=FakeAIProvider())) as client:
        response = client.post(
            "/api/v1/ai/ask",
            json={"messages": [{"role": "user", "content": "دستگاه ECG چیست؟"}]},
            headers={"Origin": "http://testserver"},
        )

    assert response.status_code == 401


def test_ai_endpoint_uses_shared_quota_and_returns_educational_answer(tmp_path):
    settings = make_auth_settings(tmp_path)
    connection = sqlite3.connect(settings.users_db_path)
    connection.execute(
        "UPDATE feature_limits SET daily_limit = 1, cooldown_seconds = 0 "
        "WHERE feature_name = 'ai'"
    )
    connection.commit()
    connection.close()

    provider = FakeAIProvider()
    with TestClient(create_app(settings, ai_provider=provider)) as client:
        login_web_client(client, settings)
        payload = {
            "equipment_id": "xray",
            "messages": [
                {"role": "user", "content": "ECG چه کاربردی دارد؟"},
                {"role": "assistant", "content": "برای ثبت فعالیت الکتریکی قلب."},
                {"role": "user", "content": "الکترودها کجا قرار می‌گیرند؟"},
            ]
        }
        response = client.post(
            "/api/v1/ai/ask",
            json=payload,
            headers={"Origin": "http://testserver"},
        )

        assert response.status_code == 200
        assert response.json() == {
            "answer": "پاسخ آموزشی آزمایشی",
            "model": "test/fake-model",
        }
        assert provider.calls[0][2] == "web_assistant"
        assert "الکترودها کجا قرار می‌گیرند؟" in provider.calls[0][0]
        assert "X-ray imaging equipment" in provider.calls[0][0]
        assert "شناسه: xray" in provider.calls[0][0]
        assert "جایگزین دفترچه سازنده" in provider.calls[0][1]

        limited = client.post(
            "/api/v1/ai/ask",
            json=payload,
            headers={"Origin": "http://testserver"},
        )
        assert limited.status_code == 429

    connection = sqlite3.connect(settings.users_db_path)
    count = connection.execute(
        "SELECT request_count FROM ai_usage WHERE user_id = 42"
    ).fetchone()[0]
    telemetry = connection.execute(
        "SELECT COUNT(*) FROM feature_usage WHERE user_id = 42 AND feature = 'ai'"
    ).fetchone()[0]
    connection.close()
    assert count == 1
    assert telemetry == 1


def test_ai_endpoint_rejects_conversation_ending_with_assistant_turn(tmp_path):
    settings = make_auth_settings(tmp_path)
    with TestClient(create_app(settings, ai_provider=FakeAIProvider())) as client:
        login_web_client(client, settings)
        response = client.post(
            "/api/v1/ai/ask",
            json={"messages": [{"role": "assistant", "content": "سلام"}]},
            headers={"Origin": "http://testserver"},
        )

    assert response.status_code == 422



def test_ai_endpoint_rejects_cross_origin_cookie_requests(tmp_path):
    settings = make_auth_settings(tmp_path)
    with TestClient(create_app(settings, ai_provider=FakeAIProvider())) as client:
        login_web_client(client, settings)
        response = client.post(
            "/api/v1/ai/ask",
            json={"messages": [{"role": "user", "content": "ECG چیست؟"}]},
            headers={"Origin": "https://attacker.example"},
        )

    assert response.status_code == 403



@pytest.mark.asyncio
async def test_web_ai_quota_reservations_are_atomic_across_concurrent_requests(tmp_path):
    settings = await asyncio.to_thread(make_auth_settings, tmp_path)
    connection = sqlite3.connect(settings.users_db_path)
    connection.execute(
        "UPDATE feature_limits SET daily_limit = 1, cooldown_seconds = 0 "
        "WHERE feature_name = 'ai'"
    )
    connection.commit()
    connection.close()

    repository = SQLiteAIUsageRepository(
        lambda: aiosqlite.connect(settings.users_db_path, timeout=10)
    )
    results = await asyncio.gather(
        repository.reserve_ai_usage(42),
        repository.reserve_ai_usage(42),
    )

    successful = [result for result in results if result[0]]
    rejected = [result for result in results if not result[0]]
    assert len(successful) == 1
    assert len(rejected) == 1
    assert await repository.complete_ai_reservation(successful[0][2]) is True

    connection = sqlite3.connect(settings.users_db_path)
    count = connection.execute(
        "SELECT request_count FROM ai_usage WHERE user_id = 42"
    ).fetchone()[0]
    connection.close()
    assert count == 1


@pytest.mark.asyncio
async def test_failed_web_ai_request_can_release_quota_reservation(tmp_path):
    settings = await asyncio.to_thread(make_auth_settings, tmp_path)
    repository = SQLiteAIUsageRepository(
        lambda: aiosqlite.connect(settings.users_db_path, timeout=10)
    )

    allowed, _, reservation_id = await repository.reserve_ai_usage(42)
    assert allowed is True
    assert await repository.release_ai_reservation(reservation_id) is True

    allowed_again, _, next_reservation_id = await repository.reserve_ai_usage(42)
    assert allowed_again is True
    assert await repository.release_ai_reservation(next_reservation_id) is True



def test_equipment_backup_endpoint_is_admin_only_and_creates_server_archive(tmp_path):
    settings = replace(
        make_auth_settings(tmp_path),
        admin_ids=("42",),
        equipment_backup_dir=tmp_path / "equipment-backups",
    )
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        response = client.post(
            "/api/v1/admin/backups/equipment",
            headers={"Origin": "http://testserver"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "created"
    assert payload["storage"] == "server"
    assert payload["filename"].startswith("medical_device-manual-")
    archive = settings.equipment_backup_dir / payload["filename"]
    assert archive.is_file()
    assert gzip.decompress(archive.read_bytes()).startswith(b"SQLite format 3")


def test_equipment_backup_endpoint_rejects_non_admin_users(tmp_path):
    settings = replace(
        make_auth_settings(tmp_path),
        equipment_backup_dir=tmp_path / "equipment-backups",
    )
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        response = client.post(
            "/api/v1/admin/backups/equipment",
            headers={"Origin": "http://testserver"},
        )

    assert response.status_code == 403
    assert not settings.equipment_backup_dir.exists()



def test_ai_endpoint_rejects_unknown_equipment_context_without_spending_quota(tmp_path):
    settings = make_auth_settings(tmp_path)
    with TestClient(create_app(settings, ai_provider=FakeAIProvider())) as client:
        login_web_client(client, settings)
        response = client.post(
            "/api/v1/ai/ask",
            json={
                "equipment_id": "not-a-real-device",
                "messages": [{"role": "user", "content": "این دستگاه چیست؟"}],
            },
            headers={"Origin": "http://testserver"},
        )

    assert response.status_code == 404
    connection = sqlite3.connect(settings.users_db_path)
    usage_row = connection.execute(
        "SELECT request_count FROM ai_usage WHERE user_id = 42"
    ).fetchone()
    connection.close()
    assert usage_row is None



def test_web_ai_quota_reservation_is_atomic_across_separate_processes(tmp_path):
    settings = make_auth_settings(tmp_path)
    connection = sqlite3.connect(settings.users_db_path)
    connection.execute(
        "UPDATE feature_limits SET daily_limit = 1, cooldown_seconds = 0 "
        "WHERE feature_name = 'ai'"
    )
    connection.commit()
    connection.close()

    worker_script = """
import asyncio
import json
import sys
import aiosqlite

async def main():
    path, adapter = sys.argv[1], sys.argv[2]
    if adapter == "bot":
        from bme_bot import config
        from bme_bot.db import ai_usage_repository
        config.USERS_DB_PATH = path
        result = await ai_usage_repository.reserve_ai_usage(42)
    else:
        from studentsbme.infrastructure.sqlite_ai_usage_repository import SQLiteAIUsageRepository
        repository = SQLiteAIUsageRepository(
            lambda: aiosqlite.connect(path, timeout=15)
        )
        result = await repository.reserve_ai_usage(42)
    print(json.dumps(result))

asyncio.run(main())
"""
    environment = os.environ.copy()
    source_path = str(PROJECT_ROOT / "src")
    environment["PYTHONPATH"] = source_path + os.pathsep + environment.get("PYTHONPATH", "")
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                worker_script,
                str(settings.users_db_path),
                adapter,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=environment,
        )
        for adapter in ("web", "bot")
    ]

    results = []
    for process in processes:
        stdout, stderr = process.communicate(timeout=25)
        assert process.returncode == 0, stderr
        results.append(json.loads(stdout.strip().splitlines()[-1]))

    successful = [result for result in results if result[0]]
    rejected = [result for result in results if not result[0]]
    assert len(successful) == 1
    assert len(rejected) == 1

    repository = SQLiteAIUsageRepository(
        lambda: aiosqlite.connect(settings.users_db_path, timeout=10)
    )
    assert asyncio.run(repository.complete_ai_reservation(successful[0][2])) is True

    connection = sqlite3.connect(settings.users_db_path)
    count = connection.execute(
        "SELECT request_count FROM ai_usage WHERE user_id = 42"
    ).fetchone()[0]
    connection.close()
    assert count == 1


def make_mini_app_proof(token, *, user_id=42, auth_date=None, first_name="علی"):
    fields = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "test-mini-app-launch",
        "user": json.dumps({"id": user_id, "first_name": first_name, "last_name": "آزمایشی", "username": "demo_user"}, ensure_ascii=False),
    }
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def test_mini_app_signed_identity_and_replay(tmp_path):
    token = "test-bot-token"
    settings = replace(make_auth_settings(tmp_path), telegram_bot_token=token)
    headers = {"Origin": "http://testserver"}
    proof = make_mini_app_proof(token, user_id=43)
    with TestClient(create_app(settings)) as client:
        first = client.post("/api/v1/auth/telegram/mini-app", json={"init_data": proof}, headers=headers)
        assert first.status_code == 200
        assert first.json()["first_name"] == "علی"
        assert first.json()["username"] == "demo_user"
        assert first.json()["user_id"] == 43
        assert "httponly" in first.headers["set-cookie"].lower()
        assert client.get("/api/v1/auth/me").json()["first_name"] == "علی"
        assert client.post("/api/v1/auth/telegram/mini-app", json={"init_data": proof}, headers=headers).status_code == 200
        client.cookies.clear()
        assert client.post("/api/v1/auth/telegram/mini-app", json={"init_data": proof}, headers=headers).status_code == 401


def test_mini_app_rejects_tampering_expiry_origin_and_banned_user(tmp_path):
    token = "test-bot-token"
    settings = replace(make_auth_settings(tmp_path), telegram_bot_token=token)
    headers = {"Origin": "http://testserver"}
    with TestClient(create_app(settings)) as client:
        endpoint = "/api/v1/auth/telegram/mini-app"
        valid = make_mini_app_proof(token)
        for proof in (make_mini_app_proof("wrong-token"), make_mini_app_proof(token, auth_date=int(time.time()) - 600), valid + "&auth_date=1"):
            assert client.post(endpoint, json={"init_data": proof}, headers=headers).status_code == 401
        assert client.post(endpoint, json={"init_data": valid}, headers={"Origin": "https://other.example"}).status_code == 403
        with sqlite3.connect(settings.users_db_path) as connection:
            connection.execute("UPDATE users SET is_banned=1 WHERE user_id=42")
        assert client.post(endpoint, json={"init_data": valid}, headers=headers).status_code == 401


def test_quota_requires_current_session_and_tracks_real_usage(tmp_path):
    settings = make_auth_settings(tmp_path)
    provider = FakeAIProvider()
    with TestClient(create_app(settings, ai_provider=provider)) as client:
        url = "/api/v1/ai/quota"
        assert client.get(url).status_code == 401
        login_web_client(client, settings)
        before = client.get(url)
        assert before.headers["cache-control"] == "no-store"
        assert before.json() == {"daily_limit": 5, "remaining": 5}
        body = {"messages": [{"role": "user", "content": "test"}]}
        headers = {"Origin": "http://testserver"}
        assert client.post("/api/v1/ai/ask", json=body, headers=headers).status_code == 200
        assert client.get(url).json() == {"daily_limit": 5, "remaining": 4}
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE web_sessions SET created_at=1, last_seen_at=1, expires_at=2")
        assert client.get(url).status_code == 401
        assert client.post("/api/v1/ai/ask", json=body, headers=headers).status_code == 401
        assert len(provider.calls) == 1


def test_admin_quota_matches_exemption_and_logout_revokes_access(tmp_path):
    settings = replace(make_auth_settings(tmp_path), admin_ids=("42",))
    with TestClient(create_app(settings, ai_provider=FakeAIProvider())) as client:
        login_web_client(client, settings)
        assert client.get("/api/v1/ai/quota").json() == {"daily_limit": None, "remaining": None}
        assert client.post("/api/v1/auth/logout", headers={"Origin": "http://testserver"}).is_success
        assert client.get("/api/v1/ai/quota").status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("started", [False, True])
async def test_web_disconnect_settles_pending_quota_once(tmp_path, started):
    from fastapi import Request
    from bme_web.ai_connection import ClientDisconnected, ask_until_disconnect
    from studentsbme.application.ai_assistant import AskAIUseCase

    settings = await asyncio.to_thread(make_auth_settings, tmp_path)
    repo = SQLiteAIUsageRepository(lambda: aiosqlite.connect(settings.users_db_path))
    running = asyncio.Event()
    cancelled = asyncio.Event()

    class SlowProvider:
        async def ask(self, *args, **kwargs):
            running.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

    async def receive():
        if started:
            await running.wait()
        return {"type": "http.disconnect"}

    reservation = await AskAIUseCase(SlowProvider(), repo, repo).reserve(42)
    assert await repo.daily_quota(42) == (5, 4)
    request = Request({"type": "http"}, receive)
    with pytest.raises(ClientDisconnected):
        await asyncio.wait_for(ask_until_disconnect(request, reservation, "test", "prompt"), 3)
    assert running.is_set() == cancelled.is_set() == started
    assert await repo.daily_quota(42) == (5, 4 if started else 5)
    with sqlite3.connect(settings.users_db_path) as db:
        assert db.execute("SELECT status FROM usage_reservations").fetchall() == [
            ("committed" if started else "released",)
        ]


def test_shop_versions_and_restore(tmp_path):
    from bme_web.shop_migrate import migrate

    settings = replace(make_auth_settings(tmp_path), main_admin_id="42")
    applied, backup = asyncio.run(migrate(settings))
    assert applied == (1, 2, 3, 4, 5) and asyncio.run(migrate(settings))[0] == ()
    url = "/api/v1/admin/shop"
    with TestClient(create_app(settings)) as client:
        assert client.get(url).status_code == 401
        login_web_client(client, settings)
        assert client.get(url + "/access").json() == {"owner": True}
        assert client.get("/api/v1/admin/access").json() == {"owner": True}
        state = client.get(url).json()
        data = state["catalog"]
        assert len(state["preview"]) == 5
        plans = [b for b in data["buttons"] if b["kind"] == "plan"]
        assert [p["price"] for p in plans] == ["4.20", "5.20", "6.00", "8.70", "9.50"]
        assert not any(p["enabled"] for p in plans)
        data["summary"] = "🙂 {price_usdt}\n{plan_title}"
        plans[0]["price"] = "7.00"
        data["buttons"].append(dict(id="new", title="جدید", kind="category", parent=None))
        data["buttons"].append(dict(id="prod", title="محصول", kind="product", parent="new"))
        data["buttons"].append(dict(plans[0], id="extra", parent="prod"))
        payload = dict(action="save", revision=1, catalog=data)
        assert client.post(url, json=payload, headers={"Origin": "http://evil"}).status_code == 403
        client.headers.update({"Origin": "http://testserver"})
        saved = client.post(url, json=payload)
        assert saved.status_code == 200, saved.text
        assert saved.json()["history"][0]["actor"] == 42
        assert saved.json()["preview"]["GP01"]["summary"].startswith("🙂 7.00\n")
        assert client.post(url, json=payload).status_code == 409
        data["summary"] = "{unknown}"
        assert client.post(url, json=payload).status_code == 422
        restored = client.post(url, json=dict(action="restore", revision=2, restore=1)).json()
        assert restored["revision"] == 3 and restored["preview"] == state["preview"]
        assert restored["history"][0]["actor"] == 42
    with sqlite3.connect(backup) as old, sqlite3.connect(tmp_path / "rollback.db") as target:
        old.backup(target)
        assert target.execute("select user_id from users").fetchone() == (42,)
        assert not target.execute(
            "select name from sqlite_master where name='shop_versions'"
        ).fetchone()


def test_shop_dynamic_admin(tmp_path):
    from bme_web.shop_migrate import migrate

    settings = make_auth_settings(tmp_path)
    asyncio.run(migrate(settings))
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        url = "/api/v1/admin/shop"
        assert client.get(url).status_code == 403
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("INSERT INTO admins VALUES(42,1,'today')")
        assert client.get(url).json()["owner"] is False
        assert client.post(url, json={}, headers={"Origin": "http://testserver"}).status_code == 403
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE users SET is_banned=1")
        assert client.get(url).status_code in (401, 403)


def test_shop_fresh(tmp_path):
    from bme_web.shop_migrate import migrate

    settings = replace(make_auth_settings(tmp_path), users_db_path=tmp_path / "fresh.db")
    assert asyncio.run(migrate(settings)) == ((1, 2, 3, 4, 5), None)


def test_shop_callback_and_format():
    from studentsbme.shop import Catalog, initial
    data = initial()
    assert data.resolve("shop:1:plus", 1).title == "GPT Plus"
    for key in ("shop:0:plus", "shop:1:GP01", "shop:1:deleted"):
        with pytest.raises(ValueError):
            data.resolve(key, 1)
    raw = data.model_dump()
    raw["summary"] = "🙂 [b]{price_usdt}[/b]\n[code]😀[/code]"
    output = Catalog(**raw).preview()["GP01"]["summary_rich"]
    assert output["text"] == "🙂 4.20\n😀"
    assert output["entities"] == [
        dict(type="bold", offset=3, length=4),
        dict(type="code", offset=8, length=2),
    ]
    for bad in ("[b]متن", "{plan_title.__class__}", "😀"*2049):
        with pytest.raises(ValueError):
            Catalog(**dict(raw,summary=bad))


def test_overload_does_not_reserve_quota(tmp_path):
    import asyncio

    settings = make_auth_settings(tmp_path)
    provider = FakeAIProvider()
    with TestClient(create_app(settings, ai_provider=provider)) as client:
        login_web_client(client, settings)
        payload = {"messages": [{"role": "user", "content": "ECG چیست؟"}]}
        headers = {"Origin": "http://testserver"}
        client.app.state.ai_slots = asyncio.BoundedSemaphore(0)
        response = client.post("/api/v1/ai/ask", json=payload, headers=headers)
        assert response.status_code == 503 and response.headers["retry-after"] == "5"
        assert not provider.calls
        client.app.state.ai_slots = asyncio.BoundedSemaphore(1)
        assert client.post("/api/v1/ai/ask", json=payload, headers=headers).status_code == 200


def test_bookmarks_are_private_idempotent_and_shared_across_sessions(tmp_path):
    settings = make_auth_settings(tmp_path)
    url = "/api/v1/bookmarks"
    headers = {"Origin": "http://testserver"}
    data = {"account": 42, "device": "xray", "saved": True}
    with TestClient(create_app(settings)) as client:
        assert client.get(url).status_code == 401
        login_web_client(client, settings)
        assert client.post(url, json=data).status_code == 403
        assert client.post(url, headers=headers, json=dict(data, account=44)).status_code == 409
        assert client.post(url, headers=headers, json=dict(data, device="missing")).status_code == 404
        for _ in range(2):
            result = client.post(url, headers=headers, json=data)
            assert result.status_code == 200 and len(result.json()["items"]) == 1
    with TestClient(create_app(settings)) as other:
        login_web_client(other, settings)
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("INSERT INTO web_bookmarks VALUES(77,'ct_scan')")
        result = other.get(url)
        assert "no-store" in result.headers["cache-control"]
        assert [item["id"] for item in result.json()["items"]] == ["xray"]
        data["saved"] = False
        assert other.post(url, headers=headers, json=data).json()["items"] == []
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE users SET is_banned=1 WHERE user_id=42")
        assert other.get(url).status_code == 401
