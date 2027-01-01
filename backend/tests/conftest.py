"""Shared fixtures and mocked extractor/downloader helpers for Social DX tests."""

from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.extractors.base import BaseExtractor, ExtractorCapabilities
from app.extractors.youtube import YouTubeExtractor
from app.models.analysis import AnalysisResult
from app.models.enums import MediaType, Platform


def build_sample_yt_info(
    *,
    video_id: str = "dQw4w9WgXcQ",
    title: str = "Sample Test Video",
    is_live: bool = False,
) -> dict[str, Any]:
    """Return a realistic mocked yt-dlp metadata payload for a YouTube video."""
    return {
        "id": video_id,
        "title": title,
        "thumbnail": f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
        "duration": 212.0,
        "uploader": "Social DX Test Channel",
        "channel": "Social DX Test Channel",
        "webpage_url": f"https://www.youtube.com/watch?v={video_id}",
        "is_live": is_live,
        "formats": [
            {
                "format_id": "sb0",
                "ext": "mhtml",
                "protocol": "mhtml",
                "vcodec": "none",
                "acodec": "none",
                "format_note": "storyboard",
            },
            {
                "format_id": "18",
                "ext": "mp4",
                "width": 640,
                "height": 360,
                "fps": 30.0,
                "vcodec": "avc1.42001E",
                "acodec": "mp4a.40.2",
                "filesize": 12_500_000,
                "tbr": 470.5,
                "format_note": "360p",
            },
            {
                "format_id": "22",
                "ext": "mp4",
                "width": 1280,
                "height": 720,
                "fps": 30.0,
                "vcodec": "avc1.64001F",
                "acodec": "mp4a.40.2",
                "filesize": 38_000_000,
                "tbr": 1430.0,
                "format_note": "720p",
            },
            {
                "format_id": "137",
                "ext": "mp4",
                "width": 1920,
                "height": 1080,
                "fps": 60.0,
                "vcodec": "avc1.640028",
                "acodec": "none",
                "filesize": 64_000_000,
                "tbr": 2400.0,
                "format_note": "1080p60",
            },
            {
                "format_id": "313",
                "ext": "webm",
                "width": 3840,
                "height": 2160,
                "fps": 60.0,
                "vcodec": "vp9",
                "acodec": "none",
                "filesize_approx": 210_000_000,
                "tbr": 7900.0,
                "format_note": "2160p60",
            },
            {
                "format_id": "140",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "abr": 128.0,
                "asr": 44100,
                "filesize": 3_400_000,
                "format_note": "medium",
            },
            {
                "format_id": "251",
                "ext": "webm",
                "vcodec": "none",
                "acodec": "opus",
                "abr": 160.0,
                "asr": 48000,
                "filesize": 4_200_000,
                "format_note": "medium",
            },
        ],
    }


class StubYouTubeExtractor(BaseExtractor):
    """Deterministic stub extractor reusing YouTube URL matching without network I/O."""

    def __init__(self, analysis: AnalysisResult | Exception) -> None:
        self._analysis = analysis
        self._matcher = YouTubeExtractor()

    @property
    def capabilities(self) -> ExtractorCapabilities:
        return ExtractorCapabilities(
            platform=Platform.YOUTUBE,
            display_name="YouTube",
            supported_media_types=(MediaType.VIDEO, MediaType.AUDIO),
        )

    def supports_url(self, url: str) -> bool:
        return self._matcher.supports_url(url)

    async def analyze(self, url: str) -> AnalysisResult:
        if isinstance(self._analysis, Exception):
            raise self._analysis
        return self._analysis


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        environment="test",
        download_dir=tmp_path / "downloads",
        max_concurrent_downloads=2,
        log_level="WARNING",
    )
