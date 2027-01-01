"""Instagram media extractor supporting public Reels, posts, carousels, and optional auth."""

import html as html_lib
import json
import logging
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from app.core.exceptions import (
    ExtractionError,
    MediaNotFoundError,
    RateLimitError,
    RestrictedContentError,
)
from app.core.http_safety import safe_resolve_redirects
from app.core.instagram_auth import InstagramAuthConfig, build_desktop_headers
from app.core.logging import redact_url_for_logs
from app.core.security import validate_and_sanitize_url
from app.extractors.base import BaseExtractor, ExtractorCapabilities
from app.extractors.gallery_common import normalize_gallery_data, run_gallery_dl_job
from app.extractors.registry import host_matches_domain
from app.extractors.ytdlp_common import extract_ytdlp_info, normalize_ytdlp_analysis
from app.models.analysis import (
    AnalysisResult,
    GalleryItemOption,
    ImageFormatOption,
    MediaMetadata,
)
from app.models.enums import ImageOutputFormat, MediaType, Platform, PlatformSupportStatus
from app.processors.base import BaseMediaProcessor

logger = logging.getLogger(__name__)

_INSTAGRAM_DOMAINS = ("instagram.com", "instagr.am")
_MEDIA_PATH_RE = re.compile(
    r"^/(?:(?!(?:stories|share|explore|accounts)/)[^/]+/)?(p|reel|reels|tv)/([A-Za-z0-9_-]+)/?",
    re.IGNORECASE,
)
_SHORTCODE_RE = re.compile(r"^[A-Za-z0-9_-]{5,32}$")
_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = frozenset({"igsh", "igshid", "cnvx", "fbclid", "img_index", "s"})
_CONTEXT_JSON_RE = re.compile(
    r'window\.__additionalDataLoaded\([^,]+,\s*(\{.*?\})\s*\);|'
    r'"contextJSON"\s*:\s*"((?:\\.|[^"\\])*)"',
    re.DOTALL,
)
_EMBED_IMG_RE = re.compile(
    r'<img[^>]+class="[^"]*EmbeddedMediaImage[^"]*"[^>]+src="([^"]+)"',
    re.IGNORECASE,
)
_SUPPORTED_IMAGE_OUTPUTS = [
    ImageOutputFormat.JPG,
    ImageOutputFormat.PNG,
    ImageOutputFormat.WEBP,
]


def sanitize_instagram_url(url: str) -> tuple[str, str | None, str | None]:
    """Strip tracking parameters and normalize /reel/, /reels/, /p/, and /tv/ URLs.

    Returns ``(canonical_url, normalized_kind, shortcode)``.
    """
    parts = urlsplit(url)
    match = _MEDIA_PATH_RE.match(parts.path)
    if match:
        raw_kind, shortcode = match.group(1).lower(), match.group(2)
        norm_kind = "reel" if raw_kind in ("reel", "reels") else raw_kind
        return f"https://www.instagram.com/{norm_kind}/{shortcode}/", norm_kind, shortcode

    kept_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.lower().startswith(_TRACKING_PARAM_PREFIXES)
        and k.lower() not in _TRACKING_PARAMS
    ]
    cleaned_query = urlencode(kept_params)
    cleaned_url = urlunsplit((parts.scheme or "https", parts.netloc, parts.path, cleaned_query, ""))
    return cleaned_url, None, None


