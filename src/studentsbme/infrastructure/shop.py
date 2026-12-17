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
    Migration(
        version=3,
        name="shop_trial_audit",
        statements=(
            """CREATE TABLE shop_trial_events(
                event_id INTEGER PRIMARY KEY,
                code TEXT NOT NULL REFERENCES shop_trials(code),
                idempotency_key TEXT NOT NULL,
                actor INTEGER NOT NULL,
                action TEXT NOT NULL,
                created INTEGER NOT NULL,
                payload TEXT NOT NULL,
                UNIQUE(code,idempotency_key)
            )""",
            "CREATE INDEX shop_event_order ON shop_trial_events(code,event_id)",
            "CREATE INDEX shop_event_actor ON shop_trial_events(actor,created DESC)",
            """INSERT INTO shop_trial_events(code,idempotency_key,actor,action,created,payload)
               SELECT code,'migration-v3',actor,'order_created',accepted, '{\"mode\":\"simulation\",\"source\":\"migration\"}'
               FROM shop_trials WHERE accepted IS NOT NULL""",
            """INSERT INTO shop_trial_events(code,idempotency_key,actor,action,created,payload)
               SELECT code,'migration-v3-cancel',actor,'order_cancelled',cancelled, '{\"mode\":\"simulation\",\"source\":\"migration\"}'
               FROM shop_trials WHERE accepted IS NOT NULL AND cancelled IS NOT NULL""",
            """CREATE TRIGGER shop_trial_events_no_update BEFORE UPDATE ON shop_trial_events
               BEGIN SELECT RAISE(ABORT,'shop audit events are immutable'); END""",
            """CREATE TRIGGER shop_trial_events_no_delete BEFORE DELETE ON shop_trial_events
               BEGIN SELECT RAISE(ABORT,'shop audit events are immutable'); END""",
        ),
    ),
    Migration(
        version=4,
        name="shop_trial_support_and_outbox",
        statements=(
            """CREATE TABLE shop_trial_tickets(
                ticket_id INTEGER PRIMARY KEY, code TEXT NOT NULL REFERENCES shop_trials(code),
                buyer INTEGER NOT NULL, created INTEGER NOT NULL, state TEXT NOT NULL,
                updated INTEGER NOT NULL, updated_by INTEGER NOT NULL,
                CHECK(state IN ('open','closed'))
            )""",
            "CREATE UNIQUE INDEX shop_one_open_ticket ON shop_trial_tickets(code) WHERE state='open'",
            "CREATE INDEX shop_tickets_state ON shop_trial_tickets(state,updated DESC)",
            """CREATE TABLE shop_ticket_events(
                event_id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL REFERENCES shop_trial_tickets(ticket_id),
                actor INTEGER NOT NULL, action TEXT NOT NULL, created INTEGER NOT NULL
            )""",
            """CREATE TRIGGER shop_ticket_events_no_update BEFORE UPDATE ON shop_ticket_events
               BEGIN SELECT RAISE(ABORT,'shop ticket events are immutable'); END""",
            """CREATE TRIGGER shop_ticket_events_no_delete BEFORE DELETE ON shop_ticket_events
               BEGIN SELECT RAISE(ABORT,'shop ticket events are immutable'); END""",
            """CREATE TABLE shop_trial_outbox(
                outbox_id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL UNIQUE REFERENCES shop_trial_events(event_id),
                code TEXT NOT NULL REFERENCES shop_trials(code), recipient INTEGER NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
                available INTEGER NOT NULL, lease_until INTEGER, lease_token TEXT,
                CHECK(state IN ('pending','leased','done','review'))
            )""",
            "CREATE INDEX shop_outbox_pending ON shop_trial_outbox(state,available,outbox_id)",
        ),
    ),
    Migration(
        version=5,
        name="shop_trial_notice_receipts",
        statements=(
            """CREATE TABLE shop_trial_receipts(
                outbox_id INTEGER PRIMARY KEY REFERENCES shop_trial_outbox(outbox_id),
                recorded INTEGER NOT NULL
            )""",
            """CREATE TABLE shop_trial_reviews(
                outbox_id INTEGER NOT NULL REFERENCES shop_trial_outbox(outbox_id),
                attempt INTEGER NOT NULL, actor INTEGER NOT NULL, created INTEGER NOT NULL,
                decision TEXT NOT NULL CHECK(decision IN ('confirm','retry')),
                PRIMARY KEY(outbox_id,attempt)
            )""",
            """CREATE TRIGGER shop_reviews_no_update BEFORE UPDATE ON shop_trial_reviews
               BEGIN SELECT RAISE(ABORT,'immutable review'); END""",
            """CREATE TRIGGER shop_reviews_no_delete BEFORE DELETE ON shop_trial_reviews
               BEGIN SELECT RAISE(ABORT,'immutable review'); END""",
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
