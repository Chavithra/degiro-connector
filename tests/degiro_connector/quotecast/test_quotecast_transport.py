from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import traceback
from typing import Any

import pytest
import requests

from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.quotecast.transport import (
    HttpQuotecastTransport,
    QuotecastResponse,
)

pytestmark = pytest.mark.quotecast


class _DummyResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        content: bytes = b'{"ok":true}',
        encoding: str | None = "utf-8",
    ) -> None:
        self.status_code = status_code
        self.content = content
        self.encoding = encoding
        self.headers: dict[str, str] = {}

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 400


class _DummySession:
    def __init__(
        self,
        *,
        response: _DummyResponse | None = None,
        error: Exception | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._response = response or _DummyResponse()
        self._error = error
        self.headers: dict[str, str] = headers or {
            "User-Agent": "python-requests/2.33.0",
            "Accept": "*/*",
        }
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    def request(self, **kwargs: Any) -> _DummyResponse:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response

    def close(self) -> None:
        self.closed = True


def test_quotecast_response_text() -> None:
    resp = QuotecastResponse(
        content=b"caf\xc3\xa9",
        status_code=200,
        response_datetime=datetime(
            2026, 1, 1, 2, 0, tzinfo=timezone(timedelta(hours=2))
        ),
        request_duration=timedelta(milliseconds=2),
        encoding="utf-8",
    )
    assert resp.text == "café"
    assert resp.response_datetime.tzinfo is timezone.utc
    assert resp.response_datetime.hour == 0

    with pytest.raises(ValueError):
        QuotecastResponse(
            content=b"",
            status_code=200,
            response_datetime=datetime(2026, 1, 1),
            request_duration=timedelta(0),
        )
    with pytest.raises(ValueError):
        QuotecastResponse(
            content=b"",
            status_code=200,
            response_datetime=datetime(2026, 1, 1, tzinfo=timezone.utc),
            request_duration=timedelta(microseconds=-1),
        )


def test_http_transport_success_and_header_completion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticks = iter([1_000_000, 3_500_750])
    monkeypatch.setattr(
        "degiro_connector.quotecast.transport.time.perf_counter_ns",
        lambda: next(ticks),
    )
    session = _DummySession(
        response=_DummyResponse(
            status_code=200,
            content=b"hello",
            encoding=None,
        )
    )
    transport = HttpQuotecastTransport(
        http_session=session,  # type: ignore[arg-type]
        request_timeout=12.5,
    )
    resp = transport.request(
        "GET",
        "https://example.com/data",
        params={"a": "1"},
        data='{"x":1}',
    )
    assert resp.status_code == 200
    assert resp.content == b"hello"
    assert resp.text == "hello"
    assert resp.encoding == "utf-8"
    assert resp.response_datetime.tzinfo is timezone.utc
    assert resp.request_duration == timedelta(microseconds=2500)

    call = session.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "https://example.com/data"
    assert call["params"] == {"a": "1"}
    assert call["data"] == '{"x":1}'
    assert call["timeout"] == 12.5
    assert call["headers"] is not None
    assert "User-Agent" in call["headers"]
    # Caller's session headers must not be mutated
    assert session.headers["User-Agent"] == "python-requests/2.33.0"

    # Borrowed session must not be closed by transport.close()
    transport.close()
    assert session.closed is False


def test_http_transport_owned_session_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owned = _DummySession()
    monkeypatch.setattr(
        "degiro_connector.quotecast.transport.build_http_session",
        lambda: owned,
    )
    transport = HttpQuotecastTransport(request_timeout=5.0)
    resp = transport.request("POST", "https://example.com/x")
    assert resp.status_code == 200
    assert owned.calls[0]["headers"] is None
    assert owned.calls[0]["params"] is None
    transport.close()
    assert owned.closed is True

    with pytest.raises(ValueError):
        HttpQuotecastTransport(request_timeout=0)
    with pytest.raises(ValueError):
        HttpQuotecastTransport(request_timeout=True)  # type: ignore[arg-type]


def test_http_transport_error_mapping_and_secret_redaction() -> None:
    secret = "s3cr3t/tok=1"
    encoded_secret = "s3cr3t%2Ftok%3D1"

    # Transport error
    err_session = _DummySession(
        error=requests.ConnectionError(f"boom {secret} and {encoded_secret}")
    )
    t_err = HttpQuotecastTransport(http_session=err_session)  # type: ignore[arg-type]
    with pytest.raises(DeGiroTransportError) as exc_info:
        t_err.request("GET", "https://example.com/s", secret=secret)
    assert secret not in str(exc_info.value)
    assert encoded_secret not in str(exc_info.value)
    assert secret not in "".join(traceback.format_exception(exc_info.value))
    assert isinstance(exc_info.value.cause, requests.ConnectionError)
    assert "[REDACTED]" in str(exc_info.value)

    # 401 SessionExpiredError
    unauth_session = _DummySession(
        response=_DummyResponse(
            status_code=401,
            content=f"expired {secret}".encode(),
        )
    )
    t_401 = HttpQuotecastTransport(
        http_session=unauth_session  # type: ignore[arg-type]
    )
    with pytest.raises(SessionExpiredError) as exc_401:
        t_401.request(
            "GET",
            f"https://example.com/{secret}",
            display_url="https://example.com/[REDACTED]",
            secret=secret,
            unauthorized_message="Custom unauth.",
        )
    assert str(exc_401.value) == "Custom unauth."
    assert exc_401.value.status_code == 401
    assert secret not in exc_401.value.response_text
    assert "[REDACTED]" in exc_401.value.response_text

    # Non-2xx DeGiroHTTPError (uses display_url when provided)
    http_session = _DummySession(
        response=_DummyResponse(
            status_code=503,
            content=f"bad {secret}".encode(),
        )
    )
    t_503 = HttpQuotecastTransport(http_session=http_session)  # type: ignore[arg-type]
    with pytest.raises(DeGiroHTTPError) as exc_503:
        t_503.request(
            "GET",
            f"https://example.com/{secret}",
            display_url="https://example.com/[REDACTED]",
            secret=secret,
        )
    assert exc_503.value.status_code == 503
    assert exc_503.value.url == "https://example.com/[REDACTED]"
    assert secret not in exc_503.value.response_text
    assert "[REDACTED]" in exc_503.value.response_text


def test_expired_deadline_raises_without_sending_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("time.monotonic", lambda: 100.0)
    session = _DummySession(response=_DummyResponse(status_code=200, content=b"ok"))
    transport = HttpQuotecastTransport(
        http_session=session,  # type: ignore[arg-type]
        _deadline=99.0,
    )
    with pytest.raises(DeGiroTransportError) as exc_info:
        transport.request("GET", "https://example.com/poll")
    assert isinstance(exc_info.value.cause, requests.ReadTimeout)
    assert session.calls == []


def test_http_error_redacts_url_when_display_url_omitted() -> None:
    secret = "tok-raw-secret"
    session = _DummySession(response=_DummyResponse(status_code=500, content=b"err"))
    transport = HttpQuotecastTransport(
        http_session=session,  # type: ignore[arg-type]
    )
    with pytest.raises(DeGiroHTTPError) as exc_info:
        transport.request("GET", f"https://example.com/{secret}", secret=secret)
    assert secret not in exc_info.value.url
    assert "[REDACTED]" in exc_info.value.url


def test_http_error_redacts_explicit_display_url_and_bogus_charset_fallback() -> None:
    secret = "987654321"
    session = _DummySession(response=_DummyResponse(status_code=500, content=b"err"))
    transport = HttpQuotecastTransport(
        http_session=session,  # type: ignore[arg-type]
    )
    with pytest.raises(DeGiroHTTPError) as exc_info:
        transport.request(
            "GET",
            f"https://example.com/{secret}",
            display_url=f"https://example.com/{secret}",
            secret=secret,
        )
    assert secret not in exc_info.value.url
    assert "[REDACTED]" in exc_info.value.url

    resp = QuotecastResponse(
        content=b"caf\xc3\xa9",
        status_code=200,
        response_datetime=datetime(2026, 1, 1, tzinfo=timezone.utc),
        request_duration=timedelta(0),
        encoding="bogus-charset",
    )
    assert resp.text == "café"


@pytest.mark.parametrize(
    "bad_deadline", [math.nan, math.inf, -math.inf, True, False, 10**400]
)
def test_transport_rejects_invalid_deadline(bad_deadline: object) -> None:
    session = _DummySession(response=_DummyResponse(status_code=200, content=b"ok"))
    with pytest.raises(ValueError):
        HttpQuotecastTransport(
            http_session=session,  # type: ignore[arg-type]
            _deadline=bad_deadline,  # type: ignore[arg-type]
        )


def test_effective_timeout_clamps_positive_deadline_and_forwards_from_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from degiro_connector.quotecast import QuotecastClient

    session = _DummySession(response=_DummyResponse(status_code=200, content=b"ok"))
    monkeypatch.setattr("time.monotonic", lambda: 100.0)

    t_mid = HttpQuotecastTransport(
        http_session=session,  # type: ignore[arg-type]
        request_timeout=30.0,
        _deadline=105.0,
    )
    t_mid.request("GET", "https://example.com/poll")
    assert session.calls[-1]["timeout"] == 5.0

    t_tiny = HttpQuotecastTransport(
        http_session=session,  # type: ignore[arg-type]
        request_timeout=30.0,
        _deadline=100.0001,
    )
    t_tiny.request("GET", "https://example.com/poll")
    assert session.calls[-1]["timeout"] == 0.001

    with QuotecastClient(
        user_token=1,
        http_session=session,  # type: ignore[arg-type]
    ) as client:
        with client.open_stream(
            http_session=session,  # type: ignore[arg-type]
            _deadline=107.0,
        ) as stream:
            with pytest.raises(DeGiroValidationError):  # "ok" is not a session
                stream.connect()
    assert session.calls[-1]["timeout"] == 7.0
