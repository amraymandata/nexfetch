"""Snapchat media extractor with conservative partial support for public Spotlight/links."""

import logging
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import gallery_dl.extractor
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

_SNAPCHAT_DOMAINS = ("snapchat.com",)
_SPOTLIGHT_RE = re.compile(r"^/spotlight/\w+/?$", re.IGNORECASE)
_UNSUPPORTED_PATHS = ("/login", "/accounts", "/unlock", "/qr", "/scan")


class SnapchatExtractor(BaseExtractor):
    """Conservative Snapchat extractor supporting public Spotlight and public web links."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        gallery_finder: Callable[[str], Any] | None = None,
        gallery_job_factory: Callable[[str], Any] | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        media_processor: BaseMediaProcessor | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._ydl_factory = ydl_factory
        self._gallery_finder = gallery_finder or gallery_dl.extractor.find
        self._gallery_job_factory = gallery_job_factory
        self._http_client_factory = http_client_factory
        self._media_processor = media_processor

    @property
    def capabilities(self) -> ExtractorCapabilities:
        return ExtractorCapabilities(
            platform=Platform.SNAPCHAT,
            display_name="Snapchat",
            supported_media_types=(MediaType.VIDEO, MediaType.IMAGE, MediaType.COLLECTION),
            status=PlatformSupportStatus.PARTIAL,
            limitations=(
                "Partial support: only public Snapchat Spotlight videos and publicly accessible "
                "web story/profile media supported by yt-dlp or gallery-dl are available.",
                "Private stories, friend-only Snaps, and authenticated links are not supported.",
            ),
            notes=(
                "Conservatively uses yt-dlp (Spotlight) and gallery-dl (public stories/spotlights) "
                "without bypassing authentication."
            ),
        )

    def supports_url(self, url: str) -> bool:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        return bool(hostname) and any(
            host_matches_domain(hostname, domain) for domain in _SNAPCHAT_DOMAINS
        )

    async def analyze(self, url: str) -> AnalysisResult:
        """Analyze a public Snapchat URL conservatively."""
        logger.info("Analyzing Snapchat URL: %s", redact_url_for_logs(url))

        target_url = url
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        if host_matches_domain(host, "t.snapchat.com"):
            resolved = await safe_resolve_redirects(
                url,
                timeout_seconds=min(self._timeout_seconds, 15.0),
                http_client_factory=self._http_client_factory,
            )
            if self.supports_url(resolved):
                target_url = resolved

        path = urlsplit(target_url).path.lower()
        if any(path.startswith(prefix) for prefix in _UNSUPPORTED_PATHS):
            raise UnsupportedPlatformError(
                "This Snapchat URL does not point to downloadable public media."
            )

        if _SPOTLIGHT_RE.match(path):
            try:
                raw_info = await extract_ytdlp_info(
                    target_url,
                    platform_name="Snapchat",
                    timeout_seconds=self._timeout_seconds,
                    ydl_factory=self._ydl_factory,
                    allow_playlist=False,
                )
                return normalize_ytdlp_analysis(
                    raw_info,
                    platform=Platform.SNAPCHAT,
                    platform_name="Snapchat",
                    fallback_url=target_url,
                    media_processor=self._media_processor,
                    allow_playlist_entries=False,
                    default_title="Snapchat Spotlight",
                )
            except (RestrictedContentError, MediaNotFoundError, RateLimitError):
                raise
            except ExtractionError:
                if self._gallery_job_factory is None:
                    raise

        # Check gallery-dl support for public @user/spotlight, public stories, or fallback
        matched_extractor = None
        if self._gallery_job_factory is None:
            try:
                matched_extractor = self._gallery_finder(target_url)
            except Exception:
                matched_extractor = None
            if matched_extractor is None:
                raise ExtractionError(
                    "This Snapchat URL is not reliably supported for public extraction."
                )
            if "LimitedSupport" in type(matched_extractor).__name__:
                raise ExtractionError(
                    "Snapchat public extraction support is not available for this URL format."
                )

        gallery_data = await run_gallery_dl_job(
            target_url,
            platform_name="Snapchat",
            timeout_seconds=self._timeout_seconds,
            gallery_job_factory=self._gallery_job_factory,
        )
        return normalize_gallery_data(
            gallery_data,
            platform=Platform.SNAPCHAT,
            platform_name="Snapchat",
            fallback_url=target_url,
            default_title="Snapchat Public Media",
        )
