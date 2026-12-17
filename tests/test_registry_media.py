import asyncio
import base64
import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from bme_bot import config
from bme_bot.services import ocr_service, stt_service
from studentsbme.registry import media, runtime, store, transport

sys.path.insert(0, str(Path(__file__).parent))
from test_registry import settings, change, PROVIDER  # noqa: F401
from test_registry_text import mock_http, ok, run_probe


def draft(cfg, monkeypatch, kind, route):
    monkeypatch.setattr(config, "USERS_DB_PATH", str(cfg.users_db_path))
    pid = change(cfg, **{**PROVIDER, "kind": kind})["providers"][0]["id"]
    row = change(
        cfg,
        action="model",
        provider=pid,
        model="example",
        route=route,
        priority=1,
        timeout=10,
        cap=128,
        revision=1,
    )
    secret = os.urandom(18).hex()
    change(cfg, action="stage", revision=2, provider=pid, secret=secret)
    return dict(provider=pid, model_id=row["models"][0]["id"], route=route), secret


@pytest.mark.parametrize("kind", ["openai", "gemini", "anthropic"])
def test_ocr_probe_then_bot(settings, monkeypatch, kind, caplog):
    target, key = draft(settings, monkeypatch, kind, "vision")
    images = []

    def handler(req):
        assert str(req.url) == transport.ENDPOINTS[kind]
        payload = json.loads(req.content)
        block = payload["messages"][-1]["content"][0]
        if kind == "anthropic":
            assert req.headers["x-api-key"] == key
            encoded = block["source"]["data"]
        else:
            assert req.headers["authorization"] == "Bearer " + key
            encoded = block["image_url"]["url"].split(",")[1]
        images.append(base64.b64decode(encoded))
        text = "BME 42" if len(images) == 1 else "متن خصوصی"
        if kind == "anthropic":
            return httpx.Response(
                200, json={"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}
            )
        return ok(text)

    mock_http(monkeypatch, handler)
    result = run_probe(settings, target, 3)
    assert result["models"][0]["verified"]
    change(settings, **target, action="enable", revision=4)
    monkeypatch.setattr(ocr_service, "is_configured", lambda: False)
    assert asyncio.run(ocr_service.ready())
    assert not runtime.snapshot(settings.users_db_path, "general")[0]
    image = b"\xff\xd8\xffuser-image"
    reply = asyncio.run(ocr_service.extract_text(image))
    assert reply.text == "متن خصوصی" and reply.provider == kind + "/example"
    assert images[0].startswith(b"\x89PNG") and images[1] == image
    assert "متن خصوصی" not in caplog.text and key not in caplog.text


@pytest.mark.parametrize("kind", ["openai", "gemini"])
def test_audio_probe_voice_and_upload(settings, monkeypatch, kind, caplog):
    target, key = draft(settings, monkeypatch, kind, "audio")
    seen = []

    def handler(req):
        assert b"private-name" not in req.content
        text = "Blue seven." if not seen else "رونوشت"
        if kind == "openai":
            assert req.url.path == "/v1/audio/transcriptions"
            assert req.headers["authorization"] == "Bearer " + key
            assert b'filename="audio.' in req.content
            seen.append(req.content)
            return httpx.Response(200, json={"text": text})
        assert req.headers["x-goog-api-key"] == key and key not in str(req.url)
        assert req.url.path.endswith("/example:generateContent")
        part = json.loads(req.content)["contents"][0]["parts"][1]
        seen.append(base64.b64decode(part["inlineData"]["data"]))
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]},
        )

    mock_http(monkeypatch, handler)
    assert run_probe(settings, target, 3)["models"][0]["verified"]
    change(settings, **target, action="enable", revision=4)
    monkeypatch.setattr(stt_service, "is_configured", lambda: False)
    assert asyncio.run(stt_service.ready())
    for name in ("voice.ogg", "private-name.wav"):
        result = asyncio.run(stt_service.transcribe(b"sample-data", name))
        assert result.text == "رونوشت" and result.provider == kind + "/example"
    assert len(seen) == 3 and b"sample-data" not in seen[0] and b"sample-data" in seen[2]
    assert key not in caplog.text and "private-name" not in caplog.text


