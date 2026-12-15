"""Apply reviewed equipment rewrite dictionaries to a copy of medical_device.db."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIELDS = (
    "types",
    "definition",
    "structure",
    "operation",
    "related_technologies",
    "advantages_disadvantages",
    "safety",
)


def _rewrite_value(path: Path) -> dict[str, str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    assignments = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "REWRITE"
            for target in node.targets
        ):
            assignments.append(node.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "REWRITE":
            assignments.append(node.value)
    if len(assignments) != 1:
        raise ValueError(f"{path.name}: expected one literal REWRITE assignment")
    try:
        value = ast.literal_eval(assignments[0])
    except (ValueError, TypeError, SyntaxError) as exc:
        raise ValueError(f"{path.name}: REWRITE must be a literal dictionary") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path.name}: REWRITE must be a dictionary")
    missing = sorted(set(FIELDS) - set(value))
    invalid = sorted(key for key in FIELDS if not isinstance(value.get(key), str) or not value[key].strip())
    if missing or invalid:
        raise ValueError(f"{path.name}: missing={missing}, empty_or_non_text={invalid}")
    return value


def _stable(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        payload = bytes(value)
        return {"bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
    return value


def _table_fingerprints(connection: sqlite3.Connection) -> dict[str, tuple[int, str]]:
    tables = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        if row[0] != "information"
    ]
    result = {}
    for table in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        rows = connection.execute(f"SELECT * FROM {quoted}").fetchall()
        payload = json.dumps(
            [[_stable(value) for value in row] for row in rows],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        result[table] = (len(rows), hashlib.sha256(payload).hexdigest())
    return result


def apply_rewrites(database: Path, rewrite_dir: Path, output: Path) -> dict[str, Any]:
    database = Path(database).resolve()
    rewrite_dir = Path(rewrite_dir).resolve()
    output = Path(output).resolve()
    if database == output:
        raise ValueError("output must be a separate database copy")
    if not database.is_file():
        raise FileNotFoundError(f"database not found: {database}")
    if not rewrite_dir.is_dir():
        raise FileNotFoundError(f"rewrite directory not found: {rewrite_dir}")

    source = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    target = None
    try:
        integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"source database integrity check failed: {integrity}")
        columns = {row[1] for row in source.execute('PRAGMA table_info("information")')}
        missing_columns = sorted(set(FIELDS) - columns)
        if missing_columns:
            raise ValueError(f"information table missing columns: {missing_columns}")
        source_rows = source.execute(
            'SELECT id, name, photo, types, definition, structure, operation, '
            'related_technologies, advantages_disadvantages, safety '
            'FROM information ORDER BY id'
        ).fetchall()
        database_ids = [row[1] for row in source_rows]
        if len(database_ids) != len(set(database_ids)):
            raise ValueError("information.name contains duplicate IDs")
        before_photos = {
            row[1]: hashlib.sha256(bytes(row[2])).hexdigest()
            for row in source_rows
            if isinstance(row[2], (bytes, bytearray, memoryview))
        }
        before_tables = _table_fingerprints(source)

        rewrite_files = sorted(rewrite_dir.glob("*.py"))
        rewrites = {path.stem: _rewrite_value(path) for path in rewrite_files}
        missing_rewrites = sorted(set(database_ids) - set(rewrites))
        if missing_rewrites:
            raise ValueError(f"database rows missing rewrite files: {missing_rewrites}")

        output.parent.mkdir(parents=True, exist_ok=True)
        if output.exists():
            output.unlink()
        target = sqlite3.connect(output)
        source.backup(target)
        target.execute("BEGIN IMMEDIATE")
        rows_changed = 0
        fields_changed = 0
        for device_id in database_ids:
            rewrite = rewrites[device_id]
            current = target.execute(
                "SELECT " + ", ".join(f'"{field}"' for field in FIELDS) +
                ' FROM information WHERE name = ?',
                (device_id,),
            ).fetchone()
            if current is None:
                raise ValueError(f"copied database lost row {device_id!r}")
            changes = sum(old != rewrite[field] for old, field in zip(current, FIELDS))
            if not changes:
                continue
            target.execute(
                "UPDATE information SET " +
                ", ".join(f'"{field}" = ?' for field in FIELDS) +
                ' WHERE name = ?',
                tuple(rewrite[field] for field in FIELDS) + (device_id,),
            )
            rows_changed += 1
            fields_changed += changes
        target.commit()
    finally:
        if target is not None:
            target.close()
        source.close()

    result = sqlite3.connect(output)
    try:
        integrity = result.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError(f"updated database integrity check failed: {integrity}")
        after_rows = result.execute(
            'SELECT id, name, photo FROM information ORDER BY id'
        ).fetchall()
        after_ids = [row[1] for row in after_rows]
        if after_ids != database_ids:
            raise ValueError("information IDs or row order changed during rewrite")
        after_photos = {
            row[1]: hashlib.sha256(bytes(row[2])).hexdigest()
            for row in after_rows
            if isinstance(row[2], (bytes, bytearray, memoryview))
        }
        if after_photos != before_photos:
            raise ValueError("photo BLOBs changed during content rewrite")
        after_tables = _table_fingerprints(result)
        if after_tables != before_tables:
            raise ValueError("non-information tables changed during content rewrite")
    finally:
        result.close()

    return {
        "database_rows": len(database_ids),
        "rows_changed": rows_changed,
        "fields_changed": fields_changed,
        "photos_preserved": len(before_photos),
        "other_tables_preserved": len(before_tables),
        "legacy_rewrites_skipped": sorted(set(rewrites) - set(database_ids)),
        "integrity": "ok",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--rewrites", type=Path, default=ROOT / "content/rewrites")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary = apply_rewrites(args.database, args.rewrites, args.output)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
