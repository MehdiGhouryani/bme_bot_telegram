import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from bme_bot.services import ai_service
from bme_web.app import create_app
from studentsbme.application.ai_assistant import AIServiceUnavailable
from studentsbme.infrastructure.litellm_web_provider import LiteLLMWebProvider
from studentsbme.registry import runtime, store, transport
from studentsbme.registry.commands import COMMAND

sys.path.insert(0, str(Path(__file__).parent))
from test_registry import settings, change, PROVIDER, URL, login_web_client  # noqa: F401


def setup(cfg, kind="openai"):
    pid = change(cfg, **{**PROVIDER, "kind": kind})["providers"][0]["id"]
    result = change(
        cfg,
        action="model",
        provider=pid,
        model="example",
        priority=1,
        timeout=12,
        cap=40,
        revision=1,
        route="general",
    )
    key = os.urandom(18).hex()
    change(cfg, action="stage", provider=pid, secret=key, revision=2)
    return dict(provider=pid, route="general", model_id=result["models"][0]["id"]), key


def mock_http(monkeypatch, handler):
    original = httpx.AsyncClient

    def factory(**kwargs):
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        return original(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(transport.httpx, "AsyncClient", factory)


def ok(content="OK"):
    return httpx.Response(
        200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
    )


def run_probe(cfg, target, revision):
    data = COMMAND.validate_python(dict(**target, action="probe", revision=revision))
    return asyncio.run(store.probe(cfg.users_db_path, 42, data, lambda *_: True))


@pytest.mark.parametrize("kind", ["openai", "anthropic", "gemini"])
def test_https_control_and_adapters(settings, monkeypatch, kind, caplog):
    target, key = setup(settings, kind)
    path = settings.users_db_path
    monkeypatch.setattr(ai_service.config, "USERS_DB_PATH", str(path))
    calls = []

    def respond(request):
        assert str(request.url) == transport.ENDPOINTS[kind]
        payload = json.loads(request.content)
        assert payload["model"] == "example"
        assert (
            payload.get("max_completion_tokens", payload.get("max_tokens"))
            == [16, 21, 30][len(calls)]
        )
        calls.append(payload["messages"][-1]["content"])
        answer = "OK" if len(calls) == 1 else "answer"
        if kind == "anthropic":
            assert request.headers["x-api-key"] == key
            return httpx.Response(
                200, json={"content": [{"type": "text", "text": answer}], "stop_reason": "end_turn"}
            )
        assert request.headers["authorization"] == "Bearer " + key
        return ok(answer)

    mock_http(monkeypatch, respond)
    web = LiteLLMWebProvider(
        registry_path=path,
        primary_model="",
        fallback_models=[],
        api_keys={},
        request_timeout_seconds=20,
        chain_timeout_seconds=30,
        max_output_tokens=30,
    )
    assert not asyncio.run(runtime.ready(path, "ask", False))
    with TestClient(create_app(settings)) as client:
        login_web_client(client, settings)
        client.headers.update({"Origin": "https://testserver"})
        url = "https://testserver" + URL
        assert client.post(url, json=dict(**target, action="enable", revision=3)).status_code == 409
        tested = client.post(url, json=dict(**target, action="probe", revision=3))
        assert tested.json()["models"][0]["verified"] and key not in tested.text
        active = client.post(url, json=dict(**target, action="enable", revision=4))
        assert active.json()["models"][0]["enabled"] and key not in active.text
    assert asyncio.run(ai_service.ready("general"))
    assert asyncio.run(ai_service.ask("bot", "system", max_tokens=21))[0] == "answer"
    assert asyncio.run(web.ask("web", "system"))[0] == "answer"
    stats = store.read(path)["models"][0]["stats"]
    assert stats["calls"] == 2 and stats["success_pct"] == 100 and stats["usd"] is None
    assert (
        calls == ["Return O followed by K without spaces.", "bot", "web"] and key not in caplog.text
    )
    change(settings, action="fallback", route="general", legacy=False, revision=5)
    change(settings, **target, action="disable", revision=6)
    assert not asyncio.run(runtime.ready(path, "ask", True))
    with pytest.raises(AIServiceUnavailable):
        asyncio.run(web.ask("web", "system"))


@pytest.mark.parametrize(
    "status,expected",
    [(401, "auth"), (403, "auth"), (429, "limited"), (503, "upstream"), (302, "rejected"), (200, "invalid")],
)
def test_probe_rejects_bad_responses(settings, monkeypatch, status, expected):
    target, key = setup(settings)
    seen = []

    def respond(req):
        seen.append(req.url)
        return httpx.Response(
            status, headers={"location": "https://example.invalid"}, json={"raw": key}
        )

    mock_http(monkeypatch, respond)
    result = run_probe(settings, target, 3)
    assert result["models"][0]["result"] == expected and key not in str(result) and len(seen) == 1
    with pytest.raises(store.Conflict):
        change(settings, action="enable", revision=4, **target)
    with pytest.raises(store.Conflict):
        run_probe(settings, target, 4)


def test_proof_expiry_and_config_invalidation(settings, monkeypatch):
    target, _ = setup(settings)
    mock_http(monkeypatch, lambda _: ok())
    run_probe(settings, target, 3)
    with sqlite3.connect(settings.users_db_path) as db:
        db.execute("UPDATE ai_provider_test_runs SET created=unixepoch()-601")
    with pytest.raises(store.Conflict):
        change(settings, **target, action="enable", revision=4)
    run_probe(settings, target, 4)
    change(settings, **target, action="priority", priority=8, revision=5)
    with pytest.raises(store.Conflict):
        change(settings, **target, action="enable", revision=6)


def test_key_rotation_and_subprocess_snapshot(settings, monkeypatch):
    target, key = setup(settings)
    mock_http(monkeypatch, lambda _: ok())
    run_probe(settings, target, 3)
    change(settings, **target, action="enable", revision=4)
    path = settings.users_db_path
    old = runtime.snapshot(path, "ask")[0][0]
    assert old.secret == key and key not in repr(old)
    new = os.urandom(22).hex()
    change(settings, provider=target["provider"], action="stage", secret=new, revision=5)
    assert runtime.snapshot(path, "ask")[0][0] == old
    run_probe(settings, target, 6)
    change(settings, **target, action="enable", revision=7)
    assert old.secret == key and runtime.snapshot(path, "ask")[0][0].secret == new
    code = """import sys
from studentsbme.registry.runtime import snapshot
for line in sys.stdin:
 print(len(snapshot(sys.argv[1],'general')[0]),flush=True)
"""
    with subprocess.Popen(
        [sys.executable, "-c", code, str(path)],
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        try:
            for expected in ("1", "0"):
                proc.stdin.write("read\n")
                proc.stdin.flush()
                assert proc.stdout.readline().strip() == expected
                if expected == "1":
                    change(settings, **target, action="disable", revision=8)
        finally:
            proc.stdin.close()


@pytest.mark.parametrize(
    "status", ["auth", "limited", "timeout", "upstream", "unknown", "truncated", "blocked"]
)
def test_safe_fallback_and_quarantine(settings, monkeypatch, status):
    target, _ = setup(settings)
    mock_http(monkeypatch, lambda _: ok())
    run_probe(settings, target, 3)
    change(settings, **target, action="enable", revision=4)
    path = settings.users_db_path
    legacy = AsyncMock(return_value=("previous", "old"))
    monkeypatch.setattr(transport, "complete", AsyncMock(return_value=transport.Reply(status)))
    call = runtime.ask(path, "ask", "system", "private", 30, 10, 20, None, legacy)
    if status in ("auth", "limited"):
        assert asyncio.run(call) == ("previous", "old")
        legacy.assert_awaited_once()
        assert not runtime.snapshot(path, "general")[0]
        provider = store.read(path)["providers"][0]
        assert provider["active"] and provider["quarantined"] == (status == "auth")
    else:
        from studentsbme.application.ai_assistant import AIResponseEmpty, AIResponseIncomplete

        with pytest.raises(
            {"truncated": AIResponseIncomplete, "blocked": AIResponseEmpty}.get(
                status, AIServiceUnavailable
            )
        ):
            asyncio.run(call)
        legacy.assert_not_awaited()
        if status in ("timeout", "upstream"):
            assert not runtime.snapshot(path, "general")[0]
            assert not store.read(path)["providers"][0]["quarantined"]


def test_multi_model_swap_priority_and_revoke(settings, monkeypatch):
    first, key = setup(settings)
    pid = first["provider"]
    path = settings.users_db_path
    mock_http(monkeypatch, lambda _: ok())
    run_probe(settings, first, 3)
    change(settings, **first, action="enable", revision=4)
    data = change(
        settings,
        action="model",
        provider=pid,
        model="second",
        priority=2,
        timeout=10,
        cap=40,
        revision=5,
        route="general",
    )
    second = {**first, "model_id": data["models"][1]["id"]}
    run_probe(settings, second, 6)
    change(settings, **second, action="enable", revision=7)
    change(settings, **first, action="priority", priority=3, revision=8)
    assert [t.model for t in runtime.snapshot(path, "general")[0]] == ["second", "example"]
    new = os.urandom(18).hex()
    change(settings, action="stage", provider=pid, secret=new, revision=9)
    run_probe(settings, second, 10)
    with pytest.raises(store.Conflict):
        change(settings, **second, action="enable", revision=11)
    assert {t.secret for t in runtime.snapshot(path, "general")[0]} == {key}
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TRIGGER stop_swap BEFORE UPDATE OF slot ON ai_credentials
         BEGIN SELECT RAISE(ABORT,'test'); END""")
    run_probe(settings, first, 11)
    with pytest.raises(sqlite3.IntegrityError):
        change(settings, **second, action="enable", revision=12)
    assert {t.secret for t in runtime.snapshot(path, "general")[0]} == {key}
    with sqlite3.connect(path) as db:
        db.execute("DROP TRIGGER stop_swap")
    change(settings, **second, action="enable", revision=12)
    assert {t.secret for t in runtime.snapshot(path, "general")[0]} == {new}
    result = change(settings, action="revoke", provider=pid, revision=13)
    assert not result["providers"][0]["active"]
    assert not any(m["enabled"] for m in result["models"])
    assert runtime.snapshot(path, "general")[0] == ()


def test_cancelled_probe_never_activates(settings, monkeypatch):
    target, _ = setup(settings)

    async def cancel(*args):
        raise asyncio.CancelledError

    monkeypatch.setattr(transport, "complete", cancel)
    with pytest.raises(asyncio.CancelledError):
        run_probe(settings, target, 3)
    assert store.read(settings.users_db_path)["models"][0]["result"] == "interrupted"
    with pytest.raises(store.Conflict):
        change(settings, **target, action="enable", revision=4)


def test_upgrade_v1_with_drafts(tmp_path):
    import aiosqlite
    from types import SimpleNamespace
    from studentsbme.registry.schema import MIGRATIONS
    from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner
    from bme_web.registry_cli import maintain

    p = tmp_path / "old.db"
    runner = SQLiteMigrationRunner(
        lambda: aiosqlite.connect(p), MIGRATIONS[:1], history_table="ai_registry_migrations"
    )
    assert asyncio.run(runner.apply_pending()) == (1,)
    with sqlite3.connect(p) as db:
        db.execute("INSERT INTO ai_providers VALUES('p','name','openai','litellm',0)")
        db.execute("INSERT INTO ai_models VALUES('m','p','model','chat',20,100,0)")
        db.execute("INSERT INTO ai_route_models VALUES('general','m',1)")
    assert runtime.snapshot(p, "ask") == ((), True)
    cfg = SimpleNamespace(users_db_path=p, equipment_db_path=tmp_path / "devices.db")
    assert maintain(cfg, "migrate") == {"applied": (2, 3), "backup": True}
    assert maintain(cfg, "migrate")["applied"] == ()
    assert not store.read(p)["models"][0]["enabled"]
    assert runtime.snapshot(p, "ask") == ((), True)


def test_usage_pricing_is_optional_and_counts_only_measured_responses(settings, monkeypatch):
    from studentsbme.registry import metrics

    target, _ = setup(settings)
    path = settings.users_db_path
    model = transport.Target("ref", target["model_id"], "openai", "example", 5, 80, "")
    response = transport.Reply("ok", usage={"prompt_tokens": 100, "completion_tokens": 50})
    monkeypatch.setenv("BME_MODEL_RATES_USD", '{"openai/example":[2,4]}')
    metrics.record(path, model, "general", response, 300)
    metrics.record(path, model, "general", transport.Reply("limited"), 100)
    monkeypatch.setenv("BME_MODEL_RATES_USD", "invalid")
    metrics.record(path, model, "general", response, 200)
    stats = store.read(path)["models"][0]["stats"]
    assert stats == dict(calls=3, success_pct=66.7, mean_ms=200, inputs=200, outputs=100,
                         measured=2, priced=1, usd=0.0004)
