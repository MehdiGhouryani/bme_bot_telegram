"""Circuit breaker سبک برای زنجیره‌ی ارائه‌دهنده‌ها (OCR/STT/AI).

حالت‌ها: closed → (N شکست پیاپی) → open → (بعد از cooldown) → half-open
(فقط یک پروب) → موفق: closed / شکست: دوباره open.
هدف: وقتی یک provider خراب است (مثل ۴۰۴ منسوخ‌شدن مدل)، هر درخواست کاربر
منتظر timeout آن نماند و سهمیه‌ی روزانه هدر نرود.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 3
    cooldown_seconds: float = 60.0
    clock: Callable[[], float] = time.monotonic
    _failures: int = field(default=0, init=False)
    _opened_at: float | None = field(default=None, init=False)
    _probing: bool = field(default=False, init=False)

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if self.clock() - self._opened_at >= self.cooldown_seconds:
            return "half-open"
        return "open"

    def allow(self) -> bool:
        """آیا الان اجازه‌ی صدا زدن provider هست؟ در half-open فقط یک پروب."""
        s = self.state
        if s == "closed":
            return True
        if s == "half-open" and not self._probing:
            self._probing = True
            return True
        return False

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._probing = False

    def release_probe(self) -> None:
        """Release an abandoned half-open probe without counting cancellation as provider failure."""
        self._probing = False

    def record_failure(self) -> None:
        self._probing = False
        self._failures += 1
        if self._failures >= self.failure_threshold or self._opened_at is not None:
            self._opened_at = self.clock()


_registry: dict[str, CircuitBreaker] = {}


def get_breaker(name: str, **kw) -> CircuitBreaker:
    if name not in _registry:
        _registry[name] = CircuitBreaker(name, **kw)
    return _registry[name]


async def call_with_breaker(
    breaker: CircuitBreaker,
    fn,
    *,
    excluded_exceptions: tuple[type[BaseException], ...] = (),
):
    """fn: coroutine-factory. اگر breaker باز باشد RuntimeError می‌دهد تا
    زنجیره‌ی fallback بدون انتظار به provider بعدی برود."""
    if not breaker.allow():
        raise RuntimeError(f"circuit open: {breaker.name}")
    try:
        result = await fn()
    except asyncio.CancelledError:
        breaker.release_probe()
        raise
    except Exception as exc:
        if isinstance(exc, excluded_exceptions):
            # In half-open, every accepted call owns the single probe slot.
            # A configuration skip is not a provider failure, but it must
            # still release that slot so a later configured attempt can probe.
            breaker.release_probe()
        else:
            breaker.record_failure()
        raise
    breaker.record_success()
    return result
