"""Owner-only registry controls."""

import asyncio
import hashlib
import sqlite3

from fastapi import HTTPException, Request, Response
from studentsbme.registry import store
from studentsbme.registry.commands import COMMAND
from studentsbme.registry.vault import SecretStoreError

HEADERS = {"Cache-Control": "no-store"}
LIMIT = 8192


def reject(code, detail):
    raise HTTPException(code, detail, headers=HEADERS)


async def command(request):
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        reject(415, "نوع درخواست معتبر نیست.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > LIMIT:
            reject(413, "درخواست بیش از حد بزرگ است.")
        body.extend(chunk)
    try:
        return COMMAND.validate_json(body)
    except ValueError:
        reject(422, "پارامترهای درخواست معتبر نیستند.")


def register(router, path, identity, origin, cookie):
    @router.get("/admin/registry")
    async def registry_read(request: Request, response: Response):
        _, owner = await identity(request)
        if not owner:
            reject(403, "فقط مدیر اصلی مجاز است.")
        response.headers.update(HEADERS)
        try:
            return await asyncio.to_thread(store.read, path)
        except sqlite3.Error:
            reject(503, "پایگاه داده مدیریت مدل‌ها آماده نیست.")

    @router.post("/admin/registry")
    async def registry_write(request: Request, response: Response):
        origin(request)
        actor, owner = await identity(request)
        if not owner:
            reject(403, "فقط مدیر اصلی مجاز است.")
        response.headers.update(HEADERS)
        data = await command(request)
        if (
            data.action in ("revoke", "stage", "enable", "probe", "fallback", "disable", "priority")
            and request.url.scheme != "https"
        ):
            reject(403, "این عملیات به HTTPS نیاز دارد.")
        digest = hashlib.sha256(request.cookies[cookie].encode()).hexdigest()

        def authorize(db, user):
            return (
                db.execute(
                    """SELECT 1 FROM web_sessions s JOIN users u USING(user_id)
                WHERE s.session_hash=? AND s.user_id=? AND s.revoked_at IS NULL
                AND s.expires_at>unixepoch() AND s.created_at BETWEEN unixepoch()-900 AND unixepoch()
                AND u.is_banned=0""",
                    (digest, user),
                ).fetchone()
                is not None
            )

        try:
            if data.action == "probe":
                return await store.probe(path, actor, data, authorize)
            return await asyncio.to_thread(store.change, path, actor, data, authorize)
        except PermissionError:
            reject(403, "دوباره با حساب مدیر اصلی وارد شوید.")
        except (store.Conflict, sqlite3.IntegrityError):
            reject(
                409,
                "وضعیت تغییر کرده یا عملیات مجاز نیست. نسخه، اولویت و آزمون‌های معتبر را بررسی کنید.",
            )
        except (SecretStoreError, sqlite3.Error):
            reject(503, "پایگاه داده یا مخزن کلید آماده نیست.")
        except ValueError:
            reject(422, "ورودی معتبر نیست.")
