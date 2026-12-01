import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from telegram.error import RetryAfter

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.utils.retry import async_retry  # noqa: E402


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
