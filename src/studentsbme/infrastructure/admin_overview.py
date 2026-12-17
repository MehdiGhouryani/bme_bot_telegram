"""Read-only administration queries over the bot's existing user database."""

import sqlite3
from contextlib import closing


FEATURES = ("ai", "ocr", "stt", "quiz", "jozve")


def _connection(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def overview(path, days):
    with closing(_connection(path)) as db:
        total, banned = db.execute(
            "SELECT count(*), coalesce(sum(is_banned = 1),0) FROM users"
        ).fetchone()
        rows = db.execute(
            """SELECT feature, count(*) FROM feature_usage
               WHERE timestamp >= datetime('now', ?) GROUP BY feature ORDER BY count(*) DESC LIMIT 30""",
            (f"-{days} days",),
        ).fetchall()
        return {
            "users": total,
            "banned": banned,
            "days": days,
            "usage": [{"feature": key, "count": count} for key, count in rows],
        }


def users(path, query, page, page_size=25):
    term = query.strip().lstrip("@")
    if term.isdecimal() and len(term) <= 18:
        where, params = "user_id = ?", (int(term),)
    elif term:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where, params = "username LIKE ? ESCAPE '\\' COLLATE NOCASE", (f"%{escaped}%",)
    else:
        where, params = "1", ()
    with closing(_connection(path)) as db:
        rows = db.execute(
            f"SELECT user_id,username,is_banned,joined_at,last_seen_at FROM users WHERE {where} ORDER BY user_id DESC LIMIT ? OFFSET ?",
            (*params, page_size + 1, page * page_size),
        ).fetchall()
        return {
            "items": [
                dict(zip(("id", "username", "banned", "joined", "last_seen"), row))
                for row in rows[:page_size]
            ],
            "has_more": len(rows) > page_size,
        }


def user_usage(path, user_id):
    with closing(_connection(path)) as db:
        if not db.execute("SELECT 1 FROM users WHERE user_id = ?", (user_id,)).fetchone():
            return None
        result = {}
        for name in FEATURES:
            row = db.execute(
                f"SELECT request_count,last_request_date FROM {name}_usage WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            result[name] = (
                {"count": row[0], "date": row[1], "present": True}
                if row
                else {"count": 0, "date": None, "present": False}
            )
        return result
