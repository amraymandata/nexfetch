"""Unit tests for DownloadManager and YtDlpDownloader."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from yt_dlp.utils import DownloadCancelled, DownloadError

from app.core.exceptions import DownloadNotFoundError, DownloadStateError
from app.downloaders.base import (
    BaseDownloader,
    CancelCheck,
    DownloadedFile,
    DownloadJob,
    ProgressCallback,
    ProgressUpdate,
)
from app.downloaders.manager import DownloadManager
from app.downloaders.ytdlp_downloader import YtDlpDownloader
from app.models.enums import DownloadStatus, Platform


class FakeDownloader(BaseDownloader):
    """Configurable async fake downloader for lifecycle, concurrency, and retry tests."""

    def __init__(self, *, fail_once: bool = False, delay: float = 0.02) -> None:
        self.fail_once = fail_once
        self.delay = delay
        self.active_count = 0
        self.max_seen_concurrent = 0
        self.calls = 0

    def supports_platform(self, platform: Platform) -> bool:
        return platform == Platform.YOUTUBE

    async def download(
        self,
        job: DownloadJob,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        self.calls += 1
        self.active_count += 1
        self.max_seen_concurrent = max(self.max_seen_concurrent, self.active_count)
        try:
            for step in range(1, 5):
                if is_cancelled():
                    raise asyncio.CancelledError("cancelled")
                on_progress(
                    ProgressUpdate(
                        downloaded_bytes=step * 250,
                        total_bytes=1000,
                        percentage=step * 25.0,
                        speed_bytes_per_sec=5000.0,
                        eta_seconds=4 - step,
                    )
                )
                await asyncio.sleep(self.delay)

            if self.fail_once and self.calls == 1:
                raise RuntimeError("Simulated transient network error")

            out_dir = job.output_dir / job.platform.value
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / f"{job.title}_{self.calls}.mp4"
            out_file.write_bytes(b"mock-media-bytes")
            return DownloadedFile(
                file_path=out_file,
                filename=out_file.name,
                file_size=out_file.stat().st_size,
            )
        finally:
            self.active_count -= 1


async def _wait_for_terminal_state(
    manager: DownloadManager, download_id: str, timeout: float = 3.0
) -> DownloadStatus:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        status = manager.get(download_id).status
        if status in (
            DownloadStatus.COMPLETED,
            DownloadStatus.FAILED,
            DownloadStatus.CANCELLED,
        ):
            return status
        await asyncio.sleep(0.02)
    raise AssertionError(f"Task {download_id} did not reach terminal state in time")


@pytest.mark.asyncio
async def test_download_manager_completes_and_enforces_concurrency_limit(tmp_path: Path) -> None:
    downloader = FakeDownloader(delay=0.03)
    manager = DownloadManager(
        download_dir=tmp_path,
        downloaders=[downloader],
        max_concurrent_downloads=2,
    )
    try:
        tasks = [
            manager.enqueue(
                url=f"https://www.youtube.com/watch?v=vid{i}",
                platform=Platform.YOUTUBE,
                format_id="22",
                title=f"Video {i}",
            )
            for i in range(4)
        ]

        for task in tasks:
            final_status = await _wait_for_terminal_state(manager, task.id)
            assert final_status == DownloadStatus.COMPLETED

        assert downloader.max_seen_concurrent <= 2

        completed = manager.get(tasks[0].id)
        assert completed.progress.percentage == 100.0
        assert completed.relative_path is not None
        assert completed.relative_path.startswith("youtube/")
        assert not Path(completed.relative_path).is_absolute()
        assert completed.file_size == len(b"mock-media-bytes")
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_download_manager_cancel_retry_and_remove(tmp_path: Path) -> None:
    downloader = FakeDownloader(fail_once=True, delay=0.03)
    manager = DownloadManager(
        download_dir=tmp_path,
        downloaders=[downloader],
        max_concurrent_downloads=1,
    )
    try:
        # 1. Fail then retry
        task1 = manager.enqueue(
            url="https://www.youtube.com/watch?v=retry1",
            platform=Platform.YOUTUBE,
            format_id="22",
            title="Retry Video",
        )
        assert await _wait_for_terminal_state(manager, task1.id) == DownloadStatus.FAILED
        assert manager.get(task1.id).error_message == "Simulated transient network error"

        retried = manager.retry(task1.id)
        assert retried.status == DownloadStatus.QUEUED
        assert await _wait_for_terminal_state(manager, task1.id) == DownloadStatus.COMPLETED

        # Cannot cancel a completed task
        with pytest.raises(DownloadStateError):
            manager.cancel(task1.id)

        # 2. Cancel an active/queued download
        slow_downloader = FakeDownloader(delay=0.05)
        slow_manager = DownloadManager(
            download_dir=tmp_path,
            downloaders=[slow_downloader],
            max_concurrent_downloads=1,
        )
        try:
            task2 = slow_manager.enqueue(
                url="https://www.youtube.com/watch?v=cancel1",
                platform=Platform.YOUTUBE,
                format_id="22",
                title="Cancel Video",
            )
            await asyncio.sleep(0.02)
            slow_manager.cancel(task2.id)
            terminal_status = await _wait_for_terminal_state(slow_manager, task2.id)
            assert terminal_status == DownloadStatus.CANCELLED

            slow_manager.remove(task2.id)
            with pytest.raises(DownloadNotFoundError):
                slow_manager.get(task2.id)
        finally:
            await slow_manager.shutdown()
    finally:
        await manager.shutdown()


@pytest.mark.asyncio
async def test_ytdlp_downloader_writes_unique_file_and_cleans_part_on_cancel(
    tmp_path: Path,
) -> None:
    class _FakeYdlDownload:
        def __init__(self, opts: dict[str, Any], *, cancel_during_hook: bool = False) -> None:
            self.opts = opts
            self.cancel_during_hook = cancel_during_hook

        def __enter__(self) -> "_FakeYdlDownload":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def prepare_filename(self, info: dict[str, Any]) -> str:
            return self.opts["outtmpl"].replace("%(ext)s", info.get("ext", "mp4"))

        def extract_info(self, _url: str, download: bool = True) -> dict[str, Any]:
            assert download is True
            out_path = Path(self.opts["outtmpl"].replace("%(ext)s", "mp4"))
            part_path = out_path.with_suffix(".mp4.part")
            part_path.write_bytes(b"partial")

            hook = self.opts["progress_hooks"][0]
            hook(
                {
                    "status": "downloading",
                    "downloaded_bytes": 500,
                    "total_bytes": 1000,
                    "speed": 1024.0,
                    "eta": 1,
                }
            )
            if self.cancel_during_hook:
                raise DownloadCancelled("cancelled")

            part_path.unlink(missing_ok=True)
            out_path.write_bytes(b"complete-video")
            hook(
                {
                    "status": "finished",
                    "filename": str(out_path),
                    "total_bytes": out_path.stat().st_size,
                }
            )
            return {"id": "abc", "ext": "mp4"}

    progress_updates: list[ProgressUpdate] = []
    downloader = YtDlpDownloader(ydl_factory=lambda opts: _FakeYdlDownload(opts))
    job = DownloadJob(
        task_id="t1",
        url="https://www.youtube.com/watch?v=abc",
        platform=Platform.YOUTUBE,
        output_dir=tmp_path,
        format_id="22",
        title="Collision Test",
    )

    first = await downloader.download(job, progress_updates.append, lambda: False)
    assert first.filename == "Collision Test.mp4"
    assert first.file_size == len(b"complete-video")
    assert progress_updates[-1].percentage == 100.0

    # Second download with same title avoids overwrite
    second = await downloader.download(job, progress_updates.append, lambda: False)
    assert second.filename == "Collision Test (1).mp4"

    # Cancelled download cleans .part files and raises CancelledError
    cancel_downloader = YtDlpDownloader(
        ydl_factory=lambda opts: _FakeYdlDownload(opts, cancel_during_hook=True)
    )
    with pytest.raises(asyncio.CancelledError):
        await cancel_downloader.download(job, progress_updates.append, lambda: True)
    assert not list((tmp_path / "youtube").glob("*.part"))

    # DownloadError maps cleanly
    class _FailingYdl(_FakeYdlDownload):
        def extract_info(self, _url: str, download: bool = True) -> dict[str, Any]:
            raise DownloadError("HTTP Error 403")

    failing_downloader = YtDlpDownloader(ydl_factory=lambda opts: _FailingYdl(opts))
    with pytest.raises(Exception, match="HTTP Error 403"):
        await failing_downloader.download(job, progress_updates.append, lambda: False)
