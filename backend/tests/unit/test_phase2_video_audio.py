"""Unit tests for Phase 2 adaptive merging, audio transcoding, and collision handling."""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from app.core.exceptions import FormatNotAvailableError, MediaProcessingUnavailableError
from app.downloaders.base import DownloadJob
from app.downloaders.ytdlp_downloader import YtDlpDownloader
from app.extractors.registry import ExtractorRegistry
from app.extractors.youtube import YouTubeExtractor
from app.models.download import DownloadRequest
from app.models.enums import AudioOutputFormat, DownloadMode, Platform, VideoContainer
from app.processors.base import (
    BaseMediaProcessor,
    MediaProbeResult,
    ProcessCancelCheck,
    ProcessorCapabilities,
    ProcessProgressCallback,
)
from app.services.download_service import DownloadService
from app.services.url_analyzer import URLAnalyzerService
from tests.conftest import StubYouTubeExtractor, build_sample_yt_info


class StubMediaProcessor(BaseMediaProcessor):
    """Fake media processor simulating FFmpeg availability for unit/service tests."""

    def __init__(self, *, available: bool = True, fail_merge: bool = False) -> None:
        self.available = available
        self.fail_merge = fail_merge
        self.merge_calls: list[dict[str, Any]] = []
        self.transcode_calls: list[dict[str, Any]] = []

    def get_capabilities(self) -> ProcessorCapabilities:
        if not self.available:
            return ProcessorCapabilities(ffmpeg_available=False, ffprobe_available=False)
        return ProcessorCapabilities(
            ffmpeg_available=True,
            ffprobe_available=True,
            ffmpeg_version="ffmpeg-stub",
            supported_video_containers=(
                VideoContainer.MP4,
                VideoContainer.WEBM,
                VideoContainer.MKV,
            ),
            supported_audio_formats=tuple(AudioOutputFormat),
        )

    async def probe(self, input_path: Path) -> MediaProbeResult:
        return MediaProbeResult(duration_seconds=212.0)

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
        self.merge_calls.append(
            {
                "video": video_path.name,
                "audio": audio_path.name,
                "container": container,
                "video_codec": video_codec,
                "audio_codec": audio_codec,
            }
        )
        if self.fail_merge:
            raise RuntimeError("Simulated merge failure")
        if on_progress:
            on_progress(50.0)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"merged-media")
        if on_progress:
            on_progress(100.0)
        return output_path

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
        self.transcode_calls.append(
            {
                "input": input_path.name,
                "format": target_format,
                "bitrate_kbps": bitrate_kbps,
            }
        )
        if on_progress:
            on_progress(100.0)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"transcoded-audio")
        return output_path


class _MockStreamYdl:
    def __init__(self, opts: dict[str, Any]) -> None:
        self.opts = opts

    def __enter__(self) -> "_MockStreamYdl":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def prepare_filename(self, info: dict[str, Any]) -> str:
        return self.opts["outtmpl"].replace("%(ext)s", info["ext"])

    def extract_info(self, _url: str, download: bool = True) -> dict[str, Any]:
        fmt = self.opts["format"]
        ext = "webm" if fmt in ("313", "251") else ("m4a" if fmt == "140" else "mp4")
        out_path = Path(self.opts["outtmpl"].replace("%(ext)s", ext))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(f"stream-{fmt}".encode())
        hook = self.opts["progress_hooks"][0]
        hook({"status": "finished", "filename": str(out_path), "total_bytes": 16})
        return {"id": "abc", "ext": ext}


@pytest.mark.asyncio
async def test_ytdlp_downloader_merges_adaptive_streams_and_cleans_temp_dirs(
    tmp_path: Path,
) -> None:
    processor = StubMediaProcessor(available=True)
    downloader = YtDlpDownloader(
        ydl_factory=lambda opts: _MockStreamYdl(opts),
        media_processor=processor,
    )
    job = DownloadJob(
        task_id="merge1",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        platform=Platform.YOUTUBE,
        output_dir=tmp_path,
        format_id="137",
        audio_format_id="140",
        target_video_container=VideoContainer.MP4,
        title="Adaptive 1080p",
        video_codec="avc1.640028",
        audio_codec="mp4a.40.2",
    )

    first = await downloader.download(job, lambda _p: None, lambda: False)
    assert first.filename == "Adaptive 1080p.mp4"
    assert first.output_format == "mp4"
    assert len(processor.merge_calls) == 1
    # Temp directory must be cleaned up automatically
    assert not list((tmp_path / "youtube").glob(".tmp_*"))

    # Second run with identical title creates unique filename without overwrite
    second = await downloader.download(job, lambda _p: None, lambda: False)
    assert second.filename == "Adaptive 1080p (1).mp4"

    # Failure cleans up temp directory cleanly
    failing_proc = StubMediaProcessor(available=True, fail_merge=True)
    failing_dl = YtDlpDownloader(
        ydl_factory=lambda opts: _MockStreamYdl(opts),
        media_processor=failing_proc,
    )
    with pytest.raises(RuntimeError, match="Simulated merge failure"):
        await failing_dl.download(job, lambda _p: None, lambda: False)
    assert not list((tmp_path / "youtube").glob(".tmp_*"))


