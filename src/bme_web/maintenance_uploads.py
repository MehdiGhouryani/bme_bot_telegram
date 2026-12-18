"""Bounded owner-only media staging, without Telegram credentials or URLs."""
import asyncio
import json
import sqlite3
import subprocess

from fastapi import HTTPException, Query, Request, Response
from studentsbme.infrastructure import maintenance_uploads as uploads
from studentsbme.infrastructure.equipment_media import normalize_equipment_photo, equipment_photo_filename

LIMIT = 8 * 1024 * 1024


def validate(data, mime):
    if mime in ("image/jpeg", "image/png"):
        photo = normalize_equipment_photo(data)
        if equipment_photo_filename(photo).endswith(".png") != (mime == "image/png"):
            raise ValueError
        return "photo", photo
    if mime != "video/mp4" or data[4:8] != b"ftyp":
        raise ValueError
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "pipe", "-f", "mov",
         "-show_entries", "stream=codec_type,codec_name,width,height:format=duration",
         "-of", "json", "pipe:0"],
        input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10,
        env={"PATH": "/usr/bin:/bin"}, check=True,
    )
    info = json.loads(result.stdout)
    streams = info["streams"]
    video = [s for s in streams if s["codec_type"] == "video"]
    if (len(video) != 1 or video[0]["codec_name"] != "h264"
            or not 0 < video[0]["width"] * video[0]["height"] <= 3840 * 2160
            or not 0 < float(info["format"]["duration"]) <= 600
            or any(s["codec_name"] not in ("h264", "aac") for s in streams)):
        raise ValueError
    return "video", data


def register(router, authorize, config):
    decoder = asyncio.Semaphore(1)
    path = "/admin/equipment/maintenance/media"

    @router.post(path)
    async def stage(request: Request, response: Response, device: str = Query(max_length=128),
                    key: str = Query(pattern="^[a-f0-9]{32}$")):
        actor = await authorize(request, device)
        if not config.maintenance_uploads:
            raise HTTPException(403, "بارگذاری رسانه فعال نیست")
        response.headers["Cache-Control"] = "no-store"
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > LIMIT:
                raise HTTPException(413, "حداکثر حجم ۸ مگابایت است")
            data.extend(part)
        try:
            async with decoder:
                kind, media = await asyncio.to_thread(validate, bytes(data), request.headers.get("content-type"))
            if actor != await authorize(request, device):
                raise HTTPException(403, "نشست تغییر کرده است")
            state = await asyncio.to_thread(uploads.stage, config.users_db_path, actor, device, key, kind, media)
            return {"status": state}
        except uploads.Conflict:
            raise HTTPException(409, "صف پر یا شناسه تکراری است") from None
        except (ValueError, KeyError, TypeError, OverflowError, subprocess.SubprocessError):
            raise HTTPException(422, "فرمت، ابعاد یا مدت رسانه معتبر نیست") from None
        except (OSError, sqlite3.Error):
            raise HTTPException(503, "بارگذاری ممکن نیست") from None

    @router.get(path)
    async def progress(request: Request, response: Response, device: str = Query(max_length=128),
                       key: str = Query(pattern="^[a-f0-9]{32}$")):
        actor = await authorize(request, device)
        response.headers["Cache-Control"] = "no-store"
        try:
            state, kind, _ = await asyncio.to_thread(uploads.lookup, config.users_db_path, actor, device, key)
            return {"status": state, "kind": kind}
        except sqlite3.Error:
            raise HTTPException(503, "وضعیت در دسترس نیست") from None
