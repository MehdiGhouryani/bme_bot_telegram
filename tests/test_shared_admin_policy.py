# tests/test_shared_admin_policy.py
#
# Policy ادمین مستقل از storage و framework است؛ adapter فقط شناسه‌ها را
# از config/cache/database فراهم می‌کند.

import ast
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from studentsbme.application.admin_policy import (
    combine_admin_ids,
    is_admin_user,
    is_main_admin_user,
)


def test_admin_policy_checks_static_and_dynamic_ids():
    static_ids = ["100", "200"]
    dynamic_ids = {"300", "400"}

    assert is_admin_user(100, static_ids, dynamic_ids)
    assert is_admin_user("300", static_ids, dynamic_ids)
    assert not is_admin_user(500, static_ids, dynamic_ids)


def test_only_configured_main_admin_can_manage_admin_membership():
    assert is_main_admin_user(100, "100")
    assert not is_main_admin_user(200, "100")
    assert not is_main_admin_user(100, None)


def test_combined_admin_ids_are_normalized_deduplicated_and_ordered():
    assert combine_admin_ids(
        ["100", "200", "100"],
        {"300", "200"},
    ) == ["100", "200", "300"]


def test_admin_policy_has_no_bot_or_framework_imports():
    source = (
        PROJECT_ROOT / "src" / "studentsbme" / "application" / "admin_policy.py"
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
