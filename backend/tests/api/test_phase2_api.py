"""API integration tests for Phase 2 capabilities, merging, audio conversion, and images."""

import io
import time
from typing import Any

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.downloaders.image_downloader import ImageDownloader
from app.downloaders.ytdlp_downloader import YtDlpDownloader
from app.extractors.direct_image import DirectImageExtractor
from app.extractors.youtube import YouTubeExtractor
from app.main import create_app
from tests.conftest import StubYouTubeExtractor, build_sample_yt_info
from tests.unit.test_phase2_video_audio import StubMediaProcessor, _MockStreamYdl


def _make_png() -> bytes:
    img = Image.new("RGB", (20, 20), (10, 20, 30))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _poll_done(client: TestClient, download_id: str) -> dict[str, Any]:
    for _ in range(250):
        res = client.get(f"/api/v1/downloads/{download_id}")
        assert res.status_code == 200
        body = res.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.02)
    raise AssertionError("Download task did not complete in time")


def test_capabilities_endpoint_and_health_capabilities(test_settings: Settings) -> None:
    processor = StubMediaProcessor(available=True)
    app = create_app(
        test_settings,
        extractors=[YouTubeExtractor(media_processor=processor)],
        downloaders=[],
        media_processor=processor,
    )
    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        caps = client.get("/api/v1/capabilities")

    assert health.status_code == 200
    assert health.json()["capabilities"]["ffmpeg_available"] is True
    assert caps.status_code == 200
    assert caps.json()["supported_video_containers"] == ["mp4", "webm", "mkv"]
    assert "mp3" in caps.json()["supported_audio_formats"]
    assert caps.json()["supported_image_formats"] == ["jpg", "png", "webp"]


def test_api_adaptive_merge_and_audio_transcode(test_settings: Settings) -> None:
    processor = StubMediaProcessor(available=True)
    analysis = YouTubeExtractor(media_processor=processor)._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    downloader = YtDlpDownloader(
        ydl_factory=lambda opts: _MockStreamYdl(opts),
        media_processor=processor,
    )
    app = create_app(
        test_settings,
        extractors=[StubYouTubeExtractor(analysis)],
        downloaders=[downloader],
        media_processor=processor,
    )

    with TestClient(app) as client:
        # 1. Analyze shows Phase 2 conversion options & notice
        analyze_res = client.post(
            "/api/v1/analyze",
            json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
        )
        assert analyze_res.status_code == 200
        analyze_data = analyze_res.json()
        assert "merged" in analyze_data["video_download_modes"]
        assert analyze_data["audio_quality_notice"] is not None

        # 2. Request 1080p MKV merge
        merge_req = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "resolution_height": 1080,
                "video_container": "mkv",
                "filename": "HD Merge",
            },
        )
        assert merge_req.status_code == 202
        merged_done = _poll_done(client, merge_req.json()["id"])
        assert merged_done["status"] == "completed"
        assert merged_done["filename"] == "HD Merge.mkv"
        assert merged_done["output_format"] == "mkv"

        # 3. Request MP3 128 kbps audio extraction
        audio_req = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "mode": "audio",
                "audio_output_format": "mp3",
                "audio_bitrate_kbps": 128,
                "filename": "Audio Clip",
            },
        )
        assert audio_req.status_code == 202
        audio_done = _poll_done(client, audio_req.json()["id"])
        assert audio_done["status"] == "completed"
        assert audio_done["filename"] == "Audio Clip.mp3"
        assert audio_done["output_format"] == "mp3"

        # 4. Reject inflated 320 kbps audio request on 160 kbps source
        bad_bitrate = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "mode": "audio",
                "audio_output_format": "mp3",
                "audio_bitrate_kbps": 320,
            },
        )
        assert bad_bitrate.status_code == 400
        assert bad_bitrate.json()["error"]["code"] == "FORMAT_NOT_AVAILABLE"


def test_api_direct_image_and_gallery_download(test_settings: Settings) -> None:
    png_bytes = _make_png()

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "image/png", "content-length": str(len(png_bytes))},
            content=png_bytes,
        )

    transport = httpx.MockTransport(_handler)

    def _http_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=transport, follow_redirects=False)

    class _FakeGalleryJob:
        def __init__(self, _url: str) -> None:
            self.exception = None
            self.data_urls = [
                "https://img.example.com/a.png",
                "https://img.example.com/b.png",
            ]
            self.data_meta = [
                {"extension": "png", "gallery_title": "Design Pack"},
                {"extension": "png"},
            ]

        def run(self) -> None:
            return None

    img_extractor = DirectImageExtractor(
        http_client_factory=_http_factory,
        gallery_finder=lambda u: object() if "gallery" in u else None,
        gallery_job_factory=_FakeGalleryJob,
    )
    img_downloader = ImageDownloader(http_client_factory=_http_factory)

    app = create_app(
        test_settings,
        extractors=[YouTubeExtractor(), img_extractor],
        downloaders=[img_downloader],
    )

    with TestClient(app) as client:
        # Single direct image converted to WEBP
        dl_single = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://cdn.example.com/banner.png",
                "image_format": "webp",
                "filename": "Banner",
            },
        )
        assert dl_single.status_code == 202
        done_single = _poll_done(client, dl_single.json()["id"])
        assert done_single["status"] == "completed"
        assert done_single["filename"] == "Banner.webp"
        assert done_single["relative_path"] == "direct/Banner.webp"

        # Multi-image gallery converted to JPG
        dl_gallery = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://gallery.example.com/set1",
                "image_format": "jpg",
            },
        )
        assert dl_gallery.status_code == 202
        done_gallery = _poll_done(client, dl_gallery.json()["id"])
        assert done_gallery["status"] == "completed"
        assert done_gallery["file_count"] == 2
        assert len(done_gallery["items"]) == 2
        assert all(item["format"] == "jpg" for item in done_gallery["items"])

        # Select subset image_ids from gallery
        dl_subset = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://gallery.example.com/set1",
                "image_ids": ["img_1"],
                "image_format": "png",
                "filename": "Second Only",
            },
        )
        assert dl_subset.status_code == 202
        done_subset = _poll_done(client, dl_subset.json()["id"])
        assert done_subset["status"] == "completed"
        assert done_subset["file_count"] == 1
        assert done_subset["filename"] == "Second Only.png"

        # Unknown image_id rejected cleanly
        bad_img_id = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://gallery.example.com/set1",
                "image_ids": ["img_999"],
            },
        )
        assert bad_img_id.status_code == 400
        assert bad_img_id.json()["error"]["code"] == "FORMAT_NOT_AVAILABLE"
