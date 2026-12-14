import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from telegram.error import NetworkError, RetryAfter

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.utils.retry import async_retry, is_retryable  # noqa: E402


@pytest.mark.asyncio
async def test_async_retry_waits_for_exact_telegram_retry_after(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RetryAfter(3)
        return "ok"

    result = await async_retry(operation, retries=1, base_delay=0.1)

    assert result == "ok"
    assert calls == 2
    sleep.assert_awaited_once_with(3.0)


@pytest.mark.asyncio
async def test_async_retry_does_not_retry_before_long_retry_after(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        raise RetryAfter(90)

    with pytest.raises(RetryAfter):
        await async_retry(operation, retries=2, max_retry_after_seconds=30)

    assert calls == 1
    sleep.assert_not_awaited()


def test_read_errors_are_not_retried_after_request_may_have_been_sent():
    assert is_retryable(httpx.ReadError("connection reset")) is False
    assert is_retryable(httpx.ReadTimeout("response timed out")) is False
    assert is_retryable(httpx.WriteError("connection dropped")) is False


def test_only_safe_httpx_connection_setup_errors_are_retryable():
    assert is_retryable(httpx.ConnectError("connection refused")) is True
    assert is_retryable(httpx.ConnectTimeout("connect timed out")) is True
    assert is_retryable(httpx.PoolTimeout("pool exhausted")) is True
    assert is_retryable(httpx.RemoteProtocolError("server disconnected")) is False


def test_http_5xx_is_not_retried_without_idempotency_guarantee():
    request = httpx.Request("POST", "https://provider.example/transcribe")
    response = httpx.Response(503, request=request)
    error = httpx.HTTPStatusError("service unavailable", request=request, response=response)

    assert is_retryable(error) is False


@pytest.mark.asyncio
async def test_async_retry_honors_http_retry_after_header(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    request = httpx.Request("POST", "https://provider.example/transcribe")
    response = httpx.Response(429, request=request, headers={"Retry-After": "4"})
    error = httpx.HTTPStatusError("rate limited", request=request, response=response)
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise error
        return "ok"

    assert await async_retry(operation, retries=1) == "ok"
    assert calls == 2
    sleep.assert_awaited_once_with(4.0)


@pytest.mark.asyncio
async def test_async_retry_does_not_replay_post_after_read_error(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        raise httpx.ReadError("connection reset after upload")

    with pytest.raises(httpx.ReadError):
        await async_retry(operation, retries=2)

    assert calls == 1
    sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_async_retry_keeps_idempotent_telegram_menu_retryable(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise NetworkError("connection reset")
        return "ok"

    assert await async_retry(operation, retries=1) == "ok"
    assert calls == 2
    sleep.assert_awaited_once_with(0.7)
