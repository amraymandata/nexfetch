"""Direct image and public gallery extractor powered by Pillow, HTTPX, and gallery-dl."""

import asyncio
import logging
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import gallery_dl.extractor
import gallery_dl.job
import httpx

from app.core.exceptions import (
    ExtractionError,
    ExtractionTimeoutError,
    MediaNotFoundError,
)
from app.core.http_safety import safe_stream_to_file
from app.core.logging import redact_url_for_logs
from app.core.security import sanitize_filename, validate_and_sanitize_url
from app.extractors.base import BaseExtractor, ExtractorCapabilities
from app.extractors.registry import ExtractorRegistry
from app.models.analysis import AnalysisResult, ImageFormatOption, MediaMetadata
from app.models.enums import ImageOutputFormat, MediaType, Platform
from app.processors.image import ImageProcessor

logger = logging.getLogger(__name__)

_DIRECT_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
_SUPPORTED_IMAGE_OUTPUTS = [
    ImageOutputFormat.JPG,
    ImageOutputFormat.PNG,
    ImageOutputFormat.WEBP,
]


def _has_direct_image_extension(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return any(path.endswith(ext) for ext in _DIRECT_IMAGE_EXTENSIONS)


def _derive_image_title(url: str, fallback: str = "Image") -> str:
    raw_name = Path(unquote(urlsplit(url).path)).stem
    return sanitize_filename(raw_name, fallback=fallback)


class DirectImageExtractor(BaseExtractor):
    """Extracts metadata from direct image URLs and non-social public galleries."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        max_image_size_bytes: int = 50 * 1024 * 1024,
        image_processor: ImageProcessor | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        gallery_finder: Callable[[str], Any] | None = None,
        gallery_job_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._max_image_size_bytes = max_image_size_bytes
        self._image_processor = image_processor or ImageProcessor()
        self._http_client_factory = http_client_factory
        self._gallery_finder = gallery_finder or gallery_dl.extractor.find
        self._gallery_job_factory = gallery_job_factory or gallery_dl.job.DataJob

    @property
    def capabilities(self) -> ExtractorCapabilities:
        return ExtractorCapabilities(
            platform=Platform.DIRECT,
            display_name="Direct Image & Public Galleries",
            supported_media_types=(MediaType.IMAGE, MediaType.COLLECTION),
            notes=(
                "Supports direct JPG/PNG/WEBP image links and gallery-dl public image galleries "
                "(excluding social platforms handled by Phase 3 extractors)."
            ),
        )

    def supports_url(self, url: str) -> bool:
        if ExtractorRegistry.detect_platform(url) is not None:
            return False
        if _has_direct_image_extension(url):
            return True
        try:
            return self._gallery_finder(url) is not None
        except Exception:
            return False

    async def analyze(self, url: str) -> AnalysisResult:
        """Inspect a direct image URL or extract image items from a public gallery."""
        logger.info("Analyzing direct image/gallery URL: %s", redact_url_for_logs(url))
        if _has_direct_image_extension(url):
            return await self._analyze_direct_image(url)
        return await self._analyze_gallery(url)

    async def _analyze_direct_image(self, url: str) -> AnalysisResult:
        with tempfile.TemporaryDirectory(prefix="socialdx_img_analyze_") as tmp_dir:
            probe_path = Path(tmp_dir) / "probe_image"
            final_url, content_type, size_bytes = await safe_stream_to_file(
                url,
                probe_path,
                timeout_seconds=self._timeout_seconds,
                max_size_bytes=self._max_image_size_bytes,
                http_client_factory=self._http_client_factory,
            )
            if content_type and not content_type.lower().startswith("image/"):
                raise ExtractionError(
                    f"URL did not return an image content-type (received: {content_type})."
                )

            img_info = await self._image_processor.inspect(probe_path)
            title = _derive_image_title(final_url, fallback="Image")
            option = ImageFormatOption(
                format_id="img_0",
                ext=img_info.ext,
                width=img_info.width,
                height=img_info.height,
                filesize=size_bytes,
                index=0,
                title=title,
                url=final_url,
                available_output_formats=list(_SUPPORTED_IMAGE_OUTPUTS),
            )
            metadata = MediaMetadata(
                media_id="img_0",
                title=title,
                thumbnail=final_url,
                duration_seconds=None,
                author=None,
                platform=Platform.DIRECT,
                media_type=MediaType.IMAGE,
                webpage_url=final_url,
                filesize_estimate=size_bytes,
            )
            return AnalysisResult(
                metadata=metadata,
                image_formats=[option],
            )

    async def _analyze_gallery(self, url: str) -> AnalysisResult:
        def _run_gallery_job() -> tuple[list[str], list[dict[str, Any]]]:
            job = self._gallery_job_factory(url)
            job.run()
            if getattr(job, "exception", None):
                raise ExtractionError(f"Gallery extraction failed: {job.exception}")
            urls = list(getattr(job, "data_urls", []) or [])
            metas = list(getattr(job, "data_meta", []) or [])
            return urls, metas

        try:
            raw_urls, raw_metas = await asyncio.wait_for(
                asyncio.to_thread(_run_gallery_job),
                timeout=self._timeout_seconds + 2.0,
            )
        except TimeoutError as exc:
            raise ExtractionTimeoutError("Timed out while extracting gallery metadata.") from exc
        except ExtractionError:
            raise
        except Exception as exc:
            raise ExtractionError(f"Failed to extract image gallery: {exc}") from exc

        image_options: list[ImageFormatOption] = []
        gallery_title: str | None = None
        gallery_author: str | None = None

        for idx, raw_item_url in enumerate(raw_urls):
            if not isinstance(raw_item_url, str):
                continue
            try:
                safe_item_url = validate_and_sanitize_url(raw_item_url)
            except Exception:
                continue

            meta = (
                raw_metas[idx]
                if idx < len(raw_metas) and isinstance(raw_metas[idx], dict)
                else {}
            )
            raw_ext = str(meta.get("extension") or "").lower().lstrip(".")
            if raw_ext == "jpeg":
                raw_ext = "jpg"
            if raw_ext not in {"jpg", "png", "webp"}:
                path_ext = Path(urlsplit(safe_item_url).path).suffix.lower().lstrip(".")
                raw_ext = "jpg" if path_ext == "jpeg" else path_ext
            if raw_ext not in {"jpg", "png", "webp"}:
                raw_ext = "jpg"

            item_title = meta.get("title") or meta.get("filename") or f"image_{idx + 1}"
            if gallery_title is None and meta.get("gallery_title"):
                gallery_title = str(meta["gallery_title"])
            if gallery_author is None and (meta.get("author") or meta.get("uploader")):
                gallery_author = str(meta.get("author") or meta.get("uploader"))

            image_options.append(
                ImageFormatOption(
                    format_id=f"img_{len(image_options)}",
                    ext=raw_ext,
                    width=_safe_positive_int(meta.get("width")),
                    height=_safe_positive_int(meta.get("height")),
                    filesize=_safe_positive_int(meta.get("filesize")),
                    index=len(image_options),
                    title=str(item_title),
                    url=safe_item_url,
                    available_output_formats=list(_SUPPORTED_IMAGE_OUTPUTS),
                )
            )

        if not image_options:
            raise MediaNotFoundError("No downloadable images were found at the provided URL.")

        media_type = MediaType.COLLECTION if len(image_options) > 1 else MediaType.IMAGE
        resolved_title = gallery_title or image_options[0].title or _derive_image_title(
            url, fallback="Image Gallery"
        )
        metadata = MediaMetadata(
            media_id=None,
            title=resolved_title,
            thumbnail=image_options[0].url,
            duration_seconds=None,
            author=gallery_author,
            platform=Platform.DIRECT,
            media_type=media_type,
            webpage_url=url,
            filesize_estimate=sum(opt.filesize or 0 for opt in image_options) or None,
        )
        return AnalysisResult(
            metadata=metadata,
            image_formats=image_options,
        )


def _safe_positive_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value)
        return parsed if parsed > 0 else None
    except (TypeError, ValueError):
        return None
