"""TikTok media extractor supporting public videos, short links, and photo posts."""

import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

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

_TIKTOK_DOMAINS = ("tiktok.com",)
_SHORT_TIKTOK_HOSTS = ("vm.tiktok.com", "vt.tiktok.com")


class TikTokExtractor(BaseExtractor):
    """Extracts public TikTok videos, shortened URLs, audio streams, and photo posts."""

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
            platform=Platform.TIKTOK,
            display_name="TikTok",
            supported_media_types=(
                MediaType.VIDEO,
                MediaType.AUDIO,
                MediaType.IMAGE,
                MediaType.COLLECTION,
            ),
            status=PlatformSupportStatus.ACTIVE,
            limitations=(
                "Only publicly accessible TikTok videos and photo posts are supported.",
                "Private accounts, region-locked videos, and TikTok Live streams requiring "
                "login are not supported.",
            ),
            notes=(
                "Safely resolves vm.tiktok.com / vt.tiktok.com / /t/ redirects and extracts "
                "video/audio formats via yt-dlp or photo slideshows via gallery-dl."
            ),
        )

    def supports_url(self, url: str) -> bool:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        return bool(hostname) and any(
            host_matches_domain(hostname, domain) for domain in _TIKTOK_DOMAINS
        )

    @staticmethod
    def _needs_redirect_resolution(url: str) -> bool:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        return host in _SHORT_TIKTOK_HOSTS or parts.path.lower().startswith("/t/")

    @staticmethod
    def _is_photo_post(url: str) -> bool:
        return "/photo/" in urlsplit(url).path.lower()

    async def analyze(self, url: str) -> AnalysisResult:
        """Analyze a TikTok URL, resolving shortened links safely before extraction."""
        logger.info("Analyzing TikTok URL: %s", redact_url_for_logs(url))

        target_url = url
        if self._needs_redirect_resolution(url):
            resolved = await safe_resolve_redirects(
                url,
                timeout_seconds=min(self._timeout_seconds, 15.0),
                http_client_factory=self._http_client_factory,
            )
            if self.supports_url(resolved):
                target_url = resolved

        if self._is_photo_post(target_url):
            gallery_data = await run_gallery_dl_job(
                target_url,
                platform_name="TikTok",
                timeout_seconds=self._timeout_seconds,
                gallery_job_factory=self._gallery_job_factory,
            )
            return normalize_gallery_data(
                gallery_data,
                platform=Platform.TIKTOK,
                platform_name="TikTok",
                fallback_url=target_url,
                default_title="TikTok Photo Post",
            )

        raw_info = await extract_ytdlp_info(
            target_url,
            platform_name="TikTok",
            timeout_seconds=self._timeout_seconds,
            ydl_factory=self._ydl_factory,
            allow_playlist=False,
        )
        return normalize_ytdlp_analysis(
            raw_info,
            platform=Platform.TIKTOK,
            platform_name="TikTok",
            fallback_url=target_url,
            media_processor=self._media_processor,
            allow_playlist_entries=False,
            default_title="TikTok Video",
        )
