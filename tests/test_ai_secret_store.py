from __future__ import annotations

import base64

import aiosqlite
import pytest
import pytest_asyncio

from bme_bot import config
from bme_bot.db import (
    ai_model_repository,
    ai_provider_repository,
    ai_provider_secret_repository,
    app_connection,
)
from bme_bot.db.ai_registry_schema import setup_ai_registry_tables
from bme_bot.services import ai_secret_store


@pytest_asyncio.fixture
async def temp_users_db(tmp_path, monkeypatch):
    db_path = tmp_path / "secret_store_test.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await app_connection.setup_users_database()
    await setup_ai_registry_tables()
    return db_path


def _set_key(monkeypatch, version: str, key: bytes) -> None:
    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", version)
    monkeypatch.setenv(
        f"AI_CREDENTIALS_MASTER_KEY_{version.upper()}",
        base64.b64encode(key).decode("ascii"),
    )


async def _provider(name: str = "Secret Store Test"):
    return await ai_provider_repository.create_provider(
        display_name=name,
        provider_kind="openai",
        protocol="litellm",
        created_by=321,
    )


async def _raw_record(provider_id: str):
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            """SELECT secret_ciphertext, secret_nonce, secret_key_version, secret_fingerprint
               FROM ai_providers WHERE id = ?""",
            (provider_id,),
        ) as cursor:
            return await cursor.fetchone()


@pytest.mark.asyncio
async def test_secret_is_encrypted_authenticated_and_hidden_from_public_metadata(
    temp_users_db, monkeypatch,
):
    key = bytes(range(32))
    _set_key(monkeypatch, "v1", key)
    provider = await _provider()
    secret = "sk-test-secret-that-must-never-be-stored-plaintext"

    assert await ai_secret_store.store_provider_credential(
        provider["id"], secret, updated_by=321,
    )
    ciphertext, nonce, version, fingerprint = await _raw_record(provider["id"])

    assert isinstance(ciphertext, bytes)
    assert secret.encode("utf-8") not in ciphertext
    assert len(ciphertext) >= 16
    assert len(nonce) == 12
    assert version == "v1"
    assert fingerprint
    assert await ai_secret_store.load_provider_credential(provider["id"]) == secret

    public = await ai_provider_repository.get_provider(provider["id"])
    assert "secret_ciphertext" not in public
    assert "secret_nonce" not in public
    assert "secret_key_version" not in public
    assert public["secret_fingerprint"] == fingerprint


@pytest.mark.asyncio
async def test_credential_replacement_uses_a_fresh_nonce(temp_users_db, monkeypatch):
    _set_key(monkeypatch, "v1", bytes(range(32)))
    provider = await _provider()

    await ai_secret_store.store_provider_credential(
        provider["id"], "first-secret", updated_by=321,
    )
    first = await _raw_record(provider["id"])
    await ai_secret_store.store_provider_credential(
        provider["id"], "first-secret", updated_by=321,
    )
    second = await _raw_record(provider["id"])

    assert first[1] != second[1]
    assert first[0] != second[0]
    assert first[3] == second[3]


@pytest.mark.asyncio
async def test_secret_input_validation_and_unknown_provider_are_safe(
    temp_users_db, monkeypatch,
):
    _set_key(monkeypatch, "v1", bytes(range(32)))
    provider = await _provider()

    with pytest.raises(ValueError, match="empty"):
        await ai_secret_store.store_provider_credential(
            provider["id"], "   ", updated_by=321,
        )
    with pytest.raises(ValueError, match="too long"):
        await ai_secret_store.store_provider_credential(
            provider["id"], "x" * 8193, updated_by=321,
        )
    with pytest.raises(ValueError, match="unsupported character"):
        await ai_secret_store.store_provider_credential(
            provider["id"], "prefix\x00suffix", updated_by=321,
        )
    with pytest.raises(ValueError, match="text"):
        await ai_secret_store.store_provider_credential(
            provider["id"], None, updated_by=321,
        )
    assert not await ai_secret_store.store_provider_credential(
        "provider-that-does-not-exist", "valid-secret", updated_by=321,
    )
    with pytest.raises(ai_secret_store.SecretStoreCredentialNotFound):
        await ai_secret_store.load_provider_credential("provider-that-does-not-exist")


