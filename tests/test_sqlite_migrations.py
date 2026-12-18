# tests/test_sqlite_migrations.py

import ast
import sqlite3
import sys
from pathlib import Path

import aiosqlite
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_web.migrate import run_migrations
from bme_web.migrations import WEB_AUTH_MIGRATIONS
from bme_web.settings import WebSettings
from studentsbme.infrastructure.sqlite_migrations import (
    Migration,
    MigrationError,
    SQLiteMigrationRunner,
)


def make_runner(db_path, migrations=WEB_AUTH_MIGRATIONS):
    return SQLiteMigrationRunner(
        lambda: aiosqlite.connect(db_path, timeout=10),
        migrations,
        history_table="web_schema_migrations",
    )


@pytest.mark.asyncio
async def test_web_auth_migration_applies_once_and_creates_expected_tables(tmp_path):
    db_path = tmp_path / "users.db"
    runner = make_runner(db_path)

    assert await runner.apply_pending() == (1, 2, 3, 4, 5)
    assert await runner.apply_pending() == ()

    connection = sqlite3.connect(db_path)
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    migrations = connection.execute(
        "SELECT version, name FROM web_schema_migrations ORDER BY version"
    ).fetchall()
    request_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(web_auth_requests)")
    }
    session_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(web_sessions)")
    }
    connection.close()

    assert {"web_schema_migrations", "web_auth_requests", "web_sessions"} <= tables
    assert migrations == [(1, "web_auth_links_and_sessions"), (2, "telegram_mini_app_identity"),
                          (3, "account_equipment_bookmarks"), (4, "durable_web_broadcasts"),
                          (5, "maintenance_media_staging")]
    assert {
        "request_id_hash", "token_hash", "created_at", "expires_at",
        "consumed_at", "linked_user_id", "completed_at",
    } <= request_columns
    assert {
        "session_hash", "user_id", "created_at", "expires_at",
        "last_seen_at", "revoked_at",
    } <= session_columns


@pytest.mark.asyncio
async def test_failed_migration_rolls_back_schema_and_version_record(tmp_path):
    db_path = tmp_path / "rollback.db"
    runner = make_runner(
        db_path,
        (
            Migration(
                1,
                "broken_migration",
                (
                    "CREATE TABLE should_rollback (id INTEGER PRIMARY KEY)",
                    "THIS IS NOT VALID SQL",
                ),
            ),
        ),
    )

    with pytest.raises(sqlite3.OperationalError):
        await runner.apply_pending()

    connection = sqlite3.connect(db_path)
    table = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='should_rollback'"
    ).fetchone()
    versions = connection.execute("SELECT COUNT(*) FROM web_schema_migrations").fetchone()[0]
    connection.close()

    assert table is None
    assert versions == 0


@pytest.mark.asyncio
async def test_runner_rejects_migration_name_drift(tmp_path):
    db_path = tmp_path / "drift.db"
    await make_runner(
        db_path,
        (Migration(1, "original", ("CREATE TABLE sample (id INTEGER)",)),),
    ).apply_pending()

    runner = make_runner(
        db_path,
        (Migration(1, "renamed", ("CREATE TABLE sample (id INTEGER)",)),),
    )
    with pytest.raises(MigrationError, match="name mismatch"):
        await runner.apply_pending()


@pytest.mark.asyncio
async def test_runner_rejects_gapped_migration_history(tmp_path):
    db_path = tmp_path / "gap.db"
    connection = sqlite3.connect(db_path)
    connection.execute(
        """CREATE TABLE web_schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )"""
    )
    connection.executemany(
        "INSERT INTO web_schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
        [(1, "one", "2026-01-01 00:00:00"), (3, "three", "2026-01-03 00:00:00")],
    )
    connection.commit()
    connection.close()

    migrations = (
        Migration(1, "one", ("CREATE TABLE one (id INTEGER)",)),
        Migration(2, "two", ("CREATE TABLE two (id INTEGER)",)),
        Migration(3, "three", ("CREATE TABLE three (id INTEGER)",)),
    )
    with pytest.raises(MigrationError, match="version gap"):
        await make_runner(db_path, migrations).apply_pending()


def test_runner_rejects_non_contiguous_registered_versions():
    with pytest.raises(ValueError, match="contiguous"):
        SQLiteMigrationRunner(
            lambda: None,
            (
                Migration(1, "one", ("SELECT 1",)),
                Migration(3, "three", ("SELECT 3",)),
            ),
        )


@pytest.mark.asyncio
async def test_deploy_command_migrates_only_users_database(tmp_path):
    settings = WebSettings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        equipment_db_path=tmp_path / "medical_device.db",
        users_db_path=tmp_path / "users.db",
        docs_enabled=False,
    )

    assert await run_migrations(settings) == (1, 2, 3, 4, 5)
    assert settings.users_db_path.exists()
    assert not settings.equipment_db_path.exists()


@pytest.mark.asyncio
async def test_deploy_command_rejects_database_path_aliasing(tmp_path):
    shared_path = tmp_path / "same.db"
    settings = WebSettings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        equipment_db_path=shared_path,
        users_db_path=shared_path,
        docs_enabled=False,
    )

    with pytest.raises(ValueError, match="must remain separate"):
        await run_migrations(settings)


def test_migration_runner_has_no_bot_or_web_framework_imports():
    source = (
        PROJECT_ROOT / "src" / "studentsbme" / "infrastructure" / "sqlite_migrations.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)

    forbidden_roots = {"bme_bot", "telegram", "fastapi", "starlette"}
    assert not any(
        module.split(".", 1)[0] in forbidden_roots
        for module in imported_modules
    )
