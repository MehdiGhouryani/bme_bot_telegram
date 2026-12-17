"""Offline only, after stopping writers: python -m bme_web.shop_migrate."""

import asyncio
from studentsbme.infrastructure.migration_backup import snapshot

import aiosqlite

from studentsbme.infrastructure.shop import MIGRATIONS
from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner
from .settings import WebSettings


async def migrate(settings):
    path = settings.users_db_path.resolve()
    if path == settings.equipment_db_path.resolve():
        raise ValueError("separate databases required")
    backup = snapshot(path, ".shop-")
    runner = SQLiteMigrationRunner(
        lambda: aiosqlite.connect(path), MIGRATIONS, history_table="shop_schema_migrations"
    )
    return await runner.apply_pending(), backup


if __name__ == "__main__":
    print(asyncio.run(migrate(WebSettings.from_env())))
