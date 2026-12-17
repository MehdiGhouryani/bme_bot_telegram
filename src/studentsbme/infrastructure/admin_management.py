"""Atomic administration commands against the existing bot database."""

import sqlite3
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
        if command.action == "ban":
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
            WHERE action IN ('ban_user','unban_user','update_feature_limit')
            ORDER BY id DESC LIMIT 26 OFFSET ?""",
            (page * 25,),
        ).fetchall()
        return {
            "items": [dict(zip(("actor", "action", "target", "time"), row)) for row in rows[:25]],
            "has_more": len(rows) > 25,
        }
