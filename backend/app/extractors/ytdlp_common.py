"""Shared yt-dlp extraction, error classification, and AnalysisResult normalization."""

import asyncio
import logging
import re
from collections.abc import Callable
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadError

from app.core.exceptions import (
    DRMProtectedError,
    ExtractionError,
    ExtractionTimeoutError,
    MediaNotFoundError,
    NetworkError,
    RateLimitError,
    RestrictedContentError,
)
from app.core.instagram_auth import build_desktop_headers
from app.models.analysis import (
    AnalysisResult,
    AudioFormatOption,
    GalleryItemOption,
    MediaMetadata,
    ResolutionOption,
    VideoFormatOption,
)
from app.models.enums import MediaType, Platform, StreamType, VideoContainer, VideoDownloadMode
from app.processors.base import BaseMediaProcessor, ProcessorCapabilities
from app.processors.capabilities import AUDIO_QUALITY_NOTICE, build_audio_conversion_options

logger = logging.getLogger(__name__)

_RESOLUTION_LABELS: dict[int, str] = {
    2160: "2160p (4K)",
    1440: "1440p (2K)",
    1080: "1080p (Full HD)",
    720: "720p (HD)",
}

_SENSITIVE_MSG_RE = re.compile(
    r"(cookie|authorization|bearer|sessionid|csrf|password|token)\s*[:=]\s*\S+",
    re.IGNORECASE,
)


def sanitize_error_message(message: str) -> str:
    """Redact potential sensitive tokens/cookies from upstream extractor errors."""
    return _SENSITIVE_MSG_RE.sub(r"\1=***", message).strip()


def format_resolution_label(height: int | None) -> str:
    """Format a video vertical pixel height into a human-friendly label."""
    if not height or height <= 0:
        return "Unknown"
    return _RESOLUTION_LABELS.get(height, f"{height}p")


def classify_yt_dlp_error(message: str, platform_name: str = "Media") -> Exception:
    """Map raw yt-dlp error strings to structured Social DX domain exceptions."""
    cleaned = sanitize_error_message(message)
    lower = cleaned.lower()

    if any(token in lower for token in ("drm", "widevine", "fairplay", "playready")):
        return DRMProtectedError(
            f"This {platform_name} media is DRM-protected and cannot be downloaded."
        )

    if any(
        token in lower
        for token in ("http error 429", "429", "too many requests", "rate limit", "throttled")
    ):
        return RateLimitError(
            f"{platform_name} rate-limited requests. Please wait and retry later."
        )

    if any(
        token in lower
        for token in (
            "timed out",
            "timeout",
            "connection reset",
            "connection refused",
            "name or service not known",
            "temporary failure in name resolution",
            "network is unreachable",
            "http error 502",
            "http error 503",
            "http error 504",
        )
    ):
        return NetworkError(
            f"Network error while contacting {platform_name}. Please retry shortly."
        )

    if any(
        token in lower
        for token in (
            "private",
            "members-only",
            "join this channel",
            "sign in",
            "login required",
            "login",
            "cookies",
            "authentication",
            "age-restricted",
            "confirm your age",
            "not available in your country",
            "geo",
            "http error 401",
            "http error 403",
            "checkpoint",
            "protected",
            "suspended",
        )
    ):
        return RestrictedContentError(
            f"This {platform_name} post is private, restricted, or requires signing in."
        )

    if any(
        token in lower
        for token in (
            "video unavailable",
            "unavailable",
            "has been removed",
            "removed",
            "deleted",
            "does not exist",
            "not found",
            "http error 404",
            "404",
            "incomplete youtube id",
            "no video could be found",
            "no media found",
        )
    ):
        return MediaNotFoundError(
            f"The requested {platform_name} media was not found or has been removed."
        )

    return ExtractionError(f"{platform_name} metadata extraction failed: {cleaned}")


def _clean_codec(value: str | None) -> str | None:
    if not value or value == "none":
        return None
    return value


def safe_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value)
        return parsed if parsed >= 0 else None
    except (TypeError, ValueError):
        return None


def safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
        return parsed if parsed >= 0 else None
    except (TypeError, ValueError):
        return None


def format_upload_date(raw_date: Any, timestamp: Any = None) -> str | None:
    """Format YYYYMMDD or UNIX timestamp into ISO YYYY-MM-DD when available."""
    if isinstance(raw_date, str) and len(raw_date) == 8 and raw_date.isdigit():
        return f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
    if isinstance(raw_date, str) and raw_date.strip():
        return raw_date.strip()
    if isinstance(timestamp, (int, float)) and timestamp > 0:
        from datetime import UTC, datetime

        return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d")
    return None


async def extract_ytdlp_info(
    url: str,
    *,
    platform_name: str,
    timeout_seconds: float = 30.0,
    ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
    allow_playlist: bool = False,
    extra_opts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run yt-dlp metadata extraction asynchronously without blocking the event loop."""
    factory = ydl_factory or yt_dlp.YoutubeDL
    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": not allow_playlist,
        "socket_timeout": timeout_seconds,
        "extract_flat": False,
        "http_headers": build_desktop_headers(),
    }
    if extra_opts:
        merged_headers = dict(ydl_opts["http_headers"])
        extra_headers = extra_opts.get("http_headers")
        if isinstance(extra_headers, dict):
            merged_headers.update(extra_headers)
        ydl_opts.update(extra_opts)
        ydl_opts["http_headers"] = merged_headers

    def _run() -> dict[str, Any]:
        with factory(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not isinstance(info, dict):
                raise ExtractionError(f"{platform_name} extractor returned invalid metadata.")
            return info

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_run),
            timeout=timeout_seconds + 2.0,
        )
    except TimeoutError as exc:
        raise ExtractionTimeoutError(
            f"Timed out while fetching {platform_name} metadata."
        ) from exc
    except DownloadError as exc:
        raise classify_yt_dlp_error(str(exc), platform_name=platform_name) from exc
    except ExtractionError:
        raise
    except Exception as exc:
        logger.exception("Unexpected error during %s extraction", platform_name)
        raise ExtractionError(f"Unexpected error while analyzing {platform_name} URL.") from exc


def normalize_ytdlp_analysis(
    info: dict[str, Any],
    *,
    platform: Platform,
    platform_name: str,
    fallback_url: str,
    media_processor: BaseMediaProcessor | None = None,
    allow_playlist_entries: bool = False,
    default_title: str | None = None,
    is_animated_gif: bool = False,
) -> AnalysisResult:
    """Normalize a raw yt-dlp extract_info dictionary into an AnalysisResult."""
    if info.get("_type") == "playlist" or ("entries" in info and "formats" not in info):
        entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
        if not allow_playlist_entries:
            raise ExtractionError(
                "Playlist URLs are not supported in single-video analysis; "
                "please provide an individual video URL."
            )
        if not entries:
            raise MediaNotFoundError(f"No media items found in {platform_name} post.")
        if len(entries) == 1:
            merged_info = {**info, **entries[0]}
            merged_info.pop("entries", None)
            merged_info.pop("_type", None)
            return normalize_ytdlp_analysis(
                merged_info,
                platform=platform,
                platform_name=platform_name,
                fallback_url=fallback_url,
                media_processor=media_processor,
                allow_playlist_entries=False,
                default_title=default_title,
                is_animated_gif=is_animated_gif,
            )
        return _normalize_ytdlp_collection(
            info,
            entries=entries,
            platform=platform,
            platform_name=platform_name,
            fallback_url=fallback_url,
            default_title=default_title,
        )

    video_formats: list[VideoFormatOption] = []
    audio_formats: list[AudioFormatOption] = []
    raw_formats = info.get("formats") or []

    for fmt in raw_formats:
        if not isinstance(fmt, dict):
            continue

        format_id = str(fmt.get("format_id") or "").strip()
        ext = str(fmt.get("ext") or "").strip().lower()
        protocol = str(fmt.get("protocol") or "").lower()
        if not format_id or not ext or ext == "mhtml" or protocol == "mhtml":
            continue

        vcodec = _clean_codec(fmt.get("vcodec"))
        acodec = _clean_codec(fmt.get("acodec"))

        # yt-dlp may omit codec names on direct social clips; treat mp4/webm as progressive
        if vcodec is None and acodec is None:
            if ext in ("mp4", "mov", "webm") and fmt.get("url"):
                vcodec = "unknown"
                acodec = "unknown" if not is_animated_gif else None
            elif ext in ("mp3", "m4a", "aac", "opus", "ogg", "wav") and fmt.get("url"):
                acodec = ext
            else:
                continue

        filesize = safe_int(fmt.get("filesize"))
        filesize_approx = safe_int(fmt.get("filesize_approx"))
        format_note = fmt.get("format_note")

        if vcodec is not None:
            height = safe_int(fmt.get("height"))
            width = safe_int(fmt.get("width"))
            has_audio = acodec is not None
            stream_type = StreamType.PROGRESSIVE if has_audio else StreamType.VIDEO_ONLY
            requires_merge = not has_audio
            video_formats.append(
                VideoFormatOption(
                    format_id=format_id,
                    ext=ext,
                    resolution_label=format_resolution_label(height),
                    width=width,
                    height=height,
                    fps=safe_float(fmt.get("fps")),
                    vcodec=vcodec,
                    acodec=acodec,
                    stream_type=stream_type,
                    has_audio=has_audio,
                    requires_merge=requires_merge,
                    downloadable_now=True,
                    filesize=filesize,
                    filesize_approx=filesize_approx,
                    tbr=safe_float(fmt.get("tbr")),
                    format_note=str(format_note) if format_note else None,
                )
            )
        else:
            audio_formats.append(
                AudioFormatOption(
                    format_id=format_id,
                    ext=ext,
                    acodec=acodec,
                    abr=safe_float(fmt.get("abr") or fmt.get("tbr")),
                    asr=safe_int(fmt.get("asr")),
                    filesize=filesize,
                    filesize_approx=filesize_approx,
                    format_note=str(format_note) if format_note else None,
                )
            )

    video_formats.sort(
        key=lambda f: (f.height or 0, 1 if f.has_audio else 0, f.tbr or 0.0),
        reverse=True,
    )
    audio_formats.sort(
        key=lambda f: (f.abr or 0.0, f.filesize or f.filesize_approx or 0),
        reverse=True,
    )

    processor_caps = (
        media_processor.get_capabilities() if media_processor else ProcessorCapabilities()
    )
    can_merge = processor_caps.ffmpeg_available and bool(audio_formats)

    available_resolutions = _derive_resolutions(
        video_formats,
        merged_containers=list(processor_caps.supported_video_containers) if can_merge else [],
    )
    available_containers = _derive_containers(video_formats)
    supported_video_containers = _derive_supported_video_containers(
        video_formats=video_formats,
        audio_formats=audio_formats,
        processor_caps=processor_caps,
    )
    video_download_modes = _derive_video_modes(
        video_formats=video_formats,
        audio_formats=audio_formats,
        ffmpeg_available=processor_caps.ffmpeg_available,
    )

    has_audio_source = bool(audio_formats) or any(f.has_audio for f in video_formats)
    audio_conversion_options = build_audio_conversion_options(
        audio_formats,
        processor_caps,
        has_audio_source=has_audio_source,
    )
    audio_quality_notice = AUDIO_QUALITY_NOTICE if audio_conversion_options else None

    warnings = _build_warnings(
        info,
        video_formats,
        ffmpeg_available=processor_caps.ffmpeg_available,
    )

    media_type = MediaType.VIDEO if video_formats else MediaType.AUDIO
    filesize_estimate = _estimate_filesize(video_formats, audio_formats)

    raw_desc = info.get("description")
    description = str(raw_desc).strip() if isinstance(raw_desc, str) and raw_desc.strip() else None
    raw_user = info.get("uploader_id") or info.get("channel_id")
    author = info.get("uploader") or info.get("channel") or info.get("creator") or raw_user

    metadata = MediaMetadata(
        media_id=str(info.get("id")) if info.get("id") else None,
        title=str(info.get("title") or default_title or f"Untitled {platform_name} Media"),
        description=description,
        thumbnail=info.get("thumbnail"),
        duration_seconds=safe_float(info.get("duration")),
        author=str(author) if author else None,
        author_username=str(raw_user) if raw_user else None,
        upload_date=format_upload_date(info.get("upload_date"), info.get("timestamp")),
        platform=platform,
        media_type=media_type,
        webpage_url=str(info.get("webpage_url") or fallback_url),
        is_live=bool(info.get("is_live", False)),
        is_animated_gif=is_animated_gif,
        filesize_estimate=filesize_estimate,
    )

    return AnalysisResult(
        metadata=metadata,
        available_resolutions=available_resolutions,
        available_containers=available_containers,
        video_download_modes=video_download_modes,
        supported_video_containers=supported_video_containers,
        video_formats=video_formats,
        audio_formats=audio_formats,
        audio_conversion_options=audio_conversion_options,
        audio_quality_notice=audio_quality_notice,
        warnings=warnings,
    )


def _normalize_ytdlp_collection(
    info: dict[str, Any],
    *,
    entries: list[dict[str, Any]],
    platform: Platform,
    platform_name: str,
    fallback_url: str,
    default_title: str | None,
) -> AnalysisResult:
    """Build an ordered MediaType.COLLECTION result from multi-clip yt-dlp playlist entries."""
    gallery_items: list[GalleryItemOption] = []
    for idx, entry in enumerate(entries):
        formats = [f for f in (entry.get("formats") or []) if isinstance(f, dict)]
        best_url = entry.get("url")
        best_ext = str(entry.get("ext") or "mp4").lower()
        width = safe_int(entry.get("width"))
        height = safe_int(entry.get("height"))
        filesize = safe_int(entry.get("filesize"))

        if formats:
            progressive = [
                f
                for f in formats
                if f.get("url")
                and _clean_codec(f.get("vcodec")) is not None
                and _clean_codec(f.get("acodec")) is not None
            ]
            chosen = max(
                progressive or [f for f in formats if f.get("url")],
                key=lambda f: (safe_int(f.get("height")) or 0, safe_float(f.get("tbr")) or 0.0),
                default=None,
            )
            if chosen:
                best_url = chosen.get("url")
                best_ext = str(chosen.get("ext") or best_ext).lower()
                width = safe_int(chosen.get("width")) or width
                height = safe_int(chosen.get("height")) or height
                filesize = safe_int(chosen.get("filesize")) or filesize

        if not isinstance(best_url, str) or not best_url:
            continue

        gallery_items.append(
            GalleryItemOption(
                item_id=f"item_{len(gallery_items)}",
                index=len(gallery_items),
                media_type=MediaType.VIDEO,
                ext=best_ext,
                title=str(entry.get("title") or f"clip_{idx + 1}"),
                url=best_url,
                thumbnail=entry.get("thumbnail"),
                width=width,
                height=height,
                duration_seconds=safe_float(entry.get("duration")),
                filesize=filesize,
            )
        )

    if not gallery_items:
        raise MediaNotFoundError(f"No downloadable media items found in {platform_name} post.")

    raw_user = info.get("uploader_id") or info.get("channel_id")
    author = info.get("uploader") or info.get("channel") or raw_user
    metadata = MediaMetadata(
        media_id=str(info.get("id")) if info.get("id") else None,
        title=str(info.get("title") or default_title or f"{platform_name} Collection"),
        description=str(info.get("description")) if info.get("description") else None,
        thumbnail=info.get("thumbnail") or gallery_items[0].thumbnail,
        duration_seconds=None,
        author=str(author) if author else None,
        author_username=str(raw_user) if raw_user else None,
        upload_date=format_upload_date(info.get("upload_date"), info.get("timestamp")),
        platform=platform,
        media_type=MediaType.COLLECTION,
        webpage_url=str(info.get("webpage_url") or fallback_url),
        filesize_estimate=sum(item.filesize or 0 for item in gallery_items) or None,
    )
    return AnalysisResult(
        metadata=metadata,
        gallery_items=gallery_items,
    )


def _derive_resolutions(
    video_formats: list[VideoFormatOption],
    *,
    merged_containers: list[VideoContainer],
) -> list[ResolutionOption]:
    by_height: dict[int, list[VideoFormatOption]] = {}
    for fmt in video_formats:
        if fmt.height and fmt.height > 0:
            by_height.setdefault(fmt.height, []).append(fmt)

    options: list[ResolutionOption] = []
    for height in sorted(by_height.keys(), reverse=True):
        group = by_height[height]
        has_progressive = any(fmt.has_audio for fmt in group)
        containers: list[VideoContainer] = []
        if merged_containers:
            containers = list(merged_containers)
        elif has_progressive:
            for fmt in group:
                if fmt.has_audio and fmt.ext in {"mp4", "webm", "mkv"}:
                    container = VideoContainer(fmt.ext)
                    if container not in containers:
                        containers.append(container)

        options.append(
            ResolutionOption(
                height=height,
                label=format_resolution_label(height),
                has_progressive=has_progressive,
                requires_merge=not has_progressive,
                merged_containers=containers,
            )
        )
    return options


def _derive_containers(video_formats: list[VideoFormatOption]) -> list[str]:
    preferred_order = ("mp4", "webm", "mkv")
    found = {fmt.ext for fmt in video_formats}
    ordered = [ext for ext in preferred_order if ext in found]
    extras = sorted(found - set(preferred_order))
    return ordered + extras


def _derive_supported_video_containers(
    *,
    video_formats: list[VideoFormatOption],
    audio_formats: list[AudioFormatOption],
    processor_caps: ProcessorCapabilities,
) -> list[VideoContainer]:
    if not video_formats:
        return []
    if processor_caps.ffmpeg_available and (
        audio_formats or any(f.has_audio for f in video_formats)
    ):
        return list(processor_caps.supported_video_containers)

    containers: list[VideoContainer] = []
    for ext_val in ("mp4", "webm", "mkv"):
        if any(f.ext == ext_val for f in video_formats):
            containers.append(VideoContainer(ext_val))
    return containers


def _derive_video_modes(
    *,
    video_formats: list[VideoFormatOption],
    audio_formats: list[AudioFormatOption],
    ffmpeg_available: bool,
) -> list[VideoDownloadMode]:
    modes: list[VideoDownloadMode] = []
    if any(f.has_audio for f in video_formats):
        modes.append(VideoDownloadMode.PROGRESSIVE)
    if any(not f.has_audio for f in video_formats):
        modes.append(VideoDownloadMode.VIDEO_ONLY)
    if ffmpeg_available and video_formats and audio_formats:
        modes.append(VideoDownloadMode.MERGED)
    return modes


def _build_warnings(
    info: dict[str, Any],
    video_formats: list[VideoFormatOption],
    *,
    ffmpeg_available: bool,
) -> list[str]:
    warnings: list[str] = []
    if info.get("is_live"):
        warnings.append(
            "This stream is currently live; format availability and size estimates "
            "may be incomplete."
        )
    if (
        not ffmpeg_available
        and any(fmt.requires_merge for fmt in video_formats)
        and not all(fmt.has_audio for fmt in video_formats)
    ):
        warnings.append(
            "Formats marked requires_merge=True are video-only streams; "
            "FFmpeg is not currently available to merge adaptive audio+video automatically."
        )
    return warnings


def _estimate_filesize(
    video_formats: list[VideoFormatOption], audio_formats: list[AudioFormatOption]
) -> int | None:
    progressive = [f for f in video_formats if f.has_audio]
    for candidate in progressive or video_formats:
        size = candidate.filesize or candidate.filesize_approx
        if size:
            return size
    for candidate in audio_formats:
        size = candidate.filesize or candidate.filesize_approx
        if size:
            return size
    return None
