"""yt-dlp backed downloader with FFmpeg adaptive merging and audio transcoding."""

import asyncio
import logging
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError

from app.core.exceptions import (
    DownloadExecutionError,
    MediaProcessingUnavailableError,
    SecurityViolationError,
)
from app.core.http_safety import safe_stream_to_file
from app.core.instagram_auth import InstagramAuthConfig, build_desktop_headers
from app.core.logging import redact_url_for_logs
from app.core.security import sanitize_filename
from app.downloaders.base import (
    BaseDownloader,
    CancelCheck,
    DownloadedFile,
    DownloadJob,
    ProgressCallback,
    ProgressUpdate,
    resolve_job_output_directory,
)
from app.models.enums import Platform, VideoContainer
from app.processors.base import BaseMediaProcessor

logger = logging.getLogger(__name__)


def _stem_in_use(path: Path, candidate: str) -> bool:
    """Return True if an existing file or active .part/.ytdl file uses candidate as its stem."""
    name = path.name
    if name == candidate:
        return True
    if not name.startswith(f"{candidate}."):
        return False
    suffix_part = name[len(candidate) + 1 :]
    return "." not in suffix_part or suffix_part.endswith((".part", ".ytdl"))


def _pick_unique_stem(directory: Path, base_stem: str) -> str:
    """Choose a non-colliding filename stem inside directory to avoid overwrites."""
    candidate = base_stem
    counter = 1
    existing_files = [path for path in directory.iterdir() if path.is_file()]
    while any(_stem_in_use(path, candidate) for path in existing_files):
        candidate = f"{base_stem} ({counter})"
        counter += 1
    return candidate


def _cleanup_partial_files(directory: Path, stem: str) -> None:
    """Remove temporary .part/.ytdl files left behind by cancelled or failed downloads."""
    for path in directory.glob(f"{stem}.*"):
        if path.is_file() and (path.name.endswith(".part") or path.name.endswith(".ytdl")):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Failed to clean partial file: %s", path.name)


_YTDLP_SUPPORTED_PLATFORMS = frozenset(
    {
        Platform.YOUTUBE,
        Platform.FACEBOOK,
        Platform.INSTAGRAM,
        Platform.TIKTOK,
        Platform.SNAPCHAT,
        Platform.X,
        Platform.PINTEREST,
        Platform.LINKEDIN,
    }
)


