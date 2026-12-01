"""Canonical preparation for the seven equipment text fields.

All equipment descriptions pass through this module before display so Rich
Markdown, legacy Markdown, plain text, UTF-16 chunking, and control-character
cleanup cannot drift between buttons.
"""
from __future__ import annotations

from dataclasses import dataclass

from .legacy_markdown import LEGACY_LIMIT, legacy_to_plain, rich_to_legacy, split_legacy
from .text_chunking import utf16_len


@dataclass(frozen=True)
class PreparedEquipmentText:
    source: str
    rich: str
    legacy: str
    plain: str
    chunks: tuple[str, ...]


def prepare_equipment_text(value: object) -> PreparedEquipmentText:
    """Normalize one DB value and precompute every supported display form.

    Invalid UTF-8 bytes are replaced rather than crashing a button. NUL and
    lone surrogate code points are removed/replaced because they are not safe
    Telegram text payloads. The original database value is never modified.
    """
    if value is None:
        text = ""
    elif isinstance(value, (bytes, bytearray, memoryview)):
        text = bytes(value).decode("utf-8", errors="replace")
    else:
        text = str(value)

    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    # SQLite can contain unusual strings that cannot be encoded as UTF-8.
    text = text.encode("utf-8", errors="replace").decode("utf-8")

    legacy = rich_to_legacy(text)
    plain = legacy_to_plain(legacy)
    chunks = tuple(split_legacy(legacy)) if legacy else tuple()

    if any(utf16_len(chunk) > LEGACY_LIMIT for chunk in chunks):
        raise ValueError("equipment text chunk exceeds Telegram UTF-16 limit")

    return PreparedEquipmentText(
        source=text,
        rich=text,
        legacy=legacy,
        plain=plain,
        chunks=chunks,
    )
