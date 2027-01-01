"""API integration tests for POST /api/v1/analyze."""

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import DRMProtectedError, RestrictedContentError
from app.extractors.youtube import YouTubeExtractor
from app.main import create_app
from tests.conftest import StubYouTubeExtractor, build_sample_yt_info


def test_analyze_valid_youtube_url_returns_metadata_and_formats(test_settings: Settings) -> None:
    analysis = YouTubeExtractor()._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    app = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis)],
        downloaders=[],
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/analyze",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
        )

    assert response.status_code == 200
    data = response.json()
    assert data["metadata"]["platform"] == "youtube"
    assert data["metadata"]["title"] == "Sample Test Video"
    assert [r["height"] for r in data["available_resolutions"]] == [2160, 1080, 720, 360]
    assert len(data["video_formats"]) == 4
    assert len(data["audio_formats"]) == 2


def test_analyze_rejects_unimplemented_platform_with_501(test_settings: Settings) -> None:
    app = create_app(test_settings, extractors=[YouTubeExtractor()], downloaders=[])
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/analyze",
            json={"url": "https://www.tiktok.com/@socialdx/video/123456"},
        )

    assert response.status_code == 501
    assert response.json()["error"]["code"] == "PLATFORM_NOT_IMPLEMENTED"


def test_analyze_rejects_invalid_and_ssrf_urls(test_settings: Settings) -> None:
    app = create_app(test_settings, extractors=[YouTubeExtractor()], downloaders=[])
    with TestClient(app) as client:
        bad = client.post("/api/v1/analyze", json={"url": "not-a-url"})
        ssrf = client.post("/api/v1/analyze", json={"url": "http://127.0.0.1:8000/watch"})

    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "INVALID_URL"
    assert ssrf.status_code == 400
    assert ssrf.json()["error"]["code"] == "SECURITY_VIOLATION"


def test_analyze_returns_403_for_restricted_and_drm_content(test_settings: Settings) -> None:
    for err, expected_code in (
        (RestrictedContentError(), "RESTRICTED_CONTENT"),
        (DRMProtectedError(), "DRM_PROTECTED"),
    ):
        app = create_app(
            test_settings,
            extractors=[StubYouTubeExtractor(err)],
            downloaders=[],
        )
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/analyze",
                json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
            )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == expected_code
