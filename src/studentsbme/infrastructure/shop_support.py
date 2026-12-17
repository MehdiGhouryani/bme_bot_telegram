"""Private order support and a durable, simulation-only notification queue."""

from contextlib import closing
import secrets
import sqlite3

from .shop_trials import TrialError, connection


def open_ticket(path, actor, code, now):
    with connection(path, actor, True) as db:
        order = db.execute(
            "SELECT 1 FROM shop_trials WHERE code=? AND actor=? AND accepted IS NOT NULL",
            (code, actor),
        ).fetchone()
        if not order:
            raise TrialError("سفارش پیدا نشد.")
        ticket = db.execute(
            "SELECT ticket_id FROM shop_trial_tickets WHERE code=? AND state='open'", (code,)
        ).fetchone()
        if ticket:
            return ticket[0]
        cur = db.execute(
            "INSERT INTO shop_trial_tickets(code,buyer,created,state,updated,updated_by) VALUES(?,?,?,'open',?,?)",
            (code, actor, now, now, actor),
        )
        db.execute(
            "INSERT INTO shop_ticket_events(ticket_id,actor,action,created) VALUES(?,?,'opened',?)",
            (cur.lastrowid, actor, now),
        )
        return cur.lastrowid


def tickets_for_order(path, code):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in db.execute(
                "SELECT ticket_id,code,buyer,created,state,updated,updated_by FROM shop_trial_tickets WHERE code=? ORDER BY ticket_id DESC LIMIT 100",
                (code,),
            )
        ]


def open_tickets(path, page=0, page_size=25):
    if page < 0 or page > 100000 or not 1 <= page_size <= 100:
        raise ValueError("invalid page")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT ticket_id,code,buyer,created FROM shop_trial_tickets WHERE state='open' ORDER BY ticket_id DESC LIMIT ? OFFSET ?",
            (page_size + 1, page * page_size),
        ).fetchall()
        return {"items": [dict(row) for row in rows[:page_size]], "has_more": len(rows) > page_size}


def close_ticket(path, ticket_id, actor, now):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT state FROM shop_trial_tickets WHERE ticket_id=?", (ticket_id,)
        ).fetchone()
        if not row:
            raise TrialError("درخواست پیدا نشد.")
        if row[0] == "open":
            db.execute(
                "UPDATE shop_trial_tickets SET state='closed',updated=?,updated_by=? WHERE ticket_id=?",
                (now, actor, ticket_id),
            )
            db.execute(
                "INSERT INTO shop_ticket_events(ticket_id,actor,action,created) VALUES(?,?,'closed',?)",
                (ticket_id, actor, now),
            )


def outbox_for_order(path, code):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in db.execute(
                """SELECT o.outbox_id,o.event_id,o.state,o.attempts,o.available,o.lease_until,r.recorded
                   FROM shop_trial_outbox o LEFT JOIN shop_trial_receipts r USING(outbox_id)
                   WHERE o.code=? ORDER BY o.state='review' DESC,o.outbox_id DESC LIMIT 100""",
                (code,),
            )
        ]


def claim(path, now, lease_seconds=60):
    if not 1 <= lease_seconds <= 600:
        raise ValueError("invalid lease")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "UPDATE shop_trial_outbox SET state='review',lease_token=NULL,lease_until=NULL WHERE state='leased' AND lease_until<=?",
            (now,),
        )
        row = db.execute(
            "SELECT * FROM shop_trial_outbox WHERE state='pending' AND available<=? ORDER BY outbox_id LIMIT 1",
            (now,),
        ).fetchone()
        if not row:
            return None
        token = secrets.token_urlsafe(24)
        db.execute(
            "UPDATE shop_trial_outbox SET state='leased',attempts=attempts+1,lease_token=?,lease_until=? WHERE outbox_id=?",
            (token, now + lease_seconds, row["outbox_id"]),
        )
        return dict(
            outbox_id=row["outbox_id"],
            event_id=row["event_id"],
            code=row["code"],
            recipient=row["recipient"],
            lease_token=token,
        )


def finish(path, outbox_id, token, result, now):
    if result not in {"done", "temporary", "unknown"}:
        raise ValueError("invalid result")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT attempts FROM shop_trial_outbox WHERE outbox_id=? AND state='leased' AND lease_token=? AND lease_until>?",
            (outbox_id, token, now),
        ).fetchone()
        if not row:
            raise TrialError("مالکیت اعلان منقضی یا نامعتبر است.")
        state = (
            "done"
            if result == "done"
            else "pending"
            if result == "temporary" and row[0] < 3
            else "review"
        )
        available = now + min(60 * 2 ** min(row[0] - 1, 3), 300) if state == "pending" else now
        db.execute(
            "UPDATE shop_trial_outbox SET state=?,available=?,lease_token=NULL,lease_until=NULL WHERE outbox_id=?",
            (state, available, outbox_id),
        )
        return state
