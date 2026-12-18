"""Request-scoped observability and safe default response headers for the Web API."""

from __future__ import annotations

import contextvars
import logging
import re
import time
import uuid

from .operations import record

from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

request_id_context: contextvars.ContextVar[str] = contextvars.ContextVar(
    "studentsbme_request_id",
    default="-",
)

_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)


class RequestContextMiddleware:
    """Attach a validated request ID and log metadata without query/body data."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming_headers = dict(scope.get("headers", []))
        raw_request_id = incoming_headers.get(b"x-request-id", b"").decode(
            "ascii", errors="ignore"
        )
        request_id = (
            raw_request_id
            if _REQUEST_ID_PATTERN.fullmatch(raw_request_id)
            else uuid.uuid4().hex
        )
        context_token = request_id_context.set(request_id)
        started_at = time.perf_counter()
        status_code = 500
        method = scope.get("method", "UNKNOWN")
        path = scope.get("path", "/")

        async def send_with_context(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("ascii")))
                existing = {key.lower() for key, _ in headers}
                headers.extend(
                    (key, value)
                    for key, value in _SECURITY_HEADERS
                    if key not in existing
                )
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_context)
        except Exception as exc:
            # Avoid exception text, request query strings, bodies, and credentials.
            logger.error(
                "web request failed request_id=%s method=%s path=%s error_type=%s",
                request_id,
                method,
                path,
                type(exc).__name__,
            )
            raise
        finally:
            duration_ms = (time.perf_counter() - started_at) * 1000
            record(status_code, duration_ms)
            logger.info(
                "web request completed request_id=%s method=%s path=%s "
                "status=%s duration_ms=%.2f",
                request_id,
                method,
                path,
                status_code,
                duration_ms,
            )
            request_id_context.reset(context_token)


__all__ = ["RequestContextMiddleware", "request_id_context"]
