# src/bme_bot/services/ai_service.py
# Registry-aware AI calls with per-request Secrets and the original Legacy chain.

from __future__ import annotations

import asyncio
import logging

import litellm

from .. import config
from ..db import ai_token_usage_repository
from ..utils import messages
from ..utils.circuit_breaker import call_with_breaker, get_breaker
from . import ai_runtime_router, ai_secret_store


logger = logging.getLogger(__name__)

PRIMARY_MODEL = config.AI_PRIMARY_MODEL
FALLBACK_MODELS = config.AI_FALLBACK_MODELS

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


class AIResponseIncomplete(Exception):
    """Provider stopped at its output-token limit; partial content is unsafe to use."""

    def __init__(self, finish_reason: str | None = None):
        super().__init__("AI response reached the output-token limit")
        self.finish_reason = finish_reason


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
    """Known Legacy providers require their own key; other models use LiteLLM config."""
    provider = _provider_for_model(model)
    key_name = _PROVIDER_KEYS.get(provider)
    if key_name is None:
        return True
    return bool(getattr(config, key_name, None))


def _configured_models() -> list[str]:
    """Return deduplicated Legacy models in primary-then-fallback order."""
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
                "Legacy AI model [%s] skipped: provider API key is not configured",
                model,
            )
    return models


def is_configured() -> bool:
    """Whether at least one Legacy Environment model can be attempted."""
    return bool(_configured_models())


async def is_route_configured(route_key: str = "general") -> bool:
    """Check Registry candidates and the Legacy fallback permitted by this Route."""
    snapshot = await ai_runtime_router.load_route_snapshot(route_key)
    if snapshot.has_registry_models:
        return True
    return bool(snapshot.include_legacy_fallback and _configured_models())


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


async def _finish_response(
    response,
    *,
    model_label: str,
    usage_label: str,
    system_prompt: str,
    user_question: str,
    output_token_limit: int,
) -> tuple[str, str]:
    """Apply the existing response, telemetry, empty and truncation contract."""
    choice = response.choices[0]
    response_text = choice.message.content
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
        model_label,
        len(system_prompt) + len(user_question),
        len(response_text) if isinstance(response_text, str) else 0,
        prompt_tokens,
        completion_tokens,
        total_tokens,
        output_token_limit,
        finish_reason,
    )

    # Only content-free provider usage and the canonical model label are stored.
    await ai_token_usage_repository.record_daily_usage(
        feature=usage_label,
        model=model_label,
        usage=usage,
        finish_reason=finish_reason,
    )

    if _is_output_truncated(finish_reason):
        raise AIResponseIncomplete(str(finish_reason))
    if not response_text:
        raise AIResponseEmpty(blocked=finish_reason == "content_filter")
    return response_text, model_label


async def _run_registry_models(
    snapshot: ai_runtime_router.RuntimeRouteSnapshot,
    *,
    request_messages: list[dict],
    usage_label: str,
    system_prompt: str,
    user_question: str,
    output_token_limit: int,
) -> tuple[str, str] | None:
    """Try this request's Registry snapshot; raw credentials never enter a cache."""
    for candidate in snapshot.models:
        try:
            # Decrypt immediately before the exact provider call. The string is
            # local to this iteration and is never placed in the route snapshot.
            credential = await ai_secret_store.load_provider_credential(candidate.provider_id)
            if not isinstance(credential, str) or not credential:
                raise ai_secret_store.SecretStoreCredentialNotFound(
                    "provider credential is not available"
                )

            model_id = candidate.litellm_model
            per_call_timeout = min(
                config.AI_REQUEST_TIMEOUT_SECONDS,
                snapshot.timeout_seconds,
            )
            per_call_tokens = output_token_limit
            if candidate.max_output_tokens is not None:
                per_call_tokens = min(per_call_tokens, candidate.max_output_tokens)

            call_kwargs = {
                "model": model_id,
                "messages": request_messages,
                "api_key": credential,
                "max_tokens": per_call_tokens,
                "timeout": per_call_timeout,
            }
            if candidate.api_base:
                call_kwargs["api_base"] = candidate.api_base

            breaker = get_breaker(
                f"ai-registry:{candidate.provider_id}:{candidate.model_id}",
                failure_threshold=3,
                cooldown_seconds=60.0,
            )

            async def _call_model():
                return await litellm.acompletion(**call_kwargs)

            response = await call_with_breaker(breaker, _call_model)
        except Exception as exc:
            # Do not log exception text: LiteLLM/network errors may include
            # provider URLs or request details. The type is sufficient here.
            logger.warning(
                "AI Registry candidate failed provider_id=%s model_id=%s error_type=%s",
                candidate.provider_id,
                candidate.model_id,
                type(exc).__name__,
            )
            continue

        canonical_model = f"registry:{candidate.provider_id}:{candidate.model_id}"
        return await _finish_response(
            response,
            model_label=canonical_model,
            usage_label=usage_label,
            system_prompt=system_prompt,
            user_question=user_question,
            output_token_limit=per_call_tokens,
        )

    return None


