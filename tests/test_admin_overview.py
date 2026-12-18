import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import sqlite3
from dataclasses import replace

from fastapi.testclient import TestClient

from bme_web.app import create_app
from studentsbme.infrastructure.admin_overview import FEATURES
from test_web_auth_api import login_web_client, make_auth_settings


def prepare(tmp_path):
    settings = replace(make_auth_settings(tmp_path), main_admin_id="42")
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("ALTER TABLE users ADD COLUMN username TEXT")
        db.execute("ALTER TABLE users ADD COLUMN joined_at TEXT")
        db.execute("ALTER TABLE users ADD COLUMN last_seen_at TEXT")
        db.execute("UPDATE users SET username='test_user' WHERE user_id=42")
        db.execute("INSERT INTO users(user_id,username,is_banned) VALUES (43,'second',1)")
        db.execute(
            "INSERT INTO feature_usage(user_id,feature,timestamp) VALUES (42,'ocr',datetime('now'))"
        )
        for name in FEATURES:
            db.execute(
                f"CREATE TABLE IF NOT EXISTS {name}_usage(user_id INTEGER,request_count INTEGER,last_request_date TEXT)"
            )
        db.execute("INSERT INTO ocr_usage VALUES (42,3,'2026-01-01')")
    return settings


def test_admin_views_authorization_search_and_usage(tmp_path):
    settings = prepare(tmp_path)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/admin/users").status_code == 401
        login_web_client(client, settings)
        overview = client.get("/api/v1/admin/overview")
        assert overview.status_code == 200 and overview.headers["cache-control"] == "no-store"
        assert overview.json()["users"] == 2 and overview.json()["banned"] == 1
        assert overview.json()["usage"] == [{"feature": "ocr", "count": 1}]
        assert client.get("/api/v1/admin/users?q=42").json()["items"][0]["username"] == "test_user"
        assert client.get("/api/v1/admin/users?q=test_").json()["items"][0]["id"] == 42
        assert client.get("/api/v1/admin/users?q=%25").json()["items"] == []
        assert client.get("/api/v1/admin/users/42/usage").json()["ocr"]["count"] == 3
        assert client.get("/api/v1/admin/users/999/usage").status_code == 404
        assert client.get("/api/v1/admin/overview?days=91").status_code == 422


def test_non_admin_and_incomplete_schema_fail_closed(tmp_path):
    settings = replace(prepare(tmp_path), main_admin_id="99", admin_ids=())
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        assert client.get("/api/v1/admin/users").status_code == 403
    settings = replace(settings, main_admin_id="42")
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("DROP TABLE feature_usage")
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        assert client.get("/api/v1/admin/overview").status_code == 503


def test_management_authorization_conflicts_and_audit(tmp_path):
    settings = prepare(tmp_path)
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY,added_by INTEGER,added_at TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS admin_actions(id INTEGER PRIMARY KEY,admin_id INTEGER,action TEXT,target TEXT,timestamp TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS feature_limits(feature_name TEXT PRIMARY KEY,daily_limit INTEGER,cooldown_seconds INTEGER,unit TEXT)"
        )
        db.execute("INSERT OR REPLACE INTO feature_limits VALUES('ocr',5,60,'count')")
        db.execute("INSERT INTO admins VALUES(43,42,'2026-01-01')")
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        url = "/api/v1/admin/management"
        payload = {"action": "ban", "user_id": 43, "expected": True, "banned": False}
        assert client.post(url, json=payload).status_code == 403
        client.headers.update({"Origin": "http://testserver"})
        assert client.post(url, json=payload).status_code == 200
        assert client.post(url, json=payload).status_code == 409
        assert (
            client.post(url, json={**payload, "expected": False, "banned": True}).status_code == 403
        )
        command = {
            "action": "limit",
            "feature": "ocr",
            "daily": 8,
            "cooldown": 10,
            "expected_daily": 5,
            "expected_cooldown": 60,
        }
        assert client.post(url, json=command).status_code == 200
        assert client.post(url, json=command).status_code == 409
        assert (
            next(x for x in client.get("/api/v1/admin/limits").json() if x["feature"] == "ocr")[
                "daily"
            ]
            == 8
        )
        history = client.get("/api/v1/admin/management/history").json()
        assert [x["action"] for x in history["items"]] == ["update_feature_limit", "unban_user"]
        with sqlite3.connect(settings.users_db_path) as db:
            assert db.execute("SELECT action FROM admin_actions ORDER BY id").fetchall() == [
                ("unban_user",),
                ("update_feature_limit",),
            ]
            db.execute("UPDATE web_sessions SET created_at=unixepoch()-901")
        assert (
            client.post(
                url, json={**command, "expected_daily": 8, "expected_cooldown": 10}
            ).status_code
            == 403
        )


