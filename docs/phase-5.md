# Social DX — Phase 5: SQLite Persistence, History, Settings & EN/AR RTL Localization

## 1. Overview

Phase 5 adds durable local persistence and multilingual support across both backend and frontend while keeping all Phases 1–4 security guarantees and REST API compatibility intact:

- **Backend Persistence (`SQLite + SQLAlchemy 2.x`):** Download history (`download_tasks`) and user preferences (`app_settings`) survive server restarts cleanly, including startup recovery of interrupted tasks and retrying historical failed/cancelled jobs.
- **File Organization & Management:** Configurable organization by platform and/or media type (`video/`, `audio/`, `image/`, `gallery/`), collision-safe & traversal-safe single-file renaming (`POST /api/v1/downloads/{id}/rename`), search filtering, and selective history clearing (`POST /api/v1/downloads/clear-history`).
- **Frontend Sync & Bilingual Localization:** Full English (`en`, LTR) and Arabic (`ar`, RTL) translations via Flutter `gen-l10n` + `flutter_localizations`, synced seamlessly between `SharedPreferences` and `/api/v1/settings`.

## 2. Backend Architecture & Database Layer

```text
backend/app/database/
├── __init__.py
├── base.py            # SQLAlchemy DeclarativeBase
├── engine.py          # create_sqlite_engine (WAL mode + FK + synchronous=NORMAL), session factory
├── orm_models.py      # DownloadTaskRecord (with serialized DownloadJob fields), AppSettingsRecord
└── repositories.py    # DownloadHistoryRepository, SettingsRepository
```

### Dependencies Added
- **Backend (`pyproject.toml` & `requirements.txt`):** `sqlalchemy>=2.0.36` (resolved `sqlalchemy==2.1.10`) using Python's built-in `sqlite3` driver.
- **Frontend (`pubspec.yaml`):** `flutter_localizations` (`sdk: flutter`) + `generate: true` with [l10n.yaml](file:///d:/AmrAyman/projectx/frontend/l10n.yaml).

### Key Interfaces & API Additions
- `DownloadHistoryRepository`: `upsert_task`, `get_snapshot`, `load_all_snapshots`, `list_tasks(status, platform, q, limit, offset)`, `mark_interrupted_on_startup`, `delete_task`, `clear_history`, `prune_terminal_tasks`.
- `SettingsRepository` + `SettingsService`: singleton row `app_settings (id=1)` + dynamic update to `DownloadManager.set_max_concurrent_downloads(...)`.
- Shared helper `resolve_job_output_directory(job)` in `app/downloaders/base.py`: used uniformly by both `YtDlpDownloader` and `ImageDownloader` with `resolve_unique_path_in_dir(...)` in `app/core/security.py`.
- REST endpoints added/enhanced:
  - `GET /api/v1/health`: includes `"history_persistence": "sqlite"`
  - `GET /api/v1/downloads`: supports `?status=`, `?platform=`, `?q=`, `?limit=`, `?offset=`
  - `POST /api/v1/downloads/{download_id}/rename`
  - `POST /api/v1/downloads/clear-history`
  - `GET /api/v1/settings` and `PUT /api/v1/settings` (CORS `allow_methods` updated to include `PUT`)

## 3. Security & Compatibility Guarantees

- **No local filesystem exposure:** Settings API never accepts or exposes arbitrary server host directories or directory traversal probes; `download_dir` remains controlled strictly by server environment configuration (`SOCIAL_DX_DOWNLOAD_DIR`).
- **Safe file rename:** Validates extension preservation, `sanitize_filename`, collision-free naming (`Name (1).mp4`), and `is_relative_to(resolved_download_dir)`.
- **Backward compatibility:** Default settings keep `organize_by_platform=True` and `organize_by_media_type=False` so existing output paths (`<platform>/<filename>`) stay unchanged unless opted in. Direct unit tests constructing `DownloadManager` without repositories continue functioning cleanly.

## 4. Flutter Localization & RTL Layout Support

- Translation bundles: [app_en.arb](file:///d:/AmrAyman/projectx/frontend/lib/l10n/app_en.arb) and [app_ar.arb](file:///d:/AmrAyman/projectx/frontend/lib/l10n/app_ar.arb), generating typed `AppLocalizations` under `lib/l10n/generated/` cleanly without deprecated `flutter_gen` synthetic packages.
- Reactive switching in Settings (or Dashboard header toggle) flips `MaterialApp.router` `locale`, translating navigation tabs, Dashboard, Media Analysis, Download Manager, History, Settings, dialogs, and status badges cleanly into Arabic RTL while keeping URL input fields `TextDirection.ltr`.

## 5. Verification Commands

```powershell
# Backend tests & linter (Phases 1-5)
cd backend
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\ruff.exe check app tests

# Frontend localization, static analysis, unit/widget tests & Web build
cd frontend
flutter gen-l10n
flutter analyze
flutter test -r expanded
flutter build web --no-pub
```
