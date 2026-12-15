# tests/test_shared_equipment_tree.py
#
# قرارداد لایه‌ی مشترک: بارگذاری کاتالوگ باید با مسیر صریح انجام شود و
# منطق آن نباید به تنظیمات یا frameworkهای ربات/وب وابسته باشد.

import ast
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from studentsbme.catalog import equipment_tree


def test_shared_loader_reads_and_validates_real_equipment_tree():
    tree = equipment_tree.load_equipment_tree(
        PROJECT_ROOT / "data" / "equipment_menu.json"
    )

    assert len(tree["device_line"]) == 78
    assert len(equipment_tree.get_allowed_actions(tree)) == 7
    assert equipment_tree.is_device(tree, "xray")
    assert equipment_tree.get_device_line(tree, "xray") == "imaging_devices"


def test_shared_catalog_does_not_apply_telegram_callback_identifier_rules(tmp_path):
    """شناسه‌ی دامنه نباید به خاطر محدودیت callback تلگرام رد شود."""
    tree_data = {
        "main_menu": [[{"label": "کتابخانه", "id": "root"}]],
        "menus": {
            "root": [
                [{"label": "دستگاه", "id": "device:one"}],
                [{"label": "بازگشت", "id": "back_to_main"}],
            ]
        },
        "device_line": {"device:one": "root"},
        "device_detail_template": [[{"label": "معرفی", "action": "definition"}]],
    }
    source = tmp_path / "equipment_menu.json"
    import json
    source.write_text(json.dumps(tree_data, ensure_ascii=False), encoding="utf-8")

    tree = equipment_tree.load_equipment_tree(source)

    assert equipment_tree.is_device(tree, "device:one")
    assert equipment_tree.get_device_line(tree, "device:one") == "root"


def test_shared_catalog_exposes_device_labels_and_category_breadcrumbs():
    tree = equipment_tree.load_equipment_tree(
        PROJECT_ROOT / "data" / "equipment_menu.json"
    )

    entries = equipment_tree.get_device_catalog_entries(tree)
    by_id = {entry["id"]: entry for entry in entries}

    assert len(entries) == 78
    assert len(by_id) == 78
    assert by_id["xray"] == {
        "id": "xray",
        "label": "Xray",
        "category_id": "imaging_devices",
        "category_path": ["تجهیزات تصویربرداری و معاینه بصری", "رادیولوژی و تصویربرداری مقطعی"],
    }


def test_shared_catalog_rejects_unknown_menu_targets(tmp_path):
    import json

    tree_data = {
        "main_menu": [[{"label": "کتابخانه", "id": "missing"}]],
        "menus": {},
        "device_line": {},
        "device_detail_template": [],
    }
    source = tmp_path / "invalid.json"
    source.write_text(json.dumps(tree_data), encoding="utf-8")

    with pytest.raises(ValueError, match="مقصد ناشناخته"):
        equipment_tree.load_equipment_tree(source)


def test_shared_catalog_module_has_no_framework_or_bot_imports():
    source = (
        PROJECT_ROOT / "src" / "studentsbme" / "catalog" / "equipment_tree.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)

    forbidden_roots = {"bme_bot", "telegram", "fastapi", "starlette"}
    assert not any(
        module.split(".", 1)[0] in forbidden_roots
        for module in imported_modules
    )
