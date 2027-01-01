"""Asynchronous single and multi-item image/carousel downloader with partial-failure safety."""

import asyncio
import contextlib
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

import httpx

from app.core.exceptions import DownloadExecutionError, SecurityViolationError
from app.core.http_safety import safe_stream_to_file
from app.core.security import (
    resolve_safe_output_path,
    resolve_unique_path_in_dir,
    sanitize_filename,
)
from app.downloaders.base import (
    BaseDownloader,
    CancelCheck,
    DownloadedFile,
    DownloadJob,
    ImageDownloadItem,
    ProgressCallback,
    ProgressUpdate,
    resolve_job_output_directory,
)
from app.models.download import DownloadedItemMeta
from app.models.enums import ImageOutputFormat, MediaType, Platform
from app.processors.image import ImageProcessor


def _pick_unique_directory(parent_dir: Path, base_name: str) -> Path:
    """Create and return a collision-free subdirectory under parent_dir."""
    safe_name = sanitize_filename(base_name, fallback="gallery", max_length=100)
    candidate = (parent_dir / safe_name).resolve()
    counter = 1
    while candidate.exists():
        candidate = (parent_dir / f"{safe_name} ({counter})").resolve()
        counter += 1
    if not candidate.is_relative_to(parent_dir.resolve()):
        raise SecurityViolationError("Gallery directory escapes configured download root.")
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


