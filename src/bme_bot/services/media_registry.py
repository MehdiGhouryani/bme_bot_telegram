"""Bridge shared routes to existing bot results and error handling."""

import sqlite3

from studentsbme.application.ai_assistant import AIServiceUnavailable
from studentsbme.registry import media, runtime, vault
from .. import config
from ..db import ai_token_usage_repository


async def ready(route, legacy):
    return await runtime.ready(config.USERS_DB_PATH, route, legacy)


async def run(route, data, error, unavailable, filename=""):
    def send(target):
        cap = config.AI_MAX_OUTPUT_TOKENS_CAP
        if route == "vision":
            return media.vision(target, data, cap, config.OCR_REQUEST_TIMEOUT_SECONDS)
        return media.audio(target, data, filename, cap, config.STT_CHAIN_TIMEOUT_SECONDS)

    try:
        result = await runtime.dispatch(config.USERS_DB_PATH, route, send)
    except (sqlite3.Error, vault.SecretStoreError, AIServiceUnavailable, OSError):
        raise unavailable("مسیر پردازش در دسترس نیست.") from None
    if result is None:
        return None
    reply, model = result
    if reply.usage:
        await ai_token_usage_repository.record_daily_usage(
            feature="ocr" if route == "vision" else "stt",
            model=model,
            usage=reply.usage,
            finish_reason="stop" if reply.status == "ok" else reply.status,
        )
    if reply.status == "empty":
        return "", None
    if reply.status != "ok":
        raise error("پاسخ کامل از سرویس دریافت نشد.")
    return reply.text, model


def error_label(exc):
    from http import HTTPStatus

    code = getattr(getattr(exc, "response", None), "status_code", None)
    if not code:
        prefix = str(exc).split(" ", 1)[0]
        code = int(prefix) if prefix.isascii() and len(prefix) == 3 and prefix.isdecimal() else 0
    if isinstance(code, int) and 400 <= code < 600:
        try:
            return f"{code} {HTTPStatus(code).phrase}"
        except ValueError:
            return str(code)
    return type(exc).__name__
