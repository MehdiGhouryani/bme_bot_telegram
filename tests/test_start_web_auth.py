"""Telegram /start deep-link adapter tests."""

import sys
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.constants import ChatType

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.db import users_repository
from bme_bot.handlers import start


def make_update(chat_type=ChatType.PRIVATE):
    message = SimpleNamespace(reply_text=AsyncMock())
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=42, username="tester"),
        effective_chat=SimpleNamespace(id=42, type=chat_type),
        effective_message=message,
    )
    return update, message


@pytest.mark.asyncio
async def test_start_consumes_web_link_only_in_private_chat(monkeypatch):
    save_user = AsyncMock()
    monkeypatch.setattr(users_repository, "save_user", save_user)
    repository = object()
    monkeypatch.setattr(
        start,
        "SQLiteWebAuthRepository",
        lambda connection_factory: repository,
    )
    consume = AsyncMock(return_value=True)

    class FakeWebAuthService:
        def __init__(self, supplied_repository):
            assert supplied_repository is repository

        async def consume_link_token(self, token, user_id):
            return await consume(token, user_id)

    monkeypatch.setattr(start, "WebAuthService", FakeWebAuthService)
    update, message = make_update()
    context = SimpleNamespace(user_data={}, args=["link_abcdefghijklmnopqrstuvwxyz_1234567890123456"])

    await start.start(update, context)

    save_user.assert_awaited_once_with(42, "tester", 42)
    consume.assert_awaited_once_with("abcdefghijklmnopqrstuvwxyz_1234567890123456", 42)
    assert "با موفقیت" in message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_start_does_not_consume_web_link_from_group_chat(monkeypatch):
    save_user = AsyncMock()
    monkeypatch.setattr(users_repository, "save_user", save_user)

    def unexpected_repository(*args, **kwargs):
        raise AssertionError("group deep-links must not be consumed")

    monkeypatch.setattr(start, "SQLiteWebAuthRepository", unexpected_repository)
    update, message = make_update(ChatType.GROUP)
    context = SimpleNamespace(user_data={}, args=["link_abcdefghijklmnopqrstuvwxyz_1234567890123456"])

    await start.start(update, context)

    assert "گفت‌وگوی خصوصی" in message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_start_handles_unavailable_web_auth_schema_without_crashing(monkeypatch):
    monkeypatch.setattr(users_repository, "save_user", AsyncMock())

    class FakeWebAuthService:
        def __init__(self, repository):
            pass

        async def consume_link_token(self, token, user_id):
            raise sqlite3.OperationalError("no such table: web_auth_requests")

    monkeypatch.setattr(start, "WebAuthService", FakeWebAuthService)
    update, message = make_update()
    context = SimpleNamespace(user_data={}, args=["link_abcdefghijklmnopqrstuvwxyz_1234567890123456"])

    await start.start(update, context)

    assert "آماده نیست" in message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_start_reports_expired_or_invalid_web_link(monkeypatch):
    monkeypatch.setattr(users_repository, "save_user", AsyncMock())

    class FakeWebAuthService:
        def __init__(self, repository):
            pass

        async def consume_link_token(self, token, user_id):
            return False

    monkeypatch.setattr(start, "WebAuthService", FakeWebAuthService)
    update, message = make_update()
    context = SimpleNamespace(user_data={}, args=["link_abcdefghijklmnopqrstuvwxyz_1234567890123456"])

    await start.start(update, context)

    assert "نامعتبر یا منقضی" in message.reply_text.await_args.args[0]
