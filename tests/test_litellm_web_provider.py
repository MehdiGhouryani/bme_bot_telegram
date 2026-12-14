"""Tests for the isolated LiteLLM web provider adapter."""

from types import SimpleNamespace

import pytest

from studentsbme.application.ai_assistant import (
    AIResponseEmpty,
    AIResponseIncomplete,
)
from studentsbme.infrastructure.litellm_web_provider import LiteLLMWebProvider


class TokenUsageRecorder:
    def __init__(self):
        self.records = []

    async def record_daily_token_usage(self, **kwargs):
        self.records.append(kwargs)


def make_response(text, *, model="gemini/test-model", finish_reason="stop"):
    choice = SimpleNamespace(
        message=SimpleNamespace(content=text),
        finish_reason=finish_reason,
    )
    usage = SimpleNamespace(prompt_tokens=12, completion_tokens=8, total_tokens=20)
    return SimpleNamespace(choices=[choice], model=model, usage=usage)


def test_provider_is_disabled_when_all_known_provider_keys_are_missing():
    provider = LiteLLMWebProvider(
        primary_model="gemini/gemini-3.6-flash",
        fallback_models=["groq/openai/gpt-oss-120b"],
        api_keys={},
        request_timeout_seconds=10,
        chain_timeout_seconds=20,
        max_output_tokens=500,
    )

    assert provider.is_configured() is False


@pytest.mark.asyncio
async def test_provider_uses_configured_key_and_records_content_free_usage(monkeypatch):
    import litellm

    recorder = TokenUsageRecorder()
    calls = []

    async def fake_completion(**kwargs):
        calls.append(kwargs)
        return make_response("A clear educational answer.")

    monkeypatch.setattr(litellm, "acompletion", fake_completion)
    provider = LiteLLMWebProvider(
        primary_model="gemini/gemini-3.6-flash",
        fallback_models=[],
        api_keys={"gemini_api_key": "test-secret"},
        request_timeout_seconds=10,
        chain_timeout_seconds=20,
        max_output_tokens=500,
        token_usage_logger=recorder,
    )

    answer, model = await provider.ask(
        "What is an ECG?",
        "You are an educational assistant.",
        usage_label="web_assistant",
    )

    assert answer == "A clear educational answer."
    assert model == "gemini/test-model"
    assert calls[0]["api_key"] == "test-secret"
    assert calls[0]["max_tokens"] == 500
    assert recorder.records[0]["feature"] == "web_assistant"
    assert recorder.records[0]["model"] == "gemini/test-model"
    assert "test-secret" not in repr(recorder.records)


@pytest.mark.asyncio
async def test_provider_falls_back_to_next_configured_model(monkeypatch):
    import litellm

    calls = []

    async def fake_completion(**kwargs):
        calls.append(kwargs["model"])
        if len(calls) == 1:
            raise RuntimeError("provider unavailable")
        return make_response("Fallback answer.", model="groq/test-model")

    monkeypatch.setattr(litellm, "acompletion", fake_completion)
    provider = LiteLLMWebProvider(
        primary_model="gemini/gemini-3.6-flash",
        fallback_models=["groq/openai/gpt-oss-120b"],
        api_keys={
            "gemini_api_key": "gemini-test-key",
            "groq_api_key": "groq-test-key",
        },
        request_timeout_seconds=10,
        chain_timeout_seconds=20,
        max_output_tokens=500,
    )

    answer, model = await provider.ask("Question", "System prompt")

    assert answer == "Fallback answer."
    assert model == "groq/test-model"
    assert calls == [
        "gemini/gemini-3.6-flash",
        "groq/openai/gpt-oss-120b",
    ]


@pytest.mark.asyncio
async def test_provider_rejects_truncated_or_empty_responses(monkeypatch):
    import litellm

    provider = LiteLLMWebProvider(
        primary_model="gemini/gemini-3.6-flash",
        fallback_models=[],
        api_keys={"gemini_api_key": "test-key"},
        request_timeout_seconds=10,
        chain_timeout_seconds=20,
        max_output_tokens=500,
    )

    async def truncated(**kwargs):
        return make_response("Partial answer", finish_reason="MAX_TOKENS")

    monkeypatch.setattr(litellm, "acompletion", truncated)
    with pytest.raises(AIResponseIncomplete):
        await provider.ask("Question", "System prompt")

    async def empty(**kwargs):
        return make_response("", finish_reason="content_filter")

    monkeypatch.setattr(litellm, "acompletion", empty)
    with pytest.raises(AIResponseEmpty) as error:
        await provider.ask("Question", "System prompt")
    assert error.value.blocked is True
