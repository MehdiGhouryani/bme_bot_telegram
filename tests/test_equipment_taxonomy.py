import copy
import json
import sqlite3
from pathlib import Path

import pytest

from studentsbme.catalog.equipment_taxonomy import validate_equipment_taxonomy


ROOT = Path(__file__).resolve().parents[1]


def _inputs():
    with (ROOT / "data/equipment_taxonomy.json").open(encoding="utf-8") as stream:
        taxonomy = json.load(stream)
    with (ROOT / "data/equipment_menu.json").open(encoding="utf-8") as stream:
        menu = json.load(stream)
    with sqlite3.connect(
        f"file:{ROOT / 'medical_device.db'}?mode=ro", uri=True
    ) as db:
        database_ids = {
            row[0] for row in db.execute("SELECT name FROM information")
        }
        maintenance_ids = set()
        for table in (
            "device_maintenance_status",
            "device_maintenance_items",
            "device_maintenance_sections",
            "device_maintenance_revisions",
        ):
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if exists:
                maintenance_ids.update(
                    row[0]
                    for row in db.execute(
                        f'SELECT DISTINCT device_name FROM "{table}" '
                        "WHERE device_name IS NOT NULL"
                    )
                )
    return taxonomy, set(menu["device_line"]), database_ids, maintenance_ids


def test_draft_taxonomy_covers_database_and_documents_legacy_gaps():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()

    result = validate_equipment_taxonomy(
        taxonomy, database_ids, menu_ids, maintenance_ids
    )

    assert result["database_devices"] == 70
    assert result["assigned_devices"] == 70
    assert result["categories"] == 7
    assert result["subcategories"] == 33
    assert result["metadata_records"] == 48
    assert result["review_items"] == 19
    assert result["menu_only_legacy"] == 8
    assert result["database_only"] == 2
    assert "cpr" in {item["id"] for item in taxonomy["legacy_unmapped"]}


def test_taxonomy_rejects_duplicate_device_assignment():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    broken = copy.deepcopy(taxonomy)
    broken["categories"][1]["subcategories"][0]["device_ids"].append("xray")

    with pytest.raises(ValueError, match="duplicate taxonomy IDs"):
        validate_equipment_taxonomy(
            broken, database_ids, menu_ids, maintenance_ids
        )


def test_taxonomy_rejects_undocumented_menu_only_device():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    broken = copy.deepcopy(taxonomy)
    broken["legacy_unmapped"] = [
        item for item in broken["legacy_unmapped"] if item["id"] != "cpr"
    ]

    with pytest.raises(ValueError, match="legacy menu coverage mismatch"):
        validate_equipment_taxonomy(
            broken, database_ids, menu_ids, maintenance_ids
        )


def test_taxonomy_rejects_untracked_maintenance_reference():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    maintenance_ids.add("unknown_maintenance_device")

    with pytest.raises(ValueError, match="maintenance references are not preserved"):
        validate_equipment_taxonomy(
            taxonomy, database_ids, menu_ids, maintenance_ids
        )

def test_taxonomy_rejects_unknown_entity_metadata_id():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    broken = copy.deepcopy(taxonomy)
    broken["record_metadata"]["unknown_device"] = {
        "entity_kind": "equipment",
        "review_status": "provisional",
        "notes": "unknown",
    }

    with pytest.raises(ValueError, match="record_metadata contains unknown database IDs"):
        validate_equipment_taxonomy(
            broken, database_ids, menu_ids, maintenance_ids
        )


def test_taxonomy_rejects_unknown_review_queue_id():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    broken = copy.deepcopy(taxonomy)
    broken["review_queue"][0]["ids"].append("unknown_device")

    with pytest.raises(ValueError, match="review_queue"):
        validate_equipment_taxonomy(
            broken, database_ids, menu_ids, maintenance_ids
        )
