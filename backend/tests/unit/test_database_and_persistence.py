"""Unit tests for Phase 5 SQLite repositories, startup recovery, and folder organization."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.core.config import Settings
from app.database import (
    DownloadHistoryRepository,
    SettingsRepository,
    create_session_factory,
    create_sqlite_engine,
    init_db,
)
from app.downloaders.base import DownloadJob, resolve_job_output_directory
from app.models.download import DownloadProgress, DownloadTaskResponse
from app.models.enums import (
    AudioOutputFormat,
    DownloadMode,
    DownloadStatus,
    ImageOutputFormat,
    LocaleOption,
    Platform,
    ThemeModeOption,
    VideoContainer,
)
from app.models.settings import AppSettingsUpdate


def _make_job_and_resp(
    *,
    task_id: str,
    root: Path,
    platform: Platform = Platform.YOUTUBE,
    status: DownloadStatus = DownloadStatus.COMPLETED,
    title: str = "Sample Clip",
    created_at: datetime | None = None,
) -> tuple[DownloadJob, DownloadTaskResponse]:
    now = created_at or datetime.now(UTC)
    job = DownloadJob(
        task_id=task_id,
        url=f"https://example.com/{task_id}",
        platform=platform,
        output_dir=root,
        format_id="22",
        title=title,
        mode=DownloadMode.VIDEO,
    )
    resp = DownloadTaskResponse(
        id=task_id,
        url=job.url,
        platform=platform,
        title=title,
        format_id="22",
        mode=DownloadMode.VIDEO,
        output_format="mp4",
        status=status,
        progress=DownloadProgress(percentage=100.0 if status == DownloadStatus.COMPLETED else 0.0),
        filename=f"{title}.mp4" if status == DownloadStatus.COMPLETED else None,
        created_at=now,
        updated_at=now,
    )
    return job, resp


def test_history_repository_crud_search_pagination_and_startup_recovery(tmp_path: Path) -> None:
    db_path = tmp_path / "social_dx.db"
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    engine = create_sqlite_engine(db_path)
    init_db(engine)
    session_factory = create_session_factory(engine)
    repo = DownloadHistoryRepository(session_factory, download_dir)

    try:
        base_time = datetime.now(UTC) - timedelta(minutes=10)
        j1, r1 = _make_job_and_resp(
            task_id="t1",
            root=download_dir,
            platform=Platform.YOUTUBE,
            status=DownloadStatus.COMPLETED,
            title="Flutter Tutorial Video",
            created_at=base_time,
        )
        j2, r2 = _make_job_and_resp(
            task_id="t2",
            root=download_dir,
            platform=Platform.INSTAGRAM,
            status=DownloadStatus.DOWNLOADING,
            title="Beach Sunset Carousel",
            created_at=base_time + timedelta(seconds=10),
        )
        j3, r3 = _make_job_and_resp(
            task_id="t3",
            root=download_dir,
            platform=Platform.TIKTOK,
            status=DownloadStatus.QUEUED,
            title="Short Cooking Clip",
            created_at=base_time + timedelta(seconds=20),
        )
        repo.upsert_task(job=j1, response=r1)
        repo.upsert_task(job=j2, response=r2)
        repo.upsert_task(job=j3, response=r3)

        # Startup crash recovery marks prior queued/downloading rows as INTERRUPTED_BY_RESTART
        interrupted_count = repo.mark_interrupted_on_startup()
        assert interrupted_count == 2

        snap2 = repo.get_snapshot("t2")
        assert snap2 is not None
        assert snap2.response.status == DownloadStatus.FAILED
        assert snap2.response.error_code == "INTERRUPTED_BY_RESTART"

        # Filter by status, platform, search text, and paginate
        items, total = repo.list_tasks(status=DownloadStatus.FAILED, limit=1, offset=0)
        assert total == 2
        assert len(items) == 1
        assert items[0].id == "t3"  # newest first

        q_items, q_total = repo.list_tasks(platform=Platform.YOUTUBE, q="flutter")
        assert q_total == 1
        assert q_items[0].id == "t1"

        # Clear only failed history -> completed row t1 remains intact
        cleared = repo.clear_history(status=DownloadStatus.FAILED)
        assert cleared == 2
        remaining, rem_total = repo.list_tasks()
        assert rem_total == 1
        assert remaining[0].id == "t1"
    finally:
        engine.dispose()


def test_settings_repository_persists_partial_updates_across_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "settings.db"
    engine1 = create_sqlite_engine(db_path)
    init_db(engine1)
    repo1 = SettingsRepository(
        create_session_factory(engine1),
        default_max_concurrent=3,
        download_dir_name="downloads",
    )
    initial = repo1.get_settings()
    assert initial.locale == LocaleOption.EN
    assert initial.theme_mode == ThemeModeOption.DARK
    assert initial.max_concurrent_downloads == 3

    updated = repo1.update_settings(
        AppSettingsUpdate(
            locale=LocaleOption.AR,
            theme_mode=ThemeModeOption.LIGHT,
            default_video_container=VideoContainer.MKV,
            default_video_quality=1080,
            default_audio_format=AudioOutputFormat.FLAC,
            default_image_format=ImageOutputFormat.PNG,
            max_concurrent_downloads=6,
            organize_by_platform=True,
            organize_by_media_type=True,
        )
    )
    assert updated.locale == LocaleOption.AR
    assert updated.max_concurrent_downloads == 6
    engine1.dispose()

    engine2 = create_sqlite_engine(db_path)
    repo2 = SettingsRepository(create_session_factory(engine2))
    reloaded = repo2.get_settings()
    assert reloaded.locale == LocaleOption.AR
    assert reloaded.theme_mode == ThemeModeOption.LIGHT
    assert reloaded.default_video_container == VideoContainer.MKV
    assert reloaded.default_video_quality == 1080
    assert reloaded.default_audio_format == AudioOutputFormat.FLAC
    assert reloaded.default_image_format == ImageOutputFormat.PNG
    assert reloaded.max_concurrent_downloads == 6
    assert reloaded.organize_by_media_type is True
    engine2.dispose()


def test_resolve_job_output_directory_organization_variants(tmp_path: Path) -> None:
    root = tmp_path / "downloads"
    root.mkdir()

    default_job = DownloadJob(
        task_id="a1",
        url="https://example.com/1",
        platform=Platform.YOUTUBE,
        output_dir=root,
        format_id="22",
        title="Video",
        mode=DownloadMode.VIDEO,
        organize_by_platform=True,
        organize_by_media_type=False,
    )
    assert resolve_job_output_directory(default_job) == (root / "youtube").resolve()

    typed_audio_job = DownloadJob(
        task_id="a2",
        url="https://example.com/2",
        platform=Platform.TIKTOK,
        output_dir=root,
        format_id="audio",
        title="Song",
        mode=DownloadMode.AUDIO,
        target_audio_format=AudioOutputFormat.MP3,
        organize_by_platform=True,
        organize_by_media_type=True,
    )
    assert resolve_job_output_directory(typed_audio_job) == (root / "tiktok" / "audio").resolve()

    flat_job = DownloadJob(
        task_id="a3",
        url="https://example.com/3",
        platform=Platform.X,
        output_dir=root,
        format_id="img",
        title="Photo",
        mode=DownloadMode.IMAGE,
        organize_by_platform=False,
        organize_by_media_type=True,
    )
    assert resolve_job_output_directory(flat_job) == (root / "image").resolve()


def test_settings_resolves_isolated_test_db_path(tmp_path: Path) -> None:
    cfg = Settings(environment="test", download_dir=tmp_path / "downloads")
    assert cfg.resolved_database_path == (tmp_path / "social_dx.db").resolve()
