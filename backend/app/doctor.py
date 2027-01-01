"""Production readiness diagnostic CLI (`python -m app.doctor`)."""

import importlib
import json
import os
import shutil
import sys
from dataclasses import asdict, dataclass

from app.core.config import Settings, get_settings
from app.database import check_db_connection, create_sqlite_engine, init_db


@dataclass(frozen=True)
class CheckResult:
    """Single diagnostic check outcome."""

    name: str
    status: str  # "pass" | "warn" | "fail"
    detail: str


def run_preflight(settings: Settings | None = None) -> list[CheckResult]:
    """Run all runtime, storage, dependency, and security readiness checks."""
    cfg = settings or get_settings()
    checks: list[CheckResult] = []

    py_ok = sys.version_info >= (3, 12)
    checks.append(
        CheckResult(
            name="python_version",
            status="pass" if py_ok else "fail",
            detail=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        )
    )

    # Core packages check
    required_pkgs = ["fastapi", "uvicorn", "pydantic", "sqlalchemy", "yt_dlp", "gallery_dl", "PIL"]
    missing = [pkg for pkg in required_pkgs if _try_import(pkg) is None]
    checks.append(
        CheckResult(
            name="python_dependencies",
            status="pass" if not missing else "fail",
            detail="all core packages importable" if not missing else f"missing: {missing}",
        )
    )

    # Download directory writability
    dl_dir = cfg.resolved_download_dir
    try:
        dl_dir.mkdir(parents=True, exist_ok=True)
        probe = dl_dir / ".socialdx_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        checks.append(CheckResult("download_dir", "pass", f"writable ({dl_dir})"))
    except OSError as exc:
        checks.append(CheckResult("download_dir", "fail", f"not writable ({exc})"))

    # SQLite DB check
    db_path = cfg.resolved_database_path
    try:
        engine = create_sqlite_engine(db_path)
        init_db(engine)
        ok = check_db_connection(engine)
        engine.dispose()
        checks.append(
            CheckResult(
                "sqlite_database",
                "pass" if ok else "fail",
                f"ready ({db_path})" if ok else f"failed SELECT 1 ({db_path})",
            )
        )
    except Exception as exc:
        checks.append(CheckResult("sqlite_database", "fail", f"database error: {exc}"))

    # Optional FFmpeg / FFprobe binaries
    ffmpeg = cfg.ffmpeg_path or shutil.which("ffmpeg")
    ffprobe = cfg.ffprobe_path or shutil.which("ffprobe")
    if ffmpeg and ffprobe:
        checks.append(CheckResult("ffmpeg_toolchain", "pass", f"ffmpeg={ffmpeg}"))
    else:
        checks.append(
            CheckResult(
                "ffmpeg_toolchain",
                "warn",
                "ffmpeg/ffprobe not found (adaptive merging & audio transcoding disabled)",
            )
        )

    # Production configuration sanity check
    if cfg.environment == "production" and cfg.debug:
        checks.append(
            CheckResult("production_debug", "warn", "debug=True while environment=production")
        )
    else:
        checks.append(
            CheckResult(
                "runtime_environment",
                "pass",
                f"env={cfg.environment}, host={cfg.host}:{cfg.port}",
            )
        )

    return checks


def _try_import(module_name: str):
    try:
        return importlib.import_module(module_name)
    except Exception:
        return None


def main() -> int:
    results = run_preflight()
    has_failure = any(r.status == "fail" for r in results)
    if "--json" in sys.argv[1:]:
        print(json.dumps([asdict(r) for r in results], indent=2))
    else:
        for res in results:
            tag = res.status.upper()
            print(f"[{tag:4}] {res.name}: {res.detail}")
    return 1 if has_failure else 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())
