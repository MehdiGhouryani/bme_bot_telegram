# src/bme_web/migrate.py
#
# Run explicitly once during deployment, before starting bot/API workers:
# PYTHONPATH=src python -m bme_web.migrate
#
# This command is deliberately not called from FastAPI lifespan or bot startup.

from __future__ import annotations

import asyncio

import aiosqlite

from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner

from .migrations import WEB_AUTH_MIGRATIONS
from .settings import WebSettings


async def run_migrations(settings: WebSettings) -> tuple[int, ...]:
    users_db = settings.users_db_path.resolve()
    equipment_db = settings.equipment_db_path.resolve()
    if users_db == equipment_db:
        raise ValueError("users.db and medical_device.db must remain separate")

    def connection_factory():
        return aiosqlite.connect(str(users_db), timeout=10)

    runner = SQLiteMigrationRunner(
        connection_factory,
        WEB_AUTH_MIGRATIONS,
        history_table="web_schema_migrations",
    )
    return await runner.apply_pending()


def main() -> None:
    settings = WebSettings.from_env()
    applied = asyncio.run(run_migrations(settings))
    if applied:
        print("Applied web database migrations:", ", ".join(map(str, applied)))
    else:
        print("Web database schema is already up to date.")


if __name__ == "__main__":
    main()


__all__ = ["main", "run_migrations"]
