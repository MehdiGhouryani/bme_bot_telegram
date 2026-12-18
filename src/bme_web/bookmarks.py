"""Private, per-account equipment bookmarks. Never import guest history."""
import asyncio
import hashlib
import sqlite3
from contextlib import closing

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictBool


class Change(BaseModel):
    account: int = Field(gt=0, lt=2**63)
    device: str = Field(min_length=1, max_length=128)
    saved: StrictBool


def shelves(path, digest, user, change):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=2)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE" if change else "BEGIN")
            active = db.execute(
                """SELECT 1 FROM web_sessions s JOIN users u ON s.user_id=u.user_id
                   WHERE s.session_hash=? AND s.user_id=? AND s.revoked_at IS NULL
                   AND s.expires_at>unixepoch() AND u.is_banned=0""", (digest, user)
            ).fetchone()
            if not active:
                raise HTTPException(401, "session expired")
            if change:
                if change.saved:
                    db.execute("INSERT OR IGNORE INTO web_bookmarks(user_id,device) VALUES(?,?)",
                               (user, change.device))
                else:
                    db.execute("DELETE FROM web_bookmarks WHERE user_id=? AND device=?",
                               (user, change.device))
            return [row[0] for row in db.execute(
                "SELECT device FROM web_bookmarks WHERE user_id=? ORDER BY rowid DESC", (user,)
            )]


def register(router, config, cookie, origin, auth):
    async def run(request, response, change=None):
        response.headers["Cache-Control"] = "private, no-store"
        token = request.cookies.get(cookie)
        if not token:
            raise HTTPException(401, "authentication required")
        try:
            session = await auth(request).get_session(token)
            if not session:
                raise HTTPException(401, "session expired")
            labels = request.app.state.device_labels
            if change:
                if session.user_id != change.account:
                    raise HTTPException(409, "account changed")
                if change.device not in labels:
                    raise HTTPException(404, "device not found")
            ids = await asyncio.to_thread(shelves, config.users_db_path,
                                          hashlib.sha256(token.encode()).hexdigest(),
                                          session.user_id, change)
            return {"account": session.user_id,
                    "items": [{"id": key, "label": labels[key]} for key in ids if key in labels]}
        except sqlite3.Error:
            raise HTTPException(503, "bookmarks unavailable") from None

    @router.get("/bookmarks")
    async def bookmarks(request: Request, response: Response):
        return await run(request, response)

    @router.post("/bookmarks")
    async def update(change: Change, request: Request, response: Response):
        origin(request)
        return await run(request, response, change)
