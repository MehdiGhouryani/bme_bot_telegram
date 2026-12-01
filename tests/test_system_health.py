import datetime
import os
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.utils import system_health  # noqa: E402


@pytest.fixture
def health_environment(tmp_path, monkeypatch):
    users_db = tmp_path / "users.db"
    equipment_db = tmp_path / "medical_device.db"

    with sqlite3.connect(users_db) as conn:
        conn.execute("CREATE TABLE sample (value TEXT)")
    with sqlite3.connect(equipment_db) as conn:
        conn.execute(
            """CREATE TABLE equipment_admin_operation_ledger (
                operation_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                audit_logged_at TEXT
            )"""
        )

    users_backups = tmp_path / "users-backups"
    equipment_backups = tmp_path / "equipment-backups"
    users_backups.mkdir()
    equipment_backups.mkdir()

    monkeypatch.setattr(config, "USERS_DB_PATH", str(users_db))
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(equipment_db))
    monkeypatch.setattr(config, "BACKUP_DIR", str(users_backups))
    monkeypatch.setattr(config, "EQUIPMENT_BACKUP_DIR", str(equipment_backups))
    monkeypatch.setattr(config, "BACKUP_ENABLED", True)
    monkeypatch.setattr(config, "EQUIPMENT_BACKUP_ENABLED", True)
    return users_db, equipment_db, users_backups, equipment_backups


@pytest.mark.asyncio
async def test_health_snapshot_checks_databases_backups_and_empty_outbox(health_environment):
    _, _, users_backups, equipment_backups = health_environment
    now = time.time()
    for path in (
        users_backups / "users-verified.db.gz",
        equipment_backups / "medical_device-verified.db.gz",
    ):
        path.write_bytes(b"placeholder for age-only check")
        os.utime(path, (now - 3600, now - 3600))

    snapshot = await system_health.collect_system_health(now=now)

    assert snapshot["users_db"]["status"] == "ok"
    assert snapshot["equipment_db"]["status"] == "ok"
    assert snapshot["users_backup"]["status"] == "ok"
    assert snapshot["equipment_backup"]["status"] == "ok"
    assert snapshot["equipment_audit_outbox"]["status"] == "ok"


@pytest.mark.asyncio
async def test_health_snapshot_flags_stale_backups_and_old_pending_audit(health_environment):
    _, equipment_db, users_backups, equipment_backups = health_environment
    now = time.time()
    old_mtime = now - (9 * 24 * 60 * 60)
    for path in (
        users_backups / "users-old.db.gz",
        equipment_backups / "medical_device-old.db.gz",
    ):
        path.write_bytes(b"placeholder")
        os.utime(path, (old_mtime, old_mtime))

    old_timestamp = (
        datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=2)
    ).strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(equipment_db) as conn:
        conn.execute(
            "INSERT INTO equipment_admin_operation_ledger "
            "(operation_id, created_at, audit_logged_at) VALUES (?, ?, NULL)",
            ("stuck-operation", old_timestamp),
        )

    snapshot = await system_health.collect_system_health(now=now)

    assert snapshot["users_backup"]["status"] == "stale"
    assert snapshot["equipment_backup"]["status"] == "stale"
    assert snapshot["equipment_audit_outbox"]["status"] == "stale"
    assert "1 audit operation" in snapshot["equipment_audit_outbox"]["detail"]


@pytest.mark.asyncio
async def test_health_check_alerts_only_on_state_transitions(monkeypatch):
    system_health._LAST_REPORTED_STATUS.clear()
    degraded = {"users_db": {"status": "stale", "detail": "backup too old"}}
    collect = AsyncMock(return_value=degraded)
    alert = AsyncMock()
    monkeypatch.setattr(system_health, "collect_system_health", collect)
    monkeypatch.setattr(system_health.error_reporting, "report_service_issue", alert)
    context = SimpleNamespace()

    await system_health.run_system_health_check(context)
    await system_health.run_system_health_check(context)
    assert alert.await_count == 1

    collect.return_value = {"users_db": {"status": "ok", "detail": "database healthy"}}
    await system_health.run_system_health_check(context)
    assert alert.await_count == 1

    collect.return_value = degraded
    await system_health.run_system_health_check(context)
    assert alert.await_count == 2
