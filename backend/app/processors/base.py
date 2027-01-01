"""Abstract media processor contract for probing, merging, and transcoding."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.models.enums import AudioOutputFormat, VideoContainer

ProcessProgressCallback = Callable[[float | None], None]
ProcessCancelCheck = Callable[[], bool]


@dataclass(frozen=True)
class ProcessorCapabilities:
    """Truthful runtime capabilities of the configured media processor."""

    ffmpeg_available: bool = False
    ffprobe_available: bool = False
    ffmpeg_version: str | None = None
    supported_video_containers: tuple[VideoContainer, ...] = field(default=())
    supported_audio_formats: tuple[AudioOutputFormat, ...] = field(default=())


@dataclass(frozen=True)
class MediaProbeResult:
    """Technical metadata extracted from a media file via FFprobe."""

    duration_seconds: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    width: int | None = None
    height: int | None = None
    audio_bitrate_kbps: int | None = None
    sample_rate_hz: int | None = None
    container_format: str | None = None


class BaseMediaProcessor(ABC):
    """Interface for asynchronous media inspection, stream merging, and audio transcoding."""

    async def initialize(self) -> None:
        """Optionally inspect runtime binary capabilities asynchronously."""
        return None

    @abstractmethod
    def get_capabilities(self) -> ProcessorCapabilities:
        """Return currently available media processing capabilities."""

    @abstractmethod
    async def probe(self, input_path: Path) -> MediaProbeResult:
        """Inspect a local media file and return stream/container metadata."""

    @abstractmethod
    async def merge_streams(
        self,
        video_path: Path,
        audio_path: Path,
        output_path: Path,
        *,
        container: VideoContainer,
        video_codec: str | None = None,
        audio_codec: str | None = None,
        duration_seconds: float | None = None,
        on_progress: ProcessProgressCallback | None = None,
        is_cancelled: ProcessCancelCheck | None = None,
    ) -> Path:
        """Merge separate video and audio streams into the requested container."""

    @abstractmethod
    async def transcode_audio(
        self,
        input_path: Path,
        output_path: Path,
        *,
        target_format: AudioOutputFormat,
        bitrate_kbps: int | None = None,
        duration_seconds: float | None = None,
        on_progress: ProcessProgressCallback | None = None,
        is_cancelled: ProcessCancelCheck | None = None,
    ) -> Path:
        """Extract or transcode audio into the requested output format and bitrate."""
