import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import (  # noqa: E402
    admin_actions_repository,
    app_connection,
    equipment_operation_ledger,
    equipment_repository,
    maintenance_repository,
)


@pytest.fixture
def operation_databases(tmp_path, monkeypatch):
    equipment_db = tmp_path / "medical_device.db"
    users_db = tmp_path / "users.db"

    conn = sqlite3.connect(equipment_db)
    conn.execute(
        """CREATE TABLE information (
            name TEXT, definition TEXT, photo TEXT, types TEXT, structure TEXT,
            operation TEXT, related_technologies TEXT, advantages_disadvantages TEXT, safety TEXT
        )"""
    )
    conn.execute("INSERT INTO information (name, structure) VALUES (?, ?)", ("xray", "ساختار قدیمی"))
    conn.execute(
        """CREATE TABLE device_maintenance_status (
            device_name TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0
        )"""
    )
    conn.execute(
        """CREATE TABLE device_maintenance_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT, device_name TEXT NOT NULL, item_key TEXT NOT NULL,
            content_type TEXT NOT NULL, text_content TEXT, file_id TEXT,
            display_order INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )"""
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(equipment_db))
    monkeypatch.setattr(config, "USERS_DB_PATH", str(users_db))
    return equipment_db, users_db


@pytest.mark.asyncio
async def test_equipment_mutation_is_idempotent_for_same_operation_id(operation_databases):
    await app_connection.setup_users_database()

    first = await equipment_repository.update_action_text(
        "xray", "structure", "ساختار تازه",
        operation_id="equipment-edit-001", admin_id=42,
    )
    replay = await equipment_repository.update_action_text(
        "xray", "structure", "ساختار تازه",
        operation_id="equipment-edit-001", admin_id=42,
    )

    assert first is True
    assert replay is False
    assert await equipment_repository.get_action_text("xray", "structure") == "ساختار تازه"
    pending = await equipment_operation_ledger.get_pending_audit_operations()
    assert [row["operation_id"] for row in pending] == ["equipment-edit-001"]


@pytest.mark.asyncio
async def test_reusing_operation_id_with_different_payload_is_rejected(operation_databases):
    await app_connection.setup_users_database()
    await equipment_repository.update_action_text(
        "xray", "structure", "ساختار یک",
        operation_id="equipment-edit-conflict", admin_id=42,
    )

    with pytest.raises(equipment_operation_ledger.OperationIdConflictError):
        await equipment_repository.update_action_text(
            "xray", "structure", "ساختار دو",
            operation_id="equipment-edit-conflict", admin_id=42,
        )

    assert await equipment_repository.get_action_text("xray", "structure") == "ساختار یک"


@pytest.mark.asyncio
async def test_audit_outbox_recovers_after_users_database_is_temporarily_unavailable(
    operation_databases, monkeypatch, tmp_path,
):
    equipment_db, users_db = operation_databases
    await app_connection.setup_users_database()

    await equipment_repository.update_action_text(
        "xray", "structure", "ذخیره‌شده",
        operation_id="equipment-edit-recovery", admin_id=42,
    )

    # Simulate the second database being unavailable after the equipment
    # transaction committed. The operation must remain in the durable outbox.
    broken_users_db = tmp_path / "missing-dir" / "users.db"
    monkeypatch.setattr(config, "USERS_DB_PATH", str(broken_users_db))
    first_flush = await equipment_operation_ledger.flush_pending_admin_audits()
    assert first_flush == {"logged": 0, "pending": 1}
    assert await equipment_repository.get_action_text("xray", "structure") == "ذخیره‌شده"

    monkeypatch.setattr(config, "USERS_DB_PATH", str(users_db))
    recovered = await equipment_operation_ledger.flush_pending_admin_audits()
    replay = await equipment_operation_ledger.flush_pending_admin_audits()

    assert recovered == {"logged": 1, "pending": 0}
    assert replay == {"logged": 0, "pending": 0}
    actions = await admin_actions_repository.get_recent_actions()
    assert len(actions) == 1
    assert actions[0]["action"] == "edit_equipment_field"
    assert actions[0]["target"] == "xray:structure"


@pytest.mark.asyncio
async def test_maintenance_add_and_clear_are_idempotent(operation_databases):
    await app_connection.setup_users_database()

    first_add = await maintenance_repository.add_item(
        "xray", "common_failures", "text", "متن", None,
        operation_id="maintenance-add-001", admin_id=42,
    )
    replay_add = await maintenance_repository.add_item(
        "xray", "common_failures", "text", "متن", None,
        operation_id="maintenance-add-001", admin_id=42,
    )
    assert first_add is True
    assert replay_add is False
    assert await maintenance_repository.get_items("xray", "common_failures") == [
        ("text", "متن", None)
    ]

    first_clear = await maintenance_repository.clear_item(
        "xray", "common_failures",
        operation_id="maintenance-clear-001", admin_id=42,
    )
    replay_clear = await maintenance_repository.clear_item(
        "xray", "common_failures",
        operation_id="maintenance-clear-001", admin_id=42,
    )
    assert first_clear is True
    assert replay_clear is False
    assert await maintenance_repository.get_items("xray", "common_failures") == []


@pytest.mark.asyncio
async def test_set_maintenance_enabled_replay_does_not_flip_state(operation_databases):
    await app_connection.setup_users_database()

    first = await maintenance_repository.set_enabled(
        "xray", True, operation_id="maintenance-enabled-001", admin_id=42,
    )
    replay = await maintenance_repository.set_enabled(
        "xray", True, operation_id="maintenance-enabled-001", admin_id=42,
    )

    assert first is True
    assert replay is False
    assert await maintenance_repository.is_enabled("xray") is True


@pytest.mark.asyncio
async def test_admin_action_operation_id_unique_after_schema_upgrade(operation_databases):
    await app_connection.setup_users_database()

    first = await admin_actions_repository.log_action(
        42, "edit_equipment_field", target="xray:structure", operation_id="audit-001",
    )
    replay = await admin_actions_repository.log_action(
        42, "edit_equipment_field", target="xray:structure", operation_id="audit-001",
    )

    assert first is True
    assert replay is False
    assert len(await admin_actions_repository.get_recent_actions()) == 1



@pytest.mark.asyncio
async def test_outbox_replay_does_not_duplicate_audit_if_crash_happens_before_marking(
    operation_databases, monkeypatch,
):
    await app_connection.setup_users_database()
    await equipment_repository.update_action_text(
        "xray", "structure", "تغییر ثبت‌شده",
        operation_id="equipment-edit-mark-recovery", admin_id=42,
    )

    real_mark = equipment_operation_ledger.mark_audit_operation_logged

    async def simulated_crash(_operation_id):
        raise RuntimeError("simulated process failure after audit insert")

    monkeypatch.setattr(
        equipment_operation_ledger, "mark_audit_operation_logged", simulated_crash,
    )
    first = await equipment_operation_ledger.flush_pending_admin_audits()
    assert first == {"logged": 0, "pending": 1}
    assert len(await admin_actions_repository.get_recent_actions()) == 1

    monkeypatch.setattr(
        equipment_operation_ledger, "mark_audit_operation_logged", real_mark,
    )
    recovered = await equipment_operation_ledger.flush_pending_admin_audits()

    assert recovered == {"logged": 1, "pending": 0}
    assert len(await admin_actions_repository.get_recent_actions()) == 1
