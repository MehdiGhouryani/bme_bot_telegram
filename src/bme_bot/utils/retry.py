# src/bme_bot/utils/retry.py
# Backoff محدود به خطاهای قابل‌تکرار و پاسخ صریح 429.

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import TypeVar

from telegram.error import RetryAfter

logger = logging.getLogger(__name__)

T = TypeVar("T")

_RETRYABLE_HTTPX_CONNECT_ERRORS = {
    "ConnectError", "ConnectTimeout", "PoolTimeout", "ProxyError",
}


def is_retryable(exc: BaseException) -> bool:
    """Retry only failures known to happen before a request is processed."""
    if isinstance(exc, RetryAfter):
        return True

    response = getattr(exc, "response", None)
    status = getattr(exc, "status_code", None) or getattr(response, "status_code", None)
    if status == 429:
        return True

    module = type(exc).__module__ or ""
    name = type(exc).__name__
    if module.startswith(("httpx", "httpcore")):
        return name in _RETRYABLE_HTTPX_CONNECT_ERRORS
    if module.startswith("telegram"):
        # async_retry is used for idempotent Telegram menu edits at these call sites.
        return name in {"NetworkError", "TimedOut"}
    return False


def _retry_after_seconds(exc: BaseException) -> float | None:
    if isinstance(exc, RetryAfter):
        value = getattr(exc, "retry_after", None)
        if hasattr(value, "total_seconds"):
            value = value.total_seconds()
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            return None

    response = getattr(exc, "response", None)
    header = getattr(response, "headers", {}).get("Retry-After")
    if not header:
        return None
    try:
        return max(0.0, float(header))
    except (TypeError, ValueError):
        try:
            retry_at = parsedate_to_datetime(header)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


async def async_retry(
    factory: Callable[[], Awaitable[T]],
    *,
    retries: int = 2,
    base_delay: float = 0.7,
    label: str = "op",
    max_retry_after_seconds: float = 30.0,
) -> T:
    """factory را تا retries+1 بار صدا می‌زند؛ فقط روی خطای گذرا تکرار می‌کند.

    خطاهای read/write و 5xx تکرار نمی‌شوند؛ ممکن است درخواست پردازش شده باشد.
    برای 429، زمان Retry-After رعایت می‌شود و از سقف انتظار عبور نمی‌کنیم.
    """
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return await factory()
        except Exception as e:
            last = e
            if attempt < retries and is_retryable(e):
                delay = _retry_after_seconds(e)
                if delay is None:
                    delay = (
                        max_retry_after_seconds + 1
                        if isinstance(e, RetryAfter)
                        else base_delay * (2 ** attempt)
                    )
                if delay > max_retry_after_seconds:
                    logger.warning(
                        "%s retry delay exceeds wait budget (retry_after=%.1fs)",
                        label, delay,
                    )
                    raise
                logger.warning(
                    "%s attempt %d/%d failed: %s — sleep %.1fs",
                    label, attempt + 1, retries + 1, e, delay,
                )
                await asyncio.sleep(delay)
                continue
            raise
    raise last  # type: ignore[misc]