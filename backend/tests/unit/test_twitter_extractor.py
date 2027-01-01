"""Unit tests for TwitterExtractor (X) covering videos, GIFs, images, t.co, and errors."""

from typing import Any

import httpx
import pytest
from yt_dlp.utils import DownloadError

from app.core.exceptions import (
    MediaNotFoundError,
    RateLimitError,
    RestrictedContentError,
    UnsupportedPlatformError,
)
from app.extractors.twitter import TwitterExtractor
from app.models.enums import AudioOutputFormat, MediaType, Platform
from tests.unit.test_phase2_video_audio import StubMediaProcessor


class _MockXYdl:
    def __init__(self, payload: dict[str, Any] | None = None, exc: Exception | None = None) -> None:
        self._payload = payload
        self._exc = exc

    def __enter__(self) -> "_MockXYdl":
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
        ("https://x.com/socialdx/status/188000111", True),
        ("https://twitter.com/socialdx/status/188000111", True),
        ("https://mobile.twitter.com/socialdx/status/188000111", True),
        ("https://t.co/abc123XYZ", True),
        ("https://evil.com/x.com/socialdx/status/1", False),
        ("https://www.instagram.com/p/abc/", False),
    ],
)
def test_twitter_url_recognition(url: str, expected: bool) -> None:
    assert TwitterExtractor().supports_url(url) is expected


@pytest.mark.asyncio
async def test_twitter_extracts_video_and_audio_options() -> None:
    video_payload = {
        "id": "188000111",
        "title": "X Video Post",
        "description": "Demo video tweet",
        "uploader": "Social DX",
        "uploader_id": "socialdx",
        "upload_date": "20261210",
        "duration": 35.0,
        "thumbnail": "https://pbs.twimg.com/ext_tw_video_thumb/thumb.jpg",
        "webpage_url": "https://x.com/socialdx/status/188000111",
        "formats": [
            {
                "format_id": "http-832",
                "ext": "mp4",
                "width": 1280,
                "height": 720,
                "vcodec": "avc1.64001F",
                "acodec": "mp4a.40.2",
                "tbr": 832.0,
                "filesize": 3_600_000,
            },
            {
                "format_id": "http-2176",
                "ext": "mp4",
                "width": 1920,
                "height": 1080,
                "vcodec": "avc1.640028",
                "acodec": "mp4a.40.2",
                "tbr": 2176.0,
                "filesize": 9_500_000,
            },
        ],
    }

    extractor = TwitterExtractor(
        ydl_factory=lambda _opts: _MockXYdl(payload=video_payload),
        media_processor=StubMediaProcessor(available=True),
    )
    result = await extractor.analyze("https://x.com/socialdx/status/188000111")

    assert result.metadata.platform == Platform.X
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.metadata.is_animated_gif is False
    assert [r.height for r in result.available_resolutions] == [1080, 720]
    assert AudioOutputFormat.MP3 in [o.format for o in result.audio_conversion_options]


@pytest.mark.asyncio
async def test_twitter_detects_animated_gif_and_resolves_tco() -> None:
    gif_payload = {
        "id": "188000222",
        "title": "X GIF Post",
        "uploader": "Gif User",
        "duration": 4.0,
        "webpage_url": "https://x.com/gifuser/status/188000222",
        "formats": [
            {
                "format_id": "http-0",
                "ext": "mp4",
                "url": "https://video.twimg.com/tweet_video/abc123.mp4",
                "width": 480,
                "height": 270,
                "vcodec": "avc1",
                "acodec": "none",
            }
        ],
    }

    def _handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://t.co/giflink":
            return httpx.Response(
                302, headers={"location": "https://x.com/gifuser/status/188000222"}
            )
        if str(request.url) == "https://t.co/external":
            return httpx.Response(302, headers={"location": "https://example.com/article"})
        return httpx.Response(200)

    http_factory = lambda: httpx.AsyncClient(  # noqa: E731
        transport=httpx.MockTransport(_handler), follow_redirects=False
    )

    extractor = TwitterExtractor(
        ydl_factory=lambda _opts: _MockXYdl(payload=gif_payload),
        http_client_factory=http_factory,
    )
    res = await extractor.analyze("https://t.co/giflink")
    assert res.metadata.is_animated_gif is True
    assert res.metadata.media_type == MediaType.VIDEO

    with pytest.raises(UnsupportedPlatformError):
        await extractor.analyze("https://t.co/external")


@pytest.mark.asyncio
async def test_twitter_extracts_ordered_multi_image_tweet_with_fallback() -> None:
    class _FakeTwitterImageJob:
        def __init__(self, _url: str) -> None:
            self.exception = None
            self.data_urls = [
                "https://pbs.twimg.com/media/img1.jpg",
                "https://pbs.twimg.com/media/img2.png",
                "https://pbs.twimg.com/media/img3.jpg",
            ]
            self.data_meta = [
                {"extension": "jpg", "width": 1200, "height": 800, "username": "x_artist"},
                {"extension": "png", "width": 1000, "height": 1000},
                {"extension": "jpg", "width": 800, "height": 600},
            ]
            self.data_post = [{"content": "Three artwork images"}]

        def run(self) -> None:
            return None

    # Simulates yt-dlp finding no video and seamlessly falling back to gallery-dl
    extractor = TwitterExtractor(
        ydl_factory=lambda _opts: _MockXYdl(exc=DownloadError("ERROR: No video could be found")),
        gallery_job_factory=_FakeTwitterImageJob,
    )
    result = await extractor.analyze("https://x.com/x_artist/status/188000333")
    assert result.metadata.platform == Platform.X
    assert result.metadata.media_type == MediaType.COLLECTION
    assert len(result.image_formats) == 3
    assert [img.index for img in result.image_formats] == [0, 1, 2]
    assert [img.ext for img in result.image_formats] == ["jpg", "png", "jpg"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("msg", "exc_cls"),
    [
        ("ERROR: This tweet is protected. Sign in required", RestrictedContentError),
        ("ERROR: HTTP Error 429: Rate limit exceeded", RateLimitError),
        ("ERROR: Status not found (404)", MediaNotFoundError),
    ],
)
async def test_twitter_error_mapping(msg: str, exc_cls: type[Exception]) -> None:
    extractor = TwitterExtractor(ydl_factory=lambda _opts: _MockXYdl(exc=DownloadError(msg)))
    with pytest.raises(exc_cls):
        await extractor.analyze("https://x.com/user/status/999")
