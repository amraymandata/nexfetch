"""Abstract extractor contract and capability metadata."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.models.analysis import AnalysisResult
from app.models.enums import MediaType, Platform, PlatformSupportStatus


@dataclass(frozen=True)
class ExtractorCapabilities:
    """Declares what a platform extractor supports and its limitations."""

    platform: Platform
    display_name: str
    supported_media_types: tuple[MediaType, ...] = field(default=(MediaType.VIDEO,))
    status: PlatformSupportStatus = PlatformSupportStatus.ACTIVE
    limitations: tuple[str, ...] = field(default=())
    notes: str | None = None


class BaseExtractor(ABC):
    """Interface implemented by every platform-specific media extractor."""

    @property
    @abstractmethod
    def capabilities(self) -> ExtractorCapabilities:
        """Return immutable metadata describing this extractor's capabilities."""

    @property
    def platform(self) -> Platform:
        """Return the platform identifier handled by this extractor."""
        return self.capabilities.platform

    @abstractmethod
    def supports_url(self, url: str) -> bool:
        """Return True if the normalized URL belongs to this extractor."""

    @abstractmethod
    async def analyze(self, url: str) -> AnalysisResult:
        """Extract metadata and actual available formats for the given URL."""
