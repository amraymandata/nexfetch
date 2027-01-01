"""Unit tests for TikTokExtractor covering short URLs, videos, audio, slideshows, errors."""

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
from app.extractors.tiktok import TikTokExtractor
from app.models.enums import AudioOutputFormat, MediaType, Platform
from tests.unit.test_phase2_video_audio import StubMediaProcessor


class _MockTikTokYdl:
    def __init__(self, payload: dict[str, Any] | None = None, exc: Exception | None = None) -> None:
        self._payload = payload
        self._exc = exc

    def __enter__(self) -> "_MockTikTokYdl":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
        assert download is False
        if self._exc:
            raise self._exc
        assert self._payload is not None
        return self._payload


def _tiktok_payload() -> dict[str, Any]:
    return {
        "id": "741122334455",
        "title": "TikTok Cooking Clip",
        "description": "Quick recipe #food",
        "uploader": "Chef TikTok",
        "uploader_id": "chef_tt",
        "upload_date": "20261205",
        "duration": 29.0,
        "thumbnail": "https://p16-sign.tiktokcdn.com/thumb.jpg",
        "webpage_url": "https://www.tiktok.com/@chef_tt/video/741122334455",
        "formats": [
            {
                "format_id": "h264_540p",
                "ext": "mp4",
                "width": 576,
                "height": 1024,
                "vcodec": "h264",
                "acodec": "aac",
                "filesize": 3_200_000,
                "tbr": 880.0,
                "format_note": "Direct (no watermark)",
            },
            {
                "format_id": "bytevc1_1080p",
                "ext": "mp4",
                "width": 1080,
                "height": 1920,
                "vcodec": "hevc",
                "acodec": "aac",
                "filesize": 7_800_000,
                "tbr": 2100.0,
                "format_note": "1080p",
            },
            {
                "format_id": "audio_aac",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "aac",
                "abr": 128.0,
                "filesize": 450_000,
            },
        ],
    }


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.tiktok.com/@chef_tt/video/741122334455", True),
        ("https://vm.tiktok.com/ZM8xyz/", True),
        ("https://vt.tiktok.com/ZS8xyz/", True),
        ("https://www.tiktok.com/t/ZT8xyz/", True),
        ("https://www.tiktok.com/@chef_tt/photo/741122334455", True),
        ("https://evil.com/tiktok.com/@u/video/1", False),
        ("https://www.youtube.com/shorts/abc", False),
    ],
)
def test_tiktok_url_recognition(url: str, expected: bool) -> None:
    assert TikTokExtractor().supports_url(url) is expected


@pytest.mark.asyncio
async def test_tiktok_short_url_resolves_safely_and_extracts_formats() -> None:
    seen_urls: list[str] = []

    class _CapturingYdl(_MockTikTokYdl):
        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            seen_urls.append(url)
            return super().extract_info(url, download=download)

    def _handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://vm.tiktok.com/ZM8xyz/":
            return httpx.Response(
                302,
                headers={"location": "https://www.tiktok.com/@chef_tt/video/741122334455"},
            )
        return httpx.Response(200)

    extractor = TikTokExtractor(
        ydl_factory=lambda _opts: _CapturingYdl(payload=_tiktok_payload()),
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(_handler), follow_redirects=False
        ),
        media_processor=StubMediaProcessor(available=True),
    )

    result = await extractor.analyze("https://vm.tiktok.com/ZM8xyz/")
    assert seen_urls == ["https://www.tiktok.com/@chef_tt/video/741122334455"]
    assert result.metadata.platform == Platform.TIKTOK
    assert result.metadata.author == "Chef TikTok"
    assert result.metadata.author_username == "chef_tt"
    assert [r.height for r in result.available_resolutions] == [1920, 1024]
    assert AudioOutputFormat.MP3 in [o.format for o in result.audio_conversion_options]

    # SSRF redirect target on shortened TikTok link must be rejected
    evil_ext = TikTokExtractor(
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(302, headers={"location": "http://10.0.0.1/internal"})
            ),
            follow_redirects=False,
        )
    )
    with pytest.raises(SecurityViolationError):
        await evil_ext.analyze("https://vt.tiktok.com/ZS8evil/")


@pytest.mark.asyncio
async def test_tiktok_extracts_photo_slideshow_and_handles_errors() -> None:
    class _FakeTikTokPhotoJob:
        def __init__(self, _url: str) -> None:
            self.exception = None
            self.data_urls = [
                "https://p16.tiktokcdn.com/slide1.webp",
                "https://p16.tiktokcdn.com/slide2.webp",
            ]
            self.data_meta = [
                {"extension": "webp", "width": 1080, "height": 1920, "username": "photo_tt"},
                {"extension": "webp", "width": 1080, "height": 1920},
            ]

        def run(self) -> None:
            return None

    photo_ext = TikTokExtractor(gallery_job_factory=_FakeTikTokPhotoJob)
    photo_res = await photo_ext.analyze("https://www.tiktok.com/@photo_tt/photo/999")
    assert photo_res.metadata.platform == Platform.TIKTOK
    assert photo_res.metadata.media_type == MediaType.COLLECTION
    assert len(photo_res.image_formats) == 2

    for err_msg, exc_cls in (
        ("ERROR: This video is private or age-restricted", RestrictedContentError),
        ("ERROR: Not available in your country (geo-blocked)", RestrictedContentError),
        ("ERROR: HTTP Error 429: Rate limit exceeded", RateLimitError),
        ("ERROR: Video has been removed (404)", MediaNotFoundError),
    ):
        err_ext = TikTokExtractor(
            ydl_factory=lambda _opts, m=err_msg: _MockTikTokYdl(exc=DownloadError(m))
        )
        with pytest.raises(exc_cls):
            await err_ext.analyze("https://www.tiktok.com/@user/video/123")
