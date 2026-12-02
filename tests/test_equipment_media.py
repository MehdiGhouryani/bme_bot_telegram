import hashlib
import sqlite3
import sys
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from bme_bot.utils import equipment_media  # noqa: E402


def _image_bytes(image_format="JPEG", size=(2400, 1200), color=(200, 30, 20)):
    output = BytesIO()
    mode = "RGBA" if image_format == "PNG" else "RGB"
    fill = color + (0,) if mode == "RGBA" else color
    Image.new(mode, size, fill).save(output, format=image_format)
    return output.getvalue()


def test_jpeg_upload_is_validated_resized_and_metadata_is_removed():
    source = _image_bytes("JPEG", (2400, 1200))
    normalized = equipment_media.normalize_equipment_photo(source)

    with Image.open(BytesIO(normalized)) as result:
        assert result.format == "JPEG"
        assert result.size == (1920, 960)
        assert not result.getexif()
    assert normalized.startswith(b"\xff\xd8\xff")
    assert len(normalized) <= equipment_media.MAX_EQUIPMENT_PHOTO_BYTES


def test_png_upload_remains_lossless_and_preserves_transparency():
    output = BytesIO()
    image = Image.new("RGBA", (2200, 1100), (40, 80, 120, 255))
    ImageDraw.Draw(image).rectangle((0, 0, 250, 250), fill=(10, 20, 30, 0))
    image.save(output, format="PNG")

    normalized = equipment_media.normalize_equipment_photo(output.getvalue())

    with Image.open(BytesIO(normalized)) as result:
        assert result.format == "PNG"
        assert result.size == (1920, 960)
        assert result.mode == "RGBA"
        # Check an interior point of a transparent region, away from the
        # Lanczos-resampled boundary where alpha blending is expected.
        assert result.getpixel((50, 50))[3] == 0
        assert result.getpixel((500, 500)) == (40, 80, 120, 255)
    assert normalized.startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize("payload", [b"", b"not-an-image", b"GIF89a\x00\x00"])
def test_normalization_rejects_empty_corrupt_or_unsupported_payload(payload):
    with pytest.raises(ValueError):
        equipment_media.normalize_equipment_photo(payload)


def test_normalization_rejects_payload_above_upload_limit():
    with pytest.raises(ValueError, match="10 MB"):
        equipment_media.normalize_equipment_photo(b"x" * (equipment_media.MAX_EQUIPMENT_PHOTO_BYTES + 1))


def test_normalization_enforces_pixel_limit(monkeypatch):
    source = _image_bytes("JPEG", (100, 100))
    monkeypatch.setattr(equipment_media, "MAX_EQUIPMENT_PHOTO_PIXELS", 9999)
    with pytest.raises(ValueError, match="pixel count"):
        equipment_media.normalize_equipment_photo(source)


def test_equipment_media_inventory_is_read_only_and_reports_duplicates(tmp_path):
    db_path = tmp_path / "medical_device.db"
    image = b"\xff\xd8\xffsame-image"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE information (name TEXT, photo BLOB)")
    conn.executemany(
        "INSERT INTO information (name, photo) VALUES (?, ?)",
        [
            ("xray", image),
            ("ultrasound", image),
            ("mri", "LEGACY_TELEGRAM_FILE_ID"),
            ("ct", None),
            ("pet", b"\x89PNG\r\n\x1a\nother-image"),
        ],
    )
    conn.commit()
    conn.close()
    before = hashlib.sha256(db_path.read_bytes()).hexdigest()

    report = equipment_media.inspect_equipment_media(db_path, top_n=2)

    after = hashlib.sha256(db_path.read_bytes()).hexdigest()
    assert before == after
    assert report["media"]["device_rows"] == 5
    assert report["media"]["blob_count"] == 3
    assert report["media"]["blob_bytes"] == len(image) * 2 + len(b"\x89PNG\r\n\x1a\nother-image")
    assert report["media"]["legacy_reference_count"] == 1
    assert report["media"]["empty_count"] == 1
    assert report["media"]["duplicate_group_count"] == 1
    assert report["media"]["duplicate_extra_bytes"] == len(image)
    assert report["media"]["duplicates"][0]["devices"] == ["ultrasound", "xray"]
    assert len(report["media"]["largest"]) == 2


def test_equipment_media_inventory_rejects_missing_table(tmp_path):
    db_path = tmp_path / "bad.db"
    sqlite3.connect(db_path).close()
    with pytest.raises(sqlite3.OperationalError):
        equipment_media.inspect_equipment_media(db_path)


def test_jpeg_orientation_is_applied_and_exif_metadata_is_not_retained():
    output = BytesIO()
    image = Image.new("RGB", (2400, 1200), (90, 120, 150))
    exif = Image.Exif()
    exif[274] = 6  # Rotate 90 degrees clockwise for display.
    exif[270] = "private equipment-room metadata"
    image.save(output, format="JPEG", exif=exif)

    normalized = equipment_media.normalize_equipment_photo(output.getvalue())

    with Image.open(BytesIO(normalized)) as result:
        assert result.format == "JPEG"
        assert result.size == (960, 1920)
        assert not result.getexif()