def test_capability_isolation_and_shared_key(settings, monkeypatch):
    target, _ = draft(settings, monkeypatch, "openai", "vision")
    pid = target["provider"]
    models = change(
        settings,
        action="model",
        provider=pid,
        model="example",
        route="audio",
        priority=1,
        timeout=10,
        cap=128,
        revision=3,
    )["models"]
    audio = dict(
        target, model_id=next(x["id"] for x in models if x["route"] == "audio"), route="audio"
    )
    mock_http(
        monkeypatch,
        lambda req: ok("BME42")
        if "chat" in req.url.path
        else httpx.Response(200, json={"text": "blue 7"}),
    )
    run_probe(settings, target, 4)
    with pytest.raises(store.Conflict):
        change(settings, **audio, action="enable", revision=5)
    change(settings, **target, action="enable", revision=5)
    run_probe(settings, audio, 6)
    change(settings, **audio, action="enable", revision=7)
    change(settings, action="stage", provider=pid, revision=8, secret=os.urandom(20).hex())
    run_probe(settings, audio, 9)
    with pytest.raises(store.Conflict):
        change(settings, **audio, action="enable", revision=10)
    run_probe(settings, target, 10)
    change(settings, **audio, action="enable", revision=11)
    assert (
        runtime.snapshot(settings.users_db_path, "vision")[0][0].credential
        == runtime.snapshot(settings.users_db_path, "audio")[0][0].credential
    )


@pytest.mark.parametrize(
    "status", ["timeout", "truncated", "invalid", "unknown", "limited", "cancel"]
)
def test_media_failure_no_unapproved_retry(settings, monkeypatch, status):
    target, _ = draft(settings, monkeypatch, "openai", "audio")
    mock_http(monkeypatch, lambda _: httpx.Response(200, json={"text": "blue seven"}))
    run_probe(settings, target, 3)
    change(settings, **target, action="enable", revision=4)
    change(settings, action="fallback", route="audio", legacy=False, revision=5)
    legacy = AsyncMock()
    monkeypatch.setattr(stt_service, "_transcribe_from_providers", legacy)
    send = AsyncMock(return_value=transport.Reply(status))
    if status == "cancel":
        send.side_effect = asyncio.CancelledError
    monkeypatch.setattr(media, "audio", send)
    expected = {"cancel": asyncio.CancelledError, "limited": stt_service.SttServiceUnavailable}.get(
        status, stt_service.SttProviderError
    )
    with pytest.raises(expected):
        asyncio.run(stt_service.transcribe(b"audio"))
    send.assert_awaited_once()
    legacy.assert_not_awaited()


def test_explicit_legacy_and_dynamic_priority(settings, monkeypatch):
    target, _ = draft(settings, monkeypatch, "openai", "vision")
    mock_http(monkeypatch, lambda _: ok("BME42"))
    run_probe(settings, target, 3)
    change(settings, **target, action="enable", revision=4)
    change(settings, **target, action="priority", priority=7, revision=5)
    legacy = AsyncMock(return_value=ocr_service.OcrResult("fallback", "previous"))
    monkeypatch.setattr(ocr_service, "_extract_text_from_providers", legacy)
    monkeypatch.setattr(media, "vision", AsyncMock(return_value=transport.Reply("limited")))
    assert asyncio.run(ocr_service.extract_text(b"image")).provider == "previous"
    assert not runtime.snapshot(settings.users_db_path, "vision")[0]
    change(settings, **target, action="disable", revision=6)
    assert not store.read(settings.users_db_path)["models"][0]["enabled"]


@pytest.mark.parametrize("route", ["vision", "audio"])
def test_wrong_media_proof(settings, monkeypatch, route):
    target, _ = draft(settings, monkeypatch, "openai", route)
    mock_http(
        monkeypatch,
        lambda req: ok("OK")
        if "chat" in req.url.path
        else httpx.Response(200, json={"text": "OK"}),
    )
    assert run_probe(settings, target, 3)["models"][0]["result"] == "invalid"
    with pytest.raises(store.Conflict):
        change(settings, **target, action="enable", revision=4)


def test_media_error_label_omits_raw_details():
    from bme_bot.services.media_registry import error_label

    assert error_label(RuntimeError("401 private data")) == "401 Unauthorized"
    assert error_label(RuntimeError("private filename")) == "RuntimeError"


def test_media_label_cannot_reuse_text_adapter(settings):
    with pytest.raises(runtime.AIServiceUnavailable):
        asyncio.run(
            runtime.ask(
                settings.users_db_path, "audio", "system", "question", 32, 5, 10, None, AsyncMock()
            )
        )
