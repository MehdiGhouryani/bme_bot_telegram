# src/bme_bot/db/ai_conversation_repository.py
#
# حافظه کوتاه‌مدت و ایزوله‌شده برای /ask:
# - کلید گفتگو ترکیب user_id و chat_id است؛ حافظه گروهی بین کاربران مشترک نیست.
# - پیام‌ها حداکثر ۲۴ ساعت می‌مانند و فقط ۸ پیام آخر نگه داشته می‌شود.
# - این مخزن فقط برای تداوم گفتگوست؛ در صورت خرابی‌اش، پاسخ AI باید مستقل ادامه پیدا کند.

from __future__ import annotations

import time

from .. import config
from ._connection_factory import make_connection_getter

# Kept in a separate, intentionally non-backed-up database. Losing this
# short-lived context must never affect core user accounts or quota ledgers.
get_connection = make_connection_getter(lambda: config.AI_CONTEXT_DB_PATH, wal=True)

CONVERSATION_TTL_SECONDS = 24 * 60 * 60
MAX_CONVERSATION_MESSAGES = 8
MAX_STORED_MESSAGE_CHARS = 6000
_TRUNCATION_MARKER = "\n[ادامه پیام برای حفظ حجم محدود حافظه ذخیره نشده است.]"

async def setup_database() -> None:
    """Create the isolated ephemeral context store and its lookup indexes."""
    async with get_connection() as conn:
        await conn.execute('''CREATE TABLE IF NOT EXISTS ai_conversation_messages
                          (id INTEGER PRIMARY KEY AUTOINCREMENT,
                           user_id INTEGER NOT NULL,
                           chat_id INTEGER NOT NULL,
                           role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                           content TEXT NOT NULL,
                           created_at INTEGER NOT NULL)''')
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_conversation_context "
            "ON ai_conversation_messages(user_id, chat_id, created_at DESC, id DESC)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_conversation_expiry "
            "ON ai_conversation_messages(created_at)"
        )
        await conn.commit()



def _bounded_content(content: str) -> str:
    if not isinstance(content, str):
        raise TypeError("conversation content must be text")
    content = content.strip()
    if len(content) <= MAX_STORED_MESSAGE_CHARS:
        return content
    return content[: MAX_STORED_MESSAGE_CHARS - len(_TRUNCATION_MARKER)] + _TRUNCATION_MARKER


async def get_recent_messages(
    user_id: int,
    chat_id: int,
    *,
    limit: int = MAX_CONVERSATION_MESSAGES,
    now: int | None = None,
) -> list[dict[str, str]]:
    """Return recent, non-expired messages in chronological order."""
    try:
        requested_limit = int(limit)
    except (TypeError, ValueError):
        requested_limit = MAX_CONVERSATION_MESSAGES
    requested_limit = min(MAX_CONVERSATION_MESSAGES, max(0, requested_limit))
    if requested_limit == 0:
        return []

    current_time = int(time.time()) if now is None else int(now)
    cutoff = current_time - CONVERSATION_TTL_SECONDS

    async with get_connection() as conn:
        await conn.execute(
            "DELETE FROM ai_conversation_messages "
            "WHERE user_id = ? AND chat_id = ? AND created_at < ?",
            (int(user_id), int(chat_id), cutoff),
        )
        cursor = await conn.execute(
            """
            SELECT role, content
            FROM ai_conversation_messages
            WHERE user_id = ? AND chat_id = ? AND created_at >= ?
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (int(user_id), int(chat_id), cutoff, requested_limit),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        await conn.commit()

    return [{"role": role, "content": content} for role, content in reversed(rows)]


async def save_exchange(
    user_id: int,
    chat_id: int,
    question: str,
    answer: str,
    *,
    now: int | None = None,
) -> int:
    """Append one successful exchange and prune everything beyond the newest 8 messages."""
    bounded_question = _bounded_content(question)
    bounded_answer = _bounded_content(answer)
    if not bounded_question or not bounded_answer:
        return 0

    current_time = int(time.time()) if now is None else int(now)
    cutoff = current_time - CONVERSATION_TTL_SECONDS

    async with get_connection() as conn:
        await conn.execute(
            "DELETE FROM ai_conversation_messages "
            "WHERE user_id = ? AND chat_id = ? AND created_at < ?",
            (int(user_id), int(chat_id), cutoff),
        )
        await conn.execute(
            """
            INSERT INTO ai_conversation_messages
                (user_id, chat_id, role, content, created_at)
            VALUES (?, ?, 'user', ?, ?)
            """,
            (int(user_id), int(chat_id), bounded_question, current_time),
        )
        await conn.execute(
            """
            INSERT INTO ai_conversation_messages
                (user_id, chat_id, role, content, created_at)
            VALUES (?, ?, 'assistant', ?, ?)
            """,
            (int(user_id), int(chat_id), bounded_answer, current_time),
        )
        await conn.execute(
            """
            DELETE FROM ai_conversation_messages
            WHERE user_id = ? AND chat_id = ?
              AND id NOT IN (
                  SELECT id
                  FROM ai_conversation_messages
                  WHERE user_id = ? AND chat_id = ?
                  ORDER BY created_at DESC, id DESC
                  LIMIT ?
              )
            """,
            (
                int(user_id), int(chat_id),
                int(user_id), int(chat_id),
                MAX_CONVERSATION_MESSAGES,
            ),
        )
        await conn.commit()
    return 2


async def clear_conversation(user_id: int, chat_id: int) -> int:
    """Delete the caller's context for one chat; return the number of rows removed."""
    async with get_connection() as conn:
        cursor = await conn.execute(
            "DELETE FROM ai_conversation_messages WHERE user_id = ? AND chat_id = ?",
            (int(user_id), int(chat_id)),
        )
        deleted = max(0, cursor.rowcount)
        await cursor.close()
        await conn.commit()
    return deleted


async def cleanup_expired_conversations(*, now: int | None = None) -> int:
    """Globally purge expired context rows; intended for the hourly JobQueue task."""
    current_time = int(time.time()) if now is None else int(now)
    cutoff = current_time - CONVERSATION_TTL_SECONDS
    async with get_connection() as conn:
        cursor = await conn.execute(
            "DELETE FROM ai_conversation_messages WHERE created_at < ?",
            (cutoff,),
        )
        deleted = max(0, cursor.rowcount)
        await cursor.close()
        await conn.commit()
    return deleted
