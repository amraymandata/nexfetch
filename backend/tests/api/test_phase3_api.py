"""End-to-end Phase 3 API integration tests across all 5 newly added social platforms."""

import time
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.downloaders.image_downloader import ImageDownloader
from app.downloaders.ytdlp_downloader import YtDlpDownloader
from app.extractors.direct_image import DirectImageExtractor
from app.extractors.facebook import FacebookExtractor
from app.extractors.instagram import InstagramExtractor
from app.extractors.snapchat import SnapchatExtractor
from app.extractors.tiktok import TikTokExtractor
from app.extractors.twitter import TwitterExtractor
from app.extractors.youtube import YouTubeExtractor
from app.main import create_app
from tests.unit.test_image_pipeline import _make_png_bytes
from tests.unit.test_phase2_video_audio import StubMediaProcessor, _MockStreamYdl


def _poll_done(client: TestClient, download_id: str) -> dict[str, Any]:
    for _ in range(250):
        resp = client.get(f"/api/v1/downloads/{download_id}")
        assert resp.status_code == 200
        body = resp.json()
        if body["status"] in ("completed", "failed", "cancelled"):
            return body
        time.sleep(0.02)
    raise AssertionError("Download task did not reach terminal state in time")


def test_default_app_platforms_reports_all_phase3_capabilities(test_settings: Settings) -> None:
    app = create_app(test_settings, media_processor=StubMediaProcessor(available=True))
    with TestClient(app) as client:
        res = client.get("/api/v1/platforms")

    assert res.status_code == 200
    body = res.json()
    supported = set(body["supported_platforms"])
    assert supported == {
        "youtube",
        "facebook",
        "instagram",
        "tiktok",
        "snapchat",
        "x",
        "pinterest",
        "linkedin",
        "direct",
    }

    by_platform = {p["platform"]: p for p in body["platforms"]}
    for active in (
        "youtube",
        "facebook",
        "instagram",
        "tiktok",
        "x",
        "pinterest",
        "linkedin",
        "direct",
    ):
        assert by_platform[active]["supported"] is True
        assert by_platform[active]["status"] == "active"

    assert by_platform["snapchat"]["supported"] is True
    assert by_platform["snapchat"]["status"] == "partial"
    assert by_platform["snapchat"]["limitations"]


