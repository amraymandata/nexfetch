"""Real FFmpeg/FFprobe integration tests using synthesized deterministic media fixtures."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.models.enums import AudioOutputFormat, VideoContainer
from app.processors.ffmpeg import FFmpegMediaProcessor


def _find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    win_default = Path(r"C:\src\ffmpeg\bin") / f"{name}.exe"
    if win_default.is_file():
        return str(win_default)
    return None


def _run_ffmpeg(ffmpeg_bin: str, args: list[str]) -> None:
    kwargs: dict[str, object] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    result = subprocess.run(
        [ffmpeg_bin, "-y", "-nostdin", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        **kwargs,
    )
    if result.returncode != 0:
        raise AssertionError(f"FFmpeg fixture generation failed: {result.stderr}")


FFMPEG_BIN = _find_binary("ffmpeg")
FFPROBE_BIN = _find_binary("ffprobe")

pytestmark = pytest.mark.skipif(
    FFMPEG_BIN is None or FFPROBE_BIN is None,
    reason="Real FFmpeg/FFprobe binaries are not available on this host.",
)


@pytest.fixture(scope="module")
def media_fixtures(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    assert FFMPEG_BIN is not None
    out_dir = tmp_path_factory.mktemp("real_ffmpeg_fixtures")

    video_h264 = out_dir / "video_h264.mp4"
    video_vp9 = out_dir / "video_vp9.webm"
    audio_aac = out_dir / "audio_aac.m4a"
    audio_opus = out_dir / "audio_opus.webm"
    muxed_source = out_dir / "muxed_source.mp4"

    _run_ffmpeg(
        FFMPEG_BIN,
        [
            "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=15",
            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            str(video_h264),
        ],
    )
    _run_ffmpeg(
        FFMPEG_BIN,
        [
            "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=15",
            "-an", "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8",
            str(video_vp9),
        ],
    )
    _run_ffmpeg(
        FFMPEG_BIN,
        [
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1",
            "-vn", "-c:a", "aac", "-b:a", "128k",
            str(audio_aac),
        ],
    )
    _run_ffmpeg(
        FFMPEG_BIN,
        [
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
            "-vn", "-c:a", "libopus", "-b:a", "128k",
            str(audio_opus),
        ],
    )
    _run_ffmpeg(
        FFMPEG_BIN,
        [
            "-i", str(video_h264),
            "-i", str(audio_aac),
            "-c", "copy",
            str(muxed_source),
        ],
    )

    return {
        "video_h264": video_h264,
        "video_vp9": video_vp9,
        "audio_aac": audio_aac,
        "audio_opus": audio_opus,
        "muxed_source": muxed_source,
    }


@pytest.mark.asyncio
async def test_real_ffmpeg_capabilities_and_probe(media_fixtures: dict[str, Path]) -> None:
    processor = FFmpegMediaProcessor(ffmpeg_path=FFMPEG_BIN, ffprobe_path=FFPROBE_BIN)
    await processor.initialize()

    caps = processor.get_capabilities()
    assert caps.ffmpeg_available is True
    assert caps.ffprobe_available is True
    assert caps.ffmpeg_version is not None and "ffmpeg" in caps.ffmpeg_version.lower()
    assert set(caps.supported_video_containers) == {
        VideoContainer.MP4,
        VideoContainer.WEBM,
        VideoContainer.MKV,
    }
    assert set(caps.supported_audio_formats) == {
        AudioOutputFormat.MP3,
        AudioOutputFormat.M4A,
        AudioOutputFormat.WAV,
        AudioOutputFormat.FLAC,
        AudioOutputFormat.OPUS,
    }

    probe = await processor.probe(media_fixtures["muxed_source"])
    assert probe.width == 320
    assert probe.height == 240
    assert probe.video_codec == "h264"
    assert probe.audio_codec == "aac"
    assert probe.duration_seconds is not None and 0.8 <= probe.duration_seconds <= 1.5


@pytest.mark.asyncio
async def test_real_ffmpeg_merge_and_remux_containers(
    media_fixtures: dict[str, Path],
    tmp_path: Path,
) -> None:
    processor = FFmpegMediaProcessor(ffmpeg_path=FFMPEG_BIN, ffprobe_path=FFPROBE_BIN)
    await processor.initialize()

    mp4_out = await processor.merge_streams(
        media_fixtures["video_h264"],
        media_fixtures["audio_aac"],
        tmp_path / "merged.mp4",
        container=VideoContainer.MP4,
        duration_seconds=1.0,
    )
    mp4_probe = await processor.probe(mp4_out)
    assert mp4_out.is_file() and mp4_out.stat().st_size > 0
    assert mp4_probe.video_codec == "h264"
    assert mp4_probe.audio_codec == "aac"

    mkv_out = await processor.merge_streams(
        media_fixtures["video_h264"],
        media_fixtures["audio_opus"],
        tmp_path / "merged.mkv",
        container=VideoContainer.MKV,
        duration_seconds=1.0,
    )
    mkv_probe = await processor.probe(mkv_out)
    assert mkv_out.is_file() and mkv_out.stat().st_size > 0
    assert mkv_probe.video_codec == "h264"
    assert mkv_probe.audio_codec == "opus"

    webm_out = await processor.merge_streams(
        media_fixtures["video_vp9"],
        media_fixtures["audio_opus"],
        tmp_path / "merged.webm",
        container=VideoContainer.WEBM,
        duration_seconds=1.0,
    )
    webm_probe = await processor.probe(webm_out)
    assert webm_out.is_file() and webm_out.stat().st_size > 0
    assert webm_probe.video_codec == "vp9"
    assert webm_probe.audio_codec == "opus"


@pytest.mark.asyncio
async def test_real_ffmpeg_audio_extraction_all_formats(
    media_fixtures: dict[str, Path],
    tmp_path: Path,
) -> None:
    processor = FFmpegMediaProcessor(ffmpeg_path=FFMPEG_BIN, ffprobe_path=FFPROBE_BIN)
    await processor.initialize()

    expectations = [
        (AudioOutputFormat.MP3, 192, "mp3"),
        (AudioOutputFormat.M4A, 128, "aac"),
        (AudioOutputFormat.WAV, None, "pcm_s16le"),
        (AudioOutputFormat.FLAC, None, "flac"),
        (AudioOutputFormat.OPUS, 128, "opus"),
    ]

    for fmt, bitrate, expected_codec in expectations:
        out = await processor.transcode_audio(
            media_fixtures["muxed_source"],
            tmp_path / f"extracted.{fmt.value}",
            target_format=fmt,
            bitrate_kbps=bitrate,
            duration_seconds=1.0,
        )
        assert out.is_file() and out.stat().st_size > 0
        probed = await processor.probe(out)
        assert probed.audio_codec == expected_codec
        assert probed.video_codec is None


def test_real_ffmpeg_capabilities_exposed_via_api(test_settings: Settings) -> None:
    processor = FFmpegMediaProcessor(ffmpeg_path=FFMPEG_BIN, ffprobe_path=FFPROBE_BIN)
    app = create_app(test_settings, media_processor=processor)

    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        h_body = health.json()
        assert h_body["capabilities"]["ffmpeg_available"] is True
        assert h_body["capabilities"]["ffprobe_available"] is True

        caps = client.get("/api/v1/capabilities")
        assert caps.status_code == 200
        c_body = caps.json()
        assert c_body["ffmpeg_available"] is True
        assert c_body["ffprobe_available"] is True
        assert c_body["supported_video_containers"] == ["mp4", "webm", "mkv"]
        assert c_body["supported_audio_formats"] == ["mp3", "m4a", "wav", "flac", "opus"]
