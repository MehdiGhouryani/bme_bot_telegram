from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from bme_bot import config
from bme_bot.db import (
    ai_model_repository,
    ai_provider_repository,
    ai_provider_test_repository,
    ai_token_usage_repository,
)
from bme_bot.db.ai_registry_schema import setup_ai_registry_tables
from bme_bot.db.app_connection import setup_users_database
from bme_bot.services import ai_provider_connection_test, ai_runtime_router, ai_secret_store


@pytest_asyncio.fixture
async def registry_db(tmp_path, monkeypatch):
    db_path = tmp_path / "ai_provider_connection_test.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await setup_users_database()
    await setup_ai_registry_tables()
    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v1")
    monkeypatch.setenv(
        "AI_CREDENTIALS_MASTER_KEY_V1",
        base64.b64encode(bytes(range(32))).decode("ascii"),
    )

    async def allow_test_base(api_base: str) -> str:
        return api_base

    monkeypatch.setattr(ai_runtime_router, "validate_public_https_base", allow_test_base)
    return db_path


async def _new_model(*, with_credential: bool = True):
    provider = await ai_provider_repository.create_provider(
        display_name="Connection Test Provider",
        provider_kind="openai",
        protocol="openai_compatible",
        api_base="https://api.example.test/v1",
        created_by=999,
    )
    if with_credential:
        await ai_secret_store.store_provider_credential(
            provider["id"], "test-only-provider-secret", updated_by=999,
        )
    model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="fixture-model",
        display_name="Fixture Model",
    )
    # New Provider and Model intentionally remain disabled: a test must be
    # possible before production activation or Route assignment.
    return provider, model


def _response(content: str = "OK"):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
    )


@pytest.mark.asyncio
async def test_fixed_probe_uses_per_call_secret_and_does_not_consume_user_quota(
    registry_db, monkeypatch,
):
    provider, model = await _new_model()
    completion = AsyncMock(return_value=_response())
    monkeypatch.setattr(ai_provider_connection_test.litellm, "acompletion", completion)
    usage = AsyncMock()
    monkeypatch.setattr(ai_token_usage_repository, "record_daily_usage", usage)

    result = await ai_provider_connection_test.run_model_connection_test(
        model["id"], initiated_by=999,
    )

    assert result["status"] == "success"
    kwargs = completion.await_args.kwargs
    assert kwargs["model"] == "openai/fixture-model"
    assert kwargs["api_key"] == "test-only-provider-secret"
    assert kwargs["api_base"] == "https://api.example.test/v1"
    assert kwargs["messages"] == [
        {
            "role": "system",
            "content": "You are a connection test. Reply with OK only.",
        },
        {"role": "user", "content": "Reply OK."},
    ]
    assert kwargs["max_tokens"] == 8
    assert kwargs["timeout"] == 10
    usage.assert_not_awaited()

    rows = await ai_provider_test_repository.list_test_runs(provider_id=provider["id"])
    assert len(rows) == 1
    assert rows[0]["success"] is True
    assert rows[0]["status"] == "completed"
    assert rows[0]["latency_ms"] is not None
    assert "test-only-provider-secret" not in repr(rows)


@pytest.mark.asyncio
async def test_provider_cooldown_prevents_duplicate_external_requests(registry_db, monkeypatch):
    provider, model = await _new_model()
    completion = AsyncMock(return_value=_response())
    monkeypatch.setattr(ai_provider_connection_test.litellm, "acompletion", completion)

    first = await ai_provider_connection_test.run_model_connection_test(
        model["id"], initiated_by=999,
    )
    second = await ai_provider_connection_test.run_model_connection_test(
        model["id"], initiated_by=999,
    )

    assert first["status"] == "success"
    assert second["status"] == "cooldown"
    assert second["retry_after_seconds"] >= 1
    completion.assert_awaited_once()


@pytest.mark.asyncio
async def test_database_reservation_is_atomic_across_concurrent_claims(registry_db):
    provider, model = await _new_model()
    claims = await asyncio.gather(*[
        ai_provider_test_repository.claim_test_run(
            provider_id=provider["id"],
            model_id=model["id"],
            provider_name=provider["display_name"],
            model_name=model["display_name"],
            initiated_by=999,
            cooldown_seconds=60,
        )
        for _ in range(2)
    ])

    assert sum(bool(item["claimed"]) for item in claims) == 1
    pending = await ai_provider_test_repository.list_test_runs(provider_id=provider["id"])
    assert pending == []


@pytest.mark.asyncio
async def test_missing_credential_is_recorded_without_network_call(registry_db, monkeypatch):
    provider, model = await _new_model(with_credential=False)
    completion = AsyncMock(return_value=_response())
    monkeypatch.setattr(ai_provider_connection_test.litellm, "acompletion", completion)

    result = await ai_provider_connection_test.run_model_connection_test(
        model["id"], initiated_by=999,
    )

    assert result["status"] == "failed"
    assert result["error_category"] == "secret_unavailable"
    completion.assert_not_awaited()
    rows = await ai_provider_test_repository.list_test_runs(provider_id=provider["id"])
    assert rows[0]["error_category"] == "secret_unavailable"


