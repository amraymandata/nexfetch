"""Pinterest media extractor supporting video pins, high-res image pins, and pin.it links."""

import html as html_lib
import json
import logging
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from app.core.exceptions import (
    ExtractionError,
    MediaNotFoundError,
    NetworkError,
    RateLimitError,
    RestrictedContentError,
    UnsupportedPlatformError,
)
from app.core.http_safety import safe_resolve_redirects
from app.core.instagram_auth import build_desktop_headers
from app.core.logging import redact_url_for_logs
from app.core.security import validate_and_sanitize_url
from app.extractors.base import BaseExtractor, ExtractorCapabilities
from app.extractors.gallery_common import normalize_gallery_data, run_gallery_dl_job
from app.extractors.registry import host_matches_domain, is_pinterest_host
from app.extractors.ytdlp_common import extract_ytdlp_info, normalize_ytdlp_analysis
from app.models.analysis import (
    AnalysisResult,
    ImageFormatOption,
    MediaMetadata,
    ResolutionOption,
    VideoFormatOption,
)
from app.models.enums import (
    ImageOutputFormat,
    MediaType,
    Platform,
    PlatformSupportStatus,
    StreamType,
    VideoDownloadMode,
)
from app.processors.base import BaseMediaProcessor, ProcessorCapabilities
from app.processors.capabilities import AUDIO_QUALITY_NOTICE, build_audio_conversion_options

logger = logging.getLogger(__name__)

_PIN_PATH_RE = re.compile(r"/pin/(?:[A-Za-z0-9_-]+--)?(\d+)", re.IGNORECASE)
_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = frozenset({"epik", "invite_code", "sfo", "sender", "nic_v3", "e_t"})
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_SUPPORTED_IMAGE_OUTPUTS = [
    ImageOutputFormat.JPG,
    ImageOutputFormat.PNG,
    ImageOutputFormat.WEBP,
]

_OG_META_RE = re.compile(
    r'<meta[^>]+(?:property|name)=["\']([^"\']+)["\'][^>]+content=["\']([^"\']*)["\']',
    re.IGNORECASE,
)
_OG_META_REV_RE = re.compile(
    r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_JSON_LD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_PINIMG_VIDEO_RE = re.compile(
    r'https://v\d*\.pinimg\.com/[^\s"\'<>]+\.mp4(?:\?[^\s"\'<>]*)?',
    re.IGNORECASE,
)
_PINIMG_ORIG_IMG_RE = re.compile(
    r'https://i\.pinimg\.com/originals/[^\s"\'<>]+\.(?:jpe?g|png|webp)',
    re.IGNORECASE,
)


def normalize_pinterest_url(url: str) -> tuple[str, str | None]:
    """Strip tracking query parameters and canonicalize Pinterest pin URLs."""
    parts = urlsplit(url)
    match = _PIN_PATH_RE.search(parts.path)
    if match:
        pin_id = match.group(1)
        return f"https://www.pinterest.com/pin/{pin_id}/", pin_id

    kept_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.lower().startswith(_TRACKING_PARAM_PREFIXES)
        and k.lower() not in _TRACKING_PARAMS
    ]
    cleaned_query = urlencode(kept_params)
    cleaned_url = urlunsplit((parts.scheme or "https", parts.netloc, parts.path, cleaned_query, ""))
    return cleaned_url, None


def _extract_meta_tags(html_text: str) -> dict[str, str]:
    tags: dict[str, str] = {}
    for key, val in _OG_META_RE.findall(html_text):
        tags.setdefault(key.lower().strip(), html_lib.unescape(val).strip())
    for val, key in _OG_META_REV_RE.findall(html_text):
        tags.setdefault(key.lower().strip(), html_lib.unescape(val).strip())
    return tags


