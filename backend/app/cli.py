"""CLI entrypoint module for standalone/packaged Social DX backend binaries.

When frozen with PyInstaller (the Windows desktop sidecar), the backend:

* defaults to per-user storage (``~/Downloads/Social DX`` and ``%LOCALAPPDATA%/Social DX``)
  instead of paths relative to the current working directory,
* auto-detects FFmpeg/FFprobe shipped next to the executable in ``ffmpeg/``,
* can redirect stdout/stderr to a log file (windowless GUI-subsystem builds have no console).

The optional local API token is read from the ``SOCIAL_DX_API_TOKEN`` environment variable
only (never from argv) so it is not visible in process listings.
"""

import argparse
import os
import sys
from pathlib import Path

APP_DIR_NAME = "NexFetch"


def is_frozen() -> bool:
    """Return True when running from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """Directory containing the running executable (frozen) or the backend package root."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def default_user_data_dir() -> Path:
    """Per-user writable application data directory."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / APP_DIR_NAME


def default_user_download_dir() -> Path:
    """Per-user default download directory for packaged desktop builds."""
    return Path.home() / "Downloads" / APP_DIR_NAME


def find_bundled_binary(name: str, base: Path | None = None) -> Path | None:
    """Locate an FFmpeg-family binary shipped alongside the packaged backend."""
    root = base or bundle_dir()
    exe_name = f"{name}.exe" if sys.platform == "win32" else name
    for candidate in (root / "ffmpeg" / exe_name, root / "ffmpeg" / "bin" / exe_name):
        if candidate.is_file():
            return candidate
    return None


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI runtime arguments for packaged backend execution."""
    parser = argparse.ArgumentParser(description="Run NexFetch local service.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host address")
    parser.add_argument("--port", type=int, default=8000, help="Listen port")
    parser.add_argument(
        "--download-dir",
        default=None,
        help="Override target downloads directory (sets SOCIAL_DX_DOWNLOAD_DIR)",
    )
    parser.add_argument(
        "--database-path",
        default=None,
        help="Override SQLite database path (sets SOCIAL_DX_DATABASE_PATH)",
    )
    parser.add_argument(
        "--ffmpeg-path",
        default=None,
        help="Optional explicit path to ffmpeg binary",
    )
    parser.add_argument(
        "--ffprobe-path",
        default=None,
        help="Optional explicit path to ffprobe binary",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        help="Redirect backend stdout/stderr logging to this file",
    )
    return parser.parse_args(argv)


def apply_environment(args: argparse.Namespace, *, frozen: bool | None = None) -> None:
    """Translate CLI flags (and packaged-mode defaults) into SOCIAL_DX_* settings."""
    frozen = is_frozen() if frozen is None else frozen
    os.environ["SOCIAL_DX_HOST"] = args.host
    os.environ["SOCIAL_DX_PORT"] = str(args.port)

    download_dir = args.download_dir
    database_path = args.database_path
    if frozen:
        if not download_dir and "SOCIAL_DX_DOWNLOAD_DIR" not in os.environ:
            download_dir = str(default_user_download_dir())
        if not database_path and "SOCIAL_DX_DATABASE_PATH" not in os.environ:
            database_path = str(default_user_data_dir() / "social_dx.db")
        os.environ.setdefault("SOCIAL_DX_ENVIRONMENT", "production")

    if download_dir:
        os.environ["SOCIAL_DX_DOWNLOAD_DIR"] = str(Path(download_dir).expanduser().resolve())
    if database_path:
        os.environ["SOCIAL_DX_DATABASE_PATH"] = str(Path(database_path).expanduser().resolve())

    ffmpeg_path = args.ffmpeg_path
    ffprobe_path = args.ffprobe_path
    if frozen:
        if not ffmpeg_path and "SOCIAL_DX_FFMPEG_PATH" not in os.environ:
            bundled = find_bundled_binary("ffmpeg")
            ffmpeg_path = str(bundled) if bundled else None
        if not ffprobe_path and "SOCIAL_DX_FFPROBE_PATH" not in os.environ:
            bundled = find_bundled_binary("ffprobe")
            ffprobe_path = str(bundled) if bundled else None
    if ffmpeg_path:
        os.environ["SOCIAL_DX_FFMPEG_PATH"] = ffmpeg_path
    if ffprobe_path:
        os.environ["SOCIAL_DX_FFPROBE_PATH"] = ffprobe_path


def _redirect_output(log_file: str | None) -> None:
    """Send stdout/stderr to a log file (required for windowless builds)."""
    target = log_file
    if target is None and (sys.stdout is None or sys.stderr is None):
        target = str(default_user_data_dir() / "logs" / "backend.log")
    if target is None:
        return
    path = Path(target).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - lives for process
    sys.stdout = stream
    sys.stderr = stream


def main(argv: list[str] | None = None) -> None:
    """Configure environment overrides from CLI flags and launch Uvicorn."""
    args = parse_args(argv)
    _redirect_output(args.log_file)
    apply_environment(args)

    import uvicorn

    from app.main import create_app

    app = create_app()
    # Windowless builds have no TTY: disable colorized logs so the log file stays readable.
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", use_colors=False)


if __name__ == "__main__":
    main()
