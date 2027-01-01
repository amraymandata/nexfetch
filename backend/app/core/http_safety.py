"""SSRF-safe asynchronous HTTP download and redirect resolution helpers."""

import asyncio
import contextlib
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.exceptions import (
    DownloadExecutionError,
    NetworkError,
    RateLimitError,
    SecurityViolationError,
)
from app.core.security import resolve_and_validate_host, validate_and_sanitize_url

ProgressBytesCallback = Callable[[int, int | None], None]
CancelCheck = Callable[[], bool]

_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_DEFAULT_HEADERS = {"User-Agent": "NexFetch/1.0"}


async def _validate_hop_dns(
    url: str,
    *,
    enforce_dns_check: bool,
    dns_resolver: Callable[..., list[Any]] | None,
) -> str:
    sanitized = validate_and_sanitize_url(url)
    if enforce_dns_check:
        hostname = urlsplit(sanitized).hostname or ""
        await resolve_and_validate_host(hostname, resolver=dns_resolver)
    return sanitized


async def safe_resolve_redirects(
    url: str,
    *,
    timeout_seconds: float = 15.0,
    max_redirects: int = 5,
    http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
    dns_resolver: Callable[..., list[Any]] | None = None,
) -> str:
    """Resolve HTTP redirects safely while validating every intermediate URL and DNS target.

    Never sends credentials or cookies across hops.
    """
    enforce_dns = http_client_factory is None or dns_resolver is not None
    current_url = await _validate_hop_dns(
        url, enforce_dns_check=enforce_dns, dns_resolver=dns_resolver
    )

    def _default_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            headers=_DEFAULT_HEADERS,
        )

    factory = http_client_factory or _default_client

    try:
        async with factory() as client:
            for _ in range(max_redirects + 1):
                response = await client.head(current_url)
                if response.status_code in (405, 501):
                    async with client.stream("GET", current_url) as get_resp:
                        if get_resp.status_code in _REDIRECT_STATUS_CODES:
                            location = get_resp.headers.get("location")
                            if not location:
                                return current_url
                            current_url = await _validate_hop_dns(
                                urljoin(current_url, location),
                                enforce_dns_check=enforce_dns,
                                dns_resolver=dns_resolver,
                            )
                            continue
                        return current_url

                if response.status_code in _REDIRECT_STATUS_CODES:
                    location = response.headers.get("location")
                    if not location:
                        return current_url
                    current_url = await _validate_hop_dns(
                        urljoin(current_url, location),
                        enforce_dns_check=enforce_dns,
                        dns_resolver=dns_resolver,
                    )
                    continue

                return current_url
    except (SecurityViolationError, NetworkError):
        raise
    except httpx.TimeoutException as exc:
        raise NetworkError("Timed out while resolving shortened URL redirects.") from exc
    except httpx.HTTPError as exc:
        raise NetworkError(f"Network error while resolving redirects: {exc}") from exc

    raise DownloadExecutionError("Exceeded maximum HTTP redirect limit.")


async def safe_stream_to_file(
    url: str,
    dest_path: Path,
    *,
    timeout_seconds: float = 30.0,
    max_size_bytes: int = 50 * 1024 * 1024,
    max_redirects: int = 5,
    http_client_factory: Callable[[], httpx.AsyncClient] | None = None,
    dns_resolver: Callable[..., list[Any]] | None = None,
    on_progress: ProgressBytesCallback | None = None,
    is_cancelled: CancelCheck | None = None,
) -> tuple[str, str | None, int]:
    """Download a public HTTP/HTTPS resource safely to dest_path, validating every redirect.

    Returns (final_url, content_type, total_bytes_written).
    """
    enforce_dns = http_client_factory is None or dns_resolver is not None
    current_url = await _validate_hop_dns(
        url, enforce_dns_check=enforce_dns, dns_resolver=dns_resolver
    )
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = dest_path.with_name(f".part_{dest_path.name}")

    def _default_client() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            headers=_DEFAULT_HEADERS,
        )

    factory = http_client_factory or _default_client

    try:
        async with factory() as client:
            for _ in range(max_redirects + 1):
                if is_cancelled and is_cancelled():
                    raise asyncio.CancelledError("HTTP download cancelled by user.")

                async with client.stream("GET", current_url) as response:
                    if response.status_code in _REDIRECT_STATUS_CODES:
                        location = response.headers.get("location")
                        if not location:
                            raise DownloadExecutionError("HTTP redirect missing Location header.")
                        current_url = await _validate_hop_dns(
                            urljoin(current_url, location),
                            enforce_dns_check=enforce_dns,
                            dns_resolver=dns_resolver,
                        )
                        continue

                    if response.status_code == 429:
                        raise RateLimitError("Remote host rate-limited media download.")

                    if response.status_code >= 400:
                        raise DownloadExecutionError(
                            f"Remote server returned HTTP {response.status_code}."
                        )

                    content_length_raw = response.headers.get("content-length")
                    total_bytes: int | None = None
                    if content_length_raw and content_length_raw.isdigit():
                        total_bytes = int(content_length_raw)
                        if total_bytes > max_size_bytes:
                            raise SecurityViolationError(
                                f"Remote file size ({total_bytes} bytes) exceeds limit."
                            )

                    written = 0
                    with temp_path.open("wb") as handle:
                        async for chunk in response.aiter_bytes(chunk_size=65536):
                            if is_cancelled and is_cancelled():
                                raise asyncio.CancelledError("HTTP download cancelled by user.")
                            written += len(chunk)
                            if written > max_size_bytes:
                                raise SecurityViolationError(
                                    f"Downloaded stream exceeded maximum allowed size "
                                    f"({max_size_bytes} bytes)."
                                )
                            handle.write(chunk)
                            if on_progress:
                                on_progress(written, total_bytes)

                    temp_path.replace(dest_path)
                    content_type = response.headers.get("content-type")
                    return current_url, content_type, written

            raise DownloadExecutionError("Exceeded maximum HTTP redirect limit.")
    except asyncio.CancelledError:
        raise
    except (SecurityViolationError, DownloadExecutionError, RateLimitError, NetworkError):
        raise
    except httpx.TimeoutException as exc:
        raise DownloadExecutionError("HTTP download timed out.") from exc
    except httpx.HTTPError as exc:
        raise DownloadExecutionError(f"HTTP transfer failed: {exc}") from exc
    finally:
        if temp_path.exists():
            with contextlib.suppress(OSError):
                temp_path.unlink()
