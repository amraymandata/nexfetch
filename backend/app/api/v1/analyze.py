"""URL analysis endpoints."""

from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import get_url_analyzer_service
from app.models.analysis import AnalysisResult, AnalyzeRequest
from app.services.url_analyzer import URLAnalyzerService

router = APIRouter(tags=["Analysis"])


@router.post(
    "/analyze",
    response_model=AnalysisResult,
    summary="Analyze a social media URL",
)
async def analyze_url(
    payload: AnalyzeRequest,
    analyzer: Annotated[URLAnalyzerService, Depends(get_url_analyzer_service)],
) -> AnalysisResult:
    """Validate a URL, detect its platform, and extract real metadata and formats."""
    return await analyzer.analyze(payload.url)
