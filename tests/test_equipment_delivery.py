import asyncio
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.utils.equipment_delivery import ChatMessageRateLimiter  # noqa: E402


@pytest.mark.asyncio
async def test_concurrent_reservations_for_same_chat_are_spaced():
    limiter = ChatMessageRateLimiter()
    loop = asyncio.get_running_loop()
    send_starts = []

    async def reserve_slot():
        await limiter.acquire(chat_id=12345, interval_seconds=0.025)
        send_starts.append(loop.time())

    await asyncio.gather(*(reserve_slot() for _ in range(5)))

    assert len(send_starts) == 5
    ordered = sorted(send_starts)
    assert all(
        later - earlier >= 0.020
        for earlier, later in zip(ordered, ordered[1:])
    )


@pytest.mark.asyncio
async def test_rate_limit_deferral_blocks_all_operations_in_same_chat():
    limiter = ChatMessageRateLimiter()
    chat_id = 67890

    await limiter.defer(chat_id, retry_after=0.06, margin_seconds=0)
    started_at = asyncio.get_running_loop().time()
    await limiter.acquire(chat_id, interval_seconds=0.01)
    elapsed = asyncio.get_running_loop().time() - started_at

    assert elapsed >= 0.05


@pytest.mark.asyncio
async def test_different_chats_do_not_share_wait_schedule():
    limiter = ChatMessageRateLimiter()
    loop = asyncio.get_running_loop()

    await limiter.acquire(chat_id=111, interval_seconds=0.2)
    started_at = loop.time()
    await limiter.acquire(chat_id=222, interval_seconds=0.2)

    assert loop.time() - started_at < 0.1


@pytest.mark.asyncio
async def test_zero_interval_is_no_wait_and_does_not_create_chat_state():
    limiter = ChatMessageRateLimiter()
    await limiter.acquire(chat_id=123, interval_seconds=0)
    assert not limiter._states_by_loop



@pytest.mark.asyncio
async def test_stale_state_pruning_preserves_future_rate_limit_cooldown():
    limiter = ChatMessageRateLimiter(stale_after_seconds=0.01)
    chat_id = 45678

    await limiter.defer(chat_id, retry_after=0.08, margin_seconds=0)
    await asyncio.sleep(0.02)

    # Touching a different chat triggers stale-state pruning. The pending
    # cooldown for the first chat must survive that pruning pass.
    await limiter.acquire(chat_id=45679, interval_seconds=0.005)
    started_at = asyncio.get_running_loop().time()
    await limiter.acquire(chat_id, interval_seconds=0.01)
    elapsed = asyncio.get_running_loop().time() - started_at

    # An idle state may be pruned only after its blocked/next-send deadlines
    # have passed; otherwise a long RetryAfter could be forgotten.
    assert elapsed >= 0.05



@pytest.mark.asyncio
async def test_delivery_sessions_serialize_complete_responses_for_same_chat():
    limiter = ChatMessageRateLimiter()
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_started = asyncio.Event()
    order = []

    async def first_response():
        async with limiter.session(chat_id=987):
            order.append("first-start")
            first_started.set()
            await release_first.wait()
            order.append("first-finish")

    async def second_response():
        await first_started.wait()
        async with limiter.session(chat_id=987):
            order.append("second-start")
            second_started.set()

    first = asyncio.create_task(first_response())
    await first_started.wait()
    second = asyncio.create_task(second_response())
    await asyncio.sleep(0)

    assert not second_started.is_set()
    assert order == ["first-start"]

    release_first.set()
    await asyncio.gather(first, second)

    assert order == ["first-start", "first-finish", "second-start"]


@pytest.mark.asyncio
async def test_delivery_sessions_for_different_chats_run_independently():
    limiter = ChatMessageRateLimiter()
    release_first = asyncio.Event()
    second_started = asyncio.Event()

    async def first_response():
        async with limiter.session(chat_id=111):
            await release_first.wait()

    async def second_response():
        async with limiter.session(chat_id=222):
            second_started.set()

    first = asyncio.create_task(first_response())
    await asyncio.sleep(0)
    second = asyncio.create_task(second_response())
    await second_started.wait()

    release_first.set()
    await asyncio.gather(first, second)
