# tools/check_equipment_db.py
#
# بررسی تطبیق یک فایل medical_device.db با «قرارداد» واقعی کد — قبل از این‌که
# روی سرور جایگزین دیتابیس فعلی بشه. فقط می‌خونه (فایل ورودی رو تغییر نمی‌ده).
#
#   PYTHONPATH=src python tools/check_equipment_db.py path/to/medical_device.db
#   PYTHONPATH=src python tools/check_equipment_db.py in.db --fix out.db
#
# --fix یک *کپی* (out.db) می‌سازد و فقط این دو تبدیل مکانیکی را روش انجام
# می‌دهد، بعد دوباره بررسی می‌کند: (۱) ستون definition از سینتکس Rich به legacy
# (** → *)؛ (۲) عکس‌های WebP به JPEG (نیاز به Pillow). هیچ متن/ردیف دیگری
# تغییر نمی‌کند.
#
# قرارداد (از کد):
# - جدول information با ستون‌های name + همه‌ی اکشن‌های device_detail_template +
#   photo (equipment_repository). ردیف هر دستگاه با name == شناسه‌ی دستگاه در
#   data/equipment_menu.json (device_line).
# - «معرفی» (definition) در صورت وجود عکس به‌صورت کپشن Markdown قدیمی فرستاده
#   می‌شود؛ اگر عکس نباشد یا ارسال آن شکست بخورد، متن در پیام جداگانه با
#   Markdown قدیمی/متن ساده نمایش داده می‌شود. پس نبود عکس خطای مسدودکننده نیست.
# - بقیه‌ی اکشن‌ها ابتدا Rich Markdown و در صورت شکست Markdown قدیمی و در نهایت
#   متن ساده می‌شوند؛ ایرادهای قالب‌بندی به‌صورت warning گزارش می‌شوند.
#
# خروجی: errors (باید قبل از استقرار رفع بشن) و warnings (آگاهی/تصمیم شما).
# کد خروج ۱ اگه error وجود داشته باشه.

import re
import sqlite3
import sys

MAX_CAPTION_UTF16 = 1024
MAX_RICH_BYTES = 32768
MAX_PLAIN_UTF16 = 4096
MAX_PHOTO_BYTES = 10 * 1024 * 1024  # سقف عکس در Bot API

_IMAGE_MAGICS = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")
_WEBP_MAGIC_PREFIX = b"RIFF"  # RIFF....WEBP
_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEPARATOR = re.compile(r"^\s*\|(\s*:?-{3,}:?\s*\|)+\s*$")


