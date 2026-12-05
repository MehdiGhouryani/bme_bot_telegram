import sys
from pathlib import Path

import aiosqlite
import pytest
import pytest_asyncio

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import (  # noqa: E402
    ai_model_repository,
    ai_provider_repository,
    ai_provider_test_repository,
    ai_route_repository,
    app_connection,
)
from bme_bot.db.ai_registry_schema import setup_ai_registry_tables  # noqa: E402


@pytest_asyncio.fixture
async def temp_users_db(tmp_path, monkeypatch):
    db_path = tmp_path / "users_test.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await app_connection.setup_users_database()
    await setup_ai_registry_tables()
    return db_path


async def _provider():
    return await ai_provider_repository.create_provider(
        display_name="Test Gemini",
        provider_kind="gemini",
        protocol="litellm",
        created_by=123,
    )


@pytest.mark.asyncio
async def test_registry_schema_is_created_idempotently_and_seeds_routes(temp_users_db):
    await setup_ai_registry_tables()
    routes = await ai_route_repository.list_routes()

    assert [route["route_key"] for route in routes] == ["audio", "general", "jozve", "quiz", "vision"]
    assert all(route["enabled"] for route in routes)
    assert all(route["include_legacy_fallback"] for route in routes)


@pytest.mark.asyncio
async def test_provider_crud_returns_safe_metadata_only(temp_users_db):
    provider = await _provider()

    assert provider["display_name"] == "Test Gemini"
    assert provider["protocol"] == "litellm"
    assert provider["enabled"] is False
    assert "secret_ciphertext" not in provider
    assert "secret_nonce" not in provider
    assert "secret_key_version" not in provider

    updated = await ai_provider_repository.update_provider_details(
        provider["id"], display_name="Gemini primary", api_base=None, updated_by=456,
    )
    assert updated is True
    listed = await ai_provider_repository.list_providers()
    assert len(listed) == 1
    assert listed[0]["display_name"] == "Gemini primary"
    assert listed[0]["updated_by"] == 456


@pytest.mark.asyncio
async def test_provider_cannot_be_enabled_without_encrypted_credential(temp_users_db):
    provider = await _provider()
    with pytest.raises(ai_provider_repository.ProviderCredentialMissing):
        await ai_provider_repository.set_provider_enabled(provider["id"], True, updated_by=123)
    assert (await ai_provider_repository.get_provider(provider["id"]))["enabled"] is False


@pytest.mark.asyncio
async def test_provider_and_model_constraints_are_enforced(temp_users_db):
    provider = await _provider()
    model = await ai_model_repository.create_model(
        provider["id"], external_model_id="gemini-flash-test",
        display_name="Gemini Flash Test", supports_chat=True, max_output_tokens=1024,
    )
    assert model["enabled"] is False
    assert model["supports_chat"] is True
    assert model["max_output_tokens"] == 1024

    with pytest.raises(aiosqlite.IntegrityError):
        await ai_model_repository.create_model(
            provider["id"], external_model_id="gemini-flash-test", display_name="Duplicate",
        )
    with pytest.raises(aiosqlite.IntegrityError):
        await ai_model_repository.create_model(
            "provider-does-not-exist", external_model_id="model-x", display_name="Invalid FK",
        )
    with pytest.raises(ValueError, match="positive integer"):
        await ai_model_repository.create_model(
            provider["id"], external_model_id="model-float", display_name="Float",
            max_output_tokens=1.5,
        )


@pytest.mark.asyncio
async def test_model_capability_flags_must_be_boolean(temp_users_db):
    provider = await _provider()
    with pytest.raises(ValueError, match="booleans"):
        await ai_model_repository.create_model(
            provider["id"], external_model_id="model-bad-flags",
            display_name="Bad Flags", supports_chat="false",
        )


@pytest.mark.asyncio
async def test_route_model_replacement_is_ordered_and_atomic(temp_users_db):
    provider = await _provider()
    first = await ai_model_repository.create_model(
        provider["id"], external_model_id="model-a", display_name="Model A",
    )
    second = await ai_model_repository.create_model(
        provider["id"], external_model_id="model-b", display_name="Model B",
    )

    await ai_route_repository.replace_route_models(
        "general",
        [
            {"model_id": second["id"], "priority": 0},
            {"model_id": first["id"], "priority": 1, "enabled": False},
        ],
    )
    routes = await ai_route_repository.list_route_models("general")
    assert [item["model_id"] for item in routes] == [second["id"], first["id"]]
    assert routes[1]["route_model_enabled"] is False

    with pytest.raises(ValueError, match="do not exist"):
        await ai_route_repository.replace_route_models(
            "general", [{"model_id": "missing", "priority": 0}],
        )
    after_failure = await ai_route_repository.list_route_models("general")
    assert [item["model_id"] for item in after_failure] == [second["id"], first["id"]]


@pytest.mark.asyncio
async def test_route_priority_timeout_and_size_constraints(temp_users_db):
    with pytest.raises(ValueError, match="priority"):
        await ai_route_repository.replace_route_models(
            "general",
            [{"model_id": "a", "priority": 0}, {"model_id": "b", "priority": 0}],
        )
    with pytest.raises(ValueError, match="models"):
        await ai_route_repository.replace_route_models(
            "general", [{"model_id": f"m{i}", "priority": i} for i in range(21)],
        )
    with pytest.raises(ValueError, match="timeout_seconds"):
        await ai_route_repository.set_route_options(
            "general", enabled=True, timeout_seconds=0, include_legacy_fallback=True,
        )
    assert await ai_route_repository.set_route_options(
        "general", enabled=False, timeout_seconds=120, include_legacy_fallback=False,
    )
    route = await ai_route_repository.get_route("general")
    assert route["enabled"] is False
    assert route["timeout_seconds"] == 120
    assert route["include_legacy_fallback"] is False


@pytest.mark.asyncio
async def test_test_run_repository_stores_only_sanitized_categories(temp_users_db):
    provider = await _provider()
    model = await ai_model_repository.create_model(
        provider["id"], external_model_id="model-a", display_name="Model A",
    )
    success = await ai_provider_test_repository.record_test_run(
        provider_id=provider["id"], model_id=model["id"],
        provider_name="Test Gemini", model_name="Model A",
        success=True, initiated_by=123, latency_ms=87,
    )
    assert success["success"] is True
    assert success["error_category"] is None

    with pytest.raises(ValueError, match="allowlisted"):
        await ai_provider_test_repository.record_test_run(
            provider_id=provider["id"], model_id=model["id"],
            provider_name="Test Gemini", model_name="Model A",
            success=False, initiated_by=123,
            error_category="raw API key leaked here",
        )
    with pytest.raises(ValueError, match="does not belong"):
        await ai_provider_test_repository.record_test_run(
            provider_id="different-provider", model_id=model["id"],
            provider_name="Other", model_name="Model A",
            success=False, initiated_by=123, error_category="provider_error",
        )

    rows = await ai_provider_test_repository.list_test_runs(provider_id=provider["id"])
    assert len(rows) == 1
    assert rows[0]["latency_ms"] == 87
    assert "secret" not in rows[0]


@pytest.mark.asyncio
async def test_active_model_requires_enabled_provider_with_credentials(temp_users_db):
    provider = await _provider()
    model = await ai_model_repository.create_model(
        provider["id"], external_model_id="model-a", display_name="Model A",
    )
    with pytest.raises(ai_model_repository.ModelProviderNotReady):
        await ai_model_repository.set_model_enabled(model["id"], True)
    assert await ai_model_repository.set_model_enabled(model["id"], False) is True
