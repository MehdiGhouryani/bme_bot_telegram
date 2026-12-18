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


def test_photo_preview_commit_replay_cache_and_bot_conflict(tmp_path, monkeypatch):
    from base64 import b64decode
    from io import BytesIO

    import pytest
    from PIL import Image

    settings = replace(make_auth_settings(tmp_path), main_admin_id="42")
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(settings.equipment_db_path))
    url = "/api/v1/admin/equipment/photo?device=xray"
    image_url = "/api/v1/equipment/xray/image"

    def png(color):
        buffer = BytesIO()
        Image.new("RGB", (25, 30), color).save(buffer, "PNG")
        return buffer.getvalue()

    with TestClient(create_app(settings)) as client:
        assert client.get(url).status_code == 401
        login_web_client(client, settings)
        current = client.get(url)
        assert current.headers["cache-control"] == "no-store"
        before = current.json()["revision"]
        preview = url + "&expected=" + before
        payload = png("blue")
        assert client.post(preview, content=payload).status_code == 403
        client.headers.update({"Origin": "http://testserver", "Content-Type": "image/png"})
        assert client.post(preview, content=b"bad").status_code == 422
        assert client.post(preview, content=payload, headers={"Content-Type": "image/jpeg"}).status_code == 415
        assert client.post(preview, content=b"x" * (10 * 1024 * 1024 + 1)).status_code == 413
        draft = client.post(preview, content=payload).json()
        assert client.get(url).json()["revision"] == before
        save = preview + "&operation_id=" + "a" * 32 + "&preview_hash=" + draft["revision"]
        assert client.post(save, content=png("red")).status_code == 409
        assert client.post(save, content=payload).json()["applied"]
        assert not client.post(save, content=payload).json()["applied"]
        stored = asyncio.run(equipment_repository.get_definition_with_photo("xray"))[1]
        assert stored == b64decode(draft["image"].split(",")[1])
        public = client.get(image_url)
        assert public.content == stored
        cache = {"If-None-Match": public.headers["etag"]}
        assert client.get(image_url, headers=cache).status_code == 304
        with pytest.raises(equipment_repository.ConcurrentEquipmentEditError):
            asyncio.run(equipment_repository.update_definition_photo(
                "xray", png("red"), expected_photo_sha256=None if before == "none" else before,
                check_expected_photo=True,
            ))
        asyncio.run(equipment_repository.update_definition_photo(
            "xray", png("green"), expected_photo_sha256=draft["revision"], check_expected_photo=True,
        ))
        assert client.get(image_url, headers=cache).content == png("green")
        stale = save.replace(before, draft["revision"]).replace("a" * 32, "b" * 32)
        assert client.post(stale, content=payload).status_code == 409
        with sqlite3.connect(settings.equipment_db_path) as db:
            assert db.execute("SELECT audit_action FROM equipment_admin_operation_ledger").fetchall() == [
                ("edit_equipment_photo",)
            ]
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE web_sessions SET created_at=unixepoch()-901")
        assert client.post(stale, content=payload).status_code == 403


def test_photo_rejects_secondary_admin(tmp_path):
    settings = replace(make_auth_settings(tmp_path), main_admin_id="99", admin_ids=("42",))
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        url = "/api/v1/admin/equipment/photo?device=xray&expected=none"
        assert client.get(url).status_code == 403
        assert client.post(url, headers={"Origin": "http://testserver"}).status_code == 403


