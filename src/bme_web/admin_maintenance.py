"""Maintenance editing under the same owner and freshness policy as equipment."""
import asyncio
import sqlite3
from studentsbme.infrastructure import maintenance_uploads as uploads
from . import maintenance_uploads
from typing import Literal

from fastapi import HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from studentsbme.infrastructure.equipment_ledger import OperationIdConflictError
from studentsbme.infrastructure.maintenance import Maintenance


class Change(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    device: str = Field(min_length=1, max_length=128)
    operation_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["enable", "disable", "create", "rename", "remove", "add",
                    "edit", "delete", "clear", "up", "down", "media"]
    upload: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    key: str = Field(default="", max_length=64)
    text: str = Field(default="", max_length=4096)
    item: int = Field(default=0, ge=0, lt=2**63)
    expected: int = Field(ge=0, lt=2**63)


async def apply(repo, command, actor, config):
    c = command
    op = dict(operation_id="web-" + c.operation_id, admin_id=actor)
    if c.action == "media":
        if not config.maintenance_uploads or not c.upload:
            raise HTTPException(403, "رسانه فعال نیست")
        status, kind, handle = await asyncio.to_thread(
            uploads.lookup, config.users_db_path, actor, c.device, c.upload
        )
        if status != "ready" or not handle:
            raise HTTPException(409, "رسانه آماده نیست یا منقضی شده است")
        if c.item:
            return await repo.update_item_media(
                c.device, c.key, c.item, kind, handle, expected_revision=c.expected,
                caption=c.text, update_caption=True, **op,
            )
        return await repo.add_item(c.device, c.key, kind, c.text, handle,
                                   expected_revision=c.expected, **op)
    if c.action in ("enable", "disable"):
        return await repo.set_enabled(c.device, c.action == "enable", expected_version=c.expected, **op)
    if c.action == "create":
        return await repo.create_section(c.device, c.text, **op)
    if c.action == "rename":
        return await repo.rename_section(c.device, c.key, c.text, expected_version=c.expected, **op)
    if c.action == "remove":
        return await repo.delete_section(c.device, c.key, expected_version=c.expected, **op)
    if c.action == "add":
        return await repo.add_item(c.device, c.key, "text", c.text, None, expected_revision=c.expected, **op)
    if c.action == "clear":
        return await repo.clear_item(c.device, c.key, expected_revision=c.expected, **op)
    if c.action == "edit":
        return await repo.update_item_text(c.device, c.key, c.item, c.text,
                                           expected_revision=c.expected, **op)
    if c.action == "delete":
        return await repo.delete_single_item(c.device, c.key, c.item, expected_revision=c.expected, **op)
    return await repo.move(c.device, c.key, c.item, -1 if c.action == "up" else 1, c.expected, **op)


def register(router, authorize, connection, config):
    maintenance_uploads.register(router, authorize, config)

    @router.get("/admin/equipment/maintenance")
    async def overview(request: Request, response: Response, device: str = Query(max_length=128)):
        await authorize(request, device)
        response.headers["Cache-Control"] = "no-store"
        try:
            data = await Maintenance(connection, request.app.state.device_labels.__contains__).overview(device)
            return dict(data, uploads=config.maintenance_uploads)
        except (sqlite3.Error, ValueError, OSError):
            raise HTTPException(503, "دریافت تعمیرات ممکن نیست") from None

    @router.post("/admin/equipment/maintenance")
    async def change(command: Change, request: Request, response: Response):
        actor = await authorize(request, command.device)
        response.headers["Cache-Control"] = "no-store"
        if "\x00" in command.text:
            raise HTTPException(422, "متن نامعتبر است")
        repo = Maintenance(connection, request.app.state.device_labels.__contains__)
        try:
            applied = await apply(repo, command, actor, config)
            if not applied:
                async with connection() as db:
                    async with db.execute(
                        "SELECT 1 FROM equipment_admin_operation_ledger WHERE operation_id=? AND admin_id=?",
                        ("web-" + command.operation_id, actor),
                    ) as cursor:
                        if not await cursor.fetchone():
                            raise HTTPException(409, "داده تغییر کرده است. دوباره بارگذاری کنید")
            return {"applied": bool(applied), "audit": "pending"}
        except OperationIdConflictError:
            raise HTTPException(409, "شناسه عملیات تکراری است") from None
        except ValueError:
            raise HTTPException(422, "نام بخش، متن یا انتخاب مورد معتبر نیست") from None
        except (sqlite3.Error, OSError):
            raise HTTPException(503, "ثبت تعمیرات تأیید نشد") from None
