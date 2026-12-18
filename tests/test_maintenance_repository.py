# tests/test_maintenance_repository.py
#
# فاز M1. فیکسچر عیناً هم‌الگو با
# test_equipment_repository.py: یک دیتابیس sqlite واقعی و موقت، schema
# دستی نوشته‌شده (نه فراخوانی setup_tables) — همان قرارداد تست‌های موجود
# این پروژه برای جدول‌های medical_device.db.

import asyncio
import os
import sqlite3
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot import config  # noqa: E402
from bme_bot.db import equipment_connection, equipment_operation_ledger, maintenance_repository as mr  # noqa: E402


@pytest.fixture
def temp_equipment_db(tmp_path, monkeypatch):
    db_path = tmp_path / "medical_device_test.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE device_maintenance_status (
            device_name TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0
        )"""
    )
    conn.execute(
        """CREATE TABLE device_maintenance_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_name TEXT NOT NULL,
            item_key TEXT NOT NULL,
            content_type TEXT NOT NULL,
            text_content TEXT,
            file_id TEXT,
            display_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )"""
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))
    return db_path


# --- setup_tables (تست جدا، روی یه دیتابیس کاملاً خالی/بدون فیکسچر بالا) ---

@pytest.mark.asyncio
async def test_setup_tables_is_idempotent(tmp_path, monkeypatch):
    db_path = tmp_path / "fresh.db"
    db_path.touch()  # Reference equipment DB must exist before maintenance schema setup.
    monkeypatch.setattr(config, "EQUIPMENT_DB_PATH", str(db_path))

    await mr.setup_tables()
    await mr.setup_tables()  # نباید خطا بدهد (CREATE TABLE IF NOT EXISTS)

    assert await mr.is_enabled("xray") is False


# --- is_enabled / set_enabled ---

@pytest.mark.asyncio
async def test_is_enabled_defaults_false_for_unknown_device(temp_equipment_db):
    assert await mr.is_enabled("xray") is False


@pytest.mark.asyncio
async def test_set_enabled_true_then_read_back(temp_equipment_db):
    await mr.set_enabled("xray", True)
    assert await mr.is_enabled("xray") is True


@pytest.mark.asyncio
async def test_set_enabled_is_idempotent_upsert(temp_equipment_db):
    """دو بار پشت‌سرهم True ست‌کردن نباید خطا بدهد یا ردیف تکراری بسازد."""
    await mr.set_enabled("xray", True)
    await mr.set_enabled("xray", True)
    assert await mr.is_enabled("xray") is True


@pytest.mark.asyncio
async def test_set_enabled_can_toggle_back_to_false(temp_equipment_db):
    await mr.set_enabled("xray", True)
    await mr.set_enabled("xray", False)
    assert await mr.is_enabled("xray") is False


@pytest.mark.asyncio
async def test_set_enabled_only_affects_given_device(temp_equipment_db):
    await mr.set_enabled("xray", True)
    assert await mr.is_enabled("mri") is False


@pytest.mark.asyncio
async def test_set_enabled_rejects_unknown_device(temp_equipment_db):
    with pytest.raises(ValueError, match="unknown maintenance device"):
        await mr.set_enabled("fabricated_device", True)


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_value", [1, 0, "true", None])
async def test_set_enabled_requires_boolean_state(temp_equipment_db, invalid_value):
    with pytest.raises(ValueError, match="enabled must be a boolean"):
        await mr.set_enabled("xray", invalid_value)


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_version", [-1, True, "0"])
async def test_set_enabled_rejects_invalid_expected_version(temp_equipment_db, invalid_version):
    with pytest.raises(ValueError, match="expected_version"):
        await mr.set_enabled("xray", True, expected_version=invalid_version)


# --- add_item / get_items / get_item_counts / display_order ---

@pytest.mark.asyncio
async def test_add_item_then_get_items_round_trip(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "خرابی یک", None)
    items = await mr.get_items("xray", "common_failures")
    assert items == [("text", "خرابی یک", None)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content_type,text_content,file_id",
    [
        ("text", "", None),
        ("text", None, None),
        ("text", "متن", "unexpected-file-id"),
        ("photo", "کپشن", None),
        ("video", None, ""),
        ("document", "متن", "file-id"),
    ],
)
async def test_add_item_rejects_invalid_content_payload(
    temp_equipment_db, content_type, text_content, file_id,
):
    with pytest.raises(ValueError):
        await mr.add_item(
            "xray", "common_failures", content_type, text_content, file_id,
        )
    assert await mr.get_items("xray", "common_failures") == []


@pytest.mark.asyncio
async def test_add_item_rejects_unknown_maintenance_section(temp_equipment_db):
    with pytest.raises(ValueError):
        await mr.add_item("xray", "not_a_real_section", "text", "محتوا", None)


@pytest.mark.asyncio
async def test_add_item_rejects_device_not_in_equipment_tree(temp_equipment_db):
    with pytest.raises(ValueError, match="unknown maintenance device"):
        await mr.add_item("fabricated_device", "common_failures", "text", "محتوا", None)


@pytest.mark.asyncio
async def test_update_item_text_retry_after_commit_keeps_duplicate_contract(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "متن اولیه", None)
    items = await mr.get_items_with_ids("xray", "common_failures")
    item_id, _kind, _text, _file_id, _order, revision = items[0]

    kwargs = {
        "expected_revision": revision,
        "operation_id": "maintenance-edit-retry",
        "admin_id": 42,
    }
    first = await mr.update_item_text(
        "xray", "common_failures", item_id, "متن اصلاح‌شده", **kwargs,
    )
    second = await mr.update_item_text(
        "xray", "common_failures", item_id, "متن اصلاح‌شده", **kwargs,
    )

    assert first is True
    assert second is False  # duplicate operations keep the repository's established contract
    updated = await mr.get_items_with_ids("xray", "common_failures")
    assert updated[0][2] == "متن اصلاح‌شده"
    assert updated[0][5] == revision + 1


@pytest.mark.asyncio
async def test_stale_maintenance_edit_does_not_leave_an_audit_outbox_record(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "متن اولیه", None)
    items = await mr.get_items_with_ids("xray", "common_failures")
    item_id, _kind, _text, _file_id, _order, revision = items[0]
    await mr.add_item("xray", "common_failures", "text", "آیتم جدید", None)
    # Keep the ledger table outside the stale transaction so a rollback can be
    # verified as an empty operation row rather than a rolled-back schema create.
    async with equipment_connection.get_connection() as conn:
        await equipment_operation_ledger.ensure_operation_ledger(conn)
        await conn.commit()

    applied = await mr.update_item_text(
        "xray", "common_failures", item_id, "نباید ذخیره شود",
        expected_revision=revision, operation_id="stale-maintenance-edit", admin_id=42,
    )

    assert applied is False
    assert (await mr.get_item_snapshot(item_id))[3] == "متن اولیه"
    async with equipment_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT COUNT(*) FROM equipment_admin_operation_ledger WHERE operation_id = ?",
            ("stale-maintenance-edit",),
        ) as cursor:
            count = (await cursor.fetchone())[0]
    assert count == 0


@pytest.mark.asyncio
async def test_add_item_preserves_insertion_order_via_display_order(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "اول", None)
    await mr.add_item("xray", "common_failures", "photo", "دوم", "file_2")
    await mr.add_item("xray", "common_failures", "video", None, "file_3")

    items = await mr.get_items("xray", "common_failures")
    assert [i[1] for i in items] == ["اول", "دوم", None]
    assert items[2][2] == "file_3"


@pytest.mark.asyncio
async def test_get_items_only_returns_matching_device_and_item_key(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "برای ایکس‌ری", None)
    await mr.add_item("mri", "common_failures", "text", "برای ام‌آرآی", None)
    await mr.add_item("xray", "spare_parts", "text", "قطعه‌ی ایکس‌ری", None)

    items = await mr.get_items("xray", "common_failures")
    assert len(items) == 1
    assert items[0][1] == "برای ایکس‌ری"


@pytest.mark.asyncio
async def test_get_item_counts_groups_correctly(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "a", None)
    await mr.add_item("xray", "common_failures", "text", "b", None)
    await mr.add_item("xray", "spare_parts", "text", "c", None)

    counts = await mr.get_item_counts("xray")
    assert counts == {"common_failures": 2, "spare_parts": 1}


@pytest.mark.asyncio
async def test_get_item_counts_empty_for_device_with_no_items(temp_equipment_db):
    assert await mr.get_item_counts("xray") == {}


# --- get_populated_item_keys ---

@pytest.mark.asyncio
async def test_populated_item_keys_follows_catalog_order_not_insertion_order(temp_equipment_db):
    # ترتیب کاتالوگ: common_failures, troubleshooting, spare_parts, calibration
    await mr.add_item("xray", "calibration", "text", "a", None)
    await mr.add_item("xray", "common_failures", "text", "b", None)

    keys = await mr.get_populated_item_keys("xray")
    assert keys == ["common_failures", "calibration"]


@pytest.mark.asyncio
async def test_populated_item_keys_excludes_empty_sub_items(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "a", None)
    keys = await mr.get_populated_item_keys("xray")
    assert "spare_parts" not in keys
    assert "troubleshooting" not in keys


# --- has_any_content ---

@pytest.mark.asyncio
async def test_has_any_content_false_when_empty(temp_equipment_db):
    assert await mr.has_any_content("xray") is False


@pytest.mark.asyncio
async def test_has_any_content_true_after_add(temp_equipment_db):
    await mr.add_item("xray", "spare_parts", "text", "x", None)
    assert await mr.has_any_content("xray") is True


# --- clear_item ---

@pytest.mark.asyncio
async def test_clear_item_removes_all_items_in_that_sub_item(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "a", None)
    await mr.add_item("xray", "common_failures", "text", "b", None)

    await mr.clear_item("xray", "common_failures")

    assert await mr.get_items("xray", "common_failures") == []


@pytest.mark.asyncio
async def test_clear_item_does_not_touch_other_sub_items(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "a", None)
    await mr.add_item("xray", "spare_parts", "text", "b", None)

    await mr.clear_item("xray", "common_failures")

    assert await mr.get_items("xray", "spare_parts") != []


@pytest.mark.asyncio
async def test_clear_item_does_not_touch_other_devices(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "a", None)
    await mr.add_item("mri", "common_failures", "text", "b", None)

    await mr.clear_item("xray", "common_failures")

    assert await mr.get_items("mri", "common_failures") != []


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_revision", [True, 1.0])
async def test_clear_item_rejects_non_integer_revisions_without_deleting(temp_equipment_db, invalid_revision):
    await mr.add_item("xray", "common_failures", "text", "keep me", None)

    with pytest.raises(ValueError, match="non-negative integer"):
        await mr.clear_item(
            "xray", "common_failures", expected_revision=invalid_revision,
        )

    assert await mr.get_items("xray", "common_failures") == [("text", "keep me", None)]


@pytest.mark.asyncio
async def test_add_item_after_clear_restarts_display_order_cleanly(temp_equipment_db):
    """بعد از پاک‌کردن کامل، آیتم جدید باید دوباره اول لیست باشد (نه اینکه
    display_order قدیمی باعث ترتیب غلط شود)."""
    await mr.add_item("xray", "common_failures", "text", "قدیمی ۱", None)
    await mr.add_item("xray", "common_failures", "text", "قدیمی ۲", None)
    await mr.clear_item("xray", "common_failures")

    await mr.add_item("xray", "common_failures", "text", "جدید", None)

    items = await mr.get_items("xray", "common_failures")
    assert items == [("text", "جدید", None)]



@pytest.mark.asyncio
async def test_concurrent_add_item_allocates_distinct_display_order(temp_equipment_db):
    await asyncio.gather(
        mr.add_item("xray", "common_failures", "text", "اول", None),
        mr.add_item("xray", "common_failures", "text", "دوم", None),
    )

    async with mr.equipment_connection.get_connection() as conn:
        async with conn.execute(
            "SELECT display_order FROM device_maintenance_items "
            "WHERE device_name = ? AND item_key = ? ORDER BY display_order",
            ("xray", "common_failures"),
        ) as cursor:
            orders = [row[0] async for row in cursor]

    assert orders == [0, 1]


# --- administrator-managed sections and media replacement ---

@pytest.mark.asyncio
async def test_get_sections_migrates_legacy_catalog_per_device(temp_equipment_db):
    xray_sections = await mr.get_sections("xray")
    mri_sections = await mr.get_sections("mri")

    assert [item["item_key"] for item in xray_sections] == [
        "common_failures", "troubleshooting", "spare_parts", "calibration",
    ]
    assert [item["label"] for item in xray_sections] == [
        "خرابی‌های رایج", "راهنمای عیب‌یابی و مشاوره",
        "قطعات مهم و یدکی", "دوره‌ی سرویس و کالیبراسیون",
    ]
    assert all(item["item_count"] == 0 and not item["is_custom"] for item in xray_sections)
    assert [item["item_key"] for item in mri_sections] == [item["item_key"] for item in xray_sections]


@pytest.mark.asyncio
async def test_create_custom_section_and_add_content(temp_equipment_db):
    section_key = await mr.create_section(
        "xray", "تعمیرات تخصصی", operation_id="section-create-1", admin_id=42,
    )

    assert section_key and len(section_key) == 21 and section_key.startswith("c")
    assert all(char.isalnum() or char in "-_" for char in section_key)
    section = await mr.get_section("xray", section_key)
    assert section["label"] == "تعمیرات تخصصی"
    assert section["is_custom"] is True

    await mr.add_item("xray", section_key, "text", "متن تعمیر تخصصی", None)
    assert await mr.get_items("xray", section_key) == [("text", "متن تعمیر تخصصی", None)]
    assert (await mr.get_section("xray", section_key))["item_count"] == 1


@pytest.mark.asyncio
async def test_custom_section_names_are_unique_case_insensitively_per_device(temp_equipment_db):
    await mr.create_section(
        "xray", "تعمیرات تخصصی", operation_id="section-create-unique-1", admin_id=42,
    )
    with pytest.raises(ValueError, match="already exists"):
        await mr.create_section(
            "xray", "  تعمیرات   تخصصی  ",
            operation_id="section-create-unique-2", admin_id=42,
        )

    # The same label on a different device is intentionally independent.
    other_device_key = await mr.create_section(
        "mri", "تعمیرات تخصصی", operation_id="section-create-unique-3", admin_id=42,
    )
    assert other_device_key


@pytest.mark.asyncio
async def test_rename_section_uses_optimistic_version_and_keeps_stable_key(temp_equipment_db):
    section_key = await mr.create_section(
        "xray", "تعمیرات قبلی", operation_id="section-rename-create", admin_id=42,
    )
    section = await mr.get_section("xray", section_key)

    renamed = await mr.rename_section(
        "xray", section_key, "تعمیرات به‌روز",
        expected_version=section["version"],
        operation_id="section-rename-1", admin_id=42,
    )
    stale_rename = await mr.rename_section(
        "xray", section_key, "نام کهنه",
        expected_version=section["version"],
        operation_id="section-rename-stale", admin_id=42,
    )

    current = await mr.get_section("xray", section_key)
    assert renamed is True
    assert stale_rename is False
    assert current["item_key"] == section_key
    assert current["label"] == "تعمیرات به‌روز"
    assert current["version"] == section["version"] + 1


@pytest.mark.asyncio
async def test_delete_section_only_allows_empty_custom_sections(temp_equipment_db):
    section_key = await mr.create_section(
        "xray", "قابل حذف", operation_id="section-delete-create", admin_id=42,
    )
    section = await mr.get_section("xray", section_key)
    deleted = await mr.delete_section(
        "xray", section_key, expected_version=section["version"],
        operation_id="section-delete-1", admin_id=42,
    )
    assert deleted is True
    assert await mr.get_section("xray", section_key) is None

    built_in = await mr.get_section("xray", "common_failures")
    built_in_deleted = await mr.delete_section(
        "xray", "common_failures", expected_version=built_in["version"],
        operation_id="section-delete-built-in", admin_id=42,
    )
    assert built_in_deleted is False
    assert await mr.get_section("xray", "common_failures") is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_version", [True, 1.0])
async def test_delete_section_rejects_non_integer_versions(temp_equipment_db, invalid_version):
    section_key = await mr.create_section(
        "xray", "نسخه معتبر", operation_id="section-delete-invalid-create", admin_id=42,
    )
    with pytest.raises(ValueError, match="positive integer"):
        await mr.delete_section(
            "xray", section_key, expected_version=invalid_version,
            operation_id="section-delete-invalid", admin_id=42,
        )
    assert await mr.get_section("xray", section_key) is not None


@pytest.mark.asyncio
async def test_non_empty_custom_section_cannot_be_deleted(temp_equipment_db):
    section_key = await mr.create_section(
        "xray", "دارای محتوا", operation_id="section-delete-content-create", admin_id=42,
    )
    await mr.add_item("xray", section_key, "text", "این محتوا نباید یتیم شود", None)
    section = await mr.get_section("xray", section_key)

    with pytest.raises(ValueError, match="containing items"):
        await mr.delete_section(
            "xray", section_key, expected_version=section["version"],
            operation_id="section-delete-content", admin_id=42,
        )
    assert await mr.get_items("xray", section_key) == [("text", "این محتوا نباید یتیم شود", None)]


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_item_id", [True, 1.0, 0, -1])
async def test_item_mutations_reject_invalid_ids_without_changing_content(temp_equipment_db, invalid_item_id):
    await mr.add_item("xray", "common_failures", "photo", "کپشن اصلی", "photo-original")
    item_id, _kind, _caption, _file_id, _order, revision = (
        await mr.get_items_with_ids("xray", "common_failures")
    )[0]

    with pytest.raises(ValueError, match="positive integer"):
        await mr.update_item_text(
            "xray", "common_failures", invalid_item_id, "متن جدید",
            expected_revision=revision,
        )
    with pytest.raises(ValueError, match="positive integer"):
        await mr.update_item_media(
            "xray", "common_failures", invalid_item_id, "photo", "photo-new",
            expected_revision=revision, operation_id="invalid-item-media-id", admin_id=42,
        )
    with pytest.raises(ValueError, match="positive integer"):
        await mr.delete_single_item(
            "xray", "common_failures", invalid_item_id, expected_revision=revision,
        )

    snapshot = await mr.get_item_snapshot(item_id)
    assert snapshot[3] == "کپشن اصلی"
    assert snapshot[4] == "photo-original"
    assert snapshot[6] == revision


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid_content_type", [[], ["photo"], None, 1])
async def test_media_replacement_rejects_non_string_content_types(temp_equipment_db, invalid_content_type):
    await mr.add_item("xray", "common_failures", "photo", "کپشن اصلی", "photo-original")
    item_id, _kind, _caption, _file_id, _order, revision = (
        await mr.get_items_with_ids("xray", "common_failures")
    )[0]

    with pytest.raises(ValueError, match="photo or video"):
        await mr.update_item_media(
            "xray", "common_failures", item_id, invalid_content_type, "photo-new",
            expected_revision=revision, operation_id="invalid-media-content-type", admin_id=42,
        )

    snapshot = await mr.get_item_snapshot(item_id)
    assert snapshot[4] == "photo-original"
    assert snapshot[6] == revision


@pytest.mark.asyncio
async def test_replace_maintenance_media_preserves_caption_and_item_identity(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "photo", "کپشن اصلی", "photo-old")
    before = await mr.get_items_with_ids("xray", "common_failures")
    item_id, _kind, _caption, _old_file, display_order, revision = before[0]

    applied = await mr.update_item_media(
        "xray", "common_failures", item_id, "photo", "photo-new",
        expected_revision=revision, update_caption=False,
        operation_id="replace-photo-preserve-caption", admin_id=42,
    )
    snapshot = await mr.get_item_snapshot(item_id)

    assert applied is True
    assert snapshot[2] == "photo"
    assert snapshot[3] == "کپشن اصلی"
    assert snapshot[4] == "photo-new"
    assert snapshot[5] == display_order
    assert snapshot[6] == revision + 1


@pytest.mark.asyncio
async def test_replace_maintenance_media_can_update_caption_and_reject_stale_revision(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "video", "کپشن اولیه", "video-old")
    item_id, _kind, _caption, _file_id, _order, revision = (
        await mr.get_items_with_ids("xray", "common_failures")
    )[0]

    first = await mr.update_item_media(
        "xray", "common_failures", item_id, "video", "video-new",
        expected_revision=revision, caption="کپشن تازه", update_caption=True,
        operation_id="replace-video-update-caption", admin_id=42,
    )
    stale = await mr.update_item_media(
        "xray", "common_failures", item_id, "video", "video-stale",
        expected_revision=revision, caption="نباید ثبت شود", update_caption=True,
        operation_id="replace-video-stale", admin_id=42,
    )

    snapshot = await mr.get_item_snapshot(item_id)
    assert first is True
    assert stale is False
    assert snapshot[3] == "کپشن تازه"
    assert snapshot[4] == "video-new"
    assert snapshot[6] == revision + 1



@pytest.mark.asyncio
async def test_replace_maintenance_media_enforces_telegram_caption_limit(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "video", "کپشن اولیه", "video-old")
    item_id, _kind, _caption, _file_id, _order, revision = (
        await mr.get_items_with_ids("xray", "common_failures")
    )[0]

    accepted = await mr.update_item_media(
        "xray", "common_failures", item_id, "video", "video-valid",
        expected_revision=revision, caption="😀" * 512, update_caption=True,
        operation_id="replace-video-caption-at-limit", admin_id=42,
    )
    assert accepted is True

    # Stored media text may be delivered separately from the Telegram media caption.
    accepted_long = await mr.update_item_media(
        "xray", "common_failures", item_id, "video", "video-long",
        expected_revision=revision + 1, caption="😀" * 2048, update_caption=True,
        operation_id="replace-video-long-text", admin_id=42,
    )
    assert accepted_long is True

    with pytest.raises(ValueError, match="4096 UTF-16"):
        await mr.update_item_media(
            "xray", "common_failures", item_id, "video", "video-too-long",
            expected_revision=revision + 2, caption="😀" * 2049, update_caption=True,
            operation_id="replace-video-text-over-limit", admin_id=42,
        )

    snapshot = await mr.get_item_snapshot(item_id)
    assert snapshot[3] == "😀" * 2048
    assert snapshot[4] == "video-long"
    assert snapshot[6] == revision + 2


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [1, 0, "yes", None])
async def test_replace_media_requires_boolean_update_caption(temp_equipment_db, flag):
    await mr.add_item("xray", "common_failures", "photo", None, "photo-old")
    item_id, *_rest, revision = (await mr.get_items_with_ids("xray", "common_failures"))[0]
    with pytest.raises(ValueError, match="update_caption must be a boolean"):
        await mr.update_item_media(
            "xray", "common_failures", item_id, "photo", "photo-new",
            expected_revision=revision, caption="test", update_caption=flag,
            operation_id=f"invalid-update-caption-{flag}", admin_id=42,
        )
    assert (await mr.get_item_snapshot(item_id))[4] == "photo-old"


@pytest.mark.asyncio
async def test_update_media_caption_supports_follow_up_text_length(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "photo", "کپشن اولیه", "photo-file")
    item_id, _kind, _caption, _file_id, _order, revision = (
        await mr.get_items_with_ids("xray", "common_failures")
    )[0]
    long_caption = "😀" * 600

    assert await mr.update_item_text(
        "xray", "common_failures", item_id, long_caption, expected_revision=revision,
    ) is True
    snapshot = await mr.get_item_snapshot(item_id)
    assert snapshot[3] == long_caption
    assert snapshot[6] == revision + 1


@pytest.mark.asyncio
async def test_maintenance_text_edit_rejects_overlong_text(temp_equipment_db):
    await mr.add_item("xray", "common_failures", "text", "متن اولیه", None)
    item_id, _kind, _text, _file_id, _order, revision = (
        await mr.get_items_with_ids("xray", "common_failures")
    )[0]
    with pytest.raises(ValueError, match="4096"):
        await mr.update_item_text(
            "xray", "common_failures", item_id, "😀" * 2049,
            expected_revision=revision,
        )


@pytest.mark.asyncio
async def test_cross_process_add_order_and_idempotency(temp_equipment_db):
    await mr.setup_tables()
    script = """
