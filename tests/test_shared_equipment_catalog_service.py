# tests/test_shared_equipment_catalog_service.py
#
# Use-case مشترک باید منوی مرجع و repository را بدون وابستگی به Telegram/API
# ترکیب کند و ترتیب منو را در خروجی عمومی حفظ کند.

import ast
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from studentsbme.application.equipment_catalog import EquipmentCatalogService
from studentsbme.catalog.equipment_tree import load_equipment_tree
from studentsbme.catalog.models import EquipmentImageData, EquipmentRecord


class FakeEquipmentRepository:
    def __init__(self, existing_ids, search_results=None):
        self.existing_ids = set(existing_ids)
        self.search_results = search_results or {}
        self.requested_details = []

    async def find_existing_device_ids(self, device_ids, *, search=None):
        requested = set(device_ids)
        if search is None:
            return self.existing_ids & requested
        return self.search_results.get(search, set()) & self.existing_ids & requested

    async def get_equipment(self, device_id):
        self.requested_details.append(device_id)
        if device_id not in self.existing_ids:
            return None
        image = b"\xff\xd8\xffjpeg" if device_id == "xray" else None
        return EquipmentRecord(
            device_id=device_id,
            fields={"definition": f"تعریف {device_id}", "safety": "ایمنی"},
            image_bytes=image,
            image_media_type="image/jpeg" if image else None,
        )

    async def get_equipment_image(self, device_id):
        if device_id != "xray" or device_id not in self.existing_ids:
            return None
        return EquipmentImageData(content=b"\xff\xd8\xffjpeg", media_type="image/jpeg")


@pytest.fixture
def equipment_tree():
    return load_equipment_tree(PROJECT_ROOT / "data" / "equipment_menu.json")


@pytest.mark.asyncio
async def test_catalogue_list_preserves_menu_order_and_omits_missing_database_rows(equipment_tree):
    repository = FakeEquipmentRepository({"xray", "ct_scan"})
    service = EquipmentCatalogService(equipment_tree, repository)

    page = await service.list_equipment(page=1, page_size=1)

    assert page.total == 2
    assert page.items[0]["id"] == "xray"
    assert page.page == 1
    assert page.page_size == 1

    second_page = await service.list_equipment(page=2, page_size=1)
    assert second_page.items[0]["id"] == "ct_scan"


@pytest.mark.asyncio
async def test_catalogue_search_matches_device_labels_and_category_breadcrumbs(equipment_tree):
    repository = FakeEquipmentRepository({"xray", "ct_scan", "mri"})
    service = EquipmentCatalogService(equipment_tree, repository)

    page = await service.list_equipment(search="تصویربرداری پزشکی")

    assert page.total == 3
    assert {item["id"] for item in page.items} == {"xray", "ct_scan", "mri"}


@pytest.mark.asyncio
async def test_catalogue_categories_are_ordered_and_include_device_counts(equipment_tree):
    service = EquipmentCatalogService(
        equipment_tree,
        FakeEquipmentRepository(equipment_tree["device_line"]),
    )

    categories = await service.list_categories()
    imaging = next(category for category in categories if category["id"] == "imaging_devices")

    assert imaging["label"] == "رادیولوژی و تصویربرداری مقطعی"
    assert imaging["path"] == ["تجهیزات تصویربرداری و معاینه بصری", "رادیولوژی و تصویربرداری مقطعی"]
    assert imaging["device_count"] == 7


@pytest.mark.asyncio
async def test_catalogue_can_filter_by_category_id(equipment_tree):
    repository = FakeEquipmentRepository({"xray", "ct_scan", "mri", "ecg"})
    service = EquipmentCatalogService(equipment_tree, repository)

    page = await service.list_equipment(category_id="imaging_devices")

    assert page.total == 3
    assert {item["id"] for item in page.items} == {"xray", "ct_scan", "mri"}


@pytest.mark.asyncio
async def test_catalogue_rejects_unknown_category_id(equipment_tree):
    service = EquipmentCatalogService(
        equipment_tree,
        FakeEquipmentRepository(equipment_tree["device_line"]),
    )

    with pytest.raises(ValueError, match="unknown category_id"):
        await service.list_equipment(category_id="not-a-category")


