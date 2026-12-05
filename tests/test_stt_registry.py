from __future__ import annotations

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from bme_bot import config
from bme_bot.db import (
    ai_model_repository,
    ai_provider_repository,
    ai_route_repository,
)
from bme_bot.db.ai_registry_schema import setup_ai_registry_tables
from bme_bot.db.app_connection import setup_users_database
from bme_bot.services import ai_runtime_router, ai_secret_store, stt_service


@pytest_asyncio.fixture
async def audio_registry_db(tmp_path, monkeypatch):
    db_path = tmp_path / "stt_audio_registry.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await setup_users_database()
    await setup_ai_registry_tables()

    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v1")
    monkeypatch.setenv(
        "AI_CREDENTIALS_MASTER_KEY_V1",
        base64.b64encode(bytes(range(32))).decode("ascii"),
    )
    monkeypatch.setattr(config, "STT_PROVIDER_ORDER", ["registry_audio"])
    monkeypatch.setattr(config, "STT_CHAIN_TIMEOUT_SECONDS", 15)
    monkeypatch.setattr(config, "STT_REQUEST_TIMEOUT_SECONDS", 5)

    async def allow_test_base(api_base: str) -> str:
        return api_base

    monkeypatch.setattr(ai_runtime_router, "validate_public_https_base", allow_test_base)
    return db_path


async def _audio_model(name: str, external_id: str, api_key: str):
    provider = await ai_provider_repository.create_provider(
        display_name=name,
        provider_kind="custom",
        protocol="openai_compatible",
        api_base="https://audio.example.test/v1",
        created_by=999,
    )
    await ai_secret_store.store_provider_credential(
        provider["id"], api_key, updated_by=999,
    )
    assert await ai_provider_repository.set_provider_enabled(
        provider["id"], True, updated_by=999,
    )
    model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id=external_id,
        display_name=f"{name} audio",
        supports_chat=False,
        supports_audio_input=True,
    )
    assert await ai_model_repository.set_model_enabled(model["id"], True)
    return provider, model


def _transcription(text: str = "متن فارسی کلاس"):
    return SimpleNamespace(text=text, model="fixture-audio-model")


@pytest.mark.asyncio
async def test_stt_uses_audio_only_registry_model_with_per_call_secret_and_real_filename(
    audio_registry_db, monkeypatch,
):
    provider, model = await _audio_model(
        "Registry Audio",
        "audio-transcription-model",
        "audio-provider-secret",
    )
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    transcription = AsyncMock(return_value=_transcription())
    monkeypatch.setattr(stt_service.litellm, "atranscription", transcription)

    result = await stt_service.transcribe(
        b"uploaded-audio",
        filename="lecture.wav",
    )

    assert result.text == "متن فارسی کلاس"
    assert result.provider == f"registry:{provider['id']}:{model['id']}"
    kwargs = transcription.await_args.kwargs
    assert kwargs["model"] == "openai/audio-transcription-model"
    assert kwargs["api_key"] == "audio-provider-secret"
    assert kwargs["api_base"] == "https://audio.example.test/v1"
    assert kwargs["file"] == ("lecture.wav", b"uploaded-audio", "audio/wav")
    assert kwargs["language"] == "fa"
    assert kwargs["response_format"] == "json"
    assert kwargs["max_retries"] == 0
    assert kwargs["timeout"] == 5


@pytest.mark.asyncio
async def test_stt_registry_models_are_tried_in_priority_order(audio_registry_db, monkeypatch):
    first_provider, first_model = await _audio_model(
        "First Audio", "first-audio", "first-audio-secret",
    )
    second_provider, second_model = await _audio_model(
        "Second Audio", "second-audio", "second-audio-secret",
    )
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": first_model["id"], "priority": 0, "enabled": True},
        {"model_id": second_model["id"], "priority": 1, "enabled": True},
    ])
    calls = []

    async def transcribe(**kwargs):
        calls.append(kwargs)
        if kwargs["api_key"] == "first-audio-secret":
            raise RuntimeError("private audio provider failure")
        return _transcription("متن مدل دوم")

    monkeypatch.setattr(stt_service.litellm, "atranscription", transcribe)

    result = await stt_service.transcribe(b"audio-bytes", filename="class.mp3")

    assert result.text == "متن مدل دوم"
    assert result.provider == f"registry:{second_provider['id']}:{second_model['id']}"
    assert [item["api_key"] for item in calls] == [
        "first-audio-secret",
        "second-audio-secret",
    ]
    assert [item["model"] for item in calls] == [
        "openai/first-audio",
        "openai/second-audio",
    ]


