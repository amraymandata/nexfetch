"""Security helpers: URL validation, DNS-rebinding defense, filename safety, path confinement."""

import asyncio
import ipaddress
import re
import socket
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.core.exceptions import InvalidURLError, NetworkError, SecurityViolationError

MAX_URL_LENGTH = 2048
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_BLOCKED_HOSTNAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost"})
_BLOCKED_HOST_SUFFIXES = (".local", ".localhost", ".internal", ".arpa")

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]+')
_WHITESPACE_RE = re.compile(r"\s+")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def _is_disallowed_ip(hostname: str) -> bool:
    """Return True if hostname is an IP literal in a non-public/local range."""
    cleaned = hostname.strip("[]")
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False

    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_and_sanitize_url(raw_url: str) -> str:
    """Validate and normalize a user-supplied HTTP/HTTPS URL.

    Enforces scheme restrictions, length caps, control-character rejection,
    credential-free netlocs, and SSRF protections against local/private hosts.
    """
    if not isinstance(raw_url, str):
        raise InvalidURLError("URL must be a string.")

    trimmed = raw_url.strip()
    if not trimmed:
        raise InvalidURLError("URL cannot be empty.")

    if len(trimmed) > MAX_URL_LENGTH:
        raise InvalidURLError(f"URL exceeds maximum length of {MAX_URL_LENGTH} characters.")

    if _CONTROL_CHARS_RE.search(trimmed) or any(ch.isspace() for ch in trimmed):
        raise InvalidURLError("URL contains invalid whitespace or control characters.")

    try:
        parts = urlsplit(trimmed)
    except ValueError as exc:
        raise InvalidURLError("Malformed URL.") from exc

    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise InvalidURLError("Only HTTP and HTTPS URLs are supported.")

    if parts.username or parts.password:
        raise SecurityViolationError("URLs containing embedded credentials are not allowed.")

    hostname = parts.hostname
    if not hostname:
        raise InvalidURLError("URL must include a valid host name.")

    normalized_host = hostname.lower().rstrip(".")
    if (
        normalized_host in _BLOCKED_HOSTNAMES
        or any(normalized_host.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES)
        or _is_disallowed_ip(normalized_host)
    ):
        raise SecurityViolationError("Local or private network addresses are not permitted.")

    if "." not in normalized_host:
        raise InvalidURLError("URL host must be a valid public domain name.")

    try:
        port = parts.port
    except ValueError as exc:
        raise InvalidURLError("URL contains an invalid port number.") from exc

    netloc = normalized_host
    if port is not None:
        netloc = f"{normalized_host}:{port}"

    return urlunsplit((scheme, netloc, parts.path, parts.query, ""))


async def resolve_and_validate_host(
    hostname: str,
    *,
    resolver: Callable[..., list[Any]] | None = None,
) -> list[str]:
    """Resolve hostname via DNS and verify every resolved IP is public (anti-DNS-rebinding)."""
    cleaned = hostname.lower().rstrip(".").strip("[]")
    if _is_disallowed_ip(cleaned):
        raise SecurityViolationError("Local or private network addresses are not permitted.")

    try:
        ipaddress.ip_address(cleaned)
        return [cleaned]
    except ValueError:
        pass

    dns_fn = resolver or socket.getaddrinfo
    try:
        records = await asyncio.to_thread(dns_fn, cleaned, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise NetworkError(f"DNS lookup failed for host '{cleaned}'.") from exc

    resolved_ips: list[str] = []
    for record in records:
        sockaddr = record[4] if len(record) >= 5 else ()
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        if _is_disallowed_ip(ip_str):
            raise SecurityViolationError(
                "Remote hostname resolved to a disallowed local or private IP address."
            )
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise NetworkError(f"No public IP addresses resolved for host '{cleaned}'.")
    return resolved_ips


def sanitize_filename(name: str, fallback: str = "media", max_length: int = 120) -> str:
    """Sanitize an untrusted string into a safe cross-platform filename stem."""
    normalized = unicodedata.normalize("NFKC", name or "")
    cleaned = _UNSAFE_FILENAME_CHARS_RE.sub("_", normalized)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" ._-")

    if not cleaned or cleaned in {".", ".."}:
        cleaned = fallback

    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" ._-") or fallback

    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"

    return cleaned


def resolve_unique_path_in_dir(
    target_dir: Path,
    *,
    stem: str,
    ext: str,
    confined_root: Path,
    exclude_path: Path | None = None,
) -> Path:
    """Resolve a collision-free file path inside target_dir confined under confined_root."""
    resolved_root = confined_root.resolve()
    resolved_dir = target_dir.resolve()
    if not resolved_dir.is_relative_to(resolved_root):
        raise SecurityViolationError("Resolved directory escapes configured download root.")

    resolved_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = sanitize_filename(stem, fallback="media")
    safe_ext = re.sub(r"[^a-zA-Z0-9]", "", (ext or "bin").lstrip("."))[:10] or "bin"

    resolved_exclude = exclude_path.resolve() if exclude_path is not None else None
    candidate = (resolved_dir / f"{safe_stem}.{safe_ext}").resolve()
    if not candidate.is_relative_to(resolved_root):
        raise SecurityViolationError("Resolved file path escapes configured download root.")

    counter = 1
    while candidate.exists() and candidate != resolved_exclude:
        candidate = (resolved_dir / f"{safe_stem} ({counter}).{safe_ext}").resolve()
        if not candidate.is_relative_to(resolved_root):
            raise SecurityViolationError("Resolved file path escapes configured download root.")
        counter += 1

    return candidate


def resolve_safe_output_path(
    base_dir: Path,
    stem: str,
    ext: str,
    subfolder: str | None = None,
) -> Path:
    """Build a collision-free output path strictly confined within base_dir."""
    resolved_base = base_dir.resolve()
    target_dir = resolved_base

    if subfolder:
        safe_sub = sanitize_filename(subfolder, fallback="downloads", max_length=60)
        target_dir = (resolved_base / safe_sub).resolve()
        if not target_dir.is_relative_to(resolved_base):
            raise SecurityViolationError("Resolved directory escapes configured download root.")

    return resolve_unique_path_in_dir(
        target_dir,
        stem=stem,
        ext=ext,
        confined_root=resolved_base,
    )
