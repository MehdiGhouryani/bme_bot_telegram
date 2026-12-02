import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import ai_conversation_repository as conversations  # noqa: E402


@pytest.fixture
def conversation_db(tmp_path, monkeypatch):
    db_path = tmp_path / "ai_context.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """CREATE TABLE ai_conversation_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX idx_ai_conversation_context "
            "ON ai_conversation_messages(user_id, chat_id, created_at DESC, id DESC)"
        )
        conn.execute(
            "CREATE INDEX idx_ai_conversation_expiry "
            "ON ai_conversation_messages(created_at)"
        )
    monkeypatch.setattr(config, "AI_CONTEXT_DB_PATH", str(db_path))
    return db_path


@pytest.mark.asyncio
async def test_setup_database_creates_isolated_context_schema(tmp_path, monkeypatch):
    db_path = tmp_path / "ai_context.db"
    monkeypatch.setattr(config, "AI_CONTEXT_DB_PATH", str(db_path))

    await conversations.setup_database()
    await conversations.setup_database()  # startup/restart must be idempotent

    with sqlite3.connect(db_path) as conn:
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        indexes = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }

    assert "ai_conversation_messages" in tables
    assert "idx_ai_conversation_context" in indexes
    assert "idx_ai_conversation_expiry" in indexes


@pytest.mark.asyncio
@pytest.mark.parametrize("conflicting_setting", ["USERS_DB_PATH", "EQUIPMENT_DB_PATH"])
async def test_context_database_must_not_alias_core_databases(
    tmp_path, monkeypatch, conflicting_setting,
):
    core_path = tmp_path / "core.db"
    monkeypatch.setattr(config, conflicting_setting, str(core_path))
    monkeypatch.setattr(config, "AI_CONTEXT_DB_PATH", str(core_path))

    with pytest.raises(ValueError, match="must be separate"):
        await conversations.setup_database()

    assert not core_path.exists()


@pytest.mark.asyncio
async def test_save_and_read_exchange_in_chronological_order(conversation_db):
    await conversations.save_exchange(11, -100, "سؤال اول", "پاسخ اول", now=1000)
    await conversations.save_exchange(11, -100, "سؤال دوم", "پاسخ دوم", now=1001)

    history = await conversations.get_recent_messages(11, -100, now=1002)

    assert history == [
        {"role": "user", "content": "سؤال اول"},
        {"role": "assistant", "content": "پاسخ اول"},
        {"role": "user", "content": "سؤال دوم"},
        {"role": "assistant", "content": "پاسخ دوم"},
    ]


@pytest.mark.asyncio
async def test_history_is_isolated_by_both_user_and_chat(conversation_db):
    await conversations.save_exchange(11, -100, "گفتگوی الف", "پاسخ الف", now=1000)
    await conversations.save_exchange(22, -100, "گفتگوی ب", "پاسخ ب", now=1000)
    await conversations.save_exchange(11, 123, "گفتگوی خصوصی", "پاسخ خصوصی", now=1000)

    assert (await conversations.get_recent_messages(11, -100, now=1001))[0]["content"] == "گفتگوی الف"
    assert (await conversations.get_recent_messages(22, -100, now=1001))[0]["content"] == "گفتگوی ب"
    assert (await conversations.get_recent_messages(11, 123, now=1001))[0]["content"] == "گفتگوی خصوصی"


@pytest.mark.asyncio
async def test_history_keeps_only_the_newest_eight_messages(conversation_db):
    for index in range(6):
        await conversations.save_exchange(
            11, 123, f"سؤال {index}", f"پاسخ {index}", now=1000 + index,
        )

    history = await conversations.get_recent_messages(11, 123, now=1010)

    assert len(history) == conversations.MAX_CONVERSATION_MESSAGES
    assert history[0] == {"role": "user", "content": "سؤال 2"}
    assert history[-1] == {"role": "assistant", "content": "پاسخ 5"}


@pytest.mark.asyncio
async def test_expired_history_is_not_returned(conversation_db):
    await conversations.save_exchange(11, 123, "قدیمی", "پاسخ قدیمی", now=1000)

    history = await conversations.get_recent_messages(
        11, 123, now=1000 + conversations.CONVERSATION_TTL_SECONDS + 1,
    )

    assert history == []

    # Reading history is intentionally a read-only path. Global hourly cleanup
    # removes expired rows without making every /ask request take a write lock.
    with sqlite3.connect(conversation_db) as conn:
        remaining = conn.execute(
            "SELECT COUNT(*) FROM ai_conversation_messages"
        ).fetchone()[0]
    assert remaining == 2


@pytest.mark.asyncio
async def test_reset_deletes_only_the_current_users_current_chat(conversation_db):
    await conversations.save_exchange(11, -100, "گفتگوی گروه", "پاسخ گروه", now=1000)
    await conversations.save_exchange(11, 123, "گفتگوی خصوصی", "پاسخ خصوصی", now=1000)

    deleted = await conversations.clear_conversation(11, -100)

    assert deleted == 2
    assert await conversations.get_recent_messages(11, -100, now=1001) == []
    assert (await conversations.get_recent_messages(11, 123, now=1001))[0]["content"] == "گفتگوی خصوصی"


@pytest.mark.asyncio
async def test_global_cleanup_removes_expired_rows(conversation_db):
    await conversations.save_exchange(11, -100, "قدیمی", "قدیمی", now=1000)
    await conversations.save_exchange(22, -200, "جدید", "جدید", now=1000 + conversations.CONVERSATION_TTL_SECONDS)

    deleted = await conversations.cleanup_expired_conversations(
        now=1000 + conversations.CONVERSATION_TTL_SECONDS + 1,
    )

    assert deleted == 2


@pytest.mark.asyncio
async def test_oversized_messages_are_bounded_before_storage(conversation_db):
    long_text = "الف" * (conversations.MAX_STORED_MESSAGE_CHARS + 200)
    await conversations.save_exchange(11, 123, long_text, "پاسخ", now=1000)

    history = await conversations.get_recent_messages(11, 123, now=1001)

    assert len(history[0]["content"]) <= conversations.MAX_STORED_MESSAGE_CHARS
    assert "ذخیره نشده است" in history[0]["content"]
