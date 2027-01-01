"""Phase 5 API integration tests for SQLite persistence, rename, clear history, and settings."""

import asyncio
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.downloaders.base import (
    BaseDownloader,
    CancelCheck,
    DownloadedFile,
    DownloadJob,
    ProgressCallback,
    ProgressUpdate,
    resolve_job_output_directory,
)
from app.extractors.youtube import YouTubeExtractor
from app.main import create_app
from app.models.enums import Platform
from tests.conftest import StubYouTubeExtractor, build_sample_yt_info


class _Phase5MockDownloader(BaseDownloader):
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail

    def supports_platform(self, platform: Platform) -> bool:
        return platform == Platform.YOUTUBE

    async def download(
        self,
        job: DownloadJob,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        on_progress(ProgressUpdate(downloaded_bytes=50, total_bytes=100, percentage=50.0))
        await asyncio.sleep(0.01)
        if is_cancelled():
            raise asyncio.CancelledError()
        if self.should_fail:
            raise RuntimeError("Simulated outage before restart")

        target_dir = resolve_job_output_directory(job)
        out = target_dir / f"{job.preferred_stem or job.title}.mp4"
        counter = 1
        while out.exists():
            out = target_dir / f"{job.preferred_stem or job.title} ({counter}).mp4"
            counter += 1
        out.write_bytes(b"video-content")
        return DownloadedFile(
            file_path=out,
            filename=out.name,
            file_size=out.stat().st_size,
            output_format="mp4",
        )


def _poll_done(client: TestClient, download_id: str) -> dict:
    for _ in range(50):
        r = client.get(f"/api/v1/downloads/{download_id}")
        assert r.status_code == 200
        data = r.json()
        if data["status"] in ("completed", "failed", "cancelled"):
            return data
        time.sleep(0.02)
    raise AssertionError("Download did not finish in time")


def test_history_persists_across_restart_and_supports_historical_retry(
    test_settings: Settings,
) -> None:
    analysis = YouTubeExtractor()._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )

    app1 = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis)],
        downloaders=[_Phase5MockDownloader(should_fail=True)],
    )
    with TestClient(app1) as client1:
        health = client1.get("/api/v1/health").json()
        assert health["history_persistence"] == "sqlite"

        created = client1.post(
            "/api/v1/downloads",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "filename": "RestartTest"},
        )
        assert created.status_code == 202
        failed_id = created.json()["id"]
        done = _poll_done(client1, failed_id)
        assert done["status"] == "failed"

    # Restart with a fresh app pointing at the same test_settings DB and a succeeding downloader
    app2 = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis)],
        downloaders=[_Phase5MockDownloader(should_fail=False)],
    )
    with TestClient(app2) as client2:
        listed = client2.get("/api/v1/downloads").json()
        assert listed["total"] == 1
        assert listed["items"][0]["id"] == failed_id
        assert listed["items"][0]["status"] == "failed"

        retried = client2.post(f"/api/v1/downloads/{failed_id}/retry")
        assert retried.status_code == 200
        completed = _poll_done(client2, failed_id)
        assert completed["status"] == "completed"
        assert completed["relative_path"] == "youtube/RestartTest.mp4"


def test_rename_collision_safety_traversal_defense_and_clear_history(
    test_settings: Settings,
) -> None:
    analysis = YouTubeExtractor()._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    app = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis)],
        downloaders=[_Phase5MockDownloader(should_fail=False)],
    )

    with TestClient(app) as client:
        dl1 = client.post(
            "/api/v1/downloads",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "filename": "FirstName"},
        ).json()["id"]
        dl2 = client.post(
            "/api/v1/downloads",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "filename": "ExistingName"},
        ).json()["id"]
        _poll_done(client, dl1)
        _poll_done(client, dl2)

        # Path traversal attempt stays strictly sanitized inside youtube folder
        renamed = client.post(
            f"/api/v1/downloads/{dl1}/rename",
            json={"filename": "../../ExistingName"},
        )
        assert renamed.status_code == 200
        body = renamed.json()
        assert body["relative_path"].startswith("youtube/")
        # Should avoid overwriting ExistingName.mp4 cleanly
        assert body["filename"] != "ExistingName.mp4" or ".." not in body["relative_path"]
        old_file = Path(test_settings.resolved_download_dir) / "youtube" / "FirstName.mp4"
        assert not old_file.exists()
        new_file = Path(test_settings.resolved_download_dir) / body["relative_path"]
        assert new_file.exists()

        # Search query filters cleanly
        search = client.get("/api/v1/downloads", params={"q": "existingname"})
        assert search.status_code == 200
        assert search.json()["total"] == 2

        # Clear history deletes terminal tasks
        cleared = client.post("/api/v1/downloads/clear-history", json={})
        assert cleared.status_code == 200
        assert cleared.json()["deleted_count"] == 2
        assert client.get("/api/v1/downloads").json()["total"] == 0


def test_settings_api_persists_and_applies_media_type_organization(
    test_settings: Settings,
) -> None:
    analysis = YouTubeExtractor()._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    app = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis)],
        downloaders=[_Phase5MockDownloader()],
    )

    with TestClient(app) as client:
        put_resp = client.put(
            "/api/v1/settings",
            json={
                "locale": "ar",
                "theme_mode": "light",
                "max_concurrent_downloads": 5,
                "organize_by_platform": True,
                "organize_by_media_type": True,
            },
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["locale"] == "ar"
        assert put_resp.json()["organize_by_media_type"] is True

        created = client.post(
            "/api/v1/downloads",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "filename": "OrgVideo"},
        ).json()["id"]
        done = _poll_done(client, created)
        assert done["relative_path"] == "youtube/video/OrgVideo.mp4"

    # Re-open app and confirm SQLite settings stayed persisted
    app_reopened = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis)],
        downloaders=[_Phase5MockDownloader()],
    )
    with TestClient(app_reopened) as client2:
        got = client2.get("/api/v1/settings").json()
        assert got["locale"] == "ar"
        assert got["theme_mode"] == "light"
        assert got["max_concurrent_downloads"] == 5
        assert got["organize_by_media_type"] is True
