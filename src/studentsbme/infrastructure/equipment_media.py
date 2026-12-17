"""Shared validation for equipment images uploaded from web or Telegram."""

import warnings
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError


MAX_EQUIPMENT_PHOTO_BYTES = 10 * 1024 * 1024
MAX_EQUIPMENT_PHOTO_PIXELS = 24_000_000
MAX_EQUIPMENT_PHOTO_DIMENSION = 1920
JPEG_QUALITY = 88


def equipment_photo_filename(photo: bytes | bytearray | memoryview) -> str:
    """Return a truthful filename for PTB MIME inference."""
    prefix = bytes(photo[:12])
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return "equipment-photo.png"
    if prefix.startswith(b"\xff\xd8\xff"):
        return "equipment-photo.jpg"
    raise ValueError("photo must be a JPEG or PNG image")


def normalize_equipment_photo(photo_data: bytes | bytearray | memoryview, *,
                              max_pixels: int = MAX_EQUIPMENT_PHOTO_PIXELS) -> bytes:
    """Validate, orient, resize and re-encode a JPEG/PNG image safely.

    JPEG is re-encoded at quality 88 with chroma subsampling disabled to retain
    legible labels. PNG remains lossless and keeps alpha. EXIF and other
    non-essential metadata are not copied.
    """
    if not isinstance(photo_data, (bytes, bytearray, memoryview)):
        raise ValueError("photo_data must be bytes")
    payload = bytes(photo_data)
    if not payload:
        raise ValueError("photo_data must not be empty")
    if len(payload) > MAX_EQUIPMENT_PHOTO_BYTES:
        raise ValueError("photo_data exceeds the 10 MB upload limit")

    image_format = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(payload)) as source:
                image_format = source.format
                if image_format not in {"JPEG", "PNG"}:
                    raise ValueError("only JPEG and PNG images are supported")
                if getattr(source, "is_animated", False) or getattr(source, "n_frames", 1) != 1:
                    raise ValueError("animated images are not supported")
                width, height = source.size
                if width <= 0 or height <= 0 or width * height > max_pixels:
                    raise ValueError("image pixel count exceeds the allowed limit")
                source.verify()

            with Image.open(BytesIO(payload)) as source:
                image = ImageOps.exif_transpose(source)
                image.load()
                if image.width * image.height > max_pixels:
                    raise ValueError("image pixel count exceeds the allowed limit")
                image.thumbnail(
                    (MAX_EQUIPMENT_PHOTO_DIMENSION, MAX_EQUIPMENT_PHOTO_DIMENSION),
                    Image.Resampling.LANCZOS,
                )
                icc_profile = image.info.get("icc_profile")
                output = BytesIO()

                if image_format == "JPEG":
                    if image.mode != "RGB":
                        image = image.convert("RGB")
                    save_options = {
                        "format": "JPEG",
                        "quality": JPEG_QUALITY,
                        "optimize": True,
                        "progressive": True,
                        "subsampling": 0,
                    }
                else:
                    if image.mode not in {"1", "L", "LA", "P", "RGB", "RGBA"}:
                        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
                    save_options = {
                        "format": "PNG",
                        "optimize": True,
                        "compress_level": 9,
                    }
                if icc_profile:
                    save_options["icc_profile"] = icc_profile
                image.save(output, **save_options)
                normalized = output.getvalue()
    except ValueError:
        raise
    except (
        OSError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
    ) as exc:
        raise ValueError("invalid or unsafe JPEG/PNG image") from exc

    if not normalized or len(normalized) > MAX_EQUIPMENT_PHOTO_BYTES:
        raise ValueError("normalized image exceeds the 10 MB storage limit")
    if image_format == "JPEG" and not normalized.startswith(b"\xff\xd8\xff"):
        raise ValueError("JPEG normalization failed")
    if image_format == "PNG" and not normalized.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("PNG normalization failed")
    return normalized
