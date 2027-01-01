"""Secure Instagram authentication configuration, header builders, and cookie helpers."""

import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.exceptions import InvalidURLError
from app.models.enums import InstagramAuthMode, InstagramBrowser

DEFAULT_DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_MAX_COOKIES_FILE_BYTES = 5 * 1024 * 1024
_SESSION_ID_KV_RE = re.compile(r"(?:^|;\s*)sessionid=([^;\s]+)", re.IGNORECASE)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def build_desktop_headers(*, referer: str | None = None) -> dict[str, str]:
    """Return realistic desktop browser headers for public media requests."""
    headers = {
        "User-Agent": DEFAULT_DESKTOP_USER_AGENT,
        "Accept-Language": "en-US,en;q=0.9",
    }
    if referer:
        headers["Referer"] = referer
    return headers


def normalize_instagram_session_id(raw: str | None) -> str | None:
    """Clean a user-supplied Instagram sessionid value or Cookie header snippet."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if _CONTROL_CHARS_RE.search(cleaned):
        raise InvalidURLError("Instagram session token contains invalid control characters.")

    match = _SESSION_ID_KV_RE.search(cleaned)
    if match:
        cleaned = match.group(1).strip()

    if not cleaned or _CONTROL_CHARS_RE.search(cleaned) or any(ch.isspace() for ch in cleaned):
        raise InvalidURLError("Instagram sessionid value must not contain whitespace.")
    if len(cleaned) > 512:
        raise InvalidURLError("Instagram sessionid value is unexpectedly long.")
    return cleaned


def validate_cookies_file_path(raw: str | None) -> str | None:
    """Validate that a configured Netscape cookies.txt path exists and is readable."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if _CONTROL_CHARS_RE.search(cleaned):
        raise InvalidURLError("Cookies file path contains invalid characters.")
    if cleaned.startswith("\\\\") or cleaned.startswith("//"):
        raise InvalidURLError("Network/UNC cookies file paths are not permitted.")

    path = Path(cleaned).expanduser()
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise InvalidURLError(
            f"Configured cookies file does not exist or cannot be accessed: {cleaned}"
        ) from exc

    if not resolved.is_file():
        raise InvalidURLError("Configured cookies path must point to a regular file.")

    size = resolved.stat().st_size
    if size <= 0 or size > _MAX_COOKIES_FILE_BYTES:
        raise InvalidURLError(
            "Configured cookies file must be non-empty and no larger than 5 MB."
        )
    return str(resolved)


@dataclass(frozen=True)
class InstagramAuthConfig:
    """Runtime Instagram authentication configuration loaded from SQLite settings."""

    mode: InstagramAuthMode = InstagramAuthMode.NONE
    cookies_file: str | None = None
    browser: InstagramBrowser | None = None
    session_id: str | None = None

    @property
    def is_configured(self) -> bool:
        """Return True when the active mode has usable authentication credentials."""
        if self.mode == InstagramAuthMode.COOKIES_FILE:
            return bool(self.cookies_file and Path(self.cookies_file).is_file())
        if self.mode == InstagramAuthMode.BROWSER:
            return self.browser is not None
        if self.mode == InstagramAuthMode.SESSION_ID:
            return bool(self.session_id)
        return False

    @contextmanager
    def ytdlp_cookie_opts(self) -> Iterator[dict[str, Any]]:
        """Yield yt-dlp cookie options, cleaning up any temporary cookie file on exit."""
        if self.mode == InstagramAuthMode.COOKIES_FILE and self.cookies_file:
            if Path(self.cookies_file).is_file():
                yield {"cookiefile": self.cookies_file}
                return
            yield {}
            return

        if self.mode == InstagramAuthMode.BROWSER and self.browser is not None:
            yield {"cookiesfrombrowser": (self.browser.value,)}
            return

        if self.mode == InstagramAuthMode.SESSION_ID and self.session_id:
            with tempfile.TemporaryDirectory(prefix="sdx_ig_ck_") as tmp_dir:
                cookie_path = Path(tmp_dir) / "cookies.txt"
                content = (
                    "# Netscape HTTP Cookie File\n"
                    f".instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\t{self.session_id}\n"
                )
                cookie_path.write_text(content, encoding="utf-8")
                yield {"cookiefile": str(cookie_path)}
            return

        yield {}

    def gallery_dl_cookies(self) -> dict[str, str] | str | tuple[str, ...] | None:
        """Return a cookies source accepted by gallery-dl's Extractor.cookies_load."""
        if self.mode == InstagramAuthMode.COOKIES_FILE and self.cookies_file:
            if Path(self.cookies_file).is_file():
                return self.cookies_file
            return None
        if self.mode == InstagramAuthMode.BROWSER and self.browser is not None:
            return (self.browser.value,)
        if self.mode == InstagramAuthMode.SESSION_ID and self.session_id:
            return {"sessionid": self.session_id}
        return None
