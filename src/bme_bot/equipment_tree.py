# src/bme_bot/equipment_tree.py
#
# سازگاری‌ساز Telegram برای کاتالوگ مشترک StudentsBME.
#
# منطق ساختار و خواندن کاتالوگ در studentsbme.catalog.equipment_tree است.
# این ماژول فقط قراردادهای مخصوص Telegram (callback_data، سقف ۶۴ بایت و
# سازگاری با دکمه‌های قدیمی) و کش/مسیر تنظیم‌شده‌ی ربات را نگه می‌دارد.
# API قبلی این ماژول عمداً حفظ شده تا handlerها و تست‌های موجود بدون تغییر
# رفتار ادامه دهند.

from pathlib import Path

from . import config
from studentsbme.catalog import equipment_tree as _shared

_TREE = None

DEVICE_ACTION_SEPARATOR = ":"
ADMIN_EDIT_FIELD_PREFIX = "admin_edit_field"
CALLBACK_MAX_BYTES = 64


def _validate_tree(tree: dict) -> None:
    """Validate generic catalogue rules and Telegram callback identifier rules."""
    all_ids = set(tree.get("menus", {}).keys()) | set(tree.get("device_line", {}).keys())
    bad_ids = sorted(item for item in all_ids if DEVICE_ACTION_SEPARATOR in item)
    if bad_ids:
        raise ValueError(
            f"equipment_menu.json نامعتبر است: شناسه(های) {bad_ids} شامل کاراکتر "
            f"'{DEVICE_ACTION_SEPARATOR}' هستند که با فرمت callback_data "
            f"(device{DEVICE_ACTION_SEPARATOR}action{DEVICE_ACTION_SEPARATOR}line) تداخل دارد."
        )

    actions = {
        item["action"]
        for row in tree.get("device_detail_template", [])
        for item in row
    }
    bad_actions = sorted(action for action in actions if DEVICE_ACTION_SEPARATOR in action)
    if bad_actions:
        raise ValueError(
            f"equipment_menu.json نامعتبر است: اکشن(های) {bad_actions} در device_detail_template "
            f"شامل کاراکتر '{DEVICE_ACTION_SEPARATOR}' هستند."
        )

    aliases = tree.get("callback_aliases", {})
    if not isinstance(aliases, dict):
        raise ValueError("callback_aliases must be an object")
    alias_values = list(aliases.values())
    if len(alias_values) != len(set(alias_values)):
        raise ValueError("callback_aliases must be unique")
    for device, alias in aliases.items():
        if device not in tree.get("device_line", {}):
            raise ValueError(f"callback alias references unknown device {device!r}")
        if not isinstance(alias, str) or not alias.strip() or DEVICE_ACTION_SEPARATOR in alias:
            raise ValueError(f"invalid callback alias for {device!r}")
        if alias in all_ids:
            raise ValueError(f"callback alias {alias!r} collides with a menu or device ID")

    _shared.validate_tree(tree)


def _validate_menu_graph(tree: dict) -> None:
    return _shared.validate_menu_graph(tree)


def _validate_callback_lengths(tree: dict) -> None:
    """Validate all Telegram menu callback IDs and worst-case action callbacks."""
    # Menu navigation callbacks are also limited by Telegram's 64-byte contract.
    menu_sections = [("main_menu", tree.get("main_menu") or [])]
    menu_sections.extend(tree.get("menus", {}).items())
    for section, rows in menu_sections:
        for row in rows:
            for button in row:
                if "url" in button:
                    continue
                target = button.get("id")
                size = len(target.encode("utf-8"))
                if size > CALLBACK_MAX_BYTES:
                    raise ValueError(
                        f"equipment_menu.json نامعتبر است: callback_data دکمه {target!r} "
                        f"{size} بایت است و از سقف {CALLBACK_MAX_BYTES} بایت بیشتر است."
                    )

    actions = _shared.get_allowed_actions(tree)
    worst_len, worst = 0, ""
    aliases = tree.get("callback_aliases", {})
    for device in tree.get("device_line", {}):
        callback_id = aliases.get(device, device)
        for action in actions:
            for candidate in (
                f"{callback_id}{DEVICE_ACTION_SEPARATOR}{action}",
                f"{ADMIN_EDIT_FIELD_PREFIX}{DEVICE_ACTION_SEPARATOR}{callback_id}{DEVICE_ACTION_SEPARATOR}{action}",
            ):
                size = len(candidate.encode("utf-8"))
                if size > worst_len:
                    worst_len, worst = size, candidate
    if worst_len > CALLBACK_MAX_BYTES:
        raise ValueError(
            f"equipment_menu.json نامعتبر است: callback_data {worst!r} "
            f"{worst_len} بایت است و از سقف {CALLBACK_MAX_BYTES} بایت تلگرام بیشتر است."
        )


def _load_tree() -> dict:
    global _TREE
    if _TREE is None:
        tree = _shared.load_equipment_tree(
            Path(config.DATA_DIR) / "equipment_menu.json"
        )
        _validate_tree(tree)
        _validate_callback_lengths(tree)
        _TREE = tree
    return _TREE


def get_main_menu_rows() -> list:
    return _shared.get_main_menu_rows(_load_tree())


def is_menu(node_id: str) -> bool:
    return _shared.is_menu(_load_tree(), node_id)


def get_menu_rows(node_id: str) -> list:
    return _shared.get_menu_rows(_load_tree(), node_id)


def is_device(node_id: str) -> bool:
    return _shared.is_device(_load_tree(), node_id)


def get_device_line(node_id: str) -> str:
    return _shared.get_device_line(_load_tree(), node_id)


def get_device_detail_template() -> list:
    return _shared.get_device_detail_template(_load_tree())


def get_allowed_actions() -> frozenset:
    return _shared.get_allowed_actions(_load_tree())


def _callback_device_id(device: str) -> str:
    return _load_tree().get("callback_aliases", {}).get(device, device)


def encode_device_action(device: str, action: str) -> str:
    return f"{_callback_device_id(device)}{DEVICE_ACTION_SEPARATOR}{action}"


def encode_admin_edit_field(device: str, action: str) -> str:
    return (
        f"{ADMIN_EDIT_FIELD_PREFIX}{DEVICE_ACTION_SEPARATOR}"
        f"{_callback_device_id(device)}{DEVICE_ACTION_SEPARATOR}{action}"
    )


def decode_device_action(data: str):
    tree = _load_tree()
    parts = data.split(DEVICE_ACTION_SEPARATOR, 2)
    if len(parts) == 2:
        callback_id, action = parts
        legacy_line = None
    elif len(parts) == 3:
        callback_id, action, legacy_line = parts
    else:
        return None

    reverse_aliases = {alias: device for device, alias in tree.get("callback_aliases", {}).items()}
    device = reverse_aliases.get(callback_id, callback_id)
    if not _shared.is_device(tree, device) or action not in _shared.get_allowed_actions(tree):
        return None
    line = _shared.get_device_line(tree, device)
    allowed_legacy_lines = tree.get("legacy_device_lines", {}).get(device, [])
    if legacy_line is not None and legacy_line != line and legacy_line not in allowed_legacy_lines:
        return None
    return device, action, line


def decode_admin_edit_field(data: str):
    prefix = f"{ADMIN_EDIT_FIELD_PREFIX}{DEVICE_ACTION_SEPARATOR}"
    if not data.startswith(prefix):
        return None
    decoded = decode_device_action(data[len(prefix):])
    if decoded is None:
        return None
    device, action, _line = decoded
    return device, action