@pytest.mark.asyncio
async def test_provider_exception_text_is_never_persisted(registry_db, monkeypatch):
    provider, model = await _new_model()
    completion = AsyncMock(side_effect=RuntimeError("secret-value-must-not-be-stored"))
    monkeypatch.setattr(ai_provider_connection_test.litellm, "acompletion", completion)

    result = await ai_provider_connection_test.run_model_connection_test(
        model["id"], initiated_by=999,
    )

    assert result["status"] == "failed"
    assert result["error_category"] == "provider_error"
    rows = await ai_provider_test_repository.list_test_runs(provider_id=provider["id"])
    assert "secret-value-must-not-be-stored" not in repr(rows)
    assert rows[0]["error_category"] == "provider_error"


@pytest.mark.asyncio
async def test_dns_or_ssrf_rejection_stops_before_provider_call(registry_db, monkeypatch):
    provider, model = await _new_model()
    monkeypatch.setattr(
        ai_runtime_router,
        "validate_public_https_base",
        AsyncMock(side_effect=ai_runtime_router.APIBaseRejected("unsafe target")),
    )
    completion = AsyncMock(return_value=_response())
    monkeypatch.setattr(ai_provider_connection_test.litellm, "acompletion", completion)

    result = await ai_provider_connection_test.run_model_connection_test(
        model["id"], initiated_by=999,
    )

    assert result["status"] == "failed"
    assert result["error_category"] == "network_error"
    completion.assert_not_awaited()
    rows = await ai_provider_test_repository.list_test_runs(provider_id=provider["id"])
    assert rows[0]["error_category"] == "network_error"


@pytest.mark.asyncio
async def test_empty_provider_response_is_not_reported_as_success(registry_db, monkeypatch):
    provider, model = await _new_model()
    completion = AsyncMock(return_value=_response(content="  "))
    monkeypatch.setattr(ai_provider_connection_test.litellm, "acompletion", completion)

    result = await ai_provider_connection_test.run_model_connection_test(
        model["id"], initiated_by=999,
    )

    assert result["status"] == "failed"
    assert result["error_category"] == "invalid_response"


@pytest.mark.asyncio
async def test_timeout_is_categorized_without_exception_details(registry_db, monkeypatch):
    provider, model = await _new_model()

    async def slow_call(**_kwargs):
        await asyncio.sleep(0.05)
        return _response()

    monkeypatch.setattr(ai_provider_connection_test, "TEST_TIMEOUT_SECONDS", 0.001)
    monkeypatch.setattr(ai_provider_connection_test.litellm, "acompletion", slow_call)

    result = await ai_provider_connection_test.run_model_connection_test(
        model["id"], initiated_by=999,
    )

    assert result["status"] == "failed"
    assert result["error_category"] == "timeout"


@pytest.mark.asyncio
async def test_audio_only_model_connection_uses_transcription_endpoint_and_no_user_quota(
    registry_db, monkeypatch,
):
    provider = await ai_provider_repository.create_provider(
        display_name="Audio Connection Test",
        provider_kind="openai",
        protocol="openai_compatible",
        api_base="https://audio.example.test/v1",
        created_by=999,
    )
    await ai_secret_store.store_provider_credential(
        provider["id"], "audio-test-provider-secret", updated_by=999,
    )
    model = await ai_model_repository.create_model(
        provider["id"],
        external_model_id="fixture-whisper",
        display_name="Audio-only Model",
        supports_chat=False,
        supports_audio_input=True,
    )
    transcription = AsyncMock(return_value=SimpleNamespace(text=""))
    completion = AsyncMock(side_effect=AssertionError("Audio test must not use Chat"))
    monkeypatch.setattr(ai_provider_connection_test.litellm, "atranscription", transcription)
    monkeypatch.setattr(ai_provider_connection_test.litellm, "acompletion", completion)

    result = await ai_provider_connection_test.run_model_connection_test(
        model["id"], initiated_by=999,
    )

    assert result["status"] == "success"
    kwargs = transcription.await_args.kwargs
    assert kwargs["model"] == "openai/fixture-whisper"
    assert kwargs["api_key"] == "audio-test-provider-secret"
    assert kwargs["api_base"] == "https://audio.example.test/v1"
    assert kwargs["file"][0] == "connection-test.wav"
    assert kwargs["file"][2] == "audio/wav"
    assert kwargs["file"][1].startswith(b"RIFF")
    assert kwargs["language"] == "fa"
    assert kwargs["response_format"] == "json"
    assert kwargs["max_retries"] == 0
    completion.assert_not_awaited()

    rows = await ai_provider_test_repository.list_test_runs(provider_id=provider["id"])
    assert len(rows) == 1
    assert rows[0]["success"] is True
    assert "audio-test-provider-secret" not in repr(rows)