@pytest.mark.asyncio
async def test_ytdlp_downloader_transcodes_audio_and_cleans_temp(tmp_path: Path) -> None:
    processor = StubMediaProcessor(available=True)
    downloader = YtDlpDownloader(
        ydl_factory=lambda opts: _MockStreamYdl(opts),
        media_processor=processor,
    )
    job = DownloadJob(
        task_id="aud1",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        platform=Platform.YOUTUBE,
        output_dir=tmp_path,
        format_id="251",
        target_audio_format=AudioOutputFormat.MP3,
        target_audio_bitrate_kbps=128,
        title="Audio Track",
    )

    result = await downloader.download(job, lambda _p: None, lambda: False)
    assert result.filename == "Audio Track.mp3"
    assert result.output_format == "mp3"
    assert processor.transcode_calls[0]["bitrate_kbps"] == 128
    assert not list((tmp_path / "youtube").glob(".tmp_*"))


@pytest.mark.asyncio
async def test_youtube_extractor_with_processor_populates_phase2_options() -> None:
    processor = StubMediaProcessor(available=True)
    extractor = YouTubeExtractor(media_processor=processor)
    analysis = extractor._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )

    assert [c.value for c in analysis.supported_video_containers] == ["mp4", "webm", "mkv"]
    assert analysis.audio_quality_notice is not None
    by_audio_fmt = {opt.format: opt for opt in analysis.audio_conversion_options}
    assert by_audio_fmt[AudioOutputFormat.MP3].available_bitrates_kbps == [128]
    assert by_audio_fmt[AudioOutputFormat.FLAC].lossless is True


@pytest.mark.asyncio
async def test_download_service_validates_resolution_container_audio_and_ffmpeg(
    tmp_path: Path,
) -> None:
    from app.downloaders.manager import DownloadManager

    processor = StubMediaProcessor(available=True)
    analysis = YouTubeExtractor(media_processor=processor)._build_analysis_result(
        build_sample_yt_info(),
        fallback_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    )
    registry = ExtractorRegistry([StubYouTubeExtractor(analysis)])
    analyzer = URLAnalyzerService(registry)
    downloader = YtDlpDownloader(
        ydl_factory=lambda opts: _MockStreamYdl(opts),
        media_processor=processor,
    )
    manager = DownloadManager(download_dir=tmp_path, downloaders=[downloader])

    try:
        service = DownloadService(analyzer, manager, media_processor=processor)

        # 1080p + MP4 pairs 137 + 140
        task_1080 = await service.start_download(
            DownloadRequest(
                url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                resolution_height=1080,
                video_container=VideoContainer.MP4,
            )
        )
        assert task_1080.format_id == "137"

        # 1080p without audio selects video-only 137 directly without merge
        task_no_audio = await service.start_download(
            DownloadRequest(
                url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                resolution_height=1080,
                include_audio=False,
            )
        )
        assert task_no_audio.format_id == "137"

        # Unavailable resolution fails
        with pytest.raises(FormatNotAvailableError):
            await service.start_download(
                DownloadRequest(
                    url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    resolution_height=4320,
                )
            )

        # Unproducible 320 kbps audio bitrate on 160 kbps source fails
        with pytest.raises(FormatNotAvailableError):
            await service.start_download(
                DownloadRequest(
                    url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    mode=DownloadMode.AUDIO,
                    audio_output_format=AudioOutputFormat.MP3,
                    audio_bitrate_kbps=320,
                )
            )

        # Missing FFmpeg blocks merge with 503 MediaProcessingUnavailableError
        no_ffmpeg_service = DownloadService(
            analyzer, manager, media_processor=StubMediaProcessor(available=False)
        )
        with pytest.raises(MediaProcessingUnavailableError):
            await no_ffmpeg_service.start_download(
                DownloadRequest(
                    url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    resolution_height=1080,
                    video_container=VideoContainer.MKV,
                )
            )
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_ytdlp_adaptive_merge_cancellation_cleans_temp_dir(tmp_path: Path) -> None:
    processor = StubMediaProcessor(available=True)
    downloader = YtDlpDownloader(
        ydl_factory=lambda opts: _MockStreamYdl(opts),
        media_processor=processor,
    )
    job = DownloadJob(
        task_id="merge_cancel",
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        platform=Platform.YOUTUBE,
        output_dir=tmp_path,
        format_id="137",
        audio_format_id="140",
        target_video_container=VideoContainer.MKV,
        title="Cancel Merge",
    )

    with pytest.raises(asyncio.CancelledError):
        await downloader.download(job, lambda _p: None, lambda: True)

    assert not list((tmp_path / "youtube").glob(".tmp_*"))
    assert not (tmp_path / "youtube" / "Cancel Merge.mkv").exists()
