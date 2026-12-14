# src/studentsbme/application/ai_assistant.py
#
# Shared AI request orchestration. Provider, quota persistence and usage
# telemetry are injected; this module knows nothing about Telegram, HTTP,
# provider SDKs, or database connection configuration.

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger(__name__)


class AIResponseEmpty(Exception):
    def __init__(self, blocked: bool = False):
        super().__init__("empty AI response")
        self.blocked = blocked


class AIResponseIncomplete(Exception):
    """Provider stopped at its output-token limit; partial content is unsafe."""

    def __init__(self, finish_reason: str | None = None):
        super().__init__("AI response reached the output-token limit")
        self.finish_reason = finish_reason


class AIServiceUnavailable(Exception):
    """No configured provider could return a usable response."""


class AIQuotaExceeded(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class AIAnswer:
    text: str
    model: str


class AIProvider(Protocol):
    async def ask(
        self,
        user_question: str,
        system_prompt: str,
        *,
        usage_label: str = "general",
    ) -> tuple[str, str]: ...


class AIUsageReservations(Protocol):
    async def reserve_ai_usage(self, user_id: int) -> tuple[bool, str, str | None]: ...

    async def complete_ai_reservation(self, reservation_id: str) -> bool: ...

    async def release_ai_reservation(self, reservation_id: str) -> bool: ...


class FeatureUsageLogger(Protocol):
    async def log_usage(self, user_id: int, feature: str, detail: str | None = None) -> None: ...


class AIRequest:
    """One quota reservation and one provider attempt.

    Use as an async context manager. Exiting before provider work releases the
    reservation; cancellation after provider start commits it conservatively.
    """

    def __init__(
        self,
        *,
        user_id: int,
        provider: AIProvider,
        reservations: AIUsageReservations,
        feature_usage: FeatureUsageLogger,
        reservation_id: str | None,
        usage_label: str,
        record_feature_usage: bool,
    ):
        self.user_id = user_id
        self._provider = provider
        self._reservations = reservations
        self._feature_usage = feature_usage
        self._reservation_id = reservation_id
        self._usage_label = usage_label
        self._record_feature_usage = record_feature_usage
        self._provider_started = False
        self._settled = reservation_id is None
        self._entered = False

    @property
    def provider_started(self) -> bool:
        return self._provider_started

    async def __aenter__(self) -> AIRequest:
        if self._entered:
            raise RuntimeError("AI request context cannot be entered more than once")
        self._entered = True
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> bool:
        if self._reservation_id and not self._settled:
            cancelled_after_provider_start = (
                exc_type is not None
                and issubclass(exc_type, asyncio.CancelledError)
                and self._provider_started
            )
            action = (
                self._reservations.complete_ai_reservation
                if cancelled_after_provider_start
                else self._reservations.release_ai_reservation
            )
            try:
                await self._settle(action)
            except Exception as cleanup_error:
                logger.warning(
                    "AI request reservation cleanup failed provider_started=%s "
                    "error_type=%s",
                    self._provider_started,
                    type(cleanup_error).__name__,
                )
        self._entered = False
        return False

    async def _settle(self, action) -> None:
        if not self._reservation_id or self._settled:
            return
        await action(self._reservation_id)
        self._settled = True

    async def ask(self, user_question: str, system_prompt: str) -> AIAnswer:
        if not self._entered:
            raise RuntimeError("AI request must be used inside an async context manager")
        if self._provider_started:
            raise RuntimeError("an AI request can execute only once")

        self._provider_started = True
        try:
            response_text, model_used = await self._provider.ask(
                user_question,
                system_prompt,
                usage_label=self._usage_label,
            )
        except AIResponseEmpty:
            await self._settle(self._reservations.release_ai_reservation)
            raise
        except AIResponseIncomplete:
            await self._settle(self._reservations.complete_ai_reservation)
            raise
        except AIServiceUnavailable:
            await self._settle(self._reservations.release_ai_reservation)
            raise
        except Exception:
            await self._settle(self._reservations.release_ai_reservation)
            raise

        await self._settle(self._reservations.complete_ai_reservation)
        if self._record_feature_usage:
            await self._feature_usage.log_usage(
                self.user_id,
                "ai",
                detail=model_used,
            )
        return AIAnswer(text=response_text, model=model_used)


class AskAIUseCase:
    """Create quota-aware AI requests for bot and web adapters."""

    def __init__(
        self,
        provider: AIProvider,
        reservations: AIUsageReservations,
        feature_usage: FeatureUsageLogger,
    ):
        self._provider = provider
        self._reservations = reservations
        self._feature_usage = feature_usage

    async def reserve(
        self,
        user_id: int,
        *,
        is_admin: bool = False,
        usage_label: str = "ask",
        record_feature_usage: bool = True,
    ) -> AIRequest:
        reservation_id = None
        if not is_admin:
            can_ask, limit_message, reservation_id = (
                await self._reservations.reserve_ai_usage(user_id)
            )
            if not can_ask:
                raise AIQuotaExceeded(limit_message)

        return AIRequest(
            user_id=user_id,
            provider=self._provider,
            reservations=self._reservations,
            feature_usage=self._feature_usage,
            reservation_id=reservation_id,
            usage_label=usage_label,
            record_feature_usage=record_feature_usage,
        )


__all__ = [
    "AIAnswer",
    "AIQuotaExceeded",
    "AIRequest",
    "AIResponseEmpty",
    "AIResponseIncomplete",
    "AIServiceUnavailable",
    "AskAIUseCase",
]
