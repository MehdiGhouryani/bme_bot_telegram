"""Helpers for clearing short-lived, one-message user input flows.

ConversationHandler state is intentionally not stored here: those flows own
their own confirmation/cancel semantics. This registry covers only the
one-shot user_data flags and drafts consumed by app.button_click handlers.
"""
from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any


PENDING_USER_STATE_KEYS = (
    "awaiting_request",
    "awaiting_ai_question",
    "ai_question_text",
    "awaiting_ocr_image",
    "awaiting_stt_voice",
    "awaiting_quiz_count",
    "awaiting_quiz_text",
    "quiz_question_count",
    "awaiting_jozve_audio",
)


def clear_pending_user_state(user_data: MutableMapping[str, Any]) -> bool:
    """Clear one-shot user input state and return whether any state was pending."""
    had_pending_state = any(user_data.get(key) for key in PENDING_USER_STATE_KEYS)
    for key in PENDING_USER_STATE_KEYS:
        user_data.pop(key, None)
    return had_pending_state
