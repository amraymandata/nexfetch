"""API tests for health and platform capability endpoints."""

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.extractors.youtube import YouTubeExtractor
from app.main import create_app


def test_health_endpoint(test_settings: Settings) -> None:
    app = create_app(test_settings, extractors=[YouTubeExtractor()], downloaders=[])
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "NexFetch"
    assert body["version"] == "0.1.0"


def test_platforms_endpoint_only_claims_implemented_platforms(test_settings: Settings) -> None:
    app = create_app(test_settings, extractors=[YouTubeExtractor()], downloaders=[])
    with TestClient(app) as client:
        response = client.get("/api/v1/platforms")

    assert response.status_code == 200
    body = response.json()
    assert body["supported_platforms"] == ["youtube"]

    by_name = {item["platform"]: item for item in body["platforms"]}
    assert by_name["youtube"]["supported"] is True
    assert by_name["youtube"]["implemented"] is True

    for unimplemented in (
        "facebook",
        "instagram",
        "tiktok",
        "snapchat",
        "x",
        "pinterest",
        "linkedin",
    ):
        assert by_name[unimplemented]["supported"] is False
        assert by_name[unimplemented]["implemented"] is False