@pytest.mark.asyncio
async def test_missing_or_malformed_master_key_fails_closed(
    temp_users_db, monkeypatch,
):
    _set_key(monkeypatch, "v1", bytes(range(32)))
    provider = await _provider()
    await ai_secret_store.store_provider_credential(
        provider["id"], "preserved-secret", updated_by=321,
    )

    monkeypatch.delenv("AI_CREDENTIALS_MASTER_KEY_V1")
    with pytest.raises(ai_secret_store.SecretStoreLocked):
        await ai_secret_store.load_provider_credential(provider["id"])

    monkeypatch.setenv("AI_CREDENTIALS_MASTER_KEY_V1", "not-valid-base64!")
    with pytest.raises(ai_secret_store.SecretStoreConfigurationError):
        await ai_secret_store.store_provider_credential(
            provider["id"], "replacement-secret", updated_by=999,
        )

    monkeypatch.setenv("AI_CREDENTIALS_MASTER_KEY_V1", base64.b64encode(bytes(range(32))).decode("ascii"))
    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v0")
    with pytest.raises(ai_secret_store.SecretStoreConfigurationError):
        await ai_secret_store.store_provider_credential(
            provider["id"], "replacement-secret", updated_by=999,
        )
    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v1")

    assert await ai_secret_store.load_provider_credential(provider["id"]) == "preserved-secret"


@pytest.mark.asyncio
async def test_ciphertext_tampering_and_cross_provider_copy_are_rejected(
    temp_users_db, monkeypatch,
):
    _set_key(monkeypatch, "v1", bytes(range(32)))
    first = await _provider("First")
    second = await _provider("Second")
    await ai_secret_store.store_provider_credential(
        first["id"], "first-provider-secret", updated_by=321,
    )
    ciphertext, nonce, version, fingerprint = await _raw_record(first["id"])

    async with app_connection.get_connection() as conn:
        await conn.execute(
            """UPDATE ai_providers
               SET secret_ciphertext = ?, secret_nonce = ?, secret_key_version = ?,
                   secret_fingerprint = ?
               WHERE id = ?""",
            (ciphertext, nonce, version, fingerprint, second["id"]),
        )
        await conn.commit()
    with pytest.raises(ai_secret_store.SecretStoreIntegrityError):
        await ai_secret_store.load_provider_credential(second["id"])

    damaged = bytearray(ciphertext)
    damaged[-1] ^= 0x01
    async with app_connection.get_connection() as conn:
        await conn.execute(
            "UPDATE ai_providers SET secret_ciphertext = ? WHERE id = ?",
            (bytes(damaged), first["id"]),
        )
        await conn.commit()
    with pytest.raises(ai_secret_store.SecretStoreIntegrityError):
        await ai_secret_store.load_provider_credential(first["id"])


@pytest.mark.asyncio
async def test_key_rotation_dry_run_then_atomic_apply(temp_users_db, monkeypatch):
    first_key = bytes(range(32))
    second_key = bytes(range(32, 64))
    _set_key(monkeypatch, "v1", first_key)
    first = await _provider("First")
    second = await _provider("Second")
    await ai_secret_store.store_provider_credential(
        first["id"], "first-secret", updated_by=321,
    )
    await ai_secret_store.store_provider_credential(
        second["id"], "second-secret", updated_by=321,
    )
    first_before = await _raw_record(first["id"])
    second_before = await _raw_record(second["id"])

    _set_key(monkeypatch, "v2", second_key)
    assert await ai_secret_store.load_provider_credential(first["id"]) == "first-secret"
    assert await ai_secret_store.rotate_provider_credentials(dry_run=True) == 2
    assert (await _raw_record(first["id"])) == first_before
    assert (await _raw_record(second["id"])) == second_before

    assert await ai_secret_store.rotate_provider_credentials(dry_run=False) == 2
    first_after = await _raw_record(first["id"])
    second_after = await _raw_record(second["id"])
    assert first_after[2] == "v2"
    assert second_after[2] == "v2"
    assert first_after[1] != first_before[1]
    assert second_after[1] != second_before[1]
    assert await ai_secret_store.load_provider_credential(first["id"]) == "first-secret"
    assert await ai_secret_store.load_provider_credential(second["id"]) == "second-secret"


