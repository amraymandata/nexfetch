"""Domain exception hierarchy and structured error codes for Social DX."""

from typing import Any


class SocialDXError(Exception):
    """Base exception for all Social DX domain errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "SOCIAL_DX_ERROR",
        status_code: int = 500,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}


class InvalidURLError(SocialDXError):
    """Raised when an input URL fails format or scheme validation."""

    def __init__(self, message: str = "Invalid or malformed URL.", **kwargs: Any) -> None:
        super().__init__(message, code="INVALID_URL", status_code=422, **kwargs)


class SecurityViolationError(SocialDXError):
    """Raised when an input violates URL/SSRF or path containment security rules."""

    def __init__(self, message: str = "Input rejected by security policy.", **kwargs: Any) -> None:
        super().__init__(message, code="SECURITY_VIOLATION", status_code=400, **kwargs)


class UnsupportedPlatformError(SocialDXError):
    """Raised when a URL does not match any supported social media platform."""

    def __init__(
        self,
        message: str = "URL does not belong to a supported platform.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="UNSUPPORTED_PLATFORM", status_code=422, **kwargs)


class PlatformNotImplementedError(SocialDXError):
    """Raised when a known platform is recognized but its extractor is not yet built."""

    def __init__(self, platform: str, **kwargs: Any) -> None:
        super().__init__(
            f"Platform '{platform}' is recognized, but its extractor is not implemented yet.",
            code="PLATFORM_NOT_IMPLEMENTED",
            status_code=501,
            details={"platform": platform, **(kwargs.pop("details", {}) or {})},
            **kwargs,
        )


class RestrictedContentError(SocialDXError):
    """Raised when content requires authorization, is private, age-gated, or geo-blocked."""

    def __init__(
        self,
        message: str = "Media is private, restricted, or requires authentication.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="RESTRICTED_CONTENT", status_code=403, **kwargs)


class DRMProtectedError(SocialDXError):
    """Raised when media is protected by DRM (never circumvented)."""

    def __init__(
        self,
        message: str = "Media is DRM-protected and cannot be downloaded.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="DRM_PROTECTED", status_code=403, **kwargs)


class MediaNotFoundError(SocialDXError):
    """Raised when the target media does not exist or has been removed."""

    def __init__(
        self,
        message: str = "Media was not found or is unavailable.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="MEDIA_NOT_FOUND", status_code=404, **kwargs)


class ExtractionError(SocialDXError):
    """Raised when upstream media extraction fails."""

    def __init__(
        self,
        message: str = "Failed to extract media information from source.",
        *,
        code: str = "EXTRACTION_ERROR",
        status_code: int = 502,
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code, **kwargs)


class RateLimitError(ExtractionError):
    """Raised when an upstream platform rate-limits requests."""

    def __init__(
        self,
        message: str = "Upstream platform rate-limited the request. Please retry later.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="RATE_LIMITED", status_code=429, **kwargs)


class NetworkError(ExtractionError):
    """Raised when upstream DNS or network connectivity fails."""

    def __init__(
        self,
        message: str = "Network failure while contacting upstream media source.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="NETWORK_ERROR", status_code=503, **kwargs)


class FormatNotAvailableError(SocialDXError):
    """Raised when the requested format ID does not exist or cannot be downloaded yet."""

    def __init__(
        self,
        message: str = "Requested media format is not available.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="FORMAT_NOT_AVAILABLE", status_code=400, **kwargs)


class MediaProcessingUnavailableError(SocialDXError):
    """Raised when a required media processing binary (FFmpeg/FFprobe) is unavailable."""

    def __init__(
        self,
        message: str = "Required media processor (FFmpeg/FFprobe) is not available on this host.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="MEDIA_PROCESSING_UNAVAILABLE", status_code=503, **kwargs)


class MediaProcessingError(SocialDXError):
    """Raised when FFmpeg, FFprobe, or image post-processing fails."""

    def __init__(
        self,
        message: str = "Media processing failed.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="MEDIA_PROCESSING_FAILED", status_code=500, **kwargs)


class ExtractionTimeoutError(SocialDXError):
    """Raised when metadata extraction exceeds the configured timeout."""

    def __init__(
        self,
        message: str = "Timed out while analyzing media URL.",
        **kwargs: Any,
    ) -> None:
        super().__init__(message, code="EXTRACTION_TIMEOUT", status_code=504, **kwargs)


class DownloadNotFoundError(SocialDXError):
    """Raised when a download task ID cannot be found."""

    def __init__(self, download_id: str) -> None:
        super().__init__(
            f"Download task '{download_id}' was not found.",
            code="DOWNLOAD_NOT_FOUND",
            status_code=404,
            details={"download_id": download_id},
        )


class DownloadStateError(SocialDXError):
    """Raised when a requested action is invalid for the task's current state."""

    def __init__(self, message: str, **kwargs: Any) -> None:
        super().__init__(message, code="INVALID_DOWNLOAD_STATE", status_code=409, **kwargs)


class DownloadExecutionError(SocialDXError):
    """Raised when a download execution fails unexpectedly."""

    def __init__(self, message: str = "Download failed.", **kwargs: Any) -> None:
        super().__init__(message, code="DOWNLOAD_FAILED", status_code=500, **kwargs)
