"""Local trial delivery only. The durable receipt is the simulated effect."""

import sqlite3
from contextlib import closing, contextmanager
from time import time

from .shop_support import claim, finish
from .shop_trials import TrialError


@contextmanager
def _write(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        yield db


def record(path, job, clock):
    with _write(path) as db:
        now = int(clock())
        changed = db.execute(
            """INSERT OR IGNORE INTO shop_trial_receipts(outbox_id,recorded)
               SELECT outbox_id,? FROM shop_trial_outbox
               WHERE outbox_id=? AND lease_token=? AND state='leased' AND lease_until>?""",
            (now, job["outbox_id"], job["lease_token"], now),
        ).rowcount
        return "done" if changed else "unknown"


def process(path, limit=25, *, clock=time, deliver=record):
    if not 1 <= limit <= 100:
        raise ValueError("invalid batch")
    counts = dict(done=0, pending=0, review=0, lost=0)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.execute("SELECT recorded FROM shop_trial_receipts LIMIT 0")
    for _ in range(limit):
        job = claim(path, int(clock()))
        if job is None:
            break
        try:
            result = deliver(path, job, clock)
        except Exception:
            result = "unknown"
        try:
            state = finish(path, job["outbox_id"], job["lease_token"], result, int(clock()))
            counts[state] += 1
        except TrialError:
            counts["lost"] += 1
    return counts


def reviews(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in db.execute(
                """SELECT o.outbox_id,o.code,o.attempts,r.recorded FROM shop_trial_outbox o
               LEFT JOIN shop_trial_receipts r USING(outbox_id)
               WHERE o.state='review' ORDER BY o.outbox_id LIMIT 25"""
            )
        ]


def resolve(path, notice_id, attempt, decision, actor, now):
    with _write(path) as db:
        row = db.execute(
            """SELECT r.recorded FROM shop_trial_outbox o LEFT JOIN shop_trial_receipts r USING(outbox_id)
               WHERE o.outbox_id=? AND o.state='review' AND o.attempts=?""",
            (notice_id, attempt),
        ).fetchone()
        if not row or decision != ("retry" if row[0] is None else "confirm"):
            raise TrialError("وضعیت اعلان را دوباره بررسی کنید.")
        db.execute(
            "INSERT INTO shop_trial_reviews VALUES(?,?,?,?,?)",
            (notice_id, attempt, actor, now, decision),
        )
        state = "pending" if decision == "retry" else "done"
        db.execute(
            "UPDATE shop_trial_outbox SET state=?,available=? WHERE outbox_id=?",
            (state, now, notice_id),
        )
        return state
