from __future__ import annotations

from io import BytesIO

from PIL import Image


def format_sampled_fps(value: float) -> str:
    return f"{float(value):.3f}".rstrip("0").rstrip(".")


def encode_image(
    image: Image.Image,
    image_format: str | None,
    jpeg_quality: int,
) -> tuple[bytes, str, str]:
    normalized = str(image_format or "jpeg").strip().lower()
    if normalized in {"jpeg", "jpg"}:
        pil_format, mime_type, extension = "JPEG", "image/jpeg", "jpg"
    elif normalized in {"png", "lossless"}:
        pil_format, mime_type, extension = "PNG", "image/png", "png"
    else:
        raise ValueError(
            f"Unsupported image format: {image_format!r}. Expected 'jpeg' or 'png'."
        )

    output_buffer = BytesIO()
    if pil_format == "JPEG":
        image.save(output_buffer, format=pil_format, quality=int(jpeg_quality))
    else:
        image.save(output_buffer, format=pil_format, compress_level=0)
    return output_buffer.getvalue(), mime_type, extension


def sanitize_image_payloads(value):
    """Omit inline image bytes from trajectory records without mutation."""
    if isinstance(value, dict):
        sanitized = {}
        for key, item in value.items():
            if (
                key in {"image_url", "url"}
                and isinstance(item, str)
                and item.startswith("data:image/")
            ):
                sanitized[key] = "data:image/...;base64,[omitted]"
            else:
                sanitized[key] = sanitize_image_payloads(item)
        return sanitized
    if isinstance(value, list):
        return [sanitize_image_payloads(item) for item in value]
    return value
