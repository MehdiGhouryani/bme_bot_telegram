"""Acquire a Telegram file ID through a private message to the initiating owner."""
import asyncio
from pathlib import Path

from studentsbme.infrastructure import maintenance_uploads as uploads
from .. import config


async def tick(context):
    owner = int(config.MAIN_ADMIN_CHAT_ID)
    path = Path(config.USERS_DB_PATH)
    job = await asyncio.to_thread(uploads.take, path, owner)
    if not job:
        return
    key, kind, payload = job
    try:
        if kind == "photo":
            message = await context.bot.send_photo(chat_id=owner, photo=payload)
            file_id = message.photo[-1].file_id
        else:
            message = await context.bot.send_video(chat_id=owner, video=payload, filename="maintenance.mp4")
            file_id = message.video.file_id
    except Exception:
        file_id = None
    await asyncio.to_thread(uploads.finish, path, key, file_id)
