"""Abstract downloader contract and progress/cancellation data structures."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.core.exceptions import SecurityViolationError
from app.models.download import DownloadedItemMeta
from app.models.enums import (
    AudioOutputFormat,
    DownloadMode,
    ImageOutputFormat,
    MediaType,
    Platform,
    VideoContainer,
)


@dataclass(frozen=True)
class ProgressUpdate:
    """Incremental progress report emitted during a download."""

    downloaded_bytes: int
    total_bytes: int | None
    percentage: float
    speed_bytes_per_sec: float | None = None
    eta_seconds: int | None = None


@dataclass(frozen=True)
class ImageDownloadItem:
    """Specification for an individual item inside a single-image or collection/carousel job."""

    format_id: str
    url: str
    ext: str
    title: str | None = None
    media_type: MediaType = MediaType.IMAGE


@dataclass(frozen=True)
class DownloadJob:
    """Immutable specification passed to a downloader implementation."""

    task_id: str
    url: str
    platform: Platform
    output_dir: Path
    format_id: str
    title: str
    preferred_stem: str | None = None
    mode: DownloadMode = DownloadMode.AUTO
    audio_format_id: str | None = None
    target_video_container: VideoContainer | None = None
    target_audio_format: AudioOutputFormat | None = None
    target_audio_bitrate_kbps: int | None = None
    target_image_format: ImageOutputFormat | None = None
    image_items: tuple[ImageDownloadItem, ...] = ()
    duration_seconds: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    direct_stream_url: str | None = None
    organize_by_platform: bool = True
    organize_by_media_type: bool = False


def resolve_job_output_directory(job: DownloadJob) -> Path:
    """Resolve and create the confined target directory using job organization rules."""
    resolved_root = job.output_dir.resolve()
    parts: list[str] = []
    if job.organize_by_platform:
        parts.append(job.platform.value)
    if job.organize_by_media_type:
        if len(job.image_items) > 1 or job.mode == DownloadMode.GALLERY:
            parts.append("gallery")
        elif job.target_audio_format is not None or job.mode == DownloadMode.AUDIO:
            parts.append("audio")
        elif (
            len(job.image_items) == 1
            or job.platform == Platform.DIRECT
            or job.mode == DownloadMode.IMAGE
        ):
            parts.append("image")
        else:
            parts.append("video")

    target_dir = resolved_root.joinpath(*parts).resolve() if parts else resolved_root
    if not target_dir.is_relative_to(resolved_root):
        raise SecurityViolationError("Download target directory escapes base directory.")
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


@dataclass(frozen=True)
class DownloadedFile:
    """Result returned once a download completes on disk."""

    file_path: Path
    filename: str
    file_size: int
    output_format: str | None = None
    items: tuple[DownloadedItemMeta, ...] = ()
    failed_count: int = 0
    warnings: tuple[str, ...] = ()


ProgressCallback = Callable[[ProgressUpdate], None]
CancelCheck = Callable[[], bool]


class BaseDownloader(ABC):
    """Interface implemented by concrete media download engines."""

    @abstractmethod
    def supports_platform(self, platform: Platform) -> bool:
        """Return True if this downloader can handle the specified platform."""

    def supports_job(self, job: DownloadJob) -> bool:
        """Return True if this downloader can handle the specific DownloadJob."""
        return self.supports_platform(job.platform)

    @abstractmethod
    async def download(
        self,
        job: DownloadJob,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        """Execute the download and return metadata for the written file."""
