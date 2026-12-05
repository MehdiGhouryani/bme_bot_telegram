"""Run a bounded, fixed-prompt Provider connectivity probe without user quotas."""

from __future__ import annotations

import asyncio
import io
import time
import wave

import litellm

from ..db import (
    ai_model_repository,
    ai_provider_repository,
    ai_provider_test_repository,
)
from . import ai_runtime_router, ai_secret_store


TEST_COOLDOWN_SECONDS = 60
TEST_TIMEOUT_SECONDS = 10
TEST_MAX_OUTPUT_TOKENS = 8

# Never substitute user content here. This probe is intentionally tiny and
# independent from chat handlers, user histories, and usage/quota accounting.
_TEST_MESSAGES = (
    {"role": "system", "content": "You are a connection test. Reply with OK only."},
    {"role": "user", "content": "Reply OK."},
)


def _classify_provider_error(exc: Exception) -> str:
    """Classify by exception metadata/type only; never persist exception text."""
    status_code = getattr(exc, "status_code", None)
    if status_code in (401, 403):
        return "auth_error"
    if status_code == 404:
        return "model_not_found"
    if status_code == 429:
        return "rate_limited"

    name = type(exc).__name__.casefold()
    if "auth" in name or "permission" in name:
        return "auth_error"
    if "notfound" in name or "not_found" in name:
        return "model_not_found"
    if "ratelimit" in name or "rate_limit" in name:
        return "rate_limited"
    if "timeout" in name or isinstance(exc, TimeoutError):
        return "timeout"
    if (
        "connection" in name
        or isinstance(exc, OSError)
    ):
        return "network_error"
    return "provider_error"


def _make_connection_test_wav() -> bytes:
    """Create a short, valid, silent WAV fixture for audio-only Model checks."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 8000)
    return buffer.getvalue()


async def run_model_connection_test(model_id: str, *, initiated_by: int) -> dict:
    """Test one configured model with explicit caller intent and no quota debit.

    Provider/Model may remain disabled while being tested so a new connection
    can be verified before it is added to a live Route.
    """
    if isinstance(initiated_by, bool) or not isinstance(initiated_by, int):
        raise ValueError("initiated_by must be an integer")

    model = await ai_model_repository.get_model(model_id)
    if model is None:
        return {"status": "not_found"}
    provider = await ai_provider_repository.get_provider(model["provider_id"])
    if provider is None:
        return {"status": "not_found"}

    reservation = await ai_provider_test_repository.claim_test_run(
        provider_id=provider["id"],
        model_id=model["id"],
        provider_name=provider["display_name"],
        model_name=model["display_name"],
        initiated_by=initiated_by,
        cooldown_seconds=TEST_COOLDOWN_SECONDS,
    )
    if not reservation["claimed"]:
        return {
            "status": "cooldown",
            "retry_after_seconds": reservation["retry_after_seconds"],
        }

    run_id = reservation["run_id"]
    started = time.monotonic()

    async def _finish(*, success: bool, error_category: str | None = None) -> dict:
        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        await ai_provider_test_repository.finish_test_run(
            run_id,
            success=success,
            latency_ms=latency_ms,
            error_category=error_category,
        )
        return {
            "status": "success" if success else "failed",
            "latency_ms": latency_ms,
            "error_category": error_category,
        }

    try:
        if not provider.get("secret_fingerprint"):
            return await _finish(success=False, error_category="secret_unavailable")

        supports_chat = bool(model.get("supports_chat"))
        supports_audio = bool(model.get("supports_audio_input"))
        if not supports_chat and not supports_audio:
            return await _finish(success=False, error_category="invalid_response")
        if supports_audio and not ai_runtime_router.supports_audio_transcription_adapter(
            provider["protocol"], provider["provider_kind"],
        ):
            return await _finish(success=False, error_category="provider_error")

        candidate = ai_runtime_router.RuntimeModelRef(
            provider_id=provider["id"],
            model_id=model["id"],
            provider_kind=provider["provider_kind"],
            protocol=provider["protocol"],
            external_model_id=model["external_model_id"],
            api_base=provider.get("api_base"),
            max_output_tokens=model.get("max_output_tokens"),
            priority=0,
            credential_configured=True,
        )
        litellm_model = candidate.litellm_model

        if candidate.protocol == "openai_compatible" and not candidate.api_base:
            return await _finish(success=False, error_category="provider_error")
        if candidate.api_base:
            await ai_runtime_router.validate_public_https_base(candidate.api_base)

        credential = await ai_secret_store.load_provider_credential(provider["id"])
        if not isinstance(credential, str) or not credential:
            return await _finish(success=False, error_category="secret_unavailable")

        if supports_audio:
            call_kwargs = {
                "model": litellm_model,
                "file": ("connection-test.wav", _make_connection_test_wav(), "audio/wav"),
                "language": "fa",
                "response_format": "json",
                "api_key": credential,
                "timeout": TEST_TIMEOUT_SECONDS,
                "max_retries": 0,
            }
            if candidate.api_base:
                call_kwargs["api_base"] = candidate.api_base

            response = await asyncio.wait_for(
                litellm.atranscription(**call_kwargs),
                timeout=TEST_TIMEOUT_SECONDS,
            )
            transcript = getattr(response, "text", None)
            if isinstance(response, dict):
                transcript = response.get("text", transcript)
            # A silent fixture may yield an empty transcript; the response
            # shape, not generated words, proves the Audio endpoint is live.
            if not isinstance(transcript, str):
                return await _finish(success=False, error_category="invalid_response")
        else:
            call_kwargs = {
                "model": litellm_model,
                "messages": [dict(message) for message in _TEST_MESSAGES],
                "api_key": credential,
                "max_tokens": TEST_MAX_OUTPUT_TOKENS,
                "timeout": TEST_TIMEOUT_SECONDS,
                "max_retries": 0,
            }
            if candidate.api_base:
                call_kwargs["api_base"] = candidate.api_base

            response = await asyncio.wait_for(
                litellm.acompletion(**call_kwargs),
                timeout=TEST_TIMEOUT_SECONDS,
            )
            choices = getattr(response, "choices", None)
            content = None
            if choices:
                content = getattr(getattr(choices[0], "message", None), "content", None)
            if not isinstance(content, str) or not content.strip():
                return await _finish(success=False, error_category="invalid_response")
        return await _finish(success=True)
    except asyncio.CancelledError:
        # Keep the audit trail consistent if the task is stopped during shutdown.
        try:
            await asyncio.shield(_finish(success=False, error_category="timeout"))
        except Exception:
            pass
        raise
    except ai_secret_store.SecretStoreError:
        return await _finish(success=False, error_category="secret_unavailable")
    except ai_runtime_router.APIBaseRejected:
        return await _finish(success=False, error_category="network_error")
    except Exception as exc:
        return await _finish(
            success=False,
            error_category=_classify_provider_error(exc),
        )
