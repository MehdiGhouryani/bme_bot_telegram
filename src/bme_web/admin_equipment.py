"""Owner-authorized equipment text editing with a durable audit outbox."""

import asyncio
import sqlite3
from contextlib import asynccontextmanager

import aiosqlite
from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from studentsbme.catalog.equipment_tree import get_allowed_actions, load_equipment_tree
from studentsbme.infrastructure import equipment_ledger, equipment_text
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

    @router.post("/admin/equipment/text")
    async def update(command: Edit, request: Request, response: Response):
        origin(request)
        actor, owner = await identity(request)
        if not owner or not await asyncio.to_thread(
            fresh, config.users_db_path.resolve(), request.cookies.get(cookie), actor
        ):
            raise HTTPException(403, "نشست تازه مدیر اصلی لازم است")
        if len(command.text.encode("utf-8")) > 32768 or "\x00" in command.text:
            raise HTTPException(422, "متن معتبر نیست")
        try:
            detail = await request.app.state.equipment_catalog.get_equipment(command.device)
        except DuplicateEquipmentRowsError:
            raise HTTPException(409, "اطلاعات تکراری است. به بررسی نیاز دارد") from None
        except sqlite3.Error:
            raise HTTPException(503, "اطلاعات تجهیزات آماده نیست") from None
        if detail is None:
            raise HTTPException(404, "تجهیز پیدا نشد")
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
