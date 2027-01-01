"""Health check, runtime capability, and platform support endpoints."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_app_settings, get_extractor_registry, get_media_processor
from app.core.config import Settings
from app.database import check_db_connection
from app.extractors.registry import ExtractorRegistry
from app.models.download import PlatformsResponse
from app.models.enums import ImageOutputFormat
from app.processors.base import BaseMediaProcessor

router = APIRouter(tags=["System"])


def _serialize_capabilities(media_processor: BaseMediaProcessor) -> dict[str, Any]:
    caps = media_processor.get_capabilities()
    return {
        "ffmpeg_available": caps.ffmpeg_available,
        "ffprobe_available": caps.ffprobe_available,
        "ffmpeg_version": caps.ffmpeg_version,
        "supported_video_containers": [c.value for c in caps.supported_video_containers],
        "supported_audio_formats": [a.value for a in caps.supported_audio_formats],
        "supported_image_formats": [fmt.value for fmt in ImageOutputFormat],
    }


@router.get("/health", summary="Service health check")
async def health_check(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    media_processor: Annotated[BaseMediaProcessor, Depends(get_media_processor)],
) -> dict[str, Any]:
    """Return service readiness metadata, DB connectivity, and processing capabilities."""
    db_engine = getattr(request.app.state, "db_engine", None)
    database_ok = check_db_connection(db_engine) if db_engine is not None else True
    dl_dir = settings.resolved_download_dir
    download_dir_writable = dl_dir.exists() and dl_dir.is_dir()
    overall_status = "ok" if (database_ok and download_dir_writable) else "degraded"

    return {
        "status": overall_status,
        "app": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
        "history_persistence": "sqlite",
        "database_ok": database_ok,
        "download_dir_writable": download_dir_writable,
        "capabilities": _serialize_capabilities(media_processor),
    }


@router.get("/capabilities", summary="Runtime media processing capabilities")
async def get_capabilities(
    media_processor: Annotated[BaseMediaProcessor, Depends(get_media_processor)],
) -> dict[str, Any]:
    """Return truthful FFmpeg, FFprobe, video container, audio, and image capabilities."""
    return _serialize_capabilities(media_processor)


@router.get(
    "/platforms",
    response_model=PlatformsResponse,
    summary="List platform support capabilities",
)
async def list_platforms(
    registry: Annotated[ExtractorRegistry, Depends(get_extractor_registry)],
) -> PlatformsResponse:
    """Return truthful implementation status for each target social platform."""
    return PlatformsResponse(
        supported_platforms=registry.supported_platforms,
        platforms=registry.list_capabilities(),
    )
