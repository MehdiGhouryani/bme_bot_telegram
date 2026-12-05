from __future__ import annotations

import asyncio
import base64
import hashlib

import pytest
import pytest_asyncio

from bme_bot import config
from bme_bot.db import ai_provider_repository, app_connection
from bme_bot.db.ai_registry_schema import setup_ai_registry_tables
from bme_bot.db.app_connection import setup_users_database
from bme_bot.services import ai_secret_intake, ai_secret_store


@pytest_asyncio.fixture
async def intake_db(tmp_path, monkeypatch):
    db_path = tmp_path / "secret_intake_test.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await setup_users_database()
    await setup_ai_registry_tables()
    monkeypatch.setattr(ai_secret_intake, "is_main_admin", lambda user_id: int(user_id) == 321)
    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v1")
    monkeypatch.setenv(
        "AI_CREDENTIALS_MASTER_KEY_V1",
        base64.b64encode(bytes(range(32))).decode("ascii"),
    )
    return db_path


async def _provider(name: str = "Intake Test Provider"):
    return await ai_provider_repository.create_provider(
        display_name=name,
        provider_kind="openai",
        protocol="openai_compatible",
        api_base="https://api.example.test/v1",
        created_by=321,
    )


async def _session_row(token: str):
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    async with app_connection.get_connection() as conn:
        async with conn.execute(
            """SELECT token_hash, provider_id, created_by, created_at, expires_at, consumed_at
               FROM ai_secret_intake_sessions WHERE token_hash = ?""",
            (digest,),
        ) as cursor:
            return await cursor.fetchone()


@pytest.mark.asyncio
async def test_session_persists_only_hash_and_is_bound_to_provider(intake_db):
    provider = await _provider()
    token = await ai_secret_intake.create_secret_intake_session(
        provider["id"], created_by=321,
    )
    row = await _session_row(token)

    assert len(token) == 43
    assert row is not None
    assert row[0] == hashlib.sha256(token.encode("ascii")).hexdigest()
    assert token not in repr(row)
    assert row[1] == provider["id"]
    assert row[2] == 321
    assert row[4] - row[3] == 600
    assert row[5] is None


@pytest.mark.asyncio
async def test_only_main_admin_can_create_intake_session(intake_db, monkeypatch):
    provider = await _provider()
    monkeypatch.setattr(ai_secret_intake, "is_main_admin", lambda _user_id: False)

    with pytest.raises(PermissionError):
        await ai_secret_intake.create_secret_intake_session(
            provider["id"], created_by=999,
        )


@pytest.mark.asyncio
async def test_new_session_revokes_previous_pending_link_for_provider(intake_db):
    provider = await _provider()
    old_token = await ai_secret_intake.create_secret_intake_session(
        provider["id"], created_by=321,
    )
    new_token = await ai_secret_intake.create_secret_intake_session(
        provider["id"], created_by=321,
    )

    with pytest.raises(ai_secret_intake.SecretIntakeInvalidToken):
        await ai_secret_intake.store_credential_from_intake(old_token, "old-secret")

    assert await ai_secret_intake.store_credential_from_intake(new_token, "new-secret") == provider["id"]
    assert await ai_secret_store.load_provider_credential(provider["id"]) == "new-secret"


@pytest.mark.asyncio
async def test_credential_replace_and_token_consumption_are_atomic_and_one_time(intake_db):
    provider = await _provider()
    await ai_secret_store.store_provider_credential(
        provider["id"], "existing-secret", updated_by=321,
    )
    token = await ai_secret_intake.create_secret_intake_session(
        provider["id"], created_by=321,
    )

    assert await ai_secret_intake.store_credential_from_intake(token, "replacement-secret") == provider["id"]
    assert await ai_secret_store.load_provider_credential(provider["id"]) == "replacement-secret"
    row = await _session_row(token)
    assert row[5] is not None

    with pytest.raises(ai_secret_intake.SecretIntakeInvalidToken):
        await ai_secret_intake.store_credential_from_intake(token, "replay-secret")
    assert await ai_secret_store.load_provider_credential(provider["id"]) == "replacement-secret"


@pytest.mark.asyncio
async def test_invalid_credential_does_not_consume_the_link(intake_db):
    provider = await _provider()
    token = await ai_secret_intake.create_secret_intake_session(
        provider["id"], created_by=321,
    )

    with pytest.raises(ValueError):
        await ai_secret_intake.store_credential_from_intake(token, "   ")
    assert (await _session_row(token))[5] is None

    await ai_secret_intake.store_credential_from_intake(token, "valid-after-retry")
    assert await ai_secret_store.load_provider_credential(provider["id"]) == "valid-after-retry"


@pytest.mark.asyncio
async def test_expired_token_is_rejected(intake_db, monkeypatch):
    provider = await _provider()
    token = await ai_secret_intake.create_secret_intake_session(
        provider["id"], created_by=321,
    )
    monkeypatch.setattr(ai_secret_intake.time, "time", lambda: 10**12)

    with pytest.raises(ai_secret_intake.SecretIntakeInvalidToken):
        await ai_secret_intake.store_credential_from_intake(token, "expired-secret")


@pytest.mark.asyncio
async def test_concurrent_submissions_only_allow_one_success(intake_db):
    provider = await _provider()
    token = await ai_secret_intake.create_secret_intake_session(
        provider["id"], created_by=321,
    )

    results = await asyncio.gather(
        ai_secret_intake.store_credential_from_intake(token, "first-concurrent-secret"),
        ai_secret_intake.store_credential_from_intake(token, "second-concurrent-secret"),
        return_exceptions=True,
    )
    successes = [item for item in results if item == provider["id"]]
    failures = [item for item in results if isinstance(item, ai_secret_intake.SecretIntakeInvalidToken)]

    assert len(successes) == 1
    assert len(failures) == 1
    assert await ai_secret_store.load_provider_credential(provider["id"]) in {
        "first-concurrent-secret",
        "second-concurrent-secret",
    }
