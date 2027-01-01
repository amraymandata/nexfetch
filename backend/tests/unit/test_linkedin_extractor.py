"""Unit tests for LinkedInExtractor (videos, images, carousels, lnkd.in, authwall)."""

import json
from typing import Any

import httpx
import pytest
from yt_dlp.utils import DownloadError

from app.core.exceptions import (
    RestrictedContentError,
    UnsupportedPlatformError,
)
from app.extractors.linkedin import LinkedInExtractor, sanitize_linkedin_url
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


def _mock_http_factory(handler: Any) -> Any:
    transport = httpx.MockTransport(handler)
    return lambda: httpx.AsyncClient(transport=transport, follow_redirects=False)


def test_linkedin_url_detection_and_sanitization() -> None:
    assert ExtractorRegistry.detect_platform(
        "https://www.linkedin.com/posts/alice_demo-activity-7123456789012345678-abcd"
    ) == Platform.LINKEDIN
    assert ExtractorRegistry.detect_platform(
        "https://www.linkedin.com/feed/update/urn:li:activity:7123456789012345678/"
    ) == Platform.LINKEDIN
    assert ExtractorRegistry.detect_platform("https://lnkd.in/dXyZ123") == Platform.LINKEDIN
    assert ExtractorRegistry.detect_platform("https://notlinkedin.com/posts/123") is None

    cleaned, post_id = sanitize_linkedin_url(
        "https://www.linkedin.com/feed/update/urn:li:ugcPost:7099887766/"
        "?utm_source=share&rcm=ACoAA&trk=public_post"
    )
    assert cleaned == "https://www.linkedin.com/feed/update/urn:li:ugcPost:7099887766/"
    assert post_id == "7099887766"


@pytest.mark.asyncio
async def test_linkedin_video_post_via_ytdlp() -> None:
    info = {
        "id": "7123456789012345678",
        "title": "Product Keynote Clip",
        "uploader": "NexFetch Labs",
        "duration": 42.0,
        "thumbnail": "https://media.licdn.com/dms/image/v2/thumb.jpg",
        "webpage_url": "https://www.linkedin.com/feed/update/urn:li:activity:7123456789012345678/",
        "formats": [
            {
                "format_id": "mp4-720",
                "ext": "mp4",
                "width": 1280,
                "height": 720,
                "vcodec": "avc1",
                "acodec": "mp4a",
            }
        ],
    }
    extractor = LinkedInExtractor(ydl_factory=lambda _opts: _FakeYdl(info=info))
    result = await extractor.analyze(
        "https://www.linkedin.com/feed/update/urn:li:activity:7123456789012345678/"
    )

    assert result.metadata.platform == Platform.LINKEDIN
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.metadata.title == "Product Keynote Clip"
    assert result.available_resolutions[0].height == 720


@pytest.mark.asyncio
async def test_linkedin_html_video_sources_fallback() -> None:
    sources = json.dumps(
        [
            {"src": "https://dms.licdn.com/playlist/vid/480p.mp4", "data-bitrate": 650000},
            {"src": "https://dms.licdn.com/playlist/vid/1080p.mp4", "data-bitrate": 3200000},
        ]
    ).replace('"', "&quot;")

    def _handler(_request: httpx.Request) -> httpx.Response:
        html_body = (
            '<html><head>'
            '<meta property="og:title" content="Engineering Demo Video" />'
            '<meta property="og:image" content="https://media.licdn.com/dms/image/v2/cover.jpg" />'
            f'</head><body><video data-sources="{sources}"></video></body></html>'
        )
        return httpx.Response(200, text=html_body)

    extractor = LinkedInExtractor(
        ydl_factory=lambda _opts: _FakeYdl(error=DownloadError("Unsupported URL")),
        http_client_factory=_mock_http_factory(_handler),
    )
    result = await extractor.analyze(
        "https://www.linkedin.com/feed/update/urn:li:ugcPost:7099887766/"
    )

    assert result.metadata.platform == Platform.LINKEDIN
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.video_formats[0].height == 1080
    assert result.video_formats[0].direct_url == "https://dms.licdn.com/playlist/vid/1080p.mp4"
    assert result.video_formats[1].height == 480
    assert "direct_url" not in result.video_formats[0].model_dump()


