"""Download queue management endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import FileResponse

from app.api.deps import get_download_service
from app.models.download import (
    ClearHistoryRequest,
    ClearHistoryResponse,
    DownloadListResponse,
    DownloadRequest,
    DownloadTaskResponse,
    RenameDownloadRequest,
)
from app.models.enums import DownloadStatus, Platform
from app.services.download_service import DownloadService

router = APIRouter(prefix="/downloads", tags=["Downloads"])


@router.post(
    "",
    response_model=DownloadTaskResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue a media download",
)
async def create_download(
    payload: DownloadRequest,
    service: Annotated[DownloadService, Depends(get_download_service)],
) -> DownloadTaskResponse:
    """Analyze the URL, validate format selection, and queue the download."""
    return await service.start_download(payload)


@router.get(
    "",
    response_model=DownloadListResponse,
    summary="List download tasks",
)
async def list_downloads(
    service: Annotated[DownloadService, Depends(get_download_service)],
    status_filter: Annotated[DownloadStatus | None, Query(alias="status")] = None,
    platform: Annotated[Platform | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int | None, Query(ge=1, le=500)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DownloadListResponse:
    """Return tracked downloads with optional status, platform, search, and pagination filters."""
    return service.list_downloads(
        status=status_filter,
        platform=platform,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/clear-history",
    response_model=ClearHistoryResponse,
    summary="Clear finished download history",
)
async def clear_history(
    service: Annotated[DownloadService, Depends(get_download_service)],
    payload: ClearHistoryRequest | None = None,
) -> ClearHistoryResponse:
    """Remove completed, failed, or cancelled tasks without interrupting active downloads."""
    deleted = service.clear_history(status=payload.status if payload is not None else None)
    return ClearHistoryResponse(deleted_count=deleted)


@router.get(
    "/{download_id}",
    response_model=DownloadTaskResponse,
    summary="Get download task status",
)
async def get_download(
    download_id: str,
    service: Annotated[DownloadService, Depends(get_download_service)],
) -> DownloadTaskResponse:
    """Return live progress and metadata for a single download task."""
    return service.get_download(download_id)


@router.post(
    "/{download_id}/cancel",
    response_model=DownloadTaskResponse,
    summary="Cancel a queued or active download",
)
async def cancel_download(
    download_id: str,
    service: Annotated[DownloadService, Depends(get_download_service)],
) -> DownloadTaskResponse:
    """Request cooperative cancellation for a queued or running download."""
    return service.cancel_download(download_id)


@router.post(
    "/{download_id}/retry",
    response_model=DownloadTaskResponse,
    summary="Retry a failed or cancelled download",
)
async def retry_download(
    download_id: str,
    service: Annotated[DownloadService, Depends(get_download_service)],
) -> DownloadTaskResponse:
    """Re-queue a failed or cancelled download task."""
    return service.retry_download(download_id)


@router.post(
    "/{download_id}/rename",
    response_model=DownloadTaskResponse,
    summary="Rename a completed single-file download",
)
async def rename_download(
    download_id: str,
    payload: RenameDownloadRequest,
    service: Annotated[DownloadService, Depends(get_download_service)],
) -> DownloadTaskResponse:
    """Safely rename a completed download inside the confined downloads folder."""
    return service.rename_download(download_id, payload.filename)


@router.get(
    "/{download_id}/file",
    summary="Download completed file as attachment",
)
async def download_completed_file(
    download_id: str,
    service: Annotated[DownloadService, Depends(get_download_service)],
    item_index: Annotated[int | None, Query(ge=0)] = None,
) -> FileResponse:
    """Safely stream a completed output file scoped strictly by tracked download_id."""
    file_path, filename = service.get_download_file(download_id, item_index=item_index)
    return FileResponse(
        path=file_path,
        filename=filename,
        content_disposition_type="attachment",
    )


@router.delete(
    "/{download_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a download record from history",
)
async def delete_download(
    download_id: str,
    service: Annotated[DownloadService, Depends(get_download_service)],
) -> Response:
    """Delete a completed, failed, or cancelled task from the download list."""
    service.delete_download(download_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
