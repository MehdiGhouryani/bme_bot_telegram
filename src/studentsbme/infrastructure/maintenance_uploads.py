"""One private upload per request. Only an opaque reference crosses HTTP."""
from hashlib import sha256

from .broadcasts import session, Conflict


def stage(path, owner, device, key, kind, payload):
    fingerprint = sha256(payload).hexdigest()
    with session(path, True) as db:
        prior = db.execute(
            "SELECT actor,device,kind,fingerprint,status FROM web_maintenance_uploads WHERE id=?", (key,)
        ).fetchone()
        if prior:
            if tuple(prior)[:4] != (owner, device, kind, fingerprint):
                raise Conflict
            return prior[4]
        if db.execute("""SELECT COUNT(*) FROM web_maintenance_uploads
                         WHERE actor=? AND status IN ('pending','sending')""", (owner,)).fetchone()[0] >= 3:
            raise Conflict
        db.execute("""INSERT INTO web_maintenance_uploads
                      VALUES(?,?,?,?,?,?,unixepoch(),'pending',NULL)""",
                   (key, owner, device, kind, payload, fingerprint))
        db.execute("""INSERT INTO admin_actions(admin_id,action,target,timestamp,operation_id)
                      VALUES(?,'maintenance_upload',?,datetime('now'),?)""",
                   (owner, device, "media-" + key))
        return "pending"


def take(path, owner):
    with session(path, True) as db:
        db.execute("""UPDATE web_maintenance_uploads SET payload=NULL,file_id=NULL,status='expired'
                      WHERE status!='expired' AND (created<=unixepoch()-900 OR (status='pending' AND created<=unixepoch()-300))""")
        db.execute("""UPDATE web_maintenance_uploads SET status='unknown',payload=NULL
                      WHERE status='sending' AND created<=unixepoch()-300""")
        row = db.execute("""SELECT m.id,m.kind,m.payload FROM web_maintenance_uploads m
                            JOIN users u ON m.actor=u.user_id
                            WHERE m.status='pending' AND m.actor=? AND u.is_banned=0
                            AND m.created>unixepoch()-300 ORDER BY m.created LIMIT 1""", (owner,)).fetchone()
        if not row:
            return None
        db.execute("UPDATE web_maintenance_uploads SET status='sending',payload=NULL WHERE id=?", (row[0],))
        return tuple(row)


def finish(path, key, file_id):
    with session(path, True) as db:
        db.execute("""UPDATE web_maintenance_uploads SET status=?,file_id=?
                      WHERE id=? AND status='sending'""",
                   ("ready" if file_id else "unknown", file_id, key))


def lookup(path, owner, device, key):
    with session(path) as db:
        row = db.execute("""SELECT status,kind,file_id FROM web_maintenance_uploads
                            WHERE id=? AND actor=? AND device=? AND created>unixepoch()-900""",
                         (key, owner, device)).fetchone()
        return tuple(row) if row else ("expired", None, None)
