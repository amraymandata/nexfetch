"""Unit tests for FacebookExtractor covering videos, Reels, share redirects, images, errors."""

from typing import Any

import httpx
import pytest
from yt_dlp.utils import DownloadError

from app.core.exceptions import (
    MediaNotFoundError,
    RateLimitError,
    RestrictedContentError,
    SecurityViolationError,
)
from app.extractors.facebook import FacebookExtractor
from app.models.enums import AudioOutputFormat, MediaType, Platform, StreamType
from tests.unit.test_phase2_video_audio import StubMediaProcessor


class _MockYdl:
    def __init__(self, payload: dict[str, Any] | None = None, exc: Exception | None = None) -> None:
        self._payload = payload
        self._exc = exc

    def __enter__(self) -> "_MockYdl":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
        assert download is False
        if self._exc:
            raise self._exc
        assert self._payload is not None
        return {**self._payload, "_seen_url": url}


def _fb_video_payload() -> dict[str, Any]:
    return {
        "id": "987654321",
        "title": "Public Facebook Reel Demo",
        "description": "Public reel description",
        "uploader": "Social DX Page",
        "uploader_id": "socialdxpage",
        "upload_date": "20261110",
        "duration": 42.5,
        "thumbnail": "https://scontent.xx.fbcdn.net/thumb.jpg",
        "webpage_url": "https://www.facebook.com/reel/987654321",
        "formats": [
            {
                "format_id": "sd",
                "ext": "mp4",
                "width": 640,
                "height": 360,
                "vcodec": "avc1.42001E",
                "acodec": "mp4a.40.2",
                "filesize": 4_500_000,
                "tbr": 850.0,
            },
            {
                "format_id": "hd_v",
                "ext": "mp4",
                "width": 1080,
                "height": 1920,
                "vcodec": "avc1.640028",
                "acodec": "none",
                "filesize": 14_000_000,
                "tbr": 2600.0,
            },
            {
                "format_id": "hd_a",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "abr": 128.0,
                "filesize": 750_000,
            },
        ],
    }


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.facebook.com/watch/?v=123", True),
        ("https://m.facebook.com/reel/987654321", True),
        ("https://fb.watch/xyz123/", True),
        ("https://www.facebook.com/share/v/abc/", True),
        ("https://evil.com/facebook.com/watch/?v=1", False),
        ("https://www.instagram.com/reel/abc/", False),
    ],
)
def test_facebook_url_recognition(url: str, expected: bool) -> None:
    assert FacebookExtractor().supports_url(url) is expected


@pytest.mark.asyncio
async def test_facebook_extracts_video_and_adaptive_streams() -> None:
    processor = StubMediaProcessor(available=True)
    extractor = FacebookExtractor(
        ydl_factory=lambda _opts: _MockYdl(payload=_fb_video_payload()),
        media_processor=processor,
    )

    result = await extractor.analyze("https://www.facebook.com/reel/987654321")
    assert result.metadata.platform == Platform.FACEBOOK
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.metadata.upload_date == "2026-11-10"
    assert result.metadata.author == "Social DX Page"
    assert result.metadata.author_username == "socialdxpage"
    assert [r.height for r in result.available_resolutions] == [1920, 360]

    by_id = {f.format_id: f for f in result.video_formats}
    assert by_id["sd"].stream_type == StreamType.PROGRESSIVE
    assert by_id["hd_v"].requires_merge is True
    assert AudioOutputFormat.MP3 in [o.format for o in result.audio_conversion_options]


@pytest.mark.asyncio
async def test_facebook_resolves_fb_watch_redirect_safely() -> None:
    seen_urls: list[str] = []

    class _CapturingYdl(_MockYdl):
        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            seen_urls.append(url)
            return super().extract_info(url, download=download)

    def _handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://fb.watch/abc/":
            return httpx.Response(
                302,
                headers={"location": "https://www.facebook.com/watch/?v=987654321"},
            )
        return httpx.Response(200)

    transport = httpx.MockTransport(_handler)
    extractor = FacebookExtractor(
        ydl_factory=lambda _opts: _CapturingYdl(payload=_fb_video_payload()),
        http_client_factory=lambda: httpx.AsyncClient(transport=transport, follow_redirects=False),
    )

    result = await extractor.analyze("https://fb.watch/abc/")
    assert seen_urls == ["https://www.facebook.com/watch/?v=987654321"]
    assert result.metadata.media_id == "987654321"

    # SSRF redirect from fb.watch -> localhost must be blocked
    def _evil_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})

    bad_extractor = FacebookExtractor(
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(_evil_handler), follow_redirects=False
        )
    )
    with pytest.raises(SecurityViolationError):
        await bad_extractor.analyze("https://fb.watch/abc/")


@pytest.mark.asyncio
async def test_facebook_extracts_public_image_post() -> None:
    class _FakeFbPhotoJob:
        def __init__(self, _url: str) -> None:
            self.exception = None
            self.data_urls = ["https://scontent.xx.fbcdn.net/photo_1.jpg"]
            self.data_meta = [
                {
                    "extension": "jpg",
                    "width": 1080,
                    "height": 1350,
                    "uploader": "Photo Creator",
                    "post_id": "555111",
                }
            ]
            self.data_post = [{"description": "Public photo caption"}]

        def run(self) -> None:
            return None

    extractor = FacebookExtractor(gallery_job_factory=_FakeFbPhotoJob)
    result = await extractor.analyze("https://www.facebook.com/photo/?fbid=555111")
    assert result.metadata.platform == Platform.FACEBOOK
    assert result.metadata.media_type == MediaType.IMAGE
    assert result.image_formats[0].ext == "jpg"
    assert result.image_formats[0].width == 1080


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("msg", "exc_cls"),
    [
        ("ERROR: This video is private. Login required", RestrictedContentError),
        ("ERROR: HTTP Error 429: Too Many Requests", RateLimitError),
        ("ERROR: Content not found (404)", MediaNotFoundError),
    ],
)
async def test_facebook_error_mapping(msg: str, exc_cls: type[Exception]) -> None:
    extractor = FacebookExtractor(
        ydl_factory=lambda _opts: _MockYdl(exc=DownloadError(msg))
    )
    with pytest.raises(exc_cls):
        await extractor.analyze("https://www.facebook.com/watch/?v=123")
