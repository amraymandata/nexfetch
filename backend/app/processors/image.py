"""Asynchronous image validation, metadata inspection, and format conversion via Pillow."""

import asyncio
import contextlib
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from app.core.exceptions import MediaProcessingError
from app.models.enums import ImageOutputFormat

_PILLOW_FORMAT_NAMES: dict[ImageOutputFormat, str] = {
    ImageOutputFormat.JPG: "JPEG",
    ImageOutputFormat.PNG: "PNG",
    ImageOutputFormat.WEBP: "WEBP",
}


@dataclass(frozen=True)
class ImageInfo:
    """Metadata extracted from an image file."""

    width: int
    height: int
    ext: str
    size_bytes: int


class ImageProcessor:
    """Validates and converts image files without blocking the asyncio event loop."""

    async def inspect(self, image_path: Path) -> ImageInfo:
        """Inspect and validate a local image file."""
        if not image_path.is_file():
            raise MediaProcessingError(f"Image file does not exist: {image_path.name}")

        def _inspect() -> ImageInfo:
            try:
                with Image.open(image_path) as img:
                    img.verify()
                with Image.open(image_path) as img:
                    width, height = img.size
                    fmt = (img.format or "").lower()
            except (UnidentifiedImageError, OSError) as exc:
                raise MediaProcessingError(f"Invalid or corrupted image file: {exc}") from exc

            ext = "jpg" if fmt == "jpeg" else (fmt or "jpg")
            return ImageInfo(
                width=width,
                height=height,
                ext=ext,
                size_bytes=image_path.stat().st_size,
            )

        return await asyncio.to_thread(_inspect)

    async def convert(
        self,
        source_path: Path,
        output_path: Path,
        target_format: ImageOutputFormat,
    ) -> Path:
        """Convert source_path into target_format (JPG, PNG, or WEBP) safely."""
        if not source_path.is_file():
            raise MediaProcessingError(f"Source image does not exist: {source_path.name}")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_output = output_path.with_name(f".tmp_{output_path.stem}.{target_format.value}")

        def _convert() -> Path:
            try:
                with Image.open(source_path) as img:
                    pillow_format = _PILLOW_FORMAT_NAMES[target_format]
                    save_img = img
                    if target_format == ImageOutputFormat.JPG:
                        if img.mode in ("RGBA", "LA", "P"):
                            rgba = img.convert("RGBA")
                            background = Image.new("RGB", rgba.size, (255, 255, 255))
                            background.paste(rgba, mask=rgba.split()[3])
                            save_img = background
                        elif img.mode != "RGB":
                            save_img = img.convert("RGB")

                    save_kwargs: dict[str, object] = {}
                    if target_format in (ImageOutputFormat.JPG, ImageOutputFormat.WEBP):
                        save_kwargs["quality"] = 95

                    save_img.save(temp_output, format=pillow_format, **save_kwargs)

                if not temp_output.is_file() or temp_output.stat().st_size == 0:
                    raise MediaProcessingError("Image conversion produced an empty output file.")

                temp_output.replace(output_path)
                return output_path
            except (UnidentifiedImageError, OSError, ValueError) as exc:
                raise MediaProcessingError(f"Failed to convert image: {exc}") from exc
            finally:
                if temp_output.exists():
                    with contextlib.suppress(OSError):
                        temp_output.unlink()

        return await asyncio.to_thread(_convert)
