"""SQLAlchemy ORM models for persistent download tasks and application preferences."""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DownloadTaskRecord(Base):
    """Persisted representation of a Social DX download task and its job parameters."""

    __tablename__ = "download_tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    platform: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Serialized DownloadJob fields enabling retry/resume across backend restarts
    preferred_stem: Mapped[str | None] = mapped_column(String(160), nullable=True)
    format_id: Mapped[str] = mapped_column(String(128), nullable=False, default="best")
    audio_format_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_video_container: Mapped[str | None] = mapped_column(String(16), nullable=True)
    target_audio_format: Mapped[str | None] = mapped_column(String(16), nullable=True)
    target_audio_bitrate_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_image_format: Mapped[str | None] = mapped_column(String(16), nullable=True)
    image_items_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    video_codec: Mapped[str | None] = mapped_column(String(64), nullable=True)
    audio_codec: Mapped[str | None] = mapped_column(String(64), nullable=True)
    organize_by_platform: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    organize_by_media_type: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Lifecycle & output metadata
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="auto")
    output_format: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    progress_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    filename: Mapped[str | None] = mapped_column(String(260), nullable=True)
    relative_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    warnings_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False, default=_utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AppSettingsRecord(Base):
    """Single-row persisted runtime settings and user preferences."""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    theme_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="dark")
    locale: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    default_video_container: Mapped[str | None] = mapped_column(String(16), nullable=True)
    default_video_quality: Mapped[int | None] = mapped_column(Integer, nullable=True)
    default_audio_format: Mapped[str | None] = mapped_column(String(16), nullable=True)
    default_audio_bitrate_kbps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    default_image_format: Mapped[str | None] = mapped_column(String(16), nullable=True)
    max_concurrent_downloads: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    organize_by_platform: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    organize_by_media_type: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    instagram_auth_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="none")
    instagram_cookies_file: Mapped[str | None] = mapped_column(Text, nullable=True)
    instagram_browser: Mapped[str | None] = mapped_column(String(24), nullable=True)
    instagram_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
