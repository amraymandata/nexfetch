"""Pydantic models for download tasks, progress updates, and platform capabilities."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import (
    AudioOutputFormat,
    DownloadMode,
    DownloadStatus,
    ImageOutputFormat,
    MediaType,
    Platform,
    PlatformSupportStatus,
    VideoContainer,
)


class DownloadRequest(BaseModel):
    """Request payload to queue a media download."""

    url: str = Field(
        ...,
        min_length=1,
        max_length=2048,
        description="Public media URL to download.",
    )
    format_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Selected format_id from /analyze. Defaults to best progressive format.",
    )
    filename: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="Optional custom filename stem (sanitized before saving).",
    )
    mode: DownloadMode = Field(
        default=DownloadMode.AUTO,
        description="Execution mode: auto, video, audio, image, or gallery.",
    )
    resolution_height: int | None = Field(
        default=None,
        ge=144,
        le=8640,
        description="Target vertical resolution (e.g., 1080, 2160) for video downloads.",
    )
    video_container: VideoContainer | None = Field(
        default=None,
        description="Requested output video container (mp4, webm, mkv).",
    )
    include_audio: bool = Field(
        default=True,
        description="Include audio track for video downloads (merges via FFmpeg when needed).",
    )
    audio_format_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Explicit audio stream format_id when merging separate streams.",
    )
    audio_output_format: AudioOutputFormat | None = Field(
        default=None,
        description="Target audio transcode format (mp3, m4a, wav, flac, opus).",
    )
    audio_bitrate_kbps: int | None = Field(
        default=None,
        ge=32,
        le=512,
        description="Target audio bitrate in kbps for lossy output formats.",
    )
    image_format: ImageOutputFormat | None = Field(
        default=None,
        description="Target image output format (jpg, png, webp).",
    )
    image_ids: list[str] | None = Field(
        default=None,
        description="Specific image or gallery item IDs to download in order.",
    )


class DownloadProgress(BaseModel):
    """Live progress metrics for an active or finished download."""

    percentage: float = Field(default=0.0, ge=0.0, le=100.0)
    downloaded_bytes: int = Field(default=0, ge=0)
    total_bytes: int | None = Field(default=None, ge=0)
    speed_bytes_per_sec: float | None = Field(default=None, ge=0.0)
    eta_seconds: int | None = Field(default=None, ge=0)


class DownloadedItemMeta(BaseModel):
    """Metadata for an individual output file within a download task."""

    index: int = 0
    filename: str
    relative_path: str | None = None
    file_size: int = 0
    format: str | None = None
    media_type: MediaType = MediaType.IMAGE
    status: str = "completed"
    error: str | None = None


class DownloadTaskResponse(BaseModel):
    """Public representation of a queued, active, or finished download task."""

    id: str
    url: str
    platform: Platform
    title: str | None = None
    format_id: str | None = None
    mode: DownloadMode = DownloadMode.AUTO
    output_format: str | None = None
    status: DownloadStatus
    progress: DownloadProgress
    filename: str | None = None
    relative_path: str | None = None
    file_size: int | None = None
    file_count: int = 1
    failed_count: int = 0
    items: list[DownloadedItemMeta] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class DownloadListResponse(BaseModel):
    """Paginated/listed collection of download tasks."""

    items: list[DownloadTaskResponse]
    total: int


class PlatformCapability(BaseModel):
    """Capability descriptor for a social media platform."""

    platform: Platform
    display_name: str
    supported: bool
    implemented: bool
    status: PlatformSupportStatus = PlatformSupportStatus.PLANNED
    media_types: list[MediaType] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    notes: str | None = None


class PlatformsResponse(BaseModel):
    """Response listing implemented and planned platform capabilities."""

    supported_platforms: list[Platform]
    platforms: list[PlatformCapability]


class RenameDownloadRequest(BaseModel):
    """Request payload to safely rename a completed single-file download."""

    filename: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description="New filename stem (sanitized before renaming on disk).",
    )


class ClearHistoryRequest(BaseModel):
    """Optional filter for clearing finished download history records."""

    status: DownloadStatus | None = Field(
        default=None,
        description="Optional terminal status filter (completed, failed, cancelled).",
    )


class ClearHistoryResponse(BaseModel):
    """Result summary after clearing finished download history entries."""

    deleted_count: int = Field(ge=0)
