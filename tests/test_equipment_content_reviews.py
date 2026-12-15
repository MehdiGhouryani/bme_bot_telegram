import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import check_equipment_db as checker  # noqa: E402


def _load_rewrite(device_id: str):
    path = ROOT / "content" / "rewrites" / f"{device_id}.py"
    spec = importlib.util.spec_from_file_location(f"review_{device_id}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.REWRITE


def _table_only(value: str) -> str:
    return value.split("\n\n", 1)[1].split("\n\n", 1)[0]


def _validate_field(rewrite, field: str):
    problems = checker.rich_problems(rewrite[field])
    assert not problems, f"{field}: {problems}"


def test_imaging_rewrite_tables_follow_display_contract():
    for device_id, fields in {
        "xray": ("types",),
        "mammography": ("types", "related_technologies"),
        "ultrasound": ("types", "related_technologies"),
    }.items():
        rewrite = _load_rewrite(device_id)
        for field in fields:
            _validate_field(rewrite, field)


def test_xray_draft_is_limited_to_general_radiography():
    rewrite = _load_rewrite("xray")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()

    for modality in ("computed tomography", "mammography", "fluoroscopy", "dxa"):
        assert modality not in types
        assert modality in related
    assert "digital radiography" in types
    assert "computed radiography" in types


def test_breast_ultrasound_is_not_a_mammography_type():
    rewrite = _load_rewrite("mammography")
    assert "breast ultrasound" not in rewrite["types"].casefold()
    assert "breast ultrasound" in rewrite["related_technologies"].casefold()
    assert "آزمونی مستقل" in rewrite["related_technologies"]


def test_specialty_ultrasound_is_not_mixed_into_general_device_types():
    rewrite = _load_rewrite("ultrasound")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()

    for specialty in ("echocardiography", "ob/gyn", "transvaginal", "transrectal"):
        assert specialty not in types
    for specialty in ("echocardiography", "ob/gyn", "breast ultrasound"):
        assert specialty in related
    assert "مسیر و نوع پروب" in rewrite["related_technologies"]
