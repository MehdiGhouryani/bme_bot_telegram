# tests/test_equipment_repository.py
#
# این تست همان رگرسیونی است که برای رفع باگ SQL injection در
# equipment_repository.py لازم است: اثبات اینکه allow-list واقعاً جلوی
# تزریق نام ستون دلخواه را می‌گیرد — نه فقط در تئوری، بلکه با یک دیتابیس
# واقعی موقت.

import asyncio
import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import equipment_repository  # noqa: E402


@pytest.fixture
def temp_equipment_db(tmp_path, monkeypatch):
    db_path = tmp_path / "medical_device_test.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE information (
            name TEXT PRIMARY KEY,
            definition TEXT,
            photo TEXT,
            types TEXT,
            structure TEXT,
            operation TEXT,
            related_technologies TEXT,
            advantages_disadvantages TEXT,
            safety TEXT,
            secret_admin_column TEXT
        )"""
    )
    conn.execute(
        "INSERT INTO information VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            "xray", "تعریف اشعه ایکس", "photo_file_id", "انواع اشعه ایکس",
            "ساختار دستگاه", "نحوه عملکرد", "تکنولوژی مشابه", "مزایا و معایب",
            "نکات ایمنی", "TOP SECRET - should never leak",
        ),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))
    return db_path


@pytest.mark.asyncio
async def test_valid_action_returns_correct_text(temp_equipment_db):
    result = await equipment_repository.get_action_text("xray", "structure")
    assert result == "ساختار دستگاه"


@pytest.mark.asyncio
async def test_all_seven_allowed_actions_work(temp_equipment_db):
    for action in equipment_repository.ALLOWED_ACTIONS:
        result = await equipment_repository.get_action_text("xray", action)
        assert result is not None


@pytest.mark.asyncio
async def test_unlisted_column_is_rejected_even_if_it_exists_in_the_table(temp_equipment_db):
    """ستونی که واقعاً در جدول وجود دارد ولی در allow-list نیست (مثلاً یک ستون
    داخلی/حساس) نباید هرگز از طریق این تابع قابل خواندن باشد."""
    result = await equipment_repository.get_action_text("xray", "secret_admin_column")
    assert result is None


@pytest.mark.asyncio
async def test_sql_injection_attempt_via_callback_data_is_blocked(temp_equipment_db):
    """سناریوی حمله: یک کلاینت تلگرام دستکاری‌شده، مقداری
    غیر از دکمه‌های واقعی ربات در callback_data می‌فرستد. باید بدون خطا و بدون
    اجرای کوئری، None برگردد."""
    malicious_actions = [
        "name; DROP TABLE information;--",
        "definition, photo",
        "*",
        "(SELECT sqlite_version())",
        "structure -- comment",
    ]
    for action in malicious_actions:
        result = await equipment_repository.get_action_text("xray", action)
        assert result is None

    # مهم‌تر از همه: جدول هنوز باید سالم و دست‌نخورده باشد
    result_after = await equipment_repository.get_action_text("xray", "structure")
    assert result_after == "ساختار دستگاه"


@pytest.mark.asyncio
async def test_definition_with_photo_uses_fixed_columns_not_user_input(temp_equipment_db):
    result = await equipment_repository.get_definition_with_photo("xray")
    assert result == ("تعریف اشعه ایکس", "photo_file_id")


@pytest.mark.asyncio
async def test_missing_device_returns_none(temp_equipment_db):
    result = await equipment_repository.get_action_text("nonexistent_device", "structure")
    assert result is None


# --- update_action_text (دکمه‌ی ویرایش ادمین) ---

@pytest.mark.asyncio
async def test_update_action_text_creates_row_when_device_has_none_yet(tmp_path, monkeypatch):
    """رگرسیون: قبلاً این تابع فقط UPDATE می‌زد — اگه ردیف device اصلاً
    وجود نداشت، بی‌سروصدا ۰ ردیف تغییر می‌کرد و متن هیچ‌وقت ذخیره نمی‌شد،
    درحالی‌که فراخواننده (equipment_admin_edit.py) فکر می‌کرد ذخیره موفق
    بوده. الان باید upsert باشه: هم دستگاه هم مقدار ستون رو بسازه."""
    db_path = tmp_path / "empty.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE information (
            name TEXT PRIMARY KEY, definition TEXT, photo TEXT, types TEXT, structure TEXT,
            operation TEXT, related_technologies TEXT, advantages_disadvantages TEXT, safety TEXT
        )"""
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))

    # قبل از هر ویرایشی، دستگاه اصلاً وجود نداره
    assert await equipment_repository.get_action_text("new_device", "types") is None

    await equipment_repository.update_action_text("new_device", "types", "انواع تازه")

    assert await equipment_repository.get_action_text("new_device", "types") == "انواع تازه"
    raw = sqlite3.connect(db_path).execute(
        "SELECT COUNT(*) FROM information WHERE name = ?", ("new_device",)
    ).fetchone()[0]
    assert raw == 1  # دقیقاً یک ردیف ساخته شد، نه صفر و نه بیشتر


