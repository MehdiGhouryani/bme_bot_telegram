"""Shared per-chat pacing for multi-message equipment delivery.

The limiter is shared by the main equipment viewer and the maintenance viewer.
It coordinates concurrent tasks for the same Telegram chat, rather than only
spacing messages within one user's operation.
"""
from __future__ import annotations

import asyncio
import weakref
from contextlib import asynccontextmanager
from dataclasses import dataclass


@dataclass
class _ChatState:
    lock: asyncio.Lock
    delivery_lock: asyncio.Lock
    sessions: int = 0
    next_send_at: float = 0.0
    blocked_until: float = 0.0
    last_used_at: float = 0.0


class ChatMessageRateLimiter:
    """Serialize delivery sessions and message slots per chat/event loop."""

    def __init__(self, *, stale_after_seconds: float = 300.0) -> None:
        if stale_after_seconds <= 0:
            raise ValueError("stale_after_seconds must be positive")
        self._stale_after_seconds = stale_after_seconds
        self._states_by_loop: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()

    def _state_for(self, chat_id: int) -> tuple[asyncio.AbstractEventLoop, _ChatState]:
        loop = asyncio.get_running_loop()
        states = self._states_by_loop.get(loop)
        if states is None:
            states = {}
            self._states_by_loop[loop] = states

        now = loop.time()
        # A long-lived bot may visit many chats. Prune only states that have
        # been idle longer than the stale window and are not currently queued.
        for old_chat_id, old_state in list(states.items()):
            if (
                old_chat_id != chat_id
                and not old_state.lock.locked()
                and old_state.sessions == 0
                and old_state.blocked_until <= now
                and old_state.next_send_at <= now
                and now - old_state.last_used_at > self._stale_after_seconds
            ):
                states.pop(old_chat_id, None)

        state = states.get(chat_id)
        if state is None:
            state = _ChatState(lock=asyncio.Lock(), delivery_lock=asyncio.Lock(), last_used_at=now)
            states[chat_id] = state
        else:
            state.last_used_at = now
        return loop, state

    @asynccontextmanager
    async def session(self, chat_id: int, *, wait: bool = True):
        """Yield False for busy navigation; queued content remains cancellable."""
        loop, state = self._state_for(chat_id)
        if not wait and state.sessions:
            yield False
            return
        state.sessions += 1
        try:
            async with state.delivery_lock:
                yield True
        finally:
            state.sessions -= 1
            state.last_used_at = loop.time()

    async def acquire(self, chat_id: int, interval_seconds: float) -> None:
        """Reserve the next send slot; all tasks for a chat share this schedule."""
        interval = max(0.0, float(interval_seconds))
        if interval == 0:
            return

        loop, state = self._state_for(chat_id)
        async with state.lock:
            # Re-check after every sleep. A concurrent RetryAfter may extend
            # blocked_until while this task is waiting for its old time slot.
            while True:
                now = loop.time()
                target = max(state.next_send_at, state.blocked_until)
                delay = target - now
                if delay <= 0:
                    break
                await asyncio.sleep(delay)

            now = loop.time()
            state.next_send_at = now + interval
            state.last_used_at = now

    async def defer(self, chat_id: int, retry_after: float, *, margin_seconds: float = 0.25) -> None:
        """Extend the chat-wide pause after Telegram explicitly returns 429."""
        delay = max(0.0, float(retry_after))
        loop, state = self._state_for(chat_id)
        # Publish this synchronously before waiting for the lock so tasks
        # already sleeping wake and re-check the newly extended deadline.
        state.blocked_until = max(
            state.blocked_until,
            loop.time() + delay + max(0.0, margin_seconds),
        )
        async with state.lock:
            state.next_send_at = max(state.next_send_at, state.blocked_until)
            state.last_used_at = loop.time()


_equipment_chat_rate_limiter = ChatMessageRateLimiter()


def chat_send_interval_seconds(chat_type: str | None) -> float:
    """Telegram's published per-chat guidance, with a small safety margin."""
    if chat_type == "private":
        return 1.1
    # Groups/supergroups are limited to about 20 messages per minute.
    return 3.1


async def wait_for_equipment_chat_send(chat_id: int, interval_seconds: float) -> None:
    await _equipment_chat_rate_limiter.acquire(chat_id, interval_seconds)


async def defer_equipment_chat_sends(
    chat_id: int, retry_after: float | None, interval_seconds: float,
) -> None:
    delay = interval_seconds if retry_after is None else retry_after
    await _equipment_chat_rate_limiter.defer(chat_id, delay)


@asynccontextmanager
async def equipment_chat_delivery_session(chat_id: int, *, wait: bool = True):
    async with _equipment_chat_rate_limiter.session(chat_id, wait=wait) as acquired:
        yield acquired
