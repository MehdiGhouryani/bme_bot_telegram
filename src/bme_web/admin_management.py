"""Administration changes require an owner session and same origin."""

import asyncio
import hashlib
import sqlite3
from typing import Annotated, Literal

from fastapi import HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from studentsbme.infrastructure import admin_management
from studentsbme.application.welcome import valid


class Ban(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["ban"]
    user_id: int = Field(gt=0, lt=2**63)
    expected: bool
    banned: bool


class Limit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["limit"]
    feature: Literal["ai", "ocr", "stt", "quiz", "jozve"]
    daily: int = Field(ge=0, le=1000000)
    cooldown: int = Field(ge=0, le=86400)
    expected_daily: int = Field(ge=0, le=1000000)
    expected_cooldown: int = Field(ge=0, le=86400)


class Reset(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["reset"]
    user_id: int = Field(gt=0, lt=2**63)
    operation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    expected: dict[Literal["ai", "ocr", "stt", "quiz", "jozve"], int | None]


class Welcome(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["welcome"]
    enabled: bool
    expected: bool


class WelcomeText(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["welcome_text"]
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    text: str = Field(min_length=1, max_length=4096)


class AdminRole(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["admin_role"]
    user_id: int = Field(gt=0, lt=2**63)
    expected: bool
    enabled: bool


Command = Annotated[Ban | Limit | Reset | Welcome | WelcomeText | AdminRole, Field(discriminator="action")]


def register(router, path, identity, origin, cookie, static_admins):
    @router.get("/admin/limits")
    async def get_limits(request: Request, response: Response):
        await identity(request)
        response.headers["Cache-Control"] = "no-store"
        try:
            return await asyncio.to_thread(admin_management.limits, path)
        except sqlite3.Error:
            raise HTTPException(503, "محدودیت‌ها آماده نیستند") from None

    @router.get("/admin/administrators")
    async def get_administrators(request: Request, response: Response):
        _, owner = await identity(request)
        if not owner:
            raise HTTPException(403, "فقط مدیر اصلی مجاز است")
        response.headers["Cache-Control"] = "no-store"
        try:
            return await asyncio.to_thread(admin_management.administrators, path, static_admins)
        except sqlite3.Error:
            raise HTTPException(503, "فهرست ادمین‌ها آماده نیست") from None

    @router.get("/admin/settings/greeting")
    async def get_greeting(request: Request, response: Response):
        _, owner = await identity(request)
        if not owner:
            raise HTTPException(403, "فقط مدیر اصلی مجاز است")
        response.headers["Cache-Control"] = "no-store"
        try:
            return await asyncio.to_thread(admin_management.template, path)
        except sqlite3.Error:
            raise HTTPException(503, "تنظیمات آماده نیست") from None

    @router.get("/admin/settings/welcome")
    async def get_welcome(request: Request, response: Response):
        _, owner = await identity(request)
        if not owner:
            raise HTTPException(403, "فقط مدیر اصلی مجاز است")
        response.headers["Cache-Control"] = "no-store"
        try:
            return {"enabled": await asyncio.to_thread(admin_management.welcome, path)}
        except sqlite3.Error:
            raise HTTPException(503, "تنظیمات آماده نیست") from None

    @router.get("/admin/management/history")
    async def history(request: Request, response: Response, page: int = Query(0, ge=0, le=10000)):
        _, owner = await identity(request)
        if not owner:
            raise HTTPException(403, "فقط مدیر اصلی مجاز است")
        response.headers["Cache-Control"] = "no-store"
        try:
            return await asyncio.to_thread(admin_management.history, path, page)
        except sqlite3.Error:
            raise HTTPException(503, "تاریخچه آماده نیست") from None

    @router.post("/admin/management")
    async def update(command: Command, request: Request, response: Response):
        origin(request)
        actor, owner = await identity(request)
        if not owner:
            raise HTTPException(403, "فقط مدیر اصلی مجاز است")
        if isinstance(command, WelcomeText) and not valid(command.text):
            raise HTTPException(422, "متن ساده و غیرخالی وارد کنید و طول نام را در نظر بگیرید")
        digest = hashlib.sha256(request.cookies[cookie].encode()).hexdigest()
        try:
            await asyncio.to_thread(
                admin_management.change, path, actor, digest, command, static_admins
            )
        except admin_management.Forbidden:
            raise HTTPException(403, "نشست تازه لازم است یا عملیات مجاز نیست") from None
        except admin_management.Conflict:
            raise HTTPException(409, "اطلاعات تغییر کرده است. صفحه را تازه کنید") from None
        except sqlite3.Error:
            raise HTTPException(503, "عملیات ثبت نشد") from None
        response.headers["Cache-Control"] = "no-store"
        return {"ok": True}
