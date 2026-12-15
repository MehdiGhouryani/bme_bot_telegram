# tests/test_equipment_tree.py
#
# تست‌های ماژول equipment_tree.py — منطق خالص درخت تجهیزات (بدون telegram):
# اعتبارسنجی fail-fast، codec مشترک encode/decode (با پشتیبانی از فرمت قدیمی)،
# سقف طول callback_data، و اینکه get_allowed_actions() واقعاً تنها منبع حقیقت است
# (نه یک لیست هاردکد جدا).

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import equipment_tree  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_tree_cache():
    equipment_tree._TREE = None
    yield
    equipment_tree._TREE = None


# --- codec ---

def test_encode_decode_roundtrip():
    encoded = equipment_tree.encode_device_action("xray", "definition")
    assert encoded == "xray:definition"
    assert equipment_tree.decode_device_action(encoded) == ("xray", "definition", "imaging_devices")


def test_decode_invalid_format_returns_none():
    assert equipment_tree.decode_device_action("no_colons_here") is None
    assert equipment_tree.decode_device_action("only:one_colon") is None


def test_decode_rejects_unknown_device_or_action():
    # route() همه‌ی callbackها را از decode رد می‌کند؛ این‌ها نباید دزدیده شوند.
    assert equipment_tree.decode_device_action("not_a_device:definition") is None
    assert equipment_tree.decode_device_action("xray:not_an_action") is None
    assert equipment_tree.decode_device_action("maint_view_item:xray:5") is None
    assert equipment_tree.decode_device_action("admin_edit_field:xray:structure") is None


def test_decode_accepts_legacy_three_part_format():
    # دکمه‌های قدیمی هنوز در چت‌ها هستند؛ باید کار کنند.
    assert equipment_tree.decode_device_action("xray:definition:imaging_devices") == (
        "xray", "definition", "imaging_devices",
    )


def test_decode_rejects_legacy_line_that_disagrees_with_tree():
    # line در callback قدیمی با device_line درخت نمی‌خواند → نامعتبر.
    assert equipment_tree.decode_device_action("xray:definition:weird:line") is None
    assert equipment_tree.decode_device_action("xray:definition:laboratory_devices") is None


def test_decode_admin_edit_field_new_and_legacy_formats():
    assert equipment_tree.decode_admin_edit_field("admin_edit_field:xray:structure") == ("xray", "structure")
    assert equipment_tree.decode_admin_edit_field(
        "admin_edit_field:xray:structure:imaging_devices",
    ) == ("xray", "structure")
    assert equipment_tree.decode_admin_edit_field("admin_edit_field:xray:structure:wrong_line") is None
    assert equipment_tree.decode_admin_edit_field("admin_edit_field:xray") is None
    assert equipment_tree.decode_admin_edit_field("xray:structure") is None
    assert equipment_tree.decode_admin_edit_field("admin_edit_field:fake:structure") is None


# --- get_allowed_actions: تنها منبع حقیقت ---

def test_get_allowed_actions_matches_template_exactly():
    tree_actions = {
        item["action"]
        for row in equipment_tree.get_device_detail_template()
        for item in row
    }
    assert equipment_tree.get_allowed_actions() == frozenset(tree_actions)
    assert len(equipment_tree.get_allowed_actions()) == 7


# --- is_menu / is_device / get_device_line ---

def test_is_menu_and_is_device_are_mutually_exclusive():
    assert equipment_tree.is_menu("imaging_devices") is True
    assert equipment_tree.is_device("imaging_devices") is False

    assert equipment_tree.is_device("xray") is True
    assert equipment_tree.is_menu("xray") is False


def test_unknown_id_is_neither_menu_nor_device():
    assert equipment_tree.is_menu("totally_made_up_id") is False
    assert equipment_tree.is_device("totally_made_up_id") is False


def test_get_device_line_known_device():
    assert equipment_tree.get_device_line("xray") == "imaging_devices"


# --- _validate_tree: fail-fast ---

def test_validate_tree_rejects_colon_in_menu_id():
    bad_tree = {
        "main_menu": [],
        "menus": {"bad:menu": []},
        "device_line": {},
        "device_detail_template": [],
    }
    with pytest.raises(ValueError, match="equipment_menu.json نامعتبر است"):
        equipment_tree._validate_tree(bad_tree)


