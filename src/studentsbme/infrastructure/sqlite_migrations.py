# src/studentsbme/infrastructure/sqlite_migrations.py
#
# Explicit, deploy-time SQLite migrations. The runner is never called from
# bot/API startup, preventing two processes from racing schema changes.

from __future__ import annotations

from dataclasses import dataclass
import re
from datetime import datetime, timezone
from typing import Any, Callable, Iterable


class MigrationError(RuntimeError):
    """The migration history is inconsistent with the registered migration set."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


class SQLiteMigrationRunner:
    def __init__(
        self,
        connection_factory: Callable[[], Any],
        migrations: Iterable[Migration],
        *,
        history_table: str = "schema_migrations",
    ):
        ordered = tuple(sorted(migrations, key=lambda item: item.version))
        versions = [migration.version for migration in ordered]
        if versions != list(range(1, len(versions) + 1)):
            raise ValueError("migration versions must be unique and contiguous from 1")
        for migration in ordered:
            if type(migration.version) is not int or migration.version < 1:
                raise ValueError("migration version must be a positive integer")
            if not isinstance(migration.name, str) or not migration.name.strip():
                raise ValueError("migration name must be a non-empty string")
            if not migration.statements or any(
                not isinstance(statement, str) or not statement.strip()
                for statement in migration.statements
            ):
                raise ValueError("each migration must contain non-empty SQL statements")
        if not isinstance(history_table, str) or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", history_table
        ):
            raise ValueError("history_table must be a safe SQLite identifier")
        self._connection_factory = connection_factory
        self._migrations = ordered
        self._history_table = f'"{history_table}"'

    async def apply_pending(self) -> tuple[int, ...]:
        """Apply every pending migration in one BEGIN IMMEDIATE transaction."""
        async with self._connection_factory() as connection:
            async with connection.execute("PRAGMA busy_timeout = 10000") as cursor:
                await cursor.fetchone()
            async with connection.execute("PRAGMA foreign_keys = ON") as cursor:
                await cursor.fetchone()
            async with connection.execute("PRAGMA journal_mode = WAL") as cursor:
                await cursor.fetchone()

            await connection.execute(
                f"""CREATE TABLE IF NOT EXISTS {self._history_table} (
                    version INTEGER PRIMARY KEY CHECK (version > 0),
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                )"""
            )
            await connection.commit()

            await connection.execute("BEGIN IMMEDIATE")
            try:
                async with connection.execute(
                    f"SELECT version, name FROM {self._history_table} ORDER BY version"
                ) as cursor:
                    history = await cursor.fetchall()
                applied_versions = [int(row[0]) for row in history]
                current_version = applied_versions[-1] if applied_versions else 0
                latest_registered = len(self._migrations)
                if applied_versions != list(range(1, current_version + 1)):
                    raise MigrationError("database migration history contains a version gap")
                if current_version > latest_registered:
                    raise MigrationError(
                        "database schema is newer than the registered migration set"
                    )
                for version, name in history:
                    expected_name = self._migrations[int(version) - 1].name
                    if name != expected_name:
                        raise MigrationError(
                            f"migration name mismatch for version {version}"
                        )

                applied: list[int] = []
                for migration in self._migrations:
                    if migration.version <= current_version:
                        continue
                    if migration.version != current_version + 1:
                        raise MigrationError(
                            f"missing migration after version {current_version}"
                        )

                    for statement in migration.statements:
                        async with connection.execute(statement):
                            pass

                    applied_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                    await connection.execute(
                        f"INSERT INTO {self._history_table} (version, name, applied_at) "
                        "VALUES (?, ?, ?)",
                        (migration.version, migration.name, applied_at),
                    )
                    current_version = migration.version
                    applied.append(migration.version)

                await connection.commit()
                return tuple(applied)
            except Exception:
                await connection.rollback()
                raise


__all__ = ["Migration", "MigrationError", "SQLiteMigrationRunner"]
