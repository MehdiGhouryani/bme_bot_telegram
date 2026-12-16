# src/studentsbme/application/equipment_catalog.py
#
# Read-only equipment catalogue use-cases shared by future Web/API adapters.
# This module contains no HTTP, Telegram, or database connection setup.

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from studentsbme.catalog.equipment_tree import get_device_catalog_entries
from studentsbme.catalog.search import search_key
from studentsbme.catalog.models import EquipmentImageData, EquipmentRecord


class EquipmentRepository(Protocol):
    async def find_existing_device_ids(
        self,
        device_ids,
        *,
        search: str | None = None,
    ) -> set[str]: ...

    async def get_equipment(self, device_id: str) -> EquipmentRecord | None: ...

    async def get_equipment_image(self, device_id: str) -> EquipmentImageData | None: ...


@dataclass(frozen=True, slots=True)
class EquipmentCatalogPage:
    items: tuple[dict, ...]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True, slots=True)
class EquipmentDetail:
    device_id: str
    label: str
    category_id: str
    category_path: tuple[str, ...]
    fields: dict[str, str | None]
    has_image: bool
    image_media_type: str | None


@dataclass(frozen=True, slots=True)
class EquipmentImage:
    device_id: str
    content: bytes
    media_type: str


class EquipmentCatalogService:
    """Combine menu metadata and the reference DB without framework coupling."""

    def __init__(self, equipment_tree: dict, repository: EquipmentRepository):
        entries = get_device_catalog_entries(equipment_tree)
        self._entries = tuple(entries)
        self._entries_by_id = {entry["id"]: entry for entry in entries}
        if len(self._entries_by_id) != len(self._entries):
            raise ValueError("equipment catalogue contains duplicate device IDs")
        self._repository = repository
        self._search_aliases = equipment_tree.get("search_aliases", {})
        if not isinstance(self._search_aliases, dict):
            raise ValueError("equipment search_aliases must be an object")
        for device_id, aliases in self._search_aliases.items():
            if device_id not in self._entries_by_id or not isinstance(aliases, list):
                raise ValueError(f"invalid search aliases for {device_id!r}")
            if any(not isinstance(alias, str) or not alias.strip() for alias in aliases):
                raise ValueError(f"search aliases for {device_id!r} must be non-empty text")
        categories = {}
        for entry in self._entries:
            category_id = entry["category_id"]
            if category_id not in categories:
                categories[category_id] = {
                    "id": category_id,
                    "label": entry["category_path"][-1],
                    "path": list(entry["category_path"]),
                    "device_ids": [],
                }
            categories[category_id]["device_ids"].append(entry["id"])
        self._categories = tuple(categories.values())

    async def list_categories(self) -> tuple[dict, ...]:
        """Return leaf categories and counts of records actually present in SQLite."""
        device_ids = [entry["id"] for entry in self._entries]
        existing_ids = await self._repository.find_existing_device_ids(device_ids)
        return tuple(
            {
                "id": category["id"],
                "label": category["label"],
                "path": list(category["path"]),
                "device_count": sum(
                    device_id in existing_ids for device_id in category["device_ids"]
                ),
            }
            for category in self._categories
        )

    async def list_equipment(
        self,
        *,
        search: str | None = None,
        category_id: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> EquipmentCatalogPage:
        if type(page) is not int or page < 1:
            raise ValueError("page must be a positive integer")
        if type(page_size) is not int or not 1 <= page_size <= 100:
            raise ValueError("page_size must be an integer between 1 and 100")
        if search is not None and not isinstance(search, str):
            raise TypeError("search must be a string or None")
        query = search.strip() if search else ""
        if len(query) > 120:
            raise ValueError("search must not exceed 120 characters")
        if category_id is not None:
            if not isinstance(category_id, str) or not category_id.strip():
                raise ValueError("category_id must be a non-empty string")
            if category_id not in {category["id"] for category in self._categories}:
                raise ValueError("unknown category_id")

        candidate_entries = (
            self._entries
            if category_id is None
            else tuple(entry for entry in self._entries if entry["category_id"] == category_id)
        )
        device_ids = [entry["id"] for entry in candidate_entries]
        existing_ids = await self._repository.find_existing_device_ids(device_ids)
        if query:
            folded = search_key(query)
            if not folded:
                return EquipmentCatalogPage(items=(), total=0, page=page, page_size=page_size)
            metadata_matches = {
                entry["id"]
                for entry in candidate_entries
                if any(
                    folded in search_key(value)
                    for value in (
                        entry["id"], entry["id"].replace("_", " "), entry["label"],
                        *entry["category_path"], *self._search_aliases.get(entry["id"], []),
                    )
                )
            }
            content_matches = await self._repository.find_existing_device_ids(
                device_ids,
                search=query,
            )
            existing_ids &= metadata_matches | content_matches

        filtered = [
            dict(entry)
            for entry in candidate_entries
            if entry["id"] in existing_ids
        ]
        total = len(filtered)
        start = (page - 1) * page_size
        return EquipmentCatalogPage(
            items=tuple(filtered[start:start + page_size]),
            total=total,
            page=page,
            page_size=page_size,
        )

    async def get_equipment(self, device_id: str) -> EquipmentDetail | None:
        if not isinstance(device_id, str) or not device_id.strip():
            raise ValueError("device_id must be a non-empty string")
        if device_id not in self._entries_by_id:
            return None
        record = await self._repository.get_equipment(device_id)
        if record is None:
            return None
        entry = self._entries_by_id[device_id]
        return EquipmentDetail(
            device_id=device_id,
            label=entry["label"],
            category_id=entry["category_id"],
            category_path=tuple(entry["category_path"]),
            fields=dict(record.fields),
            has_image=record.image_bytes is not None,
            image_media_type=record.image_media_type,
        )

    async def get_equipment_image(self, device_id: str) -> EquipmentImage | None:
        if not isinstance(device_id, str) or not device_id.strip():
            raise ValueError("device_id must be a non-empty string")
        if device_id not in self._entries_by_id:
            return None
        image = await self._repository.get_equipment_image(device_id)
        if image is None:
            return None
        return EquipmentImage(
            device_id=device_id,
            content=image.content,
            media_type=image.media_type,
        )


__all__ = [
    "EquipmentCatalogPage",
    "EquipmentCatalogService",
    "EquipmentDetail",
    "EquipmentImage",
]
