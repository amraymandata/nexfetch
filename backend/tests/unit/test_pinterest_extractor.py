"""Unit tests for PinterestExtractor (video pins, image pins, pin.it redirects, SSRF)."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from yt_dlp.utils import DownloadError

from app.core.exceptions import (
    RestrictedContentError,
    SecurityViolationError,
    UnsupportedPlatformError,
)
from app.extractors.pinterest import PinterestExtractor, normalize_pinterest_url
from app.extractors.registry import ExtractorRegistry
from app.models.enums import MediaType, Platform


class _FakeYdl:
    def __init__(self, info: dict[str, Any] | None = None, error: Exception | None = None) -> None:
        self._info = info
        self._error = error

    def __enter__(self) -> "_FakeYdl":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
        assert download is False
        if self._error is not None:
            raise self._error
        return self._info or {}


class _FakeGalleryJob:
    def __init__(
        self,
        urls: list[str] | None = None,
        metas: list[dict[str, Any]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.data_urls = urls or []
        self.data_meta = metas or []
        self.data_post = metas[:1] if metas else []
        self.exception = error
        self.extractor = None

    def run(self) -> None:
        return None


def _mock_http_factory(handler: Any) -> Any:
    transport = httpx.MockTransport(handler)
    return lambda: httpx.AsyncClient(transport=transport, follow_redirects=False)


def test_pinterest_url_detection_and_normalization() -> None:
    assert ExtractorRegistry.detect_platform("https://www.pinterest.com/pin/123456789/") == (
        Platform.PINTEREST
    )
    assert ExtractorRegistry.detect_platform("https://pinterest.co.uk/pin/my-pin--987654/") == (
        Platform.PINTEREST
    )
    assert ExtractorRegistry.detect_platform("https://pin.it/abc123") == Platform.PINTEREST
    assert ExtractorRegistry.detect_platform("https://fr.pinterest.fr/pin/112233/") == (
        Platform.PINTEREST
    )
    assert ExtractorRegistry.detect_platform("https://notpinterest.com/pin/123/") is None

    canonical, pin_id = normalize_pinterest_url(
        "https://pinterest.de/pin/cool-design--555666777/?utm_source=copy&epik=dj0x"
    )
    assert canonical == "https://www.pinterest.com/pin/555666777/"
    assert pin_id == "555666777"


@pytest.mark.asyncio
async def test_pinterest_video_pin_extraction() -> None:
    info = {
        "id": "123456789",
        "title": "Design Inspiration Reel",
        "uploader": "StudioDX",
        "duration": 18.5,
        "thumbnail": "https://i.pinimg.com/736x/ab/cd/ef.jpg",
        "webpage_url": "https://www.pinterest.com/pin/123456789/",
        "formats": [
            {
                "format_id": "v720",
                "ext": "mp4",
                "width": 720,
                "height": 1280,
                "vcodec": "avc1.4d401f",
                "acodec": "mp4a.40.2",
                "filesize": 2_400_000,
            }
        ],
    }
    extractor = PinterestExtractor(
        ydl_factory=lambda _opts: _FakeYdl(info=info),
    )
    result = await extractor.analyze("https://www.pinterest.com/pin/123456789/?utm_source=share")

    assert result.metadata.platform == Platform.PINTEREST
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.metadata.title == "Design Inspiration Reel"
    assert result.video_formats[0].ext == "mp4"
    assert result.video_formats[0].has_audio is True


@pytest.mark.asyncio
async def test_pinterest_image_pin_gallery_fallback() -> None:
    extractor = PinterestExtractor(
        ydl_factory=lambda _opts: _FakeYdl(error=DownloadError("No video formats found")),
        gallery_job_factory=lambda _url: _FakeGalleryJob(
            urls=["https://i.pinimg.com/originals/11/22/33/poster.jpg"],
            metas=[
                {
                    "id": "445566",
                    "title": "Minimalist Poster",
                    "width": 1600,
                    "height": 2400,
                    "extension": "jpg",
                }
            ],
        ),
    )
    result = await extractor.analyze("https://www.pinterest.com/pin/445566/")

    assert result.metadata.platform == Platform.PINTEREST
    assert result.metadata.media_type == MediaType.IMAGE
    assert len(result.image_formats) == 1
    assert result.image_formats[0].url == "https://i.pinimg.com/originals/11/22/33/poster.jpg"


@pytest.mark.asyncio
async def test_pinterest_pin_it_redirect_and_html_image_fallback() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "pin.it":
            return httpx.Response(
                302,
                headers={"Location": "https://www.pinterest.com/pin/778899/"},
            )
        html_body = (
            '<html><head>'
            '<meta property="og:title" content="Architecture Photo" />'
            '<meta property="og:image" content="https://i.pinimg.com/736x/aa/bb/photo.jpg" />'
            '</head><body>'
            '<img src="https://i.pinimg.com/originals/aa/bb/photo.png" />'
            '</body></html>'
        )
        return httpx.Response(200, text=html_body)

    extractor = PinterestExtractor(
        ydl_factory=lambda _opts: _FakeYdl(error=DownloadError("No video")),
        gallery_job_factory=lambda _url: _FakeGalleryJob(urls=[]),
        http_client_factory=_mock_http_factory(_handler),
    )
    result = await extractor.analyze("https://pin.it/shortPin1")

    assert result.metadata.platform == Platform.PINTEREST
    assert result.metadata.media_type == MediaType.IMAGE
    assert result.metadata.title == "Architecture Photo"
    assert result.image_formats[0].url == "https://i.pinimg.com/originals/aa/bb/photo.png"
    assert result.image_formats[0].ext == "png"


@pytest.mark.asyncio
async def test_pinterest_pin_it_rejects_non_pinterest_redirect() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "pin.it":
            return httpx.Response(302, headers={"Location": "https://example.com/evil"})
        return httpx.Response(200, text="<html></html>")

    extractor = PinterestExtractor(
        http_client_factory=_mock_http_factory(_handler),
        ydl_factory=lambda _opts: _FakeYdl(info={}),
    )
    with pytest.raises(UnsupportedPlatformError):
        await extractor.analyze("https://pin.it/redirectOutside")


@pytest.mark.asyncio
async def test_pinterest_pin_it_blocks_private_ip_redirect() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/secret"})

    extractor = PinterestExtractor(
        http_client_factory=_mock_http_factory(_handler),
        ydl_factory=lambda _opts: _FakeYdl(info={}),
    )
    with pytest.raises(SecurityViolationError):
        await extractor.analyze("https://pin.it/ssrfAttempt")


@pytest.mark.asyncio
async def test_pinterest_html_video_fallback_and_restricted_error(tmp_path: Path) -> None:
    del tmp_path

    def _video_handler(_request: httpx.Request) -> httpx.Response:
        html_body = (
            '<html><head>'
            '<meta property="og:title" content="Cooking Clip" />'
            '<meta property="og:video" content="https://v1.pinimg.com/videos/mc/720p/clip.mp4" />'
            '<meta property="og:image" content="https://i.pinimg.com/736x/cc/dd/thumb.jpg" />'
            '</head></html>'
        )
        return httpx.Response(200, text=html_body)

    extractor = PinterestExtractor(
        ydl_factory=lambda _opts: _FakeYdl(error=DownloadError("No video")),
        gallery_job_factory=lambda _url: _FakeGalleryJob(urls=[]),
        http_client_factory=_mock_http_factory(_video_handler),
    )
    result = await extractor.analyze("https://www.pinterest.com/pin/991122/")
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.video_formats[0].direct_url == "https://v1.pinimg.com/videos/mc/720p/clip.mp4"
    # Excluded from JSON serialization!
    dumped = result.video_formats[0].model_dump()
    assert "direct_url" not in dumped

    def _forbidden_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Forbidden")

    restricted_extractor = PinterestExtractor(
        ydl_factory=lambda _opts: _FakeYdl(error=DownloadError("Login required")),
        gallery_job_factory=lambda _url: _FakeGalleryJob(urls=[]),
        http_client_factory=_mock_http_factory(_forbidden_handler),
    )
    with pytest.raises(RestrictedContentError):
        await restricted_extractor.analyze("https://www.pinterest.com/pin/991123/")
