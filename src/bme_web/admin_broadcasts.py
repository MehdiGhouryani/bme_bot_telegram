"""Owner-only preview and queue controls. No network delivery in HTTP requests."""
import asyncio
import base64
import hashlib
import sqlite3
from typing import Literal

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from studentsbme.infrastructure import broadcasts
from studentsbme.infrastructure.equipment_media import normalize_equipment_photo, equipment_photo_filename


class Command(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    action: Literal["preview", "confirm", "pause", "resume", "cancel"]
    job: str = Field(pattern=r"^[a-f0-9]{32}$")
    caption: str = Field(default="", max_length=1024)
    photo: str | None = Field(default=None, max_length=2_800_000)
    revision: int = Field(default=0, ge=0, le=2**31)
    count: int = Field(default=0, ge=0, le=2**31)


def normalize(raw):
    if not raw:
        return None, None
    data = normalize_equipment_photo(base64.b64decode(raw, validate=True))
    if len(data) > 2 * 1024**2:
        raise ValueError("image too large")
    mime = "image/png" if equipment_photo_filename(data).endswith(".png") else "image/jpeg"
    return data, f"data:{mime};base64," + base64.b64encode(data).decode()


def register(router, config, identity, origin, cookie):
    path = config.users_db_path
    decoder = asyncio.Semaphore(1)

    @router.get("/admin/broadcasts")
    async def jobs(request: Request, response: Response):
        actor, owner = await identity(request)
        if not owner:
            raise HTTPException(403, "فقط مدیر اصلی مجاز است")
        response.headers["Cache-Control"] = "no-store"
        if not config.broadcast_enabled:
            return {"enabled": False, "jobs": []}
        try:
            return {"enabled": True, "jobs": await asyncio.to_thread(broadcasts.status, path, actor)}
        except sqlite3.Error:
            raise HTTPException(503, "صف آماده نیست") from None

    @router.post("/admin/broadcasts")
    async def control(request: Request, response: Response):
        origin(request)
        actor, owner = await identity(request)
        if not owner or not config.broadcast_enabled:
            raise HTTPException(403, "ارسال همگانی مجاز نیست")
        response.headers["Cache-Control"] = "no-store"
        digest = hashlib.sha256(request.cookies[cookie].encode()).hexdigest()
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 2_820_000:
                raise HTTPException(413, "حجم درخواست زیاد است")
            raw.extend(part)
        try:
            c = Command.model_validate_json(raw)
            if c.action == "preview":
                if (not c.caption.strip() and not c.photo) or "\x00" in c.caption or len(c.caption.encode("utf-16-le")) > 2048:
                    raise ValueError("invalid caption")
                async with decoder:
                    photo, image = await asyncio.to_thread(normalize, c.photo)
                total = await asyncio.to_thread(broadcasts.preview, path, actor, digest, c.job, c.caption, photo)
                return {"total": total, "image": image, "caption": c.caption, "job": c.job}
            await asyncio.to_thread(broadcasts.change, path, actor, digest, c.job, c.action, c.revision, c.count)
            return {"ok": True}
        except broadcasts.Forbidden:
            raise HTTPException(403, "نشست تازه مدیر اصلی لازم است") from None
        except broadcasts.Conflict:
            raise HTTPException(409, "وضعیت صف یا مخاطبان تغییر کرده یا فهرست خالی است. دوباره بررسی کنید") from None
        except (ValidationError, ValueError, OverflowError):
            raise HTTPException(422, "متن یا تصویر نامعتبر است") from None
        except sqlite3.Error:
            raise HTTPException(503, "نتیجه ثبت تأیید نشد") from None
