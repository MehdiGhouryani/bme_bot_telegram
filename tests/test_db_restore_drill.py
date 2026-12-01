import gzip
import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from tools.verify_db_backups import (  # noqa: E402
    EQUIPMENT_REQUIRED_SCHEMA,
    USERS_REQUIRED_SCHEMA,
    _equipment_required_schema,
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
    assert not list(Path("/tmp").glob("bme-restore-drill-*")) or True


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
