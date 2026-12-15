import copy
import json
import sqlite3
from pathlib import Path

import pytest

from studentsbme.catalog.equipment_taxonomy import validate_equipment_taxonomy

ROOT = Path(__file__).resolve().parents[1]


def _inputs():
    taxonomy = json.loads((ROOT / "data/equipment_taxonomy.json").read_text(encoding="utf-8"))
    menu = json.loads((ROOT / "data/equipment_menu.json").read_text(encoding="utf-8"))
    with sqlite3.connect(f"file:{ROOT / 'medical_device.db'}?mode=ro", uri=True) as db:
        database_ids = {row[0] for row in db.execute("SELECT name FROM information")}
        maintenance_ids = set()
        for table in ("device_maintenance_status", "device_maintenance_items", "device_maintenance_sections", "device_maintenance_revisions"):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                maintenance_ids.update(row[0] for row in db.execute(f'SELECT DISTINCT device_name FROM "{table}" WHERE device_name IS NOT NULL'))
    return taxonomy, set(menu["device_line"]), database_ids, maintenance_ids


def test_approved_taxonomy_covers_all_database_rows_and_preserves_legacy_and_maintenance():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    result = validate_equipment_taxonomy(taxonomy, database_ids, menu_ids, maintenance_ids)
    assert result["database_devices"] == 70
    assert result["assigned_devices"] == 70
    assert result["categories"] == 7
    assert result["subcategories"] == 35
    assert result["metadata_records"] == 70
    assert result["review_items"] == 0
    assert result["asset_review_items"] == 4
    assert result["menu_only_legacy"] == 8
    assert result["legacy_records"] == 8
    assert result["database_only"] == 0
    assert taxonomy["status"] == "approved"
    assert "cpr" in {item["id"] for item in taxonomy["legacy_unmapped"]}


def test_taxonomy_rejects_duplicate_device_assignment():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    broken = copy.deepcopy(taxonomy)
    broken["categories"][1]["subcategories"][0]["device_ids"].append("xray")
    with pytest.raises(ValueError, match="duplicate taxonomy IDs"):
        validate_equipment_taxonomy(broken, database_ids, menu_ids, maintenance_ids)


def test_taxonomy_rejects_undocumented_menu_only_device():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    broken = copy.deepcopy(taxonomy)
    broken["legacy_unmapped"] = [item for item in broken["legacy_unmapped"] if item["id"] != "cpr"]
    with pytest.raises(ValueError, match="legacy menu coverage mismatch"):
        validate_equipment_taxonomy(broken, database_ids, menu_ids, maintenance_ids)


def test_taxonomy_rejects_untracked_maintenance_reference():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    maintenance_ids.add("unknown_maintenance_device")
    with pytest.raises(ValueError, match="maintenance references are not preserved"):
        validate_equipment_taxonomy(taxonomy, database_ids, menu_ids, maintenance_ids)


def test_taxonomy_rejects_unknown_entity_metadata_id():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    broken = copy.deepcopy(taxonomy)
    broken["record_metadata"]["unknown_device"] = {"entity_kind": "equipment", "review_status": "approved", "notes": "unknown"}
    with pytest.raises(ValueError, match="record_metadata coverage mismatch"):
        validate_equipment_taxonomy(broken, database_ids, menu_ids, maintenance_ids)


def test_taxonomy_rejects_unknown_asset_review_id():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    broken = copy.deepcopy(taxonomy)
    broken["asset_review_queue"][0]["ids"].append("unknown_device")
    with pytest.raises(ValueError, match="asset_review_queue"):
        validate_equipment_taxonomy(broken, database_ids, menu_ids, maintenance_ids)


def test_taxonomy_rejects_unknown_facet_value():
    taxonomy, menu_ids, database_ids, maintenance_ids = _inputs()
    broken = copy.deepcopy(taxonomy)
    broken["record_metadata"]["xray"]["facets"]["clinical_specialty"].append("unknown")
    with pytest.raises(ValueError, match="unknown value"):
        validate_equipment_taxonomy(broken, database_ids, menu_ids, maintenance_ids)
