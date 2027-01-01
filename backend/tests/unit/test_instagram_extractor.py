"""Unit tests for InstagramExtractor covering Reels, single images, carousels, Stories, errors."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from yt_dlp.utils import DownloadError

from app.core.config import Settings
from app.core.exceptions import (
    MediaNotFoundError,
    RateLimitError,
    RestrictedContentError,
)
from app.core.instagram_auth import InstagramAuthConfig
from app.database import create_sqlite_engine, init_db
from app.downloaders.base import DownloadJob, ImageDownloadItem
from app.downloaders.image_downloader import ImageDownloader
from app.extractors.instagram import InstagramExtractor, sanitize_instagram_url
from app.main import create_app
from app.models.enums import AudioOutputFormat, InstagramAuthMode, MediaType, Platform
from tests.unit.test_image_pipeline import _make_png_bytes
from tests.unit.test_phase2_video_audio import StubMediaProcessor


class _MockIgYdl:
    def __init__(self, payload: dict[str, Any] | None = None, exc: Exception | None = None) -> None:
        self._payload = payload
        self._exc = exc

    def __enter__(self) -> "_MockIgYdl":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
        assert download is False
        if self._exc:
            raise self._exc
        assert self._payload is not None
        return self._payload


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.instagram.com/reel/C9xyz123/", True),
        ("https://www.instagram.com/p/C9xyz123/", True),
        ("https://www.instagram.com/tv/C9xyz123/", True),
        ("https://instagr.am/p/C9xyz123/", True),
        ("https://evil.com/instagram.com/reel/123/", False),
        ("https://www.tiktok.com/@user/video/123", False),
    ],
)
def test_instagram_url_recognition(url: str, expected: bool) -> None:
    assert InstagramExtractor().supports_url(url) is expected


@pytest.mark.asyncio
async def test_instagram_extracts_reel_with_audio_conversion() -> None:
    reel_payload = {
        "id": "C9reel",
        "title": "Public Reel Demo",
        "description": "Cool reel #demo",
        "uploader": "Creator Name",
        "uploader_id": "creator_ig",
        "upload_date": "20261201",
        "duration": 18.0,
        "thumbnail": "https://scontent.cdninstagram.com/thumb.jpg",
        "webpage_url": "https://www.instagram.com/reel/C9reel/",
        "formats": [
            {
                "format_id": "dash_v",
                "ext": "mp4",
                "width": 1080,
                "height": 1920,
                "vcodec": "avc1.640028",
                "acodec": "none",
                "filesize": 6_000_000,
                "tbr": 2200.0,
            },
            {
                "format_id": "dash_a",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "abr": 128.0,
                "filesize": 400_000,
            },
        ],
    }

    extractor = InstagramExtractor(
        ydl_factory=lambda _opts: _MockIgYdl(payload=reel_payload),
        media_processor=StubMediaProcessor(available=True),
    )
    result = await extractor.analyze("https://www.instagram.com/reel/C9reel/")

    assert result.metadata.platform == Platform.INSTAGRAM
    assert result.metadata.media_type == MediaType.VIDEO
    assert result.metadata.author_username == "creator_ig"
    assert [r.height for r in result.available_resolutions] == [1920]
    assert AudioOutputFormat.MP3 in [o.format for o in result.audio_conversion_options]


@pytest.mark.asyncio
async def test_instagram_carousel_preserves_order_and_mixed_media(tmp_path: Path) -> None:
    class _FakeIgCarouselJob:
        def __init__(self, _url: str) -> None:
            self.exception = None
            self.data_urls = [
                "https://scontent.cdninstagram.com/slide_01.jpg",
                "https://scontent.cdninstagram.com/slide_02.mp4",
                "https://scontent.cdninstagram.com/slide_03.png",
            ]
            self.data_meta = [
                {
                    "extension": "jpg",
                    "width": 1080,
                    "height": 1080,
                    "filename": "sunset_cover",
                    "username": "travel_ig",
                    "fullname": "Travel IG",
                    "post_id": "C9carousel",
                },
                {
                    "extension": "mp4",
                    "width": 1080,
                    "height": 1080,
                    "filename": "wave_clip",
                    "duration": 6.5,
                },
                {
                    "extension": "png",
                    "width": 1080,
                    "height": 1350,
                    "filename": "beach_panorama",
                },
            ]
            self.data_post = [{"description": "Summer trip carousel"}]

        def run(self) -> None:
            return None

    extractor = InstagramExtractor(gallery_job_factory=_FakeIgCarouselJob)
    result = await extractor.analyze("https://www.instagram.com/p/C9carousel/")

    assert result.metadata.platform == Platform.INSTAGRAM
    assert result.metadata.media_type == MediaType.COLLECTION
    assert result.metadata.author == "Travel IG"
    assert result.metadata.author_username == "travel_ig"
    assert len(result.gallery_items) == 3
    assert [item.index for item in result.gallery_items] == [0, 1, 2]
    assert [item.media_type for item in result.gallery_items] == [
        MediaType.IMAGE,
        MediaType.VIDEO,
        MediaType.IMAGE,
    ]
    assert [item.title for item in result.gallery_items] == [
        "sunset_cover",
        "wave_clip",
        "beach_panorama",
    ]
    assert len(result.image_formats) == 2

    # Verify ordered download + partial failure isolation via ImageDownloader
    png_bytes = _make_png_bytes(16, 16, rgba=False)

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("slide_02.mp4"):
            return httpx.Response(404)
        return httpx.Response(
            200,
            headers={"content-type": "image/png", "content-length": str(len(png_bytes))},
            content=png_bytes,
        )

    transport = httpx.MockTransport(_handler)
    downloader = ImageDownloader(
        http_client_factory=lambda: httpx.AsyncClient(transport=transport, follow_redirects=False)
    )
    job = DownloadJob(
        task_id="ig_gal_1",
        url="https://www.instagram.com/p/C9carousel/",
        platform=Platform.INSTAGRAM,
        output_dir=tmp_path,
        format_id="item_0",
        title="Summer Trip",
        image_items=tuple(
            ImageDownloadItem(
                format_id=g.item_id,
                url=g.url or "",
                ext=g.ext,
                title=g.title,
                media_type=g.media_type,
            )
            for g in result.gallery_items
        ),
    )

    out = await downloader.download(job, lambda _p: None, lambda: False)
    assert out.failed_count == 1
    assert len(out.items) == 3
    assert out.items[0].status == "completed"
    assert out.items[0].filename.startswith("01_sunset_cover")
    assert out.items[1].status == "failed"
    assert out.items[2].status == "completed"
    assert out.items[2].filename.startswith("03_beach_panorama")


@pytest.mark.asyncio
async def test_instagram_rejects_stories_and_maps_private_rate_limit_deleted() -> None:
    extractor = InstagramExtractor()
    with pytest.raises(RestrictedContentError, match="Stories require account authentication"):
        await extractor.analyze("https://www.instagram.com/stories/user/123456/")

    for err_msg, exc_cls in (
        ("ERROR: Login required to view this private post", RestrictedContentError),
        ("ERROR: HTTP Error 429: Too Many Requests", RateLimitError),
        ("ERROR: Post does not exist (404)", MediaNotFoundError),
    ):
        err_ext = InstagramExtractor(
            ydl_factory=lambda _opts, m=err_msg: _MockIgYdl(exc=DownloadError(m))
        )
        with pytest.raises(exc_cls) as exc_info:
            await err_ext.analyze("https://www.instagram.com/reel/C9xyz/")
        if exc_cls in (RestrictedContentError, RateLimitError):
            assert exc_info.value.details.get("auth_configurable") is True
            assert exc_info.value.details.get("platform") == "instagram"


@pytest.mark.parametrize(
    ("raw_url", "expected_url", "expected_kind", "expected_code"),
    [
        (
            "https://www.instagram.com/reel/C9xyz123/?utm_source=ig_web_copy_link&igsh=abc123&cnvx=xyz",
            "https://www.instagram.com/reel/C9xyz123/",
            "reel",
            "C9xyz123",
        ),
        (
            "https://www.instagram.com/someuser/p/C9post456/?img_index=2&utm_source=ig_web_copy_link",
            "https://www.instagram.com/p/C9post456/",
            "p",
            "C9post456",
        ),
        (
            "https://www.instagram.com/reels/C9short789/#frag",
            "https://www.instagram.com/reel/C9short789/",
            "reel",
            "C9short789",
        ),
        (
            "https://www.instagram.com/tv/C9tv000/?igsh=foo",
            "https://www.instagram.com/tv/C9tv000/",
            "tv",
            "C9tv000",
        ),
    ],
)
def test_sanitize_instagram_url_strips_tracking_and_normalizes(
    raw_url: str,
    expected_url: str,
    expected_kind: str,
    expected_code: str,
) -> None:
    canonical, kind, shortcode = sanitize_instagram_url(raw_url)
    assert canonical == expected_url
    assert kind == expected_kind
    assert shortcode == expected_code


@pytest.mark.asyncio
async def test_instagram_post_falls_back_from_gallery_login_wall_to_ytdlp_and_embed() -> None:
    class _FailingGalleryJob:
        def __init__(self, _url: str) -> None:
            self.exception = RuntimeError("HTTP Error 401: login required")
            self.data_urls: list[str] = []
            self.data_meta: list[dict[str, Any]] = []
            self.data_post: list[dict[str, Any]] = []

        def run(self) -> None:
            return None

    seen_urls: list[str] = []
    video_payload = {
        "id": "C9fallback",
        "title": "Public Post Video",
        "webpage_url": "https://www.instagram.com/p/C9fallback/",
        "formats": [
            {
                "format_id": "v1",
                "ext": "mp4",
                "width": 720,
                "height": 1280,
                "vcodec": "avc1",
                "acodec": "mp4a.40.2",
            }
        ],
    }

    def _ytdlp_factory(opts: dict[str, Any]) -> _MockIgYdl:
        assert "User-Agent" in opts.get("http_headers", {})
        return _MockIgYdl(payload=video_payload)

    extractor = InstagramExtractor(
        gallery_job_factory=_FailingGalleryJob,
        ydl_factory=_ytdlp_factory,
    )
    res = await extractor.analyze(
        "https://www.instagram.com/someuser/p/C9fallback/?utm_source=ig_web_copy_link&igsh=zzz"
    )
    assert res.metadata.media_type == MediaType.VIDEO
    assert res.metadata.title == "Public Post Video"

    # When both gallery-dl and yt-dlp hit login wall, public embed HTML fallback succeeds.
    embed_html = (
        '<html><body><img class="EmbeddedMediaImage" '
        'src="https://scontent.cdninstagram.com/v/public_slide.jpg?oh=1&amp;oe=2" /></body></html>'
    )

    def _embed_handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        assert "Mozilla/5.0" in request.headers.get("user-agent", "")
        return httpx.Response(200, text=embed_html)

    embed_extractor = InstagramExtractor(
        gallery_job_factory=_FailingGalleryJob,
        ydl_factory=lambda _opts: _MockIgYdl(exc=DownloadError("Login required")),
        http_client_factory=lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(_embed_handler),
            follow_redirects=False,
        ),
    )
    embed_res = await embed_extractor.analyze(
        "https://www.instagram.com/p/C9embed123/?utm_source=ig_web_copy_link"
    )
    assert seen_urls == ["https://www.instagram.com/p/C9embed123/embed/captioned/"]
    assert embed_res.metadata.media_type == MediaType.IMAGE
    assert embed_res.gallery_items[0].url == (
        "https://scontent.cdninstagram.com/v/public_slide.jpg?oh=1&oe=2"
    )


@pytest.mark.asyncio
async def test_instagram_retries_with_configured_session_token() -> None:
    calls: list[bool] = []

    class _AuthCheckingYdl:
        def __init__(self, opts: dict[str, Any]) -> None:
            self._has_cookie = bool(opts.get("cookiefile"))
            calls.append(self._has_cookie)

        def __enter__(self) -> "_AuthCheckingYdl":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def extract_info(self, _url: str, download: bool = False) -> dict[str, Any]:
            assert download is False
            if not self._has_cookie:
                raise DownloadError("ERROR: Login required to access this post")
            return {
                "id": "C9auth",
                "title": "Authenticated Reel",
                "formats": [
                    {
                        "format_id": "v1",
                        "ext": "mp4",
                        "vcodec": "avc1",
                        "acodec": "mp4a.40.2",
                        "height": 720,
                    }
                ],
            }

    extractor = InstagramExtractor(
        ydl_factory=_AuthCheckingYdl,
        auth_provider=lambda: InstagramAuthConfig(
            mode=InstagramAuthMode.SESSION_ID,
            session_id="123456%3Aabcdef",
        ),
    )
    result = await extractor.analyze("https://www.instagram.com/reel/C9auth/?utm_source=test")
    assert calls == [False, True]
    assert result.metadata.title == "Authenticated Reel"


def test_sqlite_migration_and_instagram_settings_api_masks_token(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    engine = create_sqlite_engine(db_path)
    # Create an older app_settings table without instagram_* columns.
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE app_settings ("
                "id INTEGER PRIMARY KEY, "
                "theme_mode VARCHAR(16) NOT NULL DEFAULT 'dark', "
                "locale VARCHAR(16) NOT NULL DEFAULT 'en', "
                "default_video_container VARCHAR(16), "
                "default_video_quality INTEGER, "
                "default_audio_format VARCHAR(16), "
                "default_audio_bitrate_kbps INTEGER, "
                "default_image_format VARCHAR(16), "
                "max_concurrent_downloads INTEGER NOT NULL DEFAULT 3, "
                "organize_by_platform BOOLEAN NOT NULL DEFAULT 1, "
                "organize_by_media_type BOOLEAN NOT NULL DEFAULT 0, "
                "updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)"
            )
        )
    init_db(engine)
    with engine.connect() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(app_settings)")).fetchall()}
    assert {
        "instagram_auth_mode",
        "instagram_cookies_file",
        "instagram_browser",
        "instagram_session_id",
    }.issubset(cols)
    engine.dispose()

    cookies_file = tmp_path / "ig_cookies.txt"
    cookies_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    settings = Settings(
        environment="test",
        download_dir=tmp_path / "downloads",
        database_path=db_path,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        put_resp = client.put(
            "/api/v1/settings",
            json={
                "instagram_auth_mode": "session_id",
                "instagram_session_id": "sessionid=secret_abc_999; csrftoken=ignoreme",
                "instagram_cookies_file": str(cookies_file),
            },
        )
        assert put_resp.status_code == 200
        body = put_resp.json()
        assert body["instagram_auth_mode"] == "session_id"
        assert body["instagram_has_session_id"] is True
        assert "instagram_session_id" not in body
        assert "secret_abc_999" not in put_resp.text

        cleared = client.put(
            "/api/v1/settings",
            json={"instagram_auth_mode": "none", "clear_instagram_session_id": True},
        )
        assert cleared.status_code == 200
        assert cleared.json()["instagram_has_session_id"] is False
