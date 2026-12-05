from __future__ import annotations

import asyncio
import base64
import importlib.metadata
import ipaddress
import socket
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from bme_bot import config
from bme_bot.db import (
    ai_model_repository,
    ai_provider_repository,
    ai_route_repository,
    app_connection,
)
from bme_bot.db.ai_registry_schema import setup_ai_registry_tables
from bme_bot.db.app_connection import setup_users_database
from bme_bot.services import ai_runtime_router, ai_secret_store, ai_service


@pytest_asyncio.fixture
async def registry_db(tmp_path, monkeypatch):
    db_path = tmp_path / "ai_runtime_router.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await setup_users_database()
    await setup_ai_registry_tables()

    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v1")
    monkeypatch.setenv(
        "AI_CREDENTIALS_MASTER_KEY_V1",
        base64.b64encode(bytes(range(32))).decode("ascii"),
    )

    async def allow_test_base(api_base: str) -> str:
        # The route integration tests use reserved .example.test hostnames.
        return api_base

    monkeypatch.setattr(ai_runtime_router, "validate_public_https_base", allow_test_base)
    return db_path


async def _registered_model(
    *,
    name: str,
    model_id: str,
    api_key: str,
    provider_kind: str = "custom",
    protocol: str = "openai_compatible",
    api_base: str = "https://api.example.test/v1",
    max_output_tokens: int | None = None,
    supports_chat: bool = True,
    supports_vision: bool = False,
    supports_audio_input: bool = False,
):
    provider = await ai_provider_repository.create_provider(
        display_name=name,
        provider_kind=provider_kind,
        protocol=protocol,
        api_base=api_base,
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
        external_model_id=model_id,
        display_name=f"{name} model",
        max_output_tokens=max_output_tokens,
        supports_chat=supports_chat,
        supports_vision=supports_vision,
        supports_audio_input=supports_audio_input,
    )
    assert await ai_model_repository.set_model_enabled(model["id"], True)
    return provider, model


def _response(
    content: str = "runtime answer",
    *,
    model: str = "fixture-model",
    finish_reason: str = "stop",
):
    choice = SimpleNamespace(
        message=SimpleNamespace(content=content),
        finish_reason=finish_reason,
    )
    usage = SimpleNamespace(prompt_tokens=5, completion_tokens=2, total_tokens=7)
    return SimpleNamespace(choices=[choice], model=model, usage=usage)


@pytest.mark.asyncio
async def test_runtime_snapshot_is_ordered_immutable_and_contains_no_secret(registry_db):
    first_provider, first_model = await _registered_model(
        name="First", model_id="model-first", api_key="very-secret-first",
    )
    second_provider, second_model = await _registered_model(
        name="Second", model_id="model-second", api_key="very-secret-second",
    )
    await ai_route_repository.replace_route_models("general", [
        {"model_id": second_model["id"], "priority": 1, "enabled": True},
        {"model_id": first_model["id"], "priority": 0, "enabled": True},
    ])

    snapshot = await ai_runtime_router.load_route_snapshot("general")

    assert snapshot.has_registry_models is True
    assert [item.model_id for item in snapshot.models] == [
        first_model["id"], second_model["id"],
    ]
    assert [item.litellm_model for item in snapshot.models] == [
        "openai/model-first", "openai/model-second",
    ]
    assert "very-secret-first" not in repr(snapshot)
    assert "very-secret-second" not in repr(snapshot)
    assert not hasattr(snapshot.models[0], "credential")
    with pytest.raises(FrozenInstanceError):
        snapshot.route_key = "quiz"


