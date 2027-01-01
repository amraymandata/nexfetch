"""LinkedIn media extractor supporting public videos, images, carousels, and lnkd.in links."""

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
from app.extractors.registry import host_matches_domain
from app.extractors.ytdlp_common import extract_ytdlp_info, normalize_ytdlp_analysis
from app.models.analysis import (
    AnalysisResult,
    GalleryItemOption,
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

_LINKEDIN_DOMAINS = ("linkedin.com", "lnkd.in")
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = frozenset({"rcm", "trk", "lipi", "lici", "originalSubdomain", "midToken"})
_AUTHWALL_MARKERS = ("/authwall", "/login", "/checkpoint", "/uas/login")
_SUPPORTED_IMAGE_OUTPUTS = [
    ImageOutputFormat.JPG,
    ImageOutputFormat.PNG,
    ImageOutputFormat.WEBP,
]
_EXCLUDED_IMAGE_SUBSTRINGS = (
    "profile-displayphoto",
    "company-logo",
    "background-image",
    "static.licdn.com",
    "favicon",
    "profile-framedphoto",
    "entity-accent",
    "group-logo",
    "school-logo",
)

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
_VIDEO_SOURCES_RE = re.compile(
    r'data-sources=["\'](\[.*?\])["\']',
    re.IGNORECASE | re.DOTALL,
)
_POST_IMAGE_RE = re.compile(
    r'(?:data-delayed-url|src)=["\'](https://media\.licdn\.com/dms/image/[^"\']+)["\']',
    re.IGNORECASE,
)
_POST_ID_RE = re.compile(r"(?:activity|ugcPost|share)[:\-](\d+)", re.IGNORECASE)


def sanitize_linkedin_url(url: str) -> tuple[str, str | None]:
    """Strip tracking parameters from LinkedIn URLs and extract post ID when present."""
    parts = urlsplit(url)
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.lower().startswith(_TRACKING_PARAM_PREFIXES)
        and k.lower() not in _TRACKING_PARAMS
    ]
    cleaned_query = urlencode(kept_params)
    cleaned_url = urlunsplit((parts.scheme or "https", parts.netloc, parts.path, cleaned_query, ""))
    match = _POST_ID_RE.search(parts.path)
    post_id = match.group(1) if match else None
    return cleaned_url, post_id


