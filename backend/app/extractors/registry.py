"""Platform detection and extractor registry."""

import re
from urllib.parse import urlsplit

from app.core.exceptions import PlatformNotImplementedError, UnsupportedPlatformError
from app.extractors.base import BaseExtractor
from app.models.download import PlatformCapability
from app.models.enums import Platform, PlatformSupportStatus

_PLATFORM_DOMAINS: dict[Platform, tuple[str, ...]] = {
    Platform.YOUTUBE: ("youtube.com", "youtu.be", "youtube-nocookie.com"),
    Platform.FACEBOOK: ("facebook.com", "fb.watch", "fb.com"),
    Platform.INSTAGRAM: ("instagram.com", "instagr.am"),
    Platform.TIKTOK: ("tiktok.com",),
    Platform.SNAPCHAT: ("snapchat.com",),
    Platform.X: ("x.com", "twitter.com", "t.co"),
    Platform.PINTEREST: ("pinterest.com", "pin.it"),
    Platform.LINKEDIN: ("linkedin.com", "lnkd.in"),
}

_PINTEREST_HOST_RE = re.compile(
    r"^([a-z0-9-]+\.)?pinterest\.[a-z]{2,3}(\.[a-z]{2})?$",
    re.IGNORECASE,
)

_PLATFORM_DISPLAY_NAMES: dict[Platform, str] = {
    Platform.YOUTUBE: "YouTube",
    Platform.FACEBOOK: "Facebook",
    Platform.INSTAGRAM: "Instagram",
    Platform.TIKTOK: "TikTok",
    Platform.SNAPCHAT: "Snapchat",
    Platform.X: "X (Twitter)",
    Platform.PINTEREST: "Pinterest",
    Platform.LINKEDIN: "LinkedIn",
    Platform.DIRECT: "Direct Image & Public Galleries",
}


def host_matches_domain(hostname: str, domain: str) -> bool:
    """Return True if hostname exactly matches domain or is a subdomain of it."""
    normalized = hostname.lower().rstrip(".")
    return normalized == domain or normalized.endswith(f".{domain}")


def is_pinterest_host(hostname: str) -> bool:
    """Return True for pin.it and regional pinterest.* domains."""
    normalized = hostname.lower().rstrip(".")
    return host_matches_domain(normalized, "pin.it") or bool(_PINTEREST_HOST_RE.match(normalized))


class ExtractorRegistry:
    """Maps validated URLs to registered platform extractors."""

    def __init__(self, extractors: list[BaseExtractor] | None = None) -> None:
        self._extractors: dict[Platform, BaseExtractor] = {}
        for extractor in extractors or []:
            self.register(extractor)

    def register(self, extractor: BaseExtractor) -> None:
        """Register an extractor for its declared platform."""
        self._extractors[extractor.platform] = extractor

    def get(self, platform: Platform) -> BaseExtractor | None:
        """Return the registered extractor for a platform, if implemented."""
        return self._extractors.get(platform)

    @staticmethod
    def detect_platform(url: str) -> Platform | None:
        """Identify which known platform a URL belongs to, based on hostname."""
        hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
        if not hostname:
            return None

        for platform, domains in _PLATFORM_DOMAINS.items():
            if any(host_matches_domain(hostname, domain) for domain in domains):
                return platform
        if is_pinterest_host(hostname):
            return Platform.PINTEREST
        return None

    def resolve_extractor(self, url: str) -> BaseExtractor:
        """Find the implemented extractor handling the given URL, or raise a clear error."""
        for extractor in self._extractors.values():
            if extractor.supports_url(url):
                return extractor

        detected = self.detect_platform(url)
        if detected is not None:
            raise PlatformNotImplementedError(detected.value)

        raise UnsupportedPlatformError("The provided URL is not from a supported platform.")

    def list_capabilities(self) -> list[PlatformCapability]:
        """Return truthful capability records for every target platform."""
        capabilities: list[PlatformCapability] = []
        for platform in Platform:
            extractor = self._extractors.get(platform)
            if extractor is not None:
                caps = extractor.capabilities
                capabilities.append(
                    PlatformCapability(
                        platform=platform,
                        display_name=caps.display_name,
                        supported=True,
                        implemented=True,
                        status=caps.status,
                        media_types=list(caps.supported_media_types),
                        limitations=list(caps.limitations),
                        notes=caps.notes,
                    )
                )
            else:
                notes = (
                    "Direct image/gallery extractor is not registered."
                    if platform == Platform.DIRECT
                    else "Extractor not implemented yet."
                )
                capabilities.append(
                    PlatformCapability(
                        platform=platform,
                        display_name=_PLATFORM_DISPLAY_NAMES[platform],
                        supported=False,
                        implemented=False,
                        status=PlatformSupportStatus.PLANNED,
                        media_types=[],
                        limitations=[],
                        notes=notes,
                    )
                )
        return capabilities

    @property
    def supported_platforms(self) -> list[Platform]:
        """Return platforms that currently have an active extractor registered."""
        return list(self._extractors.keys())
