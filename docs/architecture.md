# Social DX Architecture

## Overview

Social DX separates presentation, HTTP transport, business orchestration, platform extraction, media downloading, media processing, and persistence behind explicit contracts.

```text
HTTP Request
   │
   ▼
FastAPI Router (app/api/v1/*)
   │  Depends(...) via app/api/deps.py
   ▼
Services (URLAnalyzerService, DownloadService)
   │  ├── Security, DNS-Rebinding & Redirect Guards (app/core/security.py, app/core/http_safety.py)
   │  ├── ExtractorRegistry (app/extractors/registry.py)
   │  │      ├── Shared Helpers: ytdlp_common.py, gallery_common.py
   │  │      └── BaseExtractor Adapters:
   │  │            ├── YouTubeExtractor (yt-dlp)
   │  │            ├── FacebookExtractor (yt-dlp + gallery-dl + redirect guard)
   │  │            ├── InstagramExtractor (gallery-dl ordered carousels + yt-dlp Reels)
   │  │            ├── TikTokExtractor (yt-dlp + gallery-dl + shortlink redirect guard)
   │  │            ├── SnapchatExtractor (conservative Spotlight/public links, status=partial)
   │  │            ├── TwitterExtractor (yt-dlp video/GIF + gallery-dl multi-image)
   │  │            └── DirectImageExtractor (HTTPX + Pillow / non-social gallery-dl)
   │  ├── Media Processors (app/processors/*)
   │  │      ├── BaseMediaProcessor -> FFmpegMediaProcessor (async subprocesses)
   │  │      └── ImageProcessor (Pillow via asyncio.to_thread)
   │  └── DownloadManager (app/downloaders/manager.py)
   │         ├── BaseDownloader -> YtDlpDownloader (YouTube/FB/IG/TT/Snap/X streams & FFmpeg)
   │         └── BaseDownloader -> ImageDownloader (images, ordered carousels, partial-failure isolation)
   ▼
Safe Local Storage (<download_dir>/<platform>/<sanitized_unique_filename>)
```

## Core Abstractions & Phase 3 Extensions

### 1. Extractor Abstraction (`app/extractors/`)
Every platform implements `BaseExtractor` (`app/extractors/base.py`), returning a uniform `AnalysisResult` with normalized `MediaMetadata` (`media_id`, `title`, `description`, `thumbnail`, `duration_seconds`, `author`, `author_username`, `upload_date`, `platform`, `media_type`, `webpage_url`, `is_live`, `is_animated_gif`, `filesize_estimate`) alongside dynamically extracted formats and ordered `gallery_items`.

Shared helper modules eliminate duplication across adapters:
- `app/extractors/ytdlp_common.py`: async `yt-dlp` execution (`asyncio.to_thread`), error sanitization & classification (`429 RATE_LIMITED`, `503 NETWORK_ERROR`, `403 RESTRICTED_CONTENT` / `DRM_PROTECTED`, `404 MEDIA_NOT_FOUND`, `504 EXTRACTION_TIMEOUT`, `502 EXTRACTION_ERROR`), and stream/resolution/audio conversion normalization.
- `app/extractors/gallery_common.py`: async `gallery-dl` `DataJob` execution, URL sanitization on every extracted item, and ordered collection normalization (preserving exact item order across images and video slides).

`ExtractorRegistry` reports each platform's truthful `status` (`active`, `partial`, or `planned`) and explicit `limitations`.

### 2. Dedicated Media Processing Abstraction (`app/processors/`)
- **`BaseMediaProcessor` / `FFmpegMediaProcessor`:** non-blocking `asyncio.create_subprocess_exec` runner for `ffmpeg` and `ffprobe`, lossless remuxing (`-c copy`) when compatible, audio transcoding (`MP3`, `M4A`, `WAV`, `FLAC`, `OPUS`) with source-ceiling bitrate caps, cooperative cancellation, and guaranteed `.tmp_*` cleanup.
- **`ImageProcessor`:** async-wrapped `Pillow` validation and `JPG`/`PNG`/`WEBP` conversion.

### 3. Downloader Pipeline & Collection Partial-Failure Handling (`app/downloaders/`)
- **`YtDlpDownloader`:** handles single streams, adaptive FFmpeg merges, and audio transcoding across `YOUTUBE`, `FACEBOOK`, `INSTAGRAM`, `TIKTOK`, `SNAPCHAT`, and `X`.
- **`ImageDownloader`:** handles single images and ordered multi-item collections/carousels (both images and video slides). Each item is downloaded to a temporary file, validated before moving into the collection directory, and tracked in `DownloadTaskResponse.items` with per-item `status` (`completed` / `failed`). If one item fails while others succeed, the failed item is isolated cleanly (never leaving corrupted files) and reported in `failed_count` and `warnings`; cancellation aborts immediately and removes incomplete directories.

### 4. Security Controls (`app/core/security.py`, `app/core/http_safety.py`, `app/core/logging.py`)
- **URL & DNS-rebinding defense:** validates initial URLs, rejects embedded credentials, and validates every `3xx` redirect `Location` target. `resolve_and_validate_host` verifies DNS resolution targets on live network calls so domains resolving to loopback, private, link-local, multicast, or reserved IPs are blocked.
- **No credential leakage / no session hijacking:** Social DX never enables `cookiesfrombrowser`, never sends credentials across redirects, and redacts sensitive query parameters and error fragments (`cookie=***`, `token=***`).
- **No shell interpolation & path confinement:** all external libraries/binaries run via Python APIs or argument arrays; outputs remain strictly confined under `Settings.resolved_download_dir` with collision-safe suffixes.

## Phase 4 Flutter Client Architecture (`frontend/`)