def _is_authwall_url(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return any(marker in path for marker in _AUTHWALL_MARKERS)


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


def _is_post_media_image(url: str) -> bool:
    lower = url.lower()
    if any(token in lower for token in _EXCLUDED_IMAGE_SUBSTRINGS):
        return False
    return "media.licdn.com/dms/image/" in lower


def _guess_image_ext(url: str) -> str:
    path = urlsplit(url).path.lower()
    if path.endswith(".png"):
        return "png"
    if path.endswith(".webp"):
        return "webp"
    return "jpg"


def _infer_video_height(src_url: str, raw_entry: dict[str, Any]) -> int:
    height_val = raw_entry.get("height")
    if isinstance(height_val, int) and height_val > 0:
        return height_val
    bitrate = raw_entry.get("data-bitrate")
    if isinstance(bitrate, (int, float)):
        if bitrate >= 2_500_000:
            return 1080
        if bitrate >= 1_000_000:
            return 720
        if bitrate >= 500_000:
            return 480
        return 360
    match = re.search(r"(2160|1440|1080|720|540|480|360)p", src_url.lower())
    if match:
        return int(match.group(1))
    return 720


def _resolution_label(height: int) -> str:
    labels = {2160: "2160p (4K)", 1440: "1440p (2K)", 1080: "1080p (Full HD)", 720: "720p (HD)"}
    return labels.get(height, f"{height}p")


class LinkedInExtractor(BaseExtractor):
    """Extracts public LinkedIn videos, single images, and multi-image carousels."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        media_processor: BaseMediaProcessor | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._ydl_factory = ydl_factory
        self._http_client_factory = http_client_factory
        self._media_processor = media_processor

    @property
    def capabilities(self) -> ExtractorCapabilities:
        return ExtractorCapabilities(
            platform=Platform.LINKEDIN,
            display_name="LinkedIn",
            supported_media_types=(
                MediaType.VIDEO,
                MediaType.IMAGE,
                MediaType.COLLECTION,
            ),
            status=PlatformSupportStatus.ACTIVE,
            limitations=(
                "Supports public LinkedIn video posts, single images, and multi-image carousels.",
                "Private posts or links behind LinkedIn's sign-in wall cannot be accessed.",
            ),
            notes=(
                "Resolves lnkd.in links safely and extracts public videos and ordered images."
            ),
        )

    def supports_url(self, url: str) -> bool:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        return bool(hostname) and any(
            host_matches_domain(hostname, domain) for domain in _LINKEDIN_DOMAINS
        )

    def _can_try_html_fallback(self) -> bool:
        if self._http_client_factory is not None:
            return True
        return self._ydl_factory is None

    def _processor_caps(self) -> ProcessorCapabilities:
        if self._media_processor is None:
            return ProcessorCapabilities()
        return self._media_processor.get_capabilities()

    async def analyze(self, url: str) -> AnalysisResult:
        """Analyze a public LinkedIn post or lnkd.in shortened URL."""
        logger.info("Analyzing LinkedIn URL: %s", redact_url_for_logs(url))
        safe_url = validate_and_sanitize_url(url)
        host = (urlsplit(safe_url).hostname or "").lower().rstrip(".")

        target_url = safe_url
        if host_matches_domain(host, "lnkd.in"):
            resolved = await safe_resolve_redirects(
                safe_url,
                timeout_seconds=min(self._timeout_seconds, 15.0),
                http_client_factory=self._http_client_factory,
            )
            if not self.supports_url(resolved):
                raise UnsupportedPlatformError(
                    "This shortened link does not point to a supported LinkedIn post."
                )
            target_url = resolved

        if _is_authwall_url(target_url):
            raise RestrictedContentError(
                "This LinkedIn post is private or requires signing in."
            )

        canonical_url, post_id = sanitize_linkedin_url(target_url)

        # 1. Try yt-dlp first for standard LinkedIn video posts.
        ytdlp_error: Exception | None = None
        try:
            info = await extract_ytdlp_info(
                canonical_url,
                platform_name="LinkedIn",
                timeout_seconds=self._timeout_seconds,
                ydl_factory=self._ydl_factory,
                extra_opts={
                    "http_headers": build_desktop_headers(referer="https://www.linkedin.com/")
                },
            )
            return normalize_ytdlp_analysis(
                info,
                platform=Platform.LINKEDIN,
                platform_name="LinkedIn",
                fallback_url=canonical_url,
                media_processor=self._media_processor,
            )
        except RestrictedContentError as exc:
            ytdlp_error = RestrictedContentError(
                "This LinkedIn post is private or requires signing in.",
                details=exc.details,
            )
        except (ExtractionError, MediaNotFoundError) as exc:
            ytdlp_error = exc
            logger.info("yt-dlp did not extract LinkedIn post, trying public post HTML.")

        # 2. Fall back to public post HTML for image posts, carousels, and ugcPost videos.
        if self._can_try_html_fallback():
            html_result = await self._analyze_from_public_html(canonical_url, post_id=post_id)
            if html_result is not None:
                return html_result

        if isinstance(ytdlp_error, RestrictedContentError):
            raise ytdlp_error
        if isinstance(ytdlp_error, MediaNotFoundError):
            raise MediaNotFoundError("This LinkedIn post could not be found or has been removed.")
        if ytdlp_error is not None:
            raise ytdlp_error
        raise MediaNotFoundError("No downloadable video or image was found in this LinkedIn post.")

    async def _fetch_post_html(self, url: str) -> tuple[int, str, str]:
        current = validate_and_sanitize_url(url)
        headers = build_desktop_headers(referer="https://www.linkedin.com/")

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
                        next_url = validate_and_sanitize_url(urljoin(current, location))
                        if _is_authwall_url(next_url):
                            raise RestrictedContentError(
                                "This LinkedIn post is private or requires signing in."
                            )
                        current = next_url
                        continue
                    return resp.status_code, resp.text, current
        except RestrictedContentError:
            raise
        except httpx.TimeoutException as exc:
            raise NetworkError("Timed out while loading this LinkedIn post.") from exc
        except httpx.HTTPError as exc:
            raise NetworkError(f"Could not reach LinkedIn right now: {exc}") from exc
        return 0, "", current

    async def _analyze_from_public_html(
        self, canonical_url: str, *, post_id: str | None
    ) -> AnalysisResult | None:
        status_code, html_text, final_url = await self._fetch_post_html(canonical_url)
        if status_code == 429:
            raise RateLimitError("LinkedIn is temporarily limiting requests. Please try again.")
        if status_code in (401, 403, 999):
            raise RestrictedContentError("This LinkedIn post is private or requires signing in.")
        if status_code in (404, 410):
            raise MediaNotFoundError("This LinkedIn post could not be found or has been removed.")
        if status_code >= 400 or not html_text:
            return None

        tags = _extract_meta_tags(html_text)
        json_ld = _parse_json_ld(html_text)

        title = (
            tags.get("og:title")
            or tags.get("twitter:title")
            or (f"LinkedIn Post {post_id}" if post_id else "LinkedIn Post")
        )
        description = tags.get("og:description") or tags.get("description")
        thumbnail = tags.get("og:image") or tags.get("twitter:image:src")
        if thumbnail and "static.licdn.com" in thumbnail.lower():
            thumbnail = None

        author: str | None = None
        video_entries: list[tuple[str, int, float | None]] = []
        seen_video_urls: set[str] = set()

        def _add_video(raw_url: str, height: int, bitrate: float | None = None) -> None:
            cleaned = html_lib.unescape(raw_url).strip()
            if not cleaned or cleaned in seen_video_urls:
                return
            safe = validate_and_sanitize_url(cleaned)
            seen_video_urls.add(safe)
            video_entries.append((safe, height, bitrate))

        for raw_sources in _VIDEO_SOURCES_RE.findall(html_text):
            try:
                parsed = json.loads(html_lib.unescape(raw_sources))
            except ValueError:
                continue
            if not isinstance(parsed, list):
                continue
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                src = item.get("src")
                if not isinstance(src, str) or not src.startswith("http"):
                    continue
                height = _infer_video_height(src, item)
                raw_br = item.get("data-bitrate")
                kbps = float(raw_br) / 1000.0 if isinstance(raw_br, (int, float)) else None
                _add_video(src, height, kbps)

        for entry in json_ld:
            if not author and isinstance(entry.get("author"), dict):
                name = entry["author"].get("name")
                if isinstance(name, str) and name.strip():
                    author = name.strip()
            if entry.get("@type") == "VideoObject":
                content_url = entry.get("contentUrl")
                if isinstance(content_url, str) and content_url.startswith("http"):
                    _add_video(content_url, _infer_video_height(content_url, entry), None)
                if not thumbnail and isinstance(entry.get("thumbnailUrl"), str):
                    thumbnail = entry["thumbnailUrl"]

        og_video = (
            tags.get("og:video:secure_url") or tags.get("og:video") or tags.get("og:video:url")
        )
        if og_video and og_video.startswith("http"):
            _add_video(og_video, _infer_video_height(og_video, {}), None)

        if video_entries:
            video_entries.sort(key=lambda item: (item[1], item[2] or 0.0), reverse=True)
            safe_thumb = validate_and_sanitize_url(thumbnail) if thumbnail else None
            caps = self._processor_caps()
            audio_options = build_audio_conversion_options([], caps, has_audio_source=True)

            video_formats: list[VideoFormatOption] = []
            seen_heights: set[int] = set()
            resolutions: list[ResolutionOption] = []
            for idx, (src_url, height, kbps) in enumerate(video_entries):
                label = _resolution_label(height)
                video_formats.append(
                    VideoFormatOption(
                        format_id=f"linkedin_mp4_{height}p_{idx}",
                        ext="mp4",
                        resolution_label=label,
                        height=height,
                        tbr=round(kbps, 1) if kbps else None,
                        stream_type=StreamType.PROGRESSIVE,
                        has_audio=True,
                        requires_merge=False,
                        downloadable_now=True,
                        direct_url=src_url,
                    )
                )
                if height not in seen_heights:
                    seen_heights.add(height)
                    resolutions.append(
                        ResolutionOption(
                            height=height,
                            label=label,
                            has_progressive=True,
                            requires_merge=False,
                            merged_containers=[],
                        )
                    )

            return AnalysisResult(
                metadata=MediaMetadata(
                    media_id=post_id,
                    title=title,
                    description=description,
                    thumbnail=safe_thumb,
                    author=author,
                    platform=Platform.LINKEDIN,
                    media_type=MediaType.VIDEO,
                    webpage_url=final_url,
                ),
                available_resolutions=resolutions,
                available_containers=["mp4"],
                video_download_modes=[VideoDownloadMode.PROGRESSIVE],
                supported_video_containers=list(caps.supported_video_containers),
                video_formats=video_formats,
                audio_conversion_options=audio_options,
                audio_quality_notice=AUDIO_QUALITY_NOTICE if audio_options else None,
            )

        # Single image or multi-image carousel post extraction.
        image_urls: list[str] = []
        seen_image_keys: set[str] = set()
        for raw_img in _POST_IMAGE_RE.findall(html_text):
            cleaned = html_lib.unescape(raw_img).strip()
            if not _is_post_media_image(cleaned):
                continue
            dedupe_key = urlsplit(cleaned).path
            if dedupe_key in seen_image_keys:
                continue
            safe_img = validate_and_sanitize_url(cleaned)
            seen_image_keys.add(dedupe_key)
            image_urls.append(safe_img)

        if not image_urls and thumbnail and _is_post_media_image(thumbnail):
            image_urls.append(validate_and_sanitize_url(thumbnail))

        if not image_urls:
            lower_html = html_text.lower()
            if any(
                marker in lower_html
                for marker in ("authwall", "sign in to view", "join linkedin to see")
            ):
                raise RestrictedContentError(
                    "This LinkedIn post is private or requires signing in."
                )
            raise MediaNotFoundError(
                "No downloadable video or image was found in this LinkedIn post."
            )

        is_carousel = len(image_urls) > 1
        image_formats: list[ImageFormatOption] = []
        gallery_items: list[GalleryItemOption] = []
        containers: list[str] = []
        for idx, img_url in enumerate(image_urls):
            ext = _guess_image_ext(img_url)
            if ext not in containers:
                containers.append(ext)
            item_id = f"linkedin_img_{idx}"
            item_title = f"{title} ({idx + 1})" if is_carousel else title
            image_formats.append(
                ImageFormatOption(
                    format_id=item_id,
                    ext=ext,
                    index=idx,
                    title=item_title,
                    url=img_url,
                    available_output_formats=list(_SUPPORTED_IMAGE_OUTPUTS),
                )
            )
            if is_carousel:
                gallery_items.append(
                    GalleryItemOption(
                        item_id=item_id,
                        index=idx,
                        media_type=MediaType.IMAGE,
                        ext=ext,
                        title=item_title,
                        url=img_url,
                        thumbnail=img_url,
                    )
                )

        return AnalysisResult(
            metadata=MediaMetadata(
                media_id=post_id,
                title=title,
                description=description,
                thumbnail=image_urls[0],
                author=author,
                platform=Platform.LINKEDIN,
                media_type=MediaType.COLLECTION if is_carousel else MediaType.IMAGE,
                webpage_url=final_url,
            ),
            available_containers=containers,
            image_formats=image_formats,
            gallery_items=gallery_items,
        )
