import gzip
import json
import sqlite3
import stat
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tools.verify_db_backups import (  # noqa: E402
    USERS_REQUIRED_SCHEMA,
    _equipment_required_schema,
    main,
    verify_database_backup,
)


def _create_schema_db(path: Path, schema: dict[str, set[str]], *, admin_index=False):
    conn = sqlite3.connect(path)
    try:
        for table, columns in schema.items():
            # Identifiers here originate from the repository's static schema map.
            definitions = ", ".join(f'"{column}" TEXT' for column in sorted(columns))
            conn.execute(f'CREATE TABLE "{table}" ({definitions})')
        if admin_index:
            conn.execute(
                "CREATE UNIQUE INDEX idx_admin_actions_operation_id "
                "ON admin_actions(operation_id) WHERE operation_id IS NOT NULL"
            )
        conn.commit()
    finally:
        conn.close()


def _archive(source: Path, archive: Path):
    with source.open("rb") as raw, gzip.open(archive, "wb") as target:
        target.write(raw.read())
    return archive


def test_users_backup_restore_drill_validates_latest_required_schema(tmp_path):
    source = tmp_path / "users.db"
    _create_schema_db(source, USERS_REQUIRED_SCHEMA, admin_index=True)
    archive = _archive(source, tmp_path / "users-backup.db.gz")

    result = verify_database_backup(str(archive), "users")

    assert result["ok"] is True
    assert result["quick_check"] == "ok"
    assert result["required_table_count"] == len(USERS_REQUIRED_SCHEMA)
    assert set(result["row_counts"]) == set(USERS_REQUIRED_SCHEMA)


def test_equipment_backup_restore_drill_validates_menu_and_maintenance_schema(tmp_path):
    source = tmp_path / "medical_device.db"
    schema = _equipment_required_schema()
    _create_schema_db(source, schema)
    archive = _archive(source, tmp_path / "medical_device-backup.db.gz")

    result = verify_database_backup(str(archive), "equipment")

    assert result["ok"] is True
    assert result["quick_check"] == "ok"
    assert result["required_table_count"] == len(schema)


def test_restore_drill_reports_missing_critical_index_without_modifying_backup(tmp_path):
    source = tmp_path / "users.db"
    _create_schema_db(source, USERS_REQUIRED_SCHEMA, admin_index=False)
    archive = _archive(source, tmp_path / "users-backup.db.gz")
    original = archive.read_bytes()

    result = verify_database_backup(str(archive), "users")

    assert result["ok"] is False
    assert "missing_unique_index:admin_actions.operation_id" in result["errors"]
    assert archive.read_bytes() == original


def test_restore_drill_rejects_unique_index_with_wrong_column(tmp_path):
    source = tmp_path / "users.db"
    _create_schema_db(source, USERS_REQUIRED_SCHEMA, admin_index=False)
    with sqlite3.connect(source) as conn:
        # The index has the expected name and is unique, but protects the wrong
        # column. The restore drill must not accept it as operation-id dedupe.
        conn.execute(
            "CREATE UNIQUE INDEX idx_admin_actions_operation_id "
            "ON admin_actions(admin_id)"
        )
    archive = _archive(source, tmp_path / "users-backup.db.gz")

    result = verify_database_backup(str(archive), "users")

    assert result["ok"] is False
    assert "missing_unique_index:admin_actions.operation_id" in result["errors"]


def test_restore_drill_refuses_report_path_that_would_overwrite_input_backup(tmp_path):
    source = tmp_path / "users.db"
    _create_schema_db(source, USERS_REQUIRED_SCHEMA, admin_index=True)
    archive = _archive(source, tmp_path / "users-backup.db.gz")
    original_archive = archive.read_bytes()

    with pytest.raises(SystemExit) as exc_info:
        main([
            "--users-backup", str(archive),
            "--json-output", str(archive),
        ])

    assert exc_info.value.code == 2
    assert archive.read_bytes() == original_archive


@pytest.mark.parametrize("alias_kind", ["symlink", "hardlink"])
def test_restore_drill_refuses_report_path_alias_of_input_backup(tmp_path, alias_kind):
    source = tmp_path / "users.db"
    _create_schema_db(source, USERS_REQUIRED_SCHEMA, admin_index=True)
    archive = _archive(source, tmp_path / "users-backup.db.gz")
    alias = tmp_path / f"report-alias-{alias_kind}.json"
    if alias_kind == "symlink":
        alias.symlink_to(archive)
    else:
        alias.hardlink_to(archive)
    original_archive = archive.read_bytes()

    with pytest.raises(SystemExit) as exc_info:
        main([
            "--users-backup", str(archive),
            "--json-output", str(alias),
        ])

    assert exc_info.value.code == 2
    assert archive.read_bytes() == original_archive


