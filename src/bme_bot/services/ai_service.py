# src/bme_bot/services/ai_service.py
# فراخوانی ترتیبی مدل‌های AI با fallback مستقل از provider اصلی.

from __future__ import annotations

import asyncio
import logging

import litellm

from .. import config
from ..utils import messages
from ..utils.circuit_breaker import call_with_breaker, get_breaker

logger = logging.getLogger(__name__)

PRIMARY_MODEL = config.AI_PRIMARY_MODEL
FALLBACK_MODELS = config.AI_FALLBACK_MODELS

MAX_CONVERSATION_MESSAGES = 8
MAX_CONVERSATION_MESSAGE_CHARS = 6000

NO_API_KEY_MESSAGE = messages.AI_UNAVAILABLE

_PROVIDER_KEYS = {
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}


class AIResponseEmpty(Exception):
    def __init__(self, blocked: bool = False):
        super().__init__("empty AI response")
        self.blocked = blocked


class AIServiceUnavailable(Exception):
    def __init__(self, message: str = NO_API_KEY_MESSAGE):
        super().__init__(message)


def _provider_for_model(model: str) -> str:
    return model.partition("/")[0].strip().lower()


def _model_is_configured(model: str) -> bool:
    """Known providers require their own key; unknown providers use LiteLLM env config."""
    provider = _provider_for_model(model)
    key_name = _PROVIDER_KEYS.get(provider)
    if key_name is None:
        return True
    return bool(getattr(config, key_name, None))


def _configured_models() -> list[str]:
    """Return deduplicated, configured models in primary-then-fallback order."""
    models = []
    seen = set()
    for model in [PRIMARY_MODEL, *FALLBACK_MODELS]:
        model = model.strip()
        if not model or model in seen:
            continue
        seen.add(model)
        if _model_is_configured(model):
            models.append(model)
        else:
            logger.debug(
                "AI model [%s] skipped: provider API key is not configured",
                model,
            )
    return models


def is_configured() -> bool:
    """Whether at least one model in the configured chain can be attempted."""
    return bool(_configured_models())


def _normalize_conversation_history(history) -> list[dict[str, str]]:
    """Keep only bounded user/assistant turns; never accept extra system/tool roles."""
    if not isinstance(history, (list, tuple)):
        return []

    normalized: list[dict[str, str]] = []
    for item in history[-MAX_CONVERSATION_MESSAGES:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        content = content.strip()
        if not content:
            continue
        normalized.append({
            "role": role,
            "content": content[:MAX_CONVERSATION_MESSAGE_CHARS],
        })
    return normalized


async def ask(
    user_question: str,
    system_prompt: str,
    *,
    conversation_history: list[dict[str, str]] | None = None,
) -> tuple[str, str]:
    """Return (response text, successful model); try configured providers in order."""
    models = _configured_models()
    if not models:
        raise AIServiceUnavailable()

    request_messages = [
        {"role": "system", "content": system_prompt},
        *_normalize_conversation_history(conversation_history),
        {"role": "user", "content": user_question},
    ]
    last_error: Exception | None = None

    async def _run_chain() -> tuple[str, str]:
        nonlocal last_error
        for model in models:
            breaker = get_breaker(
                f"ai:{model}",
                failure_threshold=3,
                cooldown_seconds=60.0,
            )

            async def _call_model():
                return await litellm.acompletion(
                    model=model,
                    messages=request_messages,
                    timeout=config.AI_REQUEST_TIMEOUT_SECONDS,
                )

            try:
                # A failed provider yields to the next provider instead of
                # restarting the whole fallback chain.
                response = await call_with_breaker(breaker, _call_model)
            except Exception as exc:
                last_error = exc
                logger.warning("AI model [%s] failed; trying next provider: %s", model, exc)
                continue

            choice = response.choices[0]
            response_text = choice.message.content
            if not response_text:
                blocked = getattr(choice, "finish_reason", None) == "content_filter"
                raise AIResponseEmpty(blocked=blocked)

            successful_model = getattr(response, "model", None) or model
            logger.info(
                "AI ok via model=%s (%d chars)",
                successful_model,
                len(response_text),
            )
            return response_text, successful_model

        if last_error is not None:
            raise last_error
        raise AIServiceUnavailable()

    try:
        async with asyncio.timeout(config.AI_CHAIN_TIMEOUT_SECONDS):
            return await _run_chain()
    except TimeoutError as exc:
        logger.warning(
            "AI provider chain exceeded total timeout of %ss",
            config.AI_CHAIN_TIMEOUT_SECONDS,
        )
        raise AIServiceUnavailable(
            f"مهلت زمانی {config.AI_CHAIN_TIMEOUT_SECONDS} ثانیه‌ای زنجیره AI تمام شد."
        ) from exc


async def test_all_models() -> list[tuple[str, bool | None, str]]:
    """Check all models independently; None means the provider key is absent."""
    results = []
    seen = set()
    for model in [PRIMARY_MODEL, *FALLBACK_MODELS]:
        model = model.strip()
        if not model or model in seen:
            continue
        seen.add(model)

        if not _model_is_configured(model):
            results.append((model, None, "کلید API این provider تنظیم نشده است"))
            continue

        try:
            await litellm.acompletion(
                model=model,
                messages=[{"role": "user", "content": "سلام"}],
                max_tokens=5,
                timeout=config.AI_HEALTH_CHECK_TIMEOUT_SECONDS,
            )
            results.append((model, True, "OK"))
        except Exception as exc:
            results.append((model, False, str(exc)[:150]))
    return results
