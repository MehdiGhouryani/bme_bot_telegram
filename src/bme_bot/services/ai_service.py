# src/bme_bot/services/ai_service.py
# فراخوانی ترتیبی مدل‌های AI با fallback مستقل از provider اصلی.

from __future__ import annotations

import asyncio
import logging

import litellm
from studentsbme.registry import runtime

from .. import config
from ..db import ai_token_usage_repository
from ..utils import messages
from ..utils.circuit_breaker import call_with_breaker, get_breaker
from studentsbme.application.ai_assistant import (
    AIResponseEmpty,
    AIResponseIncomplete,
    AIServiceUnavailable as SharedAIServiceUnavailable,
)

logger = logging.getLogger(__name__)

PRIMARY_MODEL = config.AI_PRIMARY_MODEL
FALLBACK_MODELS = config.AI_FALLBACK_MODELS

NO_API_KEY_MESSAGE = messages.AI_UNAVAILABLE

_PROVIDER_KEYS = {
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}


class AIServiceUnavailable(SharedAIServiceUnavailable):
    """Provider adapter exception; retains the bot's established default text."""

    def __init__(self, message: str = NO_API_KEY_MESSAGE):
        super().__init__(message)


def _is_output_truncated(finish_reason) -> bool:
    """Recognize normalized OpenAI and Gemini output-limit finish reasons."""
    if finish_reason is None:
        return False
    value = str(finish_reason).strip().casefold().replace("-", "_").replace(" ", "_")
    return value in {
        "length", "max_tokens", "max_output_tokens", "max_tokens_reached",
        "max_output_tokens_reached", "max_tokens_exceeded", "max_output_tokens_exceeded",
    }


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


def _resolve_output_token_limit(max_tokens: int | None) -> int:
    """Resolve a per-task output ceiling and enforce one global upper bound."""
    requested = config.AI_DEFAULT_MAX_OUTPUT_TOKENS if max_tokens is None else max_tokens
    try:
        requested = int(requested)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_tokens must be an integer") from exc
    if requested < 1:
        raise ValueError("max_tokens must be positive")
    return min(requested, config.AI_MAX_OUTPUT_TOKENS_CAP)


def _usage_count(usage, field: str) -> int | None:
    """Read provider-reported token usage without estimating or logging content."""
    if usage is None:
        return None
    value = usage.get(field) if isinstance(usage, dict) else getattr(usage, field, None)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def ready(label: str) -> bool:
    return await runtime.ready(config.USERS_DB_PATH, label, is_configured())


async def ask(user_question: str, system_prompt: str, *, max_tokens: int | None = None,
              usage_label: str = "general") -> tuple[str, str]:
    try:
        return await runtime.ask(
            config.USERS_DB_PATH, usage_label, system_prompt, user_question,
            _resolve_output_token_limit(max_tokens), config.AI_REQUEST_TIMEOUT_SECONDS,
            config.AI_CHAIN_TIMEOUT_SECONDS, ai_token_usage_repository.record_daily_usage,
            lambda: _legacy_ask(user_question, system_prompt, max_tokens=max_tokens, usage_label=usage_label),
        )
    except AIServiceUnavailable:
        raise
    except SharedAIServiceUnavailable:
        raise AIServiceUnavailable() from None


async def _legacy_ask(
    user_question: str,
    system_prompt: str,
    *,
    max_tokens: int | None = None,
    usage_label: str = "general",
) -> tuple[str, str]:
    """Return (response text, successful model); try configured providers in order."""
    models = _configured_models()
    if not models:
        raise AIServiceUnavailable()

    output_token_limit = _resolve_output_token_limit(max_tokens)
    request_messages = [
        {"role": "system", "content": system_prompt},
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
                    max_tokens=output_token_limit,
                    timeout=config.AI_REQUEST_TIMEOUT_SECONDS,
                )

            try:
                # A failed provider yields to the next provider instead of
                # restarting the whole fallback chain.
                response = await call_with_breaker(breaker, _call_model)
            except Exception as exc:
                last_error = exc
                logger.warning("AI model [%s] failed; error_type=%s", model, type(exc).__name__)
                continue

            choice = response.choices[0]
            response_text = choice.message.content
            successful_model = getattr(response, "model", None) or model
            usage = getattr(response, "usage", None)
            prompt_tokens = _usage_count(usage, "prompt_tokens")
            completion_tokens = _usage_count(usage, "completion_tokens")
            total_tokens = _usage_count(usage, "total_tokens")
            finish_reason = getattr(choice, "finish_reason", None)
            logger.info(
                "AI response feature=%s model=%s input_chars=%d output_chars=%d "
                "prompt_tokens=%s completion_tokens=%s total_tokens=%s "
                "max_output_tokens=%d finish_reason=%s",
                usage_label,
                successful_model,
                len(system_prompt) + len(user_question),
                len(response_text) if isinstance(response_text, str) else 0,
                prompt_tokens,
                completion_tokens,
                total_tokens,
                output_token_limit,
                finish_reason,
            )

            # Persist only content-free daily totals. Storage errors are isolated in the repository.
            await ai_token_usage_repository.record_daily_usage(
                feature=usage_label, model=successful_model, usage=usage,
                finish_reason=finish_reason,
            )
            # Never deliver provider-truncated output as if it were complete.
            if _is_output_truncated(finish_reason):
                raise AIResponseIncomplete(str(finish_reason))

            # Empty/filter responses can still consume prompt tokens, so log
            # their provider-reported usage before handling the empty result.
            if not response_text:
                blocked = finish_reason == "content_filter"
                raise AIResponseEmpty(blocked=blocked)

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
