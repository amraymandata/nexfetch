"""Unit tests for FFmpegMediaProcessor and bitrate capability derivation."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.core.exceptions import (
    FormatNotAvailableError,
    MediaProcessingError,
    MediaProcessingUnavailableError,
)
from app.models.analysis import AudioFormatOption
from app.models.enums import AudioOutputFormat, VideoContainer
from app.processors.base import ProcessorCapabilities
from app.processors.capabilities import build_audio_conversion_options
from app.processors.ffmpeg import FFmpegMediaProcessor


class _FakeStreamReader:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)

    async def readline(self) -> bytes:
        if self._lines:
            return self._lines.pop(0)
        return b""

    async def read(self) -> bytes:
        data = b"".join(self._lines)
        self._lines.clear()
        return data


class _FakeProcess:
    def __init__(
        self,
        *,
        returncode: int = 0,
        stdout_lines: list[bytes] | None = None,
        stderr_data: bytes = b"",
        on_start: Any = None,
        hang: bool = False,
    ) -> None:
        self.returncode: int | None = None if hang else returncode
        self._final_code = returncode
        self.stdout = _FakeStreamReader(stdout_lines or [])
        self.stderr = _FakeStreamReader([stderr_data] if stderr_data else [])
        self.terminated = False
        self.killed = False
        self._hang = hang
        if on_start:
            on_start()

    async def communicate(self) -> tuple[bytes, bytes]:
        out = await self.stdout.read()
        err = await self.stderr.read()
        return out, err

    async def wait(self) -> int:
        if self._hang and not (self.terminated or self.killed):
            await asyncio.sleep(5)
        if self.returncode is None:
            self.returncode = self._final_code
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


def _make_processor_with_fake_binaries(
    tmp_path: Path, subprocess_exec: Any
) -> FFmpegMediaProcessor:
    ffmpeg_bin = tmp_path / "ffmpeg"
    ffprobe_bin = tmp_path / "ffprobe"
    ffmpeg_bin.write_text("stub")
    ffprobe_bin.write_text("stub")
    return FFmpegMediaProcessor(
        ffmpeg_path=str(ffmpeg_bin),
        ffprobe_path=str(ffprobe_bin),
        timeout_seconds=10.0,
        subprocess_exec=subprocess_exec,
    )


@pytest.mark.asyncio
async def test_ffmpeg_initialize_discovers_version_and_encoders(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    async def _fake_exec(*args: str, **_kwargs: Any) -> _FakeProcess:
        calls.append(list(args))
        if "-version" in args:
            return _FakeProcess(stdout_lines=[b"ffmpeg version 7.1-test\n"])
        if "-encoders" in args:
            return _FakeProcess(
                stdout_lines=[
                    b" A....D libmp3lame           MP3\n",
                    b" A....D aac                  AAC\n",
                    b" A....D pcm_s16le            WAV\n",
                    b" A....D flac                 FLAC\n",
                ]
            )
        return _FakeProcess()

    proc = _make_processor_with_fake_binaries(tmp_path, _fake_exec)
    await proc.initialize()
    caps = proc.get_capabilities()

    assert caps.ffmpeg_available is True
    assert caps.ffprobe_available is True
    assert caps.ffmpeg_version == "ffmpeg version 7.1-test"
    assert caps.supported_video_containers == (
        VideoContainer.MP4,
        VideoContainer.WEBM,
        VideoContainer.MKV,
    )
    # libopus was absent from -encoders output, so OPUS must not be advertised
    assert AudioOutputFormat.MP3 in caps.supported_audio_formats
    assert AudioOutputFormat.OPUS not in caps.supported_audio_formats


@pytest.mark.asyncio
async def test_ffprobe_parses_stream_and_format_metadata(tmp_path: Path) -> None:
    sample_file = tmp_path / "sample.mp4"
    sample_file.write_bytes(b"mp4-bytes")

    probe_json = json.dumps(
        {
            "format": {"duration": "125.5", "format_name": "mov,mp4,m4a"},
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080},
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "bit_rate": "192000",
                    "sample_rate": "44100",
                },
            ],
        }
    ).encode("utf-8")

    async def _fake_exec(*_args: str, **_kwargs: Any) -> _FakeProcess:
        return _FakeProcess(stdout_lines=[probe_json])

    processor = _make_processor_with_fake_binaries(tmp_path, _fake_exec)
    result = await processor.probe(sample_file)

    assert result.duration_seconds == 125.5
    assert result.video_codec == "h264"
    assert result.audio_codec == "aac"
    assert result.width == 1920
    assert result.height == 1080
    assert result.audio_bitrate_kbps == 192
    assert result.sample_rate_hz == 44100


@pytest.mark.asyncio
async def test_merge_streams_chooses_copy_or_transcode_and_cleans_temp(tmp_path: Path) -> None:
    v_file = tmp_path / "video.mp4"
    a_file = tmp_path / "audio.m4a"
    v_file.write_bytes(b"v")
    a_file.write_bytes(b"a")

    recorded_cmds: list[list[str]] = []
    progress_seen: list[float | None] = []

    async def _fake_exec(*args: str, **_kwargs: Any) -> _FakeProcess:
        cmd = list(args)
        recorded_cmds.append(cmd)
        temp_out = Path(cmd[-1])

        def _create_out() -> None:
            temp_out.write_bytes(b"merged-bytes")

        return _FakeProcess(
            stdout_lines=[b"out_time_us=5000000\n", b"progress=end\n"],
            on_start=_create_out,
        )

    processor = _make_processor_with_fake_binaries(tmp_path, _fake_exec)

    # Compatible H264 + AAC -> MP4 uses lossless stream copy
    out_mp4 = tmp_path / "out.mp4"
    result_mp4 = await processor.merge_streams(
        v_file,
        a_file,
        out_mp4,
        container=VideoContainer.MP4,
        video_codec="avc1.640028",
        audio_codec="mp4a.40.2",
        duration_seconds=10.0,
        on_progress=progress_seen.append,
    )
    assert result_mp4.is_file()
    assert "-c:v" in recorded_cmds[-1]
    assert recorded_cmds[-1][recorded_cmds[-1].index("-c:v") + 1] == "copy"
    assert recorded_cmds[-1][recorded_cmds[-1].index("-c:a") + 1] == "copy"
    assert 50.0 in progress_seen
    assert not list(tmp_path.glob(".tmp_*"))

    # Incompatible VP9 + Opus -> MP4 transcodes video & audio cleanly
    out_mp4_conv = tmp_path / "out_conv.mp4"
    await processor.merge_streams(
        v_file,
        a_file,
        out_mp4_conv,
        container=VideoContainer.MP4,
        video_codec="vp9",
        audio_codec="opus",
    )
    assert recorded_cmds[-1][recorded_cmds[-1].index("-c:v") + 1] == "libx264"
    assert recorded_cmds[-1][recorded_cmds[-1].index("-c:a") + 1] == "aac"

    # MKV always uses lossless stream copy
    out_mkv = tmp_path / "out.mkv"
    await processor.merge_streams(
        v_file,
        a_file,
        out_mkv,
        container=VideoContainer.MKV,
        video_codec="vp9",
        audio_codec="opus",
    )
    assert recorded_cmds[-1][recorded_cmds[-1].index("-c:v") + 1] == "copy"
    assert recorded_cmds[-1][recorded_cmds[-1].index("-c:a") + 1] == "copy"


@pytest.mark.asyncio
async def test_merge_streams_failure_and_cancellation_clean_temp_files(tmp_path: Path) -> None:
    v_file = tmp_path / "video.mp4"
    a_file = tmp_path / "audio.m4a"
    v_file.write_bytes(b"v")
    a_file.write_bytes(b"a")

    # Failure case cleans temp file
    async def _failing_exec(*args: str, **_kwargs: Any) -> _FakeProcess:
        temp_out = Path(args[-1])
        return _FakeProcess(
            returncode=1,
            stderr_data=b"invalid muxer stream",
            on_start=lambda: temp_out.write_bytes(b"partial"),
        )

    proc_fail = _make_processor_with_fake_binaries(tmp_path, _failing_exec)
    with pytest.raises(MediaProcessingError, match="invalid muxer stream"):
        await proc_fail.merge_streams(
            v_file,
            a_file,
            tmp_path / "failed.mp4",
            container=VideoContainer.MP4,
            video_codec="avc1",
            audio_codec="mp4a",
        )
    assert not list(tmp_path.glob(".tmp_*"))
    assert not (tmp_path / "failed.mp4").exists()

    # Cancellation case terminates subprocess and cleans temp file
    spawned: list[_FakeProcess] = []

    async def _hanging_exec(*args: str, **_kwargs: Any) -> _FakeProcess:
        temp_out = Path(args[-1])
        proc = _FakeProcess(
            hang=True,
            stdout_lines=[b"out_time_us=1000000\n"],
            on_start=lambda: temp_out.write_bytes(b"partial"),
        )
        spawned.append(proc)
        return proc

    proc_cancel = _make_processor_with_fake_binaries(tmp_path, _hanging_exec)
    with pytest.raises(asyncio.CancelledError):
        await proc_cancel.merge_streams(
            v_file,
            a_file,
            tmp_path / "cancelled.mp4",
            container=VideoContainer.MP4,
            video_codec="avc1",
            audio_codec="mp4a",
            is_cancelled=lambda: True,
        )
    assert spawned[0].terminated is True
    assert not list(tmp_path.glob(".tmp_*"))


@pytest.mark.asyncio
async def test_transcode_audio_formats_and_validation(tmp_path: Path) -> None:
    src = tmp_path / "src.webm"
    src.write_bytes(b"audio")
    cmds: list[list[str]] = []

    async def _fake_exec(*args: str, **_kwargs: Any) -> _FakeProcess:
        cmd = list(args)
        cmds.append(cmd)
        temp_out = Path(cmd[-1])
        return _FakeProcess(on_start=lambda: temp_out.write_bytes(b"audio-out"))

    processor = _make_processor_with_fake_binaries(tmp_path, _fake_exec)

    await processor.transcode_audio(
        src,
        tmp_path / "track.mp3",
        target_format=AudioOutputFormat.MP3,
        bitrate_kbps=192,
    )
    assert "libmp3lame" in cmds[-1]
    assert "192k" in cmds[-1]

    await processor.transcode_audio(
        src,
        tmp_path / "track.flac",
        target_format=AudioOutputFormat.FLAC,
    )
    assert "flac" in cmds[-1]

    with pytest.raises(FormatNotAvailableError):
        await processor.transcode_audio(
            src,
            tmp_path / "bad.wav",
            target_format=AudioOutputFormat.WAV,
            bitrate_kbps=320,
        )

    with pytest.raises(FormatNotAvailableError):
        await processor.transcode_audio(
            src,
            tmp_path / "bad.mp3",
            target_format=AudioOutputFormat.MP3,
            bitrate_kbps=500,
        )


def test_absent_ffmpeg_raises_unavailable_and_builds_no_conversion_options(
    tmp_path: Path,
) -> None:
    proc = FFmpegMediaProcessor(ffmpeg_path="nonexistent_ffmpeg_xyz", ffprobe_path="none_probe")
    caps = proc.get_capabilities()
    assert caps.ffmpeg_available is False
    assert caps.ffprobe_available is False
    assert build_audio_conversion_options(
        [AudioFormatOption(format_id="140", ext="m4a", abr=128.0)],
        caps,
        has_audio_source=True,
    ) == []


@pytest.mark.asyncio
async def test_absent_ffmpeg_merge_raises_service_unavailable(tmp_path: Path) -> None:
    proc = FFmpegMediaProcessor(ffmpeg_path="nonexistent_ffmpeg_xyz")
    with pytest.raises(MediaProcessingUnavailableError):
        await proc.merge_streams(
            tmp_path / "v.mp4",
            tmp_path / "a.m4a",
            tmp_path / "out.mp4",
            container=VideoContainer.MP4,
        )


def test_audio_conversion_options_respect_source_bitrate_ceiling() -> None:
    caps = ProcessorCapabilities(
        ffmpeg_available=True,
        ffprobe_available=True,
        supported_video_containers=(VideoContainer.MP4, VideoContainer.WEBM, VideoContainer.MKV),
        supported_audio_formats=tuple(AudioOutputFormat),
    )

    # 160 kbps max source -> only 128 kbps lossy tier is producible without fake upscaling
    opts_160 = build_audio_conversion_options(
        [AudioFormatOption(format_id="251", ext="webm", abr=160.0)],
        caps,
        has_audio_source=True,
    )
    by_fmt_160 = {o.format: o for o in opts_160}
    assert by_fmt_160[AudioOutputFormat.MP3].available_bitrates_kbps == [128]
    assert by_fmt_160[AudioOutputFormat.WAV].lossless is True
    assert by_fmt_160[AudioOutputFormat.WAV].available_bitrates_kbps == []

    # 320 kbps max source -> all 4 tiers producible
    opts_320 = build_audio_conversion_options(
        [AudioFormatOption(format_id="999", ext="m4a", abr=320.0)],
        caps,
        has_audio_source=True,
    )
    by_fmt_320 = {o.format: o for o in opts_320}
    assert by_fmt_320[AudioOutputFormat.MP3].available_bitrates_kbps == [128, 192, 256, 320]

    # 96 kbps max source (< 128) -> no inflated 128-320 kbps lossy tiers advertised
    opts_96 = build_audio_conversion_options(
        [AudioFormatOption(format_id="low", ext="m4a", abr=96.0)],
        caps,
        has_audio_source=True,
    )
    assert [o.format for o in opts_96] == [AudioOutputFormat.WAV, AudioOutputFormat.FLAC]
