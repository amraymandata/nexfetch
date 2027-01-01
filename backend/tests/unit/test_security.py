"""Unit tests for URL validation, SSRF defense, filename sanitization, and path containment."""

import socket
from pathlib import Path
from typing import Any

import pytest

from app.core.exceptions import InvalidURLError, NetworkError, SecurityViolationError
from app.core.logging import redact_url_for_logs
from app.core.security import (
    resolve_and_validate_host,
    resolve_safe_output_path,
    sanitize_filename,
    validate_and_sanitize_url,
)


def test_validate_and_sanitize_url_normalizes_valid_urls() -> None:
    cleaned = validate_and_sanitize_url("  HTTPS://WWW.YouTube.COM/watch?v=dQw4w9WgXcQ#t=10  ")
    assert cleaned == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "not-a-url",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "ftp://youtube.com/file.mp4",
        "https://youtube.com/watch?v=abc\nnewline",
        "https://youtube.com/watch?v=abc space",
        "https://intranet/watch?v=1",
        "https://youtube.com:" + "9" * 6 + "/watch",
        "https://example.com/" + "a" * 2050,
    ],
)
def test_validate_and_sanitize_url_rejects_malformed_or_disallowed_urls(bad_url: str) -> None:
    with pytest.raises(InvalidURLError):
        validate_and_sanitize_url(bad_url)


@pytest.mark.parametrize(
    "ssrf_url",
    [
        "http://localhost:8000/watch?v=1",
        "http://127.0.0.1/watch?v=1",
        "http://[::1]/watch?v=1",
        "http://10.0.0.5/watch?v=1",
        "http://192.168.1.10/watch?v=1",
        "http://169.254.169.254/latest/meta-data",
        "https://service.local/video",
        "https://api.internal/video",
        "https://user:secret@youtube.com/watch?v=1",
    ],
)
def test_validate_and_sanitize_url_blocks_ssrf_and_credentials(ssrf_url: str) -> None:
    with pytest.raises(SecurityViolationError):
        validate_and_sanitize_url(ssrf_url)


def test_sanitize_filename_removes_unsafe_chars_and_reserved_names() -> None:
    assert sanitize_filename('My <Awesome>: "Video" / Part 1?*') == "My _Awesome_ _Video_ _ Part 1"
    assert sanitize_filename("../../etc/passwd") == "etc_passwd"
    assert ".." not in sanitize_filename("..\\..\\secret")
    assert sanitize_filename("CON") == "_CON"
    assert sanitize_filename("nul") == "_nul"
    assert sanitize_filename("...") == "media"
    assert len(sanitize_filename("a" * 200, max_length=50)) == 50


def test_resolve_safe_output_path_prevents_overwrites_and_traversal(tmp_path: Path) -> None:
    first = resolve_safe_output_path(tmp_path, "Demo Video", "mp4", subfolder="youtube")
    assert first.parent == (tmp_path / "youtube").resolve()
    assert first.name == "Demo Video.mp4"
    first.write_bytes(b"video-1")

    second = resolve_safe_output_path(tmp_path, "Demo Video", "mp4", subfolder="youtube")
    assert second.name == "Demo Video (1).mp4"
    assert second.is_relative_to(tmp_path.resolve())


def test_redact_url_for_logs_hides_sensitive_query_params() -> None:
    redacted = redact_url_for_logs("https://youtube.com/watch?v=123&token=secret123&sig=abc")
    assert "v=123" in redacted
    assert "secret123" not in redacted
    assert "abc" not in redacted


@pytest.mark.asyncio
@pytest.mark.parametrize("rebinding_ip", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"])
async def test_resolve_and_validate_host_blocks_dns_rebinding(rebinding_ip: str) -> None:
    def _evil_dns(_host: str, _port: object, **_kwargs: object) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (rebinding_ip, 0))]

    with pytest.raises(SecurityViolationError):
        await resolve_and_validate_host("rebind.example.com", resolver=_evil_dns)


@pytest.mark.asyncio
async def test_resolve_and_validate_host_allows_public_ip_and_maps_dns_error() -> None:
    def _public_dns(_host: str, _port: object, **_kwargs: object) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 0))]

    ips = await resolve_and_validate_host("example.com", resolver=_public_dns)
    assert ips == ["93.184.216.34"]

    def _failing_dns(_host: str, _port: object, **_kwargs: object) -> list[tuple[Any, ...]]:
        raise OSError("DNS failure")

    with pytest.raises(NetworkError):
        await resolve_and_validate_host("missing.example.com", resolver=_failing_dns)
