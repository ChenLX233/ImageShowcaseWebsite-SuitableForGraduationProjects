"""Image validation, EXIF extraction (privacy-safe), and WebP thumbnail generation."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError
from PIL.ExifTags import TAGS

# Guard against decompression bombs (e.g., 100k x 100k pixel malicious images).
Image.MAX_IMAGE_PIXELS = 40_000_000

THUMBNAIL_MAX_WIDTH = 800
OPTIMIZED_MAX_WIDTH = 2400
ALLOWED_FORMATS = {"JPEG", "PNG", "GIF", "WEBP"}
EXTENSION_BY_FORMAT = {
    "JPEG": "jpg",
    "PNG": "png",
    "GIF": "gif",
    "WEBP": "webp",
}


class InvalidImageError(ValueError):
    """Raised when an uploaded file is not a valid, supported image."""


def _format_rational(value: Any) -> str | None:
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if num <= 0:
        return None
    return f"{num:g}"


def _format_shutter(value: Any) -> str | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if seconds <= 0:
        return None
    if seconds < 1:
        denom = round(1 / seconds)
        if denom > 0:
            return f"1/{denom}s"
    return f"{seconds:g}s"


def extract_safe_exif(img: Image.Image) -> dict[str, str | None]:
    """Extract non-sensitive camera metadata (model, lens settings) and never GPS."""
    result: dict[str, str | None] = {
        "camera_model": None,
        "focal_length": None,
        "aperture": None,
        "shutter_speed": None,
        "iso": None,
    }
    try:
        raw_exif = img.getexif()
    except Exception:
        return result

    if not raw_exif:
        return result

    decoded: dict[str, Any] = {}
    for tag_id, value in raw_exif.items():
        tag_name = TAGS.get(tag_id, tag_id)
        if isinstance(tag_name, str) and tag_name != "GPSInfo":
            decoded[tag_name] = value

    # Sub-IFD (ExifIFD = 0x8769) holds exposure/focal length tags on many cameras.
    try:
        exif_ifd = raw_exif.get_ifd(0x8769)
        if exif_ifd:
            for tag_id, value in exif_ifd.items():
                tag_name = TAGS.get(tag_id, tag_id)
                if isinstance(tag_name, str) and tag_name != "GPSInfo":
                    decoded[tag_name] = value
    except Exception:
        pass

    make = str(decoded.get("Make", "")).strip()
    model = str(decoded.get("Model", "")).strip()
    if model:
        if make and not model.lower().startswith(make.lower()):
            result["camera_model"] = f"{make} {model}"
        else:
            result["camera_model"] = model
    elif make:
        result["camera_model"] = make

    focal = _format_rational(decoded.get("FocalLength"))
    if focal:
        result["focal_length"] = f"{focal}mm"

    aperture = _format_rational(decoded.get("FNumber"))
    if aperture:
        result["aperture"] = f"f/{aperture}"

    shutter = _format_shutter(decoded.get("ExposureTime"))
    if shutter:
        result["shutter_speed"] = shutter

    iso_val = decoded.get("ISOSpeedRatings") or decoded.get("PhotographicSensitivity")
    if iso_val is not None:
        if isinstance(iso_val, (tuple, list)) and iso_val:
            iso_val = iso_val[0]
        try:
            result["iso"] = f"ISO {int(iso_val)}"
        except (TypeError, ValueError):
            pass

    return result


def process_and_save_image(
    file_stream: Any,
    upload_dir: str,
    thumbnail_dir: str,
    base_name: str,
) -> tuple[str, str, dict[str, str | None]]:
    """Validate an uploaded image stream, strip EXIF/GPS, and save full + WebP thumbnail.

    Returns:
        (saved_filename, thumbnail_filename, safe_exif_dict)
    """
    os.makedirs(upload_dir, exist_ok=True)
    os.makedirs(thumbnail_dir, exist_ok=True)

    # First verify the stream actually contains a valid image header.
    file_stream.seek(0)
    try:
        with Image.open(file_stream) as probe:
            probe.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise InvalidImageError("上传的文件不是有效的图片格式") from exc

    # Re-open after verify() to read pixel data and EXIF.
    file_stream.seek(0)
    try:
        with Image.open(file_stream) as img:
            img_format = (img.format or "").upper()
            if img_format not in ALLOWED_FORMATS:
                raise InvalidImageError("仅支持 JPG、PNG、GIF、WebP 图片")

            exif_meta = extract_safe_exif(img)
            ext = EXTENSION_BY_FORMAT[img_format]
            saved_filename = f"{base_name}.{ext}"
            thumb_filename = f"{base_name}.webp"
            saved_path = Path(upload_dir) / saved_filename
            thumb_path = Path(thumbnail_dir) / thumb_filename

            # Preserve animated GIFs as-is (avoid stripping frames), still creating a static thumbnail.
            if img_format == "GIF" and getattr(img, "is_animated", False):
                file_stream.seek(0)
                with open(saved_path, "wb") as out:
                    out.write(file_stream.read())
                first_frame = img.convert("RGB")
                first_frame.thumbnail((THUMBNAIL_MAX_WIDTH, THUMBNAIL_MAX_WIDTH * 2), Image.Resampling.LANCZOS)
                first_frame.save(thumb_path, format="WEBP", quality=80, method=4)
                return saved_filename, thumb_filename, exif_meta

            # Apply EXIF orientation tag, then save without EXIF (strips GPS & privacy tags).
            transposed = ImageOps.exif_transpose(img)

            # Downscale excessively wide originals to protect bandwidth & disk IO.
            full_img = transposed.copy()
            if full_img.width > OPTIMIZED_MAX_WIDTH:
                new_h = round(full_img.height * (OPTIMIZED_MAX_WIDTH / full_img.width))
                full_img = full_img.resize((OPTIMIZED_MAX_WIDTH, new_h), Image.Resampling.LANCZOS)

            if img_format == "JPEG":
                if full_img.mode not in ("RGB", "L"):
                    full_img = full_img.convert("RGB")
                full_img.save(saved_path, format="JPEG", quality=88, optimize=True, progressive=True)
            elif img_format == "PNG":
                full_img.save(saved_path, format="PNG", optimize=True)
            elif img_format == "WEBP":
                full_img.save(saved_path, format="WEBP", quality=86, method=4)
            else:
                full_img.save(saved_path, format=img_format)

            # Generate lightweight WebP thumbnail for masonry gallery.
            thumb_img = transposed.copy()
            if thumb_img.mode not in ("RGB", "RGBA"):
                thumb_img = thumb_img.convert("RGB")
            thumb_img.thumbnail((THUMBNAIL_MAX_WIDTH, THUMBNAIL_MAX_WIDTH * 2), Image.Resampling.LANCZOS)
            thumb_img.save(thumb_path, format="WEBP", quality=80, method=4)

            return saved_filename, thumb_filename, exif_meta
    except InvalidImageError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise InvalidImageError("图片解析失败，请确认文件未损坏") from exc


def ensure_thumbnail_for_existing(
    upload_dir: str,
    thumbnail_dir: str,
    filename: str,
) -> str | None:
    """Create a WebP thumbnail for a legacy image if missing. Returns thumbnail filename or None."""
    src_path = Path(upload_dir) / filename
    if not src_path.is_file():
        return None

    os.makedirs(thumbnail_dir, exist_ok=True)
    stem = Path(filename).stem
    thumb_filename = f"{stem}.webp"
    thumb_path = Path(thumbnail_dir) / thumb_filename
    if thumb_path.is_file():
        return thumb_filename

    try:
        with Image.open(src_path) as img:
            transposed = ImageOps.exif_transpose(img)
            if transposed.mode not in ("RGB", "RGBA"):
                transposed = transposed.convert("RGB")
            transposed.thumbnail((THUMBNAIL_MAX_WIDTH, THUMBNAIL_MAX_WIDTH * 2), Image.Resampling.LANCZOS)
            transposed.save(thumb_path, format="WEBP", quality=80, method=4)
        return thumb_filename
    except Exception:
        return None