class ImageDownloader(BaseDownloader):
    """Downloads single images or ordered image/mixed collections in JPG, PNG, WEBP, or video."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 30.0,
        max_image_size_bytes: int = 50 * 1024 * 1024,
        image_processor: ImageProcessor | None = None,
        http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._max_image_size_bytes = max_image_size_bytes
        self._image_processor = image_processor or ImageProcessor()
        self._http_client_factory = http_client_factory

    def supports_platform(self, platform: Platform) -> bool:
        return platform == Platform.DIRECT

    def supports_job(self, job: DownloadJob) -> bool:
        return job.platform == Platform.DIRECT or bool(job.image_items)

    async def download(
        self,
        job: DownloadJob,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        resolved_root = job.output_dir.resolve()
        platform_dir = resolve_job_output_directory(job)

        items = job.image_items or (
            ImageDownloadItem(
                format_id=job.format_id or "img_0",
                url=job.url,
                ext="jpg",
                title=job.title,
            ),
        )

        if len(items) == 1:
            return await self._download_single(
                job=job,
                item=items[0],
                resolved_root=resolved_root,
                platform_dir=platform_dir,
                on_progress=on_progress,
                is_cancelled=is_cancelled,
            )

        return await self._download_gallery(
            job=job,
            items=items,
            resolved_root=resolved_root,
            platform_dir=platform_dir,
            on_progress=on_progress,
            is_cancelled=is_cancelled,
        )

    async def _download_single(
        self,
        *,
        job: DownloadJob,
        item: ImageDownloadItem,
        resolved_root: Path,
        platform_dir: Path,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        if is_cancelled():
            raise asyncio.CancelledError("Download cancelled.")

        stem = sanitize_filename(job.preferred_stem or item.title or job.title, fallback="media")
        with tempfile.TemporaryDirectory(
            prefix=f".tmp_{job.task_id}_", dir=platform_dir
        ) as tmp_dir_str:
            temp_raw = Path(tmp_dir_str) / "raw_item"

            def _http_progress(written: int, total: int | None) -> None:
                pct = min(95.0, round((written / total) * 95.0, 2)) if total and total > 0 else 0.0
                on_progress(
                    ProgressUpdate(
                        downloaded_bytes=written,
                        total_bytes=total,
                        percentage=pct,
                    )
                )

            await safe_stream_to_file(
                item.url,
                temp_raw,
                timeout_seconds=self._timeout_seconds,
                max_size_bytes=self._max_image_size_bytes,
                http_client_factory=self._http_client_factory,
                on_progress=_http_progress,
                is_cancelled=is_cancelled,
            )

            if item.media_type == MediaType.VIDEO:
                final_path = resolve_unique_path_in_dir(
                    platform_dir,
                    stem=stem,
                    ext=item.ext or "mp4",
                    confined_root=resolved_root,
                )
                shutil.move(str(temp_raw), str(final_path))
            else:
                info = await self._image_processor.inspect(temp_raw)
                target_ext = (
                    job.target_image_format.value
                    if job.target_image_format is not None
                    else info.ext
                )
                final_path = resolve_unique_path_in_dir(
                    platform_dir,
                    stem=stem,
                    ext=target_ext,
                    confined_root=resolved_root,
                )
                await self._finalize_image(
                    temp_raw=temp_raw,
                    detected_ext=info.ext,
                    target_format=job.target_image_format,
                    final_path=final_path,
                )

        file_size = final_path.stat().st_size
        rel = final_path.resolve().relative_to(resolved_root).as_posix()
        ext_out = final_path.suffix.lstrip(".").lower() or None
        on_progress(
            ProgressUpdate(
                downloaded_bytes=file_size,
                total_bytes=file_size,
                percentage=100.0,
                eta_seconds=0,
            )
        )
        return DownloadedFile(
            file_path=final_path,
            filename=final_path.name,
            file_size=file_size,
            output_format=ext_out,
            items=(
                DownloadedItemMeta(
                    index=0,
                    filename=final_path.name,
                    relative_path=rel,
                    file_size=file_size,
                    format=ext_out,
                    media_type=item.media_type,
                    status="completed",
                ),
            ),
        )

    async def _download_gallery(
        self,
        *,
        job: DownloadJob,
        items: tuple[ImageDownloadItem, ...],
        resolved_root: Path,
        platform_dir: Path,
        on_progress: ProgressCallback,
        is_cancelled: CancelCheck,
    ) -> DownloadedFile:
        gallery_name = job.preferred_stem or job.title or "Gallery"
        gallery_dir = _pick_unique_directory(platform_dir, gallery_name)
        tracked_items: list[DownloadedItemMeta] = []
        succeeded_count = 0
        failed_count = 0
        warnings: list[str] = []
        total_bytes = 0
        count = len(items)

        try:
            with tempfile.TemporaryDirectory(
                prefix=f".tmp_{job.task_id}_", dir=platform_dir
            ) as tmp_dir_str:
                tmp_dir = Path(tmp_dir_str)
                for idx, item in enumerate(items):
                    if is_cancelled():
                        raise asyncio.CancelledError("Gallery download cancelled.")

                    temp_raw = tmp_dir / f"raw_{idx}"
                    item_stem = sanitize_filename(
                        item.title or f"item_{idx + 1:02d}",
                        fallback=f"item_{idx + 1:02d}",
                    )
                    numbered_stem = f"{idx + 1:02d}_{item_stem}"

                    try:
                        await safe_stream_to_file(
                            item.url,
                            temp_raw,
                            timeout_seconds=self._timeout_seconds,
                            max_size_bytes=self._max_image_size_bytes,
                            http_client_factory=self._http_client_factory,
                            is_cancelled=is_cancelled,
                        )
                        if item.media_type == MediaType.VIDEO:
                            final_path = resolve_safe_output_path(
                                gallery_dir,
                                stem=numbered_stem,
                                ext=item.ext or "mp4",
                            )
                            shutil.move(str(temp_raw), str(final_path))
                        else:
                            info = await self._image_processor.inspect(temp_raw)
                            target_ext = (
                                job.target_image_format.value
                                if job.target_image_format is not None
                                else info.ext
                            )
                            final_path = resolve_safe_output_path(
                                gallery_dir,
                                stem=numbered_stem,
                                ext=target_ext,
                            )
                            await self._finalize_image(
                                temp_raw=temp_raw,
                                detected_ext=info.ext,
                                target_format=job.target_image_format,
                                final_path=final_path,
                            )

                        item_size = final_path.stat().st_size
                        total_bytes += item_size
                        succeeded_count += 1
                        ext_out = final_path.suffix.lstrip(".").lower() or None
                        tracked_items.append(
                            DownloadedItemMeta(
                                index=idx,
                                filename=final_path.name,
                                relative_path=(
                                    final_path.resolve().relative_to(resolved_root).as_posix()
                                ),
                                file_size=item_size,
                                format=ext_out,
                                media_type=item.media_type,
                                status="completed",
                            )
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        failed_count += 1
                        err_msg = (
                            getattr(exc, "message", None)
                            or str(exc)
                            or "Item download failed"
                        )
                        warnings.append(f"Item {idx + 1} failed: {err_msg}")
                        tracked_items.append(
                            DownloadedItemMeta(
                                index=idx,
                                filename=f"{numbered_stem}.{item.ext or 'bin'}",
                                relative_path=None,
                                file_size=0,
                                format=item.ext,
                                media_type=item.media_type,
                                status="failed",
                                error=err_msg,
                            )
                        )
                    finally:
                        if temp_raw.exists():
                            with contextlib.suppress(OSError):
                                temp_raw.unlink()

                    pct = round(((idx + 1) / count) * 100.0, 2)
                    on_progress(
                        ProgressUpdate(
                            downloaded_bytes=total_bytes,
                            total_bytes=None if idx + 1 < count else total_bytes,
                            percentage=pct,
                            eta_seconds=0 if idx + 1 == count else None,
                        )
                    )
        except BaseException:
            if succeeded_count == 0 or is_cancelled():
                with contextlib.suppress(OSError):
                    shutil.rmtree(gallery_dir, ignore_errors=True)
            raise

        if succeeded_count == 0:
            with contextlib.suppress(OSError):
                shutil.rmtree(gallery_dir, ignore_errors=True)
            raise DownloadExecutionError("All items in the collection failed to download.")

        return DownloadedFile(
            file_path=gallery_dir,
            filename=gallery_dir.name,
            file_size=total_bytes,
            output_format=(
                job.target_image_format.value if job.target_image_format else "gallery"
            ),
            items=tuple(tracked_items),
            failed_count=failed_count,
            warnings=tuple(warnings),
        )

    async def _finalize_image(
        self,
        *,
        temp_raw: Path,
        detected_ext: str,
        target_format: ImageOutputFormat | None,
        final_path: Path,
    ) -> None:
        if target_format is not None and target_format.value != detected_ext:
            await self._image_processor.convert(temp_raw, final_path, target_format)
            return

        shutil.move(str(temp_raw), str(final_path))
