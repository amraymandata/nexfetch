"""Shared gallery-dl extraction and ordered carousel/gallery normalization."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import gallery_dl.job

from app.core.exceptions import (
    ExtractionError,
    ExtractionTimeoutError,
    MediaNotFoundError,
    NetworkError,
    RateLimitError,
    RestrictedContentError,
)
from app.core.instagram_auth import DEFAULT_DESKTOP_USER_AGENT
from app.core.security import validate_and_sanitize_url
from app.extractors.ytdlp_common import (
    format_upload_date,
    safe_float,
    safe_int,
    sanitize_error_message,
)
from app.models.analysis import (
    AnalysisResult,
    GalleryItemOption,
    ImageFormatOption,
    MediaMetadata,
)
from app.models.enums import ImageOutputFormat, MediaType, Platform

_IMAGE_EXTS = frozenset({"jpg", "jpeg", "png", "webp"})
_VIDEO_EXTS = frozenset({"mp4", "mov", "webm", "m4v"})
_SUPPORTED_IMAGE_OUTPUTS = [
    ImageOutputFormat.JPG,
    ImageOutputFormat.PNG,
    ImageOutputFormat.WEBP,
]


@dataclass(frozen=True)
class GalleryExtractionData:
    """Raw URLs and aligned metadata dictionaries returned by gallery-dl."""

    urls: list[str]
    metas: list[dict[str, Any]]
    post_meta: dict[str, Any]


def classify_gallery_error(message: str, platform_name: str) -> Exception:
    """Classify gallery-dl error messages into structured Social DX exceptions."""
    cleaned = sanitize_error_message(message)
    lower = cleaned.lower()

    if any(token in lower for token in ("429", "rate limit", "too many requests")):
        return RateLimitError(f"{platform_name} rate-limited requests. Please retry later.")

    if any(
        token in lower
        for token in (
            "login",
            "sign in",
            "private",
            "401",
            "403",
            "unauthorized",
            "protected",
            "age",
            "cookies",
            "authentication",
        )
    ):
        return RestrictedContentError(
            f"This {platform_name} post is private or requires signing in."
        )

    if any(token in lower for token in ("404", "not found", "deleted", "removed", "unavailable")):
        return MediaNotFoundError(
            f"The requested {platform_name} post was not found or is unavailable."
        )

    if any(token in lower for token in ("timeout", "timed out", "connection", "dns", "network")):
        return NetworkError(f"Network failure while fetching {platform_name} media.")

    return ExtractionError(f"{platform_name} gallery extraction failed: {cleaned}")


async def run_gallery_dl_job(
    url: str,
    *,
    platform_name: str,
    timeout_seconds: float = 30.0,
    gallery_job_factory: Callable[[str], Any] | None = None,
    cookies_source: dict[str, str] | str | tuple[str, ...] | None = None,
    user_agent: str | None = DEFAULT_DESKTOP_USER_AGENT,
) -> GalleryExtractionData:
    """Execute gallery-dl DataJob in a worker thread with timeout and error normalization."""
    factory = gallery_job_factory or gallery_dl.job.DataJob

    def _run() -> GalleryExtractionData:
        job = factory(url)
        extractor = getattr(job, "extractor", None)
        if extractor is not None:
            session = getattr(extractor, "session", None)
            if session is not None and user_agent and hasattr(session, "headers"):
                session.headers.setdefault("User-Agent", user_agent)
                session.headers.setdefault("Accept-Language", "en-US,en;q=0.9")
            if cookies_source is not None and hasattr(extractor, "cookies_load"):
                source = (
                    list(cookies_source) if isinstance(cookies_source, tuple) else cookies_source
                )
                extractor.cookies_load(source)
        job.run()
        exc = getattr(job, "exception", None)
        if exc:
            raise classify_gallery_error(str(exc), platform_name)
        urls = [u for u in (getattr(job, "data_urls", []) or []) if isinstance(u, str)]
        metas = [m if isinstance(m, dict) else {} for m in (getattr(job, "data_meta", []) or [])]
        posts = getattr(job, "data_post", []) or []
        post_meta = (
            posts[0]
            if posts and isinstance(posts[0], dict)
            else (metas[0] if metas else {})
        )
        return GalleryExtractionData(urls=urls, metas=metas, post_meta=post_meta)

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_run),
            timeout=timeout_seconds + 2.0,
        )
    except TimeoutError as exc:
        raise ExtractionTimeoutError(
            f"Timed out while extracting {platform_name} gallery metadata."
        ) from exc
    except (
        RateLimitError,
        RestrictedContentError,
        MediaNotFoundError,
        NetworkError,
        ExtractionError,
    ):
        raise
    except Exception as exc:
        raise classify_gallery_error(str(exc), platform_name) from exc


def normalize_gallery_data(
    data: GalleryExtractionData,
    *,
    platform: Platform,
    platform_name: str,
    fallback_url: str,
    default_title: str | None = None,
) -> AnalysisResult:
    """Normalize ordered gallery-dl results into AnalysisResult preserving item order."""
    gallery_items: list[GalleryItemOption] = []
    image_formats: list[ImageFormatOption] = []

    post_meta = data.post_meta
    author: str | None = None
    author_username: str | None = None
    description: str | None = None
    title: str | None = None
    media_id: str | None = None
    upload_date: str | None = None

    for idx, raw_url in enumerate(data.urls):
        try:
            safe_url = validate_and_sanitize_url(raw_url)
        except Exception:
            continue

        meta = data.metas[idx] if idx < len(data.metas) else {}
        if author is None:
            raw_author = meta.get("fullname") or meta.get("author") or meta.get("uploader")
            if isinstance(raw_author, dict):
                raw_author = raw_author.get("name") or raw_author.get("nick")
            if raw_author:
                author = str(raw_author)
        if author_username is None:
            raw_user = meta.get("username") or meta.get("user") or meta.get("author_id")
            if isinstance(raw_user, dict):
                raw_user = raw_user.get("name") or raw_user.get("username")
            if raw_user:
                author_username = str(raw_user)
        if description is None and meta.get("description"):
            description = str(meta["description"])
        if title is None and (meta.get("title") or meta.get("post_title")):
            title = str(meta.get("title") or meta.get("post_title"))
        if media_id is None and (meta.get("post_id") or meta.get("tweet_id") or meta.get("id")):
            media_id = str(meta.get("post_id") or meta.get("tweet_id") or meta.get("id"))
        if upload_date is None:
            upload_date = format_upload_date(meta.get("date"), meta.get("timestamp"))

        ext = str(meta.get("extension") or "").lower().lstrip(".")
        if not ext:
            ext = Path(urlsplit(safe_url).path).suffix.lower().lstrip(".")
        if ext == "jpeg":
            ext = "jpg"

        is_video = ext in _VIDEO_EXTS or str(meta.get("type") or "").lower() == "video"
        item_media_type = MediaType.VIDEO if is_video else MediaType.IMAGE
        if not ext:
            ext = "mp4" if is_video else "jpg"

        item_index = len(gallery_items)
        item_title = str(
            meta.get("filename") or meta.get("title") or f"{platform.value}_{item_index + 1}"
        )
        width = safe_int(meta.get("width"))
        height = safe_int(meta.get("height"))
        filesize = safe_int(meta.get("filesize"))
        duration = safe_float(meta.get("duration"))
        thumb = meta.get("thumbnail") if isinstance(meta.get("thumbnail"), str) else (
            safe_url if not is_video else None
        )

        item_id = f"item_{item_index}"
        gallery_items.append(
            GalleryItemOption(
                item_id=item_id,
                index=item_index,
                media_type=item_media_type,
                ext=ext,
                title=item_title,
                url=safe_url,
                thumbnail=thumb,
                width=width,
                height=height,
                duration_seconds=duration,
                filesize=filesize,
            )
        )

        if not is_video and ext in _IMAGE_EXTS:
            image_formats.append(
                ImageFormatOption(
                    format_id=item_id,
                    ext=ext,
                    width=width,
                    height=height,
                    filesize=filesize,
                    index=item_index,
                    title=item_title,
                    url=safe_url,
                    available_output_formats=list(_SUPPORTED_IMAGE_OUTPUTS),
                )
            )

    if not gallery_items:
        raise MediaNotFoundError(
            f"No downloadable media items were found at the {platform_name} URL."
        )

    if title is None:
        raw_post_title = post_meta.get("title") or post_meta.get("description")
        if raw_post_title:
            title = str(raw_post_title)[:120]
    if description is None and post_meta.get("content"):
        description = str(post_meta["content"])

    top_media_type = (
        MediaType.COLLECTION if len(gallery_items) > 1 else gallery_items[0].media_type
    )

    resolved_title = title or (
        description[:80] if description else (default_title or f"{platform_name} Post")
    )
    metadata = MediaMetadata(
        media_id=media_id,
        title=resolved_title,
        description=description,
        thumbnail=gallery_items[0].thumbnail or gallery_items[0].url,
        duration_seconds=gallery_items[0].duration_seconds if len(gallery_items) == 1 else None,
        author=author or author_username,
        author_username=author_username,
        upload_date=upload_date,
        platform=platform,
        media_type=top_media_type,
        webpage_url=fallback_url,
        filesize_estimate=sum(item.filesize or 0 for item in gallery_items) or None,
    )
    return AnalysisResult(
        metadata=metadata,
        image_formats=image_formats,
        gallery_items=gallery_items,
    )
