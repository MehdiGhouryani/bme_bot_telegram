"""Validation for the versioned equipment taxonomy and its runtime menu projection."""

from __future__ import annotations

from collections import Counter
from typing import Any


def validate_equipment_taxonomy(
    taxonomy: dict[str, Any],
    database_device_ids: set[str],
    menu_device_ids: set[str],
    maintenance_device_ids: set[str] | None = None,
) -> dict[str, int]:
    if not isinstance(taxonomy, dict) or taxonomy.get("schema_version") != 1:
        raise ValueError("unsupported equipment taxonomy schema_version")
    if taxonomy.get("status") not in {"draft", "approved"}:
        raise ValueError("taxonomy status must be draft or approved")

    categories = taxonomy.get("categories")
    if not isinstance(categories, list) or not categories:
        raise ValueError("taxonomy categories must be a non-empty list")

    category_ids: list[str] = []
    subcategory_ids: list[str] = []
    assigned_ids: list[str] = []
    subcategory_owners: dict[str, str] = {}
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
                raise ValueError(f"subcategory {subcategory_id!r} requires Persian and English names")
            subcategory_ids.append(subcategory_id)
            subcategory_owners[subcategory_id] = category_id
            device_ids = subcategory.get("device_ids")
            if not isinstance(device_ids, list) or any(
                not isinstance(device_id, str) or not device_id.strip() for device_id in device_ids
            ):
                raise ValueError(f"subcategory {subcategory_id!r} device_ids must be text IDs")
            assigned_ids.extend(device_ids)

    duplicates = {
        "categories": sorted(x for x, n in Counter(category_ids).items() if n > 1),
        "subcategories": sorted(x for x, n in Counter(subcategory_ids).items() if n > 1),
        "devices": sorted(x for x, n in Counter(assigned_ids).items() if n > 1),
    }
    if any(duplicates.values()):
        raise ValueError(f"duplicate taxonomy IDs: {duplicates}")

    assigned_set = set(assigned_ids)
    missing_database = sorted(database_device_ids - assigned_set)
    unknown_database = sorted(assigned_set - database_device_ids)
    if missing_database or unknown_database:
        raise ValueError(f"database coverage mismatch: unassigned={missing_database}, unknown={unknown_database}")

    legacy_entries = taxonomy.get("legacy_unmapped")
    if not isinstance(legacy_entries, list):
        raise ValueError("legacy_unmapped must be a list")
    legacy_ids: list[str] = []
    active_legacy_ids: set[str] = set()
    for entry in legacy_entries:
        if not isinstance(entry, dict):
            raise ValueError("legacy_unmapped entries must be objects")
        legacy_id = entry.get("id")
        target = entry.get("target_subcategory")
        if not isinstance(legacy_id, str) or not legacy_id.strip():
            raise ValueError("legacy entry id must be non-empty text")
        if target not in subcategory_owners:
            raise ValueError(f"legacy entry {legacy_id!r} targets unknown subcategory {target!r}")
        if not entry.get("kind") or not entry.get("status") or not entry.get("reason"):
            raise ValueError(f"legacy entry {legacy_id!r} requires kind, status and reason")
        if type(entry.get("active_menu")) is not bool:
            raise ValueError(f"legacy entry {legacy_id!r} requires boolean active_menu")
        legacy_ids.append(legacy_id)
        if entry["active_menu"]:
            active_legacy_ids.add(legacy_id)

    duplicate_legacy = sorted(x for x, n in Counter(legacy_ids).items() if n > 1)
    if duplicate_legacy:
        raise ValueError(f"duplicate legacy IDs: {duplicate_legacy}")
    menu_only = menu_device_ids - database_device_ids
    if menu_only != active_legacy_ids:
        raise ValueError(
            "legacy menu coverage mismatch: "
            f"undocumented={sorted(menu_only - active_legacy_ids)}, "
            f"inactive_but_visible={sorted(active_legacy_ids - menu_only)}"
        )

    database_only = sorted(database_device_ids - menu_device_ids)
    declared_database_only = taxonomy.get("database_only_ids")
    if not isinstance(declared_database_only, list) or len(declared_database_only) != len(set(declared_database_only)):
        raise ValueError("database_only_ids must be a unique list")
    if set(declared_database_only) != set(database_only):
        raise ValueError(f"database-only coverage mismatch: expected={database_only}, declared={sorted(declared_database_only)}")

    valid_ids = database_device_ids | set(legacy_ids)
    metadata = taxonomy.get("record_metadata")
    if not isinstance(metadata, dict):
        raise ValueError("record_metadata must be an object")
    if set(metadata) != database_device_ids:
        raise ValueError(
            "record_metadata coverage mismatch: "
            f"missing={sorted(database_device_ids - set(metadata))}, "
            f"unknown={sorted(set(metadata) - database_device_ids)}"
        )

    facet_definitions = taxonomy.get("facets")
    if not isinstance(facet_definitions, dict) or not facet_definitions:
        raise ValueError("facets must define at least one axis")
    for axis, allowed_values in facet_definitions.items():
        if not isinstance(allowed_values, list) or not allowed_values or len(allowed_values) != len(set(allowed_values)):
            raise ValueError(f"facet axis {axis!r} must contain unique values")

    allowed_statuses = {
        "approved", "provisional", "content_review_required", "label_review_required",
        "duplicate_candidate", "reclassified", "collection_review_required",
    }
    for device_id, entry in metadata.items():
        if not isinstance(entry, dict):
            raise ValueError(f"record_metadata[{device_id!r}] must be an object")
        if not isinstance(entry.get("entity_kind"), str) or not entry["entity_kind"].strip():
            raise ValueError(f"record_metadata[{device_id!r}] requires entity_kind")
        if entry.get("review_status") not in allowed_statuses:
            raise ValueError(f"record_metadata[{device_id!r}] has invalid review_status")
        if not isinstance(entry.get("notes"), str) or not entry["notes"].strip():
            raise ValueError(f"record_metadata[{device_id!r}] requires notes")
        related = entry.get("related_ids", [])
        if not isinstance(related, list) or any(not isinstance(x, str) or x not in valid_ids for x in related):
            raise ValueError(f"record_metadata[{device_id!r}] has invalid related_ids")
        record_facets = entry.get("facets")
        if not isinstance(record_facets, dict) or set(record_facets) != set(facet_definitions):
            raise ValueError(f"record_metadata[{device_id!r}] must define every facet axis")
        for axis, allowed_values in facet_definitions.items():
            values = record_facets.get(axis)
            if not isinstance(values, list) or not values or len(values) != len(set(values)):
                raise ValueError(f"record_metadata[{device_id!r}].facets[{axis!r}] must be a non-empty unique list")
            if any(value not in allowed_values for value in values):
                raise ValueError(f"record_metadata[{device_id!r}].facets[{axis!r}] contains an unknown value")

    review_queue = taxonomy.get("review_queue")
    if not isinstance(review_queue, list):
        raise ValueError("review_queue must be a list")
    for index, item in enumerate(review_queue):
        if not isinstance(item, dict) or item.get("priority") not in {"high", "medium", "low"}:
            raise ValueError(f"review_queue[{index}] requires a valid priority")
        ids = item.get("ids")
        if not isinstance(ids, list) or not ids or any(not isinstance(x, str) or x not in valid_ids for x in ids):
            raise ValueError(f"review_queue[{index}] has invalid IDs")
        if not isinstance(item.get("issue"), str) or not item["issue"].strip():
            raise ValueError(f"review_queue[{index}] requires an issue")

    asset_queue = taxonomy.get("asset_review_queue", [])
    if not isinstance(asset_queue, list):
        raise ValueError("asset_review_queue must be a list")
    for index, item in enumerate(asset_queue):
        if not isinstance(item, dict) or item.get("priority") not in {"high", "medium", "low"}:
            raise ValueError(f"asset_review_queue[{index}] requires a valid priority")
        ids = item.get("ids")
        if not isinstance(ids, list) or not ids or any(not isinstance(x, str) or x not in valid_ids for x in ids):
            raise ValueError(f"asset_review_queue[{index}] has invalid IDs")
        if not isinstance(item.get("issue"), str) or not item["issue"].strip():
            raise ValueError(f"asset_review_queue[{index}] requires an issue")

    maintenance_ids = maintenance_device_ids or set()
    unknown_maintenance = sorted(maintenance_ids - database_device_ids - set(legacy_ids))
    if unknown_maintenance:
        raise ValueError(f"maintenance references are not preserved in taxonomy: {unknown_maintenance}")

    return {
        "database_devices": len(database_device_ids),
        "assigned_devices": len(assigned_set),
        "categories": len(category_ids),
        "subcategories": len(subcategory_ids),
        "menu_only_legacy": len(active_legacy_ids),
        "legacy_records": len(legacy_ids),
        "database_only": len(database_only),
        "maintenance_devices": len(maintenance_ids),
        "metadata_records": len(metadata),
        "review_items": len(review_queue),
        "asset_review_items": len(asset_queue),
    }


__all__ = ["validate_equipment_taxonomy"]
