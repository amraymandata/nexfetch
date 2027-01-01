"""Persisted application settings endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_settings_service
from app.models.settings import AppSettingsResponse, AppSettingsUpdate
from app.services.settings_service import SettingsService

router = APIRouter(prefix="/settings", tags=["Settings"])


@router.get(
    "",
    response_model=AppSettingsResponse,
    summary="Get persisted settings",
)
async def get_settings(
    service: Annotated[SettingsService, Depends(get_settings_service)],
) -> AppSettingsResponse:
    """Return persistent user preferences and organization defaults."""
    return service.get_settings()


@router.put(
    "",
    response_model=AppSettingsResponse,
    summary="Update persisted settings",
)
async def update_settings(
    payload: AppSettingsUpdate,
    service: Annotated[SettingsService, Depends(get_settings_service)],
) -> AppSettingsResponse:
    """Persist updated user preferences cleanly in SQLite."""
    return service.update_settings(payload)
