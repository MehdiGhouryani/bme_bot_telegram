from studentsbme.infrastructure.sqlite_migrations import Migration

ROUTES = ("general", "quiz", "jozve", "vision", "audio")
MIGRATIONS = (
    Migration(
        1,
        "ai_registry",
        (
            """CREATE TABLE ai_providers(
          id TEXT PRIMARY KEY, display_name TEXT NOT NULL UNIQUE,
          provider_kind TEXT NOT NULL, protocol TEXT NOT NULL CHECK(protocol='litellm'),
          enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)))""",
            """CREATE TABLE ai_credentials(
          id TEXT PRIMARY KEY, provider_id TEXT NOT NULL REFERENCES ai_providers(id),
          slot TEXT NOT NULL CHECK(slot IN ('candidate','active')),
          ciphertext BLOB NOT NULL CHECK(length(ciphertext)>16),
          nonce BLOB NOT NULL CHECK(length(nonce)=12), key_version TEXT NOT NULL,
          fingerprint TEXT NOT NULL, UNIQUE(provider_id,slot))""",
            """CREATE TABLE ai_models(
          id TEXT PRIMARY KEY, provider_id TEXT NOT NULL REFERENCES ai_providers(id),
          external_model_id TEXT NOT NULL, capability TEXT NOT NULL CHECK(capability IN ('chat','vision','audio')),
          timeout_seconds INTEGER NOT NULL CHECK(timeout_seconds BETWEEN 1 AND 300),
          max_output_tokens INTEGER NOT NULL CHECK(max_output_tokens BETWEEN 1 AND 65536),
          enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
          UNIQUE(provider_id,external_model_id,capability))""",
            """CREATE TABLE ai_routes(
          route_key TEXT PRIMARY KEY, include_legacy_fallback INTEGER NOT NULL DEFAULT 1
          CHECK(include_legacy_fallback IN (0,1)))""",
            *(f"INSERT INTO ai_routes(route_key) VALUES('{route}')" for route in ROUTES),
            """CREATE TABLE ai_route_models(
          route_key TEXT NOT NULL REFERENCES ai_routes(route_key),
          model_id TEXT NOT NULL REFERENCES ai_models(id),
          priority INTEGER NOT NULL CHECK(priority BETWEEN 1 AND 999),
          PRIMARY KEY(route_key,model_id), UNIQUE(route_key,priority))""",
            """CREATE TABLE ai_registry_events(
          revision INTEGER PRIMARY KEY AUTOINCREMENT, actor INTEGER NOT NULL,
          action TEXT NOT NULL, target TEXT NOT NULL, created INTEGER NOT NULL DEFAULT(unixepoch()))""",
            *(
                f"""CREATE TRIGGER ai_registry_no_{op} BEFORE {op} ON ai_registry_events
                BEGIN SELECT RAISE(ABORT,'immutable registry history'); END"""
                for op in ("update", "delete")
            ),
        ),
    ),
)

MIGRATIONS += (
    Migration(
        2,
        "text_routing",
        (
            "ALTER TABLE ai_route_models ADD COLUMN enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1))",
            "ALTER TABLE ai_credentials ADD COLUMN quarantined INTEGER NOT NULL DEFAULT 0 CHECK(quarantined IN (0,1))",
            """CREATE TABLE ai_provider_test_runs(
            id INTEGER PRIMARY KEY, credential TEXT NOT NULL, model TEXT NOT NULL,
            epoch INTEGER NOT NULL, actor INTEGER NOT NULL, created INTEGER NOT NULL,
            result TEXT NOT NULL, duration_ms INTEGER)""",
            "CREATE INDEX ai_last_probe ON ai_provider_test_runs(credential,model,id DESC)",
            """CREATE TABLE ai_cooldowns(credential TEXT NOT NULL, model TEXT NOT NULL,
             until_ts INTEGER NOT NULL, PRIMARY KEY(credential,model))""",
        ),
    ),
)


def capability(route):
    return route if route in ("vision", "audio") else "chat"


MIGRATIONS += (
    Migration(
        3,
        "route_telemetry",
        (
            """CREATE TABLE ai_route_daily(
               day TEXT NOT NULL, model TEXT NOT NULL, route TEXT NOT NULL,
               calls INTEGER NOT NULL, successes INTEGER NOT NULL, elapsed_ms INTEGER NOT NULL,
               input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, measured INTEGER NOT NULL,
               priced INTEGER NOT NULL, micro_usd INTEGER NOT NULL, PRIMARY KEY(day,model,route))""",
        ),
    ),
)
