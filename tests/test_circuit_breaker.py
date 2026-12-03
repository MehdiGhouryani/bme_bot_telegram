import asyncio

import pytest

from bme_bot.utils.circuit_breaker import CircuitBreaker, call_with_breaker


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def make(threshold=3, cooldown=60):
    c = Clock()
    return CircuitBreaker("x", threshold, cooldown, clock=c), c


def test_opens_after_threshold():
    b, _ = make()
    for _ in range(2):
        b.record_failure()
    assert b.state == "closed" and b.allow()
    b.record_failure()
    assert b.state == "open" and not b.allow()


def test_success_resets_count():
    b, _ = make()
    b.record_failure(); b.record_failure(); b.record_success(); b.record_failure()
    assert b.state == "closed"


def test_half_open_single_probe_then_close():
    b, c = make()
    for _ in range(3):
        b.record_failure()
    c.t = 61
    assert b.state == "half-open"
    assert b.allow() is True
    assert b.allow() is False  # فقط یک پروب
    b.record_success()
    assert b.state == "closed" and b.allow()


def test_half_open_failure_reopens():
    b, c = make()
    for _ in range(3):
        b.record_failure()
    c.t = 61
    assert b.allow()
    b.record_failure()
    assert b.state == "open" and not b.allow()


def test_call_with_breaker():
    b, _ = make(threshold=1)

    async def boom():
        raise ValueError("x")

    async def ok():
        return 1

    with pytest.raises(ValueError):
        asyncio.run(call_with_breaker(b, boom))
    with pytest.raises(RuntimeError):
        asyncio.run(call_with_breaker(b, ok))



def test_cancelled_half_open_probe_releases_probe_slot():
    b, clock = make(threshold=1)
    b.record_failure()
    clock.t = 61

    async def cancelled():
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(call_with_breaker(b, cancelled))

    assert b.state == "half-open"
    assert b.allow() is True



def test_excluded_provider_configuration_error_does_not_count_as_failure():
    b, _ = make(threshold=1)

    class NotConfigured(Exception):
        pass

    async def skip_provider():
        raise NotConfigured("missing API key")

    with pytest.raises(NotConfigured):
        asyncio.run(
            call_with_breaker(
                b,
                skip_provider,
                excluded_exceptions=(NotConfigured,),
            )
        )

    assert b.state == "closed"
    assert b.allow() is True



def test_excluded_error_releases_half_open_probe_slot():
    b, clock = make(threshold=1)

    class NotConfigured(Exception):
        pass

    async def skip_provider():
        raise NotConfigured("provider has no API key")

    b.record_failure()
    clock.t = 61
    assert b.state == "half-open"

    # call_with_breaker owns the probe slot; do not pre-acquire it in the test.
    with pytest.raises(NotConfigured):
        asyncio.run(
            call_with_breaker(
                b,
                skip_provider,
                excluded_exceptions=(NotConfigured,),
            )
        )

    assert b.state == "half-open"
    assert b.allow() is True  # the excluded result must not wedge the probe slot
