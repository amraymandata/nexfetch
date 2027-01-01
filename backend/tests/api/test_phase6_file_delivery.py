"""Phase 6 API and packaging tests for safe file delivery and entrypoint parsing."""

import asyncio
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.cli import parse_args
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
from app.extractors.base import BaseExtractor, ExtractorCapabilities
from app.extractors.youtube import YouTubeExtractor
from app.main import create_app
from app.models.analysis import AnalysisResult, ImageFormatOption, MediaMetadata
from app.models.download import DownloadedItemMeta
from app.models.enums import MediaType, Platform
from tests.conftest import StubYouTubeExtractor, build_sample_yt_info


class _SingleAndGalleryMockDownloader(BaseDownloader):
    def supports_platform(self, platform: Platform) -> bool:
        return platform in (Platform.YOUTUBE, Platform.INSTAGRAM)

    async def download(
        self,
        job: DownloadJob,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        await asyncio.sleep(0.01)
        if is_cancelled():
            raise asyncio.CancelledError()
        target_dir = resolve_job_output_directory(job)

        if len(job.image_items) > 1:
            g_dir = target_dir / "gallery"
            g_dir.mkdir(parents=True, exist_ok=True)
            items = []
            total = 0
            for idx, _item in enumerate(job.image_items):
                p = g_dir / f"slide_{idx + 1}.jpg"
                payload = f"slide-{idx}".encode()
                p.write_bytes(payload)
                total += len(payload)
                items.append(
                    DownloadedItemMeta(
                        index=idx,
                        filename=p.name,
                        relative_path=p.resolve().relative_to(job.output_dir.resolve()).as_posix(),
                        file_size=len(payload),
                        format="jpg",
                        media_type=MediaType.IMAGE,
                        status="completed",
                    )
                )
            return DownloadedFile(
                file_path=g_dir,
                filename=g_dir.name,
                file_size=total,
                output_format="jpg",
                items=tuple(items),
            )

        out = target_dir / f"{job.preferred_stem or job.title}.mp4"
        out.write_bytes(b"streamed-video-payload")
        on_progress(ProgressUpdate(downloaded_bytes=22, total_bytes=22, percentage=100.0))
        return DownloadedFile(
            file_path=out,
            filename=out.name,
            file_size=out.stat().st_size,
            output_format="mp4",
        )


class _StubGalleryExtractor(BaseExtractor):
    @property
    def capabilities(self) -> ExtractorCapabilities:
        return ExtractorCapabilities(
            platform=Platform.INSTAGRAM,
            display_name="Instagram",
            supported_media_types=(MediaType.IMAGE, MediaType.COLLECTION),
        )

    def supports_url(self, url: str) -> bool:
        return "instagram.com" in url

    async def analyze(self, url: str) -> AnalysisResult:
        return AnalysisResult(
            metadata=MediaMetadata(
                media_id="ig1",
                title="Carousel",
                platform=Platform.INSTAGRAM,
                media_type=MediaType.COLLECTION,
                webpage_url=url,
            ),
            image_formats=[
                ImageFormatOption(
                    format_id="i0",
                    ext="jpg",
                    index=0,
                    title="Zero",
                    url="https://cdn.example.com/0.jpg",
                ),
                ImageFormatOption(
                    format_id="i1",
                    ext="jpg",
                    index=1,
                    title="One",
                    url="https://cdn.example.com/1.jpg",
                ),
            ],
        )


def _poll_done(client: TestClient, download_id: str) -> dict:
    for _ in range(50):
        resp = client.get(f"/api/v1/downloads/{download_id}")
        data = resp.json()
        if data["status"] in ("completed", "failed", "cancelled"):
            return data
        time.sleep(0.02)
    raise AssertionError("Download did not finish")


def test_file_delivery_streams_single_file_and_gallery_item_with_cors(
    test_settings: Settings,
) -> None:
    analysis = YouTubeExtractor()._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    app = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis), _StubGalleryExtractor()],
        downloaders=[_SingleAndGalleryMockDownloader()],
    )

    with TestClient(app) as client:
        # 1. Single-file Web/remote attachment delivery + CORS expose-headers
        created = client.post(
            "/api/v1/downloads",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "filename": "WebSave"},
        ).json()
        _poll_done(client, created["id"])

        file_resp = client.get(
            f"/api/v1/downloads/{created['id']}/file",
            headers={"Origin": "http://localhost:5000"},
        )
        assert file_resp.status_code == 200
        assert file_resp.content == b"streamed-video-payload"
        assert "WebSave.mp4" in file_resp.headers["content-disposition"]
        assert "Content-Disposition" in file_resp.headers.get(
            "access-control-expose-headers", ""
        )

        # 2. Missing task -> 404
        assert client.get("/api/v1/downloads/missing-id/file").status_code == 404

        # 3. Gallery requires explicit item_index, and serves requested slide cleanly
        gal = client.post(
            "/api/v1/downloads",
            json={"url": "https://www.instagram.com/p/carousel/", "mode": "gallery"},
        ).json()
        _poll_done(client, gal["id"])

        assert client.get(f"/api/v1/downloads/{gal['id']}/file").status_code == 409
        slide1 = client.get(
            f"/api/v1/downloads/{gal['id']}/file", params={"item_index": 1}
        )
        assert slide1.status_code == 200
        assert slide1.content == b"slide-1"


def test_packaging_entrypoint_parses_cli_flags(tmp_path: Path) -> None:
    args = parse_args(
        [
            "--host",
            "127.0.0.1",
            "--port",
            "9123",
            "--download-dir",
            str(tmp_path / "dl"),
            "--database-path",
            str(tmp_path / "db.sqlite"),
        ]
    )
    assert args.host == "127.0.0.1"
    assert args.port == 9123
    assert str(tmp_path) in args.download_dir
    assert str(tmp_path) in args.database_path
