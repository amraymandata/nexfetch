"""Phase 7.1 unit tests: local API token middleware and frozen-mode CLI defaults."""

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import apply_environment, find_bundled_binary, parse_args
from app.core.config import Settings
from app.extractors.youtube import YouTubeExtractor
from app.main import create_app


def test_local_api_token_middleware_protects_api_routes(test_settings: Settings) -> None:
    secured = test_settings.model_copy(update={"api_token": "secret-token-1234567890"})
    app = create_app(secured, extractors=[YouTubeExtractor()], downloaders=[])

    with TestClient(app) as client:
        # Health remains open for readiness probing.
        health = client.get("/api/v1/health")
        assert health.status_code == 200

        # Protected API routes require X-Social-DX-Token.
        missing = client.get("/api/v1/platforms")
        assert missing.status_code == 401
        assert missing.json()["error"]["code"] == "UNAUTHORIZED"

        wrong = client.get("/api/v1/platforms", headers={"X-Social-DX-Token": "wrong-token"})
        assert wrong.status_code == 401
        assert wrong.json()["error"]["code"] == "UNAUTHORIZED"

        valid = client.get(
            "/api/v1/platforms",
            headers={"X-Social-DX-Token": "secret-token-1234567890"},
        )
        assert valid.status_code == 200

        # CORS preflight bypasses token check.
        preflight = client.options(
            "/api/v1/platforms",
            headers={
                "Origin": "http://127.0.0.1:8080",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code != 401


def test_cli_frozen_defaults_and_bundled_ffmpeg_discovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_local_appdata = tmp_path / "localappdata"
    fake_home = tmp_path / "home"
    fake_local_appdata.mkdir()
    fake_home.mkdir()

    for var in (
        "SOCIAL_DX_DOWNLOAD_DIR",
        "SOCIAL_DX_DATABASE_PATH",
        "SOCIAL_DX_ENVIRONMENT",
        "SOCIAL_DX_HOST",
        "SOCIAL_DX_PORT",
        "SOCIAL_DX_FFMPEG_PATH",
        "SOCIAL_DX_FFPROBE_PATH",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setenv("LOCALAPPDATA", str(fake_local_appdata))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("HOME", str(fake_home))

    args = parse_args(["--host", "127.0.0.1", "--port", "8765"])
    apply_environment(args, frozen=True)

    expected_dl = (fake_home / "Downloads" / "NexFetch").resolve()
    expected_db = (fake_local_appdata / "NexFetch" / "social_dx.db").resolve()
    assert Path(os.environ["SOCIAL_DX_DOWNLOAD_DIR"]) == expected_dl
    assert Path(os.environ["SOCIAL_DX_DATABASE_PATH"]) == expected_db
    assert os.environ["SOCIAL_DX_ENVIRONMENT"] == "production"

    # Bundled FFmpeg discovery locates ffmpeg/ffmpeg.exe (or posix name) inside base dir.
    bundled_dir = tmp_path / "bundle" / "ffmpeg"
    bundled_dir.mkdir(parents=True)
    exe_path = bundled_dir / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
    exe_path.write_bytes(b"stub")
    assert find_bundled_binary("ffmpeg", base=tmp_path / "bundle") == exe_path
