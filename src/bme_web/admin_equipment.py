"""Owner-authorized equipment text and photo editing with a durable audit outbox."""

import asyncio
import base64
import hashlib
import sqlite3
from contextlib import asynccontextmanager

import aiosqlite
from . import admin_maintenance
from fastapi import HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from studentsbme.catalog.equipment_tree import get_allowed_actions, load_equipment_tree
from studentsbme.infrastructure import equipment_ledger, equipment_text, equipment_photo
from studentsbme.infrastructure.equipment_media import (
    MAX_EQUIPMENT_PHOTO_BYTES, normalize_equipment_photo, equipment_photo_filename,
)
from studentsbme.infrastructure.sqlite_equipment_repository import DuplicateEquipmentRowsError


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device: str = Field(min_length=1, max_length=128)
    field: str = Field(min_length=1, max_length=80)
    text: str = Field(max_length=16000)
    expected: str | None = Field(max_length=16000)
    operation_id: str = Field(pattern=r"^[a-f0-9]{32}$")


def register(router, config, identity, origin, fresh, cookie):
    @asynccontextmanager
    async def connection():
        path = config.equipment_db_path.resolve()
        if path == config.users_db_path.resolve() or (
            path.exists() and config.users_db_path.exists() and path.samefile(config.users_db_path)
        ):
            raise ValueError("databases must be separate")
        db = await aiosqlite.connect(path.as_uri() + "?mode=rw", uri=True, timeout=10)
        try:
            yield db
        finally:
            await db.close()

    async def authorize(request, device):
        if request.method == "POST":
            origin(request)
        actor, owner = await identity(request)
        if not owner or not await asyncio.to_thread(
            fresh, config.users_db_path.resolve(), request.cookies.get(cookie), actor
        ):
            raise HTTPException(403, "نشست تازه مدیر اصلی لازم است")
        try:
            detail = await request.app.state.equipment_catalog.get_equipment(device)
        except DuplicateEquipmentRowsError:
            raise HTTPException(409, "اطلاعات تکراری است. به بررسی نیاز دارد") from None
        except sqlite3.Error:
            raise HTTPException(503, "اطلاعات تجهیزات آماده نیست") from None
        if detail is None:
            raise HTTPException(404, "تجهیز پیدا نشد")
        return actor

    admin_maintenance.register(router, authorize, connection, config)

    @router.post("/admin/equipment/text")
    async def update(command: Edit, request: Request, response: Response):
        actor = await authorize(request, command.device)
        if len(command.text.encode("utf-8")) > 32768 or "\x00" in command.text:
            raise HTTPException(422, "متن معتبر نیست")
        actions = get_allowed_actions(load_equipment_tree(config.data_dir / "equipment_menu.json"))
        if command.field not in actions:
            raise HTTPException(422, "فیلد معتبر نیست")
        try:
            applied = await equipment_text.update_action_text(
                command.device,
                command.field,
                command.text,
                connection_factory=connection,
                allowed_actions=actions,
                operation_id=command.operation_id,
                admin_id=actor,
                expected_text=command.expected,
                check_expected_text=True,
            )
        except (
            equipment_text.ConcurrentEquipmentEditError,
            equipment_text.DuplicateEquipmentRowsError,
            equipment_ledger.OperationIdConflictError,
        ):
            raise HTTPException(409, "داده تغییر کرده است. دوباره بارگذاری کنید") from None
        except (sqlite3.Error, ValueError, OSError):
            raise HTTPException(503, "ویرایش ثبت نشد") from None
        response.headers["Cache-Control"] = "no-store"
        return {"applied": applied, "audit": "pending"}

    def image_data(data, mime):
        if not data:
            return None
        return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")

    @router.get("/admin/equipment/photo")
    async def current_photo(request: Request, response: Response, device: str = Query(max_length=128)):
        await authorize(request, device)
        response.headers["Cache-Control"] = "no-store"
        try:
            revision, data, mime = await equipment_photo.snapshot(device, connection)
        except (LookupError, equipment_text.DuplicateEquipmentRowsError):
            raise HTTPException(409, "اطلاعات تجهیز تغییر کرده است") from None
        except (sqlite3.Error, ValueError, OSError):
            raise HTTPException(503, "دریافت تصویر ممکن نشد") from None
        return {"revision": revision or "none", "image": image_data(data, mime)}

    processing = asyncio.Semaphore(2)

    @router.post("/admin/equipment/photo")
    async def edit_photo(
        request: Request,
        response: Response,
        device: str = Query(min_length=1, max_length=128),
        expected: str = Query(pattern=r"^(none|[a-f0-9]{64})$"),
        operation_id: str | None = Query(None, pattern=r"^[a-f0-9]{32}$"),
        preview_hash: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    ):
        actor = await authorize(request, device)
        response.headers["Cache-Control"] = "no-store"
        if (operation_id is None) != (preview_hash is None):
            raise HTTPException(422, "شناسه عملیات و نسخه پیش‌نمایش لازم است")
        mime = request.headers.get("content-type")
        if mime not in ("image/jpeg", "image/png"):
            raise HTTPException(415, "فقط JPEG و PNG مجاز است")
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > MAX_EQUIPMENT_PHOTO_BYTES:
                raise HTTPException(413, "حداکثر حجم تصویر ۱۰ مگابایت است")
            raw.extend(part)
        try:
            async with processing:
                data = await asyncio.to_thread(normalize_equipment_photo, raw)
        except (ValueError, OverflowError):
            raise HTTPException(422, "تصویر نامعتبر یا بیش از حد بزرگ است") from None
        actual = "image/png" if equipment_photo_filename(data).endswith(".png") else "image/jpeg"
        if mime != actual:
            raise HTTPException(415, "نوع فایل با محتوای آن سازگار نیست")
        digest = hashlib.sha256(data).hexdigest()
        if operation_id is None:
            return {"image": image_data(data, mime), "revision": digest}
        if digest != preview_hash:
            raise HTTPException(409, "تصویر با پیش‌نمایش یکسان نیست")
        if actor != await authorize(request, device):
            raise HTTPException(403, "نشست تغییر کرده است")
        try:
            applied = await equipment_photo.update_definition_photo(
                device, data, connection_factory=connection, admin_id=actor,
                expected_photo_sha256=None if expected == "none" else expected,
                check_expected_photo=True, operation_id=operation_id,
            )
        except (equipment_text.ConcurrentEquipmentEditError, equipment_text.DuplicateEquipmentRowsError,
                equipment_ledger.OperationIdConflictError):
            raise HTTPException(409, "تصویر تغییر کرده است. دوباره بارگذاری کنید") from None
        except (sqlite3.Error, ValueError, OSError):
            raise HTTPException(503, "ثبت تصویر تأیید نشد") from None
        return {"applied": applied, "audit": "pending", "revision": digest}
