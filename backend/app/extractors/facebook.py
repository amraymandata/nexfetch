"""Facebook media extractor supporting public videos, Reels, watch links, and image posts."""

import logging
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.exceptions import ExtractionError, MediaNotFoundError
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

_FACEBOOK_DOMAINS = ("facebook.com", "fb.watch", "fb.com")
_SHORT_OR_SHARE_PATHS = ("/share/v/", "/share/r/", "/share/p/", "/share/")
_IMAGE_PATH_TOKENS = ("/photo", "/photo.php", "/photos/")


class FacebookExtractor(BaseExtractor):
    """Extracts publicly accessible Facebook videos, Reels, and supported image posts."""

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
            platform=Platform.FACEBOOK,
            display_name="Facebook",
            supported_media_types=(
                MediaType.VIDEO,
                MediaType.AUDIO,
                MediaType.IMAGE,
                MediaType.COLLECTION,
            ),
            status=PlatformSupportStatus.ACTIVE,
            limitations=(
                "Only publicly accessible videos, Reels, and public image posts are supported.",
                "Private posts, groups, or login-gated content return 403 RESTRICTED_CONTENT.",
            ),
            notes="Uses yt-dlp for videos/Reels and gallery-dl for public image posts.",
        )

    def supports_url(self, url: str) -> bool:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        return bool(hostname) and any(
            host_matches_domain(hostname, domain) for domain in _FACEBOOK_DOMAINS
        )

    @staticmethod
    def _needs_redirect_resolution(url: str) -> bool:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        path = parts.path.lower()
        return host in ("fb.watch", "fb.com") or host.endswith(".fb.watch") or any(
            path.startswith(prefix) for prefix in _SHORT_OR_SHARE_PATHS
        )

    @staticmethod
    def _is_image_post_url(url: str) -> bool:
        path = urlsplit(url).path.lower()
        return any(token in path for token in _IMAGE_PATH_TOKENS)

    async def analyze(self, url: str) -> AnalysisResult:
        """Analyze a public Facebook URL and normalize metadata and media formats."""
        logger.info("Analyzing Facebook URL: %s", redact_url_for_logs(url))

        target_url = url
        if self._needs_redirect_resolution(url):
            resolved = await safe_resolve_redirects(
                url,
                timeout_seconds=min(self._timeout_seconds, 15.0),
                http_client_factory=self._http_client_factory,
            )
            if self.supports_url(resolved):
                target_url = resolved

        if self._is_image_post_url(target_url):
            gallery_data = await run_gallery_dl_job(
                target_url,
                platform_name="Facebook",
                timeout_seconds=self._timeout_seconds,
                gallery_job_factory=self._gallery_job_factory,
            )
            return normalize_gallery_data(
                gallery_data,
                platform=Platform.FACEBOOK,
                platform_name="Facebook",
                fallback_url=target_url,
                default_title="Facebook Photo Post",
            )

        try:
            raw_info = await extract_ytdlp_info(
                target_url,
                platform_name="Facebook",
                timeout_seconds=self._timeout_seconds,
                ydl_factory=self._ydl_factory,
                allow_playlist=False,
            )
            return normalize_ytdlp_analysis(
                raw_info,
                platform=Platform.FACEBOOK,
                platform_name="Facebook",
                fallback_url=target_url,
                media_processor=self._media_processor,
                allow_playlist_entries=False,
                default_title="Facebook Video",
            )
        except (MediaNotFoundError, ExtractionError) as video_err:
            # Public photo/album posts on /posts/ URLs may not expose video streams in yt-dlp
            if "/posts/" in urlsplit(target_url).path.lower() and (
                self._gallery_job_factory is not None or type(video_err) is MediaNotFoundError
            ):
                try:
                    gallery_data = await run_gallery_dl_job(
                        target_url,
                        platform_name="Facebook",
                        timeout_seconds=self._timeout_seconds,
                        gallery_job_factory=self._gallery_job_factory,
                    )
                    if gallery_data.urls:
                        return normalize_gallery_data(
                            gallery_data,
                            platform=Platform.FACEBOOK,
                            platform_name="Facebook",
                            fallback_url=target_url,
                            default_title="Facebook Post",
                        )
                except Exception:
                    pass
            raise