@pytest.mark.asyncio
async def test_catalogue_search_also_matches_database_content(equipment_tree):
    repository = FakeEquipmentRepository(
        {"xray", "ct_scan"},
        search_results={"radiopaque": {"ct_scan"}},
    )
    service = EquipmentCatalogService(equipment_tree, repository)

    page = await service.list_equipment(search="radiopaque")

    assert [item["id"] for item in page.items] == ["ct_scan"]


@pytest.mark.asyncio
async def test_catalogue_pagination_reports_total_before_slicing(equipment_tree):
    repository = FakeEquipmentRepository(equipment_tree["device_line"])
    service = EquipmentCatalogService(equipment_tree, repository)

    page = await service.list_equipment(page=2, page_size=10)

    assert page.total == 78
    assert len(page.items) == 10
    assert page.items[0]["id"] == "otoscope"


@pytest.mark.asyncio
async def test_equipment_detail_uses_menu_metadata_and_safe_repository_fields(equipment_tree):
    repository = FakeEquipmentRepository({"xray"})
    service = EquipmentCatalogService(equipment_tree, repository)

    detail = await service.get_equipment("xray")

    assert detail is not None
    assert detail.device_id == "xray"
    assert detail.label == "Xray"
    assert detail.category_path == ("تجهیزات تصویربرداری و معاینه بصری", "رادیولوژی و تصویربرداری مقطعی")
    assert detail.fields["definition"] == "تعریف xray"
    assert detail.has_image is True
    assert detail.image_media_type == "image/jpeg"


@pytest.mark.asyncio
async def test_equipment_image_is_returned_separately_from_json_detail(equipment_tree):
    repository = FakeEquipmentRepository({"xray"})
    service = EquipmentCatalogService(equipment_tree, repository)

    image = await service.get_equipment_image("xray")

    assert image is not None
    assert image.content == b"\xff\xd8\xffjpeg"
    assert image.media_type == "image/jpeg"


@pytest.mark.asyncio
async def test_unknown_or_unavailable_equipment_returns_none(equipment_tree):
    repository = FakeEquipmentRepository({"xray"})
    service = EquipmentCatalogService(equipment_tree, repository)

    assert await service.get_equipment("not_a_device") is None
    assert await service.get_equipment("ct_scan") is None
    assert repository.requested_details == ["ct_scan"]


@pytest.mark.asyncio
async def test_catalogue_service_validates_pagination_search_and_device_id(equipment_tree):
    service = EquipmentCatalogService(
        equipment_tree,
        FakeEquipmentRepository({"xray"}),
    )

    with pytest.raises(ValueError, match="positive integer"):
        await service.list_equipment(page=0)
    with pytest.raises(ValueError, match="between 1 and 100"):
        await service.list_equipment(page_size=101)
    with pytest.raises(ValueError, match="120 characters"):
        await service.list_equipment(search="x" * 121)
    with pytest.raises(ValueError, match="device_id"):
        await service.get_equipment(" ")


def test_catalogue_application_service_has_no_framework_imports():
    source = (
        PROJECT_ROOT / "src" / "studentsbme" / "application" / "equipment_catalog.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)

    forbidden_roots = {"bme_bot", "telegram", "fastapi", "starlette"}
    assert not any(
        module.split(".", 1)[0] in forbidden_roots
        for module in imported_modules
    )
    assert "studentsbme.infrastructure" not in imported_modules


@pytest.mark.asyncio
@pytest.mark.parametrize("query", ["سِي تي اسك", "سی‌تی‌اس", "ct scann", "CT_SCAN"])
async def test_partial_aliases_keep_category_filter(equipment_tree, query):
    service = EquipmentCatalogService(equipment_tree, FakeEquipmentRepository({"xray", "ct_scan", "ecg"}))
    result = await service.list_equipment(search=query, category_id="imaging_devices")
    assert [item["id"] for item in result.items] == ["ct_scan"]


@pytest.mark.asyncio
async def test_formatting_only_search_does_not_match_everything(equipment_tree):
    service = EquipmentCatalogService(equipment_tree, FakeEquipmentRepository({"xray"}))
    assert (await service.list_equipment(search="ـَ")).total == 0