@pytest.mark.asyncio
async def test_runtime_snapshot_omits_disabled_models_and_providers(registry_db):
    enabled_provider, enabled_model = await _registered_model(
        name="Enabled", model_id="model-enabled", api_key="enabled-secret",
    )
    disabled_provider = await ai_provider_repository.create_provider(
        display_name="Disabled",
        provider_kind="custom",
        protocol="openai_compatible",
        api_base="https://disabled.example.test/v1",
        created_by=999,
    )
    await ai_secret_store.store_provider_credential(
        disabled_provider["id"], "disabled-secret", updated_by=999,
    )
    disabled_model = await ai_model_repository.create_model(
        disabled_provider["id"],
        external_model_id="model-disabled",
        display_name="Disabled model",
    )
    await ai_route_repository.replace_route_models("quiz", [
        {"model_id": enabled_model["id"], "priority": 0, "enabled": True},
        {"model_id": disabled_model["id"], "priority": 1, "enabled": True},
    ])

    snapshot = await ai_runtime_router.load_route_snapshot("quiz")

    assert [item.model_id for item in snapshot.models] == [enabled_model["id"]]
    assert snapshot.models[0].provider_id == enabled_provider["id"]


@pytest.mark.asyncio
async def test_runtime_request_uses_registry_key_and_api_base_only_for_its_call(registry_db, monkeypatch):
    provider, model = await _registered_model(
        name="Runtime Custom",
        model_id="fixture-model",
        api_key="request-only-api-key",
        max_output_tokens=120,
    )
    await ai_route_repository.replace_route_models("quiz", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])

    completion = AsyncMock(return_value=_response(model="openai/fixture-model"))
    monkeypatch.setattr(ai_service.litellm, "acompletion", completion)
    usage = AsyncMock(return_value=True)
    monkeypatch.setattr(
        ai_service.ai_token_usage_repository, "record_daily_usage", usage,
    )

    result = await ai_service.ask(
        "quiz question",
        "quiz system prompt",
        max_tokens=300,
        usage_label="quiz",
        route_key="quiz",
    )

    assert result == ("runtime answer", f"registry:{provider['id']}:{model['id']}")
    kwargs = completion.await_args.kwargs
    assert kwargs["model"] == "openai/fixture-model"
    assert kwargs["api_key"] == "request-only-api-key"
    assert kwargs["api_base"] == "https://api.example.test/v1"
    assert kwargs["max_tokens"] == 120
    assert kwargs["messages"] == [
        {"role": "system", "content": "quiz system prompt"},
        {"role": "user", "content": "quiz question"},
    ]
    usage.assert_awaited_once()
    assert usage.await_args.kwargs["feature"] == "quiz"
    assert usage.await_args.kwargs["model"] == f"registry:{provider['id']}:{model['id']}"


@pytest.mark.asyncio
async def test_registry_models_are_tried_in_priority_order_before_legacy(registry_db, monkeypatch):
    first_provider, first_model = await _registered_model(
        name="First", model_id="model-first", api_key="first-secret",
    )
    second_provider, second_model = await _registered_model(
        name="Second", model_id="model-second", api_key="second-secret",
    )
    await ai_route_repository.replace_route_models("general", [
        {"model_id": first_model["id"], "priority": 0, "enabled": True},
        {"model_id": second_model["id"], "priority": 1, "enabled": True},
    ])

    monkeypatch.setattr(ai_service, "_configured_models", lambda: ["groq/legacy-fallback"])
    calls = []

    async def completion(**kwargs):
        calls.append(kwargs)
        if kwargs["model"] == "openai/model-first":
            raise RuntimeError("provider unavailable")
        if kwargs["model"] == "openai/model-second":
            return _response(model="openai/model-second")
        return _response(model="groq/legacy-fallback")

    monkeypatch.setattr(ai_service.litellm, "acompletion", completion)

    text, model_used = await ai_service.ask(
        "question", "prompt", usage_label="ask", route_key="general",
    )

    assert text == "runtime answer"
    assert model_used == f"registry:{second_provider['id']}:{second_model['id']}"
    assert [call["model"] for call in calls] == [
        "openai/model-first", "openai/model-second",
    ]
    assert calls[0]["api_key"] == "first-secret"
    assert calls[1]["api_key"] == "second-secret"


