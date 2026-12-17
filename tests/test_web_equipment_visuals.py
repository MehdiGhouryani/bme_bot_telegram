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


def test_category_art_uses_a_device_from_each_submenu():
    root = Path(__file__).resolve().parents[1]
    menu = json.loads((root / "data/equipment_menu.json").read_text(encoding="utf-8"))
    source = (root / "web/src/lib/category-art.ts").read_text(encoding="utf-8")
    art = json.loads(source.split(" = ", 1)[1].strip().removesuffix(";"))
    for category, rows in menu["menus"].items():
        devices = {d["id"] for row in rows for d in row if d["id"] in menu["device_line"]}
        if devices:
            assert art[category] in devices
