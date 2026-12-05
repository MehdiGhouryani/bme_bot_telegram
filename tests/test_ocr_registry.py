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
    ai_token_usage_repository,
)
from bme_bot.db.ai_registry_schema import setup_ai_registry_tables
from bme_bot.db.app_connection import setup_users_database
from bme_bot.services import ai_runtime_router, ai_secret_store, ocr_service


@pytest_asyncio.fixture
async def vision_registry_db(tmp_path, monkeypatch):
    db_path = tmp_path / "ocr_vision_registry.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await setup_users_database()
    await setup_ai_registry_tables()

    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v1")
    monkeypatch.setenv(
        "AI_CREDENTIALS_MASTER_KEY_V1",
        base64.b64encode(bytes(range(32))).decode("ascii"),
    )
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["registry_vision"])
    monkeypatch.setattr(config, "OCR_REQUEST_TIMEOUT_SECONDS", 5)
    monkeypatch.setattr(config, "OCR_CHAIN_TIMEOUT_SECONDS", 10)
    monkeypatch.setattr(config, "AI_MAX_OUTPUT_TOKENS_CAP", 4096)

    async def allow_test_base(api_base: str) -> str:
        return api_base

    monkeypatch.setattr(ai_runtime_router, "validate_public_https_base", allow_test_base)
    return db_path


async def _vision_model(name: str, external_id: str, api_key: str):
    provider = await ai_provider_repository.create_provider(
        display_name=name,
        provider_kind="custom",
        protocol="openai_compatible",
        api_base="https://vision.example.test/v1",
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
        display_name=f"{name} vision",
        supports_chat=False,
        supports_vision=True,
    )
    assert await ai_model_repository.set_model_enabled(model["id"], True)
    return provider, model


def _response(content: str = "متن استخراج‌شده"):
    choice = SimpleNamespace(
        message=SimpleNamespace(content=content),
        finish_reason="stop",
    )
    usage = SimpleNamespace(prompt_tokens=21, completion_tokens=8, total_tokens=29)
    return SimpleNamespace(
        choices=[choice],
        model="fixture-vision-model",
        usage=usage,
    )


@pytest.mark.asyncio
async def test_ocr_uses_vision_only_registry_model_with_per_call_secret_and_telemetry(
    vision_registry_db, monkeypatch,
):
    provider, model = await _vision_model(
        "Registry Vision",
        "vision-ocr-model",
        "vision-provider-secret",
    )
    await ai_route_repository.replace_route_models("vision", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    completion = AsyncMock(return_value=_response())
    usage = AsyncMock(return_value=True)
    monkeypatch.setattr(ocr_service.litellm, "acompletion", completion)
    monkeypatch.setattr(ai_token_usage_repository, "record_daily_usage", usage)

    result = await ocr_service.extract_text(b"fixture-image-bytes")

    assert result.text == "متن استخراج‌شده"
    assert result.provider == "registry_vision"
    kwargs = completion.await_args.kwargs
    assert kwargs["model"] == "openai/vision-ocr-model"
    assert kwargs["api_key"] == "vision-provider-secret"
    assert kwargs["api_base"] == "https://vision.example.test/v1"
    assert kwargs["max_tokens"] == 4096
    assert kwargs["timeout"] == 5
    assert kwargs["messages"][0]["content"][0]["text"] == ocr_service._OCR_VISION_PROMPT
    assert kwargs["messages"][0]["content"][1]["type"] == "image_url"
    usage.assert_awaited_once()
    assert usage.await_args.kwargs["feature"] == "ocr_vision"
    assert usage.await_args.kwargs["model"] == f"registry:{provider['id']}:{model['id']}"


@pytest.mark.asyncio
async def test_ocr_registry_tries_models_in_priority_order(vision_registry_db, monkeypatch):
    first_provider, first_model = await _vision_model(
        "First Vision", "first-vision", "first-secret",
    )
    second_provider, second_model = await _vision_model(
        "Second Vision", "second-vision", "second-secret",
    )
    await ai_route_repository.replace_route_models("vision", [
        {"model_id": first_model["id"], "priority": 0, "enabled": True},
        {"model_id": second_model["id"], "priority": 1, "enabled": True},
    ])
    calls = []
    usage = AsyncMock(return_value=True)
    monkeypatch.setattr(ai_token_usage_repository, "record_daily_usage", usage)

    async def complete(**kwargs):
        calls.append(kwargs)
        if kwargs["model"] == "openai/first-vision":
            raise RuntimeError("private-provider-error")
        return _response("متن مدل دوم")

    monkeypatch.setattr(ocr_service.litellm, "acompletion", complete)

    result = await ocr_service.extract_text(b"fixture-image-bytes")

    assert result.text == "متن مدل دوم"
    assert [item["model"] for item in calls] == [
        "openai/first-vision",
        "openai/second-vision",
    ]
    assert [item["api_key"] for item in calls] == [
        "first-secret",
        "second-secret",
    ]


@pytest.mark.asyncio
async def test_vision_route_can_disable_legacy_groq_and_gemini_fallback(
    vision_registry_db, monkeypatch,
):
    provider, model = await _vision_model(
        "Disabled Legacy Fallback", "registry-fails", "registry-secret",
    )
    await ai_route_repository.replace_route_models("vision", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    await ai_route_repository.set_route_options(
        "vision",
        enabled=True,
        timeout_seconds=30,
        include_legacy_fallback=False,
    )
    monkeypatch.setattr(config, "GROQ_API_KEY", "legacy-groq-secret")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "legacy-gemini-secret")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["registry_vision", "groq_vision", "gemini"])
    completion = AsyncMock(side_effect=RuntimeError("provider down"))
    monkeypatch.setattr(ocr_service.litellm, "acompletion", completion)

    with pytest.raises(ocr_service.OcrProviderError):
        await ocr_service.extract_text(b"fixture-image-bytes")

    completion.assert_awaited_once()
    assert completion.await_args.kwargs["api_key"] == "registry-secret"


@pytest.mark.asyncio
async def test_registry_route_falls_back_to_legacy_provider_when_enabled(
    vision_registry_db, monkeypatch,
):
    provider, model = await _vision_model(
        "Legacy Fallback", "registry-fails", "registry-secret",
    )
    await ai_route_repository.replace_route_models("vision", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    await ai_route_repository.set_route_options(
        "vision",
        enabled=True,
        timeout_seconds=30,
        include_legacy_fallback=True,
    )
    monkeypatch.setattr(config, "GROQ_API_KEY", "legacy-groq-secret")
    monkeypatch.setattr(config, "OCR_VISION_MODEL", "groq/legacy-vision")
    monkeypatch.setattr(config, "OCR_PROVIDER_ORDER", ["registry_vision", "groq_vision"])
    calls = []
    usage = AsyncMock(return_value=True)
    monkeypatch.setattr(ai_token_usage_repository, "record_daily_usage", usage)

    async def complete(**kwargs):
        calls.append(kwargs)
        if kwargs.get("api_key") == "registry-secret":
            raise RuntimeError("registry unavailable")
        return _response("متن legacy")

    monkeypatch.setattr(ocr_service.litellm, "acompletion", complete)

    result = await ocr_service.extract_text(b"fixture-image-bytes")

    assert result.text == "متن legacy"
    assert result.provider == "groq_vision"
    assert [call["model"] for call in calls] == [
        "openai/registry-fails",
        "groq/legacy-vision",
    ]
