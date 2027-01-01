"""Application configuration powered by Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the Social DX backend service."""

    model_config = SettingsConfigDict(
        env_prefix="SOCIAL_DX_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "NexFetch"
    app_version: str = "0.1.0"
    environment: Literal["development", "production", "test"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)

    download_dir: Path = Path("downloads")
    database_path: Path | None = None
    max_concurrent_downloads: int = Field(default=3, ge=1, le=10)
    max_download_history: int = Field(default=500, ge=10, le=10000)

    analyze_timeout_seconds: float = Field(default=30.0, gt=1.0, le=120.0)
    analyze_cache_ttl_seconds: float = Field(default=60.0, ge=0.0, le=3600.0)
    analyze_cache_maxsize: int = Field(default=64, ge=1, le=1000)
    download_socket_timeout_seconds: float = Field(default=30.0, gt=1.0, le=120.0)
    download_retries: int = Field(default=3, ge=0, le=10)

    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None
    media_process_timeout_seconds: float = Field(default=300.0, gt=1.0, le=3600.0)
    image_download_timeout_seconds: float = Field(default=30.0, gt=1.0, le=120.0)
    max_image_size_bytes: int = Field(default=50 * 1024 * 1024, ge=1024, le=500 * 1024 * 1024)

    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://localhost:8080",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:8080",
        ]
    )
    cors_origin_regex: str | None = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
    log_level: str = "INFO"

    # Optional shared secret for local desktop sidecar mode. When set, every /api/v1 request
    # except GET /health must carry a matching `X-Social-DX-Token` header. Leave unset for the
    # default developer/web workflow (fully backward compatible).
    api_token: str | None = Field(default=None, min_length=16, repr=False)

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        if normalized not in allowed:
            raise ValueError(f"log_level must be one of {sorted(allowed)}")
        return normalized

    @property
    def resolved_download_dir(self) -> Path:
        """Return the resolved absolute path of the configured download directory."""
        return self.download_dir.expanduser().resolve()

    @property
    def resolved_database_path(self) -> Path:
        """Return the resolved path of the SQLite database file."""
        if self.database_path is not None:
            return self.database_path.expanduser().resolve()
        if self.environment == "test":
            return (self.resolved_download_dir.parent / "social_dx.db").resolve()
        return (Path("data") / "social_dx.db").expanduser().resolve()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
