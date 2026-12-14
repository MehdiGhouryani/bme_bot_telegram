# tests/test_web_auth_use_case.py

import asyncio
import ast
import sqlite3
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import aiosqlite
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_web.migrations import WEB_AUTH_MIGRATIONS
from studentsbme.application.web_auth import (
    WebAuthNotConfigured,
    WebAuthService,
)
from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner
from studentsbme.infrastructure.sqlite_web_auth_repository import SQLiteWebAuthRepository


async def make_auth_service(tmp_path):
    db_path = tmp_path / "users.db"

    def connection_factory():
        return aiosqlite.connect(db_path, timeout=10)

    connection = sqlite3.connect(db_path)
    connection.execute(
        "CREATE TABLE users (user_id INTEGER PRIMARY KEY, is_banned INTEGER NOT NULL DEFAULT 0)"
    )
    connection.executemany(
        "INSERT INTO users (user_id, is_banned) VALUES (?, ?)",
        [(12345, 0), (111, 0), (222, 0), (999, 1)],
    )
    connection.commit()
    connection.close()

    runner = SQLiteMigrationRunner(
        connection_factory,
        WEB_AUTH_MIGRATIONS,
        history_table="web_schema_migrations",
    )
    await runner.apply_pending()
    repository = SQLiteWebAuthRepository(connection_factory)
    service = WebAuthService(
        repository,
        bot_username="studentsbme_bot",
        link_ttl_seconds=120,
        session_ttl_seconds=7200,
    )
    return service, repository, db_path


def token_from_link(deep_link):
    start_parameter = parse_qs(urlparse(deep_link).query)["start"][0]
    assert start_parameter.startswith("link_")
    return start_parameter[len("link_"):]


@pytest.mark.asyncio
async def test_link_flow_consumes_one_time_token_and_creates_opaque_session(tmp_path):
    service, _, db_path = await make_auth_service(tmp_path)

    started = await service.start_link(now=1_000)
    token = token_from_link(started.deep_link)
    assert len(parse_qs(urlparse(started.deep_link).query)["start"][0]) <= 64
    assert started.expires_at == 1_120
    assert await service.get_link_status(started.request_id, now=1_001) == "pending"

    connection = sqlite3.connect(db_path)
    stored_request_hash, stored_token_hash = connection.execute(
        "SELECT request_id_hash, token_hash FROM web_auth_requests"
    ).fetchone()
    connection.close()
    assert stored_request_hash != started.request_id
    assert stored_token_hash != token

    assert await service.consume_link_token(token, 12345, now=1_010) is True
    assert await service.get_link_status(started.request_id, now=1_011) == "linked"
    assert await service.consume_link_token(token, 12345, now=1_012) is False

    session = await service.complete_link(started.request_id, now=1_020)
    assert session is not None
    assert session.user_id == 12345
    assert session.expires_at == 8_220
    assert await service.get_link_status(started.request_id, now=1_021) == "completed"

    stored_session_hash = sqlite3.connect(db_path).execute(
        "SELECT session_hash FROM web_sessions"
    ).fetchone()[0]
    assert stored_session_hash != session.session_token

    active = await service.get_session(session.session_token, now=1_030)
    assert active.user_id == 12345
    assert active.expires_at == 8_220
    assert await service.complete_link(started.request_id, now=1_031) is None

    assert await service.logout(session.session_token, now=1_040) is True
    assert await service.get_session(session.session_token, now=1_041) is None
    assert await service.logout(session.session_token, now=1_042) is False


@pytest.mark.asyncio
async def test_link_token_expires_and_cannot_be_consumed(tmp_path):
    service, _, _ = await make_auth_service(tmp_path)
    started = await service.start_link(now=2_000)
    token = token_from_link(started.deep_link)

    assert await service.consume_link_token(token, 12345, now=2_120) is False
    assert await service.get_link_status(started.request_id, now=2_120) == "expired"
    assert await service.complete_link(started.request_id, now=2_120) is None


