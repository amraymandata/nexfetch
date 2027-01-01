# NexFetch — Ultra-Fast Media Downloader

Universal cross-platform social media downloader supporting YouTube, Facebook, Instagram, TikTok, Snapchat, X (Twitter), Pinterest, LinkedIn, and direct image URLs. Built with a Python/FastAPI backend and a Flutter Material Design 3 frontend.

> **Current Stage:** NexFetch v1.0 — Minimal **Home** UI with inline media preview, merged **Downloads** view, clean user-friendly interface, Pinterest & LinkedIn extractors, Instagram login support, responsive EN/AR RTL layouts, bundled FFmpeg 9.1, standalone windowless sidecar, and Inno Setup Windows installer (`dist\NexFetch-Setup-1.0.0.exe`).

## Project Structure

```text
projectx/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI dependency injection and versioned v1 REST routes
│   │   ├── core/           # Configuration, SSRF/DNS-rebinding guards, logging, exceptions
│   │   ├── extractors/     # YouTube, Facebook, Instagram, TikTok, Snapchat, X, Pinterest, LinkedIn, DirectImage + shared helpers
│   │   ├── downloaders/    # YtDlpDownloader, ImageDownloader, persistent DownloadManager
│   │   ├── processors/     # FFmpegMediaProcessor, ImageProcessor, capability rules
│   │   ├── services/       # URLAnalyzerService, DownloadService, SettingsService
│   │   ├── models/         # Enums and Pydantic schemas for analysis, collections, downloads, & settings
│   │   └── database/       # Phase 5 SQLite engine, WAL configuration, ORM models, & repositories
│   ├── tests/              # Unit and API integration tests (mocked media payloads + real SQLite persistence tests)
│   ├── pyproject.toml
│   └── requirements.txt
├── frontend/               # Flutter Material Design 3 client (EN + AR / RTL)
│   ├── lib/
│   │   ├── app/            # GoRouter configuration, responsive NavigationRail/Bar shell, MD3 themes
│   │   ├── core/           # Dio ApiClient, ApiException mapping, design tokens, URL/format/file utils
│   │   ├── features/       # dashboard, media_analysis, downloads, history, settings screens
│   │   ├── l10n/           # ARB translation bundles (English + Arabic) & generated AppLocalizations
│   │   └── shared/         # Typed models, repositories, Riverpod Notifier providers, shared widgets
│   ├── test/               # Deterministic unit, widget, RTL/localization, and mocked integration tests
│   └── tool/               # Live local FastAPI API contract smoke verifier
├── docs/
│   ├── architecture.md     # Full-stack architecture, SQLite persistence, security guards, & Flutter layering
│   ├── api.md              # REST API v1 reference (including history search, rename, clear, & settings)
│   ├── phase-3.md          # Phase 3 social platform integration report & guide
│   ├── phase-4.md          # Phase 4 Flutter frontend architecture, setup, and verification guide
│   ├── phase-5.md          # Phase 5 database persistence, history, settings, & EN/AR RTL guide
│   ├── phase-6.md          # Phase 6 packaging scripts, mobile feasibility, & Web assessment
│   ├── phase-7.md          # Phase 7 optimization, security hardening, & production checklist
│   ├── phase-7.1.md        # Phase 7.1 Home redesign, FFmpeg 9.1, & native Windows installer verification
│   └── phases/
│       ├── phase-1.md      # Phase 1 summary
│       └── phase-2.md      # Phase 2 summary
├── scripts/
│   ├── run_backend.ps1
│   ├── run_backend.sh
│   ├── package_web.ps1
│   ├── package_windows.ps1
│   ├── install_windows_build_deps.ps1
│   ├── generate_app_icon.py
│   ├── package_linux.sh
│   └── package_macos.sh
├── installer/
│   └── social_dx.iss       # Inno Setup 6 Windows installer definition
├── LICENSE
└── README.md
```

## Quick Start (Backend — Phase 3)

### Prerequisites
- Python `>=3.12` (verified on Python `3.15.2` with `uv`)
- Optional system binaries for video merging & audio transcoding: `ffmpeg` and `ffprobe` on `PATH` (or configured via `SOCIAL_DX_FFMPEG_PATH` and `SOCIAL_DX_FFPROBE_PATH`)

