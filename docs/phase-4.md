# Social DX — Phase 4: Flutter Frontend

## 1. Overview

Phase 4 delivers the cross-platform **Social DX** frontend built with **Flutter (`3.50.4`)**, **Dart (`3.14.4`)**, and **Material Design 3**, communicating with the FastAPI backend via REST API v1 without duplicating extraction, processing, or security logic on the client.

## 2. Flutter Architecture

```text
frontend/
├── lib/
│   ├── main.dart                                  # SharedPreferences initialization & ProviderScope
│   ├── app/
│   │   ├── app.dart                               # MaterialApp.router wired to reactive ThemeMode
│   │   ├── router.dart                            # GoRouter routes under ShellRoute
│   │   ├── app_shell.dart                         # Adaptive NavigationBar / compact & extended NavigationRail
│   │   └── theme/app_theme.dart                   # Material 3 dark-first (#101114 / #1C1E24 / #5865F2) & light themes
│   ├── core/
│   │   ├── api/                                   # ApiEndpoints, Dio ApiClient, structured ApiException
│   │   ├── constants/app_tokens.dart              # Color, spacing, radius, and breakpoint tokens
│   │   └── utils/                                 # UrlUtils (SSRF/host checks), Formatters, conditional PlatformInfo & FileOpener
│   ├── features/
│   │   ├── dashboard/presentation/                # DashboardScreen
│   │   ├── media_analysis/presentation/           # MediaAnalysisScreen
│   │   ├── downloads/presentation/                # DownloadsScreen & shared DownloadTaskCard
│   │   ├── history/presentation/                  # HistoryScreen (session-scoped)
│   │   └── settings/presentation/                 # SettingsScreen
│   └── shared/
│       ├── models/                                # Typed models matching backend Pydantic schemas
│       ├── providers/app_providers.dart           # Riverpod Notifier & state providers
│       ├── repositories/                          # SystemRepository, MediaRepository, SettingsRepository
│       └── widgets/                               # PlatformBadge, StatusBadge, ConnectionStatusChip, MediaThumbnail, states
├── test/
│   ├── helpers/mock_backend.dart                  # Deterministic Dio HttpClientAdapter backend mock
│   ├── unit/                                      # Model, utility, API client, repository, and provider tests
│   ├── widget_test.dart                           # Dashboard, MediaAnalysis, Downloads, polling, offline recovery tests
│   └── widget/responsive_and_gallery_test.dart    # Carousel ordering, Settings persistence, responsive shell tests
└── tool/
    └── verify_live_backend.dart                   # Pure-Dart client smoke verifier against live FastAPI Uvicorn
```

## 3. Dependencies Added

- `flutter_riverpod: ^3.5.0` — state management via Riverpod 3 `Notifier` and `NotifierProvider`
- `dio: ^5.12.0` — centralized HTTP client with timeouts, `CancelToken`, and structured error mapping
- `go_router: ^18.2.1` — declarative routing (`/`, `/analysis`, `/downloads`, `/history`, `/settings`)
- `shared_preferences: ^2.5.6` — local persistence for theme mode, backend URL, desktop download root, and default selection preferences
- `path: ^1.9.1` — path normalization and traversal confinement (`p.isWithin`) for desktop file opening
- `intl: ^0.20.3` — human-readable timestamp formatting

## 4. Installation, Toolchain & Platform Configuration

### Verified Local Toolchain
- Flutter SDK: `3.50.4` (`stable`) installed at `C:\src\flutter`
- Dart SDK: `3.14.4`
- Browsers: Google Chrome (`159.0.8154.113`) and Microsoft Edge (`159.0.4402.78`)
- `C:\src\flutter\bin` added to user `PATH`

### Additional Windows Prerequisites Needed for Native Windows Desktop Builds
Flutter Web + Chrome work immediately with the current setup. Native Windows executable builds (`flutter build windows` / `flutter run -d windows`) additionally require:
1. **Visual Studio 2022 or Visual Studio Build Tools** with the **"Desktop development with C++"** workload installed (MSVC v143 toolset, Windows 10/11 SDK, and CMake tools).
2. **Windows Developer Mode** enabled (`start ms-settings:developers`) so Flutter plugins can create symlinks cleanly on Windows.

Android builds also require Android Studio / Android SDK + platform tools (not currently installed on this machine).

### Running the Application

1. Start the backend server:
   ```powershell
   cd backend
   .\scripts\run_backend.ps1
   ```
2. Run the Flutter client in Chrome:
   ```powershell
   cd frontend
   flutter pub get
   flutter run -d chrome
   ```

## 5. Backend URL Configuration & CORS

- **Desktop / Web default:** `http://127.0.0.1:8000`
- **Android emulator default (`PlatformInfo.defaultBackendUrl`):** `http://10.0.2.2:8000`
- **Configurable at runtime:** Settings -> **Backend Connection** validates `http://`/`https://` URLs, saves cleanly to `SharedPreferences`, updates `ApiClient.updateBaseUrl`, and immediately tests `/api/v1/health`, `/api/v1/capabilities`, and `/api/v1/platforms`.
- **Web CORS note:** Backend configuration allows `^https?://(localhost|127\.0\.0\.1)(:\d+)?$` across `GET`, `POST`, `DELETE`, and `OPTIONS`. Physical devices or non-loopback Web hosts require configuring the backend server bind host and `SOCIAL_DX_CORS_ORIGIN_REGEX`.