class YtDlpDownloader(BaseDownloader):
    """Downloads single streams, adaptive merged video+audio, and transcoded audio."""

    def __init__(
        self,
        *,
        socket_timeout_seconds: float = 30.0,
        retries: int = 3,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        media_processor: BaseMediaProcessor | None = None,
        instagram_auth_provider: Callable[[], InstagramAuthConfig] | None = None,
    ) -> None:
        self._socket_timeout_seconds = socket_timeout_seconds
        self._retries = retries
        self._ydl_factory = ydl_factory or yt_dlp.YoutubeDL
        self._media_processor = media_processor
        self._instagram_auth_provider = instagram_auth_provider

    def supports_platform(self, platform: Platform) -> bool:
        return platform in _YTDLP_SUPPORTED_PLATFORMS

    def supports_job(self, job: DownloadJob) -> bool:
        return job.platform in _YTDLP_SUPPORTED_PLATFORMS and not job.image_items

    async def download(
        self,
        job: DownloadJob,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        """Download and optionally post-process media into a safe organized directory."""
        resolved_root = job.output_dir.resolve()
        platform_dir = resolve_job_output_directory(job)
        safe_stem = sanitize_filename(job.preferred_stem or job.title, fallback="media")
        unique_stem = _pick_unique_stem(platform_dir, safe_stem)

        if job.target_audio_format is not None:
            return await self._download_and_transcode_audio(
                job=job,
                resolved_root=resolved_root,
                platform_dir=platform_dir,
                unique_stem=unique_stem,
                on_progress=on_progress,
                is_cancelled=is_cancelled,
            )

        if job.audio_format_id is not None:
            return await self._download_and_merge_streams(
                job=job,
                resolved_root=resolved_root,
                platform_dir=platform_dir,
                unique_stem=unique_stem,
                on_progress=on_progress,
                is_cancelled=is_cancelled,
            )

        return await self._download_single_stream(
            url=job.url,
            format_id=job.format_id,
            task_id=job.task_id,
            platform=job.platform,
            resolved_root=resolved_root,
            target_dir=platform_dir,
            unique_stem=unique_stem,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
            progress_scale=(0.0, 100.0),
            direct_stream_url=job.direct_stream_url,
        )

    async def _download_and_merge_streams(
        self,
        *,
        job: DownloadJob,
        resolved_root: Path,
        platform_dir: Path,
        unique_stem: str,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        if (
            self._media_processor is None
            or not self._media_processor.get_capabilities().ffmpeg_available
        ):
            raise MediaProcessingUnavailableError(
                "FFmpeg is required to merge separate video and audio streams."
            )

        assert job.audio_format_id is not None
        target_container = job.target_video_container or VideoContainer.MP4
        final_output = (platform_dir / f"{unique_stem}.{target_container.value}").resolve()
        if not final_output.is_relative_to(resolved_root):
            raise SecurityViolationError("Merged file resolved outside configured download root.")

        with tempfile.TemporaryDirectory(
            prefix=f".tmp_{job.task_id}_", dir=platform_dir
        ) as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            video_file = await self._download_single_stream(
                url=job.url,
                format_id=job.format_id,
                task_id=job.task_id,
                platform=job.platform,
                resolved_root=resolved_root,
                target_dir=tmp_dir,
                unique_stem="video_stream",
                on_progress=on_progress,
                is_cancelled=is_cancelled,
                progress_scale=(0.0, 55.0),
            )
            audio_file = await self._download_single_stream(
                url=job.url,
                format_id=job.audio_format_id,
                task_id=job.task_id,
                platform=job.platform,
                resolved_root=resolved_root,
                target_dir=tmp_dir,
                unique_stem="audio_stream",
                on_progress=on_progress,
                is_cancelled=is_cancelled,
                progress_scale=(55.0, 80.0),
            )

            def _on_merge_progress(pct: float | None) -> None:
                if pct is None:
                    return
                scaled = min(99.5, round(80.0 + (pct / 100.0) * 19.5, 2))
                on_progress(
                    ProgressUpdate(
                        downloaded_bytes=0,
                        total_bytes=None,
                        percentage=scaled,
                    )
                )

            merged_path = await self._media_processor.merge_streams(
                video_file.file_path,
                audio_file.file_path,
                final_output,
                container=target_container,
                video_codec=job.video_codec,
                audio_codec=job.audio_codec,
                duration_seconds=job.duration_seconds,
                on_progress=_on_merge_progress,
                is_cancelled=is_cancelled,
            )

        return DownloadedFile(
            file_path=merged_path,
            filename=merged_path.name,
            file_size=merged_path.stat().st_size,
            output_format=target_container.value,
        )

    async def _download_and_transcode_audio(
        self,
        *,
        job: DownloadJob,
        resolved_root: Path,
        platform_dir: Path,
        unique_stem: str,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        if (
            self._media_processor is None
            or not self._media_processor.get_capabilities().ffmpeg_available
        ):
            raise MediaProcessingUnavailableError(
                "FFmpeg is required for audio extraction and transcoding."
            )

        assert job.target_audio_format is not None
        final_output = (
            platform_dir / f"{unique_stem}.{job.target_audio_format.value}"
        ).resolve()
        if not final_output.is_relative_to(resolved_root):
            raise SecurityViolationError(
                "Transcoded audio resolved outside configured download root."
            )

        with tempfile.TemporaryDirectory(
            prefix=f".tmp_{job.task_id}_", dir=platform_dir
        ) as tmp_dir_str:
            tmp_dir = Path(tmp_dir_str)
            source_file = await self._download_single_stream(
                url=job.url,
                format_id=job.format_id,
                task_id=job.task_id,
                platform=job.platform,
                resolved_root=resolved_root,
                target_dir=tmp_dir,
                unique_stem="audio_source",
                on_progress=on_progress,
                is_cancelled=is_cancelled,
                progress_scale=(0.0, 70.0),
                direct_stream_url=job.direct_stream_url,
            )

            def _on_transcode_progress(pct: float | None) -> None:
                if pct is None:
                    return
                scaled = min(99.5, round(70.0 + (pct / 100.0) * 29.5, 2))
                on_progress(
                    ProgressUpdate(
                        downloaded_bytes=0,
                        total_bytes=None,
                        percentage=scaled,
                    )
                )

            transcoded_path = await self._media_processor.transcode_audio(
                source_file.file_path,
                final_output,
                target_format=job.target_audio_format,
                bitrate_kbps=job.target_audio_bitrate_kbps,
                duration_seconds=job.duration_seconds,
                on_progress=_on_transcode_progress,
                is_cancelled=is_cancelled,
            )

        return DownloadedFile(
            file_path=transcoded_path,
            filename=transcoded_path.name,
            file_size=transcoded_path.stat().st_size,
            output_format=job.target_audio_format.value,
        )

    async def _download_single_stream(
        self,
        *,
        url: str,
        format_id: str,
        task_id: str,
        platform: Platform,
        resolved_root: Path,
        target_dir: Path,
        unique_stem: str,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
        progress_scale: tuple[float, float],
        direct_stream_url: str | None = None,
    ) -> DownloadedFile:
        scale_start, scale_end = progress_scale
        scale_span = scale_end - scale_start

        if direct_stream_url:
            dest_path = (target_dir / f"{unique_stem}.mp4").resolve()
            if not dest_path.is_relative_to(resolved_root):
                raise SecurityViolationError(
                    "Downloaded file resolved outside configured download root."
                )

            def _direct_progress(written: int, total: int | None) -> None:
                raw_pct = min(100.0, (written / total) * 100.0) if total and total > 0 else 0.0
                scaled = round(scale_start + (raw_pct / 100.0) * scale_span, 2)
                on_progress(
                    ProgressUpdate(
                        downloaded_bytes=written,
                        total_bytes=total,
                        percentage=min(100.0, scaled),
                    )
                )

            logger.info(
                "Starting direct stream download task=%s format=%s url=%s",
                task_id,
                format_id,
                redact_url_for_logs(direct_stream_url),
            )
            try:
                _final_url, _ctype, size = await safe_stream_to_file(
                    direct_stream_url,
                    dest_path,
                    timeout_seconds=self._socket_timeout_seconds,
                    max_size_bytes=500 * 1024 * 1024,
                    on_progress=_direct_progress,
                    is_cancelled=is_cancelled,
                )
            except asyncio.CancelledError:
                _cleanup_partial_files(target_dir, unique_stem)
                raise
            on_progress(
                ProgressUpdate(
                    downloaded_bytes=size,
                    total_bytes=size,
                    percentage=round(scale_end, 2),
                    eta_seconds=0 if scale_end >= 100.0 else None,
                )
            )
            return DownloadedFile(
                file_path=dest_path,
                filename=dest_path.name,
                file_size=size,
                output_format="mp4",
            )

        outtmpl = str(target_dir / f"{unique_stem}.%(ext)s")

        logger.info(
            "Starting yt-dlp download task=%s format=%s url=%s",
            task_id,
            format_id,
            redact_url_for_logs(url),
        )

        def _run_blocking() -> DownloadedFile:
            captured_path: dict[str, str] = {}

            def _progress_hook(status_dict: dict[str, Any]) -> None:
                if is_cancelled():
                    raise DownloadCancelled("Download cancelled by user.")

                state = status_dict.get("status")
                if state == "downloading":
                    downloaded = int(status_dict.get("downloaded_bytes") or 0)
                    total_raw = status_dict.get("total_bytes") or status_dict.get(
                        "total_bytes_estimate"
                    )
                    total = int(total_raw) if total_raw else None
                    raw_pct = (
                        min(100.0, (downloaded / total) * 100.0)
                        if total and total > 0
                        else 0.0
                    )
                    scaled_pct = round(scale_start + (raw_pct / 100.0) * scale_span, 2)
                    speed_raw = status_dict.get("speed")
                    eta_raw = status_dict.get("eta")
                    on_progress(
                        ProgressUpdate(
                            downloaded_bytes=downloaded,
                            total_bytes=total,
                            percentage=min(100.0, scaled_pct),
                            speed_bytes_per_sec=(
                                float(speed_raw) if speed_raw is not None else None
                            ),
                            eta_seconds=int(eta_raw) if eta_raw is not None else None,
                        )
                    )
                elif state == "finished":
                    filename_val = status_dict.get("filename")
                    if isinstance(filename_val, str) and filename_val:
                        captured_path["path"] = filename_val
                    downloaded = int(
                        status_dict.get("total_bytes")
                        or status_dict.get("downloaded_bytes")
                        or 0
                    )
                    on_progress(
                        ProgressUpdate(
                            downloaded_bytes=downloaded,
                            total_bytes=downloaded or None,
                            percentage=round(scale_end, 2),
                            speed_bytes_per_sec=None,
                            eta_seconds=0 if scale_end >= 100.0 else None,
                        )
                    )

            headers = build_desktop_headers(
                referer="https://www.instagram.com/" if platform == Platform.INSTAGRAM else None
            )
            ydl_opts: dict[str, Any] = {
                "format": format_id,
                "outtmpl": outtmpl,
                "noplaylist": True,
                "nooverwrites": True,
                "quiet": True,
                "no_warnings": True,
                "noprogress": True,
                "socket_timeout": self._socket_timeout_seconds,
                "retries": self._retries,
                "http_headers": headers,
                "progress_hooks": [_progress_hook],
            }

            ig_auth = (
                self._instagram_auth_provider()
                if platform == Platform.INSTAGRAM and self._instagram_auth_provider is not None
                else InstagramAuthConfig()
            )

            try:
                with ig_auth.ytdlp_cookie_opts() as auth_opts:
                    merged_opts = {**ydl_opts, **auth_opts}
                    with self._ydl_factory(merged_opts) as ydl:
                        info = ydl.extract_info(url, download=True)
                        if is_cancelled():
                            raise DownloadCancelled("Download cancelled by user.")

                        resolved_file: Path | None = None
                        if captured_path.get("path"):
                            candidate = Path(captured_path["path"]).resolve()
                            if candidate.exists() and candidate.is_file():
                                resolved_file = candidate

                        if resolved_file is None and isinstance(info, dict):
                            prepared = Path(ydl.prepare_filename(info)).resolve()
                            if prepared.exists() and prepared.is_file():
                                resolved_file = prepared

                        if resolved_file is None:
                            matches = [
                                p.resolve()
                                for p in target_dir.glob(f"{unique_stem}.*")
                                if p.is_file() and not p.name.endswith((".part", ".ytdl"))
                            ]
                            if matches:
                                resolved_file = matches[0]

                        if resolved_file is None or not resolved_file.exists():
                            raise DownloadExecutionError(
                                "Download finished, but output file could not be located."
                            )

                        if not resolved_file.is_relative_to(resolved_root):
                            raise SecurityViolationError(
                                "Downloaded file resolved outside configured download root."
                            )

                        return DownloadedFile(
                            file_path=resolved_file,
                            filename=resolved_file.name,
                            file_size=resolved_file.stat().st_size,
                            output_format=resolved_file.suffix.lstrip(".").lower() or None,
                        )
            except DownloadCancelled:
                _cleanup_partial_files(target_dir, unique_stem)
                raise
            except DownloadError as exc:
                _cleanup_partial_files(target_dir, unique_stem)
                raise DownloadExecutionError(f"Download error: {exc}") from exc

        try:
            return await asyncio.to_thread(_run_blocking)
        except DownloadCancelled as exc:
            raise asyncio.CancelledError("Download cancelled.") from exc
