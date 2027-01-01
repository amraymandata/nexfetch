"""Media processing abstractions, FFmpeg/FFprobe runner, and Pillow image processor."""

from app.processors.base import (
    BaseMediaProcessor,
    MediaProbeResult,
    ProcessCancelCheck,
    ProcessorCapabilities,
    ProcessProgressCallback,
)
from app.processors.capabilities import (
    AUDIO_QUALITY_NOTICE,
    STANDARD_AUDIO_BITRATES,
    build_audio_conversion_options,
)
from app.processors.ffmpeg import FFmpegMediaProcessor
from app.processors.image import ImageInfo, ImageProcessor

__all__ = [
    "AUDIO_QUALITY_NOTICE",
    "BaseMediaProcessor",
    "FFmpegMediaProcessor",
    "ImageInfo",
    "ImageProcessor",
    "MediaProbeResult",
    "ProcessCancelCheck",
    "ProcessProgressCallback",
    "ProcessorCapabilities",
    "STANDARD_AUDIO_BITRATES",
    "build_audio_conversion_options",
]
