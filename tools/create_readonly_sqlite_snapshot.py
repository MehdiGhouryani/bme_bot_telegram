#!/usr/bin/env python3
"""Create a consistent SQLite snapshot without opening the source for writes.

The source is opened with mode=ro. Only the new destination path is created.
This is intended for a controlled, read-only VPS comparison workflow.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from urllib.parse import quote


def create_readonly_snapshot(source_path: str, destination_path: str) -> Path:
    source = Path(source_path).expanduser().resolve()
    destination = Path(destination_path).expanduser().resolve()

    if not source.is_file():
        raise FileNotFoundError("source SQLite database does not exist")
    if source == destination:
        raise ValueError("source and destination must be different files")

    destination.parent.mkdir(parents=True, exist_ok=True)
    # O_EXCL prevents accidentally replacing an earlier snapshot or following
    # a pre-existing symlink. The snapshot file is private to the current user.
    descriptor = os.open(
        destination,
        os.O_CREAT | os.O_EXCL | os.O_WRONLY,
        0o600,
    )
    os.close(descriptor)

    source_conn = None
    destination_conn = None
    try:
        source_uri = f"file:{quote(str(source), safe='/')}?mode=ro"
        source_conn = sqlite3.connect(source_uri, uri=True, timeout=30)
        destination_conn = sqlite3.connect(str(destination), timeout=30)
        source_conn.backup(destination_conn, pages=256, sleep=0.1)
        result = destination_conn.execute("PRAGMA quick_check").fetchone()
        if not result or str(result[0]).lower() != "ok":
            raise RuntimeError("snapshot SQLite quick_check failed")
        destination_conn.commit()
        destination_conn.close()
        destination_conn = None
        source_conn.close()
        source_conn = None

        # Flush the completed snapshot before reporting success.
        with destination.open("r+b") as snapshot_file:
            os.fsync(snapshot_file.fileno())
        return destination
    except Exception:
        if destination_conn is not None:
            destination_conn.close()
        if source_conn is not None:
            source_conn.close()
        try:
            destination.unlink()
        except FileNotFoundError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create a consistent SQLite snapshot while opening the source read-only."
    )
    parser.add_argument("source_db", help="Existing SQLite source database (never modified)")
    parser.add_argument("destination_snapshot", help="New snapshot path; must not already exist")
    args = parser.parse_args(argv)

    try:
        snapshot = create_readonly_snapshot(args.source_db, args.destination_snapshot)
    except Exception as exc:
        print(f"Snapshot failed: {type(exc).__name__}", file=sys.stderr)
        return 2

    print(f"Snapshot created and quick_check passed: {snapshot}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
