"""Asyncio download queue and task lifecycle manager."""

import asyncio
import logging
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from app.core.exceptions import (
    DownloadExecutionError,
    DownloadNotFoundError,
    DownloadStateError,
    MediaProcessingError,
    MediaProcessingUnavailableError,
    SecurityViolationError,
    UnsupportedPlatformError,
)
from app.core.security import resolve_unique_path_in_dir
from app.downloaders.base import (
    BaseDownloader,
    DownloadJob,
    ImageDownloadItem,
    ProgressUpdate,
)
from app.models.download import DownloadedItemMeta, DownloadProgress, DownloadTaskResponse
from app.models.enums import (
    AudioOutputFormat,
    DownloadMode,
    DownloadStatus,
    ImageOutputFormat,
    Platform,
    VideoContainer,
)

if TYPE_CHECKING:
    from app.database.repositories import DownloadHistoryRepository, SettingsRepository

logger = logging.getLogger(__name__)


@dataclass
class _ManagedDownload:
    id: str
    job: DownloadJob
    mode: DownloadMode
    status: DownloadStatus
    progress: DownloadProgress = field(default_factory=DownloadProgress)
    output_format: str | None = None
    filename: str | None = None
    relative_path: str | None = None
    file_size: int | None = None
    file_count: int = 1
    failed_count: int = 0
    items: list[DownloadedItemMeta] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    last_persisted_pct: float = 0.0

    def to_response(self) -> DownloadTaskResponse:
        return DownloadTaskResponse(
            id=self.id,
            url=self.job.url,
            platform=self.job.platform,
            title=self.job.title,
            format_id=self.job.format_id,
            mode=self.mode,
            output_format=self.output_format,
            status=self.status,
            progress=self.progress,
            filename=self.filename,
            relative_path=self.relative_path,
            file_size=self.file_size,
            file_count=self.file_count,
            failed_count=self.failed_count,
            items=list(self.items),
            warnings=list(self.warnings),
            error_code=self.error_code,
            error_message=self.error_message,
            created_at=self.created_at,
            updated_at=self.updated_at,
            completed_at=self.completed_at,
        )


