# Social DX — Phase 7.1 & Phase 1 Final Windows Verification

## 1. Overview

This milestone delivers:
1. A clean, minimal **Home** screen (`Dashboard` → `Home`) with all clutter and duplicated header/shortcut elements removed while keeping every feature in its dedicated screen (`Downloads`, `History`, `Settings`).
2. Responsive mobile, tablet, and desktop layouts verified in both **English (LTR)** and **Arabic (RTL)**.
3. **FFmpeg 9.1** (`Gyan.FFmpeg` full build, SHA256-verified) installed at `C:\src\ffmpeg\bin`, wired to `python -m app.doctor`, and exercised by real non-mocked integration tests.
4. A standalone **native Windows Desktop application** (`social_dx.exe`) with an embedded windowless FastAPI sidecar (`social-dx-backend.exe`), bundled FFmpeg 9.1, per-session local API token protection (`X-Social-DX-Token`), Win32 Job Object child-process cleanup, branded multi-resolution icons, and an Inno Setup 6 installer (`SocialDX-Setup-1.0.0.exe`).

## 2. Unified 3-Item Navigation, Inline Home Analysis & Instagram Auth

- **Navigation:** Sidebar and bottom bar now contain exactly **Home** (`/`), **Downloads** (`/downloads`), and **Settings** (`/settings`); legacy `/analysis` and `/history` redirect cleanly to `/` and `/downloads`.
- **Inline Analysis on Home:** Removed the standalone `Media Analysis` screen and *"Open last analyzed media"* redirect link. Clicking **Analyze** shows an inline progress card and renders [inline_media_analysis_panel.dart](file:///d:/AmrAyman/projectx/frontend/lib/features/dashboard/presentation/widgets/inline_media_analysis_panel.dart) (thumbnail, title, duration, platform badge, dynamic video/audio/image/carousel selectors, custom filename, and **Start Download**) directly beneath the URL bar.
- **Unified Downloads & History:** Removed the standalone `History` screen and merged queue + durable SQLite history into **Downloads** with 4 filter tabs (**All**, **Active**, **Completed**, **Failed**), instant search, **Clear History**, rename, retry, cancel, open file/folder, save file (Web), timestamps, and details dialog.
- **Instagram URL Sanitization, Fallbacks & Optional Auth:**
  - `sanitize_instagram_url` strips tracking query parameters (`?utm_source=...&igsh=...&cnvx=...`) and normalizes `/<user>/(p|reel|reels|tv)/<shortcode>/` URLs.
  - Public `/p/` fallback chain tries `gallery-dl` → `yt-dlp` → `/p/<shortcode>/embed/captioned/` HTML with realistic desktop headers instead of stopping at a `gallery-dl` `401` login wall.
  - Optional persisted **Instagram Authentication** (`none`, `cookies.txt`, browser cookies for Chrome/Edge/Firefox/Brave, or write-only `sessionid` token) is configurable in **Settings** (`GET`/`PUT /api/v1/settings`, auto-migrated in SQLite via `ALTER TABLE`).
  - When Instagram still returns `RESTRICTED_CONTENT` or `RATE_LIMITED`, the error card includes a direct **"Configure Instagram Auth in Settings"** button linking to `/settings?section=instagram`.

## 3. Native Windows Desktop Architecture

- **Automatic Sidecar Manager ([backend_sidecar_io.dart](file:///d:/AmrAyman/projectx/frontend/lib/core/desktop/backend_sidecar_io.dart)):**
  - Adopts a pre-running compatible backend on the configured URL if present (useful during development).
  - Otherwise spawns bundled `backend\social-dx-backend.exe` (or dev `.venv` fallback) on `127.0.0.1:8000` (falling back to an ephemeral loopback port if `8000` is busy) with a random 32-byte `SOCIAL_DX_API_TOKEN` passed via environment variable.
  - Prepends `backend\ffmpeg` (and `C:\src\ffmpeg\bin` if present) to the child `PATH` so FFmpeg 9.1 works without manual system configuration.
  - Disabled by default in widget tests (`desktopSidecarEnabledProvider = false`) and enabled on desktop runtimes in [main.dart](file:///d:/AmrAyman/projectx/frontend/lib/main.dart).
- **Local API Token Middleware ([main.py](file:///d:/AmrAyman/projectx/backend/app/main.py)):**
  - Optional `SOCIAL_DX_API_TOKEN` (`api_token`) enforced via `hmac.compare_digest` on `/api/v1/*` via `X-Social-DX-Token` (exempting `GET /api/v1/health` and CORS `OPTIONS`). Left unset for default Web/dev sessions.
- **Windowless Subprocesses & Kernel-Level Cleanup:**
  - Both `social_dx.exe` and `social-dx-backend.exe` compile as `IMAGE_SUBSYSTEM_WINDOWS_GUI` (`Subsystem = 2`).
  - [ffmpeg.py](file:///d:/AmrAyman/projectx/backend/app/processors/ffmpeg.py) passes `subprocess.CREATE_NO_WINDOW` on Windows.
  - [main.cpp](file:///d:/AmrAyman/projectx/frontend/windows/runner/main.cpp) attaches the main process to an unnamed Win32 Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, guaranteeing child sidecar and FFmpeg processes terminate even on crash or Task Manager termination.
  - [app.dart](file:///d:/AmrAyman/projectx/frontend/lib/app/app.dart) handles `AppLifecycleListener.onExitRequested` for graceful shutdown.
  - [win32_window.cpp](file:///d:/AmrAyman/projectx/frontend/windows/runner/win32_window.cpp) enforces a DPI-aware minimum window size (`360×560`) via `WM_GETMINMAXINFO`.

## 4. Packaging Artifacts & Launch Instructions

| Artifact | Size | Notes |
|---|---|---|
| `dist\SocialDX-Setup-1.0.0.exe` | 165.40 MB | Per-user Inno Setup 6 installer (`PrivilegesRequired=lowest`), Start Menu + optional Desktop shortcut, clean uninstaller |
| `dist\social-dx-windows\social_dx.exe` | 0.08 MB | Native Flutter Windows x64 GUI executable (`Subsystem=2`) |
| `dist\social-dx-windows\backend\social-dx-backend.exe` | 23.90 MB | PyInstaller `--onedir` windowless FastAPI sidecar (`Subsystem=2`) |
| `dist\social-dx-windows\backend\ffmpeg\ffmpeg.exe` | 220.37 MB | Bundled FFmpeg 9.1 full build |
| `dist\social-dx-windows\backend\ffmpeg\ffprobe.exe` | 220.17 MB | Bundled FFprobe 9.1 full build |

### Launching
- **Installed App:** Open **Social DX** from the Windows Start Menu or Desktop shortcut (`%LOCALAPPDATA%\Programs\Social DX\social_dx.exe`). No browser or manual backend command is required.
- **Rebuilding Installer:**
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\package_windows.ps1
  ```

### User Data Locations (Packaged Mode)
- Downloads: `%USERPROFILE%\Downloads\Social DX`
- SQLite Database: `%LOCALAPPDATA%\Social DX\social_dx.db`
- Backend Log: `%LOCALAPPDATA%\Social DX\logs\backend.log`

## 5. Verification Summary

- **Backend:** `pytest -v` (`156 passed, 1 warning`, including 4 real non-mocked FFmpeg 9.1 tests in `test_real_ffmpeg_integration.py` covering probe, MP4/MKV/WebM merging/remuxing, MP3/M4A/WAV/FLAC/OPUS extraction, and API capability exposure), `ruff check app tests packaging` (`All checks passed!`), and `python -m app.doctor` (all 6 `[PASS]`, including `ffmpeg_toolchain=C:\src\ffmpeg\bin\ffmpeg.EXE`).
- **Frontend:** `flutter gen-l10n` (exit `0`), `flutter analyze` (`No issues found!`), `flutter test -r expanded` (`30 passed`, including 40 mobile/tablet/desktop viewport × route × EN/AR RTL overflow checks), and `flutter build web --release --no-pub` (`Wasm dry run succeeded`).
- **Native Windows & Installer Smoke Checks (Stripped System `PATH`):**
  - Silent install (`INSTALL_EXIT=0`), all files & Start Menu / Desktop `.lnk` shortcuts verified.
  - Installed `social_dx.exe` opened native Win32 window (`Social DX`, `1280×720`), spawned windowless `social-dx-backend.exe` (`MainWindowHandle=0`, no `cmd`/`powershell`/browser children), reported `ffmpeg_available: true`, `ffprobe_available: true`, all 3 video containers and 5 audio formats, and enforced `401` without `X-Social-DX-Token`.
  - Direct bundled `ffmpeg.exe` + `ffprobe.exe` execution synthesized H.264+AAC MP4 (`34,389` bytes) and extracted 128 kbps MP3 (`17,180` bytes, `codec_name=mp3`) with developer `PATH` removed.
  - Clean shutdown & second-launch restart both terminated `social_dx.exe` and `social-dx-backend.exe` with zero orphan processes.
  - Silent uninstall (`UNINSTALL_EXIT=0`) removed executable and both shortcuts cleanly, followed by clean reinstall.

## 6. Known Limitations

- **Android SDK:** Not installed on this Windows host (`flutter doctor` reports Android toolchain missing), so Android APKs were not compiled locally; responsive mobile layouts were verified via Flutter widget tests (`360×800` and `390×844` in EN/AR RTL).
- **Live Platform Extraction:** Real-world social platform download testing (YouTube, Facebook, Instagram, TikTok, Snapchat, X) is scheduled as **Phase 2**.
- **Code Signing & Auto-Update:** The installer is currently unsigned (SmartScreen may show an unknown publisher prompt on other PCs) and does not yet include an automatic updater; both are scoped for **Phase 5**.
