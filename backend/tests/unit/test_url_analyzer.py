"""Unit tests for platform detection and URLAnalyzerService."""

import pytest

from app.core.exceptions import (
    InvalidURLError,
    PlatformNotImplementedError,
    UnsupportedPlatformError,
)
from app.extractors.registry import ExtractorRegistry
from app.extractors.youtube import YouTubeExtractor
from app.models.enums import Platform
from app.services.url_analyzer import URLAnalyzerService
from tests.conftest import StubYouTubeExtractor, build_sample_yt_info


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", Platform.YOUTUBE),
        ("https://youtu.be/dQw4w9WgXcQ", Platform.YOUTUBE),
        ("https://m.youtube.com/shorts/abc123", Platform.YOUTUBE),
        ("https://music.youtube.com/watch?v=abc123", Platform.YOUTUBE),
        ("https://www.youtube-nocookie.com/embed/abc123", Platform.YOUTUBE),
        ("https://www.instagram.com/reel/abc/", Platform.INSTAGRAM),
        ("https://www.tiktok.com/@user/video/123", Platform.TIKTOK),
        ("https://www.facebook.com/watch/?v=123", Platform.FACEBOOK),
        ("https://fb.watch/xyz/", Platform.FACEBOOK),
        ("https://www.snapchat.com/spotlight/123", Platform.SNAPCHAT),
        ("https://x.com/user/status/123", Platform.X),
        ("https://twitter.com/user/status/123", Platform.X),
        ("https://evil.com/youtube.com/watch?v=123", None),
        ("https://notyoutube.com/watch?v=123", None),
    ],
)
def test_platform_detection(url: str, expected: Platform | None) -> None:
    assert ExtractorRegistry.detect_platform(url) == expected


@pytest.mark.asyncio
async def test_url_analyzer_routes_supported_youtube_url() -> None:
    extractor = YouTubeExtractor()
    analysis = extractor._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    registry = ExtractorRegistry([StubYouTubeExtractor(analysis)])
    service = URLAnalyzerService(registry)

    result = await service.analyze("https://youtu.be/dQw4w9WgXcQ")
    assert result.metadata.platform == Platform.YOUTUBE
    assert result.metadata.title == "Sample Test Video"


@pytest.mark.asyncio
async def test_url_analyzer_rejects_unimplemented_known_platform_with_501_error() -> None:
    registry = ExtractorRegistry([YouTubeExtractor()])
    service = URLAnalyzerService(registry)

    with pytest.raises(PlatformNotImplementedError) as exc_info:
        await service.analyze("https://www.instagram.com/reel/C9xyz/")
    assert exc_info.value.status_code == 501
    assert exc_info.value.details["platform"] == "instagram"


@pytest.mark.asyncio
async def test_url_analyzer_rejects_unknown_and_spoofed_domains() -> None:
    registry = ExtractorRegistry([YouTubeExtractor()])
    service = URLAnalyzerService(registry)

    with pytest.raises(UnsupportedPlatformError):
        await service.analyze("https://evil.com/youtube.com/watch?v=123")

    with pytest.raises(InvalidURLError):
        await service.analyze("ftp://youtube.com/watch?v=123")


def test_registry_reports_truthful_capabilities() -> None:
    registry = ExtractorRegistry([YouTubeExtractor()])
    caps = {c.platform: c for c in registry.list_capabilities()}

    assert caps[Platform.YOUTUBE].supported is True
    assert caps[Platform.YOUTUBE].implemented is True

    for other in (
        Platform.FACEBOOK,
        Platform.INSTAGRAM,
        Platform.TIKTOK,
        Platform.SNAPCHAT,
        Platform.X,
    ):
        assert caps[other].supported is False
        assert caps[other].implemented is False
