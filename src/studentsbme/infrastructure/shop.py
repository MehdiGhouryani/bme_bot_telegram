import sqlite3
from contextlib import closing

from studentsbme.shop import Catalog, initial
from studentsbme.infrastructure.sqlite_migrations import Migration

MIGRATIONS = (
    Migration(
        version=1,
        name="shop_drafts",
        statements=(
            """CREATE TABLE shop_versions (
        revision INTEGER PRIMARY KEY, actor INTEGER NOT NULL,
        created INTEGER NOT NULL DEFAULT (unixepoch()), body TEXT NOT NULL,
        restored INTEGER REFERENCES shop_versions(revision))""",
            "INSERT INTO shop_versions(revision,actor,body) VALUES(1,0,'"
            + initial().model_dump_json().replace("'", "''")
            + "')",
        ),
    ),
    Migration(
        version=2,
        name="shop_sandbox_orders",
        statements=(
            """CREATE TABLE shop_trials(
        code TEXT PRIMARY KEY, actor INTEGER NOT NULL, plan TEXT NOT NULL,
        revision INTEGER NOT NULL REFERENCES shop_versions(revision),
        snapshot TEXT NOT NULL, created INTEGER NOT NULL, expires INTEGER NOT NULL,
        accepted INTEGER, cancelled INTEGER, CHECK(expires>created))""",
            "CREATE INDEX shop_owner ON shop_trials(actor,accepted DESC,code)",
            "CREATE INDEX shop_slots ON shop_trials(plan,expires) WHERE accepted IS NOT NULL AND cancelled IS NULL",
        ),
    ),
)


def drafts(path, actor, revision=None, catalog=None, restore=None, session=None):
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE" if revision else "BEGIN")
        db.row_factory = sqlite3.Row
        current, body = db.execute(
            "SELECT revision,body FROM shop_versions ORDER BY revision DESC LIMIT 1"
        ).fetchone()
        if revision is not None:
            if not db.execute(
                """SELECT 1 FROM web_sessions JOIN users USING(user_id)
                WHERE session_hash=? AND user_id=? AND revoked_at IS NULL AND is_banned=0
                AND expires_at>unixepoch() AND created_at>=unixepoch()-900""",
                (session, actor),
            ).fetchone():
                raise PermissionError
            if revision != current:
                raise ValueError("conflict")
            if restore is not None:
                row = db.execute(
                    "SELECT body FROM shop_versions WHERE revision=?", (restore,)
                ).fetchone()
                if not row:
                    raise ValueError("missing")
                catalog = Catalog.model_validate_json(row[0])
            body = catalog.model_dump_json()
            current += 1
            db.execute(
                "INSERT INTO shop_versions(revision,actor,body,restored) VALUES(?,?,?,?)",
                (current, actor, body, restore),
            )
        history = [
            dict(row)
            for row in db.execute(
                "SELECT revision,actor,created,restored FROM shop_versions ORDER BY revision DESC LIMIT 100"
            )
        ]
        data = Catalog.model_validate_json(body)
        return dict(revision=current, catalog=data, preview=data.preview(), history=history)