def test_restore_drill_writes_private_json_report_atomically(tmp_path):
    source = tmp_path / "users.db"
    _create_schema_db(source, USERS_REQUIRED_SCHEMA, admin_index=True)
    archive = _archive(source, tmp_path / "users-backup.db.gz")
    report_path = tmp_path / "reports" / "restore-report.json"

    assert main([
        "--users-backup", str(archive),
        "--json-output", str(report_path),
    ]) == 0

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["users"]["ok"] is True
    assert stat.S_IMODE(report_path.stat().st_mode) == 0o600
    assert list(report_path.parent.glob("*.tmp")) == []


def test_restore_drill_reports_missing_schema_column(tmp_path):
    broken_schema = {key: set(columns) for key, columns in USERS_REQUIRED_SCHEMA.items()}
    broken_schema["users"].remove("last_seen_at")
    source = tmp_path / "users.db"
    _create_schema_db(source, broken_schema, admin_index=True)
    archive = _archive(source, tmp_path / "users-backup.db.gz")

    result = verify_database_backup(str(archive), "users")

    assert result["ok"] is False
    assert any(item.startswith("missing_columns:users:last_seen_at") for item in result["errors"])


def test_restore_drill_rejects_non_gzip_input(tmp_path):
    archive = tmp_path / "not-gzip.db.gz"
    archive.write_bytes(b"not a gzip stream")

    with pytest.raises((OSError, EOFError)):
        verify_database_backup(str(archive), "users")


def test_restore_drill_enforces_uncompressed_size_limit(tmp_path):
    source = tmp_path / "large.db"
    _create_schema_db(source, USERS_REQUIRED_SCHEMA, admin_index=True)
    archive = _archive(source, tmp_path / "users-backup.db.gz")

    with pytest.raises(ValueError, match="size limit"):
        verify_database_backup(str(archive), "users", max_uncompressed_bytes=64)

@pytest.mark.asyncio
async def test_actual_application_schemas_survive_backup_and_restore_drill(tmp_path, monkeypatch):
    import shutil

    from bme_bot import config
    from bme_bot.db import app_connection, maintenance_repository
    from bme_bot.utils import db_backup

    users_db = tmp_path / "users.db"
    equipment_db = tmp_path / "medical_device.db"
    shutil.copy2(PROJECT_ROOT / "medical_device.db", equipment_db)

    monkeypatch.setattr(config, "USERS_DB_PATH", str(users_db))
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(equipment_db))

    # Exercise the application's own additive schema setup on isolated files.
    await app_connection.setup_users_database()
    await maintenance_repository.setup_tables()

    with sqlite3.connect(equipment_db) as conn:
        expected_information_rows = conn.execute(
            "SELECT COUNT(*) FROM information"
        ).fetchone()[0]

    users_archive = db_backup.create_backup(
        str(users_db), str(tmp_path / "users-backups"), keep=1,
    )
    equipment_archive = db_backup.create_backup(
        str(equipment_db), str(tmp_path / "equipment-backups"), keep=1,
        prefix="medical_device-",
    )

    users_result = verify_database_backup(users_archive, "users")
    equipment_result = verify_database_backup(equipment_archive, "equipment")

    assert users_result["ok"] is True, users_result["errors"]
    assert equipment_result["ok"] is True, equipment_result["errors"]
    assert users_result["quick_check"] == "ok"
    assert equipment_result["quick_check"] == "ok"
    assert users_result["row_counts"]["users"] == 0
    assert equipment_result["row_counts"]["information"] == expected_information_rows


def test_backup_rejects_recorded_migrations_with_missing_queue(tmp_path):
    source = tmp_path / "users.db"
    _create_schema_db(source, USERS_REQUIRED_SCHEMA, admin_index=True)
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE web_schema_migrations(version INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO web_schema_migrations VALUES(?)", [(1,), (2,), (3,), (4,)])
    result = verify_database_backup(str(_archive(source, tmp_path / "archive.gz")), "users")
    assert not result["ok"]
    assert "missing_table:web_deliveries" in result["errors"]
    assert "missing_table:web_bookmarks" in result["errors"]
    assert "web_deliveries" not in USERS_REQUIRED_SCHEMA
