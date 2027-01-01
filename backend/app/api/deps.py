"""FastAPI dependency providers pulling application services from app.state."""

from fastapi import Request

from app.core.config import Settings
from app.extractors.registry import ExtractorRegistry
from app.processors.base import BaseMediaProcessor
from app.services.download_service import DownloadService
from app.services.settings_service import SettingsService
from app.services.url_analyzer import URLAnalyzerService


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_extractor_registry(request: Request) -> ExtractorRegistry:
    return request.app.state.extractor_registry


def get_media_processor(request: Request) -> BaseMediaProcessor:
    return request.app.state.media_processor


def get_url_analyzer_service(request: Request) -> URLAnalyzerService:
    return request.app.state.url_analyzer_service


def get_download_service(request: Request) -> DownloadService:
    return request.app.state.download_service


def get_settings_service(request: Request) -> SettingsService:
    return request.app.state.settings_service
