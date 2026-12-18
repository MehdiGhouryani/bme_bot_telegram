import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_shared_stack(tmp_path):
    users = tmp_path / "users.db"
    equipment = tmp_path / "equipment.db"
    with closing(sqlite3.connect(equipment)) as db:
        db.execute("CREATE TABLE information(name TEXT)")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), Token="fixture",
               WEB_TELEGRAM_BOT_USERNAME="fixture_bot", WEB_COOKIE_SECURE="true",
               USERS_DB_PATH=str(users), EQUIPMENT_DB_PATH=str(equipment),
               WEB_USERS_DB_PATH="", WEB_EQUIPMENT_DB_PATH="", SHOP_TESTERS="",
               DATA_DIR=str(ROOT / "data"), WEB_DATA_DIR="")
    subprocess.run([sys.executable, "-c", """
import sys, asyncio, os, sqlite3
sys.path.insert(0, "deploy")
import stack
cfg = stack.configure()
stack.prepare(cfg, True)
from bme_bot import config
assert str(cfg.users_db_path) == config.USERS_DB_PATH
assert str(cfg.equipment_db_path) == config.EQUIPMENT_DB_PATH
with sqlite3.connect(cfg.users_db_path) as db:
    db.execute("INSERT INTO users(user_id) VALUES(123)")
stack.prepare(cfg, False)
asyncio.run(stack.verify())
with sqlite3.connect(cfg.users_db_path) as db:
    assert db.execute("SELECT user_id FROM users").fetchall() == [(123,)]
from fastapi.testclient import TestClient
from bme_web.app import app
from bme_bot.handlers import start
from bme_bot.db import users_repository, feature_limits_repository, admins_repository, ai_usage_repository
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

async def sync_checks(repo):
    await admins_repository.add_admin(123, 1)
    assert "123" in await repo.get_dynamic_admin_ids()
    await admins_repository.remove_admin(123)
    assert "123" not in await repo.get_dynamic_admin_ids()
    await feature_limits_repository.set_daily_limit("ai", 1)
    assert await repo.daily_quota(123) == (1, 1)
    results = await asyncio.gather(*(
        adapter.reserve_ai_usage(123)
        for adapter in [repo, ai_usage_repository] * 10
    ))
    winners = [ticket for ok, _, ticket in results if ok]
    assert len(winners) == 1
    reservation = winners[0]
    assert await repo.complete_ai_reservation(reservation)
    assert not (await ai_usage_repository.check_ai_limit(123))[0]
    assert await repo.daily_quota(123) == (1, 0)

origin = "https://example.org"
with TestClient(app, base_url=origin, headers={"Origin": origin}) as client:
    link = client.post("/api/v1/auth/telegram/link/start").json()
    payload = parse_qs(urlsplit(link["deep_link"]).query)["start"][0]
    update = SimpleNamespace(effective_user=SimpleNamespace(id=123, username="tester"),
                             effective_chat=SimpleNamespace(id=123, type="private"),
                             effective_message=SimpleNamespace(reply_text=AsyncMock()))
    asyncio.run(start.start(update, SimpleNamespace(args=[payload], user_data={})))
    result = client.post("/api/v1/auth/telegram/link/complete", json={"request_id": link["request_id"]})
    assert result.json()["user_id"] == 123
    assert client.get("/api/v1/auth/me").status_code == 200
    asyncio.run(sync_checks(app.state.ai_usage_repository))
    asyncio.run(users_repository.set_banned(123, True))
    assert client.get("/api/v1/auth/me").status_code == 401
assert "Token" not in stack.web_env()
for bad in (str(cfg.equipment_db_path), str(cfg.users_db_path) + ".other"):
    os.environ["WEB_USERS_DB_PATH"] = bad
    try:
        stack.configure()
    except RuntimeError:
        continue
    raise AssertionError("mismatch accepted")
"""], cwd=ROOT, env=env, check=True, timeout=60)


@pytest.mark.asyncio
async def test_private_launch(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from bme_bot.handlers.start import open_web

    reply = AsyncMock()
    update = SimpleNamespace(effective_chat=SimpleNamespace(type="private"),
                             effective_message=SimpleNamespace(reply_text=reply))
    monkeypatch.setenv("WEB_APP_URL", "https://example.org/")
    await open_web(update, None)
    button = reply.call_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.web_app.url == "https://example.org/"
    update.effective_chat.type = "group"
    await open_web(update, None)
    assert reply.await_count == 1
