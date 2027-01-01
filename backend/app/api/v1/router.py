"""Aggregated v1 API router."""

from fastapi import APIRouter

from app.api.v1 import analyze, downloads, health, settings

api_v1_router = APIRouter()
api_v1_router.include_router(health.router)
api_v1_router.include_router(analyze.router)
api_v1_router.include_router(downloads.router)
api_v1_router.include_router(settings.router)
