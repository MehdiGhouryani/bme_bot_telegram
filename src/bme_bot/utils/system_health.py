"""Read-only operational health checks for databases, backups, and audit recovery."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from urllib.parse import quote

import aiosqlite

from .. import config
from ..db.equipment_operation_ledger import get_audit_outbox_health
from . import error_reporting

logger = logging.getLogger(__name__)

_BACKUP_STALE_SECONDS = 8 * 24 * 60 * 60
_OUTBOX_STALE_SECONDS = 30 * 60
_ALERT_STATUSES = {"missing", "stale", "corrupt", "unavailable"}
_LAST_REPORTED_STATUS: dict[str, str] = {}


def _status(state: str, detail: str) -> dict[str, str]:
    return {"status": state, "detail": detail}


async def _sqlite_health(label: str, db_path: str) -> dict[str, str]:
    """Run quick_check through a query-only SQLite connection; never create or migrate a DB."""
    if not os.path.isfile(db_path):
        return _status("missing", f"{label} database file is missing")

    absolute_path = os.path.abspath(db_path)
    uri = f"file:{quote(absolute_path, safe='/')}?mode=ro"
    conn = None
    try:
        conn = await aiosqlite.connect(uri, uri=True, timeout=5)
        await conn.execute("PRAGMA query_only = ON")
        async with conn.execute("PRAGMA quick_check") as cursor:
            rows = await cursor.fetchall()
        if rows and all(str(row[0]).lower() == "ok" for row in rows):
            return _status("ok", f"{label} SQLite quick_check passed")
        return _status("corrupt", f"{label} SQLite quick_check reported {len(rows)} finding(s)")
    except Exception as exc:
        return _status("unavailable", f"{label} SQLite check failed ({type(exc).__name__})")
    finally:
        if conn is not None:
            await conn.close()


def _backup_health(directory: str, prefix: str, enabled: bool, now: float) -> dict[str, str]:
    if not enabled:
        return _status("disabled", "automatic backup is disabled by configuration")
    try:
        files = [
            path for path in Path(directory).glob(f"{prefix}*.db.gz")
            if path.is_file()
        ]
        if not files:
            return _status("missing", f"no {prefix} database backup was found")
        latest = max(files, key=lambda path: path.stat().st_mtime)
        age_seconds = max(0.0, now - latest.stat().st_mtime)
    except Exception as exc:
        return _status("unavailable", f"backup directory check failed ({type(exc).__name__})")

    age_hours = age_seconds / 3600
    if age_seconds > _BACKUP_STALE_SECONDS:
        return _status("stale", f"latest {prefix} backup is {age_hours:.1f} hours old")
    return _status("ok", f"latest {prefix} backup is {age_hours:.1f} hours old")


async def collect_system_health(*, now: float | None = None) -> dict[str, dict[str, str]]:
    """Collect lightweight, read-only status for each persistence boundary."""
    current_time = time.time() if now is None else float(now)
    snapshot = {
        "users_db": await _sqlite_health("users.db", config.USERS_DB_PATH),
        "equipment_db": await _sqlite_health("medical_device.db", config.EQUIPMENT_DB_PATH),
        "users_backup": _backup_health(config.BACKUP_DIR, "users-", config.BACKUP_ENABLED, current_time),
        "equipment_backup": _backup_health(
            config.EQUIPMENT_BACKUP_DIR, "medical_device-",
            config.EQUIPMENT_BACKUP_ENABLED, current_time,
        ),
    }

    if snapshot["equipment_db"]["status"] != "ok":
        snapshot["equipment_audit_outbox"] = _status(
            "blocked", "audit outbox check skipped because the equipment database is unavailable",
        )
    else:
        try:
            outbox = await get_audit_outbox_health()
            count = outbox["pending_count"]
            age = outbox["oldest_age_seconds"]
            if count == 0:
                snapshot["equipment_audit_outbox"] = _status("ok", "equipment audit outbox is empty")
            elif age is None:
                snapshot["equipment_audit_outbox"] = _status(
                    "pending", f"{count} audit operation(s) are pending; oldest age is unknown",
                )
            elif age > _OUTBOX_STALE_SECONDS:
                snapshot["equipment_audit_outbox"] = _status(
                    "stale", f"{count} audit operation(s) pending; oldest is {age / 60:.1f} minutes old",
                )
            else:
                snapshot["equipment_audit_outbox"] = _status(
                    "pending", f"{count} audit operation(s) pending; oldest is {age / 60:.1f} minutes old",
                )
        except Exception as exc:
            snapshot["equipment_audit_outbox"] = _status(
                "unavailable", f"equipment audit outbox check failed ({type(exc).__name__})",
            )

    return snapshot


async def run_system_health_check(context) -> None:
    """Log a compact snapshot and alert admins only when a component degrades/recovers."""
    try:
        snapshot = await collect_system_health()
    except Exception:
        logger.exception("system_health_snapshot_failed")
        return

    summary = " ".join(f"{name}={item['status']}" for name, item in sorted(snapshot.items()))
    logger.info("system_health_snapshot %s", summary)

    for name, item in snapshot.items():
        state = item["status"]
        previous = _LAST_REPORTED_STATUS.get(name)
        _LAST_REPORTED_STATUS[name] = state

        if state in _ALERT_STATUSES and previous != state:
            try:
                await error_reporting.report_service_issue(
                    context, item["detail"], context_label=f"health.{name}",
                )
            except Exception:
                logger.exception("system_health_alert_failed component=%s", name)
        elif previous in _ALERT_STATUSES and state not in _ALERT_STATUSES:
            logger.info(
                "system_health_recovered component=%s previous=%s current=%s",
                name, previous, state,
            )
