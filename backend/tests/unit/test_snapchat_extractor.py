"""Unit tests for SnapchatExtractor covering Spotlight, public links, partial status, errors."""

from typing import Any

import httpx
import pytest
from yt_dlp.utils import DownloadError

from app.core.exceptions import (
    ExtractionError,
    MediaNotFoundError,
    RestrictedContentError,
    SecurityViolationError,
    UnsupportedPlatformError,
)
from app.extractors.snapchat import SnapchatExtractor
from app.models.enums import MediaType, Platform, PlatformSupportStatus


class _MockSnapYdl:
    def __init__(self, payload: dict[str, Any] | None = None, exc: Exception | None = None) -> None:
        self._payload = payload
        self._exc = exc

    def __enter__(self) -> "_MockSnapYdl":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
        assert download is False
        if self._exc:
            raise self._exc
        assert self._payload is not None
        return self._payload


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.snapchat.com/spotlight/W7_abc123", True),
        ("https://www.snapchat.com/@creator/spotlight/123", True),
        ("https://t.snapchat.com/xyz123", True),
        ("https://story.snapchat.com/s/creator", True),
        ("https://evil.com/snapchat.com/spotlight/123", False),
    ],
)
def test_snapchat_url_recognition_and_partial_capability_status(url: str, expected: bool) -> None:
    ext = SnapchatExtractor()
    assert ext.supports_url(url) is expected
    assert ext.capabilities.status == PlatformSupportStatus.PARTIAL


@pytest.mark.asyncio
async def test_snapchat_extracts_spotlight_video_and_resolves_short_link() -> None:
    spotlight_payload = {
        "id": "W7_abc123",
        "title": "Public Spotlight Video",
        "uploader": "Snap Creator",
        "duration": 14.2,
        "thumbnail": "https://cf-st.sc-cdn.net/thumb.jpg",
        "webpage_url": "https://www.snapchat.com/spotlight/W7_abc123",
        "formats": [
            {
                "format_id": "mp4_720",
                "ext": "mp4",
                "width": 720,
                "height": 1280,
                "vcodec": "h264",
                "acodec": "aac",
                "filesize": 2_400_000,
            }
        ],
    }

    def _handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://t.snapchat.com/xyz123":
            return httpx.Response(
                302,
                headers={"location": "https://www.snapchat.com/spotlight/W7_abc123"},
            )
        return httpx.Response(200)

    extractor = SnapchatExtractor(
        ydl_factory=lambda _opts: _MockSnapYdl(payload=spotlight_payload),
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(_handler), follow_redirects=False
        ),
    )

    result = await extractor.analyze("https://t.snapchat.com/xyz123")
    assert result.metadata.platform == Platform.SNAPCHAT
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.metadata.media_id == "W7_abc123"
    assert [r.height for r in result.available_resolutions] == [1280]


@pytest.mark.asyncio
async def test_snapchat_extracts_public_story_via_gallery_dl() -> None:
    class _FakeSnapJob:
        def __init__(self, _url: str) -> None:
            self.exception = None
            self.data_urls = ["https://cf-st.sc-cdn.net/story1.mp4"]
            self.data_meta = [{"extension": "mp4", "username": "snapuser", "duration": 9.0}]

        def run(self) -> None:
            return None

    extractor = SnapchatExtractor(gallery_job_factory=_FakeSnapJob)
    result = await extractor.analyze("https://www.snapchat.com/add/snapuser")
    assert result.metadata.platform == Platform.SNAPCHAT
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.gallery_items[0].ext == "mp4"


@pytest.mark.asyncio
async def test_snapchat_conservative_rejection_of_unsupported_private_and_ssrf() -> None:
    extractor = SnapchatExtractor(gallery_finder=lambda _u: None)

    with pytest.raises(UnsupportedPlatformError):
        await extractor.analyze("https://www.snapchat.com/login")

    with pytest.raises(ExtractionError, match="not reliably supported"):
        await extractor.analyze("https://story.snapchat.com/s/unsupported")

    # LimitedSupport extractor from gallery-dl must be rejected cleanly
    class SnapchatLimitedSupportExtractor:
        pass

    limited_ext = SnapchatExtractor(gallery_finder=lambda _u: SnapchatLimitedSupportExtractor())
    with pytest.raises(ExtractionError, match="not available for this URL format"):
        await limited_ext.analyze("https://www.snapchat.com/s/limited")

    # Private / deleted mapping
    priv_ext = SnapchatExtractor(
        ydl_factory=lambda _opts: _MockSnapYdl(exc=DownloadError("ERROR: Private story login"))
    )
    with pytest.raises(RestrictedContentError):
        await priv_ext.analyze("https://www.snapchat.com/spotlight/W7_private")

    missing_ext = SnapchatExtractor(
        ydl_factory=lambda _opts: _MockSnapYdl(exc=DownloadError("ERROR: 404 Not Found"))
    )
    with pytest.raises(MediaNotFoundError):
        await missing_ext.analyze("https://www.snapchat.com/spotlight/W7_missing")

    # SSRF redirect guard
    evil_ext = SnapchatExtractor(
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(
                    302, headers={"location": "http://169.254.169.254/latest"}
                )
            ),
            follow_redirects=False,
        )
    )
    with pytest.raises(SecurityViolationError):
        await evil_ext.analyze("https://t.snapchat.com/evil")
