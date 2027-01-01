"""Unit tests for YouTubeExtractor format parsing and error classification."""

import time
from typing import Any

import pytest
from yt_dlp.utils import DownloadError

from app.core.exceptions import (
    DRMProtectedError,
    ExtractionError,
    ExtractionTimeoutError,
    MediaNotFoundError,
    RestrictedContentError,
)
from app.extractors.youtube import YouTubeExtractor
from app.models.enums import MediaType, Platform, StreamType
from tests.conftest import build_sample_yt_info


class _MockYoutubeDL:
    def __init__(
        self,
        payload: dict[str, Any] | None = None,
        exc: Exception | None = None,
        delay: float = 0.0,
    ) -> None:
        self._payload = payload
        self._exc = exc
        self._delay = delay

    def __enter__(self) -> "_MockYoutubeDL":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
        assert download is False
        if self._delay:
            time.sleep(self._delay)
        if self._exc is not None:
            raise self._exc
        assert self._payload is not None
        return self._payload


@pytest.mark.asyncio
async def test_youtube_extractor_parses_dynamic_resolutions_and_formats() -> None:
    payload = build_sample_yt_info()
    extractor = YouTubeExtractor(ydl_factory=lambda _opts: _MockYoutubeDL(payload=payload))

    result = await extractor.analyze("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    assert result.metadata.media_id == "dQw4w9WgXcQ"
    assert result.metadata.title == "Sample Test Video"
    assert result.metadata.duration_seconds == 212.0
    assert result.metadata.author == "Social DX Test Channel"
    assert result.metadata.platform == Platform.YOUTUBE
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.metadata.filesize_estimate == 38_000_000

    # Storyboard mhtml must be excluded
    all_ids = [f.format_id for f in result.video_formats] + [
        f.format_id for f in result.audio_formats
    ]
    assert "sb0" not in all_ids

    # Resolutions dynamically derived from actual payload only (no fabricated 1440p or 480p)
    assert [r.height for r in result.available_resolutions] == [2160, 1080, 720, 360]
    assert [r.label for r in result.available_resolutions] == [
        "2160p (4K)",
        "1080p (Full HD)",
        "720p (HD)",
        "360p",
    ]
    res_map = {r.height: r for r in result.available_resolutions}
    assert res_map[720].has_progressive is True
    assert res_map[720].requires_merge is False
    assert res_map[1080].has_progressive is False
    assert res_map[1080].requires_merge is True

    # Containers dynamically derived
    assert result.available_containers == ["mp4", "webm"]

    # Stream classification
    video_by_id = {f.format_id: f for f in result.video_formats}
    assert video_by_id["22"].stream_type == StreamType.PROGRESSIVE
    assert video_by_id["22"].has_audio is True
    assert video_by_id["137"].stream_type == StreamType.VIDEO_ONLY
    assert video_by_id["137"].requires_merge is True

    # Audio formats ordered highest abr first
    assert [a.format_id for a in result.audio_formats] == ["251", "140"]
    assert result.warnings  # Warns about video-only formats needing Phase 2 FFmpeg merge


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error_msg", "expected_exc"),
    [
        ("ERROR: Private video. Sign in if you've been granted access", RestrictedContentError),
        ("ERROR: Sign in to confirm your age", RestrictedContentError),
        ("ERROR: This video is DRM protected (Widevine)", DRMProtectedError),
        ("ERROR: Video unavailable", MediaNotFoundError),
        ("ERROR: Network connection reset", ExtractionError),
    ],
)
async def test_youtube_extractor_maps_errors_safely(
    error_msg: str, expected_exc: type[Exception]
) -> None:
    extractor = YouTubeExtractor(
        ydl_factory=lambda _opts: _MockYoutubeDL(exc=DownloadError(error_msg))
    )

    with pytest.raises(expected_exc):
        await extractor.analyze("https://www.youtube.com/watch?v=dQw4w9WgXcQ")


@pytest.mark.asyncio
async def test_youtube_extractor_rejects_playlist_payload() -> None:
    playlist_payload = {"_type": "playlist", "id": "PL123", "entries": []}
    extractor = YouTubeExtractor(ydl_factory=lambda _opts: _MockYoutubeDL(payload=playlist_payload))

    with pytest.raises(ExtractionError, match="Playlist URLs are not supported"):
        await extractor.analyze("https://www.youtube.com/playlist?list=PL123")


@pytest.mark.asyncio
async def test_youtube_extractor_enforces_timeout() -> None:
    extractor = YouTubeExtractor(
        timeout_seconds=0.05,
        ydl_factory=lambda _opts: _MockYoutubeDL(payload=build_sample_yt_info(), delay=2.5),
    )
    # Adjust asyncio wait_for budget cleanly by testing with short timeout
    extractor._timeout_seconds = -1.95  # wait_for timeout becomes 0.05s

    with pytest.raises(ExtractionTimeoutError):
        await extractor.analyze("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