def test_maintenance_shared_conflicts_and_media_privacy(tmp_path, monkeypatch):
    from bme_bot.db import maintenance_repository as maintenance
    from uuid import uuid4

    settings = replace(make_auth_settings(tmp_path), main_admin_id="42")
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(settings.equipment_db_path))
    asyncio.run(maintenance.setup_tables())
    url = "/api/v1/admin/equipment/maintenance"
    with TestClient(create_app(settings)) as client:
        def read():
            response = client.get(url, params={"device": "xray"})
            assert response.status_code == 200, response.text
            assert "private-media" not in response.text
            return response.json()

        def change(action, expected=0, **extra):
            data = dict(device="xray", operation_id=uuid4().hex, action=action, expected=expected)
            data.update(extra)
            return client.post(url, json=data)

        assert client.get(url + "?device=xray").status_code == 401
        login_web_client(client, settings)
        assert change("enable").status_code == 403
        client.headers.update({"Origin": "http://testserver"})
        assert len(read()["sections"]) == 4
        with sqlite3.connect(settings.equipment_db_path) as db:
            assert db.execute("SELECT count(*) FROM device_maintenance_sections").fetchone()[0] == 0
        assert change("enable").status_code == 200
        assert asyncio.run(maintenance.is_enabled("xray"))
        assert change("disable").status_code == 409
        assert change("create", text="بررسی دوره‌ای").status_code == 200
        section = read()["sections"][-1]
        key = section["key"]
        assert change("rename", 1, key=key, text="آزمون").status_code == 200
        token = uuid4().hex
        for applied in (True, False):
            result = change("add", key=key, text="اول", operation_id=token)
            assert result.json()["applied"] is applied
        assert change("add", key=key, text="دوم", operation_id=token).status_code == 409
        item = read()["sections"][-1]["items"][0]["id"]
        asyncio.run(maintenance.add_item("xray", key, "photo", "کپشن", "private-media"))
        assert change("edit", 1, key=key, item=item, text="قدیمی").status_code == 409
        assert change("edit", 2, key=key, item=item, text="جدید").status_code == 200
        assert change("down", 3, key=key, item=item).status_code == 200
        assert read()["sections"][-1]["items"][1]["text"] == "جدید"
        assert change("delete", 4, key=key, item=item).status_code == 200
        assert change("clear", 5, key=key).status_code == 200
        assert change("remove", 2, key=key).status_code == 200
        assert len(read()["sections"]) == 4
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE web_sessions SET created_at=unixepoch()-901")
        assert change("disable", 1).status_code == 403


def test_maintenance_photo_staging_and_private_delivery(tmp_path, monkeypatch):
    import base64
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from bme_bot.db import maintenance_repository
    from bme_bot.utils import maintenance_uploads as worker
    from test_web_broadcasts import PHOTO

    settings = replace(make_auth_settings(tmp_path), main_admin_id="42", maintenance_uploads=True)
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(settings.equipment_db_path))
    monkeypatch.setattr(config, "USERS_DB_PATH", str(settings.users_db_path))
    monkeypatch.setattr(config, "MAIN_ADMIN_CHAT_ID", "42")
    asyncio.run(app_connection.setup_users_database())
    asyncio.run(maintenance_repository.setup_tables())
    url = "/api/v1/admin/equipment/maintenance"
    media = url + "/media?device=xray&key=" + "a"*32
    context = SimpleNamespace(bot=AsyncMock())
    context.bot.send_photo.return_value = SimpleNamespace(photo=[SimpleNamespace(file_id="private-handle")])
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        client.headers.update({"Origin": "http://testserver"})
        headers = {"Content-Type": "image/png"}
        assert client.post(media, content=b"bad", headers=headers).status_code == 422
        for _ in range(2):
            assert client.post(media, content=base64.b64decode(PHOTO), headers=headers).json() == {"status": "pending"}
        assert not context.bot.send_photo.called
        asyncio.run(worker.tick(context))
        asyncio.run(worker.tick(context))
        context.bot.send_photo.assert_awaited_once()
        assert context.bot.send_photo.await_args.kwargs["chat_id"] == 42
        assert client.get(media).json() == {"status": "ready", "kind": "photo"}
        data = dict(device="xray", key="common_failures", expected=0, upload="a"*32,
                    operation_id="e"*32, text="نمونه", action="media")
        assert client.post(url, json=data).json()["applied"]
        assert not client.post(url, json=data).json()["applied"]
        assert "private-handle" not in client.get(url+"?device=xray").text
        rows = asyncio.run(maintenance_repository.get_items("xray", "common_failures"))
        assert rows == [("photo", "نمونه", "private-handle")]


def test_maintenance_video_checks(tmp_path):
    import subprocess
    import pytest
    from bme_web.maintenance_uploads import validate

    video = tmp_path / "small.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=64x64:d=1",
                    "-c:v", "libx264", "-movflags", "+faststart", str(video)], check=True)
    assert validate(video.read_bytes(), "video/mp4")[0] == "video"
    with pytest.raises(ValueError):
        validate(b"not a movie", "video/mp4")
