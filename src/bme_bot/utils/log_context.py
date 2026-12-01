"""Correlation IDs propagated through async update handling and log records."""
from __future__ import annotations

import contextvars
import functools
import logging
import uuid

_current_correlation_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "bme_bot_correlation_id", default="-",
)


def get_correlation_id() -> str:
    """Return the correlation ID for the current async execution context."""
    return _current_correlation_id.get()


class CorrelationIdFilter(logging.Filter):
    """Populate a stable field so every configured handler can format records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "correlation_id"):
            record.correlation_id = get_correlation_id()
        return True


def with_update_correlation(handler):
    """Bind Telegram's update_id while a top-level async handler is running."""

    @functools.wraps(handler)
    async def wrapped(update, *args, **kwargs):
        update_id = getattr(update, "update_id", None)
        value = f"tg-{update_id}" if update_id is not None else f"local-{uuid.uuid4().hex[:12]}"
        token = _current_correlation_id.set(value)
        try:
            return await handler(update, *args, **kwargs)
        finally:
            _current_correlation_id.reset(token)

    return wrapped