@pytest.mark.asyncio
async def test_concurrent_token_consumption_is_atomic_and_single_use(tmp_path):
    service, _, _ = await make_auth_service(tmp_path)
    started = await service.start_link(now=3_000)
    token = token_from_link(started.deep_link)

    results = await asyncio.gather(
        service.consume_link_token(token, 111, now=3_010),
        service.consume_link_token(token, 222, now=3_010),
    )

    assert sorted(results) == [False, True]
    assert await service.get_link_status(started.request_id, now=3_011) == "linked"


@pytest.mark.asyncio
async def test_banned_or_unknown_users_cannot_consume_link_tokens(tmp_path):
    service, _, _ = await make_auth_service(tmp_path)
    started = await service.start_link(now=3_500)
    token = token_from_link(started.deep_link)

    assert await service.consume_link_token(token, 999, now=3_510) is False
    assert await service.get_link_status(started.request_id, now=3_511) == "pending"
    assert await service.consume_link_token(token, 888, now=3_512) is False
    assert await service.consume_link_token(token, 12345, now=3_513) is True


@pytest.mark.asyncio
async def test_banned_user_session_is_invalidated_on_next_request(tmp_path):
    service, _, db_path = await make_auth_service(tmp_path)
    started = await service.start_link(now=3_600)
    token = token_from_link(started.deep_link)
    assert await service.consume_link_token(token, 12345, now=3_610)
    session = await service.complete_link(started.request_id, now=3_620)
    assert session is not None
    assert await service.get_session(session.session_token, now=3_621) is not None

    connection = sqlite3.connect(db_path)
    connection.execute("UPDATE users SET is_banned = 1 WHERE user_id = 12345")
    connection.commit()
    connection.close()

    assert await service.get_session(session.session_token, now=3_622) is None


@pytest.mark.asyncio
async def test_invalid_tokens_and_request_ids_fail_closed(tmp_path):
    service, _, _ = await make_auth_service(tmp_path)

    assert await service.consume_link_token("not-a-token", 123, now=1_000) is False
    assert await service.get_link_status("not-a-request", now=1_000) == "expired"
    assert await service.complete_link("not-a-request", now=1_000) is None
    assert await service.get_session("not-a-session", now=1_000) is None
    assert await service.logout("not-a-session", now=1_000) is False


@pytest.mark.asyncio
async def test_expired_request_cleanup_removes_old_link_records(tmp_path):
    service, repository, db_path = await make_auth_service(tmp_path)
    started = await service.start_link(now=4_000)
    token = token_from_link(started.deep_link)
    assert await service.consume_link_token(token, 12345, now=4_010)

    deleted_requests, deleted_sessions = await repository.cleanup_expired(4_121)
    assert deleted_requests == 1
    assert deleted_sessions == 0
    assert await service.get_link_status(started.request_id, now=4_121) == "expired"

    connection = sqlite3.connect(db_path)
    remaining = connection.execute("SELECT COUNT(*) FROM web_auth_requests").fetchone()[0]
    connection.close()
    assert remaining == 0


def test_web_auth_requires_a_valid_bot_username():
    with pytest.raises(WebAuthNotConfigured, match="username"):
        WebAuthService(
            object(),
            bot_username="invalid username",
        )


@pytest.mark.asyncio
async def test_web_auth_start_requires_configured_bot_username():
    service = WebAuthService(object())
    with pytest.raises(WebAuthNotConfigured, match="not configured"):
        await service.start_link(now=1_000)


def test_web_auth_use_case_has_no_bot_or_web_framework_imports():
    source = (
        PROJECT_ROOT / "src" / "studentsbme" / "application" / "web_auth.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)

    forbidden_roots = {"bme_bot", "telegram", "fastapi", "starlette"}
    assert not any(
        module.split(".", 1)[0] in forbidden_roots
        for module in imported_modules
    )