def _parse_json_ld(html_text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for raw in _JSON_LD_RE.findall(html_text):
        try:
            loaded = json.loads(raw.strip())
        except ValueError:
            continue
        if isinstance(loaded, dict):
            items.append(loaded)
        elif isinstance(loaded, list):
            items.extend(entry for entry in loaded if isinstance(entry, dict))
    return items


def _guess_image_ext(url: str) -> str:
    path = urlsplit(url).path.lower()
    if path.endswith(".png"):
        return "png"
    if path.endswith(".webp"):
        return "webp"
    return "jpg"


class PinterestExtractor(BaseExtractor):
    """Extracts publicly accessible Pinterest video pins and high-resolution image pins."""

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
            platform=Platform.PINTEREST,
            display_name="Pinterest",
            supported_media_types=(
                MediaType.VIDEO,
                MediaType.IMAGE,
                MediaType.COLLECTION,
            ),
            status=PlatformSupportStatus.ACTIVE,
            limitations=(
                "Supports public video pins, high-resolution image pins, and pin.it short links.",
                "Private boards and login-only pins are not accessible.",
            ),
            notes=(
                "Resolves pin.it redirects safely and supports both MP4 video pins and "
                "high-resolution JPG/PNG image pins."
            ),
        )

    def supports_url(self, url: str) -> bool:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        return bool(hostname) and is_pinterest_host(hostname)

    def _can_try_html_fallback(self) -> bool:
        if self._http_client_factory is not None:
            return True
        return self._ydl_factory is None and self._gallery_job_factory is None

    def _processor_caps(self) -> ProcessorCapabilities:
        if self._media_processor is None:
            return ProcessorCapabilities()
        return self._media_processor.get_capabilities()

    async def analyze(self, url: str) -> AnalysisResult:
        """Analyze a Pinterest pin or pin.it link for video or high-resolution images."""
        logger.info("Analyzing Pinterest URL: %s", redact_url_for_logs(url))
        safe_url = validate_and_sanitize_url(url)
        host = (urlsplit(safe_url).hostname or "").lower().rstrip(".")

        target_url = safe_url
        if host_matches_domain(host, "pin.it"):
            resolved = await safe_resolve_redirects(
                safe_url,
                timeout_seconds=min(self._timeout_seconds, 15.0),
                http_client_factory=self._http_client_factory,
            )
            if not self.supports_url(resolved):
                raise UnsupportedPlatformError(
                    "This shortened link does not point to a supported Pinterest pin."
                )
            target_url = resolved

        canonical_url, pin_id = normalize_pinterest_url(target_url)

        # 1. Try yt-dlp first (handles video pins with resolution metadata).
        ytdlp_error: Exception | None = None
        try:
            info = await extract_ytdlp_info(
                canonical_url,
                platform_name="Pinterest",
                timeout_seconds=self._timeout_seconds,
                ydl_factory=self._ydl_factory,
                extra_opts={
                    "http_headers": build_desktop_headers(referer="https://www.pinterest.com/")
                },
            )
            return normalize_ytdlp_analysis(
                info,
                platform=Platform.PINTEREST,
                platform_name="Pinterest",
                fallback_url=canonical_url,
                media_processor=self._media_processor,
            )
        except (ExtractionError, MediaNotFoundError, RestrictedContentError) as exc:
            ytdlp_error = exc
            logger.info("yt-dlp did not extract Pinterest pin, trying image extraction.")

        # 2. Try gallery-dl next (handles high-resolution image pins and multi-image pins).
        gallery_error: Exception | None = None
        try:
            gallery_data = await run_gallery_dl_job(
                canonical_url,
                platform_name="Pinterest",
                timeout_seconds=self._timeout_seconds,
                gallery_job_factory=self._gallery_job_factory,
            )
            if gallery_data.urls:
                return normalize_gallery_data(
                    gallery_data,
                    platform=Platform.PINTEREST,
                    platform_name="Pinterest",
                    fallback_url=canonical_url,
                    default_title=f"Pinterest Pin {pin_id}" if pin_id else "Pinterest Pin",
                )
        except (ExtractionError, MediaNotFoundError, RestrictedContentError) as exc:
            gallery_error = exc
            logger.info("gallery-dl did not extract Pinterest pin.")

        # 3. Try public HTML OpenGraph / JSON-LD fallback when permitted.
        if self._can_try_html_fallback():
            html_result = await self._analyze_from_public_html(canonical_url, pin_id=pin_id)
            if html_result is not None:
                return html_result

        if isinstance(ytdlp_error, RestrictedContentError) or isinstance(
            gallery_error, RestrictedContentError
        ):
            raise RestrictedContentError("This Pinterest pin is private or requires signing in.")
        if isinstance(ytdlp_error, MediaNotFoundError) and isinstance(
            gallery_error, MediaNotFoundError
        ):
            raise MediaNotFoundError("This Pinterest pin could not be found or has been removed.")
        if ytdlp_error is not None:
            raise ytdlp_error
        raise MediaNotFoundError("No downloadable video or image was found on this Pinterest pin.")

    async def _fetch_html(self, url: str) -> tuple[int, str, str]:
        current = validate_and_sanitize_url(url)
        headers = build_desktop_headers(referer="https://www.pinterest.com/")

        def _default_client() -> httpx.AsyncClient:
            return httpx.AsyncClient(
                timeout=httpx.Timeout(min(self._timeout_seconds, 15.0)),
                follow_redirects=False,
                headers=headers,
            )

        factory = self._http_client_factory or _default_client
        try:
            async with factory() as client:
                for _ in range(5):
                    resp = await client.get(current, headers=headers)
                    if resp.status_code in _REDIRECT_STATUS_CODES:
                        location = resp.headers.get("location")
                        if not location:
                            break
                        current = validate_and_sanitize_url(urljoin(current, location))
                        continue
                    return resp.status_code, resp.text, current
        except httpx.TimeoutException as exc:
            raise NetworkError("Timed out while loading this Pinterest pin.") from exc
        except httpx.HTTPError as exc:
            raise NetworkError(f"Could not reach Pinterest right now: {exc}") from exc
        return 0, "", current

    async def _analyze_from_public_html(
        self, canonical_url: str, *, pin_id: str | None
    ) -> AnalysisResult | None:
        status_code, html_text, final_url = await self._fetch_html(canonical_url)
        if status_code == 429:
            raise RateLimitError("Pinterest is temporarily limiting requests. Please try again.")
        if status_code in (401, 403):
            raise RestrictedContentError("This Pinterest pin is private or requires signing in.")
        if status_code in (404, 410):
            raise MediaNotFoundError("This Pinterest pin could not be found or has been removed.")
        if status_code >= 400 or not html_text:
            return None

        tags = _extract_meta_tags(html_text)
        json_ld = _parse_json_ld(html_text)
        title = (
            tags.get("og:title")
            or tags.get("twitter:title")
            or (f"Pinterest Pin {pin_id}" if pin_id else "Pinterest Pin")
        )
        description = tags.get("og:description") or tags.get("description")
        thumbnail = tags.get("og:image") or tags.get("twitter:image:src")

        video_url: str | None = (
            tags.get("og:video:secure_url") or tags.get("og:video") or tags.get("og:video:url")
        )
        author: str | None = None
        for entry in json_ld:
            if not video_url and entry.get("@type") == "VideoObject":
                content_url = entry.get("contentUrl")
                if isinstance(content_url, str) and content_url.startswith("http"):
                    video_url = content_url
            if not author and isinstance(entry.get("author"), dict):
                name = entry["author"].get("name")
                if isinstance(name, str) and name.strip():
                    author = name.strip()
            if not thumbnail and isinstance(entry.get("thumbnailUrl"), str):
                thumbnail = entry["thumbnailUrl"]

        if not video_url:
            match = _PINIMG_VIDEO_RE.search(html_text)
            if match:
                video_url = html_lib.unescape(match.group(0))

        if video_url and ".mp4" in video_url.lower():
            safe_video = validate_and_sanitize_url(video_url)
            safe_thumb = validate_and_sanitize_url(thumbnail) if thumbnail else None
            caps = self._processor_caps()
            audio_options = build_audio_conversion_options(
                [], caps, has_audio_source=True
            )
            return AnalysisResult(
                metadata=MediaMetadata(
                    media_id=pin_id,
                    title=title,
                    description=description,
                    thumbnail=safe_thumb,
                    author=author,
                    platform=Platform.PINTEREST,
                    media_type=MediaType.VIDEO,
                    webpage_url=final_url,
                ),
                available_resolutions=[
                    ResolutionOption(
                        height=720,
                        label="720p (HD)",
                        has_progressive=True,
                        requires_merge=False,
                        merged_containers=[],
                    )
                ],
                available_containers=["mp4"],
                video_download_modes=[VideoDownloadMode.PROGRESSIVE],
                supported_video_containers=list(caps.supported_video_containers),
                video_formats=[
                    VideoFormatOption(
                        format_id="pinterest_mp4",
                        ext="mp4",
                        resolution_label="Original MP4",
                        height=720,
                        stream_type=StreamType.PROGRESSIVE,
                        has_audio=True,
                        requires_merge=False,
                        downloadable_now=True,
                        direct_url=safe_video,
                    )
                ],
                audio_conversion_options=audio_options,
                audio_quality_notice=AUDIO_QUALITY_NOTICE if audio_options else None,
            )

        # Fallback to highest-resolution image present in HTML.
        orig_match = _PINIMG_ORIG_IMG_RE.search(html_text)
        image_url = html_lib.unescape(orig_match.group(0)) if orig_match else thumbnail
        if not image_url:
            return None

        safe_img = validate_and_sanitize_url(image_url)
        ext = _guess_image_ext(safe_img)
        return AnalysisResult(
            metadata=MediaMetadata(
                media_id=pin_id,
                title=title,
                description=description,
                thumbnail=safe_img,
                author=author,
                platform=Platform.PINTEREST,
                media_type=MediaType.IMAGE,
                webpage_url=final_url,
            ),
            available_containers=[ext],
            image_formats=[
                ImageFormatOption(
                    format_id="pin_img_0",
                    ext=ext,
                    index=0,
                    title=title,
                    url=safe_img,
                    available_output_formats=list(_SUPPORTED_IMAGE_OUTPUTS),
                )
            ],
        )
