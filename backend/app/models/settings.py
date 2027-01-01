"""Pydantic models for persistent application settings and organization preferences."""

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import (
    AudioOutputFormat,
    ImageOutputFormat,
    InstagramAuthMode,
    InstagramBrowser,
    LocaleOption,
    ThemeModeOption,
    VideoContainer,
)


class AppSettingsResponse(BaseModel):
    """Persisted server-side preferences synced across sessions."""

    theme_mode: ThemeModeOption = ThemeModeOption.DARK
    locale: LocaleOption = LocaleOption.EN
    default_video_container: VideoContainer | None = None
    default_video_quality: int | None = Field(default=None, ge=144, le=8640)
    default_audio_format: AudioOutputFormat | None = None
    default_audio_bitrate_kbps: int | None = Field(default=None, ge=32, le=512)
    default_image_format: ImageOutputFormat | None = None
    max_concurrent_downloads: int = Field(default=3, ge=1, le=10)
    organize_by_platform: bool = True
    organize_by_media_type: bool = False
    instagram_auth_mode: InstagramAuthMode = InstagramAuthMode.NONE
    instagram_cookies_file: str | None = None
    instagram_browser: InstagramBrowser | None = None
    instagram_has_session_id: bool = False
    download_dir_name: str = "downloads"
    history_persistence: str = "sqlite"
    updated_at: datetime


class AppSettingsUpdate(BaseModel):
    """Partial update payload for persistent user preferences."""

    theme_mode: ThemeModeOption | None = None
    locale: LocaleOption | None = None
    default_video_container: VideoContainer | None = None
    default_video_quality: int | None = Field(default=None, ge=144, le=8640)
    default_audio_format: AudioOutputFormat | None = None
    default_audio_bitrate_kbps: int | None = Field(default=None, ge=32, le=512)
    default_image_format: ImageOutputFormat | None = None
    max_concurrent_downloads: int | None = Field(default=None, ge=1, le=10)
    organize_by_platform: bool | None = None
    organize_by_media_type: bool | None = None
    instagram_auth_mode: InstagramAuthMode | None = None
    instagram_cookies_file: str | None = None
    instagram_browser: InstagramBrowser | None = None
    instagram_session_id: str | None = Field(default=None, repr=False)
    clear_instagram_session_id: bool = False
