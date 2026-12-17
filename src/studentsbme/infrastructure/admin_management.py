"""Atomic administration commands against the existing bot database."""

import sqlite3
import hashlib
from studentsbme.application import welcome as greeting
from contextlib import closing

from .admin_overview import FEATURES


class Conflict(Exception):
    pass


class Forbidden(Exception):
    pass


def limits(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT feature_name,daily_limit,cooldown_seconds,unit FROM feature_limits ORDER BY feature_name"
        ).fetchall()
        return [
            dict(zip(("feature", "daily", "cooldown", "unit"), row))
            for row in rows
            if row[0] in FEATURES
        ]


def administrators(path, static_admins):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        dynamic = [
            dict(id=row[0], added_by=row[1], added_at=row[2], fixed=str(row[0]) in static_admins)
            for row in db.execute("SELECT user_id,added_by,added_at FROM admins ORDER BY user_id")
        ]
        return {"dynamic": dynamic, "fixed": sorted(x for x in static_admins if x.isdecimal())}


def _welcome(db):
    row = db.execute("SELECT value FROM bot_settings WHERE key='welcome_enabled'").fetchone()
    return True if row is None else row[0].strip().lower() in ("1", "true")


def welcome(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return _welcome(db)


def _template(db):
    row = db.execute("SELECT value FROM bot_settings WHERE key='welcome_text'").fetchone()
    text = row[0] if row else greeting.DEFAULT_WELCOME_TEXT
    return {"text": text, "revision": hashlib.sha256(text.encode()).hexdigest(),
            "editable": greeting.plain(text), "default_text": greeting.DEFAULT_WELCOME_TEXT}


def template(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return {**_template(db), "enabled": _welcome(db)}


def change(path, actor, digest, command, static_admins):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        session = db.execute(
            """SELECT 1 FROM web_sessions s JOIN users u USING(user_id)
            WHERE s.session_hash=? AND s.user_id=? AND s.revoked_at IS NULL AND s.expires_at>unixepoch()
            AND s.created_at BETWEEN unixepoch()-900 AND unixepoch() AND u.is_banned=0""",
            (digest, actor),
        ).fetchone()
        if not session:
            raise Forbidden
        if command.action == "admin_role":
            target = command.user_id
            if str(target) in static_admins:
                raise Forbidden
            exists = (
                db.execute("SELECT 1 FROM admins WHERE user_id=?", (target,)).fetchone() is not None
            )
            if exists != command.expected or exists == command.enabled:
                raise Conflict
            if command.enabled:
                banned = db.execute(
                    "SELECT is_banned FROM users WHERE user_id=?", (target,)
                ).fetchone()
                if banned and banned[0]:
                    raise Forbidden
                db.execute(
                    "INSERT INTO admins(user_id,added_by,added_at) VALUES(?,?,datetime('now'))",
                    (target, actor),
                )
            else:
                db.execute("DELETE FROM admins WHERE user_id=?", (target,))
            action = "admin_added" if command.enabled else "admin_removed"
            detail = str(target)
        elif command.action == "reset":
            target = str(command.user_id)
            prior = db.execute(
                "SELECT admin_id,action,target FROM admin_actions WHERE operation_id=?",
                (command.operation_id,),
            ).fetchone()
            if prior:
                if prior != (actor, "reset_user_usage", target):
                    raise Conflict
                return
            if (
                set(command.expected) != set(FEATURES)
                or not db.execute(
                    "SELECT 1 FROM users WHERE user_id=?", (command.user_id,)
                ).fetchone()
            ):
                raise Conflict
            if db.execute(
                "SELECT 1 FROM usage_reservations WHERE user_id=? AND status='reserved' LIMIT 1",
                (command.user_id,),
            ).fetchone():
                raise Conflict
            for name in FEATURES:
                row = db.execute(
                    f"SELECT request_count FROM {name}_usage WHERE user_id=?", (command.user_id,)
                ).fetchone()
                if (row[0] if row else None) != command.expected[name]:
                    raise Conflict
            for name in FEATURES:
                db.execute(
                    f"UPDATE {name}_usage SET request_count=0 WHERE user_id=?", (command.user_id,)
                )
            db.execute(
                "INSERT INTO admin_actions(admin_id,action,target,timestamp,operation_id) VALUES(?,?,?,datetime('now'),?)",
                (actor, "reset_user_usage", target, command.operation_id),
            )
            return
        elif command.action == "welcome_text":
            current = _template(db)
            if (not current["editable"] or command.revision != current["revision"]
                    or command.text == current["text"]):
                raise Conflict
            if not greeting.valid(command.text):
                raise Forbidden
            db.execute(
                "INSERT INTO bot_settings(key,value) VALUES('welcome_text',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (command.text,)
            )
            action = "set_welcome_text"
            detail = f"{len(current['text'])}>{len(command.text)}"
        elif command.action == "welcome":
            old = _welcome(db)
            if old != command.expected:
                raise Conflict
            db.execute(
                "INSERT INTO bot_settings(key,value) VALUES('welcome_enabled',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("1" if command.enabled else "0",),
            )
            action = "set_welcome_enabled"
            detail = f"{int(old)}>{int(command.enabled)}"
        elif command.action == "ban":
            target = command.user_id
            row = db.execute("SELECT is_banned FROM users WHERE user_id=?", (target,)).fetchone()
            if row is None or bool(row[0]) != command.expected:
                raise Conflict
            if command.banned and (
                str(target) in static_admins
                or db.execute("SELECT 1 FROM admins WHERE user_id=?", (target,)).fetchone()
            ):
                raise Forbidden
            db.execute(
                "UPDATE users SET is_banned=? WHERE user_id=?", (int(command.banned), target)
            )
            action = "ban_user" if command.banned else "unban_user"
            detail = str(target)
        else:
            row = db.execute(
                "SELECT daily_limit,cooldown_seconds,unit FROM feature_limits WHERE feature_name=?",
                (command.feature,),
            ).fetchone()
            if row is None or row[:2] != (command.expected_daily, command.expected_cooldown):
                raise Conflict
            db.execute(
                "UPDATE feature_limits SET daily_limit=?, cooldown_seconds=? WHERE feature_name=?",
                (command.daily, command.cooldown, command.feature),
            )
            action = "update_feature_limit"
            detail = (
                f"{command.feature}:{row[0]},{row[1]}>{command.daily},{command.cooldown}:{row[2]}"
            )
        db.execute(
            "INSERT INTO admin_actions(admin_id,action,target,timestamp) VALUES(?,?,?,datetime('now'))",
            (actor, action, detail),
        )


def history(path, page):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            """SELECT admin_id,action,target,timestamp FROM admin_actions
            WHERE action IN ('ban_user','unban_user','update_feature_limit','reset_user_usage','set_welcome_enabled','set_welcome_text','admin_added','admin_removed')
            ORDER BY id DESC LIMIT 26 OFFSET ?""",
            (page * 25,),
        ).fetchall()
        return {
            "items": [dict(zip(("actor", "action", "target", "time"), row)) for row in rows[:25]],
            "has_more": len(rows) > 25,
        }
