import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.utils.equipment_content import prepare_equipment_text  # noqa: E402
from bme_bot.utils.text_chunking import utf16_len  # noqa: E402


def test_prepares_rich_legacy_plain_and_chunks_from_one_source():
    value = "## معرفی\r\n\r\n**ویژگی‌ها**\r\n\r\n| نوع | توضیح |\r\n|---|---|\r\n| دیجیتال | تست |"
    prepared = prepare_equipment_text(value)

    assert prepared.rich == value.replace("\r\n", "\n")
    assert "ویژگی‌ها" in prepared.legacy
    assert "|" not in prepared.legacy
    assert "**" not in prepared.legacy
    assert "ویژگی‌ها" in prepared.plain
    assert prepared.chunks
    assert all(utf16_len(chunk) <= 4096 for chunk in prepared.chunks)


def test_replaces_invalid_utf8_and_removes_nul_without_crashing():
    prepared = prepare_equipment_text("متن".encode("utf-8") + b"\xff\x00" + "پايان".encode("utf-8"))

    assert "\x00" not in prepared.source
    assert "\ufffd" in prepared.source
    assert prepared.plain


def test_normalizes_non_string_sqlite_scalar():
    prepared = prepare_equipment_text(123)

    assert prepared.source == "123"
    assert prepared.plain == "123"


def test_empty_content_has_no_chunks():
    prepared = prepare_equipment_text(" \n\t ")

    assert prepared.source.strip() == ""
    assert prepared.chunks == tuple()


def test_long_text_is_split_by_utf16_limit():
    prepared = prepare_equipment_text("😀" * 2500)

    assert len(prepared.chunks) > 1
    assert all(utf16_len(chunk) <= 4096 for chunk in prepared.chunks)
    assert "".join(prepared.chunks) == prepared.legacy
