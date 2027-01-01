"""URL analyzer service: validates input, detects platform, caches metadata briefly."""

import time
from collections import OrderedDict
from collections.abc import Callable

from app.core.security import validate_and_sanitize_url
from app.extractors.registry import ExtractorRegistry
from app.models.analysis import AnalysisResult


class URLAnalyzerService:
    """Coordinates URL validation, platform routing, and short-lived analysis caching."""

    def __init__(
        self,
        registry: ExtractorRegistry,
        *,
        cache_ttl_seconds: float = 60.0,
        cache_maxsize: int = 64,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._registry = registry
        self._cache_ttl_seconds = max(0.0, cache_ttl_seconds)
        self._cache_maxsize = max(1, cache_maxsize)
        self._clock = clock or time.monotonic
        self._cache: OrderedDict[str, tuple[float, AnalysisResult]] = OrderedDict()

    def clear_cache(self) -> None:
        """Flush cached URL analysis entries."""
        self._cache.clear()

    def _get_cached(self, key: str) -> AnalysisResult | None:
        if self._cache_ttl_seconds <= 0:
            return None
        entry = self._cache.get(key)
        if entry is None:
            return None
        expires_at, result = entry
        if self._clock() >= expires_at:
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return result.model_copy(deep=True)

    def _store_cached(self, key: str, result: AnalysisResult) -> None:
        if self._cache_ttl_seconds <= 0:
            return
        now = self._clock()
        self._cache[key] = (now + self._cache_ttl_seconds, result.model_copy(deep=True))
        self._cache.move_to_end(key)
        while len(self._cache) > self._cache_maxsize:
            self._cache.popitem(last=False)

    async def analyze(self, raw_url: str) -> AnalysisResult:
        """Validate a URL, resolve its platform extractor, and extract metadata."""
        sanitized_url = validate_and_sanitize_url(raw_url)
        extractor = self._registry.resolve_extractor(sanitized_url)
        cached = self._get_cached(sanitized_url)
        if cached is not None:
            return cached

        result = await extractor.analyze(sanitized_url)
        self._store_cached(sanitized_url, result)
        return result