### Setup & Run

Using `uv`:

```powershell
cd backend
uv venv .venv --python 3.15
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```

Start the FastAPI development server:

```powershell
# Windows PowerShell
.\scripts\run_backend.ps1
```

```bash
# Linux / macOS
./scripts/run_backend.sh
```

API interactive documentation is available while running at:
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`

### Run Automated Tests & Linter (Backend)

```powershell
cd backend
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\ruff.exe check app tests
```

## Quick Start (Frontend — Phase 4)

### Prerequisites
- Flutter `3.50.4` (Dart `3.14.4`) on `PATH` (see [docs/phase-4.md](docs/phase-4.md) for Windows Visual Studio C++ and Developer Mode prerequisites for native desktop compilation)
- Google Chrome or Edge for Flutter Web development
- Running Social DX FastAPI backend (default `http://127.0.0.1:8000`)

### Run & Verify

```powershell
cd frontend
flutter pub get
flutter analyze
flutter test -r expanded
flutter run -d chrome
```

## Platform Support Matrix (Phase 3)

| Platform | Status | Supported Content (Public Only) | Notes / Limitations |
|---|---|---|---|
| YouTube | `active` | Video, Audio | Single videos/Shorts; playlists excluded |
| Facebook | `active` | Video, Reels, Audio, Image posts | `fb.watch` & `/share/*` redirects validated safely; no private/group posts |
| Instagram | `active` | Reels, Video, Images, Ordered Carousels | Carousels preserve slide order; Stories & private posts rejected (`403`) |
| TikTok | `active` | Video, Audio, Photo slideshows | `vm.tiktok.com` / `vt.tiktok.com` redirects validated; no geo-bypass or private |
| Snapchat | `partial` | Public Spotlight & supported web links | Conservative partial support; private/Stories unsupported |
| X (Twitter) | `active` | Video, GIFs, Audio, Single & Multi-Images | Supports `x.com`, `twitter.com`, `t.co`; preserves image ordering |
| Direct | `active` | Direct JPG/PNG/WEBP & public galleries | Excludes social domains; SSRF & DNS-rebinding guarded |

## Roadmap

- **Phase 1 (Implemented):** FastAPI backend foundation, URL validation & SSRF protection, platform detection, YouTube analysis & download manager.
- **Phase 2 (Implemented):** FFmpeg/FFprobe processor abstraction, adaptive merging (`MP4`/`WebM`/`MKV`), audio extraction & transcoding (`MP3`/`M4A`/`WAV`/`FLAC`/`OPUS`), single/gallery image downloading.
- **Phase 3 (Implemented):** Platform extractors for Facebook, Instagram, TikTok, Snapchat (`partial`), and X (Twitter), ordered mixed collections, DNS-rebinding defense, and rate-limit/network error classification.
- **Phase 4 (Implemented):** Flutter Material Design 3 frontend (Dashboard, Media Analysis, Download Manager, Session History, Settings).
- **Phase 5 (Implemented):** SQLite + SQLAlchemy persistence, durable history search/rename/clear, persisted settings sync, and English & Arabic (RTL) localization.
- **Phase 6 (Implemented):** Windows/Linux/macOS desktop packaging specs & scripts, Android & iOS native configurations + feasibility assessment, and Web browser download compatibility (`GET /downloads/{id}/file`, `flutter build web`).
- **Phase 7 (Implemented):** Production hardening, bounded TTL analysis cache, scoped Flutter rebuilds, `python -m app.doctor` preflight CLI, HTTP security headers, `.env.example`, `Dockerfile` / `docker-compose.yml`, and full regression verification.
- **Phase 7.1 / Final Windows Verification (Implemented):** Minimal **Home** redesign (`Dashboard` → `Home`), responsive mobile/tablet/desktop EN/AR RTL polish, FFmpeg 9.1 real integration tests, desktop backend sidecar with `X-Social-DX-Token` + Win32 Job Object cleanup, standalone `social-dx-backend.exe` + bundled FFmpeg, native `social_dx.exe`, and verified Inno Setup installer (`dist\SocialDX-Setup-1.0.0.exe`).

## License

MIT — see [LICENSE](LICENSE).
"# nexfetch" 
"# nexfetch" 
"# nexfetch" 
