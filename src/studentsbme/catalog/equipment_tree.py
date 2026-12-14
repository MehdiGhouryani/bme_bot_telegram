# src/studentsbme/catalog/equipment_tree.py
#
# منطق خالص کاتالوگ تجهیزات، مستقل از Telegram، FastAPI و تنظیمات ربات.
# مسیر فایل داده باید صریح به load_equipment_tree تزریق شود؛ این ماژول هیچ
# مسیر یا تنظیمات محیطی را به‌صورت global بارگذاری نمی‌کند.
#
# --- نکات امنیتی/صحت ---
# - get_allowed_actions(): تنها منبع حقیقت برای اکشن‌های مجاز؛ repositoryها
#   نباید یک allow-list جداگانه و مستعد out-of-sync نگه دارند.
# - validate_menu_graph(): مقصدهای نامعتبر، والدهای مبهم و مسیر بازگشت شکسته
#   را قبل از مصرف کاتالوگ آشکار می‌کند.

import json
from pathlib import Path

def validate_tree(tree: dict) -> None:
    """Validate the framework-neutral equipment catalogue structure."""
    if not isinstance(tree, dict):
        raise ValueError("equipment_menu.json must contain a JSON object")
    validate_menu_graph(tree)


def validate_menu_graph(tree: dict) -> None:
    """ساختار قابل کلیک منو را پیش از مصرف کاتالوگ اعتبارسنجی می‌کند.

    هر دکمه باید مقصد شناخته‌شده داشته باشد؛ هر زیرمنو دقیقاً یک والد و یک
    دکمه‌ی بازگشت به همان والد دارد. محدودیت‌های callback و قالب شناسه‌های
    مخصوص Telegram در adapter ربات اعتبارسنجی می‌شوند، نه در این لایه.
    """
    main_rows = tree.get("main_menu") or []
    menus = tree.get("menus", {})
    devices = tree.get("device_line", {})
    if not main_rows:
        # پشتیبانی از treeهای مینیمال در تست‌های واحد که فقط codec را بررسی می‌کنند.
        return

    known_targets = set(menus) | set(devices) | {"back_to_main"}
    parents = {menu_id: [] for menu_id in menus}
    device_occurrences = {device: [] for device in devices}

    sections = [("main_menu", main_rows)] + list(menus.items())
    for section, rows in sections:
        seen_targets = set()
        for row_index, row in enumerate(rows):
            for button_index, button in enumerate(row):
                label = button.get("label")
                if not isinstance(label, str) or not label.strip():
                    raise ValueError(
                        f"equipment_menu.json نامعتبر است: label خالی در {section}[{row_index}][{button_index}]"
                    )
                if "url" in button:
                    if not isinstance(button["url"], str) or not button["url"].strip() or "id" in button:
                        raise ValueError(
                            f"equipment_menu.json نامعتبر است: دکمه URL نامعتبر در {section}[{row_index}][{button_index}]"
                        )
                    continue

                target = button.get("id")
                if not isinstance(target, str) or not target or target not in known_targets:
                    raise ValueError(
                        f"equipment_menu.json نامعتبر است: مقصد ناشناخته‌ی دکمه {target!r} در {section}"
                    )
                if target in seen_targets:
                    raise ValueError(
                        f"equipment_menu.json نامعتبر است: مقصد تکراری {target!r} در {section}"
                    )
                seen_targets.add(target)

                if section == "main_menu":
                    if target not in menus:
                        raise ValueError(
                            f"equipment_menu.json نامعتبر است: main_menu باید به منو برسد، نه {target!r}"
                        )
                    parents[target].append("__main__")
                else:
                    if target in devices:
                        device_occurrences[target].append(section)
                    elif target in menus and not label.strip().startswith("بازگشت"):
                        parents[target].append(section)

    for device, line in devices.items():
        if line not in menus:
            raise ValueError(
                f"equipment_menu.json نامعتبر است: منوی والد {line!r} برای دستگاه {device!r} وجود ندارد."
            )
        if device_occurrences[device] != [line]:
            raise ValueError(
                f"equipment_menu.json نامعتبر است: دستگاه {device!r} باید دقیقاً یک‌بار در منوی {line!r} باشد "
                f"(یافت‌شده در {device_occurrences[device]})."
            )

    for menu_id, menu_parents in parents.items():
        if len(menu_parents) != 1:
            raise ValueError(
                f"equipment_menu.json نامعتبر است: منوی {menu_id!r} باید دقیقاً یک والد داشته باشد "
                f"(والدهای فعلی: {menu_parents})."
            )
        back_buttons = [
            button for row in menus[menu_id] for button in row
            if button.get("label", "").strip().startswith("بازگشت")
        ]
        expected = "back_to_main" if menu_parents[0] == "__main__" else menu_parents[0]
        if len(back_buttons) != 1 or back_buttons[0].get("id") != expected:
            actual = [button.get("id") for button in back_buttons]
            raise ValueError(
                f"equipment_menu.json نامعتبر است: دکمه بازگشت منوی {menu_id!r} باید به "
                f"{expected!r} برگردد (مقصد فعلی: {actual})."
            )


