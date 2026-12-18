"""Read-only routes for the general administration panel."""

import asyncio
import sqlite3

from fastapi import HTTPException, Query, Request, Response
from studentsbme.infrastructure import admin_overview
from .operations import snapshot


def register(router, path, identity):
    async def execute(request, response, func, *args):
        await identity(request)
        response.headers["Cache-Control"] = "no-store"
        try:
            return await asyncio.to_thread(func, path, *args)
        except sqlite3.Error:
            raise HTTPException(
                503, "اطلاعات مدیریت آماده نیست", headers={"Cache-Control": "no-store"}
            ) from None

    @router.get("/admin/operations")
    async def operations(request: Request, response: Response):
        _, owner = await identity(request)
        if not owner:
            raise HTTPException(403, "فقط مدیر اصلی مجاز است")
        response.headers["Cache-Control"] = "no-store"
        return await asyncio.to_thread(snapshot, request.app.state.settings)

    @router.get("/admin/overview")
    async def overview(request: Request, response: Response, days: int = Query(7, ge=1, le=90)):
        return await execute(request, response, admin_overview.overview, days)

    @router.get("/admin/diagnostics")
    async def diagnostics(request: Request, response: Response, days: int = Query(7, ge=1, le=90)):
        _, owner = await identity(request)
        if not owner:
            raise HTTPException(403, "فقط مدیر اصلی مجاز است")
        return await execute(request, response, admin_overview.diagnostics, days)

    @router.get("/admin/users")
    async def users(
        request: Request,
        response: Response,
        q: str = Query("", max_length=64),
        page: int = Query(0, ge=0, le=10000),
    ):
        return await execute(request, response, admin_overview.users, q, page)

    @router.get("/admin/users/{user_id}/usage")
    async def usage(user_id: int, request: Request, response: Response):
        if not 0 < user_id < 2**63:
            raise HTTPException(422, "شناسه معتبر نیست")
        result = await execute(request, response, admin_overview.user_usage, user_id)
        if result is None:
            raise HTTPException(404, "کاربر پیدا نشد", headers={"Cache-Control": "no-store"})
        return result