@pytest.mark.asyncio
async def test_legacy_fallback_runs_after_all_registry_candidates(registry_db, monkeypatch):
    provider, model = await _registered_model(
        name="Failing Registry", model_id="model-fails", api_key="registry-secret",
    )
    await ai_route_repository.replace_route_models("general", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    await ai_route_repository.set_route_options(
        "general", enabled=True, timeout_seconds=30, include_legacy_fallback=True,
    )
    monkeypatch.setattr(ai_service, "_configured_models", lambda: ["groq/legacy"])
    calls = []

    async def completion(**kwargs):
        calls.append(kwargs)
        if kwargs["model"] == "openai/model-fails":
            raise RuntimeError("registry failed")
        return _response(model="groq/legacy")

    monkeypatch.setattr(ai_service.litellm, "acompletion", completion)

    text, model_used = await ai_service.ask(
        "question", "prompt", usage_label="ask", route_key="general",
    )

    assert text == "runtime answer"
    assert model_used == "groq/legacy"
    assert [call["model"] for call in calls] == ["openai/model-fails", "groq/legacy"]
    assert calls[1].get("api_key") is None
    assert calls[1]["timeout"] == 30


@pytest.mark.asyncio
async def test_disabled_route_uses_legacy_only_when_configured(registry_db, monkeypatch):
    provider, model = await _registered_model(
        name="Disabled Route Provider", model_id="model-route", api_key="route-secret",
    )
    await ai_route_repository.replace_route_models("general", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    await ai_route_repository.set_route_options(
        "general", enabled=False, timeout_seconds=60, include_legacy_fallback=True,
    )
    monkeypatch.setattr(ai_service, "_configured_models", lambda: ["groq/legacy"])
    completion = AsyncMock(return_value=_response(model="groq/legacy"))
    monkeypatch.setattr(ai_service.litellm, "acompletion", completion)

    result = await ai_service.ask("question", "prompt", route_key="general")

    assert result[1] == "groq/legacy"
    completion.assert_awaited_once()
    assert completion.await_args.kwargs["model"] == "groq/legacy"


@pytest.mark.asyncio
async def test_route_without_legacy_fallback_fails_closed_when_no_model_works(registry_db, monkeypatch):
    provider, model = await _registered_model(
        name="Failing Provider", model_id="model-fails", api_key="route-secret",
    )
    await ai_route_repository.replace_route_models("general", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    await ai_route_repository.set_route_options(
        "general", enabled=True, timeout_seconds=60, include_legacy_fallback=False,
    )
    monkeypatch.setattr(ai_service, "_configured_models", lambda: ["groq/legacy"])
    completion = AsyncMock(side_effect=RuntimeError("provider down"))
    monkeypatch.setattr(ai_service.litellm, "acompletion", completion)

    with pytest.raises(ai_service.AIServiceUnavailable):
        await ai_service.ask("question", "prompt", route_key="general")

    assert [call.kwargs["model"] for call in completion.await_args_list] == ["openai/model-fails"]


@pytest.mark.parametrize("value", [
    "http://api.example.test/v1",
    "https://localhost/v1",
    "https://service.local/v1",
    "https://127.0.0.1/v1",
    "https://10.2.3.4/v1",
    "https://user:pass@api.example.test/v1",
    "https://api.example.test/v1?api_key=secret",
])
def test_api_base_parser_rejects_non_public_or_ambiguous_urls(value):
    with pytest.raises(ai_runtime_router.APIBaseRejected):
        ai_runtime_router._parse_public_https_base(value)


@pytest.mark.asyncio
async def test_dns_private_address_is_rejected(monkeypatch):
    async def private_dns(_hostname, _port):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.12", 443)),
        ]

    monkeypatch.setattr(ai_runtime_router, "_resolve_host_addresses", private_dns)
    with pytest.raises(ai_runtime_router.APIBaseRejected):
        await ai_runtime_router.validate_public_https_base("https://api.example.test/v1")


@pytest.mark.asyncio
async def test_dns_public_address_is_accepted(monkeypatch):
    async def public_dns(_hostname, _port):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443)),
        ]

    monkeypatch.setattr(ai_runtime_router, "_resolve_host_addresses", public_dns)
    assert await ai_runtime_router.validate_public_https_base(
        "https://api.example.test/v1",
    ) == "https://api.example.test/v1"


