"""LiteLLM provider adapter for the standalone StudentsBME web API."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Iterable

import litellm
from studentsbme.registry import runtime

from studentsbme.application.ai_assistant import (
    AIResponseEmpty,
    AIResponseIncomplete,
    AIServiceUnavailable,
)

logger = logging.getLogger(__name__)

_PROVIDER_KEY_NAMES = {
    "gemini": "gemini_api_key",
    "groq": "groq_api_key",
    "openrouter": "openrouter_api_key",
}


def _is_truncated(finish_reason: Any) -> bool:
    if finish_reason is None:
        return False
    value = str(finish_reason).strip().casefold().replace("-", "_").replace(" ", "_")
    return value in {
        "length",
        "max_tokens",
        "max_output_tokens",
        "max_tokens_reached",
        "max_output_tokens_reached",
        "max_tokens_exceeded",
        "max_output_tokens_exceeded",
    }


class LiteLLMWebProvider:
    """Sequential provider fallback with bounded time and content-free telemetry."""

    def __init__(
        self,
        *,
        primary_model: str,
        fallback_models: Iterable[str],
        api_keys: dict[str, str | None],
        request_timeout_seconds: int,
        chain_timeout_seconds: int,
        max_output_tokens: int,
        registry_path=None,
        token_usage_logger: Any | None = None,
    ):
        self._registry_path = registry_path
        self._models = list(dict.fromkeys(
            model.strip()
            for model in (primary_model, *fallback_models)
            if isinstance(model, str) and model.strip()
        ))
        self._api_keys = {
            name: value.strip()
            for name, value in api_keys.items()
            if isinstance(value, str) and value.strip()
        }
        self._request_timeout_seconds = request_timeout_seconds
        self._chain_timeout_seconds = chain_timeout_seconds
        self._max_output_tokens = max_output_tokens
        self._token_usage_logger = token_usage_logger

    def _configured_models(self) -> list[str]:
        configured = []
        for model in self._models:
            provider = model.partition("/")[0].strip().casefold()
            key_name = _PROVIDER_KEY_NAMES.get(provider)
            if key_name is not None and key_name not in self._api_keys:
                continue
            configured.append(model)
        return configured

    def is_configured(self) -> bool:
        return bool(self._configured_models())

    async def ask(self, user_question: str, system_prompt: str, *,
                  usage_label: str = "general") -> tuple[str, str]:
        return await runtime.ask(
            self._registry_path, usage_label, system_prompt, user_question,
            self._max_output_tokens, self._request_timeout_seconds, self._chain_timeout_seconds,
            getattr(self._token_usage_logger, "record_daily_token_usage", None),
            lambda: self._legacy_ask(user_question, system_prompt, usage_label=usage_label),
        )

    async def _legacy_ask(
        self,
        user_question: str,
        system_prompt: str,
        *,
        usage_label: str = "general",
    ) -> tuple[str, str]:
        models = self._configured_models()
        if not models:
            raise AIServiceUnavailable("No web AI provider is configured")

        last_error: Exception | None = None

        async def run_chain() -> tuple[str, str]:
            nonlocal last_error
            for model in models:
                provider = model.partition("/")[0].strip().casefold()
                key_name = _PROVIDER_KEY_NAMES.get(provider)
                kwargs: dict[str, Any] = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_question},
                    ],
                    "max_tokens": self._max_output_tokens,
                    "timeout": self._request_timeout_seconds,
                }
                if key_name and key_name in self._api_keys:
                    kwargs["api_key"] = self._api_keys[key_name]

                try:
                    response = await litellm.acompletion(**kwargs)
                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "web AI provider failed model=%s error_type=%s",
                        model,
                        type(exc).__name__,
                    )
                    continue

                choices = getattr(response, "choices", None) or []
                if not choices:
                    raise AIResponseEmpty()
                choice = choices[0]
                message = getattr(choice, "message", None)
                response_text = getattr(message, "content", None)
                successful_model = getattr(response, "model", None) or model
                usage = getattr(response, "usage", None)
                finish_reason = getattr(choice, "finish_reason", None)

                if self._token_usage_logger is not None:
                    await self._token_usage_logger.record_daily_token_usage(
                        feature=usage_label,
                        model=successful_model,
                        usage=usage,
                        finish_reason=finish_reason,
                    )

                if _is_truncated(finish_reason):
                    raise AIResponseIncomplete(str(finish_reason))
                if not isinstance(response_text, str) or not response_text.strip():
                    raise AIResponseEmpty(
                        blocked=str(finish_reason).casefold() == "content_filter"
                    )
                logger.info(
                    "web AI response feature=%s model=%s input_chars=%d "
                    "output_chars=%d finish_reason=%s",
                    usage_label,
                    successful_model,
                    len(system_prompt) + len(user_question),
                    len(response_text),
                    finish_reason,
                )
                return response_text.strip(), successful_model

            if last_error is not None:
                raise AIServiceUnavailable("All configured AI providers failed") from last_error
            raise AIServiceUnavailable("No web AI provider is available")

        try:
            async with asyncio.timeout(self._chain_timeout_seconds):
                return await run_chain()
        except TimeoutError as exc:
            logger.warning(
                "web AI chain timed out timeout_seconds=%s",
                self._chain_timeout_seconds,
            )
            raise AIServiceUnavailable("AI service timed out") from exc


__all__ = ["LiteLLMWebProvider"]