import asyncio
import sys
from bme_bot import config
from bme_bot.db import maintenance_repository as mr

config.EQUIPMENT_DB_PATH = sys.argv[1]
print("ready", flush=True)
sys.stdin.readline()
result = asyncio.run(mr.add_item(
    "xray", "common_failures", "text", sys.argv[2], None,
    operation_id=sys.argv[3], admin_id=42,
))
print(int(result), flush=True)
"""
    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT / "src")}
    processes = []
    try:
        for content, operation_id in (("first", "op-a"), ("first", "op-a"), ("second", "op-b")):
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-c", script, str(temp_equipment_db), content, operation_id,
                env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            processes.append(proc)
        ready = await asyncio.wait_for(
            asyncio.gather(*(p.stdout.readline() for p in processes)), timeout=20,
        )
        assert ready == [b"ready\n"] * 3
        results = await asyncio.wait_for(
            asyncio.gather(*(p.communicate(b"\n") for p in processes)), timeout=30,
        )
        for proc, (_, stderr) in zip(processes, results):
            assert proc.returncode == 0, stderr.decode(errors="replace")
        assert sorted(int(stdout.strip()) for stdout, _ in results) == [0, 1, 1]
    finally:
        for proc in processes:
            if proc.returncode is None:
                proc.kill()
        await asyncio.gather(*(p.wait() for p in processes))

    items = await mr.get_items_with_ids("xray", "common_failures")
    assert sorted(item[2] for item in items) == ["first", "second"]
    assert [item[4] for item in items] == [0, 1]
    pending = await equipment_operation_ledger.get_pending_audit_operations()
    assert {row["operation_id"] for row in pending} == {"op-a", "op-b"}


@pytest.mark.asyncio
async def test_add_failure_rolls_back_item_and_audit(temp_equipment_db, monkeypatch):
    await mr.setup_tables()
    await mr.add_item("xray", "common_failures", "text", "existing", None)
    before = await mr.get_item_clear_snapshot("xray", "common_failures")

    async def fail_revision(*args):
        raise RuntimeError("injected revision failure")

    kwargs = {"operation_id": "retry-after-failure", "admin_id": 42}
    with monkeypatch.context() as patch:
        patch.setattr(mr._repo, "_bump_item_revision", fail_revision)
        with pytest.raises(RuntimeError, match="injected revision failure"):
            await mr.add_item("xray", "common_failures", "text", "new", None, **kwargs)

    assert await mr.get_item_clear_snapshot("xray", "common_failures") == before
    assert not await equipment_operation_ledger.operation_exists(kwargs["operation_id"])
    assert await mr.add_item("xray", "common_failures", "text", "new", None, **kwargs)
    assert await equipment_operation_ledger.operation_exists(kwargs["operation_id"])
    assert [item[1] for item in await mr.get_items("xray", "common_failures")] == ["existing", "new"]
