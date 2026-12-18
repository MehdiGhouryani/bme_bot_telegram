import base64
import os
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from bme_web.app import create_app
from bme_web.registry_cli import maintain
from studentsbme.registry import store, vault
from studentsbme.registry.commands import COMMAND

sys.path.insert(0, str(Path(__file__).parent))
from test_web_auth_api import login_web_client, make_auth_settings

URL = "/api/v1/admin/registry"
PROVIDER = dict(action="provider", revision=0, name="Example", kind="openai")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    cfg = replace(make_auth_settings(tmp_path), main_admin_id="42")
    for version in ("V1", "V2"):
        monkeypatch.setenv(
            "AI_CREDENTIALS_MASTER_KEY_" + version, base64.b64encode(os.urandom(32)).decode()
        )
    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v1")
    assert maintain(cfg, "migrate")["applied"] == (1, 2, 3)
    return cfg


def change(cfg, **data):
    return store.change(cfg.users_db_path, 42, COMMAND.validate_python(data), lambda *_: True)


def test_install_backup_upgrade_and_isolation(tmp_path):
    cfg = SimpleNamespace(users_db_path=tmp_path / "u", equipment_db_path=tmp_path / "e")
    assert maintain(cfg, "migrate") == {"applied": (1, 2, 3), "backup": False}
    with sqlite3.connect(cfg.users_db_path) as db:
        assert db.execute("SELECT sum(include_legacy_fallback) FROM ai_routes").fetchone() == (5,)
        db.execute("CREATE TABLE sample(x)")
    assert maintain(cfg, "migrate") == {"applied": (), "backup": True}
    with sqlite3.connect(next(tmp_path.glob(".registry-*.bak"))) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        db.execute("SELECT * FROM sample")
    cfg.equipment_db_path = cfg.users_db_path
    with pytest.raises(ValueError):
        maintain(cfg, "migrate")


def test_conflicting_writers_and_route_rollback(settings):
    def write(_):
        try:
            return change(settings, **PROVIDER)
        except store.Conflict:
            return None

    with ThreadPoolExecutor(2) as pool:
        (result,) = [r for r in pool.map(write, range(2)) if r]
    pid = result["providers"][0]["id"]
    model = dict(
        action="model",
        provider=pid,
        model="example",
        priority=1,
        timeout=30,
        cap=512,
        revision=1,
        route="general",
    )
    first = change(settings, **model)
    with pytest.raises(sqlite3.IntegrityError):
        change(settings, **{**model, "revision": 2, "model": "other"})
    assert store.read(settings.users_db_path) == first
    with sqlite3.connect(settings.users_db_path) as db:
        assert db.execute("SELECT enabled FROM ai_models").fetchall() == [(0,)]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM ai_registry_events")
    second = change(settings, **{**model, "revision": 2, "route": "quiz"})
    assert second["models"][0]["id"] == second["models"][1]["id"]
    for i, entry in enumerate(second["models"]):
        change(
            settings,
            action="remove_model",
            revision=3 + i,
            provider=pid,
            model_id=entry["id"],
            route=entry["route"],
        )
    assert not change(settings, action="remove_provider", revision=5, provider=pid)["providers"]


def test_vault_rotation_and_atomic_failure(settings, monkeypatch):
    secret = os.urandom(26).hex()
    for i in range(2):
        data = change(settings, **{**PROVIDER, "revision": 2 * i, "name": str(i)})
        pid = data["providers"][i]["id"]
        change(settings, action="stage", revision=2 * i + 1, provider=pid, secret=secret)

    def rows():
        with sqlite3.connect(settings.users_db_path) as db:
            return db.execute(
                "SELECT provider_id,id,slot,ciphertext,nonce,key_version,fingerprint FROM ai_credentials ORDER BY rowid"
            ).fetchall()

    initial = rows()
    assert initial[0][4] != initial[1][4]
    with pytest.raises(vault.SecretStoreIntegrityError):
        vault.unseal("wrong", initial[0][3:])
    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v2")
    assert maintain(settings, "rotate")["count"] == 2
    assert rows() == initial
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("UPDATE ai_credentials SET nonce=zeroblob(12) WHERE id=?", (initial[1][1],))
    with pytest.raises(vault.SecretStoreIntegrityError):
        maintain(settings, "rotate", True)
    assert rows()[0] == initial[0]
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("UPDATE ai_credentials SET nonce=? WHERE id=?", (initial[1][4], initial[1][1]))
    assert maintain(settings, "rotate", True)["count"] == 2
    monkeypatch.delenv("AI_CREDENTIALS_MASTER_KEY_V1")
    for row in rows():
        assert row[5] == "v2" and vault.unseal(":".join(row[:3]), row[3:]) == secret
    assert maintain(settings, "rotate", True)["count"] == 0


def test_api_secret_transport_and_redaction(settings, caplog, monkeypatch):
    secret = os.urandom(32).hex()
    with TestClient(create_app(settings)) as client:
        assert client.get(URL).status_code == 401
        login_web_client(client, settings)
        assert client.post(URL, json=PROVIDER).status_code == 403
        client.headers.update({"Origin": "http://testserver"})
        result = client.post(URL, json=PROVIDER)
        assert result.status_code == 200, result.text
        pid = result.json()["providers"][0]["id"]
        stage = dict(action="stage", provider=pid, revision=1, secret=secret)
        assert client.post(URL, json=stage).status_code == 403
        secure = "https://testserver" + URL
        client.headers.update({"Origin": "https://testserver"})
        for extra in ({"endpoint": "https://example.org"}, {"secret": secret + "\n"}):
            rejected = client.post(secure, json={**stage, **extra})
            assert rejected.status_code == 422 and secret not in rejected.text
        assert client.post(secure, json={**stage, "secret": "a" * 9000}).status_code == 413
        with monkeypatch.context() as m:
            m.delenv("AI_CREDENTIALS_MASTER_KEY_V1")
            assert client.post(secure, json=stage).status_code == 503
        ok = client.post(secure, json=stage)
        assert ok.status_code == 200, ok.text
        assert ok.headers["cache-control"] == "no-store" and secret not in ok.text
        assert ok.json()["providers"][0]["candidate"]
        assert client.post(secure, json={**stage, "revision": 2}).status_code == 409
        assert secret not in client.get(secure).text and secret not in caplog.text
        assert secret.encode() not in settings.users_db_path.read_bytes()
        discard = dict(action="discard", revision=2, provider=pid)
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE web_sessions SET created_at=unixepoch()-901")
        assert client.post(secure, json=discard).status_code == 403
        with sqlite3.connect(settings.users_db_path) as db:
            db.execute("UPDATE web_sessions SET created_at=last_seen_at")
        assert not client.post(secure, json=discard).json()["providers"][0]["candidate"]


def test_secondary_admin_denied(settings):
    cfg = replace(settings, main_admin_id="777", admin_ids=("42",))
    with TestClient(create_app(cfg)) as client:
        login_web_client(client, cfg)
        assert client.get(URL).status_code == 403
        assert (
            client.post(URL, json=PROVIDER, headers={"Origin": "http://testserver"}).status_code
            == 403
        )