def test_audit_failure_rolls_back_management(tmp_path):
    settings = prepare(tmp_path)
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY,added_by INTEGER,added_at TEXT)"
        )
        db.execute("DROP TABLE IF EXISTS admin_actions")
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        result = client.post(
            "/api/v1/admin/management",
            json={"action": "ban", "user_id": 43, "expected": True, "banned": False},
            headers={"Origin": "http://testserver"},
        )
        assert result.status_code == 503
    with sqlite3.connect(settings.users_db_path) as db:
        assert db.execute("SELECT is_banned FROM users WHERE user_id=43").fetchone() == (1,)


def test_reset_atomic_idempotent_and_inflight(tmp_path):
    settings = prepare(tmp_path)
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute(
            "CREATE TABLE admin_actions(id INTEGER PRIMARY KEY,admin_id INTEGER,action TEXT,target TEXT,timestamp TEXT,operation_id TEXT UNIQUE)"
        )
        db.execute(
            "INSERT INTO usage_reservations VALUES('pending','ai','ai_usage',42,'2026-01-01',1,1,'reserved')"
        )
    command = {
        "action": "reset",
        "user_id": 42,
        "expected": {"ai": None, "ocr": 3, "stt": None, "quiz": None, "jozve": None},
        "operation_id": "a" * 32,
    }
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        client.headers.update({"Origin": "http://testserver"})
        assert client.post("/api/v1/admin/management", json=command).status_code == 409
        with sqlite3.connect(settings.users_db_path) as db:
            assert db.execute(
                "SELECT request_count FROM ocr_usage WHERE user_id=42"
            ).fetchone() == (3,)
            db.execute("UPDATE usage_reservations SET status='committed'")
        assert client.post("/api/v1/admin/management", json=command).status_code == 200
        assert client.post("/api/v1/admin/management", json=command).status_code == 200
        with sqlite3.connect(settings.users_db_path) as db:
            assert db.execute(
                "SELECT request_count FROM ocr_usage WHERE user_id=42"
            ).fetchone() == (0,)
            assert db.execute(
                "SELECT count(*) FROM admin_actions WHERE action='reset_user_usage'"
            ).fetchone() == (1,)
            db.execute("UPDATE ocr_usage SET request_count=2 WHERE user_id=42")
        assert (
            client.post(
                "/api/v1/admin/management", json={**command, "operation_id": "b" * 32}
            ).status_code
            == 409
        )
        with sqlite3.connect(settings.users_db_path) as db:
            assert db.execute(
                "SELECT request_count FROM ocr_usage WHERE user_id=42"
            ).fetchone() == (2,)


def test_welcome_toggle_default_conflict_and_audit(tmp_path):
    settings = prepare(tmp_path)
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("CREATE TABLE bot_settings(key TEXT PRIMARY KEY,value TEXT)")
        db.execute(
            "CREATE TABLE admin_actions(id INTEGER PRIMARY KEY,admin_id INTEGER,action TEXT,target TEXT,timestamp TEXT,operation_id TEXT UNIQUE)"
        )
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        client.headers.update({"Origin": "http://testserver"})
        assert client.get("/api/v1/admin/settings/welcome").json() == {"enabled": True}
        payload = {"action": "welcome", "expected": True, "enabled": False}
        assert client.post("/api/v1/admin/management", json=payload).status_code == 200
        assert client.post("/api/v1/admin/management", json=payload).status_code == 409
        assert client.get("/api/v1/admin/settings/welcome").json() == {"enabled": False}
    with sqlite3.connect(settings.users_db_path) as db:
        assert db.execute(
            "SELECT target FROM admin_actions WHERE action='set_welcome_enabled'"
        ).fetchone() == ("1>0",)


