"""Enumerations shared across extractors, downloaders, processors, services, and API schemas."""

from enum import StrEnum


class Platform(StrEnum):
    """Target social media platforms and generic direct media support."""

    YOUTUBE = "youtube"
    FACEBOOK = "facebook"
    INSTAGRAM = "instagram"
    TIKTOK = "tiktok"
    SNAPCHAT = "snapchat"
    X = "x"
    PINTEREST = "pinterest"
    LINKEDIN = "linkedin"
    DIRECT = "direct"


class PlatformSupportStatus(StrEnum):
    """Granular runtime support level reported for each platform."""

    ACTIVE = "active"
    PARTIAL = "partial"
    PLANNED = "planned"


class MediaType(StrEnum):
    """Categorized media content types."""

    VIDEO = "video"
    AUDIO = "audio"
    IMAGE = "image"
    COLLECTION = "collection"


class StreamType(StrEnum):
    """Classification of a media stream."""

    PROGRESSIVE = "progressive"
    VIDEO_ONLY = "video_only"
    AUDIO_ONLY = "audio_only"


class VideoContainer(StrEnum):
    """Supported video output containers."""

    MP4 = "mp4"
    WEBM = "webm"
    MKV = "mkv"


class AudioOutputFormat(StrEnum):
    """Supported audio output formats."""

    MP3 = "mp3"
    M4A = "m4a"
    WAV = "wav"
    FLAC = "flac"
    OPUS = "opus"


class ImageOutputFormat(StrEnum):
    """Supported image output formats."""

    JPG = "jpg"
    PNG = "png"
    WEBP = "webp"


class DownloadMode(StrEnum):
    """Requested download execution mode."""

    AUTO = "auto"
    VIDEO = "video"
    AUDIO = "audio"
    IMAGE = "image"
    GALLERY = "gallery"


class VideoDownloadMode(StrEnum):
    """Available video download strategies for an analyzed media item."""

    PROGRESSIVE = "progressive"
    VIDEO_ONLY = "video_only"
    MERGED = "merged"


class DownloadStatus(StrEnum):
    """Lifecycle states of a download task."""

    QUEUED = "queued"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ThemeModeOption(StrEnum):
    """UI theme preference persisted across sessions."""

    DARK = "dark"
    LIGHT = "light"
    SYSTEM = "system"


class LocaleOption(StrEnum):
    """Supported application interface locales."""

    EN = "en"
    AR = "ar"


class InstagramAuthMode(StrEnum):
    """Optional authentication strategies for Instagram extraction retries."""

    NONE = "none"
    COOKIES_FILE = "cookies_file"
    BROWSER = "browser"
    SESSION_ID = "session_id"


class InstagramBrowser(StrEnum):
    """Supported browsers for optional local cookie extraction."""

    CHROME = "chrome"
    EDGE = "edge"
    FIREFOX = "firefox"
    BRAVE = "brave"
