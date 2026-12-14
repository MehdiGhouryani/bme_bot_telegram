# src/bme_bot/equipment_tree.py
#
# سازگاری‌ساز تلگرام برای کاتالوگ مشترک StudentsBME.
#
# این ماژول عمداً API قبلی bme_bot.equipment_tree را حفظ می‌کند تا
# handlerها، keyboardها، repository دیتابیس و تست‌های فعلی بدون تغییر رفتار
# ادامه دهند. منطق اعتبارسنجی و codec در studentsbme.catalog.equipment_tree
# قرار دارد و فقط انتخاب مسیر/کش داده متعلق به adapter ربات است.

from pathlib import Path

from . import config
from studentsbme.catalog import equipment_tree as _shared

_TREE = None

DEVICE_ACTION_SEPARATOR = _shared.DEVICE_ACTION_SEPARATOR
ADMIN_EDIT_FIELD_PREFIX = _shared.ADMIN_EDIT_FIELD_PREFIX
CALLBACK_MAX_BYTES = _shared.CALLBACK_MAX_BYTES


def _load_tree() -> dict:
    """بارگذاری تنبل کاتالوگ با مسیر تنظیم‌شده برای ربات؛ کش در adapter می‌ماند."""
    global _TREE
    if _TREE is None:
        _TREE = _shared.load_equipment_tree(
            Path(config.DATA_DIR) / "equipment_menu.json"
        )
    return _TREE


def _validate_tree(tree: dict) -> None:
    return _shared.validate_tree(tree)


def _validate_menu_graph(tree: dict) -> None:
    return _shared.validate_menu_graph(tree)


def _validate_callback_lengths(tree: dict) -> None:
    return _shared.validate_callback_lengths(tree)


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


def encode_device_action(device: str, action: str) -> str:
    return _shared.encode_device_action(device, action)


def decode_device_action(data: str):
    return _shared.decode_device_action(_load_tree(), data)


def decode_admin_edit_field(data: str):
    return _shared.decode_admin_edit_field(_load_tree(), data)