def test_diagnostics_aggregates_and_redacts(tmp_path):
    settings = prepare(tmp_path)
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute(
            "CREATE TABLE error_log(fingerprint TEXT PRIMARY KEY,exception_type TEXT,location TEXT,count INTEGER,first_seen TEXT,last_seen TEXT,sample_traceback TEXT)"
        )
        db.execute(
            "INSERT INTO error_log VALUES('hash1','PrivateError','private-location',4,'2026-01-01','2026-01-02','private-stack')"
        )
        db.execute(
            "INSERT INTO ai_token_usage_daily VALUES(date('now'),'ask','private-model',2,100,30,130,1,1,'2026-01-01')"
        )
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/admin/diagnostics").status_code == 401
        login_web_client(client, settings)
        response = client.get("/api/v1/admin/diagnostics?days=7")
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        data = response.json()
        assert data["usage"][0]["input_tokens"] == 100 and data["usage"][0]["usage_missing"] == 1
        assert data["errors"]["groups"] == 1 and data["errors"]["occurrences"] == 4
        assert all(
            secret not in response.text
            for secret in ("private-model", "private-location", "private-stack", "PrivateError")
        )
        assert client.get("/api/v1/admin/diagnostics?days=91").status_code == 422
    settings = replace(settings, main_admin_id="99", admin_ids=("42",))
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        assert client.get("/api/v1/admin/diagnostics").status_code == 403


def test_administrator_changes_visible_to_bot_and_web(tmp_path, monkeypatch):
    import asyncio
    from bme_bot import config
    from bme_bot.utils import admin as bot_admin

    settings = prepare(tmp_path)
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute(
            "CREATE TABLE admin_actions(id INTEGER PRIMARY KEY,admin_id INTEGER,action TEXT,target TEXT,timestamp TEXT,operation_id TEXT UNIQUE)"
        )
    monkeypatch.setattr(config, "USERS_DB_PATH", str(settings.users_db_path))
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        client.headers.update({"Origin": "http://testserver"})
        url = "/api/v1/admin/management"
        add = {"action": "admin_role", "user_id": 77, "expected": False, "enabled": True}

        async def scenario():
            await bot_admin.refresh_update_admins()
            assert not bot_admin.is_admin(77)
            assert client.post(url, json=add).status_code == 200
            await bot_admin.refresh_update_admins()
            assert bot_admin.is_admin(77) and "77" in bot_admin.get_all_admin_ids()
            assert client.post(url, json=add).status_code == 409
            listing = client.get("/api/v1/admin/administrators").json()
            assert listing["dynamic"][0]["id"] == 77 and "42" in listing["fixed"]
            assert (
                client.post(url, json={**add, "expected": True, "enabled": False}).status_code
                == 200
            )
            await bot_admin.refresh_update_admins()
            assert not bot_admin.is_admin(77) and "77" not in bot_admin.get_all_admin_ids()
            assert client.post(url, json={**add, "user_id": 42}).status_code == 403
            assert client.post(url, json={**add, "user_id": 43}).status_code == 403

        asyncio.run(scenario())
    with sqlite3.connect(settings.users_db_path) as db:
        assert db.execute("SELECT action FROM admin_actions ORDER BY id").fetchall() == [
            ("admin_added",),
            ("admin_removed",),
        ]


def test_administrator_add_audit_failure_rolls_back(tmp_path):
    settings = prepare(tmp_path)
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        payload = {"action": "admin_role", "user_id": 77, "expected": False, "enabled": True}
        assert (
            client.post(
                "/api/v1/admin/management", json=payload, headers={"Origin": "http://testserver"}
            ).status_code
            == 503
        )
    with sqlite3.connect(settings.users_db_path) as db:
        assert db.execute("SELECT 1 FROM admins WHERE user_id=77").fetchone() is None


