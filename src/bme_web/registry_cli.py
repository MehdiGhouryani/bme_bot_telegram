"""Offline maintenance. Stop writers and use the users database only."""

import argparse
import asyncio
import json
import sqlite3

import aiosqlite

from studentsbme.infrastructure.migration_backup import snapshot
from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner, MigrationError
from studentsbme.registry.schema import MIGRATIONS
from studentsbme.registry.store import rotate
from studentsbme.registry.vault import SecretStoreError
from .settings import WebSettings


def maintain(settings, command, apply=False):
    path = settings.users_db_path.resolve()
    if path == settings.equipment_db_path.resolve() or (
        path.exists()
        and settings.equipment_db_path.exists()
        and path.samefile(settings.equipment_db_path)
    ):
        raise ValueError("separate databases required")
    if command == "migrate":
        backup = snapshot(path, ".registry-")
        runner = SQLiteMigrationRunner(
            lambda: aiosqlite.connect(path), MIGRATIONS, history_table="ai_registry_migrations"
        )
        return {"applied": asyncio.run(runner.apply_pending()), "backup": bool(backup)}
    if command != "rotate":
        raise ValueError("unknown command")
    backup = snapshot(path, ".registry-") if apply else None
    return {"count": rotate(path, apply=apply), "dry_run": not apply, "backup": bool(backup)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["migrate", "rotate"])
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(maintain(WebSettings.from_env(), args.command, args.apply)))
    except (sqlite3.Error, MigrationError, SecretStoreError, ValueError, OSError, RuntimeError):
        raise SystemExit("registry: verify database, backup and key versions") from None


if __name__ == "__main__":
    main()
