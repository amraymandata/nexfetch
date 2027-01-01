"""Phase 7 tests: analysis TTL cache, security headers, health diagnostics, and doctor CLI."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import Settings
from app.core.exceptions import ExtractionError
from app.database import check_db_connection, create_sqlite_engine, init_db
from app.doctor import run_preflight
from app.extractors.base import BaseExtractor, ExtractorCapabilities
from app.extractors.registry import ExtractorRegistry
from app.extractors.youtube import YouTubeExtractor
from app.main import create_app
from app.models.analysis import AnalysisResult
from app.models.enums import MediaType, Platform
from app.services.url_analyzer import URLAnalyzerService
from tests.conftest import build_sample_yt_info


class _CountingYouTubeExtractor(BaseExtractor):
    def __init__(self, result: AnalysisResult, *, fail_next: bool = False) -> None:
        self._result = result
        self._matcher = YouTubeExtractor()
        self.calls = 0
        self.fail_next = fail_next

    @property
    def capabilities(self) -> ExtractorCapabilities:
        return ExtractorCapabilities(
            platform=Platform.YOUTUBE,
            display_name="YouTube",
            supported_media_types=(MediaType.VIDEO, MediaType.AUDIO),
        )

    def supports_url(self, url: str) -> bool:
        return self._matcher.supports_url(url)

    async def analyze(self, url: str) -> AnalysisResult:
        self.calls += 1
        if self.fail_next:
            raise ExtractionError("Transient error")
        return self._result


@pytest.mark.asyncio
async def test_url_analyzer_cache_ttl_eviction_and_error_bypass() -> None:
    now = 100.0
    sample = YouTubeExtractor()._build_analysis_result(
        build_sample_yt_info(video_id="cache1"),
        fallback_url="https://www.youtube.com/watch?v=cache1",
    )
    extractor = _CountingYouTubeExtractor(sample, fail_next=True)
    registry = ExtractorRegistry([extractor])
    service = URLAnalyzerService(
        registry,
        cache_ttl_seconds=30.0,
        cache_maxsize=2,
        clock=lambda: now,
    )

    # Errors are never cached
    with pytest.raises(ExtractionError):
        await service.analyze("https://www.youtube.com/watch?v=cache1")
    assert extractor.calls == 1

    # Next call succeeds and populates cache
    extractor.fail_next = False
    first = await service.analyze("https://www.youtube.com/watch?v=cache1")
    second = await service.analyze("https://www.youtube.com/watch?v=cache1")
    assert extractor.calls == 2
    assert first.metadata.title == second.metadata.title

    # Cache hit returns defensive deep copy
    first.metadata.title = "Mutated Copy"
    third = await service.analyze("https://www.youtube.com/watch?v=cache1")
    assert third.metadata.title == "Sample Test Video"
    assert extractor.calls == 2

    # TTL expiration triggers fresh extraction
    now += 31.0
    await service.analyze("https://www.youtube.com/watch?v=cache1")
    assert extractor.calls == 3

    # LRU eviction respects cache_maxsize=2
    await service.analyze("https://www.youtube.com/watch?v=cache2")
    await service.analyze("https://www.youtube.com/watch?v=cache3")
    assert extractor.calls == 5
    await service.analyze("https://www.youtube.com/watch?v=cache1")
    assert extractor.calls == 6


def test_security_headers_and_health_diagnostics(test_settings: Settings) -> None:
    app = create_app(test_settings, extractors=[YouTubeExtractor()], downloaders=[])
    with TestClient(app) as client:
        resp = client.get("/api/v1/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database_ok"] is True
    assert body["download_dir_writable"] is True
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["cache-control"] == "no-store"


def test_sqlite_pragmas_and_preflight_doctor(tmp_path: Path) -> None:
    settings = Settings(
        environment="test",
        download_dir=tmp_path / "downloads",
        database_path=tmp_path / "doctor.db",
    )
    engine = create_sqlite_engine(settings.resolved_database_path)
    init_db(engine)
    try:
        assert check_db_connection(engine) is True
        with engine.connect() as conn:
            busy_timeout = conn.execute(text("PRAGMA busy_timeout")).scalar()
            assert busy_timeout == 5000
    finally:
        engine.dispose()

    checks = run_preflight(settings)
    by_name = {c.name: c for c in checks}
    assert by_name["python_version"].status == "pass"
    assert by_name["python_dependencies"].status == "pass"
    assert by_name["download_dir"].status == "pass"
    assert by_name["sqlite_database"].status == "pass"

    prod_debug = Settings(
        environment="production",
        debug=True,
        download_dir=tmp_path / "dl2",
        database_path=tmp_path / "doctor2.db",
    )
    prod_checks = {c.name: c for c in run_preflight(prod_debug)}
    assert prod_checks["production_debug"].status == "warn"