async def _run_legacy_models(
    models: list[str],
    *,
    request_messages: list[dict],
    usage_label: str,
    system_prompt: str,
    user_question: str,
    output_token_limit: int,
    timeout_seconds: int,
) -> tuple[str, str]:
    """Preserve the existing Environment-based primary/fallback chain."""
    last_error: Exception | None = None
    per_call_timeout = min(config.AI_REQUEST_TIMEOUT_SECONDS, timeout_seconds)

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
                timeout=per_call_timeout,
            )

        try:
            response = await call_with_breaker(breaker, _call_model)
        except Exception as exc:
            last_error = exc
            logger.warning("Legacy AI model [%s] failed; trying next provider: %s", model, exc)
            continue

        successful_model = getattr(response, "model", None) or model
        return await _finish_response(
            response,
            model_label=successful_model,
            usage_label=usage_label,
            system_prompt=system_prompt,
            user_question=user_question,
            output_token_limit=output_token_limit,
        )

    if last_error is not None:
        raise last_error
    raise AIServiceUnavailable()


async def ask(
    user_question: str,
    system_prompt: str,
    *,
    max_tokens: int | None = None,
    usage_label: str = "general",
    route_key: str | None = None,
) -> tuple[str, str]:
    """Return (response text, successful model) using Registry then allowed Legacy fallback.

    usage_label remains the analytics dimension (ask/admin/quiz/jozve). route_key
    selects a separate route; both /ask and /ai intentionally use "general".
    """
    selected_route = route_key or ai_runtime_router.route_key_for_usage_label(usage_label)
    snapshot = await ai_runtime_router.load_route_snapshot(selected_route)
    legacy_models = (
        _configured_models()
        if snapshot.include_legacy_fallback
        else []
    )
    if not snapshot.has_registry_models and not legacy_models:
        raise AIServiceUnavailable()

    output_token_limit = _resolve_output_token_limit(max_tokens)
    request_messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_question},
    ]
    chain_timeout = min(config.AI_CHAIN_TIMEOUT_SECONDS, snapshot.timeout_seconds)

    async def _run_chain() -> tuple[str, str]:
        registry_result = await _run_registry_models(
            snapshot,
            request_messages=request_messages,
            usage_label=usage_label,
            system_prompt=system_prompt,
            user_question=user_question,
            output_token_limit=output_token_limit,
        )
        if registry_result is not None:
            return registry_result

        if legacy_models:
            return await _run_legacy_models(
                legacy_models,
                request_messages=request_messages,
                usage_label=usage_label,
                system_prompt=system_prompt,
                user_question=user_question,
                output_token_limit=output_token_limit,
                timeout_seconds=snapshot.timeout_seconds,
            )
        raise AIServiceUnavailable()

    try:
        async with asyncio.timeout(chain_timeout):
            return await _run_chain()
    except TimeoutError as exc:
        logger.warning(
            "AI provider chain exceeded route timeout of %ss route=%s",
            chain_timeout,
            snapshot.route_key,
        )
        raise AIServiceUnavailable(
            f"مهلت زمانی {chain_timeout} ثانیه‌ای زنجیره AI تمام شد."
        ) from exc


async def test_all_models() -> list[tuple[str, bool | None, str]]:
    """Check all Legacy models independently; None means the provider key is absent."""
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