@pytest.mark.asyncio
async def test_rotation_rolls_back_all_rows_if_any_credential_is_corrupt(
    temp_users_db, monkeypatch,
):
    _set_key(monkeypatch, "v1", bytes(range(32)))
    first = await _provider("First")
    second = await _provider("Second")
    await ai_secret_store.store_provider_credential(
        first["id"], "first-secret", updated_by=321,
    )
    await ai_secret_store.store_provider_credential(
        second["id"], "second-secret", updated_by=321,
    )

    async with app_connection.get_connection() as conn:
        async with conn.execute(
            """SELECT id, secret_ciphertext FROM ai_providers
               WHERE secret_ciphertext IS NOT NULL ORDER BY id"""
        ) as cursor:
            rows = await cursor.fetchall()
        first_id, second_id = rows[0][0], rows[1][0]
        first_ciphertext = rows[0][1]
        damaged = bytearray(rows[1][1])
        damaged[-1] ^= 1
        await conn.execute(
            "UPDATE ai_providers SET secret_ciphertext = ? WHERE id = ?",
            (bytes(damaged), second_id),
        )
        await conn.commit()

    _set_key(monkeypatch, "v2", bytes(range(32, 64)))
    with pytest.raises(ai_secret_store.SecretStoreIntegrityError):
        await ai_secret_store.rotate_provider_credentials(dry_run=False)

    async with app_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT secret_ciphertext, secret_key_version FROM ai_providers WHERE id = ?",
            (first_id,),
        ) as cursor:
            first_after = await cursor.fetchone()
    assert first_after[0] == first_ciphertext
    assert first_after[1] == "v1"


@pytest.mark.asyncio
async def test_provider_and_model_enable_require_decryptable_credential(
    temp_users_db, monkeypatch,
):
    _set_key(monkeypatch, "v1", bytes(range(32)))
    provider = await _provider()
    model = await ai_model_repository.create_model(
        provider["id"], external_model_id="model-test", display_name="Model Test",
    )
    await ai_secret_store.store_provider_credential(
        provider["id"], "valid-secret", updated_by=321,
    )
    assert await ai_provider_repository.set_provider_enabled(
        provider["id"], True, updated_by=321,
    )
    assert await ai_model_repository.set_model_enabled(model["id"], True)

    damaged = bytearray((await _raw_record(provider["id"]))[0])
    damaged[-1] ^= 1
    async with app_connection.get_connection() as conn:
        await conn.execute(
            "UPDATE ai_providers SET secret_ciphertext = ? WHERE id = ?",
            (bytes(damaged), provider["id"]),
        )
        await conn.execute(
            "UPDATE ai_models SET enabled = 0 WHERE id = ?",
            (model["id"],),
        )
        await conn.commit()

    with pytest.raises(ai_secret_store.SecretStoreIntegrityError):
        await ai_model_repository.set_model_enabled(model["id"], True)
    assert (await ai_model_repository.get_model(model["id"]))["enabled"] is False

    second_provider = await _provider("Corrupt provider")
    async with app_connection.get_connection() as conn:
        await conn.execute(
            """UPDATE ai_providers
               SET secret_ciphertext = ?, secret_nonce = ?, secret_key_version = ?,
                   secret_fingerprint = ?
               WHERE id = ?""",
            (b"x" * 32, b"n" * 12, "v1", "invalid-fingerprint", second_provider["id"]),
        )
        await conn.commit()
    with pytest.raises(ai_secret_store.SecretStoreIntegrityError):
        await ai_provider_repository.set_provider_enabled(
            second_provider["id"], True, updated_by=321,
        )
    assert (await ai_provider_repository.get_provider(second_provider["id"]))["enabled"] is False
