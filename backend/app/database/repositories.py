"""Repository classes translating between ORM entities and domain schemas."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.instagram_auth import (
    InstagramAuthConfig,
    normalize_instagram_session_id,
    validate_cookies_file_path,
)
from app.database.orm_models import AppSettingsRecord, DownloadTaskRecord
from app.downloaders.base import DownloadJob, ImageDownloadItem
from app.models.download import DownloadedItemMeta, DownloadProgress, DownloadTaskResponse
from app.models.enums import (
    AudioOutputFormat,
    DownloadMode,
    DownloadStatus,
    ImageOutputFormat,
    InstagramAuthMode,
    InstagramBrowser,
    LocaleOption,
    MediaType,
    Platform,
    ThemeModeOption,
    VideoContainer,
)
from app.models.settings import AppSettingsResponse, AppSettingsUpdate

_TERMINAL_STATUSES = (
    DownloadStatus.COMPLETED.value,
    DownloadStatus.FAILED.value,
    DownloadStatus.CANCELLED.value,
)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _serialize_image_items(items: tuple[ImageDownloadItem, ...]) -> str:
    payload = [
        {
            "format_id": item.format_id,
            "url": item.url,
            "ext": item.ext,
            "title": item.title,
            "media_type": item.media_type.value,
        }
        for item in items
    ]
    return json.dumps(payload)


def _deserialize_image_items(raw: str) -> tuple[ImageDownloadItem, ...]:
    try:
        loaded = json.loads(raw or "[]")
    except ValueError:
        return ()
    items: list[ImageDownloadItem] = []
    for entry in loaded:
        if not isinstance(entry, dict):
            continue
        items.append(
            ImageDownloadItem(
                format_id=str(entry.get("format_id", "img_0")),
                url=str(entry.get("url", "")),
                ext=str(entry.get("ext", "jpg")),
                title=entry.get("title"),
                media_type=MediaType(entry.get("media_type", MediaType.IMAGE.value)),
            )
        )
    return tuple(items)


def _serialize_downloaded_items(items: list[DownloadedItemMeta]) -> str:
    return json.dumps([item.model_dump(mode="json") for item in items])


def _deserialize_downloaded_items(raw: str) -> list[DownloadedItemMeta]:
    try:
        loaded = json.loads(raw or "[]")
    except ValueError:
        return []
    return [
        DownloadedItemMeta.model_validate(entry)
        for entry in loaded
        if isinstance(entry, dict)
    ]


@dataclass(frozen=True)
class PersistedTaskSnapshot:
    """Hydrated download task and underlying job metadata loaded from SQLite."""

    response: DownloadTaskResponse
    job: DownloadJob


def _record_to_response(record: DownloadTaskRecord) -> DownloadTaskResponse:
    try:
        progress = DownloadProgress.model_validate_json(record.progress_json or "{}")
    except ValueError:
        progress = DownloadProgress()

    try:
        warnings = json.loads(record.warnings_json or "[]")
    except ValueError:
        warnings = []

    return DownloadTaskResponse(
        id=record.id,
        url=record.url,
        platform=Platform(record.platform),
        title=record.title,
        format_id=record.format_id,
        mode=DownloadMode(record.mode),
        output_format=record.output_format,
        status=DownloadStatus(record.status),
        progress=progress,
        filename=record.filename,
        relative_path=record.relative_path,
        file_size=record.file_size,
        file_count=record.file_count,
        failed_count=record.failed_count,
        items=_deserialize_downloaded_items(record.items_json),
        warnings=[str(w) for w in warnings],
        error_code=record.error_code,
        error_message=record.error_message,
        created_at=_ensure_utc(record.created_at) or datetime.now(UTC),
        updated_at=_ensure_utc(record.updated_at) or datetime.now(UTC),
        completed_at=_ensure_utc(record.completed_at),
    )


def _record_to_snapshot(record: DownloadTaskRecord, download_dir: Path) -> PersistedTaskSnapshot:
    response = _record_to_response(record)
    job = DownloadJob(
        task_id=record.id,
        url=record.url,
        platform=Platform(record.platform),
        output_dir=download_dir,
        format_id=record.format_id,
        title=record.title or "media",
        preferred_stem=record.preferred_stem,
        mode=DownloadMode(record.mode),
        audio_format_id=record.audio_format_id,
        target_video_container=(
            VideoContainer(record.target_video_container)
            if record.target_video_container
            else None
        ),
        target_audio_format=(
            AudioOutputFormat(record.target_audio_format)
            if record.target_audio_format
            else None
        ),
        target_audio_bitrate_kbps=record.target_audio_bitrate_kbps,
        target_image_format=(
            ImageOutputFormat(record.target_image_format)
            if record.target_image_format
            else None
        ),
        image_items=_deserialize_image_items(record.image_items_json),
        duration_seconds=record.duration_seconds,
        video_codec=record.video_codec,
        audio_codec=record.audio_codec,
        organize_by_platform=record.organize_by_platform,
        organize_by_media_type=record.organize_by_media_type,
    )
    return PersistedTaskSnapshot(response=response, job=job)


class DownloadHistoryRepository:
    """SQLite persistence repository for download queue tasks and history."""

    def __init__(self, session_factory: sessionmaker[Session], download_dir: Path) -> None:
        self._session_factory = session_factory
        self._download_dir = download_dir.resolve()

    def upsert_task(self, *, job: DownloadJob, response: DownloadTaskResponse) -> None:
        """Insert or update a complete download task snapshot atomically."""
        with self._session_factory() as session:
            record = session.get(DownloadTaskRecord, response.id)
            if record is None:
                record = DownloadTaskRecord(id=response.id)
                session.add(record)

            record.url = response.url
            record.platform = response.platform.value
            record.title = response.title
            record.preferred_stem = job.preferred_stem
            record.format_id = job.format_id
            record.audio_format_id = job.audio_format_id
            record.target_video_container = (
                job.target_video_container.value if job.target_video_container else None
            )
            record.target_audio_format = (
                job.target_audio_format.value if job.target_audio_format else None
            )
            record.target_audio_bitrate_kbps = job.target_audio_bitrate_kbps
            record.target_image_format = (
                job.target_image_format.value if job.target_image_format else None
            )
            record.image_items_json = _serialize_image_items(job.image_items)
            record.duration_seconds = job.duration_seconds
            record.video_codec = job.video_codec
            record.audio_codec = job.audio_codec
            record.organize_by_platform = job.organize_by_platform
            record.organize_by_media_type = job.organize_by_media_type

            record.mode = response.mode.value
            record.output_format = response.output_format
            record.status = response.status.value
            record.progress_json = response.progress.model_dump_json()
            record.filename = response.filename
            record.relative_path = response.relative_path
            record.file_size = response.file_size
            record.file_count = response.file_count
            record.failed_count = response.failed_count
            record.items_json = _serialize_downloaded_items(response.items)
            record.warnings_json = json.dumps(response.warnings)
            record.error_code = response.error_code
            record.error_message = response.error_message
            record.created_at = _ensure_utc(response.created_at) or datetime.now(UTC)
            record.updated_at = _ensure_utc(response.updated_at) or datetime.now(UTC)
            record.completed_at = _ensure_utc(response.completed_at)
            session.commit()

    def get_snapshot(self, download_id: str) -> PersistedTaskSnapshot | None:
        """Fetch a persisted download task and job metadata by ID."""
        with self._session_factory() as session:
            record = session.get(DownloadTaskRecord, download_id)
            if record is None:
                return None
            return _record_to_snapshot(record, self._download_dir)

    def load_all_snapshots(self) -> list[PersistedTaskSnapshot]:
        """Load all persisted tasks ordered newest first."""
        with self._session_factory() as session:
            stmt = select(DownloadTaskRecord).order_by(DownloadTaskRecord.created_at.desc())
            rows = session.scalars(stmt).all()
            return [_record_to_snapshot(row, self._download_dir) for row in rows]

    def list_tasks(
        self,
        *,
        status: DownloadStatus | None = None,
        platform: Platform | None = None,
        q: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[DownloadTaskResponse], int]:
        """Query persisted download history with SQL filters and pagination."""
        conditions: list[Any] = []
        if status is not None:
            conditions.append(DownloadTaskRecord.status == status.value)
        if platform is not None:
            conditions.append(DownloadTaskRecord.platform == platform.value)
        if q is not None and q.strip():
            pattern = f"%{q.strip().lower()}%"
            conditions.append(
                or_(
                    func.lower(func.coalesce(DownloadTaskRecord.title, "")).like(pattern),
                    func.lower(DownloadTaskRecord.url).like(pattern),
                    func.lower(func.coalesce(DownloadTaskRecord.filename, "")).like(pattern),
                    func.lower(func.coalesce(DownloadTaskRecord.output_format, "")).like(pattern),
                )
            )

        with self._session_factory() as session:
            count_stmt = select(func.count()).select_from(DownloadTaskRecord)
            data_stmt = select(DownloadTaskRecord).order_by(DownloadTaskRecord.created_at.desc())
            if conditions:
                count_stmt = count_stmt.where(*conditions)
                data_stmt = data_stmt.where(*conditions)
            total = int(session.scalar(count_stmt) or 0)
            if offset > 0:
                data_stmt = data_stmt.offset(offset)
            if limit is not None:
                data_stmt = data_stmt.limit(limit)
            rows = session.scalars(data_stmt).all()
            return ([_record_to_response(row) for row in rows], total)

    def mark_interrupted_on_startup(self) -> int:
        """Mark tasks left queued/downloading from a previous process as failed."""
        now = datetime.now(UTC)
        with self._session_factory() as session:
            stmt = (
                update(DownloadTaskRecord)
                .where(
                    DownloadTaskRecord.status.in_(
                        (DownloadStatus.QUEUED.value, DownloadStatus.DOWNLOADING.value)
                    )
                )
                .values(
                    status=DownloadStatus.FAILED.value,
                    error_code="INTERRUPTED_BY_RESTART",
                    error_message=(
                        "Server restarted before this download finished. Retry to resume."
                    ),
                    updated_at=now,
                )
            )
            result = session.execute(stmt)
            session.commit()
            return int(result.rowcount or 0)

    def delete_task(self, download_id: str) -> bool:
        """Delete a single persisted task by ID."""
        with self._session_factory() as session:
            result = session.execute(
                delete(DownloadTaskRecord).where(DownloadTaskRecord.id == download_id)
            )
            session.commit()
            return int(result.rowcount or 0) > 0

    def clear_history(self, status: DownloadStatus | None = None) -> int:
        """Delete terminal history entries (never removing active/queued tasks)."""
        allowed = (
            [status.value]
            if status is not None and status.value in _TERMINAL_STATUSES
            else list(_TERMINAL_STATUSES)
        )
        with self._session_factory() as session:
            result = session.execute(
                delete(DownloadTaskRecord).where(DownloadTaskRecord.status.in_(allowed))
            )
            session.commit()
            return int(result.rowcount or 0)

    def prune_terminal_tasks(self, keep_limit: int) -> int:
        """Enforce max_history by pruning oldest terminal records when limit is exceeded."""
        with self._session_factory() as session:
            total = int(
                session.scalar(select(func.count()).select_from(DownloadTaskRecord)) or 0
            )
            if total < keep_limit:
                return 0
            excess = total - keep_limit + 1
            old_ids = session.scalars(
                select(DownloadTaskRecord.id)
                .where(DownloadTaskRecord.status.in_(_TERMINAL_STATUSES))
                .order_by(DownloadTaskRecord.created_at.asc())
                .limit(excess)
            ).all()
            if not old_ids:
                return 0
            result = session.execute(
                delete(DownloadTaskRecord).where(DownloadTaskRecord.id.in_(old_ids))
            )
            session.commit()
            return int(result.rowcount or 0)


class SettingsRepository:
    """SQLite persistence repository for user preferences and organization rules."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        default_max_concurrent: int = 3,
        download_dir_name: str = "downloads",
    ) -> None:
        self._session_factory = session_factory
        self._default_max_concurrent = default_max_concurrent
        self._download_dir_name = download_dir_name

    def _to_response(self, record: AppSettingsRecord) -> AppSettingsResponse:
        return AppSettingsResponse(
            theme_mode=ThemeModeOption(record.theme_mode),
            locale=LocaleOption(record.locale),
            default_video_container=(
                VideoContainer(record.default_video_container)
                if record.default_video_container
                else None
            ),
            default_video_quality=record.default_video_quality,
            default_audio_format=(
                AudioOutputFormat(record.default_audio_format)
                if record.default_audio_format
                else None
            ),
            default_audio_bitrate_kbps=record.default_audio_bitrate_kbps,
            default_image_format=(
                ImageOutputFormat(record.default_image_format)
                if record.default_image_format
                else None
            ),
            max_concurrent_downloads=record.max_concurrent_downloads,
            organize_by_platform=record.organize_by_platform,
            organize_by_media_type=record.organize_by_media_type,
            instagram_auth_mode=InstagramAuthMode(record.instagram_auth_mode or "none"),
            instagram_cookies_file=record.instagram_cookies_file,
            instagram_browser=(
                InstagramBrowser(record.instagram_browser) if record.instagram_browser else None
            ),
            instagram_has_session_id=bool(record.instagram_session_id),
            download_dir_name=self._download_dir_name,
            history_persistence="sqlite",
            updated_at=_ensure_utc(record.updated_at) or datetime.now(UTC),
        )

    def get_settings(self) -> AppSettingsResponse:
        """Return persisted settings, creating the default singleton row on first run."""
        with self._session_factory() as session:
            record = session.get(AppSettingsRecord, 1)
            if record is None:
                record = AppSettingsRecord(
                    id=1,
                    max_concurrent_downloads=self._default_max_concurrent,
                    updated_at=datetime.now(UTC),
                )
                session.add(record)
                session.commit()
                session.refresh(record)
            return self._to_response(record)

    def update_settings(self, patch: AppSettingsUpdate) -> AppSettingsResponse:
        """Apply explicitly provided setting updates and persist atomically."""
        fields_set = patch.model_fields_set
        with self._session_factory() as session:
            record = session.get(AppSettingsRecord, 1)
            if record is None:
                record = AppSettingsRecord(
                    id=1,
                    max_concurrent_downloads=self._default_max_concurrent,
                )
                session.add(record)

            if "theme_mode" in fields_set and patch.theme_mode is not None:
                record.theme_mode = patch.theme_mode.value
            if "locale" in fields_set and patch.locale is not None:
                record.locale = patch.locale.value
            if "default_video_container" in fields_set:
                record.default_video_container = (
                    patch.default_video_container.value
                    if patch.default_video_container is not None
                    else None
                )
            if "default_video_quality" in fields_set:
                record.default_video_quality = patch.default_video_quality
            if "default_audio_format" in fields_set:
                record.default_audio_format = (
                    patch.default_audio_format.value
                    if patch.default_audio_format is not None
                    else None
                )
            if "default_audio_bitrate_kbps" in fields_set:
                record.default_audio_bitrate_kbps = patch.default_audio_bitrate_kbps
            if "default_image_format" in fields_set:
                record.default_image_format = (
                    patch.default_image_format.value
                    if patch.default_image_format is not None
                    else None
                )
            if (
                "max_concurrent_downloads" in fields_set
                and patch.max_concurrent_downloads is not None
            ):
                record.max_concurrent_downloads = patch.max_concurrent_downloads
            if "organize_by_platform" in fields_set and patch.organize_by_platform is not None:
                record.organize_by_platform = patch.organize_by_platform
            if (
                "organize_by_media_type" in fields_set
                and patch.organize_by_media_type is not None
            ):
                record.organize_by_media_type = patch.organize_by_media_type
            if "instagram_auth_mode" in fields_set and patch.instagram_auth_mode is not None:
                record.instagram_auth_mode = patch.instagram_auth_mode.value
            if "instagram_cookies_file" in fields_set:
                record.instagram_cookies_file = validate_cookies_file_path(
                    patch.instagram_cookies_file
                )
            if "instagram_browser" in fields_set:
                record.instagram_browser = (
                    patch.instagram_browser.value if patch.instagram_browser is not None else None
                )
            if patch.clear_instagram_session_id:
                record.instagram_session_id = None
            elif "instagram_session_id" in fields_set and patch.instagram_session_id is not None:
                normalized_token = normalize_instagram_session_id(patch.instagram_session_id)
                if normalized_token is not None:
                    record.instagram_session_id = normalized_token

            record.updated_at = datetime.now(UTC)
            session.commit()
            session.refresh(record)
            return self._to_response(record)

    def get_instagram_auth_config(self) -> InstagramAuthConfig:
        """Return runtime Instagram authentication config (including secret token)."""
        with self._session_factory() as session:
            record = session.get(AppSettingsRecord, 1)
            if record is None:
                return InstagramAuthConfig()
            try:
                mode = InstagramAuthMode(record.instagram_auth_mode or "none")
            except ValueError:
                mode = InstagramAuthMode.NONE
            browser: InstagramBrowser | None = None
            if record.instagram_browser:
                try:
                    browser = InstagramBrowser(record.instagram_browser)
                except ValueError:
                    browser = None
            return InstagramAuthConfig(
                mode=mode,
                cookies_file=record.instagram_cookies_file,
                browser=browser,
                session_id=record.instagram_session_id,
            )
