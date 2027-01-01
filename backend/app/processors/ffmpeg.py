"""Asynchronous FFmpeg and FFprobe media processor implementation."""

import asyncio
import contextlib
import json
import logging
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app.core.exceptions import (
    FormatNotAvailableError,
    MediaProcessingError,
    MediaProcessingUnavailableError,
)
from app.models.enums import AudioOutputFormat, VideoContainer
from app.processors.base import (
    BaseMediaProcessor,
    MediaProbeResult,
    ProcessCancelCheck,
    ProcessorCapabilities,
    ProcessProgressCallback,
)

logger = logging.getLogger(__name__)

SubprocessExec = Callable[..., Awaitable[asyncio.subprocess.Process]]

# On Windows, prevent FFmpeg/FFprobe from flashing a console window when the backend runs
# as a windowless desktop sidecar (GUI-subsystem parent without an attached console).
_NO_WINDOW_KWARGS: dict[str, Any] = (
    {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
)

_MP4_COMPATIBLE_VIDEO = ("avc", "h264", "hev", "hvc", "hevc", "h265", "av01", "av1")
_MP4_COMPATIBLE_AUDIO = ("mp4a", "aac", "mp3")
_WEBM_COMPATIBLE_VIDEO = ("vp8", "vp9", "vp09", "av01", "av1")
_WEBM_COMPATIBLE_AUDIO = ("opus", "vorbis")
_LOSSY_AUDIO_BITRATES = frozenset({128, 192, 256, 320})

_AUDIO_ENCODER_MAP: dict[AudioOutputFormat, str] = {
    AudioOutputFormat.MP3: "libmp3lame",
    AudioOutputFormat.M4A: "aac",
    AudioOutputFormat.WAV: "pcm_s16le",
    AudioOutputFormat.FLAC: "flac",
    AudioOutputFormat.OPUS: "libopus",
}


def _codec_matches(codec: str | None, prefixes: tuple[str, ...]) -> bool:
    if not codec:
        return False
    lowered = codec.lower()
    return any(lowered.startswith(prefix) for prefix in prefixes)


def _resolve_binary(configured: str | None, default_name: str) -> str | None:
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
        resolved = shutil.which(configured)
        return resolved
    return shutil.which(default_name)


class FFmpegMediaProcessor(BaseMediaProcessor):
    """Non-blocking FFmpeg/FFprobe runner using asyncio subprocesses."""

    def __init__(
        self,
        *,
        ffmpeg_path: str | None = None,
        ffprobe_path: str | None = None,
        timeout_seconds: float = 300.0,
        subprocess_exec: SubprocessExec | None = None,
    ) -> None:
        self._ffmpeg_bin = _resolve_binary(ffmpeg_path, "ffmpeg")
        self._ffprobe_bin = _resolve_binary(ffprobe_path, "ffprobe")
        self._timeout_seconds = timeout_seconds
        self._subprocess_exec: SubprocessExec = subprocess_exec or asyncio.create_subprocess_exec
        self._ffmpeg_version: str | None = None
        self._available_encoders: set[str] | None = None

    def get_capabilities(self) -> ProcessorCapabilities:
        ffmpeg_ok = self._ffmpeg_bin is not None
        ffprobe_ok = self._ffprobe_bin is not None

        if not ffmpeg_ok:
            return ProcessorCapabilities(
                ffmpeg_available=False,
                ffprobe_available=ffprobe_ok,
                ffmpeg_version=None,
                supported_video_containers=(),
                supported_audio_formats=(),
            )

        if self._available_encoders is None:
            audio_formats = tuple(AudioOutputFormat)
        else:
            audio_formats = tuple(
                fmt
                for fmt, encoder in _AUDIO_ENCODER_MAP.items()
                if encoder in self._available_encoders
            )

        return ProcessorCapabilities(
            ffmpeg_available=True,
            ffprobe_available=ffprobe_ok,
            ffmpeg_version=self._ffmpeg_version,
            supported_video_containers=(
                VideoContainer.MP4,
                VideoContainer.WEBM,
                VideoContainer.MKV,
            ),
            supported_audio_formats=audio_formats,
        )

    async def initialize(self) -> None:
        """Probe FFmpeg version and compiled audio encoders asynchronously."""
        if not self._ffmpeg_bin:
            logger.info("FFmpeg binary not detected; merging and transcoding are disabled.")
            return

        version_out = await self._run_simple_command([self._ffmpeg_bin, "-version"])
        if version_out:
            first_line = version_out.splitlines()[0].strip()
            self._ffmpeg_version = first_line

        encoders_out = await self._run_simple_command(
            [self._ffmpeg_bin, "-encoders", "-v", "quiet"]
        )
        if encoders_out:
            detected: set[str] = set()
            for line in encoders_out.splitlines():
                stripped = line.strip()
                parts = stripped.split()
                if len(parts) >= 2 and len(parts[0]) == 6:
                    detected.add(parts[1])
            if detected:
                self._available_encoders = detected

    async def _run_simple_command(self, args: list[str]) -> str | None:
        try:
            proc = await self._subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **_NO_WINDOW_KWARGS,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10.0)
            if proc.returncode == 0:
                return stdout.decode("utf-8", errors="replace")
        except Exception as exc:
            logger.debug("Command probe failed (%s): %s", args[0], exc)
        return None

    async def probe(self, input_path: Path) -> MediaProbeResult:
        """Inspect media file streams and container metadata with FFprobe."""
        if not self._ffprobe_bin:
            raise MediaProcessingUnavailableError(
                "FFprobe binary is not available on this system."
            )
        if not input_path.is_file():
            raise MediaProcessingError(f"Input file does not exist: {input_path.name}")

        args = [
            self._ffprobe_bin,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(input_path),
        ]

        try:
            proc = await self._subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **_NO_WINDOW_KWARGS,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)
        except TimeoutError as exc:
            raise MediaProcessingError("Timed out while probing media file with FFprobe.") from exc
        except OSError as exc:
            raise MediaProcessingError(f"Failed to execute FFprobe: {exc}") from exc

        if proc.returncode != 0:
            err_msg = stderr.decode("utf-8", errors="replace").strip()
            raise MediaProcessingError(f"FFprobe failed: {err_msg or 'unknown error'}")

        try:
            payload: dict[str, Any] = json.loads(stdout.decode("utf-8", errors="replace"))
        except ValueError as exc:
            raise MediaProcessingError("FFprobe returned malformed JSON metadata.") from exc

        streams = payload.get("streams") or []
        fmt_info = payload.get("format") or {}

        video_stream = next(
            (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"),
            None,
        )
        audio_stream = next(
            (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"),
            None,
        )

        duration = _parse_float(fmt_info.get("duration"))
        audio_br_raw = _parse_float((audio_stream or {}).get("bit_rate"))
        sample_rate = _parse_int((audio_stream or {}).get("sample_rate"))

        return MediaProbeResult(
            duration_seconds=duration,
            video_codec=(video_stream or {}).get("codec_name"),
            audio_codec=(audio_stream or {}).get("codec_name"),
            width=_parse_int((video_stream or {}).get("width")),
            height=_parse_int((video_stream or {}).get("height")),
            audio_bitrate_kbps=int(round(audio_br_raw / 1000)) if audio_br_raw else None,
            sample_rate_hz=sample_rate,
            container_format=fmt_info.get("format_name"),
        )

    async def merge_streams(
        self,
        video_path: Path,
        audio_path: Path,
        output_path: Path,
        *,
        container: VideoContainer,
        video_codec: str | None = None,
        audio_codec: str | None = None,
        duration_seconds: float | None = None,
        on_progress: ProcessProgressCallback | None = None,
        is_cancelled: ProcessCancelCheck | None = None,
    ) -> Path:
        """Merge separate video and audio files into output_path using FFmpeg."""
        if not self._ffmpeg_bin:
            raise MediaProcessingUnavailableError(
                "FFmpeg is required to merge adaptive video and audio streams."
            )
        if not video_path.is_file() or not audio_path.is_file():
            raise MediaProcessingError("Missing input stream file(s) for merging.")

        v_codec = video_codec
        a_codec = audio_codec
        if (v_codec is None or a_codec is None) and self._ffprobe_bin:
            with contextlib.suppress(MediaProcessingError):
                if v_codec is None:
                    v_codec = (await self.probe(video_path)).video_codec
                if a_codec is None:
                    a_codec = (await self.probe(audio_path)).audio_codec

        codec_args = self._build_merge_codec_args(container, v_codec, a_codec)
        container_fmt = "matroska" if container == VideoContainer.MKV else container.value

        temp_output = output_path.with_name(f".tmp_{output_path.stem}.{container.value}")
        args = [
            self._ffmpeg_bin,
            "-y",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-progress",
            "pipe:1",
            "-nostats",
            "-i",
            str(video_path),
            "-i",
            str(audio_path),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            *codec_args,
            "-f",
            container_fmt,
            str(temp_output),
        ]

        return await self._execute_ffmpeg_to_output(
            args=args,
            temp_output=temp_output,
            final_output=output_path,
            duration_seconds=duration_seconds,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )

    async def transcode_audio(
        self,
        input_path: Path,
        output_path: Path,
        *,
        target_format: AudioOutputFormat,
        bitrate_kbps: int | None = None,
        duration_seconds: float | None = None,
        on_progress: ProcessProgressCallback | None = None,
        is_cancelled: ProcessCancelCheck | None = None,
    ) -> Path:
        """Extract/transcode audio into MP3, M4A, WAV, FLAC, or OPUS."""
        caps = self.get_capabilities()
        if not caps.ffmpeg_available or not self._ffmpeg_bin:
            raise MediaProcessingUnavailableError(
                "FFmpeg is required for audio extraction and transcoding."
            )
        if target_format not in caps.supported_audio_formats:
            raise FormatNotAvailableError(
                f"Audio format '{target_format.value}' is not supported by the installed FFmpeg."
            )
        if not input_path.is_file():
            raise MediaProcessingError("Missing input media file for audio extraction.")

        audio_args = self._build_audio_codec_args(target_format, bitrate_kbps)
        muxer_format = "ipod" if target_format == AudioOutputFormat.M4A else target_format.value
        temp_output = output_path.with_name(f".tmp_{output_path.stem}.{target_format.value}")

        args = [
            self._ffmpeg_bin,
            "-y",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-progress",
            "pipe:1",
            "-nostats",
            "-i",
            str(input_path),
            "-vn",
            *audio_args,
            "-f",
            muxer_format,
            str(temp_output),
        ]

        return await self._execute_ffmpeg_to_output(
            args=args,
            temp_output=temp_output,
            final_output=output_path,
            duration_seconds=duration_seconds,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )

    @staticmethod
    def _build_merge_codec_args(
        container: VideoContainer,
        video_codec: str | None,
        audio_codec: str | None,
    ) -> list[str]:
        if container == VideoContainer.MKV:
            return ["-c:v", "copy", "-c:a", "copy"]

        if container == VideoContainer.MP4:
            v_copy = video_codec is None or _codec_matches(video_codec, _MP4_COMPATIBLE_VIDEO)
            a_copy = audio_codec is None or _codec_matches(audio_codec, _MP4_COMPATIBLE_AUDIO)
            v_args = ["-c:v", "copy"] if v_copy else ["-c:v", "libx264", "-preset", "fast"]
            a_args = ["-c:a", "copy"] if a_copy else ["-c:a", "aac", "-b:a", "192k"]
            return [*v_args, *a_args, "-movflags", "+faststart"]

        # WebM
        v_copy = video_codec is None or _codec_matches(video_codec, _WEBM_COMPATIBLE_VIDEO)
        a_copy = audio_codec is None or _codec_matches(audio_codec, _WEBM_COMPATIBLE_AUDIO)
        v_args = ["-c:v", "copy"] if v_copy else ["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0"]
        a_args = ["-c:a", "copy"] if a_copy else ["-c:a", "libopus", "-b:a", "160k"]
        return [*v_args, *a_args]

    @staticmethod
    def _build_audio_codec_args(
        target_format: AudioOutputFormat,
        bitrate_kbps: int | None,
    ) -> list[str]:
        if target_format in (AudioOutputFormat.WAV, AudioOutputFormat.FLAC):
            if bitrate_kbps is not None:
                raise FormatNotAvailableError(
                    f"Format '{target_format.value}' is lossless and does not accept "
                    "a kbps bitrate."
                )
            encoder = _AUDIO_ENCODER_MAP[target_format]
            return ["-c:a", encoder]

        chosen_bitrate = bitrate_kbps if bitrate_kbps is not None else 192
        if chosen_bitrate not in _LOSSY_AUDIO_BITRATES:
            raise FormatNotAvailableError(
                f"Unsupported audio bitrate '{chosen_bitrate} kbps'. "
                f"Supported options: {sorted(_LOSSY_AUDIO_BITRATES)}."
            )

        encoder = _AUDIO_ENCODER_MAP[target_format]
        args = ["-c:a", encoder, "-b:a", f"{chosen_bitrate}k"]
        if target_format == AudioOutputFormat.M4A:
            args.extend(["-movflags", "+faststart"])
        return args

    async def _execute_ffmpeg_to_output(
        self,
        *,
        args: list[str],
        temp_output: Path,
        final_output: Path,
        duration_seconds: float | None,
        on_progress: ProcessProgressCallback | None,
        is_cancelled: ProcessCancelCheck | None,
    ) -> Path:
        final_output.parent.mkdir(parents=True, exist_ok=True)
        proc: asyncio.subprocess.Process | None = None

        try:
            proc = await self._subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **_NO_WINDOW_KWARGS,
            )

            stderr_task = asyncio.create_task(proc.stderr.read() if proc.stderr else _empty_bytes())
            await self._consume_progress(
                proc=proc,
                duration_seconds=duration_seconds,
                on_progress=on_progress,
                is_cancelled=is_cancelled,
            )

            returncode = await asyncio.wait_for(proc.wait(), timeout=self._timeout_seconds)
            stderr_bytes = await stderr_task

            if is_cancelled and is_cancelled():
                raise asyncio.CancelledError("Media processing cancelled by user.")

            if returncode != 0:
                err_text = stderr_bytes.decode("utf-8", errors="replace").strip()
                raise MediaProcessingError(
                    f"FFmpeg exited with code {returncode}: {err_text or 'processing error'}"
                )

            if not temp_output.is_file() or temp_output.stat().st_size == 0:
                raise MediaProcessingError("FFmpeg finished without producing a valid output file.")

            temp_output.replace(final_output)
            if on_progress:
                on_progress(100.0)
            return final_output

        except asyncio.CancelledError:
            await _terminate_process(proc)
            raise
        except TimeoutError as exc:
            await _terminate_process(proc)
            raise MediaProcessingError("FFmpeg processing timed out.") from exc
        except MediaProcessingError:
            raise
        except OSError as exc:
            raise MediaProcessingError(f"Failed to execute FFmpeg: {exc}") from exc
        finally:
            if temp_output.exists():
                with contextlib.suppress(OSError):
                    temp_output.unlink()

    async def _consume_progress(
        self,
        *,
        proc: asyncio.subprocess.Process,
        duration_seconds: float | None,
        on_progress: ProcessProgressCallback | None,
        is_cancelled: ProcessCancelCheck | None,
    ) -> None:
        if proc.stdout is None:
            return

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._timeout_seconds

        while True:
            if is_cancelled and is_cancelled():
                raise asyncio.CancelledError("Media processing cancelled by user.")

            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError("FFmpeg progress stream exceeded timeout.")

            try:
                raw_line = await asyncio.wait_for(
                    proc.stdout.readline(),
                    timeout=min(0.25, remaining),
                )
            except TimeoutError:
                if proc.returncode is not None:
                    break
                continue

            if not raw_line:
                break

            line = raw_line.decode("utf-8", errors="replace").strip()
            if on_progress and duration_seconds and duration_seconds > 0:
                if line.startswith("out_time_us="):
                    us_val = _parse_int(line.split("=", 1)[1])
                    if us_val is not None:
                        pct = min(99.5, round((us_val / 1_000_000.0 / duration_seconds) * 100.0, 2))
                        on_progress(pct)
                elif line == "progress=end":
                    on_progress(100.0)


async def _empty_bytes() -> bytes:
    return b""


async def _terminate_process(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None or proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.terminate()
    try:
        await asyncio.wait_for(proc.wait(), timeout=2.0)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()


def _parse_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value)
        return parsed if parsed >= 0 else None
    except (TypeError, ValueError):
        return None


def _parse_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
        return parsed if parsed >= 0 else None
    except (TypeError, ValueError):
        return None