@pytest.mark.asyncio
async def test_linkedin_carousel_images_and_avatar_filtering() -> None:
    def _handler(_request: httpx.Request) -> httpx.Response:
        html_body = (
            '<html><head>'
            '<meta property="og:title" content="UI Tips Carousel" />'
            '</head><body>'
            '<img src="https://media.licdn.com/dms/image/v2/'
            'profile-displayphoto-shrink_100/avatar.jpg" />'
            '<img data-delayed-url="https://media.licdn.com/dms/image/v2/C4E22AQ/slide1.jpg" />'
            '<img src="https://static.licdn.com/aero-v1/logo.png" />'
            '<img data-delayed-url="https://media.licdn.com/dms/image/v2/C4E22AQ/slide2.png" />'
            '<img src="https://media.licdn.com/dms/image/v2/C4E22AQ/slide1.jpg?dup=1" />'
            '</body></html>'
        )
        return httpx.Response(200, text=html_body)

    extractor = LinkedInExtractor(
        ydl_factory=lambda _opts: _FakeYdl(error=DownloadError("No video")),
        http_client_factory=_mock_http_factory(_handler),
    )
    result = await extractor.analyze("https://www.linkedin.com/posts/alice_ui-tips-700112233-wxyz")

    assert result.metadata.platform == Platform.LINKEDIN
    assert result.metadata.media_type == MediaType.COLLECTION
    assert len(result.gallery_items) == 2
    assert result.gallery_items[0].url == "https://media.licdn.com/dms/image/v2/C4E22AQ/slide1.jpg"
    assert result.gallery_items[1].url == "https://media.licdn.com/dms/image/v2/C4E22AQ/slide2.png"


@pytest.mark.asyncio
async def test_linkedin_lnkd_in_redirect_and_authwall_handling() -> None:
    def _authwall_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "lnkd.in":
            return httpx.Response(
                302,
                headers={"Location": "https://www.linkedin.com/posts/alice_secret-12345-abcd"},
            )
        if "/authwall" in request.url.path:
            return httpx.Response(200, text="<html>Authwall</html>")
        return httpx.Response(302, headers={"Location": "https://www.linkedin.com/authwall"})

    extractor = LinkedInExtractor(
        ydl_factory=lambda _opts: _FakeYdl(error=DownloadError("No video")),
        http_client_factory=_mock_http_factory(_authwall_handler),
    )
    with pytest.raises(RestrictedContentError) as exc_info:
        await extractor.analyze("https://lnkd.in/privatePost")
    assert "private or requires signing in" in str(exc_info.value).lower()

    def _http_999_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(999, text="Blocked")

    extractor_999 = LinkedInExtractor(
        ydl_factory=lambda _opts: _FakeYdl(error=DownloadError("No video")),
        http_client_factory=_mock_http_factory(_http_999_handler),
    )
    with pytest.raises(RestrictedContentError):
        await extractor_999.analyze("https://www.linkedin.com/posts/bob_blocked-999-wxyz")


@pytest.mark.asyncio
async def test_linkedin_lnkd_in_rejects_external_redirect() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "lnkd.in":
            return httpx.Response(302, headers={"Location": "https://example.org/phish"})
        return httpx.Response(200, text="<html></html>")

    extractor = LinkedInExtractor(
        ydl_factory=lambda _opts: _FakeYdl(info={}),
        http_client_factory=_mock_http_factory(_handler),
    )
    with pytest.raises(UnsupportedPlatformError):
        await extractor.analyze("https://lnkd.in/external")
