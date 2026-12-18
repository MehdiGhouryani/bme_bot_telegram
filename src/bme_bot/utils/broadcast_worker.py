"""Bounded delivery batches with explicit handling of unknown Telegram outcomes."""
import asyncio
import logging
import math
from pathlib import Path

from telegram.error import BadRequest, Forbidden, RetryAfter
from studentsbme.infrastructure import broadcasts
from .. import config

logger = logging.getLogger(__name__)


async def deliver(bot, path, owner):
    record = await asyncio.to_thread(broadcasts.claim, path, owner)
    if record is None:
        return False
    key, user, caption, photo = record
    delay = 0
    try:
        if photo:
            await bot.send_photo(chat_id=user, photo=photo, caption=caption or None)
        else:
            await bot.send_message(chat_id=user, text=caption)
        result = "sent"
    except RetryAfter as exc:
        seconds = exc.retry_after
        delay = math.ceil(seconds.total_seconds() if hasattr(seconds, "total_seconds") else seconds)
        result = "limited"
    except (Forbidden, BadRequest):
        result = "failed"
    except Exception:
        result = "unknown"
    await asyncio.to_thread(broadcasts.finish, path, key, user, result, delay)
    return result != "limited"


async def tick(context):
    try:
        path = Path(config.USERS_DB_PATH)
        owner = int(config.MAIN_ADMIN_CHAT_ID)
        for _ in range(10):
            if not await deliver(context.bot, path, owner):
                break
            await asyncio.sleep(.1)
    except Exception as exc:
        logger.error("broadcast worker stopped batch type=%s", type(exc).__name__)
