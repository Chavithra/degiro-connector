"""Transport protocol and requests-backed implementation for Quotecast."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import time
from typing import Any, Protocol

import requests

from degiro_connector.core.exceptions import DeGiroTransportError
from degiro_connector.core.http import (
    build_http_session,
    missing_default_headers,
    raise_for_status,
    redact_request_error,
    redact_secret,
    response_encoding,
)
from degiro_connector.quotecast.codec import validate_deadline, validate_timeout
from degiro_connector.quotecast.models.metric import validate_response_timing

__all__ = [
    "HttpQuotecastTransport",
    "QuotecastResponse",
    "QuotecastTransport",
]


@dataclass(frozen=True, slots=True)
class QuotecastResponse:
    content: bytes
    status_code: int
    response_datetime: datetime
    request_duration: timedelta
    encoding: str = "utf-8"

    def __post_init__(self) -> None:
        utc_dt = validate_response_timing(self.response_datetime, self.request_duration)
        object.__setattr__(self, "response_datetime", utc_dt)

    @property
    def text(self) -> str:
        try:
            return self.content.decode(self.encoding, errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")


class QuotecastTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        display_url: str | None = None,
        secret: str = "",
        params: Mapping[str, Any] | None = None,
        data: str | None = None,
        unauthorized_message: str = "Quotecast request unauthorized.",
    ) -> QuotecastResponse: ...

    def close(self) -> None: ...


_MIN_TIMEOUT_S = 0.001  # requests rejects a zero timeout


class HttpQuotecastTransport:
    def __init__(
        self,
        *,
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
        _deadline: float | None = None,
    ) -> None:
        self._request_timeout = validate_timeout(request_timeout)
        self._deadline = validate_deadline(_deadline)
        self._owns_http_session = http_session is None
        self._http_session = (
            build_http_session() if http_session is None else http_session
        )

    def _effective_timeout(self) -> float:
        """Bound each wait on the socket by the time left before the deadline.

        ``requests`` applies it to connecting and to each read, not to the whole
        call, so a server that keeps trickling bytes can outlast the deadline.
        """
        if self._deadline is None:
            return self._request_timeout
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            cause = requests.ReadTimeout("deadline expired")
            raise DeGiroTransportError(
                "Quotecast stream deadline expired.", cause
            ) from cause
        return min(self._request_timeout, max(remaining, _MIN_TIMEOUT_S))

    def request(
        self,
        method: str,
        url: str,
        *,
        display_url: str | None = None,
        secret: str = "",
        params: Mapping[str, Any] | None = None,
        data: str | None = None,
        unauthorized_message: str = "Quotecast request unauthorized.",
    ) -> QuotecastResponse:
        extra_headers = (
            None
            if self._owns_http_session
            else (missing_default_headers(self._http_session) or None)
        )
        failure: requests.RequestException | None = None
        start_ns = time.perf_counter_ns()
        try:
            response = self._http_session.request(
                method=method,
                url=url,
                params=dict(params) if params is not None else None,
                data=data,
                headers=extra_headers,
                timeout=self._effective_timeout(),
                # A followed redirect turns a POST into a GET of another page.
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            failure = redact_request_error(exc, secret)
        if failure is not None:
            # Raised outside ``except`` so the raw error is not kept as context.
            raise DeGiroTransportError(str(failure), failure) from failure
        duration_ns = time.perf_counter_ns() - start_ns

        quotecast_response = QuotecastResponse(
            content=response.content,
            status_code=response.status_code,
            response_datetime=datetime.now(timezone.utc),
            request_duration=timedelta(microseconds=duration_ns // 1000),
            encoding=response_encoding(response),
        )
        raise_for_status(
            response.status_code,
            url=redact_secret(url if display_url is None else display_url, secret),
            read_text=lambda: redact_secret(quotecast_response.text, secret),
            unauthorized_message=unauthorized_message,
        )
        return quotecast_response

    def close(self) -> None:
        if self._owns_http_session:
            self._http_session.close()
