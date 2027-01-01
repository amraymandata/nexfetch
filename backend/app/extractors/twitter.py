"""X (Twitter) media extractor supporting videos, GIFs, single/multi-image posts, and audio."""

import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.exceptions import (
    ExtractionError,
    MediaNotFoundError,
    RateLimitError,
    RestrictedContentError,
    UnsupportedPlatformError,
)
from app.core.http_safety import safe_resolve_redirects
from app.core.logging import redact_url_for_logs
from app.extractors.base import BaseExtractor, ExtractorCapabilities
from app.extractors.gallery_common import normalize_gallery_data, run_gallery_dl_job
from app.extractors.registry import host_matches_domain
from app.extractors.ytdlp_common import extract_ytdlp_info, normalize_ytdlp_analysis
from app.models.analysis import AnalysisResult
from app.models.enums import MediaType, Platform, PlatformSupportStatus
from app.processors.base import BaseMediaProcessor

logger = logging.getLogger(__name__)

_X_DOMAINS = ("x.com", "twitter.com", "t.co")


def _detect_twitter_gif(info: dict[str, Any]) -> bool:
    for fmt in info.get("formats") or []:
        if not isinstance(fmt, dict):
            continue
        fmt_url = str(fmt.get("url") or "").lower()
        fmt_id = str(fmt.get("format_id") or "").lower()
        if "tweet_video/" in fmt_url or "gif" in fmt_id:
            return True
    return False


class TwitterExtractor(BaseExtractor):
    """Extracts public X (Twitter) videos, animated GIFs, single/multi-image posts, and audio."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        gallery_job_factory: Callable[[str], Any] | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        media_processor: BaseMediaProcessor | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._ydl_factory = ydl_factory
        self._gallery_job_factory = gallery_job_factory
        self._http_client_factory = http_client_factory
        self._media_processor = media_processor

    @property
    def capabilities(self) -> ExtractorCapabilities:
        return ExtractorCapabilities(
            platform=Platform.X,
            display_name="X (Twitter)",
            supported_media_types=(
                MediaType.VIDEO,
                MediaType.AUDIO,
                MediaType.IMAGE,
                MediaType.COLLECTION,
            ),
            status=PlatformSupportStatus.ACTIVE,
            limitations=(
                "Only publicly accessible X (Twitter) posts, videos, GIFs, and images "
                "are supported.",
                "Protected accounts, NSFW/age-gated posts requiring login, and deleted posts "
                "are not supported.",
            ),
            notes=(
                "Uses yt-dlp for video/GIF streams (with FFmpeg audio conversion) and gallery-dl "
                "for single and multi-image tweet collections."
            ),
        )

    def supports_url(self, url: str) -> bool:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        return bool(hostname) and any(
            host_matches_domain(hostname, domain) for domain in _X_DOMAINS
        )

    async def analyze(self, url: str) -> AnalysisResult:
        """Analyze a public X/Twitter URL and normalize video, GIF, audio, or image media."""
        logger.info("Analyzing X (Twitter) URL: %s", redact_url_for_logs(url))

        target_url = url
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        if host_matches_domain(host, "t.co"):
            resolved = await safe_resolve_redirects(
                url,
                timeout_seconds=min(self._timeout_seconds, 15.0),
                http_client_factory=self._http_client_factory,
            )
            resolved_host = (urlsplit(resolved).hostname or "").lower().rstrip(".")
            if not any(
                host_matches_domain(resolved_host, d) for d in ("x.com", "twitter.com")
            ):
                raise UnsupportedPlatformError(
                    "Shortened t.co URL did not resolve to an X (Twitter) post."
                )
            target_url = resolved

        if self._gallery_job_factory is not None and self._ydl_factory is None:
            gallery_data = await run_gallery_dl_job(
                target_url,
                platform_name="X (Twitter)",
                timeout_seconds=self._timeout_seconds,
                gallery_job_factory=self._gallery_job_factory,
            )
            return normalize_gallery_data(
                gallery_data,
                platform=Platform.X,
                platform_name="X (Twitter)",
                fallback_url=target_url,
                default_title="X Post",
            )

        try:
            raw_info = await extract_ytdlp_info(
                target_url,
                platform_name="X (Twitter)",
                timeout_seconds=self._timeout_seconds,
                ydl_factory=self._ydl_factory,
                allow_playlist=True,
            )
            is_gif = _detect_twitter_gif(raw_info)
            return normalize_ytdlp_analysis(
                raw_info,
                platform=Platform.X,
                platform_name="X (Twitter)",
                fallback_url=target_url,
                media_processor=self._media_processor,
                allow_playlist_entries=True,
                default_title="X Media",
                is_animated_gif=is_gif,
            )
        except (RestrictedContentError, RateLimitError):
            raise
        except (MediaNotFoundError, ExtractionError):
            if self._ydl_factory is not None and self._gallery_job_factory is None:
                raise
            gallery_data = await run_gallery_dl_job(
                target_url,
                platform_name="X (Twitter)",
                timeout_seconds=self._timeout_seconds,
                gallery_job_factory=self._gallery_job_factory,
            )
            return normalize_gallery_data(
                gallery_data,
                platform=Platform.X,
                platform_name="X (Twitter)",
                fallback_url=target_url,
                default_title="X Post",
            )
