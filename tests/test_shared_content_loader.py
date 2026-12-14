# tests/test_shared_content_loader.py
#
# بارگذاری محتوای مرجع باید مسیر صریح بگیرد و به تنظیمات/فریم‌ورک‌های ربات
# یا وب وابسته نباشد.

import ast
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from studentsbme.content.json_loader import load_json_file


def test_load_faq_content_from_explicit_path():
    faq = load_json_file(PROJECT_ROOT / "data" / "faq_content.json")

    assert set(faq) == {"page1", "page2"}
    assert all(isinstance(faq[key], str) and faq[key].strip() for key in faq)


def test_load_sensors_and_components_content_from_explicit_path():
    content = load_json_file(PROJECT_ROOT / "data" / "sensors_components.json")

    assert {"sensors", "components", "sensors_layout", "components_layout"} <= set(content)
    assert len(content["sensors"]) == 10
    assert len(content["components"]) == 10


def test_loader_reads_arbitrary_json_without_changing_its_values(tmp_path):
    expected = {"fa": ["متن"], "count": 2, "enabled": True}
    source = tmp_path / "content.json"
    source.write_text(json.dumps(expected, ensure_ascii=False), encoding="utf-8")

    assert load_json_file(source) == expected


def test_shared_json_loader_has_no_bot_or_framework_imports():
    source = (
        PROJECT_ROOT / "src" / "studentsbme" / "content" / "json_loader.py"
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
