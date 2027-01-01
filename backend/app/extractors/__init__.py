"""Platform-specific media extractors and registry."""

from app.extractors.base import BaseExtractor, ExtractorCapabilities
from app.extractors.direct_image import DirectImageExtractor
from app.extractors.facebook import FacebookExtractor
from app.extractors.instagram import InstagramExtractor
from app.extractors.registry import ExtractorRegistry
from app.extractors.snapchat import SnapchatExtractor
from app.extractors.tiktok import TikTokExtractor
from app.extractors.twitter import TwitterExtractor
from app.extractors.youtube import YouTubeExtractor

__all__ = [
    "BaseExtractor",
    "DirectImageExtractor",
    "ExtractorCapabilities",
    "ExtractorRegistry",
    "FacebookExtractor",
    "InstagramExtractor",
    "SnapchatExtractor",
    "TikTokExtractor",
    "TwitterExtractor",
    "YouTubeExtractor",
]
