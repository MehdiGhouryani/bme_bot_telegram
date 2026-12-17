import asyncio
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient
from bme_bot import config
from bme_bot.db import equipment_repository, equipment_operation_ledger, app_connection
from bme_web.app import create_app

sys.path.insert(0, str(Path(__file__).parent))
from test_web_auth_api import login_web_client, make_auth_settings


def test_equipment_text_web_bot_conflict_replay_and_audit(tmp_path, monkeypatch):
    settings = replace(make_auth_settings(tmp_path), main_admin_id="42")
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(settings.equipment_db_path))
    monkeypatch.setattr(config, "USERS_DB_PATH", str(settings.users_db_path))
    asyncio.run(app_connection.setup_users_database())
    url = "/api/v1/admin/equipment/text"
    command = {
        "device": "xray",
        "field": "structure",
        "text": "متن اول",
        "expected": None,
        "operation_id": "a" * 32,
    }
    with TestClient(create_app(settings)) as client:
        assert (
            client.post(url, json=command, headers={"Origin": "http://testserver"}).status_code
            == 401
        )
        login_web_client(client, settings)
        assert client.post(url, json=command).status_code == 403
        client.headers.update({"Origin": "http://testserver"})
        assert client.post(url, json={**command, "field": "name"}).status_code == 422
        assert client.post(url, json={**command, "device": "missing"}).status_code == 404
        assert client.post(url, json=command).json() == {"applied": True, "audit": "pending"}
        assert client.post(url, json=command).json() == {"applied": False, "audit": "pending"}
        assert asyncio.run(equipment_repository.get_action_text("xray", "structure")) == "متن اول"
        assert client.post(url, json={**command, "text": "دیگر"}).status_code == 409
        asyncio.run(
            equipment_repository.update_action_text(
                "xray", "structure", "تغییر ربات", operation_id="bot-op", admin_id=42
            )
        )
        assert (
            client.post(
                url, json={**command, "operation_id": "b" * 32, "expected": "متن اول"}
            ).status_code
            == 409
        )
        with sqlite3.connect(settings.equipment_db_path) as db:
            assert db.execute('SELECT structure FROM information WHERE name="xray"').fetchone() == (
                "تغییر ربات",
            )
            assert db.execute(
                "SELECT count(*) FROM equipment_admin_operation_ledger"
            ).fetchone() == (2,)
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE web_sessions SET created_at=unixepoch()-901")
        assert (
            client.post(
                url, json={**command, "operation_id": "c" * 32, "expected": "تغییر ربات"}
            ).status_code
            == 403
        )


def test_equipment_text_duplicate_rows_fail_closed(tmp_path):
    settings = replace(make_auth_settings(tmp_path), main_admin_id="42")
    with sqlite3.connect(settings.equipment_db_path) as db:
        db.execute("INSERT INTO information(name) VALUES('xray')")
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        cmd = {
            "device": "xray",
            "field": "structure",
            "text": "x",
            "expected": None,
            "operation_id": "d" * 32,
        }
        result = client.post(
            "/api/v1/admin/equipment/text", json=cmd, headers={"Origin": "http://testserver"}
        )
        assert result.status_code in (409, 503)


def test_concurrent_bot_and_web_equipment_edits_one_winner(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    settings = replace(make_auth_settings(tmp_path), main_admin_id="42")
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(settings.equipment_db_path))
    barrier = Barrier(2)
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        command = {
            "device": "xray",
            "field": "structure",
            "text": "web",
            "expected": None,
            "operation_id": "e" * 32,
        }

        def web_edit():
            barrier.wait()
            return client.post(
                "/api/v1/admin/equipment/text",
                json=command,
                headers={"Origin": "http://testserver"},
            ).status_code

        def bot_edit():
            barrier.wait()
            try:
                asyncio.run(
                    equipment_repository.update_action_text(
                        "xray",
                        "structure",
                        "bot",
                        operation_id="bot-race",
                        admin_id=42,
                        expected_text=None,
                        check_expected_text=True,
                    )
                )
                return 200
            except equipment_repository.ConcurrentEquipmentEditError:
                return 409

        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(web_edit)
            second = pool.submit(bot_edit)
            assert sorted((first.result(), second.result())) == [200, 409]
    with sqlite3.connect(settings.equipment_db_path) as db:
        assert db.execute('SELECT structure FROM information WHERE name="xray"').fetchone()[0] in (
            "web",
            "bot",
        )
        assert db.execute("SELECT count(*) FROM equipment_admin_operation_ledger").fetchone() == (
            1,
        )


def test_equipment_edit_non_owner_and_rollback_on_ledger_failure(tmp_path):
    settings = replace(make_auth_settings(tmp_path), main_admin_id="99", admin_ids=("42",))
    cmd = {
        "device": "xray",
        "field": "structure",
        "text": "edit",
        "expected": None,
        "operation_id": "f" * 32,
    }
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        assert (
            client.post(
                "/api/v1/admin/equipment/text", json=cmd, headers={"Origin": "http://testserver"}
            ).status_code
            == 403
        )
    settings = replace(settings, main_admin_id="42")
    with sqlite3.connect(settings.equipment_db_path) as db:
        db.execute("CREATE TABLE equipment_admin_operation_ledger(operation_id TEXT PRIMARY KEY)")
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        assert (
            client.post(
                "/api/v1/admin/equipment/text", json=cmd, headers={"Origin": "http://testserver"}
            ).status_code
            == 503
        )
    with sqlite3.connect(settings.equipment_db_path) as db:
        assert db.execute('SELECT structure FROM information WHERE name="xray"').fetchone() == (
            None,
        )
