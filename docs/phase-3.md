# Phase 3: Social Platform Integration

## 1. Supported Platforms & Content Types

| Platform | Status | Supported Content (Public Only) | Unsupported / Restricted |
|---|---|---|---|
| **Facebook** | `active` | Public videos, Reels, `fb.watch` & `/share/*` links, public photo posts | Private posts/groups, friends-only content, login-gated pages |
| **Instagram** | `active` | Public Reels, IGTV, single images, video posts, ordered carousels (images + video clips) | Instagram Stories (`/stories/*`), private accounts, login-gated posts |
| **TikTok** | `active` | Public videos, short links (`vm.tiktok.com`, `vt.tiktok.com`, `/t/`), audio extraction, photo slideshows | Private accounts, geo-restricted content, login-gated TikTok Live |
| **Snapchat** | `partial` | Public Spotlight (`/spotlight/*`), short links (`t.snapchat.com`), publicly accessible web links | Private Snaps, private accounts, `LimitedSupport` / login-gated stories |
| **X (Twitter)** | `active` | Public video posts, animated GIFs (`is_animated_gif=True`), single/multi-image tweets (ordered), `t.co` links, audio extraction | Protected accounts, suspended/deleted tweets, NSFW/login-gated tweets |

*(YouTube and Direct Images/Non-Social Galleries from Phases 1–2 remain active.)*

## 2. Extraction Strategy

All five platforms reuse existing dependencies (`yt-dlp`, `gallery-dl`, `httpx`, `Pillow`, and `FFmpegMediaProcessor`) without adding new external extraction libraries:

- **Shared `yt-dlp` adapter (`app/extractors/ytdlp_common.py`):** normalizes video/audio streams, resolutions, containers, upload dates, descriptions, creator metadata, GIF flags, and error classification (`429 RATE_LIMITED`, `503 NETWORK_ERROR`, `403 RESTRICTED_CONTENT` / `DRM_PROTECTED`, `404 MEDIA_NOT_FOUND`, `504 EXTRACTION_TIMEOUT`, `502 EXTRACTION_ERROR`).
- **Shared `gallery-dl` adapter (`app/extractors/gallery_common.py`):** executes `DataJob` in `asyncio.to_thread`, validates every extracted media URL against SSRF rules, and preserves exact carousel/gallery item ordering (`index=0..N-1`) across images and videos.
- **Platform adapters (`app/extractors/facebook.py`, `instagram.py`, `tiktok.py`, `snapchat.py`, `twitter.py`):**
  - **Facebook:** resolves `fb.watch` / `/share/*` redirects safely; uses `yt-dlp` for video/Reels and `gallery-dl` for photo posts.
  - **Instagram:** rejects `/stories/*` cleanly (`403`), routes `/reel/` and `/tv/` via `yt-dlp`, and routes `/p/` posts via `gallery-dl` first to preserve multi-slide carousel ordering.
  - **TikTok:** resolves `vm.tiktok.com` / `vt.tiktok.com` / `/t/` redirects safely; routes `/photo/` posts via `gallery-dl` and videos via `yt-dlp`.
  - **Snapchat:** marks `PlatformSupportStatus.PARTIAL`; handles Spotlight via `yt-dlp`, checks `gallery-dl` extractors while explicitly rejecting `SnapchatLimitedSupportExtractor` and login/QR/unlock URLs.
  - **X (Twitter):** resolves `t.co` redirects safely (rejecting off-platform redirects); handles video/GIFs via `yt-dlp` and falls back to `gallery-dl` for single/multi-image tweets.

## 3. Required Dependencies

No new third-party dependencies were required beyond Phases 1 and 2 (`fastapi`, `uvicorn`, `pydantic`, `pydantic-settings`, `yt-dlp`, `gallery-dl`, `httpx`, `pillow`; optional runtime binaries `ffmpeg` & `ffprobe`).

## 4. Authentication Limitations & Platform Restrictions

- **No authentication / cookie storage in Phase 3:** Social DX targets public content only. It does **not** store user passwords, accept raw browser cookie files, silently reuse browser sessions (`cookiesfrombrowser` is never enabled), or bypass CAPTCHAs/DRM/access controls.
- Content requiring sign-in (such as Instagram Stories, protected X accounts, private Facebook/TikTok posts, or private Snapchat stories) returns `403 RESTRICTED_CONTENT`.
- Upstream rate limits (`HTTP 429`) return `429 RATE_LIMITED` without bypassing platform protections.

## 5. Known Limitations

- **Upstream markup volatility:** Live social platforms frequently update web APIs and anti-bot gates (`yt-dlp` and `gallery-dl` updates may be needed over time when platforms alter public endpoints).
- **FFmpeg on host:** Adaptive stream merging and audio transcoding (`MP3`, `M4A`, `WAV`, `FLAC`, `OPUS`) require `ffmpeg` and `ffprobe` installed on the host.
- **Persistence:** Download history remains in-memory until Phase 5 SQLite + SQLAlchemy integration.

## 6. API Changes

- `GET /api/v1/platforms` now exposes `status` (`active` / `partial` / `planned`) and `limitations` per platform.
- `MediaMetadata` adds nullable `description`, `author_username`, `upload_date`, and `is_animated_gif`.
- `AnalysisResult` adds `gallery_items` for ordered carousels/collections (including mixed image+video posts).
- `DownloadTaskResponse` adds `failed_count`, `warnings`, and per-item tracking fields on `DownloadedItemMeta` (`index`, `media_type`, `status`, `error`) so single-item failures in collections do not corrupt successful items.

## 7. Testing Methodology

- **Unit Tests (Mocked & Offline):** Deterministic unit tests cover URL recognition, domain spoofing, SSRF/DNS-rebinding defense (`resolve_and_validate_host`), redirect safety (`fb.watch`, `instagr.am`, `vm.tiktok.com`, `t.snapchat.com`, `t.co`), metadata & format normalization, carousel ordering, mixed-collection partial failures, and error classification (`403`, `404`, `422`, `429`, `503`) across all five platforms.
- **API Integration Tests (Mocked):** `tests/api/test_phase3_api.py` verifies `GET /api/v1/platforms`, `POST /api/v1/analyze`, and `POST /api/v1/downloads` end-to-end across all five newly integrated platforms using `TestClient`, mocked `yt-dlp`/`gallery-dl` payloads, and `httpx.MockTransport`.
- **Live Network Tests:** Automated tests intentionally avoid live social media endpoints so the test suite remains deterministic, compliant, and independent of external rate limits or network availability.

## 8. Installation & Running

```powershell
cd backend
uv venv .venv --python 3.15
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\ruff.exe check app tests
```

Run the server from the repo root:

```powershell
.\scripts\run_backend.ps1
```