def test_bot_gate_refreshes_changed_admins_per_update(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from bme_bot import config
    from bme_bot.handlers import global_gate
    from bme_bot.utils import admin as bot_admin

    settings = prepare(tmp_path)
    monkeypatch.setattr(config, "USERS_DB_PATH", str(settings.users_db_path))
    monkeypatch.setattr(config, "ADMIN_CHAT_ID", ["42"])
    monkeypatch.setattr(global_gate.users_repository, "touch_last_seen", AsyncMock())
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("INSERT INTO users(user_id,is_banned) VALUES(77,0)")
        db.execute("INSERT INTO admins VALUES(77,42,'2026-01-01')")
    update = SimpleNamespace(effective_user=SimpleNamespace(id=77), callback_query=None)
    context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))

    async def scenario():
        await global_gate.enforce_ban_and_track_activity(update, context)
        assert bot_admin.is_admin(77)
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("DELETE FROM admins WHERE user_id=77")
        await global_gate.enforce_ban_and_track_activity(update, context)
        assert not bot_admin.is_admin(77)

    asyncio.run(scenario())


def test_greeting_shared_with_bot(tmp_path, monkeypatch):
    import asyncio
    from bme_bot import config
    from bme_bot.handlers import welcome
    from bme_bot.db import settings_repository

    settings = prepare(tmp_path)
    monkeypatch.setattr(config, "USERS_DB_PATH", str(settings.users_db_path))
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("CREATE TABLE bot_settings(key TEXT PRIMARY KEY,value TEXT)")
        db.execute("CREATE TABLE admin_actions(id INTEGER PRIMARY KEY,admin_id INTEGER,action TEXT,target TEXT,timestamp TEXT)")
    with TestClient(create_app(settings)) as client:
        url = "/api/v1/admin/settings/greeting"
        post = "/api/v1/admin/management"
        assert client.get(url).status_code == 401
        login_web_client(client, settings)
        client.headers.update({"Origin": "http://testserver"})
        state = client.get(url).json()
        assert state["text"] == welcome.DEFAULT_WELCOME_TEXT
        data = dict(action="welcome_text", text="سلام {name}", revision=state["revision"])
        for invalid in ("   ", "**bold**", "🙂" * 2050, "{name}" * 40):
            assert client.post(post, json={**data, "text": invalid}).status_code == 422
        assert client.post(post, json=data, headers={"Origin": "https://other.invalid"}).status_code == 403
        assert client.post(post, json=data).status_code == 200
        assert asyncio.run(welcome.get_welcome_text()) == data["text"]
        data["revision"] = client.get(url).json()["revision"]
        assert not asyncio.run(settings_repository.replace_greeting(state["text"], "قدیمی", 42))
        assert asyncio.run(settings_repository.replace_greeting(data["text"], "**تلگرام**", 42))
        assert client.post(post, json={**data, "text": "ویرایش"}).status_code == 409
        assert not client.get(url).json()["editable"]
        with sqlite3.connect(settings.users_db_path) as db:
            rows = db.execute("SELECT target FROM admin_actions WHERE action='set_welcome_text'").fetchall()
            assert len(rows) == 2 and all("سلام" not in r[0] for r in rows)


def test_owner_operations_and_user_database_loss(tmp_path):
    import json
    import time

    settings = replace(prepare(tmp_path), daily_backup_dir=tmp_path)
    (tmp_path / "restore.json").write_text(json.dumps({
        "users": True, "equipment": False, "checked": int(time.time()), "private": "hidden"
    }))
    url = "/api/v1/admin/operations"
    with TestClient(create_app(settings)) as client:
        assert client.get(url).status_code == 401
        login_web_client(client, settings)
        response = client.get(url)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert "hidden" not in response.text
        assert response.json()["restore"]["users"] is True
        assert response.json()["restore"]["equipment"] is False
        path = settings.users_db_path
        offline = path.rename(path.with_suffix(".offline"))
        assert client.get("/api/v1/health/ready").status_code == 503
        assert not path.exists()
        offline.rename(path)
    with TestClient(create_app(replace(settings, main_admin_id="99", admin_ids=("42",)))) as client:
        login_web_client(client, settings)
        assert client.get(url).status_code == 403
