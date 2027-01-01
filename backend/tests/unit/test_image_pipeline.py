"""Unit tests for ImageProcessor, DirectImageExtractor, and ImageDownloader."""

import asyncio
import io
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from app.core.exceptions import MediaProcessingError, SecurityViolationError
from app.downloaders.base import DownloadJob, ImageDownloadItem
from app.downloaders.image_downloader import ImageDownloader
from app.extractors.direct_image import DirectImageExtractor
from app.models.enums import ImageOutputFormat, MediaType, Platform
from app.processors.image import ImageProcessor


def _make_png_bytes(width: int = 32, height: int = 24, rgba: bool = True) -> bytes:
    mode = "RGBA" if rgba else "RGB"
    color = (40, 120, 220, 180) if rgba else (40, 120, 220)
    img = Image.new(mode, (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_mock_http_client(routes: dict[str, tuple[int, dict[str, str], bytes]]) -> Any:
    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        status, headers, content = routes[url]
        return httpx.Response(status_code=status, headers=headers, content=content)

    transport = httpx.MockTransport(_handler)
    return lambda: httpx.AsyncClient(transport=transport, follow_redirects=False)


@pytest.mark.asyncio
async def test_image_processor_inspects_and_converts_formats(tmp_path: Path) -> None:
    processor = ImageProcessor()
    png_path = tmp_path / "sample.png"
    png_path.write_bytes(_make_png_bytes(64, 48, rgba=True))

    info = await processor.inspect(png_path)
    assert info.width == 64
    assert info.height == 48
    assert info.ext == "png"

    jpg_path = tmp_path / "converted.jpg"
    await processor.convert(png_path, jpg_path, ImageOutputFormat.JPG)
    jpg_info = await processor.inspect(jpg_path)
    assert jpg_info.ext == "jpg"
    assert jpg_info.width == 64

    webp_path = tmp_path / "converted.webp"
    await processor.convert(png_path, webp_path, ImageOutputFormat.WEBP)
    webp_info = await processor.inspect(webp_path)
    assert webp_info.ext == "webp"

    bad_file = tmp_path / "bad.jpg"
    bad_file.write_bytes(b"not-an-image")
    with pytest.raises(MediaProcessingError):
        await processor.inspect(bad_file)


@pytest.mark.asyncio
async def test_direct_image_extractor_single_and_ssrf_redirect_guard() -> None:
    png_bytes = _make_png_bytes(100, 50)
    routes = {
        "https://cdn.example.com/photo.png": (
            200,
            {"content-type": "image/png", "content-length": str(len(png_bytes))},
            png_bytes,
        ),
        "https://cdn.example.com/redirect.png": (
            302,
            {"location": "http://127.0.0.1:8080/internal.png"},
            b"",
        ),
    }
    extractor = DirectImageExtractor(http_client_factory=_make_mock_http_client(routes))

    assert extractor.supports_url("https://cdn.example.com/photo.png") is True
    assert extractor.supports_url("https://www.instagram.com/p/photo.jpg") is False
    assert extractor.supports_url("https://x.com/user/photo.png") is False

    result = await extractor.analyze("https://cdn.example.com/photo.png")
    assert result.metadata.platform == Platform.DIRECT
    assert result.metadata.media_type == MediaType.IMAGE
    assert result.image_formats[0].width == 100
    assert result.image_formats[0].height == 50
    assert result.image_formats[0].ext == "png"

    with pytest.raises(SecurityViolationError):
        await extractor.analyze("https://cdn.example.com/redirect.png")


@pytest.mark.asyncio
async def test_direct_image_extractor_gallery_extraction() -> None:
    class _FakeGalleryJob:
        def __init__(self, _url: str) -> None:
            self.exception = None
            self.data_urls = [
                "https://img.example.com/1.jpg",
                "https://127.0.0.1/ssrf.jpg",  # Must be filtered out by URL safety!
                "https://img.example.com/2.webp",
            ]
            self.data_meta = [
                {"extension": "jpg", "width": 1200, "height": 800, "gallery_title": "Trip"},
                {"extension": "jpg"},
                {"extension": "webp", "width": 800, "height": 600, "author": "Alice"},
            ]

        def run(self) -> None:
            return None

    extractor = DirectImageExtractor(
        gallery_finder=lambda _url: object(),
        gallery_job_factory=_FakeGalleryJob,
    )
    assert extractor.supports_url("https://www.flickr.com/photos/alice/sets/1") is True

    result = await extractor.analyze("https://www.flickr.com/photos/alice/sets/1")
    assert result.metadata.media_type == MediaType.COLLECTION
    assert result.metadata.title == "Trip"
    assert result.metadata.author == "Alice"
    assert len(result.image_formats) == 2
    assert [i.ext for i in result.image_formats] == ["jpg", "webp"]


@pytest.mark.asyncio
async def test_image_downloader_single_gallery_collisions_and_cancel(tmp_path: Path) -> None:
    png_bytes = _make_png_bytes(40, 40)
    routes = {
        "https://img.example.com/pic1.png": (
            200,
            {"content-type": "image/png", "content-length": str(len(png_bytes))},
            png_bytes,
        ),
        "https://img.example.com/pic2.png": (
            200,
            {"content-type": "image/png", "content-length": str(len(png_bytes))},
            png_bytes,
        ),
    }
    downloader = ImageDownloader(http_client_factory=_make_mock_http_client(routes))

    # Single image converted to JPG + collision avoidance
    single_job = DownloadJob(
        task_id="img1",
        url="https://img.example.com/pic1.png",
        platform=Platform.DIRECT,
        output_dir=tmp_path,
        format_id="img_0",
        title="Wallpaper",
        target_image_format=ImageOutputFormat.JPG,
        image_items=(
            ImageDownloadItem(
                format_id="img_0",
                url="https://img.example.com/pic1.png",
                ext="png",
                title="Wallpaper",
            ),
        ),
    )
    out1 = await downloader.download(single_job, lambda _p: None, lambda: False)
    out2 = await downloader.download(single_job, lambda _p: None, lambda: False)
    assert out1.filename == "Wallpaper.jpg"
    assert out2.filename == "Wallpaper (1).jpg"

    # Multi-image gallery download to WEBP
    gallery_job = DownloadJob(
        task_id="gal1",
        url="https://www.flickr.com/photos/alice/sets/1",
        platform=Platform.DIRECT,
        output_dir=tmp_path,
        format_id="img_0",
        title="Vacation",
        target_image_format=ImageOutputFormat.WEBP,
        image_items=(
            ImageDownloadItem("img_0", "https://img.example.com/pic1.png", "png", "Sunrise"),
            ImageDownloadItem("img_1", "https://img.example.com/pic2.png", "png", "Sunset"),
        ),
    )
    gal_out = await downloader.download(gallery_job, lambda _p: None, lambda: False)
    assert gal_out.filename == "Vacation"
    assert len(gal_out.items) == 2
    assert all(item.format == "webp" for item in gal_out.items)
    assert not list((tmp_path / "direct").glob(".tmp_*"))

    # Cancelled gallery cleans up directory & temp files
    with pytest.raises(asyncio.CancelledError):
        await downloader.download(gallery_job, lambda _p: None, lambda: True)
    assert not (tmp_path / "direct" / "Vacation (1)").exists()
