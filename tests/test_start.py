"""Regression coverage for /start resetting abandoned one-shot input flows."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.db import users_repository  # noqa: E402
from bme_bot.handlers import start  # noqa: E402


@pytest.mark.asyncio
async def test_start_clears_abandoned_one_shot_state_and_shows_main_menu(monkeypatch):
    save_user = AsyncMock()
    monkeypatch.setattr(users_repository, "save_user", save_user)

    pending_keys = {
        "awaiting_request": True,
        "awaiting_ai_question": True,
        "ai_question_text": "draft question",
        "awaiting_ocr_image": True,
        "awaiting_stt_voice": True,
        "awaiting_quiz_count": True,
        "awaiting_quiz_text": True,
        "quiz_question_count": 5,
        "awaiting_jozve_audio": True,
    }
    user_data = {**pending_keys, "unrelated_preference": "keep"}
    message = SimpleNamespace(reply_text=AsyncMock())
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=42, username="tester"),
        effective_chat=SimpleNamespace(id=42),
        effective_message=message,
    )

    await start.start(update, SimpleNamespace(user_data=user_data))

    save_user.assert_awaited_once_with(42, "tester", 42)
    assert user_data == {"unrelated_preference": "keep"}
    message.reply_text.assert_awaited_once()
    assert "خوش آمدید" in message.reply_text.await_args.args[0]
    assert message.reply_text.await_args.kwargs["reply_markup"] is not None
