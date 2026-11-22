from __future__ import annotations

import os
import uuid
from pathlib import Path

from pdv.config import settings
from pdv.services import DomainError

_IMAGE_FORMATS: tuple[tuple[str, str, bytes], ...] = (
    ("image/png", "png", b"\x89PNG\r\n\x1a\n"),
    ("image/jpeg", "jpg", b"\xff\xd8\xff"),
    ("image/webp", "webp", b"RIFF"),
)


def product_image_directory() -> Path:
    return settings.data_dir / "product-images"


def image_media_type(image_path: str) -> str:
    if image_path.endswith(".png"):
        return "image/png"
    if image_path.endswith(".jpg"):
        return "image/jpeg"
    return "image/webp"


def validate_product_image(content: bytes, content_type: str | None) -> tuple[str, str]:
    if not content:
        raise DomainError(422, "EMPTY_PRODUCT_IMAGE", "Envie uma imagem não vazia.")
    if len(content) > settings.product_image_max_bytes:
        raise DomainError(413, "PRODUCT_IMAGE_TOO_LARGE", "A imagem deve ter no máximo 5 MB.")

    for media_type, extension, signature in _IMAGE_FORMATS:
        if not content.startswith(signature):
            continue
        if media_type == "image/webp" and content[8:12] != b"WEBP":
            continue
        if content_type != media_type:
            raise DomainError(
                422, "INVALID_PRODUCT_IMAGE", "O tipo informado não corresponde à imagem."
            )
        return media_type, extension
    raise DomainError(422, "INVALID_PRODUCT_IMAGE", "Envie uma imagem PNG, JPEG ou WebP válida.")


def save_product_image(product_id: str, content: bytes, content_type: str | None) -> str:
    _, extension = validate_product_image(content, content_type)
    directory = product_image_directory()
    directory.mkdir(parents=True, exist_ok=True)
    image_name = f"{product_id}-{uuid.uuid4().hex}.{extension}"
    destination = directory / image_name
    temporary = directory / f".{image_name}.upload"
    temporary.write_bytes(content)
    os.replace(temporary, destination)
    return image_name


def product_image_file(image_path: str | None) -> Path | None:
    if not image_path or Path(image_path).name != image_path:
        return None
    candidate = product_image_directory() / image_path
    return candidate if candidate.is_file() else None


def delete_product_image(image_path: str | None) -> None:
    candidate = product_image_file(image_path)
    if candidate:
        candidate.unlink(missing_ok=True)