The Flutter client follows a feature-first layered structure strictly separated from backend extraction logic:

```text
Flutter UI (features/* screens & widgets)
   │  ref.watch / ref.read
   ▼
Riverpod Notifiers (shared/providers/app_providers.dart)
   ├── SettingsNotifier         -> SettingsRepository -> SharedPreferences
   ├── BackendConnectionNotifier -> SystemRepository   -> /health, /capabilities, /platforms
   ├── AnalysisSessionNotifier  -> MediaRepository    -> /analyze (with CancelToken)
   └── DownloadsNotifier        -> MediaRepository    -> /downloads + 1.5s active-only polling
   ▼
Dio HTTP Transport (core/api/api_client.dart + core/api/api_exceptions.dart)
   ▼
FastAPI REST API v1
```

### Key Frontend Architectural Decisions
- **Conditional platform imports:** `platform_info*.dart` and `file_opener*.dart` separate `dart:io` filesystem/process handling from Web/Wasm runtimes so `flutter build web` compiles cleanly alongside mobile/desktop code.
- **Controlled polling:** `DownloadsNotifier` starts its `1500ms` periodic timer only when at least one task is `queued` or `downloading`, guards against overlapping ticks, backs off on repeated failures, and disposes timers cleanly.
- **Honest capability rendering:** Media modes, resolutions, containers, audio codecs/bitrates, FFmpeg warnings, and platform statuses are driven dynamically from `/api/v1/platforms`, `/api/v1/capabilities`, and `/api/v1/analyze` rather than hardcoded lists.
- **Responsive Material 3 shell:** `AppShell` adapts seamlessly between a bottom `NavigationBar` (`< 600px`), compact `NavigationRail` (`600–1023px`), and extended `NavigationRail` (`>= 1024px`).

## Phase 5 Persistence & Localization Extensions

- **Backend SQLite + SQLAlchemy layer (`app/database/`):** `create_sqlite_engine` configures SQLite WAL mode (`PRAGMA journal_mode=WAL`) and stores two tables: `download_tasks` (full task status + serialized `DownloadJob` parameters enabling historical retries across restarts) and singleton `app_settings`. On startup, interrupted `queued`/`downloading` tasks transition deterministically to `failed` (`INTERRUPTED_BY_RESTART`) so users can retry safely.
- **Dynamic queue & organization (`app/downloaders/`, `app/services/settings_service.py`):** `DownloadManager` synchronizes concurrency slots dynamically via an `asyncio.Condition`, reads `organize_by_platform` / `organize_by_media_type` when enqueuing, and delegates target path construction cleanly to shared `resolve_job_output_directory(job)`.
- **Bilingual EN / AR & RTL UI (`frontend/lib/l10n/`):** Flutter `gen-l10n` (`app_en.arb`, `app_ar.arb`) and `AppLocalizations` flip `Directionality` dynamically between LTR and RTL across navigation chrome, dialogs, cards, and forms, while keeping raw media and server URL `TextField` widgets explicit `TextDirection.ltr`.

## Phase 7 Production Hardening & Performance Extensions

- **Bounded analysis TTL cache ([url_analyzer.py](file:///d:/AmrAyman/projectx/backend/app/services/url_analyzer.py)):** Caches successful normalized `AnalysisResult` payloads for `analyze_cache_ttl_seconds` (default `60s`, max `64` entries via LRU eviction), returning defensive deep copies and avoiding duplicate extraction calls across `Analyze -> Download`, without caching validation or extraction errors.
- **Database busy timeout & health probes ([engine.py](file:///d:/AmrAyman/projectx/backend/app/database/engine.py), [health.py](file:///d:/AmrAyman/projectx/backend/app/api/v1/health.py)):** Configures SQLite `PRAGMA busy_timeout=5000` and exposes live `database_ok` and `download_dir_writable` checks in `GET /api/v1/health`.
- **HTTP security headers ([main.py](file:///d:/AmrAyman/projectx/backend/app/main.py)):** Sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store`.

## Phase 7.1 Native Windows Desktop & Home Simplification

- **Minimal Home architecture ([dashboard_screen.dart](file:///d:/AmrAyman/projectx/frontend/lib/features/dashboard/presentation/dashboard_screen.dart)):** Home (`Dashboard` → `Home`) focuses solely on URL input, validation, platform recognition, connection status, and conditional FFmpeg warnings—without watching `downloadsProvider`—while queue stats, history, settings, and platform listings live in their dedicated views.
- **Managed backend sidecar ([backend_sidecar_io.dart](file:///d:/AmrAyman/projectx/frontend/lib/core/desktop/backend_sidecar_io.dart), [cli.py](file:///d:/AmrAyman/projectx/backend/app/cli.py)):** On desktop, `DesktopSidecarNotifier` adopts an existing healthy backend or launches the bundled windowless PyInstaller `--onedir` `social-dx-backend.exe` with bundled FFmpeg 9.1, per-user storage (`%USERPROFILE%\Downloads\Social DX` and `%LOCALAPPDATA%\Social DX\social_dx.db`), and a random per-session `SOCIAL_DX_API_TOKEN` enforced via `X-Social-DX-Token` middleware (`hmac.compare_digest`, exempting `/health` and `OPTIONS`).
- **Windows process safety ([main.cpp](file:///d:/AmrAyman/projectx/frontend/windows/runner/main.cpp), [ffmpeg.py](file:///d:/AmrAyman/projectx/backend/app/processors/ffmpeg.py)):** Uses `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` in the native Win32 host and `subprocess.CREATE_NO_WINDOW` when invoking `ffmpeg`/`ffprobe`, ensuring zero console flashes and zero orphan child processes even on forced termination.
