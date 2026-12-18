import asyncio
import base64
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from telegram.error import RetryAfter

from bme_bot.utils.broadcast_worker import deliver
from bme_web.app import create_app
from studentsbme.infrastructure import broadcasts

sys.path.insert(0, str(Path(__file__).parent))
from test_web_auth_api import make_auth_settings, login_web_client

URL = "/api/v1/admin/broadcasts"
JOB = "a" * 32
PHOTO = "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEklEQVR4nGP8z4AdMOEQH6QSAM1BAQ/oQeJvAAAAAElFTkSuQmCC"


def prepare(tmp_path):
    settings = replace(make_auth_settings(tmp_path), main_admin_id="42", broadcast_enabled=True)
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("ALTER TABLE users ADD COLUMN chat_id TEXT")
        db.execute("UPDATE users SET chat_id='42' WHERE user_id=42")
        db.execute("INSERT INTO users VALUES (43,0,'43'),(44,1,'44'),(45,0,'-100')")
        db.execute("""CREATE TABLE admin_actions(admin_id INTEGER,action TEXT,target TEXT,
                     timestamp TEXT,operation_id TEXT UNIQUE)""")
    return settings


def test_owner_preview_confirm_and_worker(tmp_path):
    cfg = prepare(tmp_path)
    db = cfg.users_db_path
    bot = AsyncMock()
    preview = dict(action="preview", job=JOB, caption="نمونه", photo=PHOTO)
    with TestClient(create_app(cfg)) as client:
        assert client.get(URL).status_code == 401
        login_web_client(client, cfg)
        assert client.post(URL, json=preview).status_code == 403
        client.headers["Origin"] = "http://testserver"
        assert client.post(URL, json=dict(preview, photo="bad")).status_code == 422
        result = client.post(URL, json=preview)
        assert result.status_code == 200, result.text
        assert result.json()["total"] == 2 and result.json()["image"].startswith("data:image/png")
        assert not broadcasts.claim(db, 42)
        command = dict(action="confirm", job=JOB, count=2, revision=0)
        assert client.post(URL, json=dict(command, count=1)).status_code == 409
        assert client.post(URL, json=command).status_code == 200
        assert client.post(URL, json=command).status_code == 409
        assert client.post(URL, json=dict(command, action="pause", revision=1)).status_code == 200
        assert not broadcasts.claim(db, 42)
        assert client.post(URL, json=dict(command, action="resume", revision=2)).status_code == 200
        with sqlite3.connect(db) as connection:
            connection.execute("UPDATE users SET is_banned=1 WHERE user_id=43")
        assert asyncio.run(deliver(bot, db, 42))
        bot.send_photo.assert_awaited_once()
        assert bot.send_photo.await_args.kwargs["chat_id"] == 42
        assert bot.send_photo.await_args.kwargs["photo"].startswith(base64.b64decode(PHOTO)[:8])
        assert not asyncio.run(deliver(bot, db, 42))
        assert not broadcasts.claim(db, 42)
        job = client.get(URL).json()["jobs"][0]
        assert job["state"] == "done" and job["counts"] == {"sent": 1, "skipped": 1}
        assert "caption" not in job and "photo" not in job


def test_uncertain_delivery_and_rate_limit(tmp_path):
    cfg = prepare(tmp_path)
    path = cfg.users_db_path
    with TestClient(create_app(cfg)) as client:
        login_web_client(client, cfg)
        client.headers["Origin"] = "http://testserver"
        assert client.post(URL, json=dict(action="preview", job=JOB, caption="پیام")).status_code == 200
        assert client.post(URL, json=dict(action="confirm", job=JOB, count=2)).status_code == 200
        bot = AsyncMock()
        bot.send_message.side_effect = RetryAfter(60)
        assert not asyncio.run(deliver(bot, path, 42))
        assert not broadcasts.claim(path, 42)
        with sqlite3.connect(path) as db:
            db.execute("UPDATE web_broadcasts SET next_at=0")
        assert broadcasts.claim(path, 42)[1] == 42
        with sqlite3.connect(path) as db:
            db.execute("UPDATE web_deliveries SET started=0")
        bot.send_message.side_effect = TimeoutError
        asyncio.run(deliver(bot, path, 42))
        assert not broadcasts.claim(path, 42)
        assert client.get(URL).json()["jobs"][0]["counts"] == {"unknown": 2}


def test_cancel_and_stale_audience(tmp_path):
    cfg = prepare(tmp_path)
    with TestClient(create_app(cfg)) as client:
        login_web_client(client, cfg)
        client.headers["Origin"] = "http://testserver"
        assert client.post(URL, json=dict(action="preview", job=JOB, caption="پیام")).status_code == 200
        with sqlite3.connect(cfg.users_db_path) as db:
            db.execute("UPDATE users SET chat_id=NULL WHERE user_id=43")
        assert client.post(URL, json=dict(action="confirm", job=JOB, count=2)).status_code == 409
        assert client.post(URL, json=dict(action="cancel", job=JOB, count=2)).status_code == 200
        assert not broadcasts.claim(cfg.users_db_path, 42)


def test_disabled_owner_and_expired_session(tmp_path):
    cfg = prepare(tmp_path)
    message = dict(action="preview", job=JOB, caption="نمونه")
    for settings in (replace(cfg, broadcast_enabled=False), replace(cfg, main_admin_id="99")):
        with TestClient(create_app(settings)) as client:
            login_web_client(client, settings)
            client.headers["Origin"] = "http://testserver"
            assert client.post(URL, json=message).status_code == 403
    with TestClient(create_app(cfg)) as client:
        login_web_client(client, cfg)
        client.headers["Origin"] = "http://testserver"
        with sqlite3.connect(cfg.users_db_path) as db:
            db.execute("UPDATE web_sessions SET created_at=unixepoch()-901")
        assert client.post(URL, json=message).status_code == 403


def test_concurrent_claims_are_distinct(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    cfg = prepare(tmp_path)
    path = cfg.users_db_path
    with TestClient(create_app(cfg)) as client:
        login_web_client(client, cfg)
        client.headers["Origin"] = "http://testserver"
        assert client.post(URL, json=dict(action="preview", job=JOB, caption="پیام")).status_code == 200
        assert client.post(URL, json=dict(action="confirm", job=JOB, count=2)).status_code == 200
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: broadcasts.claim(path, 42), range(4)))
        assert sorted(row[1] for row in results if row) == [42, 43]
