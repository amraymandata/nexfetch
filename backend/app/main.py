"""FastAPI application factory, lifespan wiring, and global error handlers."""

import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.core.exceptions import SocialDXError
from app.core.logging import configure_logging
from app.database import (
    DownloadHistoryRepository,
    SettingsRepository,
    create_session_factory,
    create_sqlite_engine,
    init_db,
)
from app.downloaders.base import BaseDownloader
from app.downloaders.image_downloader import ImageDownloader
from app.downloaders.manager import DownloadManager
from app.downloaders.ytdlp_downloader import YtDlpDownloader
from app.extractors.base import BaseExtractor
from app.extractors.direct_image import DirectImageExtractor
from app.extractors.facebook import FacebookExtractor
from app.extractors.instagram import InstagramExtractor
from app.extractors.linkedin import LinkedInExtractor
from app.extractors.pinterest import PinterestExtractor
from app.extractors.registry import ExtractorRegistry
from app.extractors.snapchat import SnapchatExtractor
from app.extractors.tiktok import TikTokExtractor
from app.extractors.twitter import TwitterExtractor
from app.extractors.youtube import YouTubeExtractor
from app.processors.base import BaseMediaProcessor
from app.processors.ffmpeg import FFmpegMediaProcessor
from app.processors.image import ImageProcessor
from app.services.download_service import DownloadService
from app.services.settings_service import SettingsService
from app.services.url_analyzer import URLAnalyzerService

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    extractors: list[BaseExtractor] | None = None,
    downloaders: list[BaseDownloader] | None = None,
    media_processor: BaseMediaProcessor | None = None,
) -> FastAPI:
    """Build and configure a Social DX FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        download_dir = resolved_settings.resolved_download_dir
        download_dir.mkdir(parents=True, exist_ok=True)
        db_engine = create_sqlite_engine(resolved_settings.resolved_database_path)
        init_db(db_engine)
        session_factory = create_session_factory(db_engine)
        history_repo = DownloadHistoryRepository(session_factory, download_dir)
        settings_repo = SettingsRepository(
            session_factory,
            default_max_concurrent=resolved_settings.max_concurrent_downloads,
            download_dir_name=download_dir.name,
        )
        persisted_settings = settings_repo.get_settings()

        processor = media_processor or FFmpegMediaProcessor(
            ffmpeg_path=resolved_settings.ffmpeg_path,
            ffprobe_path=resolved_settings.ffprobe_path,
            timeout_seconds=resolved_settings.media_process_timeout_seconds,
        )
        await processor.initialize()
        image_processor = ImageProcessor()

        registry = ExtractorRegistry(
            extractors
            if extractors is not None
            else [
                YouTubeExtractor(
                    timeout_seconds=resolved_settings.analyze_timeout_seconds,
                    media_processor=processor,
                ),
                FacebookExtractor(
                    timeout_seconds=resolved_settings.analyze_timeout_seconds,
                    media_processor=processor,
                ),
                InstagramExtractor(
                    timeout_seconds=resolved_settings.analyze_timeout_seconds,
                    media_processor=processor,
                    auth_provider=settings_repo.get_instagram_auth_config,
                ),
                TikTokExtractor(
                    timeout_seconds=resolved_settings.analyze_timeout_seconds,
                    media_processor=processor,
                ),
                SnapchatExtractor(
                    timeout_seconds=resolved_settings.analyze_timeout_seconds,
                    media_processor=processor,
                ),
                TwitterExtractor(
                    timeout_seconds=resolved_settings.analyze_timeout_seconds,
                    media_processor=processor,
                ),
                PinterestExtractor(
                    timeout_seconds=resolved_settings.analyze_timeout_seconds,
                    media_processor=processor,
                ),
                LinkedInExtractor(
                    timeout_seconds=resolved_settings.analyze_timeout_seconds,
                    media_processor=processor,
                ),
                DirectImageExtractor(
                    timeout_seconds=resolved_settings.image_download_timeout_seconds,
                    max_image_size_bytes=resolved_settings.max_image_size_bytes,
                    image_processor=image_processor,
                ),
            ]
        )
        analyzer_service = URLAnalyzerService(
            registry=registry,
            cache_ttl_seconds=resolved_settings.analyze_cache_ttl_seconds,
            cache_maxsize=resolved_settings.analyze_cache_maxsize,
        )
        active_downloaders = (
            downloaders
            if downloaders is not None
            else [
                YtDlpDownloader(
                    socket_timeout_seconds=resolved_settings.download_socket_timeout_seconds,
                    retries=resolved_settings.download_retries,
                    media_processor=processor,
                    instagram_auth_provider=settings_repo.get_instagram_auth_config,
                ),
                ImageDownloader(
                    timeout_seconds=resolved_settings.image_download_timeout_seconds,
                    max_image_size_bytes=resolved_settings.max_image_size_bytes,
                    image_processor=image_processor,
                ),
            ]
        )
        download_manager = DownloadManager(
            download_dir=download_dir,
            downloaders=active_downloaders,
            max_concurrent_downloads=persisted_settings.max_concurrent_downloads,
            max_history=resolved_settings.max_download_history,
            history_repo=history_repo,
            settings_repo=settings_repo,
        )
        download_service = DownloadService(
            analyzer=analyzer_service,
            manager=download_manager,
            media_processor=processor,
        )
        settings_service = SettingsService(
            repository=settings_repo,
            download_manager=download_manager,
            url_analyzer=analyzer_service,
        )

        app.state.settings = resolved_settings
        app.state.db_engine = db_engine
        app.state.media_processor = processor
        app.state.extractor_registry = registry
        app.state.url_analyzer_service = analyzer_service
        app.state.download_manager = download_manager
        app.state.download_service = download_service
        app.state.settings_service = settings_service

        logger.info(
            "NexFetch local service started (env=%s, supported_platforms=%s, ffmpeg=%s, db=%s)",
            resolved_settings.environment,
            [p.value for p in registry.supported_platforms],
            processor.get_capabilities().ffmpeg_available,
            resolved_settings.resolved_database_path.name,
        )
        try:
            yield
        finally:
            await download_manager.shutdown()
            db_engine.dispose()
            logger.info("NexFetch local service shut down cleanly.")

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        description="NexFetch — Ultra-Fast Media Downloader",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_origin_regex=resolved_settings.cors_origin_regex,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )

    api_token = resolved_settings.api_token
    api_prefix = resolved_settings.api_v1_prefix.rstrip("/")
    token_exempt_paths = {f"{api_prefix}/health"}

    @app.middleware("http")
    async def _require_local_api_token(request: Request, call_next):
        """Enforce the optional desktop sidecar shared secret on API routes."""
        if (
            api_token
            and request.method != "OPTIONS"
            and request.url.path.startswith(f"{api_prefix}/")
            and request.url.path not in token_exempt_paths
        ):
            supplied = request.headers.get("x-social-dx-token", "")
            if not hmac.compare_digest(supplied.encode("utf-8"), api_token.encode("utf-8")):
                return JSONResponse(
                    status_code=401,
                    content={
                        "error": {
                            "code": "UNAUTHORIZED",
                            "message": "Missing or invalid local API token.",
                            "details": {},
                        }
                    },
                )
        return await call_next(request)

    @app.middleware("http")
    async def _add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(SocialDXError)
    async def _handle_domain_error(_request: Request, exc: SocialDXError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
            },
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled application error: %s", exc)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_SERVER_ERROR",
                    "message": "An unexpected internal error occurred.",
                    "details": {},
                }
            },
        )

    app.include_router(api_v1_router, prefix=resolved_settings.api_v1_prefix)
    return app


app = create_app()
