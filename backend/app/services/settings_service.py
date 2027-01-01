"""Service coordinating persisted application preferences and manager runtime state."""

from app.database.repositories import SettingsRepository
from app.downloaders.manager import DownloadManager
from app.models.settings import AppSettingsResponse, AppSettingsUpdate
from app.services.url_analyzer import URLAnalyzerService


class SettingsService:
    """High-level interface for reading and updating persisted application preferences."""

    def __init__(
        self,
        repository: SettingsRepository,
        download_manager: DownloadManager,
        url_analyzer: URLAnalyzerService | None = None,
    ) -> None:
        self._repository = repository
        self._download_manager = download_manager
        self._url_analyzer = url_analyzer

    def get_settings(self) -> AppSettingsResponse:
        """Return persisted preferences."""
        return self._repository.get_settings()

    def update_settings(self, payload: AppSettingsUpdate) -> AppSettingsResponse:
        """Persist updated preferences and apply dynamic manager settings immediately."""
        updated = self._repository.update_settings(payload)
        self._download_manager.set_max_concurrent_downloads(updated.max_concurrent_downloads)
        if self._url_analyzer is not None:
            self._url_analyzer.clear_cache()
        return updated
