#!/usr/bin/env python3
"""Restore database backup archives into temporary paths and validate them.

This is a non-destructive restore drill:
- decompresses only into a private TemporaryDirectory;
- enforces an uncompressed-size limit;
- relies on gzip's full-stream CRC/EOF validation;
- opens restored SQLite files read-only and runs quick_check;
- checks the current application's required tables and columns;
- never migrates, repairs, or replaces a live database.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from urllib.parse import quote


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MAX_UNCOMPRESSED_MB = 2048

USERS_REQUIRED_SCHEMA: dict[str, set[str]] = {
    "users": {"user_id", "username", "chat_id", "is_banned", "joined_at", "last_seen_at"},
    "ai_usage": {"user_id", "request_count", "last_request_date", "last_request_timestamp"},
    "ocr_usage": {"user_id", "request_count", "last_request_date", "last_request_timestamp"},
    "stt_usage": {"user_id", "request_count", "last_request_date", "last_request_timestamp"},
    "quiz_usage": {"user_id", "request_count", "last_request_date", "last_request_timestamp"},
    "jozve_usage": {"user_id", "request_count", "last_request_date", "last_request_timestamp"},
    "feature_limits": {"feature_name", "daily_limit", "cooldown_seconds", "unit"},
    "feature_usage": {"id", "user_id", "feature", "detail", "timestamp"},
    "admin_actions": {"id", "admin_id", "action", "target", "timestamp", "operation_id"},
    "admins": {"user_id", "added_by", "added_at"},
    "bot_settings": {"key", "value"},
    "error_log": {
        "fingerprint", "exception_type", "location", "count",
        "first_seen", "last_seen", "sample_traceback",
    },
}

EQUIPMENT_REQUIRED_SCHEMA: dict[str, set[str]] = {
    "device_maintenance_status": {"device_name", "enabled", "version"},
    "device_maintenance_items": {
        "id", "device_name", "item_key", "content_type", "text_content",
        "file_id", "display_order", "created_at",
    },
    "equipment_admin_operation_ledger": {
        "operation_id", "operation_type", "target", "payload_hash", "admin_id",
        "audit_action", "audit_target", "created_at", "audit_logged_at",
    },
}


def _equipment_required_schema() -> dict[str, set[str]]:
    menu_path = PROJECT_ROOT / "data" / "equipment_menu.json"
    try:
        menu = json.loads(menu_path.read_text(encoding="utf-8"))
        actions = {
            item["action"]
            for row in menu["device_detail_template"]
            for item in row
        }
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("could not load equipment action schema from data/equipment_menu.json") from exc
    return {
        "information": {"name", "photo", *actions},
        **EQUIPMENT_REQUIRED_SCHEMA,
    }


def _decompress_limited(archive_path: Path, destination: Path, max_bytes: int) -> int:
    total = 0
    with gzip.open(archive_path, "rb") as source, destination.open("xb") as target:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("decompressed database exceeds configured size limit")
            target.write(chunk)
        target.flush()
        os.fsync(target.fileno())
    return total


def _inspect_sqlite(database_path: Path, required_schema: dict[str, set[str]]) -> dict:
    absolute = database_path.resolve()
    uri = f"file:{quote(str(absolute), safe='/')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    try:
        conn.execute("PRAGMA query_only = ON")
        integrity_rows = conn.execute("PRAGMA quick_check").fetchall()
        integrity_ok = bool(integrity_rows) and all(
            str(row[0]).lower() == "ok" for row in integrity_rows
        )
        errors: list[str] = []
        if not integrity_ok:
            errors.append("sqlite_quick_check_failed")

        table_names = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        # Standalone bot installs have no web migrations. If a migration is
        # recorded, its tables must actually be recoverable from the archive.
        required_schema = dict(required_schema)
        if "users" in required_schema:
            migrations = {
                "web_schema_migrations": {
                    1: {"web_sessions": {"session_hash", "user_id", "expires_at", "revoked_at"},
                        "web_auth_requests": {"request_id_hash", "token_hash"}},
                    2: {"web_telegram_profiles": {"user_id"}, "web_telegram_proofs": {"proof_hash"}},
                    3: {"web_bookmarks": {"user_id", "device"}},
                    4: {"web_broadcasts": {"id", "state", "actor", "revision", "audience"},
                        "web_deliveries": {"job", "recipient", "state", "started", "attempts"}},
                    5: {"web_maintenance_uploads": {"id", "actor", "status", "payload", "file_id"}},
                },
                "ai_registry_migrations": {
                    1: {"ai_credentials": {"id", "ciphertext", "nonce", "key_version"},
                        "ai_models": {"id", "provider_id"}, "ai_providers": {"id"},
                        "ai_routes": {"route_key"}, "ai_route_models": {"model_id", "route_key"}},
                    2: {"ai_cooldowns": {"credential", "model", "until_ts"},
                        "ai_provider_test_runs": {"result", "model"}},
                    3: {"ai_route_daily": {"model", "route", "day", "calls", "successes"}},
                },
            }
            for history, versions in migrations.items():
                if history not in table_names:
                    continue
                applied = [v for v, in conn.execute(f'SELECT version FROM "{history}" ORDER BY version')]
                if applied != list(range(1, len(applied)+1)) or len(applied)>len(versions):
                    errors.append(f"unsupported_history:{history}")
                    continue
                for version in applied:
                    required_schema.update(versions[version])
        row_counts: dict[str, int] = {}
        for table, required_columns in required_schema.items():
            if table not in table_names:
                errors.append(f"missing_table:{table}")
                continue
            quoted_table = '"' + table.replace('"', '""') + '"'
            columns = {
                row[1] for row in conn.execute(f"PRAGMA table_info({quoted_table})")
            }
            missing_columns = sorted(required_columns - columns)
            if missing_columns:
                errors.append(f"missing_columns:{table}:{','.join(missing_columns)}")
            row_counts[table] = int(
                conn.execute(f"SELECT COUNT(*) FROM {quoted_table}").fetchone()[0]
            )

        # The exact unique index is essential to safe audit-outbox replay.
        # Check its indexed column too: a wrongly defined index with the expected
        # name must not make an invalid schema look healthy.
        if "admin_actions" in table_names:
            indexes = conn.execute('PRAGMA index_list("admin_actions")').fetchall()
            has_valid_operation_index = False
            for index in indexes:
                if index[1] != "idx_admin_actions_operation_id" or not bool(index[2]):
                    continue
                indexed_columns = [
                    row[2]
                    for row in conn.execute(
                        'PRAGMA index_info("idx_admin_actions_operation_id")'
                    )
                ]
                if indexed_columns == ["operation_id"]:
                    has_valid_operation_index = True
                    break
            if not has_valid_operation_index:
                errors.append("missing_unique_index:admin_actions.operation_id")

        return {
            "quick_check": "ok" if integrity_ok else "failed",
            "required_table_count": len(required_schema),
            "row_counts": row_counts,
            "errors": errors,
            "ok": not errors,
        }
    finally:
        conn.close()


def verify_database_backup(
    archive_path: str,
    database_kind: str,
    *,
    max_uncompressed_bytes: int = DEFAULT_MAX_UNCOMPRESSED_MB * 1024 * 1024,
) -> dict:
    """Restore one gzip archive under /tmp, validate it, then remove the restored file."""
    if database_kind not in {"users", "equipment"}:
        raise ValueError("database_kind must be users or equipment")
    archive = Path(archive_path).expanduser().resolve()
    if not archive.is_file():
        raise FileNotFoundError("backup archive does not exist")
    if max_uncompressed_bytes <= 0:
        raise ValueError("max_uncompressed_bytes must be positive")

    schema = USERS_REQUIRED_SCHEMA if database_kind == "users" else _equipment_required_schema()
    with tempfile.TemporaryDirectory(prefix="bme-restore-drill-") as temp_dir:
        restored = Path(temp_dir) / f"{database_kind}.restored.db"
        uncompressed_bytes = _decompress_limited(archive, restored, max_uncompressed_bytes)
        inspection = _inspect_sqlite(restored, schema)

    return {
        "database": database_kind,
        "archive": archive.name,
        "uncompressed_bytes": uncompressed_bytes,
        **inspection,
    }


def _same_file_path(first: str | Path, second: str | Path) -> bool:
    """Compare paths, including symlinks and hard links, without opening files."""
    first_path = Path(first).expanduser().resolve()
    second_path = Path(second).expanduser().resolve()
    if first_path == second_path:
        return True
    try:
        return os.path.samefile(first_path, second_path)
    except OSError:
        return False


def _write_json_report(path: str | Path, report: dict) -> Path:
    """Atomically write a private report so a failed write cannot truncate it."""
    output = Path(path).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{output.name}.",
        suffix=".tmp",
        dir=output.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, output)
    except Exception:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        raise
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safely restore and validate database backups under temporary paths."
    )
    parser.add_argument("--users-backup", help="Path to users-*.db.gz (optional)")
    parser.add_argument("--equipment-backup", help="Path to medical_device-*.db.gz (optional)")
    parser.add_argument(
        "--max-uncompressed-mb",
        type=int,
        default=DEFAULT_MAX_UNCOMPRESSED_MB,
        help=f"Maximum restored size per archive (default: {DEFAULT_MAX_UNCOMPRESSED_MB} MB)",
    )
    parser.add_argument("--json-output", help="Optional path for a JSON report")
    args = parser.parse_args(argv)

    if not args.users_backup and not args.equipment_backup:
        parser.error("provide at least one of --users-backup or --equipment-backup")
    if args.max_uncompressed_mb <= 0:
        parser.error("--max-uncompressed-mb must be positive")

    backup_inputs = [
        (kind, path)
        for kind, path in (
            ("users", args.users_backup),
            ("equipment", args.equipment_backup),
        )
        if path
    ]
    if args.json_output:
        conflicting_inputs = [
            kind
            for kind, backup_path in backup_inputs
            if _same_file_path(args.json_output, backup_path)
        ]
        if conflicting_inputs:
            parser.error(
                "--json-output must be a different file from every input backup "
                f"(conflict: {', '.join(conflicting_inputs)})"
            )

    report: dict[str, dict] = {}
    for kind, path in (("users", args.users_backup), ("equipment", args.equipment_backup)):
        if not path:
            continue
        try:
            report[kind] = verify_database_backup(
                path,
                kind,
                max_uncompressed_bytes=args.max_uncompressed_mb * 1024 * 1024,
            )
        except Exception as exc:
            report[kind] = {
                "database": kind,
                "archive": Path(path).name,
                "ok": False,
                "errors": [type(exc).__name__],
            }

    for kind, result in report.items():
        state = "PASS" if result.get("ok") else "FAIL"
        print(
            f"{kind}: {state} | quick_check={result.get('quick_check', 'not_run')} | "
            f"restored_bytes={result.get('uncompressed_bytes', 0)} | "
            f"schema_errors={len(result.get('errors', []))}"
        )

    if args.json_output:
        _write_json_report(args.json_output, report)

    return 0 if all(item.get("ok") for item in report.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
