#!/usr/bin/env python3
"""Compare a live equipment SQLite database with the repository reference.

This tool is strictly read-only. It never prints field contents, Telegram file
IDs, image bytes, or absolute paths. JSON output contains only metadata and
SHA-256 fingerprints so the report can be reviewed without exporting content.
Run from the repository root with PYTHONPATH=src.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

MAX_CAPTION_UTF16 = 1024
MAX_RICH_BYTES = 32768
MAX_PLAIN_UTF16 = 4096
from check_equipment_db import definition_legacy_problems, rich_problems

_IMAGE_MAGICS = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")


def _connect_readonly(path: str) -> sqlite3.Connection:
    absolute = Path(path).expanduser().resolve()
    uri = f"file:{quote(str(absolute))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _utf16_len(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def _digest(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        payload = b"text\0" + value.encode("utf-8", errors="replace")
    elif isinstance(value, (bytes, bytearray, memoryview)):
        payload = b"blob\0" + bytes(value)
    else:
        payload = (type(value).__name__ + "\0" + repr(value)).encode("utf-8", errors="replace")
    return hashlib.sha256(payload).hexdigest()


def _is_empty(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (bytes, bytearray, memoryview)):
        return len(value) == 0
    return False


def _value_meta(value, column: str) -> dict:
    meta = {
        "storage_type": "null" if value is None else type(value).__name__,
        "empty": _is_empty(value),
        "sha256": _digest(value),
    }
    if isinstance(value, str):
        meta.update({
            "characters": len(value),
            "utf8_bytes": len(value.encode("utf-8", errors="replace")),
            "utf16_units": _utf16_len(value),
        })
        if column == "definition":
            meta["format_issues"] = definition_legacy_problems(value)
        elif column != "photo":
            meta["format_issues"] = rich_problems(value)
    elif isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        meta["bytes"] = len(raw)
        if column == "photo":
            if raw.startswith(b"\xff\xd8\xff"):
                kind = "jpeg"
            elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
                kind = "png"
            elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
                kind = "webp"
            else:
                kind = "unknown"
            meta["image_format"] = kind
    elif value is not None:
        meta["scalar_value_is_stringified_for_runtime"] = True
        if column != "photo":
            meta["format_issues"] = ["stored value is not text; runtime converts it to a string"]
    if column == "photo" and isinstance(value, str):
        meta["image_format"] = "telegram_file_id_or_url"
    return meta


def _read_database(path: str, device_ids: set[str], actions: list[str]) -> dict:
    result = {
        "label": Path(path).name,
        "read_only": True,
        "integrity_check": "not_run",
        "table_exists": False,
        "schema": {},
        "rows": {},
        "invalid_name_rows": 0,
        "errors": [],
    }
    try:
        conn = _connect_readonly(path)
    except Exception as exc:
        result["errors"].append(f"cannot_open:{type(exc).__name__}")
        return result

    try:
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()
            result["integrity_check"] = integrity[0] if integrity else "no_result"
        except Exception as exc:
            result["integrity_check"] = f"error:{type(exc).__name__}"

        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='information'"
        ).fetchone()
        if not exists:
            result["errors"].append("missing_table:information")
            return result
        result["table_exists"] = True

        pragma_rows = conn.execute("PRAGMA table_info(information)").fetchall()
        columns = {
            row["name"]: {
                "type": (row["type"] or "").upper(),
                "notnull": bool(row["notnull"]),
                "primary_key_position": int(row["pk"]),
            }
            for row in pragma_rows
        }
        result["schema"] = columns
        required = {"name", "photo", *actions}
        missing = sorted(required - set(columns))
        if missing:
            result["errors"].append("missing_columns:" + ",".join(missing))
            return result

        select_columns = ["name", "photo", *actions]
        quoted = ", ".join('"' + name.replace('"', '""') + '"' for name in select_columns)
        rows = conn.execute(f"SELECT {quoted} FROM information").fetchall()
        by_name: dict[str, list[dict]] = {}
        for row in rows:
            name = row["name"]
            if not isinstance(name, str) or not name.strip() or name != name.strip():
                result["invalid_name_rows"] += 1
                continue
            entry = {
                column: _value_meta(row[column], column)
                for column in ("photo", *actions)
            }
            by_name.setdefault(name, []).append(entry)
        result["rows"] = by_name
        result["row_count"] = len(rows)
        result["unique_names"] = len(by_name)
        result["duplicate_names"] = sorted(name for name, group in by_name.items() if len(group) > 1)
        result["device_ids"] = sorted(device_ids)
    except Exception as exc:
        result["errors"].append(f"read_failed:{type(exc).__name__}")
    finally:
        conn.close()
    return result


def compare_databases(server_path: str, reference_path: str, tree: dict, actions: set[str]) -> dict:
    device_ids = set(tree["device_line"])
    ordered_actions = sorted(actions)
    server = _read_database(server_path, device_ids, ordered_actions)
    reference = _read_database(reference_path, device_ids, ordered_actions)

    server_names = set(server["rows"])
    reference_names = set(reference["rows"])
    reachable_missing_server = sorted(device_ids - server_names)
    reachable_missing_reference = sorted(device_ids - reference_names)
    server_extra = sorted(server_names - device_ids)
    reference_extra = sorted(reference_names - device_ids)

    server_columns = set(server["schema"])
    reference_columns = set(reference["schema"])
    schema = {
        "missing_in_server": sorted(reference_columns - server_columns),
        "extra_in_server": sorted(server_columns - reference_columns),
        "declaration_changes": [
            {
                "column": name,
                "reference": reference["schema"][name],
                "server": server["schema"][name],
            }
            for name in sorted(server_columns & reference_columns)
            if server["schema"][name] != reference["schema"][name]
        ],
    }

    differences = []
    device_field_matrix = []
    field_stats = {
        field: {
            "server_missing_or_empty": 0,
            "reference_missing_or_empty": 0,
            "changed": 0,
            "server_non_text_values": 0,
            "server_markdown_issue_fields": 0,
        }
        for field in ("photo", *ordered_actions)
    }

    def _field_status(group: list[dict], field: str):
        if not group:
            return "missing_row", None
        if len(group) > 1:
            return "duplicate_rows", None
        meta = group[0][field]
        return ("empty" if meta["empty"] else "present"), meta

    for device in sorted(device_ids):
        server_group = server["rows"].get(device, [])
        reference_group = reference["rows"].get(device, [])
        matrix_fields = {}
        for field in ("photo", *ordered_actions):
            server_status, server_meta = _field_status(server_group, field)
            reference_status, reference_meta = _field_status(reference_group, field)
            changed = (
                server_status != reference_status
                or (
                    server_meta is not None and reference_meta is not None
                    and (
                        server_meta["sha256"] != reference_meta["sha256"]
                        or server_meta["storage_type"] != reference_meta["storage_type"]
                    )
                )
            )
            matrix_fields[field] = {
                "server_status": server_status,
                "reference_status": reference_status,
                "server": server_meta,
                "reference": reference_meta,
                "changed": changed,
            }
            if server_status in ("missing_row", "empty", "duplicate_rows"):
                field_stats[field]["server_missing_or_empty"] += 1
            if reference_status in ("missing_row", "empty", "duplicate_rows"):
                field_stats[field]["reference_missing_or_empty"] += 1
            if server_meta is not None:
                if server_meta["storage_type"] not in ("str", "null"):
                    field_stats[field]["server_non_text_values"] += 1
                if server_meta.get("format_issues"):
                    field_stats[field]["server_markdown_issue_fields"] += 1
            if changed:
                field_stats[field]["changed"] += 1
                differences.append({
                    "device": device,
                    "field": field,
                    "kind": "value_or_presence_changed",
                    "reference_status": reference_status,
                    "server_status": server_status,
                    "reference": reference_meta,
                    "server": server_meta,
                })
        device_field_matrix.append({
            "device": device,
            "server_row_status": "missing" if not server_group else (
                "duplicate" if len(server_group) > 1 else "present"
            ),
            "reference_row_status": "missing" if not reference_group else (
                "duplicate" if len(reference_group) > 1 else "present"
            ),
            "fields": matrix_fields,
        })

    # ردیف‌های خارج از منو هم از دید مقایسه پنهان نمی‌مانند.
    for device in sorted((server_names | reference_names) - device_ids):
        server_group = server["rows"].get(device, [])
        reference_group = reference["rows"].get(device, [])
        if len(server_group) != len(reference_group):
            differences.append({
                "device": device,
                "field": "_row",
                "kind": "row_count_changed_or_duplicate",
                "reference_rows": len(reference_group),
                "server_rows": len(server_group),
            })
        if len(server_group) == 1 and len(reference_group) == 1:
            for field in ("photo", *ordered_actions):
                sm, rm = server_group[0][field], reference_group[0][field]
                if sm["sha256"] != rm["sha256"] or sm["storage_type"] != rm["storage_type"]:
                    differences.append({
                        "device": device,
                        "field": field,
                        "kind": "value_changed_outside_menu",
                        "reference": rm,
                        "server": sm,
                    })

    structural_errors = []
    for label, db in (("server", server), ("reference", reference)):
        structural_errors.extend(f"{label}:{err}" for err in db["errors"])
        if db["integrity_check"] != "ok":
            structural_errors.append(f"{label}:integrity_check:{db['integrity_check']}")
        missing_required = sorted({"name", "photo", *ordered_actions} - set(db["schema"]))
        if missing_required and not any(e.startswith(f"{label}:missing_columns:") for e in structural_errors):
            structural_errors.append(f"{label}:missing_columns:{','.join(missing_required)}")

        # A successful SQLite read is not proof of a usable equipment catalogue:
        # duplicate keys make fetchone()/UPDATE ambiguous, and invalid names are
        # silently excluded from the per-device comparison matrix.
        duplicate_names = db.get("duplicate_names") or []
        if duplicate_names:
            structural_errors.append(f"{label}:duplicate_names:{len(duplicate_names)}")
        invalid_name_rows = int(db.get("invalid_name_rows", 0) or 0)
        if invalid_name_rows:
            structural_errors.append(f"{label}:invalid_name_rows:{invalid_name_rows}")

    # Every device exposed by the menu must have exactly one usable row in both
    # databases. Keep extra non-menu rows informational; they may be intentional.
    if reachable_missing_server:
        structural_errors.append(
            f"server:missing_reachable_devices:{len(reachable_missing_server)}"
        )
    if reachable_missing_reference:
        structural_errors.append(
            f"reference:missing_reachable_devices:{len(reachable_missing_reference)}"
        )

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "privacy": {
            "raw_text_included": False,
            "telegram_file_ids_included": False,
            "image_bytes_included": False,
            "absolute_paths_included": False,
            "hashes_are_sha256_fingerprints": True,
        },
        "server": {
            "file": server["label"],
            "integrity_check": server["integrity_check"],
            "row_count": server.get("row_count", 0),
            "unique_names": server.get("unique_names", 0),
            "duplicate_names": server.get("duplicate_names", []),
            "invalid_name_rows": server["invalid_name_rows"],
            "reachable_devices_missing": reachable_missing_server,
            "extra_rows_without_menu": server_extra,
            "errors": server["errors"],
        },
        "reference": {
            "file": reference["label"],
            "integrity_check": reference["integrity_check"],
            "row_count": reference.get("row_count", 0),
            "unique_names": reference.get("unique_names", 0),
            "duplicate_names": reference.get("duplicate_names", []),
            "invalid_name_rows": reference["invalid_name_rows"],
            "reachable_devices_missing": reachable_missing_reference,
            "extra_rows_without_menu": reference_extra,
            "errors": reference["errors"],
        },
        "schema_comparison": schema,
        "field_statistics": field_stats,
        "device_field_matrix": device_field_matrix,
        "changed_values": differences,
        "summary": {
            "server_rows": server.get("row_count", 0),
            "reference_rows": reference.get("row_count", 0),
            "server_reachable_devices_missing": len(reachable_missing_server),
            "server_extra_rows": len(server_extra),
            "changed_value_count": sum(v["changed"] for v in field_stats.values()),
            "structural_error_count": len(structural_errors),
            "structural_errors": structural_errors,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only compare of a VPS equipment DB with the repository reference."
    )
    parser.add_argument("server_db", help="Path to the live/VPS medical_device.db or its SQLite backup")
    parser.add_argument(
        "--reference", default="medical_device.db",
        help="Repository reference DB path (default: ./medical_device.db)",
    )
    parser.add_argument(
        "--json-output", required=True,
        help="Write the privacy-safe comparison report to this path",
    )
    args = parser.parse_args(argv)

    try:
        from bme_bot import equipment_tree
        tree = equipment_tree._load_tree()
        actions = set(equipment_tree.get_allowed_actions())
        report = compare_databases(args.server_db, args.reference, tree, actions)
        output_path = Path(args.json_output).expanduser()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception as exc:
        print(f"مقایسه انجام نشد: {type(exc).__name__}", file=sys.stderr)
        return 2

    summary = report["summary"]
    print("گزارش مقایسه ساخته شد (محتوای متنی و file_id در گزارش نیست).")
    print(f"سرور: {summary['server_rows']} ردیف | مرجع: {summary['reference_rows']} ردیف")
    print(f"دستگاه‌های منوییِ بدون ردیف در سرور: {summary['server_reachable_devices_missing']}")
    print(f"ردیف‌های اضافه در سرور: {summary['server_extra_rows']}")
    print(f"فیلدهای تغییرکرده: {summary['changed_value_count']}")
    print(f"اختلاف/خطای ساختاری: {summary['structural_error_count']}")
    print(f"فایل گزارش: {output_path.name}")
    return 2 if summary["structural_error_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
