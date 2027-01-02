"""Shared low-level HTTP session, header, URL-segment, and redaction helpers."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from contextlib import AbstractContextManager, nullcontext
from http.cookiejar import CookieJar
import json
import re
from urllib.parse import quote, quote_plus

from pydantic import ValidationError
import requests
from requests.utils import requote_uri

from degiro_connector.core.constants import headers as default_headers
from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroValidationError,
    SessionExpiredError,
)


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


def _custom_header_names(
    http_session: requests.Session, extra_headers: Mapping[str, str]
) -> set[str]:
    session_headers = getattr(http_session, "headers", None) or {}
    return {name.lower() for name in extra_headers} | {
        name.lower()
        for name, value in session_headers.items()
        if not _is_requests_builtin_header(name.lower(), value)
    }


def missing_default_headers(
    http_session: requests.Session,
    extra_headers: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return default DEGIRO headers not already set on the session or request."""
    custom = _custom_header_names(http_session, extra_headers or {})
    missing = {
        key: value
        for key, value in default_headers.HEADERS.items()
        if key.lower() not in custom
    }
    if "user-agent" not in custom:
        return missing
    # Chrome's client hints would contradict another User-Agent.
    return {k: v for k, v in missing.items() if not k.lower().startswith("sec-ch-ua")}


def raise_for_status(
    status_code: int,
    *,
    url: str,
    read_text: Callable[[], str],
    unauthorized_message: str = "DEGIRO session expired.",
) -> None:
    """Raise unless *status_code* is 2xx; *url* and *read_text* hold no secrets."""
    if status_code == 401:
        raise SessionExpiredError(
            unauthorized_message, status_code=status_code, response_text=read_text()
        )
    if not 200 <= status_code < 300:
        raise DeGiroHTTPError(
            status_code=status_code, url=url, response_text=read_text()
        )


def require_positive_int(value: object, *, name: str = "id") -> int:
    """Validate that *value* is a strictly positive int (and not a bool)."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def quote_path_segment(value: str, *, name: str = "segment") -> str:
    """Validate and percent-encode a single URL path segment."""
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string, got {type(value).__name__}.")
    if not value or not value.strip():
        raise ValueError(f"{name} must not be empty.")
    if value.strip() in (".", ".."):
        raise ValueError(f"{name} must not be '.' or '..'.")
    return quote(value, safe="")


def _is_text_charset(charset: str) -> bool:
    try:
        b" ".decode(charset, errors="replace")
    except (LookupError, ValueError):
        return False
    return True


def response_encoding(response: requests.Response) -> str:
    """Return the charset the server declared, else UTF-8 if the body is valid UTF-8.

    Without a declared charset, ``requests`` assumes ISO-8859-1 for ``text/*``.
    A charset Python cannot decode counts as UTF-8, as does a binary body.
    """
    guessed = response.encoding
    if not guessed or not _is_text_charset(guessed):
        return "utf-8"
    if "charset" in response.headers.get("Content-Type", "").lower():
        return guessed
    try:
        response.content.decode("utf-8")
    except UnicodeDecodeError:
        return guessed
    return "utf-8"


def decode_response_text(response: requests.Response) -> str:
    """Decode *response* using its declared charset or UTF-8 when valid."""
    return response.content.decode(response_encoding(response), errors="replace")


_PERCENT_ESCAPE_RE = re.compile(r"%([0-9A-Fa-f]{2})")
_SECRET_JSON_STR_FIELD_RE = re.compile(
    r'("[^"\\]*(?:token|secret|pass|sessionid|deviceuuid)[^"\\]*"\s*:\s*")'
    r'(?:\\.|[^"\\])*("|$)',
    re.IGNORECASE,
)


def _secret_pattern(secret: str) -> str:
    """Match *secret* raw or URL-encoded, with %xx escapes in either case."""
    forms = {
        secret,
        quote(secret, safe=""),
        quote_plus(secret),
        quote(secret, safe="/:@!$&'()*+,;="),
        requote_uri(secret),
    }
    return "|".join(
        _PERCENT_ESCAPE_RE.sub(r"%(?i:\1)", re.escape(form))
        for form in sorted(forms, key=len, reverse=True)
    )


def redact_secret(text: str, secret: str) -> str:
    """Scrub raw and URL-encoded forms of *secret* from diagnostic text."""
    if not secret:
        return text
    return re.sub(_secret_pattern(secret), "[REDACTED]", text)


def redact_secret_fields(text: str) -> str:
    """Scrub JSON string fields whose name says they hold a secret."""
    return _SECRET_JSON_STR_FIELD_RE.sub(r"\1[REDACTED]\2", text)


def redact_secrets(text: str, secrets: Collection[str]) -> str:
    """Scrub all non-empty *secrets* longest-first to prevent substring leaks."""
    unique = sorted({s for s in secrets if s}, key=len, reverse=True)
    redacted = text
    for secret in unique:
        redacted = redact_secret(redacted, secret)
    return redacted


def redact_cause(cause: Exception, scrub: Callable[[str], str]) -> Exception:
    """Rebuild *cause* scrubbed, without the input and the context it carries."""
    if isinstance(cause, json.JSONDecodeError):
        doc = scrub(cause.doc)
        return json.JSONDecodeError(scrub(cause.msg), doc, min(cause.pos, len(doc)))
    if isinstance(cause, ValidationError):
        details = cause.errors(
            include_url=False, include_context=False, include_input=False
        )
        lines = (f"{'.'.join(map(str, d['loc']))}: {d['msg']}" for d in details)
        return ValueError(scrub("; ".join(lines)))
    args = (
        arg if scrub(str(arg)) == str(arg) else scrub(str(arg)) for arg in cause.args
    )
    try:
        return type(cause)(*args)
    except TypeError:
        return ValueError(scrub(str(cause)))


def build_validation_error(
    text: str,
    cause: Exception,
    scrub: Callable[[str], str],
) -> DeGiroValidationError:
    """Describe an unreadable response body without the secrets *scrub* removes.

    Raise the result outside ``except``, else the raw error stays as its context.
    """
    raw_data = scrub(text)
    return DeGiroValidationError(
        raw_data=raw_data,
        cause=cause if raw_data == text else redact_cause(cause, scrub),
    )


def _rebuild_request_error(
    exc: requests.RequestException,
    message: str,
) -> requests.RequestException:
    try:
        return type(exc)(message)
    except TypeError:
        return requests.RequestException(message)


def redact_request_error_secrets(
    exc: requests.RequestException,
    secrets: Collection[str],
) -> requests.RequestException:
    """Return a copy of *exc* with all *secrets* scrubbed and no request attached."""
    return _rebuild_request_error(exc, redact_secrets(str(exc), secrets))


def cookie_jar_lock(jar: CookieJar) -> AbstractContextManager[object]:
    """Return the lock protecting *jar*, or a no-op context when absent."""
    lock = getattr(jar, "_cookies_lock", None)
    if lock is None:
        return nullcontext()
    return lock


def redact_request_error(
    exc: requests.RequestException,
    secret: str,
) -> requests.RequestException:
    """Return a copy of *exc* with *secret* scrubbed and no request attached."""
    return _rebuild_request_error(exc, redact_secret(str(exc), secret))
