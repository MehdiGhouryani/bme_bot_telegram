# tests/test_callback_invariants.py
#
# invariantهای callback_data درخت تجهیزات، برای *همه‌ی* دستگاه‌ها و اکشن‌ها:
# - هیچ دکمه‌ای نباید از سقف ۶۴ بایتی تلگرام بگذرد (وگرنه Button_data_invalid).
# - هر دکمه‌ای که ساخته می‌شود باید همان مقداری را decode کند که route انتظار دارد.
# - callbackهای دیگر ربات که ':' دارند نباید به مسیر دستگاه بیفتند.
#
# تست‌های قبلی این باگ را نمی‌گرفتند چون callback فیک کوتاه می‌ساختند؛ این فایل
# همان ترکیب‌های واقعی درخت را بررسی می‌کند.

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import equipment_tree  # noqa: E402
from bme_bot.keyboards import menu_builder  # noqa: E402

TELEGRAM_CALLBACK_MAX_BYTES = 64


@pytest.fixture(autouse=True)
def _reset_tree_cache():
    equipment_tree._TREE = None
    yield
    equipment_tree._TREE = None


def _size(text: str) -> int:
    return len(text.encode("utf-8"))


def _all_device_action_pairs():
    tree = equipment_tree._load_tree()
    actions = sorted(equipment_tree.get_allowed_actions())
    return [(device, action) for device in sorted(tree["device_line"]) for action in actions]


def test_every_device_detail_button_fits_limit_and_roundtrips():
    tree = equipment_tree._load_tree()
    for device in tree["device_line"]:
        line = equipment_tree.get_device_line(device)
        markup = menu_builder.get_device_detail_markup(device, line)
        for row in markup.inline_keyboard:
            for button in row:
                data = button.callback_data
                if ":" not in data:
                    continue  # دکمه‌ی «بازگشت» فقط نام منو است
                assert _size(data) <= TELEGRAM_CALLBACK_MAX_BYTES, data
                decoded = equipment_tree.decode_device_action(data)
                assert decoded is not None, data
                assert decoded == (device, decoded[1], line), data


def test_every_admin_edit_button_fits_limit_and_roundtrips():
    for device, action in _all_device_action_pairs():
        data = equipment_tree.encode_admin_edit_field(device, action)
        assert _size(data) <= TELEGRAM_CALLBACK_MAX_BYTES, data
        assert equipment_tree.decode_admin_edit_field(data) == (device, action), data


def test_legacy_admin_edit_buttons_in_old_chats_still_decode():
    for device, action in _all_device_action_pairs():
        line = equipment_tree.get_device_line(device)
        legacy = f"{equipment_tree.ADMIN_EDIT_FIELD_PREFIX}:{device}:{action}:{line}"
        assert equipment_tree.decode_admin_edit_field(legacy) == (device, action), legacy


def test_other_colon_callbacks_are_never_claimed_by_device_route():
    foreign = [
        "admin_edit_field:xray:structure",
        "admin_edit_field:xray:structure:imaging_devices",
        "maint_view_item:xray:5",
        "maint_admin_open:xray",
    ]
    for data in foreign:
        assert equipment_tree.decode_device_action(data) is None, data


def test_long_device_admin_callbacks_use_short_alias_and_decode_canonically():
    data = equipment_tree.encode_admin_edit_field("home_respiratory_equipment", "advantages_disadvantages")
    assert len(data.encode("utf-8")) <= TELEGRAM_CALLBACK_MAX_BYTES
    assert data.startswith("admin_edit_field:home_resp:")
    assert equipment_tree.decode_admin_edit_field(data) == ("home_respiratory_equipment", "advantages_disadvantages")
