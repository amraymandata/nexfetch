"""Structured logging configuration and sensitive query redaction."""

import logging
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_SENSITIVE_QUERY_KEYS = frozenset(
    {
        "token",
        "access_token",
        "auth",
        "key",
        "api_key",
        "sig",
        "signature",
        "cookie",
        "session",
        "password",
    }
)


def redact_url_for_logs(url: str) -> str:
    """Redact potentially sensitive query parameters before logging a URL."""
    try:
        parts = urlsplit(url)
        if not parts.query:
            return url
        sanitized_pairs = [
            (k, "***" if k.lower() in _SENSITIVE_QUERY_KEYS else v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
        ]
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(sanitized_pairs), "")
        )
    except ValueError:
        return "<unparseable-url>"


def configure_logging(level: str = "INFO") -> None:
    """Configure consistent application-wide logging formatting."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root_logger = logging.getLogger()

    if not root_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
        handler.setFormatter(formatter)
        root_logger.addHandler(handler)

    root_logger.setLevel(numeric_level)
    logging.getLogger("app").setLevel(numeric_level)