@pytest.mark.asyncio
async def test_missing_registry_falls_back_to_legacy_chain(monkeypatch):
    async def broken_route_read(_route_key):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(ai_runtime_router.ai_route_repository, "get_route", broken_route_read)
    snapshot = await ai_runtime_router.load_route_snapshot("general")

    assert snapshot.enabled is False
    assert snapshot.models == ()
    assert snapshot.include_legacy_fallback is True


def test_usage_labels_map_to_separate_route_keys():
    assert ai_runtime_router.route_key_for_usage_label("ask") == "general"
    assert ai_runtime_router.route_key_for_usage_label("admin") == "general"
    assert ai_runtime_router.route_key_for_usage_label("quiz") == "quiz"
    assert ai_runtime_router.route_key_for_usage_label("jozve") == "jozve"


@pytest.mark.asyncio
async def test_litellm_1_94_1_accepts_per_call_api_key_and_api_base_without_global_mutation():
    version = importlib.metadata.version("litellm")
    assert version == "1.94.1"

    received_authorization: list[str | None] = []

    async def completion_endpoint(request: web.Request) -> web.Response:
        payload = await request.json()
        received_authorization.append(request.headers.get("Authorization"))
        assert payload["model"] == "fixture-model"
        return web.json_response({
            "id": "chatcmpl-runtime-fixture",
            "object": "chat.completion",
            "created": 1700000000,
            "model": "fixture-model",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "fixture response"},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
        })

    app = web.Application()
    app.router.add_post("/v1/chat/completions", completion_endpoint)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    global_api_key_before = getattr(ai_service.litellm, "api_key", None)
    try:
        api_base = str(server.make_url("/v1")).rstrip("/")
        for key in ("first-per-request-secret", "second-per-request-secret"):
            result = await ai_service.litellm.acompletion(
                model="openai/fixture-model",
                api_base=api_base,
                api_key=key,
                messages=[{"role": "user", "content": "test"}],
                max_tokens=8,
                timeout=5,
            )
            assert result.choices[0].message.content == "fixture response"
    finally:
        await server.close()

    assert received_authorization == [
        "Bearer first-per-request-secret",
        "Bearer second-per-request-secret",
    ]
    assert getattr(ai_service.litellm, "api_key", None) == global_api_key_before