class DownloadManager:
    """Coordinates concurrent downloads with progress tracking, persistence, cancel, and retry."""

    def __init__(
        self,
        *,
        download_dir: Path,
        downloaders: list[BaseDownloader],
        max_concurrent_downloads: int = 3,
        max_history: int = 500,
        history_repo: "DownloadHistoryRepository | None" = None,
        settings_repo: "SettingsRepository | None" = None,
    ) -> None:
        self._download_dir = download_dir.resolve()
        self._downloaders = list(downloaders)
        self._max_concurrent_downloads = max(1, min(10, max_concurrent_downloads))
        self._active_count = 0
        self._queue_cond: asyncio.Condition | None = None
        self._cond_loop: asyncio.AbstractEventLoop | None = None
        self._max_history = max_history
        self._history_repo = history_repo
        self._settings_repo = settings_repo
        self._tasks: dict[str, _ManagedDownload] = {}
        self._running_futures: dict[str, asyncio.Task[None]] = {}
        self._lock = threading.Lock()

        if self._history_repo is not None:
            interrupted = self._history_repo.mark_interrupted_on_startup()
            if interrupted > 0:
                logger.info(
                    "Marked %d interrupted download task(s) from prior session.",
                    interrupted,
                )
            for snap in self._history_repo.load_all_snapshots():
                resp = snap.response
                self._tasks[resp.id] = _ManagedDownload(
                    id=resp.id,
                    job=snap.job,
                    mode=resp.mode,
                    status=resp.status,
                    progress=resp.progress,
                    output_format=resp.output_format,
                    filename=resp.filename,
                    relative_path=resp.relative_path,
                    file_size=resp.file_size,
                    file_count=resp.file_count,
                    failed_count=resp.failed_count,
                    items=list(resp.items),
                    warnings=list(resp.warnings),
                    error_code=resp.error_code,
                    error_message=resp.error_message,
                    created_at=resp.created_at,
                    updated_at=resp.updated_at,
                    completed_at=resp.completed_at,
                    last_persisted_pct=resp.progress.percentage,
                )

    def _get_queue_cond(self) -> asyncio.Condition:
        loop = asyncio.get_running_loop()
        if self._queue_cond is None or self._cond_loop is not loop:
            self._queue_cond = asyncio.Condition()
            self._cond_loop = loop
        return self._queue_cond

    def _persist_snapshot(self, job: DownloadJob, response: DownloadTaskResponse) -> None:
        if self._history_repo is not None:
            self._history_repo.upsert_task(job=job, response=response)

    def set_max_concurrent_downloads(self, limit: int) -> None:
        """Dynamically adjust the concurrent worker limit and wake waiting tasks if increased."""
        self._max_concurrent_downloads = max(1, min(10, limit))
        cond = self._queue_cond
        loop = self._cond_loop
        if cond is not None and loop is not None and not loop.is_closed():
            async def _wake() -> None:
                async with cond:
                    cond.notify_all()

            loop.call_soon_threadsafe(lambda: asyncio.create_task(_wake()))

    def _resolve_downloader(self, job: DownloadJob) -> BaseDownloader:
        for downloader in self._downloaders:
            if downloader.supports_job(job):
                return downloader
        raise UnsupportedPlatformError(
            f"No downloader available for platform '{job.platform.value}'."
        )

    def enqueue(
        self,
        *,
        url: str,
        platform: Platform,
        format_id: str,
        title: str,
        preferred_stem: str | None = None,
        mode: DownloadMode = DownloadMode.AUTO,
        audio_format_id: str | None = None,
        target_video_container: VideoContainer | None = None,
        target_audio_format: AudioOutputFormat | None = None,
        target_audio_bitrate_kbps: int | None = None,
        target_image_format: ImageOutputFormat | None = None,
        image_items: tuple[ImageDownloadItem, ...] = (),
        duration_seconds: float | None = None,
        video_codec: str | None = None,
        audio_codec: str | None = None,
        direct_stream_url: str | None = None,
    ) -> DownloadTaskResponse:
        """Create a new queued download task and schedule it onto the asyncio event loop."""
        self._download_dir.mkdir(parents=True, exist_ok=True)
        task_id = str(uuid4())
        org_platform = True
        org_media = False
        if self._settings_repo is not None:
            current_settings = self._settings_repo.get_settings()
            org_platform = current_settings.organize_by_platform
            org_media = current_settings.organize_by_media_type
            self._max_concurrent_downloads = current_settings.max_concurrent_downloads

        job = DownloadJob(
            task_id=task_id,
            url=url,
            platform=platform,
            output_dir=self._download_dir,
            format_id=format_id,
            title=title,
            preferred_stem=preferred_stem,
            mode=mode,
            audio_format_id=audio_format_id,
            target_video_container=target_video_container,
            target_audio_format=target_audio_format,
            target_audio_bitrate_kbps=target_audio_bitrate_kbps,
            target_image_format=target_image_format,
            image_items=image_items,
            duration_seconds=duration_seconds,
            video_codec=video_codec,
            audio_codec=audio_codec,
            direct_stream_url=direct_stream_url,
            organize_by_platform=org_platform,
            organize_by_media_type=org_media,
        )
        self._resolve_downloader(job)

        managed = _ManagedDownload(
            id=task_id,
            job=job,
            mode=mode,
            status=DownloadStatus.QUEUED,
        )
        with self._lock:
            self._prune_history_locked()
            self._tasks[task_id] = managed
            snapshot = managed.to_response()

        self._persist_snapshot(job, snapshot)
        if self._history_repo is not None:
            self._history_repo.prune_terminal_tasks(self._max_history)
        self._schedule_task(managed)
        return snapshot

    def _schedule_task(self, managed: _ManagedDownload) -> None:
        loop = asyncio.get_running_loop()
        future = loop.create_task(self._execute(managed), name=f"socialdx-dl-{managed.id}")
        self._running_futures[managed.id] = future
        future.add_done_callback(lambda _t, tid=managed.id: self._running_futures.pop(tid, None))

    async def _execute(self, managed: _ManagedDownload) -> None:
        downloader = self._resolve_downloader(managed.job)
        loop = asyncio.get_running_loop()
        cond = self._get_queue_cond()

        def _on_progress(update: ProgressUpdate) -> None:
            def _apply() -> None:
                persist_snap: DownloadTaskResponse | None = None
                with self._lock:
                    if managed.status != DownloadStatus.DOWNLOADING:
                        return
                    managed.progress = DownloadProgress(
                        percentage=update.percentage,
                        downloaded_bytes=update.downloaded_bytes,
                        total_bytes=update.total_bytes,
                        speed_bytes_per_sec=update.speed_bytes_per_sec,
                        eta_seconds=update.eta_seconds,
                    )
                    managed.updated_at = datetime.now(UTC)
                    if (
                        self._history_repo is not None
                        and update.percentage - managed.last_persisted_pct >= 15.0
                    ):
                        managed.last_persisted_pct = update.percentage
                        persist_snap = managed.to_response()
                if persist_snap is not None:
                    self._persist_snapshot(managed.job, persist_snap)

            if not loop.is_closed():
                loop.call_soon_threadsafe(_apply)

        try:
            async with cond:
                while (
                    self._active_count >= self._max_concurrent_downloads
                    and not managed.cancel_event.is_set()
                ):
                    await cond.wait()
                if managed.cancel_event.is_set():
                    self._mark_cancelled(managed)
                    return
                self._active_count += 1

            try:
                if managed.cancel_event.is_set():
                    self._mark_cancelled(managed)
                    return

                with self._lock:
                    managed.status = DownloadStatus.DOWNLOADING
                    managed.updated_at = datetime.now(UTC)
                    start_snap = managed.to_response()
                self._persist_snapshot(managed.job, start_snap)

                result = await downloader.download(
                    managed.job,
                    _on_progress,
                    managed.cancel_event.is_set,
                )

                if managed.cancel_event.is_set():
                    self._mark_cancelled(managed)
                    return

                relative_path = (
                    result.file_path.resolve().relative_to(self._download_dir).as_posix()
                )
                now = datetime.now(UTC)
                with self._lock:
                    managed.status = DownloadStatus.COMPLETED
                    managed.filename = result.filename
                    managed.relative_path = relative_path
                    managed.file_size = result.file_size
                    managed.output_format = result.output_format
                    managed.items = list(result.items)
                    managed.warnings = list(result.warnings)
                    managed.failed_count = result.failed_count
                    managed.file_count = (
                        sum(1 for item in result.items if item.status == "completed")
                        if result.items
                        else 1
                    )
                    managed.progress = DownloadProgress(
                        percentage=100.0,
                        downloaded_bytes=result.file_size,
                        total_bytes=result.file_size,
                        speed_bytes_per_sec=None,
                        eta_seconds=0,
                    )
                    managed.last_persisted_pct = 100.0
                    managed.updated_at = now
                    managed.completed_at = now
                    done_snap = managed.to_response()
                self._persist_snapshot(managed.job, done_snap)
            finally:
                async with cond:
                    self._active_count = max(0, self._active_count - 1)
                    cond.notify_all()
        except asyncio.CancelledError:
            self._mark_cancelled(managed)
        except Exception as exc:
            error_code = getattr(exc, "code", "DOWNLOAD_FAILED")
            error_message = (
                exc.message
                if isinstance(
                    exc,
                    (
                        DownloadExecutionError,
                        MediaProcessingError,
                        MediaProcessingUnavailableError,
                    ),
                )
                else str(exc) or "Download failed."
            )
            logger.warning(
                "Download task %s failed (%s): %s", managed.id, error_code, error_message
            )
            with self._lock:
                managed.status = DownloadStatus.FAILED
                managed.error_code = error_code
                managed.error_message = error_message
                managed.updated_at = datetime.now(UTC)
                fail_snap = managed.to_response()
            self._persist_snapshot(managed.job, fail_snap)

    def _mark_cancelled(self, managed: _ManagedDownload) -> None:
        with self._lock:
            managed.status = DownloadStatus.CANCELLED
            managed.updated_at = datetime.now(UTC)
            cancel_snap = managed.to_response()
        self._persist_snapshot(managed.job, cancel_snap)

    def get(self, download_id: str) -> DownloadTaskResponse:
        """Return a download task by ID or raise DownloadNotFoundError."""
        with self._lock:
            managed = self._tasks.get(download_id)
            if managed is not None:
                return managed.to_response()
        raise DownloadNotFoundError(download_id)

    def list_tasks(self, status: DownloadStatus | None = None) -> list[DownloadTaskResponse]:
        """List all tracked download tasks ordered newest first."""
        items, _ = self.query_tasks(status=status)
        return items

    def query_tasks(
        self,
        *,
        status: DownloadStatus | None = None,
        platform: Platform | None = None,
        q: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[DownloadTaskResponse], int]:
        """Filter, search, and paginate download history cleanly."""
        if self._history_repo is not None:
            rows, total = self._history_repo.list_tasks(
                status=status,
                platform=platform,
                q=q,
                limit=limit,
                offset=offset,
            )
            # Overlay live in-memory progress for currently active downloads
            with self._lock:
                merged: list[DownloadTaskResponse] = []
                for row in rows:
                    active = self._tasks.get(row.id)
                    if active is not None and active.status in (
                        DownloadStatus.QUEUED,
                        DownloadStatus.DOWNLOADING,
                    ):
                        merged.append(active.to_response())
                    else:
                        merged.append(row)
                return merged, total

        query_lower = (q or "").strip().lower()
        with self._lock:
            filtered = []
            for managed in self._tasks.values():
                if status is not None and managed.status != status:
                    continue
                if platform is not None and managed.job.platform != platform:
                    continue
                if query_lower:
                    haystack = " ".join(
                        [
                            managed.job.title or "",
                            managed.job.url,
                            managed.filename or "",
                            managed.output_format or "",
                        ]
                    ).lower()
                    if query_lower not in haystack:
                        continue
                filtered.append(managed.to_response())
        filtered.sort(key=lambda item: item.created_at, reverse=True)
        total = len(filtered)
        if offset > 0:
            filtered = filtered[offset:]
        if limit is not None:
            filtered = filtered[:limit]
        return filtered, total

    def cancel(self, download_id: str) -> DownloadTaskResponse:
        """Request cancellation of a queued or active download task."""
        with self._lock:
            managed = self._tasks.get(download_id)
            if managed is None:
                raise DownloadNotFoundError(download_id)

            if managed.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
                raise DownloadStateError(
                    f"Cannot cancel download in '{managed.status.value}' state."
                )

            if managed.status == DownloadStatus.CANCELLED:
                return managed.to_response()

            managed.cancel_event.set()
            if managed.status == DownloadStatus.QUEUED:
                managed.status = DownloadStatus.CANCELLED
                managed.updated_at = datetime.now(UTC)

            snapshot = managed.to_response()
            job = managed.job

        if snapshot.status == DownloadStatus.CANCELLED:
            self._persist_snapshot(job, snapshot)
        future = self._running_futures.get(download_id)
        if future is not None and snapshot.status == DownloadStatus.CANCELLED:
            future.cancel()
        return snapshot

    def retry(self, download_id: str) -> DownloadTaskResponse:
        """Re-queue a failed or cancelled download task."""
        with self._lock:
            managed = self._tasks.get(download_id)
            if managed is None:
                raise DownloadNotFoundError(download_id)

            if managed.status not in (DownloadStatus.FAILED, DownloadStatus.CANCELLED):
                raise DownloadStateError(
                    "Only failed or cancelled downloads can be retried "
                    f"(current: '{managed.status.value}')."
                )

            managed.cancel_event = threading.Event()
            managed.status = DownloadStatus.QUEUED
            managed.progress = DownloadProgress()
            managed.last_persisted_pct = 0.0
            managed.error_code = None
            managed.error_message = None
            managed.filename = None
            managed.relative_path = None
            managed.file_size = None
            managed.file_count = 1
            managed.failed_count = 0
            managed.items = []
            managed.warnings = []
            managed.output_format = None
            managed.completed_at = None
            managed.updated_at = datetime.now(UTC)
            snapshot = managed.to_response()
            job = managed.job

        self._persist_snapshot(job, snapshot)
        self._schedule_task(managed)
        return snapshot

    def _resolve_confined_file(self, relative_path: str) -> Path:
        """Resolve a task relative path and verify it stays strictly within download_dir."""
        target = (self._download_dir / relative_path).resolve()
        if not target.is_relative_to(self._download_dir):
            raise SecurityViolationError("Download path escapes configured download directory.")
        if not target.exists() or not target.is_file():
            raise DownloadStateError(
                "Target output file does not exist on disk or is a folder."
            )
        return target

    def get_completed_file(
        self, download_id: str, *, item_index: int | None = None
    ) -> tuple[Path, str]:
        """Return a confined completed file path and filename for Web/remote file delivery."""
        with self._lock:
            managed = self._tasks.get(download_id)
            if managed is None:
                raise DownloadNotFoundError(download_id)
            if managed.status != DownloadStatus.COMPLETED:
                raise DownloadStateError(
                    "Only completed downloads can be downloaded from this endpoint."
                )

            if item_index is not None:
                matching = [it for it in managed.items if it.index == item_index]
                if not matching or not matching[0].relative_path:
                    raise DownloadNotFoundError(f"{download_id}[{item_index}]")
                item = matching[0]
                if item.status != "completed":
                    raise DownloadStateError("Requested collection item did not complete.")
                path = self._resolve_confined_file(item.relative_path)
                return path, item.filename

            if not managed.relative_path or managed.file_count > 1:
                raise DownloadStateError(
                    "Specify 'item_index' for multi-item gallery downloads."
                )
            path = self._resolve_confined_file(managed.relative_path)
            return path, managed.filename or path.name

    def rename(self, download_id: str, new_filename: str) -> DownloadTaskResponse:
        """Safely rename a completed single-file download without collisions or overwrites."""
        with self._lock:
            managed = self._tasks.get(download_id)
            if managed is None:
                raise DownloadNotFoundError(download_id)
            if managed.status != DownloadStatus.COMPLETED:
                raise DownloadStateError("Only completed downloads can be renamed.")
            old_rel = managed.relative_path
            if not old_rel or managed.file_count > 1:
                raise DownloadStateError(
                    "Only completed single-file downloads can be renamed."
                )

            old_path = self._resolve_confined_file(old_rel)
            ext = old_path.suffix.lstrip(".") or (managed.output_format or "bin")
            new_path = resolve_unique_path_in_dir(
                old_path.parent,
                stem=new_filename,
                ext=ext,
                confined_root=self._download_dir,
                exclude_path=old_path,
            )
            if new_path != old_path:
                old_path.rename(new_path)

            new_rel = new_path.resolve().relative_to(self._download_dir).as_posix()
            managed.filename = new_path.name
            managed.relative_path = new_rel
            if len(managed.items) == 1:
                managed.items = [
                    managed.items[0].model_copy(
                        update={
                            "filename": new_path.name,
                            "relative_path": new_rel,
                        }
                    )
                ]
            managed.updated_at = datetime.now(UTC)
            snapshot = managed.to_response()
            job = managed.job

        self._persist_snapshot(job, snapshot)
        return snapshot

    def remove(self, download_id: str) -> None:
        """Delete a finished/cancelled/failed download task from history."""
        with self._lock:
            managed = self._tasks.get(download_id)
            if managed is None:
                raise DownloadNotFoundError(download_id)

            if managed.status in (DownloadStatus.QUEUED, DownloadStatus.DOWNLOADING):
                raise DownloadStateError(
                    "Cancel an active or queued download before removing it from history."
                )

            del self._tasks[download_id]

        if self._history_repo is not None:
            self._history_repo.delete_task(download_id)

    def clear_history(self, status: DownloadStatus | None = None) -> int:
        """Clear terminal download history entries without touching active or queued tasks."""
        if status in (DownloadStatus.QUEUED, DownloadStatus.DOWNLOADING):
            raise DownloadStateError(
                "Only finished history (completed, failed, cancelled) can be cleared."
            )

        with self._lock:
            to_delete = [
                tid
                for tid, item in self._tasks.items()
                if item.status
                in (
                    DownloadStatus.COMPLETED,
                    DownloadStatus.FAILED,
                    DownloadStatus.CANCELLED,
                )
                and (status is None or item.status == status)
            ]
            for tid in to_delete:
                del self._tasks[tid]

        if self._history_repo is not None:
            return self._history_repo.clear_history(status=status)
        return len(to_delete)

    def _prune_history_locked(self) -> None:
        if len(self._tasks) < self._max_history:
            return
        terminal_ids = [
            tid
            for tid, item in sorted(self._tasks.items(), key=lambda kv: kv[1].created_at)
            if item.status
            in (DownloadStatus.COMPLETED, DownloadStatus.FAILED, DownloadStatus.CANCELLED)
        ]
        while len(self._tasks) >= self._max_history and terminal_ids:
            del self._tasks[terminal_ids.pop(0)]

    async def shutdown(self) -> None:
        """Cancel and await any running download tasks during application shutdown."""
        with self._lock:
            for managed in self._tasks.values():
                if managed.status in (DownloadStatus.QUEUED, DownloadStatus.DOWNLOADING):
                    managed.cancel_event.set()

        futures = list(self._running_futures.values())
        for future in futures:
            future.cancel()
        if futures:
            await asyncio.gather(*futures, return_exceptions=True)