## 6. Implemented Screens & Honest Capability Rules

1. **Dashboard (`/`)**:
   - URL input with paste, clear, keyboard submit, client-side syntax/SSRF host validation, and live hostname platform recognition (`YouTube`, `Facebook`, `Instagram`, `TikTok`, `Snapchat`, `X`, `Direct Image`).
   - Cancelable analysis request using `Dio` `CancelToken`.
   - Live platform matrix populated from `GET /api/v1/platforms` (`active` vs `partial` status + documented limitations).
   - Non-blocking warnings when backend FFmpeg is absent (`ffmpeg_available: false`) or backend is unreachable.
   - Quick session stats (`Active Queue`, `Completed (Session)`, `Failed / Cancelled`) and recent session tasks preview.
2. **Media Analysis (`/analysis`)**:
   - Displays thumbnail, title, author/username, duration, upload date, estimated size, description, and extraction warnings.
   - Dynamically shows only supported media modes from `AnalysisResult`: `Video + Audio`, `Video Only`, `Audio Only`, `Image`, `Gallery`.
   - Dynamically populates resolutions (`available_resolutions`), containers (`supported_video_containers`), audio conversion formats and source-capped bitrates (`audio_conversion_options`), `audio_quality_notice`, and ordered carousel items (`gallery_items` preserving index order with Select All / Clear / per-item toggles).
   - Disables merge-only resolutions (e.g., adaptive 1080p) with an explicit FFmpeg explanation when backend reports `ffmpeg_available: false`.
3. **Download Manager (`/downloads`)**:
   - Status filter chips (`All`, `Downloading`, `Queued`, `Completed`, `Failed`, `Cancelled`), progress bar (`percentage`), bytes, speed, ETA, and task details modal (including ordered collection items and warnings).
   - Controlled `1500ms` polling timer runs **only while active tasks exist** (`queued` or `downloading`), avoids overlapping fetches, backs off after consecutive network errors, and disposes on provider cleanup.
   - Confirmation dialog before `Cancel` or `Remove`, single-click `Retry`, and guarded desktop-only `Open File` / `Open Folder` confined inside the user's configured backend download directory.
4. **Download History (`/history`)**:
   - Explicitly labeled **Current Session History (In-Memory)** because backend persistence (`SQLite`) belongs to Phase 5.
   - Supports terminal status filters (`All Finished`, `Completed`, `Failed`, `Cancelled`), local search, details inspection, retry, and task removal.
5. **Settings (`/settings`)**:
   - Persists theme (`Dark`, `Light`, `System`), backend base URL + `Save & Test Connection`, desktop download folder path (shown only where `PlatformInfo.supportsLocalFileOpening` is true), default media selection preferences applied only when compatible with source formats, and About diagnostics (`App`, backend version, runtime platform, FFmpeg version).

## 7. API Endpoints Integrated

- `GET /api/v1/health`
- `GET /api/v1/capabilities`
- `GET /api/v1/platforms`
- `POST /api/v1/analyze`
- `POST /api/v1/downloads`
- `GET /api/v1/downloads`
- `GET /api/v1/downloads/{download_id}`
- `POST /api/v1/downloads/{download_id}/cancel`
- `POST /api/v1/downloads/{download_id}/retry`
- `DELETE /api/v1/downloads/{download_id}`

## 8. Platform Status Summary

| Target | Status | Details |
|---|---|---|
| **Web (Chrome / Edge target)** | **Built & Verified** | `flutter build web --no-pub` succeeded (including Wasm dry run). |
| **Flutter Test VM (Unit + Widget + Responsive)** | **Tested (Mocked Backend)** | All tests executed with `flutter test`. |
| **Windows Native Desktop** | **Source Compatible (Not Built Locally)** | Requires Visual Studio `"Desktop development with C++"` workload and Windows Developer Mode. |
| **Android / iOS / Linux / macOS** | **Source Compatible (Not Built)** | Conditional `dart:io` abstractions and `10.0.2.2` Android default are in place; SDKs/toolchains for those targets were not built on this host. |

## 9. Testing Instructions

```powershell
# Static analysis
cd frontend
flutter analyze

# Unit, widget, responsive, and mocked API integration tests
flutter test -r expanded

# Release Web build check
flutter build web --no-pub

# Real local FastAPI integration check (with backend running on http://127.0.0.1:8000)
dart run tool/verify_live_backend.dart http://127.0.0.1:8000
```

## 10. Known Limitations (Honest Scope)

- **In-memory history only:** Download tasks persist only for the lifetime of the running backend server until Phase 5 adds SQLite + SQLAlchemy storage.
- **No localization yet:** UI is English-only; Arabic localization and RTL support belong to Phase 5.
- **FFmpeg optional on host:** When `ffmpeg` / `ffprobe` are absent on the backend machine, adaptive merging and audio transcoding remain disabled cleanly and accurately in the UI.
- **No Windows desktop bundle yet:** Packaging the Python backend alongside a native executable belongs to Phase 6.
- **Direct file opening:** Supported on Desktop (`Windows`/`macOS`/`Linux`) once the user sets the matching backend downloads folder in Settings; not supported inside Web browsers.
