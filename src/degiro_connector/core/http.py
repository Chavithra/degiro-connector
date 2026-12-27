"""Shared low-level HTTP session, header, URL-segment, and redaction helpers."""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import quote

import requests

from degiro_connector.core.constants import headers as default_headers


def build_http_session(
    headers: Mapping[str, str] | None = None,
) -> requests.Session:
    """Create a ``requests.Session`` pre-populated with default DEGIRO headers."""
    http_session = requests.Session()
    http_session.headers.update(default_headers.HEADERS)
    if headers:
        http_session.headers.update(headers)
    return http_session


def _is_requests_builtin_header(name_lower: str, value: object) -> bool:
    if not isinstance(value, str):
        return False
    if name_lower == "user-agent":
        return value.startswith("python-requests/")
    if name_lower == "accept":
        return value.strip() == "*/*"
    return False


def missing_default_headers(
    http_session: requests.Session,
    extra_headers: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return default DEGIRO headers not already set on the session or request."""
    session_headers = getattr(http_session, "headers", None) or {}
    existing_lower = {
        k.lower()
        for k, v in session_headers.items()
        if not _is_requests_builtin_header(k.lower(), v)
    }
    if extra_headers:
        existing_lower.update(k.lower() for k in extra_headers)
    has_custom_ua = "user-agent" in existing_lower
    return {
        key: value
        for key, value in default_headers.HEADERS.items()
        if key.lower() not in existing_lower
        and not (has_custom_ua and key.lower().startswith("sec-ch-ua"))
    }


def quote_path_segment(value: str, *, name: str = "segment") -> str:
    """Validate and percent-encode a single URL path segment."""
    if not value or not value.strip():
        raise ValueError(f"{name} must not be empty.")
    return quote(value, safe="")


def redact_secret(text: str, secret: str) -> str:
    """Scrub raw and URL-encoded forms of *secret* from diagnostic text."""
    if not secret:
        return text
    redacted = text.replace(secret, "[REDACTED]")
    quoted = quote(secret, safe="")
    if quoted != secret:
        redacted = redacted.replace(quoted, "[REDACTED]")
    return redacted
