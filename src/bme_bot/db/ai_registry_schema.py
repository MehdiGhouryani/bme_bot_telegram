"""Additive schema setup for the dynamic AI provider/model registry."""

from __future__ import annotations

from . import app_connection


async def setup_ai_registry_tables() -> None:
    """Create registry tables and seed built-in routes without overwriting choices."""
    async with app_connection.get_connection() as conn:
        await conn.execute('''CREATE TABLE IF NOT EXISTS ai_providers
                          (id TEXT PRIMARY KEY,
                           display_name TEXT NOT NULL
                               CHECK (length(trim(display_name)) BETWEEN 1 AND 80),
                           provider_kind TEXT NOT NULL
                               CHECK (length(trim(provider_kind)) BETWEEN 1 AND 64),
                           protocol TEXT NOT NULL
                               CHECK (protocol IN ('litellm', 'openai_compatible')),
                           api_base TEXT,
                           secret_ciphertext BLOB,
                           secret_nonce BLOB,
                           secret_key_version TEXT,
                           secret_fingerprint TEXT,
                           enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
                           created_by INTEGER NOT NULL,
                           updated_by INTEGER NOT NULL,
                           created_at TEXT NOT NULL,
                           updated_at TEXT NOT NULL,
                           CHECK (
                             (secret_ciphertext IS NULL AND secret_nonce IS NULL
                              AND secret_key_version IS NULL AND secret_fingerprint IS NULL)
                             OR
                             (typeof(secret_ciphertext) = 'blob'
                              AND length(secret_ciphertext) >= 16
                              AND typeof(secret_nonce) = 'blob'
                              AND length(secret_nonce) = 12
                              AND secret_key_version IS NOT NULL
                              AND length(trim(secret_key_version)) > 0
                              AND secret_fingerprint IS NOT NULL
                              AND length(trim(secret_fingerprint)) > 0)
                           ))''')

        await conn.execute('''CREATE TABLE IF NOT EXISTS ai_models
                          (id TEXT PRIMARY KEY,
                           provider_id TEXT NOT NULL,
                           external_model_id TEXT NOT NULL
                               CHECK (length(trim(external_model_id)) BETWEEN 1 AND 200),
                           display_name TEXT NOT NULL
                               CHECK (length(trim(display_name)) BETWEEN 1 AND 100),
                           enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
                           supports_chat INTEGER NOT NULL DEFAULT 1 CHECK (supports_chat IN (0, 1)),
                           supports_vision INTEGER NOT NULL DEFAULT 0 CHECK (supports_vision IN (0, 1)),
                           supports_audio_input INTEGER NOT NULL DEFAULT 0 CHECK (supports_audio_input IN (0, 1)),
                           max_output_tokens INTEGER CHECK (max_output_tokens IS NULL OR max_output_tokens > 0),
                           created_at TEXT NOT NULL,
                           updated_at TEXT NOT NULL,
                           UNIQUE (provider_id, external_model_id),
                           FOREIGN KEY (provider_id) REFERENCES ai_providers(id) ON DELETE RESTRICT
                           )''')
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_models_provider ON ai_models(provider_id, enabled)"
        )

        await conn.execute('''CREATE TABLE IF NOT EXISTS ai_routes
                          (route_key TEXT PRIMARY KEY
                               CHECK (length(trim(route_key)) BETWEEN 1 AND 64),
                           enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
                           timeout_seconds INTEGER NOT NULL DEFAULT 240
                               CHECK (timeout_seconds BETWEEN 1 AND 900),
                           include_legacy_fallback INTEGER NOT NULL DEFAULT 1
                               CHECK (include_legacy_fallback IN (0, 1)),
                           updated_at TEXT NOT NULL
                           )''')

        await conn.execute('''CREATE TABLE IF NOT EXISTS ai_route_models
                          (route_key TEXT NOT NULL,
                           model_id TEXT NOT NULL,
                           priority INTEGER NOT NULL CHECK (priority >= 0),
                           enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
                           PRIMARY KEY (route_key, model_id),
                           UNIQUE (route_key, priority),
                           FOREIGN KEY (route_key) REFERENCES ai_routes(route_key) ON DELETE RESTRICT,
                           FOREIGN KEY (model_id) REFERENCES ai_models(id) ON DELETE RESTRICT
                           )''')
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_route_models_order "
            "ON ai_route_models(route_key, enabled, priority)"
        )

        await conn.execute('''CREATE TABLE IF NOT EXISTS ai_provider_test_runs
                          (id TEXT PRIMARY KEY,
                           provider_id TEXT,
                           model_id TEXT,
                           provider_name_snapshot TEXT NOT NULL,
                           model_name_snapshot TEXT NOT NULL,
                           tested_at TEXT NOT NULL,
                           latency_ms INTEGER CHECK (latency_ms IS NULL OR latency_ms >= 0),
                           success INTEGER NOT NULL CHECK (success IN (0, 1)),
                           error_category TEXT CHECK (
                             error_category IS NULL OR error_category IN (
                               'auth_error', 'model_not_found', 'rate_limited', 'timeout',
                               'network_error', 'provider_error', 'invalid_response',
                               'secret_unavailable'
                             )
                           ),
                           initiated_by INTEGER NOT NULL,
                           status TEXT NOT NULL DEFAULT 'completed'
                               CHECK (status IN ('pending', 'completed')),
                           CHECK (
                             (success = 1 AND error_category IS NULL)
                             OR (success = 0 AND error_category IS NOT NULL)
                           ),
                           FOREIGN KEY (provider_id) REFERENCES ai_providers(id) ON DELETE SET NULL,
                           FOREIGN KEY (model_id) REFERENCES ai_models(id) ON DELETE SET NULL
                           )''')
        # Existing installations created before connection-test reservations
        # have no status column. Legacy rows are completed outcomes by definition.
        async with conn.execute("PRAGMA table_info(ai_provider_test_runs)") as cursor:
            test_columns = {row[1] for row in await cursor.fetchall()}
        if "status" not in test_columns:
            await conn.execute(
                """ALTER TABLE ai_provider_test_runs
                   ADD COLUMN status TEXT NOT NULL DEFAULT 'completed'
                   CHECK (status IN ('pending', 'completed'))"""
            )

        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_provider_tests_provider_time "
            "ON ai_provider_test_runs(provider_id, tested_at DESC)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_provider_tests_provider_status "
            "ON ai_provider_test_runs(provider_id, status, tested_at DESC)"
        )

        await conn.execute('''CREATE TABLE IF NOT EXISTS ai_secret_intake_sessions
                          (token_hash TEXT PRIMARY KEY
                               CHECK (length(token_hash) = 64),
                           provider_id TEXT NOT NULL,
                           created_by INTEGER NOT NULL,
                           created_at INTEGER NOT NULL,
                           expires_at INTEGER NOT NULL,
                           consumed_at INTEGER,
                           FOREIGN KEY (provider_id) REFERENCES ai_providers(id) ON DELETE CASCADE
                           )''')
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_secret_intake_expiry "
            "ON ai_secret_intake_sessions(expires_at)"
        )
        await conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_secret_intake_provider "
            "ON ai_secret_intake_sessions(provider_id, consumed_at)"
        )

        for route_key in ("general", "quiz", "jozve", "vision", "audio"):
            await conn.execute(
                """INSERT OR IGNORE INTO ai_routes
                   (route_key, enabled, timeout_seconds, include_legacy_fallback, updated_at)
                   VALUES (?, 1, 240, 1, datetime('now'))""",
                (route_key,),
            )
        await conn.commit()
