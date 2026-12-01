"""Single-attempt Telegram delivery with explicit uncertainty semantics.

Sending a new message is not safely retryable after a network timeout: Telegram
may have accepted the request even when the client never received its response.
Callers must distinguish a definite API rejection (safe to use a fallback) from
an unknown outcome (do not send the same content again automatically).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any, Awaitable, Callable

from telegram.error import BadRequest, NetworkError, RetryAfter, TelegramError

logger = logging.getLogger(__name__)


class DeliveryStatus(str, Enum):
    SENT = "sent"
    REJECTED = "rejected"
    RATE_LIMITED = "rate_limited"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class DeliveryResult:
    status: DeliveryStatus
    value: Any = None
    retry_after: float | None = None
    error_type: str | None = None


class DeliveryOutcomeUnknown(RuntimeError):
    """Telegram may have accepted a send, but its response was not received."""


class DeliveryRateLimited(RuntimeError):
    """Telegram explicitly rejected the request due to rate limiting."""

    def __init__(self, retry_after: float | None):
        self.retry_after = retry_after
        super().__init__(f"Telegram rate limited this operation (retry_after={retry_after})")


def _retry_after_seconds(exc: RetryAfter) -> float | None:
    value = getattr(exc, "retry_after", None)
    if hasattr(value, "total_seconds"):
        value = value.total_seconds()
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


async def call_telegram_once(
    factory: Callable[[], Awaitable[Any]], *, label: str = "telegram_operation",
) -> DeliveryResult:
    """Run exactly once and classify whether a fallback/retry is safe.

    BadRequest and other explicit Telegram API errors mean the request was
    rejected. RetryAfter is surfaced to the caller with Telegram's exact delay.
    Network errors and unexpected exceptions have an ambiguous outcome.
    """
    try:
        value = await factory()
    except RetryAfter as exc:
        delay = _retry_after_seconds(exc)
        logger.warning("%s rate limited retry_after=%s", label, delay)
        return DeliveryResult(
            DeliveryStatus.RATE_LIMITED, retry_after=delay,
            error_type=type(exc).__name__,
        )
    except BadRequest as exc:
        # For edits, Telegram can return this when the target already has the
        # requested content. Treat it as success so callers do not send a
        # duplicate replacement message.
        if "message is not modified" in str(exc).casefold():
            return DeliveryResult(DeliveryStatus.SENT, error_type="MessageNotModified")
        logger.info("%s rejected by Telegram: %s", label, exc)
        return DeliveryResult(DeliveryStatus.REJECTED, error_type=type(exc).__name__)
    except NetworkError as exc:
        logger.warning("%s outcome unknown after network error: %s", label, type(exc).__name__)
        return DeliveryResult(DeliveryStatus.UNKNOWN, error_type=type(exc).__name__)
    except TelegramError as exc:
        # Telegram returned a definite API error (e.g. Forbidden/NotFound).
        logger.warning("%s rejected by Telegram: %s", label, type(exc).__name__)
        return DeliveryResult(DeliveryStatus.REJECTED, error_type=type(exc).__name__)
    except Exception as exc:
        # Unknown exceptions are not assumed to be safe-to-retry.
        logger.exception("%s failed with an unexpected error", label)
        return DeliveryResult(DeliveryStatus.UNKNOWN, error_type=type(exc).__name__)

    if isinstance(value, dict) and value.get("ok") is False:
        logger.warning("%s returned ok=false", label)
        return DeliveryResult(DeliveryStatus.REJECTED, value=value, error_type="ApiRejected")
    return DeliveryResult(DeliveryStatus.SENT, value=value)


def raise_for_unsafe_fallback(result: DeliveryResult, *, label: str) -> None:
    """Raise for ambiguous/rate-limited outcomes so callers won't blindly resend."""
    if result.status is DeliveryStatus.UNKNOWN:
        raise DeliveryOutcomeUnknown(
            f"{label}: Telegram delivery outcome is unknown "
            f"(error={result.error_type or 'unknown'})"
        )
    if result.status is DeliveryStatus.RATE_LIMITED:
        raise DeliveryRateLimited(result.retry_after)