def _is_webp(head: bytes) -> bool:
    return head.startswith(_WEBP_MAGIC_PREFIX) and head[8:12] == b"WEBP"


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _text_value(value, *, name: str, column: str, warnings: list[str]) -> str | None:
    """SQLite اجازه می‌دهد در ستون TEXT مقدار BLOB/عدد هم ذخیره شود."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    warnings.append(
        f"{name}.{column}: نوع ذخیره‌شده {type(value).__name__} است؛ "
        "در زمان نمایش به متن تبدیل می‌شود"
    )
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    return str(value)


def _unescaped(text: str) -> str:
    """متن بدون کاراکترهای escape‌شده با بک‌اسلش (برای شمارش نشانه‌های legacy)."""
    return re.sub(r"\\.", "", text, flags=re.DOTALL)


def definition_legacy_problems(text: str) -> list[str]:
    """مشکلاتی که یک متن «معرفی» رو برای parse_mode=MARKDOWN (V1) خراب می‌کنه."""
    problems = []
    if "**" in text:
        problems.append("بولد دو‌ستاره (**) — در Markdown قدیمی بولد یک ستاره است")
    body = _unescaped(text)
    if body.count("*") % 2:
        problems.append("تعداد * جفت نیست")
    for ch, name in (("_", "_"), ("`", "backtick"), ("[", "[")):
        if ch in body:
            problems.append(f"{name} بدون escape (در legacy باید جفت/escape بشه)")
    if _utf16_len(text) > MAX_CAPTION_UTF16:
        problems.append(f"طول {_utf16_len(text)} > {MAX_CAPTION_UTF16} (سقف کپشن)")
    return problems


def rich_problems(text: str) -> list[str]:
    """بررسی ساختاری ارزان برای Rich Markdown (نه جایگزین parse واقعی تلگرام)."""
    problems = []
    if len(text.encode("utf-8")) > MAX_RICH_BYTES:
        problems.append(f"بیش از {MAX_RICH_BYTES} بایت")
    if text.count("**") % 2:
        problems.append("تعداد ** جفت نیست")

    lines = text.split("\n")
    i = 0
    while i < len(lines):
        if _TABLE_LINE.match(lines[i]):
            j = i
            while j < len(lines) and _TABLE_LINE.match(lines[j]):
                j += 1
            block = lines[i:j]

            def cells(line):
                return len(re.split(r"(?<!\\)\|", line.strip())[1:-1])

            if len(block) < 2 or not _TABLE_SEPARATOR.match(block[1]):
                problems.append("جدول بدون ردیف جداکننده‌ی |---|")
            if any(cells(line) != cells(block[0]) for line in block):
                problems.append("تعداد ستون‌های جدول در ردیف‌ها یکسان نیست")
            if i > 0 and lines[i - 1].strip():
                problems.append("جدول بدون خط خالی قبل از خودش")
            i = j
        else:
            i += 1
    return problems


def check_database(db_path: str, tree: dict, allowed_actions: set[str]) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    info: dict = {}

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            errors.append("integrity_check دیتابیس ناموفق است")

        columns = {r[1] for r in conn.execute("PRAGMA table_info(information)")}
        needed = {"name", "photo"} | set(allowed_actions)
        if not columns:
            errors.append("جدول information وجود ندارد")
            return {"errors": errors, "warnings": warnings, "info": info}
        missing_cols = sorted(needed - columns)
        if missing_cols:
            errors.append(f"ستون(های) لازم در جدول نیست: {missing_cols}")
            return {"errors": errors, "warnings": warnings, "info": info}

        action_cols = sorted(allowed_actions)
        select = ", ".join(["id", "name", "photo", *action_cols])
        rows = [dict(zip(["id", "name", "photo", *action_cols], r))
                for r in conn.execute(f"SELECT {select} FROM information ORDER BY id")]

        maintenance_tables = (
            "device_maintenance_status",
            "device_maintenance_items",
            "device_maintenance_sections",
            "device_maintenance_revisions",
        )
        maintenance_rows = {}
        maintenance_devices = set()
        for table in maintenance_tables:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if not exists:
                continue
            table_columns = {
                row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')
            }
            if "device_name" not in table_columns:
                warnings.append(f"{table}: ستون device_name وجود ندارد")
                continue
            count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            names = {
                row[0] for row in conn.execute(
                    f'SELECT DISTINCT device_name FROM "{table}" '
                    "WHERE device_name IS NOT NULL"
                )
            }
            maintenance_devices.update(names)
            maintenance_rows[table] = {"rows": count, "devices": len(names)}
    finally:
        conn.close()

    info["rows"] = len(rows)
    info["maintenance_tables"] = maintenance_rows
    info["maintenance_device_names"] = sorted(maintenance_devices)
    by_name: dict[str, list[dict]] = {}
    for r in rows:
        name = r["name"]
        if not name or name != name.strip():
            errors.append(f"ردیف id={r['id']}: name خالی یا با فاصله‌ی اضافه")
            continue
        by_name.setdefault(name, []).append(r)

    for name, group in by_name.items():
        if len(group) > 1:
            errors.append(f"name تکراری '{name}' (id ها: {[g['id'] for g in group]})")

    # --- تطبیق با درخت منو ---
    menus = tree["menus"]
    device_line = tree["device_line"]
    button_ids = {b["id"] for rows_ in menus.values() for row in rows_ for b in row}
    reachable = sorted(d for d in device_line if d in button_ids)
    info["reachable_devices"] = len(reachable)

    missing = [d for d in reachable if d not in by_name]
    if missing:
        warnings.append(f"دستگاه‌های موجود در منو که ردیف ندارند ({len(missing)}): {missing}")
    extra = sorted(n for n in by_name if n not in reachable)
    if extra:
        warnings.append(f"ردیف‌هایی که در هیچ دکمه‌ی منویی نیستند ({len(extra)}): {extra}")

    maintenance_unknown = sorted(maintenance_devices - set(device_line))
    maintenance_without_info = sorted(maintenance_devices - set(by_name))
    info["maintenance_references"] = {
        "unknown_menu_devices": maintenance_unknown,
        "without_equipment_row": maintenance_without_info,
    }
    if maintenance_unknown:
        warnings.append(
            f"ارجاع تعمیرات به شناسه‌های خارج از منو ({len(maintenance_unknown)}): "
            f"{maintenance_unknown}"
        )
    if maintenance_without_info:
        warnings.append(
            f"دستگاه‌های دارای تعمیرات ولی بدون ردیف اطلاعات ({len(maintenance_without_info)}): "
            f"{maintenance_without_info}"
        )

    # --- محتوای هر ردیف ---
    for name, group in by_name.items():
        r = group[0]
        photo = r["photo"]
        definition = r["definition"]

        definition = _text_value(
            r["definition"], name=name, column="definition", warnings=warnings,
        )
        if definition:
            for p in definition_legacy_problems(definition):
                warnings.append(f"{name}.definition: {p} — در نمایش از fallback استفاده می‌شود")
            if not photo:
                warnings.append(
                    f"{name}.definition: عکس ندارد؛ متن معرفی در پیام متنی نمایش داده می‌شود"
                )
        elif name in reachable:
            warnings.append(
                f"{name}.definition: متن معرفی خالی است؛ کاربر فقط پیام «اطلاعاتی یافت نشد» می‌بیند"
            )

        if photo:
            if not definition:
                warnings.append(f"{name}.photo: عکس دارد ولی متن معرفی خالی است")
            if isinstance(photo, str):
                warnings.append(
                    f"{name}.photo: مقدار متنی است (file_id/URL)؛ اعتبار remote در بررسی آفلاین ممکن نیست"
                )
            elif isinstance(photo, (bytes, bytearray, memoryview)):
                head = bytes(photo[:12])
                if _is_webp(head):
                    warnings.append(
                        f"{name}.photo: فرمت WebP است؛ ممکن است ارسال عکس رد شود و متن جایگزین شود"
                    )
                elif not head.startswith(_IMAGE_MAGICS):
                    warnings.append(
                        f"{name}.photo: امضای JPEG/PNG شناخته نشد؛ متن معرفی همچنان fallback دارد"
                    )
                if len(photo) > MAX_PHOTO_BYTES:
                    warnings.append(
                        f"{name}.photo: بزرگ‌تر از {MAX_PHOTO_BYTES} بایت؛ ارسال عکس ممکن است رد شود"
                    )
            else:
                warnings.append(
                    f"{name}.photo: نوع پشتیبانی‌نشده {type(photo).__name__}؛ متن معرفی fallback دارد"
                )

        for col in action_cols:
            if col == "definition":
                continue
            text = _text_value(r[col], name=name, column=col, warnings=warnings)
            if not text:
                if name in reachable:
                    warnings.append(f"{name}.{col}: خالی")
                continue
            for p in rich_problems(text):
                warnings.append(f"{name}.{col}: {p} — fallback به Markdown/متن ساده انجام می‌شود")
            if _utf16_len(text) > MAX_PLAIN_UTF16:
                warnings.append(
                    f"{name}.{col}: {_utf16_len(text)} واحد UTF-16؛ محتوا در چند پیام ارسال می‌شود"
                )
    return {"errors": errors, "warnings": warnings, "info": info}


def _webp_to_jpeg(data: bytes) -> bytes:
    import io

    from PIL import Image  # lazy: فقط برای --fix لازم است، نه برای بررسی

    image = Image.open(io.BytesIO(data)).convert("RGB")
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=95, optimize=True)
    return out.getvalue()


_BOLD_ONLY_LINE = re.compile(r"^\*\*(?P<t>[^*\n]{1,80}?)\*\*\s*[:：]?\s*$")
RICH_COLUMNS = ("types", "structure", "operation", "advantages_disadvantages", "safety", "related_technologies")


def promote_headings(text: str) -> str:
    """خطی که فقط یک عبارت بولد است (مثل **✅ مزایا**) در Rich Markdown درشت
    نمی‌شود؛ فقط `## ` تیتر واقعی می‌سازد. این خط‌ها به `## ` تبدیل می‌شوند و
    اطراف هر تیتر یک خط خالی تضمین می‌شود."""
    lines = []
    for ln in text.split("\n"):
        m = None if ln.startswith((" ", "\t")) else _BOLD_ONLY_LINE.match(ln.strip())
        if m:
            title = m.group("t").strip().rstrip(":：").strip()
            if lines and lines[-1].strip():
                lines.append("")
            lines.append(f"## {title}")
            lines.append("\x00")  # نشانه‌ی «خط خالی بعد از تیتر»؛ در پایان درست می‌شود
        else:
            lines.append(ln)
    out = []
    for i, ln in enumerate(lines):
        if ln == "\x00":
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if nxt.strip():
                out.append("")
            continue
        out.append(ln)
    return "\n".join(out).strip()


def fix_database(src_path: str, dest_path: str) -> dict:
    """یک *کپی* از src می‌سازد و فقط (۱) ستون definition را از سینتکس Rich به
    legacy تبدیل می‌کند (** → *) و (۲) عکس‌های WebP را به JPEG. هیچ
    ستون/ردیف دیگری تغییر نمی‌کند. تعداد تغییرها را برمی‌گرداند."""
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(dest_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()

    conn = sqlite3.connect(dest_path)
    changed = {"definitions": 0, "photos": 0, "headings": 0, "fields": 0}
    try:
        for row_id, text, photo in conn.execute("SELECT id, definition, photo FROM information").fetchall():
            if isinstance(text, str) and "**" in text:
                conn.execute("UPDATE information SET definition = ? WHERE id = ?",
                             (text.replace("**", "*"), row_id))
                changed["definitions"] += 1
            for col in RICH_COLUMNS:
                (val,) = conn.execute(f"SELECT {col} FROM information WHERE id = ?", (row_id,)).fetchone()
                if not isinstance(val, str) or not val:
                    continue
                fixed = promote_headings(val)
                if fixed != val:
                    changed["headings"] += sum(1 for ln in fixed.split("\n") if ln.startswith("## ")) - sum(
                        1 for ln in val.split("\n") if ln.startswith("## "))
                    changed["fields"] += 1
                    conn.execute(f"UPDATE information SET {col} = ? WHERE id = ?", (fixed, row_id))
            # رشته‌ی غیرخالی می‌تواند Telegram file_id/URL باشد؛ فقط BLOB را
            # برای تبدیل WebP بررسی می‌کنیم.
            if isinstance(photo, (bytes, bytearray, memoryview)) and _is_webp(bytes(photo[:12])):
                conn.execute("UPDATE information SET photo = ? WHERE id = ?",
                             (_webp_to_jpeg(bytes(photo)), row_id))
                changed["photos"] += 1
        conn.commit()
    finally:
        conn.close()
    return changed


def main(argv: list[str]) -> int:
    from bme_bot import equipment_tree

    if not argv or argv[0].startswith("-"):
        print(__doc__ or "usage: check_equipment_db.py DB [--fix OUT_DB]")
        return 2
    db_path = argv[0]

    if "--fix" in argv:
        out = argv[argv.index("--fix") + 1]
        changed = fix_database(db_path, out)
        print(f"✂️  {changed['definitions']} متن «معرفی» → سینتکس legacy، "
              f"{changed['photos']} عکس WebP → JPEG، {changed['headings']} تیتر → ## در "
              f"{changed['fields']} فیلد  ⇒  {out}")
        db_path = out

    result = check_database(db_path, equipment_tree._load_tree(), set(equipment_tree.get_allowed_actions()))
    print(f"ردیف‌ها: {result['info'].get('rows')} | دستگاه‌های قابل‌دسترس در منو: "
          f"{result['info'].get('reachable_devices')}")
    maintenance = result["info"].get("maintenance_tables", {})
    if maintenance:
        counts = ", ".join(f"{name}={data['rows']}" for name, data in maintenance.items())
        devices = len(result["info"].get("maintenance_device_names", []))
        print(f"تعمیرات: {counts} | دستگاه‌های دارای ارجاع: {devices}")
        names = result["info"].get("maintenance_device_names", [])
        if names:
            print("دستگاه‌های دارای تعمیرات:", ", ".join(names))
    for w in result["warnings"]:
        print("⚠️ ", w)
    for e in result["errors"]:
        print("❌", e)
    print("✅ بدون error" if not result["errors"] else f"❌ {len(result['errors'])} error")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
