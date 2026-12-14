"""Domain records shared across StudentsBME application and infrastructure."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EquipmentRecord:
    device_id: str
    fields: dict[str, str | None]
    image_bytes: bytes | None
    image_media_type: str | None


@dataclass(frozen=True, slots=True)
class EquipmentImageData:
    content: bytes
    media_type: str


__all__ = ["EquipmentImageData", "EquipmentRecord"]
