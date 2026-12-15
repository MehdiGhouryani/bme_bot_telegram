"""Validation for the versioned, non-runtime equipment taxonomy draft."""

from __future__ import annotations

from collections import Counter
from typing import Any


def validate_equipment_taxonomy(
    taxonomy: dict[str, Any],
    database_device_ids: set[str],
    menu_device_ids: set[str],
    maintenance_device_ids: set[str] | None = None,
) -> dict[str, int]:
    """Validate stable device assignments and explicitly documented legacy gaps."""
    if not isinstance(taxonomy, dict) or taxonomy.get("schema_version") != 1:
        raise ValueError("unsupported equipment taxonomy schema_version")
    if taxonomy.get("status") not in {"draft", "approved"}:
        raise ValueError("taxonomy status must be draft or approved")

    categories = taxonomy.get("categories")
    if not isinstance(categories, list) or not categories:
        raise ValueError("taxonomy categories must be a non-empty list")

    category_ids: list[str] = []
    subcategory_ids: list[str] = []
    subcategory_owners: dict[str, str] = {}
    assigned_ids: list[str] = []

    for category in categories:
        if not isinstance(category, dict):
            raise ValueError("category entries must be objects")
        category_id = category.get("id")
        if not isinstance(category_id, str) or not category_id.strip():
            raise ValueError("category id must be non-empty text")
        if not category.get("name_fa") or not category.get("name_en"):
            raise ValueError(f"category {category_id!r} requires Persian and English names")
        category_ids.append(category_id)

        subcategories = category.get("subcategories")
        if not isinstance(subcategories, list) or not subcategories:
            raise ValueError(f"category {category_id!r} must contain subcategories")

        for subcategory in subcategories:
            if not isinstance(subcategory, dict):
                raise ValueError("subcategory entries must be objects")
            subcategory_id = subcategory.get("id")
            if not isinstance(subcategory_id, str) or not subcategory_id.strip():
                raise ValueError("subcategory id must be non-empty text")
            if not subcategory.get("name_fa") or not subcategory.get("name_en"):
                raise ValueError(
                    f"subcategory {subcategory_id!r} requires Persian and English names"
                )
            subcategory_ids.append(subcategory_id)
            subcategory_owners[subcategory_id] = category_id

            device_ids = subcategory.get("device_ids")
            if not isinstance(device_ids, list) or any(
                not isinstance(device_id, str) or not device_id.strip()
                for device_id in device_ids
            ):
                raise ValueError(
                    f"subcategory {subcategory_id!r} device_ids must be text IDs"
                )
            assigned_ids.extend(device_ids)

    duplicate_categories = sorted(
        item for item, count in Counter(category_ids).items() if count > 1
    )
    duplicate_subcategories = sorted(
        item for item, count in Counter(subcategory_ids).items() if count > 1
    )
    duplicate_devices = sorted(
        item for item, count in Counter(assigned_ids).items() if count > 1
    )
    if duplicate_categories or duplicate_subcategories or duplicate_devices:
        raise ValueError(
            "duplicate taxonomy IDs: "
            f"categories={duplicate_categories}, "
            f"subcategories={duplicate_subcategories}, "
            f"devices={duplicate_devices}"
        )

    assigned_set = set(assigned_ids)
    missing_database = sorted(database_device_ids - assigned_set)
    unknown_database = sorted(assigned_set - database_device_ids)
    if missing_database or unknown_database:
        raise ValueError(
            "database coverage mismatch: "
            f"unassigned={missing_database}, unknown={unknown_database}"
        )

    legacy_entries = taxonomy.get("legacy_unmapped")
    if not isinstance(legacy_entries, list):
        raise ValueError("legacy_unmapped must be a list")
    legacy_ids: list[str] = []
    for entry in legacy_entries:
        if not isinstance(entry, dict):
            raise ValueError("legacy_unmapped entries must be objects")
        legacy_id = entry.get("id")
        target = entry.get("target_subcategory")
        if not isinstance(legacy_id, str) or not legacy_id.strip():
            raise ValueError("legacy entry id must be non-empty text")
        if target not in subcategory_owners:
            raise ValueError(
                f"legacy entry {legacy_id!r} targets unknown subcategory {target!r}"
            )
        if not entry.get("kind") or not entry.get("status") or not entry.get("reason"):
            raise ValueError(f"legacy entry {legacy_id!r} requires kind, status and reason")
        legacy_ids.append(legacy_id)

    duplicate_legacy = sorted(
        item for item, count in Counter(legacy_ids).items() if count > 1
    )
    if duplicate_legacy:
        raise ValueError(f"duplicate legacy IDs: {duplicate_legacy}")

    legacy_set = set(legacy_ids)
    menu_only = menu_device_ids - database_device_ids
    unrecorded_menu = sorted(menu_only - legacy_set)
    stale_legacy = sorted(legacy_set - menu_only)
    if unrecorded_menu or stale_legacy:
        raise ValueError(
            "legacy menu coverage mismatch: "
            f"undocumented={unrecorded_menu}, stale={stale_legacy}"
        )

    database_only = sorted(database_device_ids - menu_device_ids)
    declared_database_only = taxonomy.get("database_only_ids")
    if not isinstance(declared_database_only, list):
        raise ValueError("database_only_ids must be a list")
    if len(declared_database_only) != len(set(declared_database_only)):
        raise ValueError("database_only_ids contains duplicates")
    if set(declared_database_only) != set(database_only):
        raise ValueError(
            "database-only coverage mismatch: "
            f"expected={database_only}, declared={sorted(declared_database_only)}"
        )

    maintenance_ids = maintenance_device_ids or set()
    unknown_maintenance = sorted(maintenance_ids - database_device_ids - legacy_set)
    if unknown_maintenance:
        raise ValueError(
            f"maintenance references are not preserved in taxonomy: {unknown_maintenance}"
        )

    return {
        "database_devices": len(database_device_ids),
        "assigned_devices": len(assigned_set),
        "categories": len(category_ids),
        "subcategories": len(subcategory_ids),
        "menu_only_legacy": len(legacy_set),
        "database_only": len(database_only),
        "maintenance_devices": len(maintenance_ids),
    }


__all__ = ["validate_equipment_taxonomy"]
