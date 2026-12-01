# src/bme_bot/equipment_tree.py
#
# داده و منطق خالص درخت تجهیزات (بدون هیچ وابستگی به telegram)، خوانده‌شده از
# data/equipment_menu.json.
#
# چرا این ماژول جدا از keyboards/menu_builder.py است؟
# db/equipment_repository.py (لایه‌ی دیتابیس) برای اعتبارسنجی «اکشن‌های
# مجاز» باید بداند device_detail_template چیست — اگر این منطق داخل
# keyboards/menu_builder.py می‌ماند، لایه‌ی db مجبور می‌شد از لایه‌ی نمایش
# (keyboards) importکند که جهت وابستگی اشتباهی است (داده نباید به UI وابسته
# باشد). این ماژول آن منطق خالص (بدون telegram) را جدا نگه می‌دارد تا هم
# db/equipment_repository.py و هم keyboards/menu_builder.py بدون مشکل
# لایه‌بندی از آن استفاده کنند.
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

from . import config

_TREE = None

# جداکننده‌ی فرمت callback_data سطح ۳: "device{SEP}action"
DEVICE_ACTION_SEPARATOR = ":"

# پیشوند callback دکمه‌ی ✏️ ادمین: "admin_edit_field:device:action"
ADMIN_EDIT_FIELD_PREFIX = "admin_edit_field"

# سقف طول callback_data تلگرام (بایت UTF-8). بیشتر از این، تلگرام دکمه را رد
# می‌کند و کاربر Button_data_invalid می‌بیند.
CALLBACK_MAX_BYTES = 64


def _validate_tree(tree: dict) -> None:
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

    _validate_menu_graph(tree)


def _validate_menu_graph(tree: dict) -> None:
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


def _validate_callback_lengths(tree: dict) -> None:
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


def _load_tree() -> dict:
    global _TREE
    if _TREE is None:
        path = f"{config.DATA_DIR}/equipment_menu.json"
        with open(path, encoding="utf-8") as f:
            tree = json.load(f)
        _validate_tree(tree)
        _validate_callback_lengths(tree)
        _TREE = tree
    return _TREE


def get_main_menu_rows() -> list:
    """چیدمان خام (لیست ردیف‌های {label, id}) کیبورد سطح ۰."""
    return _load_tree()["main_menu"]


def is_menu(node_id: str) -> bool:
    """آیا این شناسه یک «منو»ست (سطح ۰/۱ درخت — معادل کلیدهای keyboard_map قدیمی)."""
    return node_id in _load_tree()["menus"]


def get_menu_rows(node_id: str) -> list:
    """چیدمان خام یک منوی مشخص (سطح ۱ یا ۲ درخت)."""
    return _load_tree()["menus"][node_id]


def is_device(node_id: str) -> bool:
    """آیا این شناسه یک «دستگاه» برگ درخت است (معادل کلیدهای combined_callback_map قدیمی)."""
    return node_id in _load_tree()["device_line"]


def get_device_line(node_id: str) -> str:
    """دسته‌بندی (line) مربوط به یک دستگاه را برمی‌گرداند."""
    return _load_tree()["device_line"][node_id]


def get_device_detail_template() -> list:
    """قالب خام ۷-اکشنی جزئیات دستگاه (لیست ردیف‌های {label, action})."""
    return _load_tree()["device_detail_template"]


def get_allowed_actions() -> frozenset:
    """اکشن‌های مجاز جزئیات دستگاه — تنها منبع حقیقت (به‌جای یک لیست هاردکد جدا
    در equipment_repository.py که می‌توانست از این‌جا out-of-sync شود)."""
    tree = _load_tree()
    return frozenset(item["action"] for row in tree["device_detail_template"] for item in row)


def encode_device_action(device: str, action: str) -> str:
    """قالب callback_data سطح ۳ را در یک نقطه‌ی واحد می‌سازد — طرف مقابل
    decode_device_action است."""
    return f"{device}{DEVICE_ACTION_SEPARATOR}{action}"


def decode_device_action(data: str):
    """معکوس encode_device_action. در صورت فرمت نامعتبر None برمی‌گرداند،
    وگرنه tuple (device, action, line)."""
    parts = data.split(DEVICE_ACTION_SEPARATOR, 2)
    if len(parts) == 2:
        device, action = parts
        legacy_line = None
    elif len(parts) == 3:
        # فرمت قدیمی device:action:line — هنوز روی دکمه‌های چت‌های قبلی هست.
        device, action, legacy_line = parts
    else:
        return None

    # اعتبارسنجی سخت، نه فقط تعداد تکه‌ها: route() همه‌ی callbackها را از این
    # تابع رد می‌کند. بدون این چک، callbackهای دیگری که یک ':' دارند (مثل
    # admin_edit_field:... یا maint_*) به‌اشتباه به مسیر دستگاه می‌افتادند.
    if not is_device(device) or action not in get_allowed_actions():
        return None
    line = get_device_line(device)
    if legacy_line is not None and legacy_line != line:
        return None
    return device, action, line


def decode_admin_edit_field(data: str):
    """callback دکمه‌ی ✏️ ادمین را parse می‌کند و (device, action) یا None برمی‌گرداند.

    فرمت جدید: admin_edit_field:device:action
    فرمت قدیمی (روی دکمه‌های چت‌های قبلی): admin_edit_field:device:action:line
    که line در خروجی لازم نیست؛ مرجع آن همیشه device_line است.
    """
    prefix = f"{ADMIN_EDIT_FIELD_PREFIX}{DEVICE_ACTION_SEPARATOR}"
    if not data.startswith(prefix):
        return None
    decoded = decode_device_action(data[len(prefix):])
    if decoded is None:
        return None
    device, action, _line = decoded
    return device, action
