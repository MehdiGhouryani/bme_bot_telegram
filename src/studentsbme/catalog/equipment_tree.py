# src/studentsbme/catalog/equipment_tree.py
#
# منطق خالص کاتالوگ تجهیزات، مستقل از Telegram، FastAPI و تنظیمات ربات.
# مسیر فایل داده باید صریح به load_equipment_tree تزریق شود؛ این ماژول هیچ
# مسیر یا تنظیمات محیطی را به‌صورت global بارگذاری نمی‌کند.
#
# --- نکات امنیتی/صحت ---
# - get_allowed_actions(): تنها منبع حقیقت برای اکشن‌های مجاز؛ دیگر به‌صورت
#   جداگانه در equipment_repository.py هاردکد نیست (قبلاً می‌توانست out-of-sync
#   شود اگر کسی فقط JSON را ویرایش می‌کرد).
# - encode_device_action()/decode_device_action(): قالب callback_data سطح ۳
#   ("device:action") فقط در یک نقطه تعریف شده؛ ساخت و parse هر دو از
#   همین دو تابع عبور می‌کنند.
# - _validate_tree(): هنگام بارگذاری، مطمئن می‌شویم هیچ شناسه‌ای شامل جداکننده
#   نیست — وگرنه encode/decode بی‌صدا نتیجه‌ی غلط می‌دهند. اگر نقض شود، بلافاصله
#   یک ValueError واضح می‌دهد (fail-fast) به‌جای شکست خاموش در زمان اجرا.

import json

from pathlib import Path

# جداکننده‌ی فرمت callback_data سطح ۳: "device{SEP}action"
DEVICE_ACTION_SEPARATOR = ":"

# پیشوند callback دکمه‌ی ✏️ ادمین: "admin_edit_field:device:action"
ADMIN_EDIT_FIELD_PREFIX = "admin_edit_field"

# سقف طول callback_data تلگرام (بایت UTF-8). بیشتر از این، تلگرام دکمه را رد
# می‌کند و کاربر Button_data_invalid می‌بیند.
CALLBACK_MAX_BYTES = 64


def validate_tree(tree: dict) -> None:
    all_ids = set(tree.get("menus", {}).keys()) | set(tree.get("device_line", {}).keys())
    bad_ids = sorted(i for i in all_ids if DEVICE_ACTION_SEPARATOR in i)
    if bad_ids:
        raise ValueError(
            f"equipment_menu.json نامعتبر است: شناسه(های) {bad_ids} شامل کاراکتر "
            f"'{DEVICE_ACTION_SEPARATOR}' هستند که با فرمت callback_data "
            f"(device{DEVICE_ACTION_SEPARATOR}action{DEVICE_ACTION_SEPARATOR}line) تداخل دارد."
        )

    # اکشن‌های داخل قالب هم نباید جداکننده داشته باشند (همان دلیل بالا)
    all_actions = {item["action"] for row in tree.get("device_detail_template", []) for item in row}
    bad_actions = sorted(a for a in all_actions if DEVICE_ACTION_SEPARATOR in a)
    if bad_actions:
        raise ValueError(
            f"equipment_menu.json نامعتبر است: اکشن(های) {bad_actions} در device_detail_template "
            f"شامل کاراکتر '{DEVICE_ACTION_SEPARATOR}' هستند."
        )

    validate_menu_graph(tree)


def validate_menu_graph(tree: dict) -> None:
    """ساختار قابل کلیک منو را قبل از شروع بات اعتبارسنجی می‌کند.

    هر callback باید مقصد شناخته‌شده و حداکثر ۶۴ بایت داشته باشد؛ هر زیرمنو
    دقیقاً یک والد و یک دکمه‌ی بازگشت به همان والد دارد. این چک‌ها خطای تایپی
    در JSON را به‌جای تبدیل‌شدن به «دکمه کار نمی‌کند»، هنگام startup آشکار می‌کنند.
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
                size = len(target.encode("utf-8"))
                if size > CALLBACK_MAX_BYTES:
                    raise ValueError(
                        f"equipment_menu.json نامعتبر است: callback_data دکمه {target!r} "
                        f"{size} بایت است و از سقف {CALLBACK_MAX_BYTES} بایت بیشتر است."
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


def validate_callback_lengths(tree: dict) -> None:
    """بدترین callback هر ترکیب (دستگاه × اکشن) باید زیر سقف تلگرام بماند.

    دو فرمت بررسی می‌شود: دکمه‌ی جزئیات (device:action) و دکمه‌ی ✏️ ادمین
    (admin_edit_field:device:action). شکست این چک یعنی بات بالا نمی‌آید
    (fail-fast) — بهتر از این‌که کاربر در runtime با Button_data_invalid روبه‌رو شود.
    """
    actions = {item["action"] for row in tree.get("device_detail_template", []) for item in row}
    worst_len, worst = 0, ""
    for device in tree.get("device_line", {}):
        for action in actions:
            for candidate in (
                f"{device}{DEVICE_ACTION_SEPARATOR}{action}",
                f"{ADMIN_EDIT_FIELD_PREFIX}{DEVICE_ACTION_SEPARATOR}{device}{DEVICE_ACTION_SEPARATOR}{action}",
            ):
                size = len(candidate.encode("utf-8"))
                if size > worst_len:
                    worst_len, worst = size, candidate
    if worst_len > CALLBACK_MAX_BYTES:
        raise ValueError(
            f"equipment_menu.json نامعتبر است: callback_data {worst!r} "
            f"{worst_len} بایت است و از سقف {CALLBACK_MAX_BYTES} بایت تلگرام بیشتر است."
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
    validate_callback_lengths(tree)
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
        for row in tree["device_detail_template"]
        for item in row
    )


def encode_device_action(device: str, action: str) -> str:
    """قالب callback_data سطح ۳ را در یک نقطه‌ی واحد می‌سازد — طرف مقابل
    decode_device_action است."""
    return f"{device}{DEVICE_ACTION_SEPARATOR}{action}"


def decode_device_action(tree: dict, data: str):
    """Decode current and legacy callbacks against the supplied catalogue."""
    parts = data.split(DEVICE_ACTION_SEPARATOR, 2)
    if len(parts) == 2:
        device, action = parts
        legacy_line = None
    elif len(parts) == 3:
        device, action, legacy_line = parts
    else:
        return None

    if not is_device(tree, device) or action not in get_allowed_actions(tree):
        return None
    line = get_device_line(tree, device)
    if legacy_line is not None and legacy_line != line:
        return None
    return device, action, line


def decode_admin_edit_field(tree: dict, data: str):
    """Decode current and legacy admin-edit callback formats."""
    prefix = f"{ADMIN_EDIT_FIELD_PREFIX}{DEVICE_ACTION_SEPARATOR}"
    if not data.startswith(prefix):
        return None
    decoded = decode_device_action(tree, data[len(prefix):])
    if decoded is None:
        return None
    device, action, _line = decoded
    return device, action

__all__ = [
    "ADMIN_EDIT_FIELD_PREFIX",
    "CALLBACK_MAX_BYTES",
    "DEVICE_ACTION_SEPARATOR",
    "decode_admin_edit_field",
    "decode_device_action",
    "encode_device_action",
    "get_allowed_actions",
    "get_device_detail_template",
    "get_device_line",
    "get_main_menu_rows",
    "get_menu_rows",
    "is_device",
    "is_menu",
    "load_equipment_tree",
    "validate_callback_lengths",
    "validate_menu_graph",
    "validate_tree",
]
