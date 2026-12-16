# tests/test_shared_equipment_repository.py
#
# قرارداد read-only repository مشترک: ورودی‌ها پارامتری/allow-list باشند،
# رکورد تکراری fail-closed شود و شناسه/URL تلگرام به مرورگر نشت نکند.

import sqlite3
import sys
from pathlib import Path

import aiosqlite
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from studentsbme.infrastructure.sqlite_equipment_repository import (
    DuplicateEquipmentRowsError,
    SQLiteEquipmentRepository,
)
from studentsbme.catalog.models import EquipmentImageData


ACTIONS = {
    "definition",
    "types",
    "structure",
    "operation",
    "related_technologies",
    "advantages_disadvantages",
    "safety",
}


@pytest.fixture
def equipment_db(tmp_path):
    path = tmp_path / "medical_device.db"
    connection = sqlite3.connect(path)
    connection.execute(
        """CREATE TABLE information (
            name TEXT,
            photo BLOB,
            definition TEXT,
            types TEXT,
            structure TEXT,
            operation TEXT,
            related_technologies TEXT,
            advantages_disadvantages TEXT,
            safety TEXT
        )"""
    )
    connection.executemany(
        """INSERT INTO information
           (name, photo, definition, types, structure, operation,
            related_technologies, advantages_disadvantages, safety)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                "xray", b"\xff\xd8\xffjpeg-data", "Dose 100% safe", "نوع اشعه",
                "ساختار دستگاه", "عملکرد", "تکنولوژی", "مزایا", "ایمنی",
            ),
            (
                "ct_scan", "telegram-file-id", "Dose 100X safe", "انواع CT",
                "ساختار CT", "عملکرد CT", "تکنولوژی CT", "مزایا CT", "ایمنی CT",
            ),
        ],
    )
    connection.commit()
    connection.close()
    return path


@pytest.fixture
def repository(equipment_db):
    return SQLiteEquipmentRepository(
        lambda: aiosqlite.connect(equipment_db),
        ACTIONS,
    )


@pytest.mark.asyncio
async def test_find_existing_device_ids_limits_results_to_requested_catalogue(repository):
    result = await repository.find_existing_device_ids(["xray", "ct_scan", "not_in_menu"])

    assert result == {"xray", "ct_scan"}


@pytest.mark.asyncio
async def test_search_matches_allow_listed_text_columns(repository):
    result = await repository.find_existing_device_ids(
        ["xray", "ct_scan"],
        search="ساختار CT",
    )

    assert result == {"ct_scan"}


@pytest.mark.asyncio
async def test_search_escapes_sql_like_wildcards(repository):
    result = await repository.find_existing_device_ids(
        ["xray", "ct_scan"],
        search="100%",
    )

    assert result == {"xray"}


@pytest.mark.asyncio
async def test_search_input_is_parameterized_and_does_not_execute_sql(repository):
    result = await repository.find_existing_device_ids(
        ["xray", "ct_scan"],
        search="' OR 1=1 --",
    )

    assert result == set()


@pytest.mark.asyncio
async def test_get_equipment_returns_normalized_fields_and_local_jpeg(repository):
    record = await repository.get_equipment("xray")

    assert record is not None
    assert record.device_id == "xray"
    assert record.fields["definition"] == "Dose 100% safe"
    assert record.fields["structure"] == "ساختار دستگاه"
    assert record.image_bytes == b"\xff\xd8\xffjpeg-data"
    assert record.image_media_type == "image/jpeg"


@pytest.mark.asyncio
async def test_get_equipment_image_reads_only_supported_local_image_payloads(repository):
    image = await repository.get_equipment_image("xray")
    telegram_reference = await repository.get_equipment_image("ct_scan")

    assert image == EquipmentImageData(
        content=b"\xff\xd8\xffjpeg-data",
        media_type="image/jpeg",
    )
    assert telegram_reference is None


@pytest.mark.asyncio
async def test_get_equipment_never_exposes_telegram_file_ids(repository):
    record = await repository.get_equipment("ct_scan")

    assert record is not None
    assert record.image_bytes is None
    assert record.image_media_type is None


@pytest.mark.asyncio
async def test_unknown_equipment_returns_none(repository):
    assert await repository.get_equipment("not_in_menu") is None


@pytest.mark.asyncio
async def test_duplicate_device_rows_fail_closed(equipment_db):
    connection = sqlite3.connect(equipment_db)
    connection.execute(
        "INSERT INTO information (name, definition) VALUES (?, ?)",
        ("xray", "duplicate row"),
    )
    connection.commit()
    connection.close()

    repository = SQLiteEquipmentRepository(
        lambda: aiosqlite.connect(equipment_db),
        ACTIONS,
    )
    with pytest.raises(DuplicateEquipmentRowsError):
        await repository.find_existing_device_ids(["xray"])
    with pytest.raises(DuplicateEquipmentRowsError):
        await repository.get_equipment("xray")


def test_repository_rejects_untrusted_column_identifiers():
    with pytest.raises(ValueError, match="invalid SQLite column"):
        SQLiteEquipmentRepository(
            lambda: None,
            {"definition; DROP TABLE information;--"},
        )


def test_repository_rejects_reserved_columns():
    with pytest.raises(ValueError, match="reserved"):
        SQLiteEquipmentRepository(lambda: None, {"name", "definition"})


@pytest.mark.asyncio
async def test_repository_validates_query_size(repository):
    with pytest.raises(ValueError, match="120 characters"):
        await repository.find_existing_device_ids(["xray"], search="x" * 121)


@pytest.mark.asyncio
async def test_repository_requires_an_iterable_of_device_ids(repository):
    with pytest.raises(TypeError, match="iterable"):
        # Validation happens before any database connection is opened.
        await repository.find_existing_device_ids("xray")


@pytest.mark.asyncio
@pytest.mark.parametrize("query, expected", [
    ("تكنولوژي   ct", {"ct_scan"}), ("۱۰۰%", {"xray"}), ("ساختار‌CT", {"ct_scan"}),
    ("ـَ", set()), ("_", {"ct_scan"}),
])
async def test_literal_normalized_text_search(repository, query, expected):
    assert await repository.find_existing_device_ids(["xray", "ct_scan"], search=query) == expected
