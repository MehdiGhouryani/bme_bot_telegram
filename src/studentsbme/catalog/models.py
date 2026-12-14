"""Domain records shared across StudentsBME application and infrastructure."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EquipmentRecord:
    device_id: str
    fields: dict[str, str | None]
    image_bytes: bytes | None
    image_media_type: str | None


__all__ = ["EquipmentRecord"]
