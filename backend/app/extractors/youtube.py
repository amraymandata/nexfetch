"""YouTube media extractor powered by yt-dlp."""

import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from app.core.logging import redact_url_for_logs
from app.extractors.base import BaseExtractor, ExtractorCapabilities
from app.extractors.registry import host_matches_domain
from app.extractors.ytdlp_common import (
    classify_yt_dlp_error,
    extract_ytdlp_info,
    format_resolution_label,
    normalize_ytdlp_analysis,
)
from app.models.analysis import AnalysisResult
from app.models.enums import MediaType, Platform, PlatformSupportStatus
from app.processors.base import BaseMediaProcessor

logger = logging.getLogger(__name__)

_YOUTUBE_DOMAINS = ("youtube.com", "youtu.be", "youtube-nocookie.com")


def _classify_yt_dlp_error(message: str) -> Exception:
    """Backward-compatible wrapper preserving YouTube error classification."""
    return classify_yt_dlp_error(message, platform_name="YouTube")


class YouTubeExtractor(BaseExtractor):
    """Extracts public metadata and actual available streams from YouTube URLs."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        media_processor: BaseMediaProcessor | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._ydl_factory = ydl_factory
        self._media_processor = media_processor

    @property
    def capabilities(self) -> ExtractorCapabilities:
        processor_ok = bool(
            self._media_processor and self._media_processor.get_capabilities().ffmpeg_available
        )
        notes = (
            "Supports progressive video, adaptive FFmpeg stream merging (MP4/WebM/MKV), "
            "and audio transcoding (MP3/M4A/WAV/FLAC/OPUS)."
            if processor_ok
            else "Supports direct progressive and single-stream downloads; FFmpeg is not "
            "detected on host so adaptive merging and audio transcoding are disabled."
        )
        return ExtractorCapabilities(
            platform=Platform.YOUTUBE,
            display_name="YouTube",
            supported_media_types=(MediaType.VIDEO, MediaType.AUDIO),
            status=PlatformSupportStatus.ACTIVE,
            limitations=(
                "Playlists are not supported in single-video analysis.",
                "Private, age-gated, and DRM-protected videos are not supported.",
            ),
            notes=notes,
        )

    def supports_url(self, url: str) -> bool:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        return bool(hostname) and any(
            host_matches_domain(hostname, domain) for domain in _YOUTUBE_DOMAINS
        )

    async def analyze(self, url: str) -> AnalysisResult:
        """Analyze a YouTube URL and return normalized metadata and available streams."""
        logger.info("Analyzing YouTube URL: %s", redact_url_for_logs(url))
        raw_info = await extract_ytdlp_info(
            url,
            platform_name="YouTube",
            timeout_seconds=self._timeout_seconds,
            ydl_factory=self._ydl_factory,
            allow_playlist=False,
        )
        return self._build_analysis_result(raw_info, fallback_url=url)

    def _build_analysis_result(
        self, info: dict[str, Any], *, fallback_url: str
    ) -> AnalysisResult:
        return normalize_ytdlp_analysis(
            info,
            platform=Platform.YOUTUBE,
            platform_name="YouTube",
            fallback_url=fallback_url,
            media_processor=self._media_processor,
            allow_playlist_entries=False,
            default_title="Untitled YouTube Media",
        )


__all__ = ["YouTubeExtractor", "format_resolution_label", "_classify_yt_dlp_error"]