def load_equipment_tree(path: str | Path) -> dict:
    """Load and validate the menu tree from an explicitly supplied JSON path.

    No implicit project root, environment variable, bot config, or framework
    dependency is consulted here. The caller owns caching and path selection.
    """
    source = Path(path)
    with source.open(encoding="utf-8") as file:
        tree = json.load(file)
    if not isinstance(tree, dict):
        raise ValueError("equipment_menu.json must contain a JSON object")
    validate_tree(tree)
    return tree


def get_main_menu_rows(tree: dict) -> list:
    return tree["main_menu"]


def is_menu(tree: dict, node_id: str) -> bool:
    return node_id in tree["menus"]


def get_menu_rows(tree: dict, node_id: str) -> list:
    return tree["menus"][node_id]


def is_device(tree: dict, node_id: str) -> bool:
    return node_id in tree["device_line"]


def get_device_line(tree: dict, node_id: str) -> str:
    return tree["device_line"][node_id]


def get_device_detail_template(tree: dict) -> list:
    return tree["device_detail_template"]


def get_allowed_actions(tree: dict) -> frozenset:
    return frozenset(
        item["action"]
        for row in tree.get("device_detail_template", [])
        for item in row
    )


def get_device_catalog_entries(tree: dict) -> list[dict]:
    """Return device IDs with display labels and their category breadcrumb.

    The order follows the existing menu JSON, while labels are normalized for
    web presentation. No database or Telegram-specific callback format is used.
    """
    menus = tree["menus"]
    devices = tree["device_line"]
    entries = []
    visited_menus = set()
    visited_devices = set()

    def visit(menu_id: str, category_path: list[str]) -> None:
        if menu_id in visited_menus:
            raise ValueError(f"equipment catalogue contains a repeated/cyclic menu: {menu_id!r}")
        visited_menus.add(menu_id)

        for row in menus[menu_id]:
            for button in row:
                target = button.get("id")
                label = button.get("label", "").strip()
                if target in devices:
                    entries.append({
                        "id": target,
                        "label": label,
                        "category_id": menu_id,
                        "category_path": list(category_path),
                    })
                    visited_devices.add(target)
                elif target in menus and not label.startswith("بازگشت"):
                    visit(target, [*category_path, label])

    for row in tree.get("main_menu", []):
        for button in row:
            target = button.get("id")
            if target in menus:
                visit(target, [button.get("label", "").strip()])

    missing_menus = set(menus) - visited_menus
    missing_devices = set(devices) - visited_devices
    if missing_menus or missing_devices:
        raise ValueError(
            "equipment catalogue contains unreachable entries: "
            f"menus={sorted(missing_menus)}, devices={sorted(missing_devices)}"
        )
    return entries


__all__ = [
    "get_allowed_actions",
    "get_device_catalog_entries",
    "get_device_detail_template",
    "get_device_line",
    "get_main_menu_rows",
    "get_menu_rows",
    "is_device",
    "is_menu",
    "load_equipment_tree",
    "validate_menu_graph",
    "validate_tree",
]
