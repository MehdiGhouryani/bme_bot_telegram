"""Durable idempotency ledger and audit outbox for equipment mutations.

The equipment data and its outbox row are committed in the same SQLite
transaction. The separate users.db audit row is written afterwards with the
same operation_id under a unique index. If the process stops between those
steps, the pending outbox row is replayed on the next startup without
duplicating the admin audit record.
"""
from __future__ import annotations

import hashlib
import json
import os
from urllib.parse import quote

import aiosqlite
import logging
from datetime import datetime, timezone
from typing import Any

from . import equipment_connection
from .. import config

logger = logging.getLogger(__name__)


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
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str,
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
            operation_id, operation_type, target, digest, admin_id,
            audit_action, audit_target, timestamp,
        ),
    )
    return True


async def operation_exists(operation_id: str) -> bool:
    """Return whether an operation ID was committed, for stale-vs-replay UI handling."""
    operation_id = str(operation_id).strip()
    if not operation_id or len(operation_id) > 128:
        return False
    async with equipment_connection.get_connection() as conn:
        await ensure_operation_ledger(conn)
        async with conn.execute(
            "SELECT 1 FROM equipment_admin_operation_ledger WHERE operation_id = ?",
            (operation_id,),
        ) as cursor:
            exists = await cursor.fetchone() is not None
        await conn.commit()
    return exists


async def get_pending_audit_operations(limit: int = 100) -> list[dict]:
    async with equipment_connection.get_connection() as conn:
        await ensure_operation_ledger(conn)
        async with conn.execute(
            "SELECT operation_id, admin_id, audit_action, audit_target "
            "FROM equipment_admin_operation_ledger "
            "WHERE audit_logged_at IS NULL ORDER BY created_at, operation_id LIMIT ?",
            (max(1, min(int(limit), 1000)),),
        ) as cursor:
            rows = await cursor.fetchall()
        await conn.commit()

    return [
        {
            "operation_id": row[0],
            "admin_id": row[1],
            "action": row[2],
            "target": row[3],
        }
        for row in rows
    ]


async def mark_audit_operation_logged(operation_id: str) -> None:
    async with equipment_connection.get_connection() as conn:
        await conn.execute(
            "UPDATE equipment_admin_operation_ledger "
            "SET audit_logged_at = ? WHERE operation_id = ? AND audit_logged_at IS NULL",
            (
                datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                operation_id,
            ),
        )
        await conn.commit()


async def get_audit_outbox_health() -> dict[str, int | float | str | None]:
    """Read pending count and oldest age without creating/migrating any table."""
    absolute_path = os.path.abspath(config.EQUIPMENT_DB_PATH)
    uri = f"file:{quote(absolute_path, safe='/')}?mode=ro"
    conn = await aiosqlite.connect(uri, uri=True, timeout=5)
    try:
        await conn.execute("PRAGMA query_only = ON")
        async with conn.execute(
            "SELECT COUNT(*), MIN(created_at) FROM equipment_admin_operation_ledger "
            "WHERE audit_logged_at IS NULL"
        ) as cursor:
            row = await cursor.fetchone()
    finally:
        await conn.close()

    pending_count = int(row[0] or 0) if row else 0
    oldest_created_at = row[1] if row and row[1] else None
    oldest_age_seconds = None
    if oldest_created_at:
        try:
            oldest = datetime.fromisoformat(oldest_created_at)
            if oldest.tzinfo is None:
                oldest = oldest.replace(tzinfo=timezone.utc)
            oldest_age_seconds = max(
                0.0, (datetime.now(timezone.utc) - oldest.astimezone(timezone.utc)).total_seconds(),
            )
        except (TypeError, ValueError):
            oldest_age_seconds = None

    return {
        "pending_count": pending_count,
        "oldest_created_at": oldest_created_at,
        "oldest_age_seconds": oldest_age_seconds,
    }


async def flush_pending_admin_audits(*, limit: int = 100) -> dict[str, int]:
    """Replay the outbox into users.db; unique operation_id prevents duplicates."""
    # Local import avoids a module cycle: admin_actions_repository only depends
    # on app_connection and does not know about the equipment ledger.
    from . import admin_actions_repository

    try:
        pending = await get_pending_audit_operations(limit=limit)
    except Exception:
        logger.exception("Could not read pending equipment admin audit operations")
        return {"logged": 0, "pending": -1}

    logged = 0
    failed = 0
    for operation in pending:
        try:
            await admin_actions_repository.log_action(
                operation["admin_id"],
                operation["action"],
                target=operation["target"],
                operation_id=operation["operation_id"],
            )
            # If marking fails after the users.db commit, replay is safe:
            # admin_actions.operation_id has a UNIQUE index.
            await mark_audit_operation_logged(operation["operation_id"])
            logged += 1
        except Exception as exc:
            failed += 1
            logger.exception(
                "Admin audit outbox item remains pending operation_id=%s error_type=%s",
                operation["operation_id"], type(exc).__name__,
            )

    try:
        remaining = await get_audit_outbox_health()
        pending_count = int(remaining["pending_count"])
    except Exception:
        # Preserve the bounded-batch failure signal if the summary query is unavailable.
        pending_count = failed

    return {"logged": logged, "pending": pending_count}
