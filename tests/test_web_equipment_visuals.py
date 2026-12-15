import json
from pathlib import Path


def test_every_catalog_device_has_distinct_display_visual():
    root = Path(__file__).resolve().parents[1]
    catalog = json.loads((root / "data/equipment_menu.json").read_text(encoding="utf-8"))
    source = (root / "web/src/lib/equipment-visuals.ts").read_text(encoding="utf-8")
    visuals = json.loads(source.split(" = ", 1)[1].strip().removesuffix(";"))
    assert set(visuals) == set(catalog["device_line"])
    assert all(item["english"].strip() and item["path"].startswith("M") for item in visuals.values())
    assert len({item["path"] for item in visuals.values()}) == len(visuals)