@pytest.mark.asyncio
async def test_update_action_text_works_even_when_name_has_no_unique_constraint(tmp_path, monkeypatch):
    """رگرسیون حیاتی: نسخه‌ی قبلی این تابع از `INSERT ... ON CONFLICT(name)
    ... DO UPDATE` استفاده می‌کرد که فرض می‌کرد ستون name یک PRIMARY
    KEY/UNIQUE واقعی روی جدول دیتابیس داره. یک لاگ production واقعی نشون
    داد این فرض غلطه — جدول واقعی چنین قیدی نداشت و *هر* ویرایش با
    `sqlite3.OperationalError: ON CONFLICT clause does not match any
    PRIMARY KEY or UNIQUE constraint` کرش می‌کرد (۱۰۰٪ خطا، نه یه مورد
    خاص). این تست عمداً جدولی *بدون* PRIMARY KEY/UNIQUE روی name می‌سازه
    تا این کلاس خطا دیگه هیچ‌وقت بی‌صدا برنگرده."""
    db_path = tmp_path / "no_constraint.db"
    conn = sqlite3.connect(db_path)
    # عمداً بدون PRIMARY KEY/UNIQUE روی name — دقیقاً شکل جدول واقعی که
    # باعث کرش production شد.
    conn.execute(
        "CREATE TABLE information (name TEXT, definition TEXT, structure TEXT, safety TEXT)"
    )
    conn.execute("INSERT INTO information (name, definition) VALUES ('xray', 'تعریف اولیه')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))

    # سناریوی ۱: ویرایش دستگاه موجود — دقیقاً همون چیزی که تو لاگ کرش کرد
    await equipment_repository.update_action_text("xray", "structure", "ساختار جدید")
    assert await equipment_repository.get_action_text("xray", "structure") == "ساختار جدید"

    # سناریوی ۲: دستگاه کاملاً جدید (نبود ردیف) — نباید دو بار insert بشه
    await equipment_repository.update_action_text("new_device", "safety", "ایمنی تازه")
    assert await equipment_repository.get_action_text("new_device", "safety") == "ایمنی تازه"

    raw_count = sqlite3.connect(db_path).execute("SELECT COUNT(*) FROM information").fetchone()[0]
    assert raw_count == 2  # دقیقاً دو ردیف، بدون تکرار


@pytest.mark.asyncio
async def test_update_action_text_fills_previously_empty_column_on_existing_device(temp_equipment_db):
    """همون سناریو، ولی برای دستگاهی که از قبل وجود داره ولی یه ستونش هنوز
    NULL/خالیه — باید بشه اون یکی رو هم بدون تاثیر روی بقیه‌ی ستون‌ها پر کرد."""
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET safety = NULL WHERE name = 'xray'")
    conn.commit()
    conn.close()
    assert await equipment_repository.get_action_text("xray", "safety") is None

    await equipment_repository.update_action_text("xray", "safety", "نکات ایمنی تازه")

    assert await equipment_repository.get_action_text("xray", "safety") == "نکات ایمنی تازه"
    # بقیه‌ی ستون‌های همون دستگاه نباید دست‌خورده باشن
    assert await equipment_repository.get_action_text("xray", "definition") == "تعریف اشعه ایکس"


@pytest.mark.asyncio
async def test_update_action_text_changes_stored_value(temp_equipment_db):
    await equipment_repository.update_action_text("xray", "structure", "ساختار جدید")

    result = await equipment_repository.get_action_text("xray", "structure")
    assert result == "ساختار جدید"


@pytest.mark.asyncio
async def test_update_action_text_rejects_stale_expected_value_without_overwriting_newer_edit(temp_equipment_db):
    applied = await equipment_repository.update_action_text(
        "xray", "structure", "ویرایش ادمین اول",
        expected_text="ساختار دستگاه", check_expected_text=True,
        operation_id="equipment-text-first", admin_id=42,
    )
    assert applied is True

    with pytest.raises(equipment_repository.ConcurrentEquipmentEditError):
        await equipment_repository.update_action_text(
            "xray", "structure", "ویرایش ادمین دوم",
            expected_text="ساختار دستگاه", check_expected_text=True,
            operation_id="equipment-text-second", admin_id=43,
        )

    assert await equipment_repository.get_action_text("xray", "structure") == "ویرایش ادمین اول"


@pytest.mark.asyncio
async def test_update_action_text_retry_is_idempotent_before_stale_value_check(temp_equipment_db):
    kwargs = {
        "expected_text": "ساختار دستگاه",
        "check_expected_text": True,
        "operation_id": "equipment-text-retry",
        "admin_id": 42,
    }
    first = await equipment_repository.update_action_text("xray", "structure", "نسخهٔ ذخیره‌شده", **kwargs)
    retry = await equipment_repository.update_action_text("xray", "structure", "نسخهٔ ذخیره‌شده", **kwargs)

    assert first is True
    assert retry is False
    assert await equipment_repository.get_action_text("xray", "structure") == "نسخهٔ ذخیره‌شده"


@pytest.mark.asyncio
async def test_update_action_text_only_touches_the_given_column(temp_equipment_db):
    """آپدیت یک ستون نباید هیچ ستون دیگری از همان ردیف را دست بزند."""
    await equipment_repository.update_action_text("xray", "structure", "ساختار جدید")

    unrelated = await equipment_repository.get_action_text("xray", "safety")
    assert unrelated == "نکات ایمنی"


@pytest.mark.asyncio
async def test_update_action_text_rejects_unlisted_column(temp_equipment_db):
    """همان کلاس آسیب‌پذیری بند ۳.۱ — اینجا هم برای UPDATE، نه فقط SELECT."""
    with pytest.raises(ValueError):
        await equipment_repository.update_action_text("xray", "secret_admin_column", "hacked")

    # جدول باید دست‌نخورده مانده باشد
    result = await equipment_repository.get_action_text("xray", "secret_admin_column")
    assert result is None  # چون get_action_text هم آن را رد می‌کند، نه چون واقعاً None است


@pytest.mark.asyncio
async def test_update_action_text_rejects_sql_injection_attempt(temp_equipment_db):
    with pytest.raises(ValueError):
        await equipment_repository.update_action_text(
            "xray", "structure; DROP TABLE information;--", "hacked",
        )

    # جدول هنوز باید سالم باشد
    result = await equipment_repository.get_action_text("xray", "structure")
    assert result == "ساختار دستگاه"


@pytest.mark.asyncio
async def test_blob_text_value_is_decoded_instead_of_breaking_device_button(temp_equipment_db):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET structure = ? WHERE name = 'xray'", ("متن فارسی".encode("utf-8"),))
    conn.commit()
    conn.close()

    assert await equipment_repository.get_action_text("xray", "structure") == "متن فارسی"


@pytest.mark.asyncio
async def test_non_text_scalar_is_normalized_to_string(temp_equipment_db):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET structure = 123 WHERE name = 'xray'")
    conn.commit()
    conn.close()

    assert await equipment_repository.get_action_text("xray", "structure") == "123"


@pytest.mark.asyncio
async def test_blob_definition_is_decoded_and_photo_is_preserved(temp_equipment_db):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET definition = ? WHERE name = 'xray'", ("معرفی".encode("utf-8"),))
    conn.commit()
    conn.close()

    assert await equipment_repository.get_definition_with_photo("xray") == ("معرفی", "photo_file_id")



def _create_unconstrained_equipment_db(path, rows=()):
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE information (
            name TEXT, definition TEXT, photo TEXT, types TEXT, structure TEXT,
            operation TEXT, related_technologies TEXT, advantages_disadvantages TEXT, safety TEXT
        )"""
    )
    for row in rows:
        conn.execute(
            "INSERT INTO information (name, definition, photo, types, structure) VALUES (?, ?, ?, ?, ?)",
            row,
        )
    conn.commit()
    conn.close()


@pytest.mark.asyncio
async def test_duplicate_device_rows_are_rejected_for_reads_and_updates(tmp_path, monkeypatch):
    from bme_bot.db.equipment_repository import DuplicateEquipmentRowsError

    db_path = tmp_path / "duplicate_equipment.db"
    _create_unconstrained_equipment_db(db_path, [
        ("xray", "تعریف اول", "photo-1", "انواع اول", "ساختار اول"),
        ("xray", "تعریف دوم", "photo-2", "انواع دوم", "ساختار دوم"),
    ])
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))

    with pytest.raises(DuplicateEquipmentRowsError):
        await equipment_repository.get_action_text("xray", "structure")
    with pytest.raises(DuplicateEquipmentRowsError):
        await equipment_repository.get_definition_with_photo("xray")
    with pytest.raises(DuplicateEquipmentRowsError):
        await equipment_repository.update_action_text("xray", "structure", "مقدار جدید")

    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT structure FROM information WHERE name = 'xray' ORDER BY rowid"
    ).fetchall()
    conn.close()
    assert rows == [("ساختار اول",), ("ساختار دوم",)]


@pytest.mark.asyncio
async def test_concurrent_first_writes_do_not_create_duplicate_device_rows(tmp_path, monkeypatch):
    db_path = tmp_path / "concurrent_equipment.db"
    _create_unconstrained_equipment_db(db_path)
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))

    await asyncio.gather(
        equipment_repository.update_action_text("new_device", "types", "مقدار اول"),
        equipment_repository.update_action_text("new_device", "types", "مقدار دوم"),
    )

    conn = sqlite3.connect(db_path)
    rows = conn.execute(
        "SELECT types FROM information WHERE name = 'new_device'"
    ).fetchall()
    conn.close()
    assert len(rows) == 1
    assert rows[0][0] in {"مقدار اول", "مقدار دوم"}



@pytest.mark.asyncio
async def test_update_definition_photo_preserves_text_and_other_fields(temp_equipment_db):
    applied = await equipment_repository.update_definition_photo("xray", b"\xff\xd8\xffnew-photo")

    assert applied is True
    assert await equipment_repository.get_action_text("xray", "definition") == "تعریف اشعه ایکس"
    assert await equipment_repository.get_action_text("xray", "structure") == "ساختار دستگاه"
    assert (await equipment_repository.get_definition_with_photo("xray"))[1] == b"\xff\xd8\xffnew-photo"


@pytest.mark.asyncio
async def test_update_definition_photo_creates_missing_device_row(tmp_path, monkeypatch):
    db_path = tmp_path / "empty_equipment.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE information (name TEXT, definition TEXT, photo TEXT, types TEXT, structure TEXT)"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))

    assert await equipment_repository.update_definition_photo("new_device", b"\xff\xd8\xffphoto") is True
    assert await equipment_repository.get_definition_with_photo("new_device") == (None, b"\xff\xd8\xffphoto")


@pytest.mark.asyncio
async def test_update_definition_photo_treats_empty_legacy_value_as_no_image(temp_equipment_db):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute("UPDATE information SET photo = '' WHERE name = 'xray'")
    conn.commit()
    conn.close()

    applied = await equipment_repository.update_definition_photo(
        "xray", b"\xff\xd8\xffnew-photo",
        expected_photo_sha256=None, check_expected_photo=True,
    )

    assert applied is True
    assert (await equipment_repository.get_definition_with_photo("xray"))[1] == b"\xff\xd8\xffnew-photo"


@pytest.mark.asyncio
async def test_update_definition_photo_rejects_stale_expected_image(temp_equipment_db):
    import hashlib

    initial = (await equipment_repository.get_definition_with_photo("xray"))[1]
    expected_hash = hashlib.sha256(initial.encode("utf-8")).hexdigest()
    await equipment_repository.update_definition_photo("xray", b"\xff\xd8\xffnewer-photo")

    with pytest.raises(equipment_repository.ConcurrentEquipmentEditError):
        await equipment_repository.update_definition_photo(
            "xray", b"\xff\xd8\xffstale-photo",
            expected_photo_sha256=expected_hash, check_expected_photo=True,
        )

    assert (await equipment_repository.get_definition_with_photo("xray"))[1] == b"\xff\xd8\xffnewer-photo"


@pytest.mark.asyncio
async def test_update_definition_photo_is_idempotent_with_audit_operation_id(temp_equipment_db):
    first = await equipment_repository.update_definition_photo(
        "xray", b"\xff\xd8\xffphoto", operation_id="photo-op-1", admin_id=42,
    )
    second = await equipment_repository.update_definition_photo(
        "xray", b"\xff\xd8\xffphoto", operation_id="photo-op-1", admin_id=42,
    )

    assert first is True
    assert second is False
    assert (await equipment_repository.get_definition_with_photo("xray"))[1] == b"\xff\xd8\xffphoto"


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["", "   ", "x" * 4097, None, "not-an-image", b"", b"not-an-image"])
async def test_update_definition_photo_rejects_invalid_image_payload(temp_equipment_db, invalid):
    with pytest.raises(ValueError):
        await equipment_repository.update_definition_photo("xray", invalid)



@pytest.mark.asyncio
async def test_whitespace_only_definition_without_photo_is_treated_as_empty(temp_equipment_db):
    conn = sqlite3.connect(temp_equipment_db)
    conn.execute(
        "UPDATE information SET definition = ?, photo = NULL WHERE name = 'xray'",
        ("  \n\t  ",),
    )
    conn.commit()
    conn.close()

    assert await equipment_repository.get_definition_with_photo("xray") is None