class InstagramExtractor(BaseExtractor):
    """Extracts public Instagram Reels, video/image posts, and ordered carousels."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        gallery_job_factory: Callable[[str], Any] | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
        media_processor: BaseMediaProcessor | None = None,
        auth_provider: Callable[[], InstagramAuthConfig] | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._ydl_factory = ydl_factory
        self._gallery_job_factory = gallery_job_factory
        self._http_client_factory = http_client_factory
        self._media_processor = media_processor
        self._auth_provider = auth_provider

    @property
    def capabilities(self) -> ExtractorCapabilities:
        return ExtractorCapabilities(
            platform=Platform.INSTAGRAM,
            display_name="Instagram",
            supported_media_types=(
                MediaType.VIDEO,
                MediaType.AUDIO,
                MediaType.IMAGE,
                MediaType.COLLECTION,
            ),
            status=PlatformSupportStatus.ACTIVE,
            limitations=(
                "Supports public Reels, video posts, single images, and public carousels.",
                "Some posts or Stories trigger Instagram's login wall; optional cookies or "
                "a session token can be configured in Settings.",
            ),
            notes=(
                "Sanitizes tracking parameters, falls back across gallery-dl, yt-dlp, and "
                "public embed HTML, and retries with configured Instagram auth when needed."
            ),
        )

    def supports_url(self, url: str) -> bool:
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        return bool(hostname) and any(
            host_matches_domain(hostname, domain) for domain in _INSTAGRAM_DOMAINS
        )

    def _get_auth(self) -> InstagramAuthConfig:
        if self._auth_provider is None:
            return InstagramAuthConfig()
        return self._auth_provider()

    def _can_try_embed_fallback(self) -> bool:
        # Avoid live network calls in deterministic offline unit tests that inject fake factories.
        if self._http_client_factory is not None:
            return True
        return self._ydl_factory is None and self._gallery_job_factory is None

    def _enrich_auth_error(
        self,
        exc: RestrictedContentError | RateLimitError,
        *,
        auth_configured: bool,
    ) -> RestrictedContentError | RateLimitError:
        details = {
            **exc.details,
            "platform": Platform.INSTAGRAM.value,
            "auth_configurable": True,
            "auth_configured": auth_configured,
        }
        if isinstance(exc, RateLimitError):
            return RateLimitError(
                "Instagram is temporarily limiting requests. Please wait a moment or sign in "
                "from Settings.",
                details=details,
            )
        message = (
            "Instagram still restricted this post with your current login. "
            "Please update your account login in Settings and try again."
            if auth_configured
            else "This Instagram post is private or requires signing in. "
            "You can set up your account login in Settings to access it."
        )
        return RestrictedContentError(message, details=details)

    async def analyze(self, url: str) -> AnalysisResult:
        """Analyze an Instagram URL with sanitization, fallbacks, and optional auth retry."""
        logger.info("Analyzing Instagram URL: %s", redact_url_for_logs(url))

        target_url = url
        parts = urlsplit(target_url)
        host = (parts.hostname or "").lower().rstrip(".")
        if host_matches_domain(host, "instagr.am") or parts.path.lower().startswith("/share/"):
            resolved = await safe_resolve_redirects(
                url,
                timeout_seconds=min(self._timeout_seconds, 15.0),
                http_client_factory=self._http_client_factory,
            )
            if self.supports_url(resolved):
                target_url = resolved

        auth = self._get_auth()
        raw_path = urlsplit(target_url).path.lower()
        if raw_path.startswith("/stories/") and not auth.is_configured:
            raise RestrictedContentError(
                "Instagram Stories require account authentication and are not supported "
                "anonymously. Configure Instagram Authentication in Settings if needed.",
                details={
                    "platform": Platform.INSTAGRAM.value,
                    "auth_configurable": True,
                    "auth_configured": False,
                },
            )

        canonical_url, kind, shortcode = sanitize_instagram_url(target_url)

        try:
            return await self._analyze_once(
                canonical_url,
                kind=kind,
                shortcode=shortcode,
                auth=None,
            )
        except (RestrictedContentError, RateLimitError) as exc:
            if auth.is_configured:
                logger.info(
                    "Instagram anonymous extraction blocked (%s); retrying with configured auth.",
                    exc.code,
                )
                try:
                    return await self._analyze_once(
                        canonical_url,
                        kind=kind,
                        shortcode=shortcode,
                        auth=auth,
                    )
                except (RestrictedContentError, RateLimitError) as auth_exc:
                    raise self._enrich_auth_error(auth_exc, auth_configured=True) from auth_exc
            raise self._enrich_auth_error(exc, auth_configured=False) from exc

    async def _analyze_once(
        self,
        canonical_url: str,
        *,
        kind: str | None,
        shortcode: str | None,
        auth: InstagramAuthConfig | None,
    ) -> AnalysisResult:
        if kind in ("reel", "tv"):
            try:
                return await self._analyze_with_ytdlp(canonical_url, auth=auth)
            except (RestrictedContentError, ExtractionError):
                if auth is None and shortcode and self._can_try_embed_fallback():
                    try:
                        return await self._analyze_from_public_embed(shortcode, canonical_url)
                    except ExtractionError:
                        pass
                raise

        # Standard /p/... post (or Stories when auth is configured):
        # prefer gallery-dl to preserve ordered carousels & image posts.
        if self._gallery_job_factory is not None or self._ydl_factory is None:
            cookies_source = auth.gallery_dl_cookies() if auth is not None else None
            try:
                gallery_data = await run_gallery_dl_job(
                    canonical_url,
                    platform_name="Instagram",
                    timeout_seconds=self._timeout_seconds,
                    gallery_job_factory=self._gallery_job_factory,
                    cookies_source=cookies_source,
                )
                normalized = normalize_gallery_data(
                    gallery_data,
                    platform=Platform.INSTAGRAM,
                    platform_name="Instagram",
                    fallback_url=canonical_url,
                    default_title="Instagram Post",
                )
                if (
                    len(normalized.gallery_items) == 1
                    and normalized.gallery_items[0].media_type == MediaType.VIDEO
                    and self._ydl_factory is not None
                ):
                    return await self._analyze_with_ytdlp(canonical_url, auth=auth)
                return normalized
            except MediaNotFoundError:
                raise
            except (RestrictedContentError, RateLimitError, ExtractionError) as primary_err:
                if self._ydl_factory is not None or kind == "p":
                    try:
                        return await self._analyze_with_ytdlp(canonical_url, auth=auth)
                    except MediaNotFoundError:
                        raise
                    except (RestrictedContentError, RateLimitError, ExtractionError):
                        pass
                if auth is None and shortcode and self._can_try_embed_fallback():
                    try:
                        return await self._analyze_from_public_embed(shortcode, canonical_url)
                    except ExtractionError:
                        pass
                raise primary_err

        return await self._analyze_with_ytdlp(canonical_url, auth=auth)

    async def _analyze_with_ytdlp(
        self,
        url: str,
        *,
        auth: InstagramAuthConfig | None = None,
    ) -> AnalysisResult:
        headers = build_desktop_headers(referer="https://www.instagram.com/")
        if auth is not None and auth.is_configured:
            with auth.ytdlp_cookie_opts() as cookie_opts:
                extra_opts = {**cookie_opts, "http_headers": headers}
                raw_info = await extract_ytdlp_info(
                    url,
                    platform_name="Instagram",
                    timeout_seconds=self._timeout_seconds,
                    ydl_factory=self._ydl_factory,
                    allow_playlist=True,
                    extra_opts=extra_opts,
                )
        else:
            raw_info = await extract_ytdlp_info(
                url,
                platform_name="Instagram",
                timeout_seconds=self._timeout_seconds,
                ydl_factory=self._ydl_factory,
                allow_playlist=True,
                extra_opts={"http_headers": headers},
            )
        return normalize_ytdlp_analysis(
            raw_info,
            platform=Platform.INSTAGRAM,
            platform_name="Instagram",
            fallback_url=url,
            media_processor=self._media_processor,
            allow_playlist_entries=True,
            default_title="Instagram Media",
        )

    async def _analyze_from_public_embed(
        self,
        shortcode: str,
        fallback_url: str,
    ) -> AnalysisResult:
        """Best-effort fallback reading public Instagram embed HTML with desktop headers."""
        if not _SHORTCODE_RE.match(shortcode):
            raise ExtractionError("Invalid Instagram shortcode for embed fallback.")

        embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
        headers = build_desktop_headers(referer="https://www.instagram.com/")
        client = (
            self._http_client_factory()
            if self._http_client_factory is not None
            else httpx.AsyncClient(
                follow_redirects=False,
                timeout=min(self._timeout_seconds, 15.0),
            )
        )
        try:
            async with client:
                response = await client.get(embed_url, headers=headers)
        except Exception as exc:
            raise ExtractionError(f"Instagram embed request failed: {exc}") from exc

        if response.status_code != 200:
            raise ExtractionError(f"Instagram embed returned HTTP {response.status_code}.")

        page_html = response.text
        parsed = _parse_embed_context_json(
            page_html, shortcode=shortcode, fallback_url=fallback_url
        )
        if parsed is not None:
            return parsed

        img_match = _EMBED_IMG_RE.search(page_html)
        if not img_match:
            raise ExtractionError("No public media found in Instagram embed page.")

        img_url = html_lib.unescape(img_match.group(1))
        safe_url = validate_and_sanitize_url(img_url)
        return AnalysisResult(
            metadata=MediaMetadata(
                media_id=shortcode,
                title=f"Instagram Post {shortcode}",
                thumbnail=safe_url,
                platform=Platform.INSTAGRAM,
                media_type=MediaType.IMAGE,
                webpage_url=fallback_url,
            ),
            image_formats=[
                ImageFormatOption(
                    format_id="item_0",
                    ext="jpg",
                    index=0,
                    title=f"instagram_{shortcode}",
                    url=safe_url,
                    available_output_formats=list(_SUPPORTED_IMAGE_OUTPUTS),
                )
            ],
            gallery_items=[
                GalleryItemOption(
                    item_id="item_0",
                    index=0,
                    media_type=MediaType.IMAGE,
                    ext="jpg",
                    title=f"instagram_{shortcode}",
                    url=safe_url,
                    thumbnail=safe_url,
                )
            ],
            warnings=["Extracted via public Instagram embed fallback."],
        )


def _parse_embed_context_json(
    page_html: str,
    *,
    shortcode: str,
    fallback_url: str,
) -> AnalysisResult | None:
    """Parse structured gql_data / xdt_shortcode_media from Instagram embed HTML if present."""
    for match in _CONTEXT_JSON_RE.finditer(page_html):
        raw_json = match.group(1)
        if raw_json is None and match.group(2) is not None:
            try:
                raw_json = json.loads(f'"{match.group(2)}"')
            except ValueError:
                continue
        if not raw_json:
            continue
        try:
            payload = json.loads(raw_json)
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue

        gql = payload.get("gql_data")
        media = None
        if isinstance(gql, dict):
            media = gql.get("shortcode_media") or gql.get("xdt_shortcode_media")
        elif isinstance(payload.get("shortcode_media"), dict):
            media = payload["shortcode_media"]
        if not isinstance(media, dict):
            continue

        nodes: list[dict[str, Any]] = []
        sidecar = media.get("edge_sidecar_to_children")
        if isinstance(sidecar, dict) and isinstance(sidecar.get("edges"), list):
            for edge in sidecar["edges"]:
                if isinstance(edge, dict) and isinstance(edge.get("node"), dict):
                    nodes.append(edge["node"])
        if not nodes:
            nodes = [media]

        gallery_items: list[GalleryItemOption] = []
        image_formats: list[ImageFormatOption] = []
        for node in nodes:
            is_video = bool(node.get("is_video"))
            raw_media_url = node.get("video_url") if is_video else node.get("display_url")
            if not isinstance(raw_media_url, str) or not raw_media_url:
                continue
            try:
                safe_url = validate_and_sanitize_url(raw_media_url)
            except Exception:
                continue
            thumb_raw = node.get("display_url")
            thumb = (
                thumb_raw if isinstance(thumb_raw, str) else (safe_url if not is_video else None)
            )
            dims = node.get("dimensions") if isinstance(node.get("dimensions"), dict) else {}
            idx = len(gallery_items)
            item_id = f"item_{idx}"
            ext = "mp4" if is_video else "jpg"
            gallery_items.append(
                GalleryItemOption(
                    item_id=item_id,
                    index=idx,
                    media_type=MediaType.VIDEO if is_video else MediaType.IMAGE,
                    ext=ext,
                    title=f"instagram_{shortcode}_{idx + 1}",
                    url=safe_url,
                    thumbnail=thumb,
                    width=dims.get("width") if isinstance(dims.get("width"), int) else None,
                    height=dims.get("height") if isinstance(dims.get("height"), int) else None,
                )
            )
            if not is_video:
                image_formats.append(
                    ImageFormatOption(
                        format_id=item_id,
                        ext="jpg",
                        index=idx,
                        title=f"instagram_{shortcode}_{idx + 1}",
                        url=safe_url,
                        width=dims.get("width") if isinstance(dims.get("width"), int) else None,
                        height=dims.get("height") if isinstance(dims.get("height"), int) else None,
                        available_output_formats=list(_SUPPORTED_IMAGE_OUTPUTS),
                    )
                )

        if not gallery_items:
            continue

        owner = media.get("owner") if isinstance(media.get("owner"), dict) else {}
        username = owner.get("username") if isinstance(owner.get("username"), str) else None
        caption_edges = (
            media.get("edge_media_to_caption", {}).get("edges", [])
            if isinstance(media.get("edge_media_to_caption"), dict)
            else []
        )
        caption: str | None = None
        if isinstance(caption_edges, list) and caption_edges:
            first_node = (
                caption_edges[0].get("node") if isinstance(caption_edges[0], dict) else None
            )
            if isinstance(first_node, dict) and isinstance(first_node.get("text"), str):
                caption = first_node["text"]

        media_type = (
            MediaType.COLLECTION
            if len(gallery_items) > 1
            else gallery_items[0].media_type
        )
        return AnalysisResult(
            metadata=MediaMetadata(
                media_id=shortcode,
                title=(caption[:100] if caption else f"Instagram Post {shortcode}"),
                description=caption,
                thumbnail=gallery_items[0].thumbnail,
                author_username=username,
                platform=Platform.INSTAGRAM,
                media_type=media_type,
                webpage_url=fallback_url,
            ),
            image_formats=image_formats,
            gallery_items=gallery_items,
            warnings=["Extracted via public Instagram embed fallback."],
        )

    return None