@pytest.mark.asyncio
async def test_route_preflight_does_not_resolve_dns(registry_db, monkeypatch):
    provider, model = await _registered_model(
        name="Preflight", model_id="preflight-model", api_key="preflight-secret",
    )
    await ai_route_repository.replace_route_models("general", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    resolver = AsyncMock(side_effect=AssertionError("preflight must not perform DNS"))
    monkeypatch.setattr(ai_runtime_router, "validate_public_https_base", resolver)
    monkeypatch.setattr(ai_service, "_configured_models", lambda: [])

    assert await ai_service.is_route_configured("general") is True
    resolver.assert_not_awaited()


@pytest.mark.asyncio
async def test_route_preflight_respects_route_disable_and_legacy_flag(registry_db, monkeypatch):
    provider, model = await _registered_model(
        name="Disabled Preflight", model_id="disabled-preflight", api_key="preflight-secret",
    )
    await ai_route_repository.replace_route_models("general", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    await ai_route_repository.set_route_options(
        "general", enabled=False, timeout_seconds=240, include_legacy_fallback=False,
    )
    monkeypatch.setattr(ai_service, "_configured_models", lambda: ["groq/legacy"])

    assert await ai_service.is_route_configured("general") is False


@pytest.mark.asyncio
async def test_vision_snapshot_selects_vision_models_without_requiring_chat(registry_db):
    provider, vision_model = await _registered_model(
        name="Vision Only",
        model_id="vision-only-model",
        api_key="vision-only-secret",
        supports_chat=False,
        supports_vision=True,
    )
    chat_provider, chat_model = await _registered_model(
        name="Chat Only",
        model_id="chat-only-model",
        api_key="chat-only-secret",
        supports_chat=True,
        supports_vision=False,
    )
    await ai_route_repository.replace_route_models("vision", [
        {"model_id": chat_model["id"], "priority": 0, "enabled": True},
        {"model_id": vision_model["id"], "priority": 1, "enabled": True},
    ])

    snapshot = await ai_runtime_router.load_route_snapshot(
        "vision",
        required_capability="vision",
    )

    assert snapshot.has_registry_models is True
    assert [item.model_id for item in snapshot.models] == [vision_model["id"]]
    assert snapshot.models[0].provider_id == provider["id"]

    chat_snapshot = await ai_runtime_router.load_route_snapshot(
        "vision",
        required_capability="chat",
    )
    assert [item.model_id for item in chat_snapshot.models] == [chat_model["id"]]


@pytest.mark.asyncio
async def test_vision_route_preflight_uses_vision_capability_without_dns(registry_db, monkeypatch):
    provider, model = await _registered_model(
        name="Vision Preflight",
        model_id="vision-preflight",
        api_key="vision-secret",
        supports_chat=False,
        supports_vision=True,
    )
    await ai_route_repository.replace_route_models("vision", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    resolver = AsyncMock(side_effect=AssertionError("preflight must not perform DNS"))
    monkeypatch.setattr(ai_runtime_router, "validate_public_https_base", resolver)

    assert await ai_runtime_router.route_preflight(
        "vision",
        required_capability="vision",
    ) == (True, True)
    resolver.assert_not_awaited()





@pytest.mark.asyncio
async def test_audio_snapshot_selects_audio_models_without_requiring_chat(registry_db):
    provider, audio_model = await _registered_model(
        name="Audio Only",
        model_id="audio-only-model",
        api_key="audio-only-secret",
        supports_chat=False,
        supports_audio_input=True,
    )
    _, chat_model = await _registered_model(
        name="Chat Only",
        model_id="chat-only-model",
        api_key="chat-only-secret",
        supports_chat=True,
        supports_audio_input=False,
    )
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": chat_model["id"], "priority": 0, "enabled": True},
        {"model_id": audio_model["id"], "priority": 1, "enabled": True},
    ])

    snapshot = await ai_runtime_router.load_route_snapshot(
        "audio",
        required_capability="audio",
    )

    assert snapshot.has_registry_models is True
    assert [item.model_id for item in snapshot.models] == [audio_model["id"]]
    assert snapshot.models[0].provider_id == provider["id"]


@pytest.mark.asyncio
async def test_audio_route_preflight_uses_audio_capability_without_dns(registry_db, monkeypatch):
    provider, model = await _registered_model(
        name="Audio Preflight",
        model_id="audio-preflight",
        api_key="audio-secret",
        supports_chat=False,
        supports_audio_input=True,
    )
    await ai_route_repository.replace_route_models("audio", [
        {"model_id": model["id"], "priority": 0, "enabled": True},
    ])
    resolver = AsyncMock(side_effect=AssertionError("preflight must not perform DNS"))
    monkeypatch.setattr(ai_runtime_router, "validate_public_https_base", resolver)

    assert await ai_runtime_router.route_preflight(
        "audio",
        required_capability="audio",
    ) == (True, True)
    resolver.assert_not_awaited()





@pytest.mark.parametrize(
    ("protocol", "provider_kind", "expected"),
    [
        ("openai_compatible", "custom", True),
        ("litellm", "openai", True),
        ("litellm", "deepgram", True),
        ("litellm", "mistral", True),
        ("litellm", "gemini", False),
        ("litellm", "groq", False),
        ("litellm", "openrouter", False),
    ],
)
def test_audio_transcription_adapter_allowlist(protocol, provider_kind, expected):
    assert ai_runtime_router.supports_audio_transcription_adapter(
        protocol, provider_kind,
    ) is expected


