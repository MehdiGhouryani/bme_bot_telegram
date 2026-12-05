from __future__ import annotations

import base64

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from bme_bot import config
from bme_bot.db import ai_provider_repository, app_connection
from bme_bot.db.ai_registry_schema import setup_ai_registry_tables
from bme_bot.db.app_connection import setup_users_database
from bme_bot.services import ai_secret_intake
from bme_bot.services.ai_secret_intake_web import (
    build_secret_intake_url,
    create_secret_intake_app,
)


PUBLIC_URL = "https://secrets.example.test"
REQUEST_HEADERS = {
    "Host": "secrets.example.test",
    "X-Forwarded-Proto": "https",
    "Origin": PUBLIC_URL,
    "Sec-Fetch-Site": "same-origin",
}


@pytest_asyncio.fixture
async def web_env(tmp_path, monkeypatch):
    db_path = tmp_path / "secret_intake_web_test.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(db_path))
    await setup_users_database()
    await setup_ai_registry_tables()
    monkeypatch.setattr(ai_secret_intake, "is_main_admin", lambda user_id: int(user_id) == 321)
    monkeypatch.setenv("AI_CREDENTIALS_ACTIVE_KEY_VERSION", "v1")
    monkeypatch.setenv(
        "AI_CREDENTIALS_MASTER_KEY_V1",
        base64.b64encode(bytes(range(32))).decode("ascii"),
    )

    provider = await ai_provider_repository.create_provider(
        display_name="Web Intake Provider",
        provider_kind="openai",
        protocol="openai_compatible",
        api_base="https://api.example.test/v1",
        created_by=321,
    )
    token = await ai_secret_intake.create_secret_intake_session(
        provider["id"], created_by=321,
    )
    client = TestClient(TestServer(create_secret_intake_app(PUBLIC_URL)))
    await client.start_server()
    try:
        yield client, provider["id"], token
    finally:
        await client.close()


def test_link_puts_token_in_fragment_not_path_or_query():
    token = "A" * 43
    link = build_secret_intake_url(PUBLIC_URL, token)
    assert link == f"{PUBLIC_URL}/ai-secret/setup#{token}"
    assert f"/{token}" not in link
    assert f"?{token}" not in link


def test_public_origin_normalizes_host_case_and_explicit_default_port():
    token = "A" * 43
    link = build_secret_intake_url(
        "HTTPS://Secrets.Example.Test:443/", token,
    )
    assert link == f"{PUBLIC_URL}/ai-secret/setup#{token}"


@pytest.mark.parametrize("url", [
    "http://secrets.example.test",
    "https://secrets.example.test/secret-path",
    "https://user:pass@secrets.example.test",
    "https://secrets.example.test?token=x",
    "https://secrets.example.test:8443",
])
def test_public_url_must_be_https_origin(url):
    with pytest.raises(ValueError):
        create_secret_intake_app(url)


@pytest.mark.asyncio
async def test_setup_page_is_no_store_and_removes_fragment_from_history(web_env):
    client, _provider_id, _token = web_env
    response = await client.get("/ai-secret/setup", headers={
        "Host": "secrets.example.test",
        "X-Forwarded-Proto": "https",
    })
    html = await response.text()

    assert response.status == 200
    assert response.headers["Cache-Control"].startswith("no-store")
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "window.history.replaceState" in html
    assert "window.location.hash.slice(1)" in html
    assert "Authorization" in html


@pytest.mark.asyncio
async def test_submission_requires_exact_https_origin_and_bearer_token(web_env):
    client, provider_id, token = web_env
    rejected = await client.post(
        "/ai-secret/submit",
        json={"credential": "blocked-secret"},
        headers={
            "Host": "secrets.example.test",
            "X-Forwarded-Proto": "https",
            "Origin": "https://attacker.example",
            "Authorization": f"Bearer {token}",
        },
    )
    assert rejected.status == 403

    missing_token = await client.post(
        "/ai-secret/submit",
        json={"credential": "blocked-secret"},
        headers={**REQUEST_HEADERS},
    )
    assert missing_token.status == 401

    async with app_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT secret_ciphertext FROM ai_providers WHERE id = ?",
            (provider_id,),
        ) as cursor:
            assert (await cursor.fetchone())[0] is None


@pytest.mark.asyncio
async def test_valid_submission_stores_secret_and_replay_is_rejected(web_env):
    client, provider_id, token = web_env
    response = await client.post(
        "/ai-secret/submit",
        json={"credential": "web-form-secret"},
        headers={**REQUEST_HEADERS, "Authorization": f"Bearer {token}"},
    )
    assert response.status == 200
    assert await response.json() == {"message": "Credential stored"}

    replay = await client.post(
        "/ai-secret/submit",
        json={"credential": "replay-secret"},
        headers={**REQUEST_HEADERS, "Authorization": f"Bearer {token}"},
    )
    assert replay.status == 401

    from bme_bot.services.ai_secret_store import load_provider_credential
    assert await load_provider_credential(provider_id) == "web-form-secret"


@pytest.mark.asyncio
async def test_http_forwarded_scheme_and_wrong_host_are_rejected(web_env):
    client, _provider_id, _token = web_env
    response = await client.get("/ai-secret/setup", headers={
        "Host": "secrets.example.test",
        "X-Forwarded-Proto": "http",
    })
    assert response.status == 404

    wrong_host = await client.get("/ai-secret/setup", headers={
        "Host": "attacker.example.test",
        "X-Forwarded-Proto": "https",
    })
    assert wrong_host.status == 404


@pytest.mark.asyncio
async def test_oversized_body_is_rejected_without_consuming_link(web_env):
    client, provider_id, token = web_env
    response = await client.post(
        "/ai-secret/submit",
        json={"credential": "x" * (13 * 1024)},
        headers={**REQUEST_HEADERS, "Authorization": f"Bearer {token}"},
    )
    assert response.status == 413

    async with app_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT secret_ciphertext FROM ai_providers WHERE id = ?",
            (provider_id,),
        ) as cursor:
            assert (await cursor.fetchone())[0] is None


@pytest.mark.asyncio
async def test_submission_rejects_query_parameters_without_consuming_link(web_env):
    client, provider_id, token = web_env
    response = await client.post(
        "/ai-secret/submit?api_key=must-not-be-accepted",
        json={"credential": "query-blocked-secret"},
        headers={**REQUEST_HEADERS, "Authorization": f"Bearer {token}"},
    )
    assert response.status == 404

    async with app_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT secret_ciphertext FROM ai_providers WHERE id = ?",
            (provider_id,),
        ) as cursor:
            assert (await cursor.fetchone())[0] is None
