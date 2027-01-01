"""Pydantic models for URL analysis requests, metadata, and extracted format options."""

from pydantic import BaseModel, Field

from app.models.enums import (
    AudioOutputFormat,
    ImageOutputFormat,
    MediaType,
    Platform,
    StreamType,
    VideoContainer,
    VideoDownloadMode,
)


class AnalyzeRequest(BaseModel):
    """Request payload for analyzing a social media URL."""

    url: str = Field(..., min_length=1, max_length=2048, description="Public media URL to analyze.")


class VideoFormatOption(BaseModel):
    """Normalized video stream option returned from an extractor."""

    format_id: str
    ext: str
    resolution_label: str
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    stream_type: StreamType
    has_audio: bool
    requires_merge: bool
    downloadable_now: bool = True
    filesize: int | None = None
    filesize_approx: int | None = None
    tbr: float | None = None
    format_note: str | None = None
    direct_url: str | None = Field(default=None, exclude=True)


class AudioFormatOption(BaseModel):
    """Normalized audio stream option returned from an extractor."""

    format_id: str
    ext: str
    acodec: str | None = None
    abr: float | None = None
    asr: int | None = None
    filesize: int | None = None
    filesize_approx: int | None = None
    format_note: str | None = None


class AudioConversionOption(BaseModel):
    """Producible audio conversion format and truthful bitrate options."""

    format: AudioOutputFormat
    lossless: bool = False
    available_bitrates_kbps: list[int] = Field(default_factory=list)
    max_source_bitrate_kbps: float | None = None
    recommended_bitrate_kbps: int | None = None
    notes: str | None = None


class ImageFormatOption(BaseModel):
    """Normalized image option for single-image or gallery/carousel downloads."""

    format_id: str
    ext: str
    width: int | None = None
    height: int | None = None
    filesize: int | None = None
    index: int = 0
    title: str | None = None
    url: str | None = None
    available_output_formats: list[ImageOutputFormat] = Field(
        default_factory=lambda: [
            ImageOutputFormat.JPG,
            ImageOutputFormat.PNG,
            ImageOutputFormat.WEBP,
        ]
    )


class GalleryItemOption(BaseModel):
    """Ordered item in a carousel or multi-item collection (images and/or videos)."""

    item_id: str
    index: int
    media_type: MediaType
    ext: str
    title: str | None = None
    url: str | None = None
    thumbnail: str | None = None
    width: int | None = None
    height: int | None = None
    duration_seconds: float | None = None
    filesize: int | None = None


class ResolutionOption(BaseModel):
    """Dynamic video resolution summary derived from actual extracted formats."""

    height: int
    label: str
    has_progressive: bool
    requires_merge: bool
    merged_containers: list[VideoContainer] = Field(default_factory=list)


class MediaMetadata(BaseModel):
    """Core metadata describing an analyzed media item."""

    media_id: str | None = None
    title: str
    description: str | None = None
    thumbnail: str | None = None
    duration_seconds: float | None = None
    author: str | None = None
    author_username: str | None = None
    upload_date: str | None = None
    platform: Platform
    media_type: MediaType
    webpage_url: str
    is_live: bool = False
    is_animated_gif: bool = False
    filesize_estimate: int | None = None


class AnalysisResult(BaseModel):
    """Complete analysis payload returned for a valid, supported URL."""

    metadata: MediaMetadata
    available_resolutions: list[ResolutionOption] = Field(default_factory=list)
    available_containers: list[str] = Field(default_factory=list)
    video_download_modes: list[VideoDownloadMode] = Field(default_factory=list)
    supported_video_containers: list[VideoContainer] = Field(default_factory=list)
    video_formats: list[VideoFormatOption] = Field(default_factory=list)
    audio_formats: list[AudioFormatOption] = Field(default_factory=list)
    audio_conversion_options: list[AudioConversionOption] = Field(default_factory=list)
    audio_quality_notice: str | None = None
    image_formats: list[ImageFormatOption] = Field(default_factory=list)
    gallery_items: list[GalleryItemOption] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
