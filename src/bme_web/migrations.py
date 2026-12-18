"""Versioned schema changes owned by the Web adapter."""

from studentsbme.infrastructure.sqlite_migrations import Migration


WEB_AUTH_MIGRATIONS = (
    Migration(
        version=1,
        name="web_auth_links_and_sessions",
        statements=(
            """CREATE TABLE web_auth_requests (
                request_id_hash TEXT PRIMARY KEY
                    CHECK (length(request_id_hash) = 64),
                token_hash TEXT NOT NULL UNIQUE
                    CHECK (length(token_hash) = 64),
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                consumed_at INTEGER,
                linked_user_id INTEGER,
                completed_at INTEGER,
                CHECK (expires_at > created_at),
                CHECK (consumed_at IS NULL OR consumed_at >= created_at),
                CHECK (linked_user_id IS NULL OR
                       (linked_user_id > 0 AND consumed_at IS NOT NULL)),
                CHECK (completed_at IS NULL OR
                       (consumed_at IS NOT NULL AND completed_at >= consumed_at))
            )""",
            """CREATE INDEX idx_web_auth_requests_expires_at
               ON web_auth_requests(expires_at)""",
            """CREATE INDEX idx_web_auth_requests_linked_user
               ON web_auth_requests(linked_user_id, completed_at)""",
            """CREATE TABLE web_sessions (
                session_hash TEXT PRIMARY KEY
                    CHECK (length(session_hash) = 64),
                user_id INTEGER NOT NULL CHECK (user_id > 0),
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL,
                revoked_at INTEGER,
                CHECK (expires_at > created_at),
                CHECK (last_seen_at >= created_at),
                CHECK (revoked_at IS NULL OR revoked_at >= created_at)
            )""",
            """CREATE INDEX idx_web_sessions_user
               ON web_sessions(user_id, revoked_at)""",
            """CREATE INDEX idx_web_sessions_expires_at
               ON web_sessions(expires_at)""",
        ),
    ),
    Migration(
        version=2,
        name="telegram_mini_app_identity",
        statements=(
            """CREATE TABLE web_telegram_profiles (
                user_id INTEGER PRIMARY KEY,
                first_name TEXT NOT NULL,
                last_name TEXT,
                username TEXT,
                updated_at INTEGER NOT NULL
            )""",
            """CREATE TABLE web_telegram_proofs (
                proof_hash TEXT PRIMARY KEY CHECK (length(proof_hash) = 64),
                expires_at INTEGER NOT NULL
            )""",
            "CREATE INDEX idx_web_telegram_proofs_expiry ON web_telegram_proofs(expires_at)",
        ),
    ),
    Migration(
        version=3,
        name="account_equipment_bookmarks",
        statements=(
            """CREATE TABLE web_bookmarks (
                user_id INTEGER NOT NULL,
                device TEXT NOT NULL CHECK(length(device) BETWEEN 1 AND 128),
                UNIQUE(user_id, device)
            )""",
        ),
    ),
)


__all__ = ["WEB_AUTH_MIGRATIONS"]
