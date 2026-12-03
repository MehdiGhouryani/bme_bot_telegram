import sys
from pathlib import Path

import pytest
import pytest_asyncio

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import ai_token_usage_repository, app_connection  # noqa: E402


@pytest_asyncio.fixture
async def temp_users_db(tmp_path, monkeypatch):
    path = tmp_path / "users.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(path))
    await app_connection.setup_users_database()
    return path


@pytest.mark.asyncio
async def test_daily_usage_is_aggregated_without_content_or_user_ids(temp_users_db):
    usage = {"prompt_tokens": 101, "completion_tokens": 32, "total_tokens": 133}
    for _ in range(2):
        assert await ai_token_usage_repository.record_daily_usage(
            feature="quiz", model="gemini/test", usage=usage, finish_reason="stop",
        )
    rows = await ai_token_usage_repository.get_usage_summary(days=1)
    assert len(rows) == 1
    row = rows[0]
    assert row["request_count"] == 2
    assert row["prompt_tokens"] == 202
    assert row["completion_tokens"] == 64
    assert row["total_tokens"] == 266
    assert row["usage_missing_count"] == 0
    assert row["truncated_count"] == 0
    assert "user_id" not in row and "prompt" not in row and "answer" not in row


@pytest.mark.asyncio
async def test_missing_usage_and_truncated_output_are_counted(temp_users_db):
    assert await ai_token_usage_repository.record_daily_usage(
        feature="jozve", model="gemini/test", usage=None, finish_reason="MAX_TOKENS",
    )
    row = (await ai_token_usage_repository.get_usage_summary(days=1))[0]
    assert row["request_count"] == 1
    assert row["usage_missing_count"] == 1
    assert row["truncated_count"] == 1