def test_validate_tree_rejects_colon_in_device_id():
    bad_tree = {
        "main_menu": [],
        "menus": {},
        "device_line": {"bad:device": "some_menu"},
        "device_detail_template": [],
    }
    with pytest.raises(ValueError):
        equipment_tree._validate_tree(bad_tree)


def test_validate_tree_rejects_colon_in_action_name():
    bad_tree = {
        "main_menu": [],
        "menus": {},
        "device_line": {},
        "device_detail_template": [[{"label": "x", "action": "bad:action"}]],
    }
    with pytest.raises(ValueError):
        equipment_tree._validate_tree(bad_tree)


def test_validate_tree_accepts_the_real_data_file():
    # اگر data/equipment_menu.json واقعی خودش نامعتبر بود، این تست شکست می‌خورد.
    equipment_tree._load_tree()  # نباید هیچ استثنایی بیندازد


def test_fetal_monitors_back_button_returns_to_its_parent():
    back_buttons = [
        button for row in equipment_tree.get_menu_rows("fetal_monitors") for button in row
        if button["label"].strip().startswith("بازگشت")
    ]
    assert len(back_buttons) == 1
    assert back_buttons[0]["id"] == "monitoring_equipment"


def test_menu_graph_rejects_back_button_to_wrong_parent():
    import copy

    tree = copy.deepcopy(equipment_tree._load_tree())
    tree["menus"]["fetal_monitors"][-1][0]["id"] = "diagnostic_equipment"
    with pytest.raises(ValueError, match="دکمه بازگشت"):
        equipment_tree._validate_menu_graph(tree)


# --- سقف ۶۴ بایتی callback_data تلگرام ---

def _tree_with_device(device_name: str) -> dict:
    return {
        "main_menu": [],
        "menus": {},
        "device_line": {device_name: "some_menu"},
        "device_detail_template": [[{"label": "x", "action": "definition"}]],
    }


def test_callback_length_accepts_short_device_names():
    # 30 + ":definition" = 41 بایت؛ admin_edit_field:... = 58 بایت — هر دو زیر سقف.
    equipment_tree._validate_callback_lengths(_tree_with_device("d" * 30))


def test_callback_length_rejects_admin_edit_overflow():
    # 40 + ":definition" زیر سقف است، ولی admin_edit_field:... = 68 بایت می‌شود.
    with pytest.raises(ValueError, match="بایت"):
        equipment_tree._validate_callback_lengths(_tree_with_device("d" * 40))


def test_callback_length_rejects_oversized_menu_navigation_id():
    tree = {
        "main_menu": [[{"label": "منوی طولانی", "id": "m" * 65}]],
        "menus": {},
        "device_line": {},
        "device_detail_template": [],
    }
    with pytest.raises(ValueError, match="بایت"):
        equipment_tree._validate_callback_lengths(tree)



def test_all_78_menu_devices_round_trip_all_seven_action_callbacks():
    devices = equipment_tree._load_tree()["device_line"]
    actions = equipment_tree.get_allowed_actions()

    assert len(devices) == 78
    assert len(actions) == 7

    checked = 0
    for device, line in devices.items():
        for action in actions:
            callback_data = equipment_tree.encode_device_action(device, action)
            assert equipment_tree.decode_device_action(callback_data) == (
                device, action, line,
            )
            assert len(callback_data.encode("utf-8")) <= equipment_tree.CALLBACK_MAX_BYTES
            checked += 1

    assert checked == 546


def test_legacy_callback_line_is_accepted_after_category_reorganization():
    decoded = equipment_tree.decode_device_action("home_blood:definition:daily_care_equipment")
    assert decoded == ("home_blood", "definition", "blood_pressure_devices")


def test_short_device_alias_roundtrips_to_canonical_id():
    assert equipment_tree.encode_device_action("home_respiratory_equipment", "definition") == "home_resp:definition"
    assert equipment_tree.decode_device_action("home_resp:definition") == (
        "home_respiratory_equipment", "definition", "respiratory_equipment"
    )
