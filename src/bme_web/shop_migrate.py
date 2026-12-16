"""Offline only, after stopping writers: python -m bme_web.shop_migrate."""

import asyncio
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import aiosqlite

from studentsbme.infrastructure.shop import MIGRATIONS
from studentsbme.infrastructure.sqlite_migrations import SQLiteMigrationRunner
from .settings import WebSettings


async def migrate(settings):
    path = settings.users_db_path.resolve()
    if path == settings.equipment_db_path.resolve():
        raise ValueError("separate databases required")
    backup = None
    if path.exists():
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".shop-", suffix=".bak", delete=False
        ) as file:
            backup = Path(file.name)
        with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(backup)) as target:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("backup failed")
    runner = SQLiteMigrationRunner(
        lambda: aiosqlite.connect(path), MIGRATIONS, history_table="shop_schema_migrations"
    )
    return await runner.apply_pending(), backup


if __name__ == "__main__":
    print(asyncio.run(migrate(WebSettings.from_env())))
