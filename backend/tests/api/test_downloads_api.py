"""API integration tests for download queue endpoints."""

import asyncio
import time

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.downloaders.base import (
    BaseDownloader,
    CancelCheck,
    DownloadedFile,
    DownloadJob,
    ProgressCallback,
    ProgressUpdate,
)
from app.extractors.youtube import YouTubeExtractor
from app.main import create_app
from app.models.enums import Platform
from tests.conftest import StubYouTubeExtractor, build_sample_yt_info


class _APIMockDownloader(BaseDownloader):
    def __init__(self, *, fail_first: bool = False, delay: float = 0.02) -> None:
        self.fail_first = fail_first
        self.delay = delay
        self.calls = 0

    def supports_platform(self, platform: Platform) -> bool:
        return platform == Platform.YOUTUBE

    async def download(
        self,
        job: DownloadJob,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        self.calls += 1
        on_progress(ProgressUpdate(downloaded_bytes=100, total_bytes=200, percentage=50.0))
        for _ in range(5):
            if is_cancelled():
                raise asyncio.CancelledError()
            await asyncio.sleep(self.delay)

        if self.fail_first and self.calls == 1:
            raise RuntimeError("Transient network drop")

        target_dir = job.output_dir / job.platform.value
        target_dir.mkdir(parents=True, exist_ok=True)
        out = target_dir / f"{job.preferred_stem or job.title}.mp4"
        out.write_bytes(b"real-video-bytes")
        return DownloadedFile(file_path=out, filename=out.name, file_size=out.stat().st_size)


def _poll_until_done(client: TestClient, download_id: str) -> dict:
    for _ in range(50):
        resp = client.get(f"/api/v1/downloads/{download_id}")
        assert resp.status_code == 200
        body = resp.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.02)
    raise AssertionError("Download task did not finish in time")


def test_download_lifecycle_create_poll_retry_and_delete(test_settings: Settings) -> None:
    analysis = YouTubeExtractor()._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    app = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis)],
        downloaders=[_APIMockDownloader(fail_first=True, delay=0.01)],
    )

    with TestClient(app) as client:
        # Invalid format rejected before queuing
        bad_fmt = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "format_id": "9999",
            },
        )
        assert bad_fmt.status_code == 400
        assert bad_fmt.json()["error"]["code"] == "FORMAT_NOT_AVAILABLE"

        # Queue valid download (defaults to best progressive format "22")
        created = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "filename": "Custom Title",
            },
        )
        assert created.status_code == 202
        task = created.json()
        assert task["format_id"] == "22"

        # First run fails
        failed = _poll_until_done(client, task["id"])
        assert failed["status"] == "failed"

        # Retry succeeds
        retried = client.post(f"/api/v1/downloads/{task['id']}/retry")
        assert retried.status_code == 200
        completed = _poll_until_done(client, task["id"])
        assert completed["status"] == "completed"
        assert completed["filename"] == "Custom Title.mp4"
        assert completed["relative_path"] == "youtube/Custom Title.mp4"
        assert str(test_settings.download_dir) not in completed["relative_path"]

        # List tasks
        listed = client.get("/api/v1/downloads?status=completed")
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        # Delete history entry
        deleted = client.delete(f"/api/v1/downloads/{task['id']}")
        assert deleted.status_code == 204
        assert client.get(f"/api/v1/downloads/{task['id']}").status_code == 404


def test_download_cancel_via_api(test_settings: Settings) -> None:
    analysis = YouTubeExtractor()._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    app = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis)],
        downloaders=[_APIMockDownloader(delay=0.05)],
    )

    with TestClient(app) as client:
        created = client.post(
            "/api/v1/downloads",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "format_id": "18"},
        )
        assert created.status_code == 202
        download_id = created.json()["id"]

        cancel_resp = client.post(f"/api/v1/downloads/{download_id}/cancel")
        assert cancel_resp.status_code == 200

        final_state = _poll_until_done(client, download_id)
        assert final_state["status"] == "cancelled"