@pytest.mark.asyncio
async def test_audio_route_preflight_does_not_resolve_dns_or_decrypt_secret(
    audio_registry_db, monkeypatch,
):
    provider, model = await _audio_model(
        "Audio Preflight",
        "audio-preflight",
        "audio-secret",
    )
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    dns = AsyncMock(side_effect=AssertionError("preflight must not perform DNS"))
    decrypt = AsyncMock(side_effect=AssertionError("preflight must not decrypt secrets"))
    monkeypatch.setattr(ai_runtime_router, "validate_public_https_base", dns)
    monkeypatch.setattr(ai_secret_store, "load_provider_credential", decrypt)

    assert await stt_service.is_configured() is True
    dns.assert_not_awaited()
    decrypt.assert_not_awaited()


@pytest.mark.asyncio
async def test_audio_route_can_disable_legacy_environment_fallback(
    audio_registry_db, monkeypatch,
):
    provider, model = await _audio_model(
        "No Legacy Audio",
        "registry-audio-fails",
        "registry-audio-secret",
    )
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    await ai_route_repository.set_route_options(
        "audio",
        enabled=True,
        timeout_seconds=30,
        include_legacy_fallback=False,
    )
    monkeypatch.setattr(config, "STT_PROVIDER_ORDER", ["registry_audio", "groq"])
    monkeypatch.setattr(config, "GROQ_API_KEY", "legacy-groq-secret")
    registry_call = AsyncMock(side_effect=RuntimeError("registry unavailable"))
    legacy_call = AsyncMock(return_value="legacy transcript")
    monkeypatch.setattr(stt_service.litellm, "atranscription", registry_call)
    monkeypatch.setitem(stt_service._PROVIDER_FUNCS, "groq", legacy_call)

    with pytest.raises(stt_service.SttProviderError):
        await stt_service.transcribe(b"audio")

    registry_call.assert_awaited_once()
    legacy_call.assert_not_awaited()


@pytest.mark.asyncio
async def test_audio_route_falls_back_to_legacy_environment_provider_when_enabled(
    audio_registry_db, monkeypatch,
):
    provider, model = await _audio_model(
        "Legacy Audio Fallback",
        "registry-audio-fails",
        "registry-audio-secret",
    )
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    await ai_route_repository.set_route_options(
        "audio",
        enabled=True,
        timeout_seconds=30,
        include_legacy_fallback=True,
    )
    monkeypatch.setattr(config, "STT_PROVIDER_ORDER", ["registry_audio", "groq"])
    monkeypatch.setattr(config, "GROQ_API_KEY", "legacy-groq-secret")
    registry_call = AsyncMock(side_effect=RuntimeError("registry unavailable"))
    legacy_call = AsyncMock(return_value="legacy transcript")
    monkeypatch.setattr(stt_service.litellm, "atranscription", registry_call)
    monkeypatch.setitem(stt_service._PROVIDER_FUNCS, "groq", legacy_call)

    result = await stt_service.transcribe(b"audio")

    assert result.text == "legacy transcript"
    assert result.provider == "groq"
    registry_call.assert_awaited_once()
    legacy_call.assert_awaited_once()


@pytest.mark.asyncio
async def test_registry_audio_errors_are_sanitized_and_do_not_leak_provider_exception(
    audio_registry_db, monkeypatch, caplog,
):
    provider, model = await _audio_model(
        "Sanitized Audio",
        "registry-audio-fails",
        "sensitive-audio-secret",
    )
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    monkeypatch.setattr(
        stt_service.litellm,
        "atranscription",
        AsyncMock(side_effect=RuntimeError("private-provider-error sensitive-audio-secret")),
    )

    with pytest.raises(stt_service.SttProviderError) as error:
        await stt_service.transcribe(b"audio")

    assert "private-provider-error" not in str(error.value)
    assert "sensitive-audio-secret" not in caplog.text
