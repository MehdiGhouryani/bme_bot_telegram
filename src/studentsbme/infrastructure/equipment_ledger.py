"""Transactional equipment operation ledger shared by adapters."""

import hashlib
import json
from datetime import datetime, timezone
from typing import Any


class OperationIdConflictError(ValueError):
    """The same operation_id was reused for a different mutation payload."""


_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS equipment_admin_operation_ledger (
    operation_id TEXT PRIMARY KEY,
    operation_type TEXT NOT NULL,
    target TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    admin_id INTEGER NOT NULL,
    audit_action TEXT NOT NULL,
    audit_target TEXT,
    created_at TEXT NOT NULL,
    audit_logged_at TEXT
)
"""


def _payload_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def ensure_operation_ledger(conn) -> None:
    await conn.execute(_CREATE_TABLE_SQL)
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_equipment_admin_ledger_pending "
        "ON equipment_admin_operation_ledger(audit_logged_at, created_at)"
    )


async def register_operation(
    conn,
    *,
    operation_id: str,
    operation_type: str,
    target: str,
    payload: Any,
    admin_id: int,
    audit_action: str,
    audit_target: str | None,
) -> bool:
    """Register a mutation inside the caller's open write transaction.

    Returns True for a new operation. Returns False for the exact same
    operation already committed. Reusing an ID for a different payload is a
    hard conflict instead of silently treating unrelated work as complete.
    """
    operation_id = str(operation_id).strip()
    if not operation_id or len(operation_id) > 128:
        raise ValueError("operation_id must contain 1..128 characters")

    digest = _payload_hash(payload)
    await ensure_operation_ledger(conn)
    async with conn.execute(
        "SELECT operation_type, target, payload_hash "
        "FROM equipment_admin_operation_ledger WHERE operation_id = ?",
        (operation_id,),
    ) as cursor:
        existing = await cursor.fetchone()

    if existing is not None:
        if existing != (operation_type, target, digest):
            raise OperationIdConflictError(
                f"operation_id {operation_id!r} was reused with a different payload"
            )
        return False

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    await conn.execute(
        "INSERT INTO equipment_admin_operation_ledger "
        "(operation_id, operation_type, target, payload_hash, admin_id, "
        " audit_action, audit_target, created_at, audit_logged_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
        (
            operation_id,
            operation_type,
            target,
            digest,
            admin_id,
            audit_action,
            audit_target,
            timestamp,
        ),
    )
    return True