def test_phase3_platforms_end_to_end_analyze_and_download_pipeline(
    test_settings: Settings,
) -> None:
    processor = StubMediaProcessor(available=True)
    png_bytes = _make_png_bytes(24, 24, rgba=False)

    def _http_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://vm.tiktok.com/ZMshort/":
            return httpx.Response(
                302, headers={"location": "https://www.tiktok.com/@creator/video/777"}
            )
        return httpx.Response(
            200,
            headers={"content-type": "image/png", "content-length": str(len(png_bytes))},
            content=png_bytes,
        )

    transport = httpx.MockTransport(_http_handler)

    def _http_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=transport, follow_redirects=False)

    class _PlatformMockYdl:
        def __init__(self, opts: dict[str, Any]) -> None:
            self.opts = opts

        def __enter__(self) -> "_PlatformMockYdl":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
            assert download is False
            if "facebook.com" in url:
                return {
                    "id": "fb1",
                    "title": "FB Video",
                    "uploader": "FB Page",
                    "duration": 20.0,
                    "webpage_url": url,
                    "formats": [
                        {
                            "format_id": "fb_720",
                            "ext": "mp4",
                            "width": 1280,
                            "height": 720,
                            "vcodec": "avc1",
                            "acodec": "mp4a",
                        }
                    ],
                }
            if "tiktok.com" in url:
                return {
                    "id": "tt777",
                    "title": "TikTok Clip",
                    "uploader": "TT User",
                    "duration": 15.0,
                    "webpage_url": url,
                    "formats": [
                        {
                            "format_id": "tt_1080",
                            "ext": "mp4",
                            "width": 1080,
                            "height": 1920,
                            "vcodec": "h264",
                            "acodec": "aac",
                        },
                        {
                            "format_id": "tt_a",
                            "ext": "m4a",
                            "vcodec": "none",
                            "acodec": "aac",
                            "abr": 128.0,
                        },
                    ],
                }
            if "snapchat.com" in url:
                return {
                    "id": "snap1",
                    "title": "Snap Spotlight",
                    "uploader": "Snap Creator",
                    "duration": 10.0,
                    "webpage_url": url,
                    "formats": [
                        {
                            "format_id": "snap_mp4",
                            "ext": "mp4",
                            "width": 720,
                            "height": 1280,
                            "vcodec": "h264",
                            "acodec": "aac",
                        }
                    ],
                }
            return {
                "id": "x1",
                "title": "X Video",
                "uploader": "X User",
                "duration": 12.0,
                "webpage_url": url,
                "formats": [
                    {
                        "format_id": "x_720",
                        "ext": "mp4",
                        "width": 1280,
                        "height": 720,
                        "vcodec": "avc1",
                        "acodec": "mp4a",
                    }
                ],
            }

    class _IgCarouselJob:
        def __init__(self, _url: str) -> None:
            self.exception = None
            self.data_urls = [
                "https://cdn.instagram.com/slide1.png",
                "https://cdn.instagram.com/slide2.png",
            ]
            self.data_meta = [
                {"extension": "png", "filename": "cover", "username": "ig_user"},
                {"extension": "png", "filename": "detail"},
            ]
            self.data_post = [{"description": "IG Carousel"}]

        def run(self) -> None:
            return None

    extractors = [
        YouTubeExtractor(media_processor=processor),
        FacebookExtractor(
            ydl_factory=lambda opts: _PlatformMockYdl(opts),
            media_processor=processor,
        ),
        InstagramExtractor(
            gallery_job_factory=_IgCarouselJob,
            media_processor=processor,
        ),
        TikTokExtractor(
            ydl_factory=lambda opts: _PlatformMockYdl(opts),
            http_client_factory=_http_factory,
            media_processor=processor,
        ),
        SnapchatExtractor(
            ydl_factory=lambda opts: _PlatformMockYdl(opts),
            media_processor=processor,
        ),
        TwitterExtractor(
            ydl_factory=lambda opts: _PlatformMockYdl(opts),
            media_processor=processor,
        ),
        DirectImageExtractor(http_client_factory=_http_factory),
    ]
    downloaders = [
        YtDlpDownloader(
            ydl_factory=lambda opts: _MockStreamYdl(opts),
            media_processor=processor,
        ),
        ImageDownloader(http_client_factory=_http_factory),
    ]
    app = create_app(
        test_settings,
        extractors=extractors,
        downloaders=downloaders,
        media_processor=processor,
    )

    with TestClient(app) as client:
        # 1. Facebook video download
        fb_dl = client.post(
            "/api/v1/downloads",
            json={"url": "https://www.facebook.com/watch/?v=fb1"},
        )
        assert fb_dl.status_code == 202
        fb_done = _poll_done(client, fb_dl.json()["id"])
        assert fb_done["status"] == "completed"
        assert fb_done["relative_path"].startswith("facebook/")

        # 2. Instagram ordered carousel converted to JPG
        ig_dl = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://www.instagram.com/p/C9post/",
                "image_format": "jpg",
                "filename": "IG Pack",
            },
        )
        assert ig_dl.status_code == 202
        ig_done = _poll_done(client, ig_dl.json()["id"])
        assert ig_done["status"] == "completed"
        assert ig_done["file_count"] == 2
        assert ig_done["items"][0]["filename"] == "01_cover.jpg"
        assert ig_done["items"][1]["filename"] == "02_detail.jpg"

        # 3. TikTok short link -> MP3 audio extraction
        tt_dl = client.post(
            "/api/v1/downloads",
            json={
                "url": "https://vm.tiktok.com/ZMshort/",
                "mode": "audio",
                "audio_output_format": "mp3",
                "audio_bitrate_kbps": 128,
            },
        )
        assert tt_dl.status_code == 202
        tt_done = _poll_done(client, tt_dl.json()["id"])
        assert tt_done["status"] == "completed"
        assert tt_done["output_format"] == "mp3"
        assert tt_done["relative_path"].startswith("tiktok/")

        # 4. Snapchat Spotlight video download
        snap_dl = client.post(
            "/api/v1/downloads",
            json={"url": "https://www.snapchat.com/spotlight/W7_snap1"},
        )
        assert snap_dl.status_code == 202
        snap_done = _poll_done(client, snap_dl.json()["id"])
        assert snap_done["status"] == "completed"
        assert snap_done["relative_path"].startswith("snapchat/")

        # 5. X (Twitter) video download
        x_dl = client.post(
            "/api/v1/downloads",
            json={"url": "https://x.com/socialdx/status/188000111"},
        )
        assert x_dl.status_code == 202
        x_done = _poll_done(client, x_dl.json()["id"])
        assert x_done["status"] == "completed"
        assert x_done["relative_path"].startswith("x/")

        # 6. Unknown domain still returns 422 UNSUPPORTED_PLATFORM
        unknown = client.post(
            "/api/v1/analyze",
            json={"url": "https://unknown-social-site.example.org/post/1"},
        )
        assert unknown.status_code == 422
        assert unknown.json()["error"]["code"] == "UNSUPPORTED_PLATFORM"
