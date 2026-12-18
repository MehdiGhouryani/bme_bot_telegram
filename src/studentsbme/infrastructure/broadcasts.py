"""Durable private-chat delivery. Ambiguous outcomes are never retried automatically."""
import hashlib
import sqlite3
from contextlib import contextmanager, closing

from .admin_management import Conflict, Forbidden


@contextmanager
def session(path, write=False):
    uri = path.resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db


def _authorize(db, owner, digest):
    if not db.execute(
        """SELECT 1 FROM web_sessions s JOIN users u USING(user_id)
           WHERE s.session_hash=? AND u.user_id=? AND s.revoked_at IS NULL AND u.is_banned=0
           AND s.expires_at>unixepoch() AND s.created_at BETWEEN unixepoch()-900 AND unixepoch()""",
        (digest, owner),
    ).fetchone():
        raise Forbidden


def _audience(db):
    return [row[0] for row in db.execute(
        """SELECT user_id FROM users WHERE is_banned=0 AND user_id>0
           AND chat_id=CAST(user_id AS TEXT) ORDER BY user_id"""
    )]


def _fingerprint(ids):
    return hashlib.sha256(",".join(map(str, ids)).encode()).hexdigest()


def _log(db, owner, action, job, revision):
    db.execute(
        """INSERT INTO admin_actions(admin_id,action,target,timestamp,operation_id)
           VALUES(?,?,?,datetime('now'),?)""",
        (owner, "broadcast_" + action, job, f"broadcast-{job}-{revision}"),
    )


def preview(path, owner, digest, job, caption, photo):
    fingerprint = hashlib.sha256(caption.encode() + b"\0" + (photo or b"")).hexdigest()
    with session(path, True) as db:
        _authorize(db, owner, digest)
        prior = db.execute("SELECT * FROM web_broadcasts WHERE id=?", (job,)).fetchone()
        if prior:
            if prior["state"] != "draft" or prior["actor"] != owner or prior["digest"] != fingerprint:
                raise Conflict
            return prior["total"]
        ids = _audience(db)
        if not ids:
            raise Conflict
        db.execute("""UPDATE web_broadcasts SET state='cancelled',photo=NULL,caption=''
                      WHERE actor=? AND state='draft'""", (owner,))
        db.execute("""INSERT INTO web_broadcasts(id,actor,caption,photo,digest,audience,total,state,created)
                      VALUES(?,?,?,?,?,?,?,'draft',unixepoch())""",
                   (job, owner, caption, photo, fingerprint, _fingerprint(ids), len(ids)))
        _log(db, owner, "preview", job, 0)
        return len(ids)


def change(path, owner, digest, job, action, revision, count):
    with session(path, True) as db:
        _authorize(db, owner, digest)
        row = db.execute("SELECT * FROM web_broadcasts WHERE id=? AND actor=?", (job, owner)).fetchone()
        if not row or row["revision"] != revision or row["total"] != count:
            raise Conflict
        state = row["state"]
        if action == "confirm" and state == "draft":
            ids = _audience(db)
            if (_fingerprint(ids) != row["audience"]
                    or db.execute("SELECT unixepoch()").fetchone()[0] - row["created"] > 600
                    or db.execute("SELECT 1 FROM web_broadcasts WHERE state IN ('running','paused')").fetchone()):
                raise Conflict
            db.executemany("INSERT INTO web_deliveries(job,recipient) VALUES(?,?)",
                           ((job, uid) for uid in ids))
            target = "running"
        elif state == "running" and action == "pause":
            target = "paused"
        elif state == "paused" and action == "resume":
            target = "running"
        elif state in ("draft", "paused", "running") and action == "cancel":
            target = "cancelled"
            db.execute("UPDATE web_deliveries SET state='skipped' WHERE job=? AND state='pending'", (job,))
            db.execute("UPDATE web_broadcasts SET photo=NULL,caption='' WHERE id=?", (job,))
        else:
            raise Conflict
        db.execute("UPDATE web_broadcasts SET state=?,revision=revision+1 WHERE id=?", (target, job))
        _log(db, owner, action, job, revision + 1)


def status(path, owner):
    with session(path) as db:
        rows = []
        for row in db.execute(
            """SELECT id,total,state,created,revision FROM web_broadcasts WHERE actor=?
               ORDER BY state IN ('paused','running') DESC, rowid DESC LIMIT 10""", (owner,)
        ):
            counts = dict(db.execute(
                "SELECT state,count(*) FROM web_deliveries WHERE job=? GROUP BY state", (row["id"],)
            ))
            rows.append(dict(row, counts=counts))
        return rows


def claim(path, owner):
    with session(path, True) as db:
        db.execute("""UPDATE web_deliveries SET state='unknown'
                      WHERE state='sending' AND started<unixepoch()-180""")
        db.execute("""UPDATE web_broadcasts SET state='cancelled',photo=NULL,caption=''
                      WHERE state='draft' AND created<unixepoch()-600""")
        job = db.execute("""SELECT b.id FROM web_broadcasts b JOIN users u ON u.user_id=b.actor
                            WHERE b.actor=? AND b.state='running' AND b.next_at<=unixepoch()
                            AND u.is_banned=0""", (owner,)).fetchone()
        if not job:
            return None
        key = job[0]
        row = db.execute("""SELECT recipient FROM web_deliveries WHERE job=? AND state='pending'
                            ORDER BY recipient LIMIT 1""", (key,)).fetchone()
        if not row:
            if not db.execute("SELECT 1 FROM web_deliveries WHERE job=? AND state='sending'", (key,)).fetchone():
                db.execute("UPDATE web_broadcasts SET state='done',photo=NULL,caption='' WHERE id=?", (key,))
            return None
        user = row[0]
        active = db.execute("""SELECT 1 FROM users WHERE user_id=? AND is_banned=0
                               AND chat_id=CAST(user_id AS TEXT)""", (user,)).fetchone()
        db.execute("""UPDATE web_deliveries SET state=?,started=unixepoch(),attempts=attempts+1
                      WHERE job=? AND recipient=?""", ("sending" if active else "skipped", key, user))
        if not active:
            return None
        caption, photo = db.execute("SELECT caption,photo FROM web_broadcasts WHERE id=?", (key,)).fetchone()
        return key, user, caption, photo


def finish(path, key, user, outcome, delay=0):
    if outcome not in {"sent", "failed", "unknown", "limited"}:
        raise ValueError("bad outcome")
    with session(path, True) as db:
        if outcome == "limited":
            db.execute("UPDATE web_broadcasts SET next_at=unixepoch()+? WHERE id=?", (max(1, delay), key))
            db.execute("""UPDATE web_deliveries SET state=CASE WHEN attempts>=3 THEN 'failed'
                          WHEN EXISTS(SELECT 1 FROM web_broadcasts WHERE id=? AND state='cancelled')
                          THEN 'skipped' ELSE 'pending' END
                          WHERE job=? AND recipient=? AND state='sending'""", (key, key, user))
        else:
            db.execute("UPDATE web_deliveries SET state=? WHERE job=? AND recipient=? AND state='sending'",
                       (outcome, key, user))
