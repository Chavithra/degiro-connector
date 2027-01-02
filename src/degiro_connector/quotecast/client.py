"""Unified QuotecastClient mirroring v4 TradingClient ergonomics."""

from __future__ import annotations

import requests

from degiro_connector.quotecast.charts import ChartService
from degiro_connector.quotecast.codec import validate_timeout, validate_user_token
from degiro_connector.quotecast.stream import QuoteStream
from degiro_connector.quotecast.transport import (
    HttpQuotecastTransport,
    QuotecastTransport,
)

__all__ = ["QuotecastClient"]


def _resolve_transport(
    *,
    http_session: requests.Session | None,
    request_timeout: float,
    transport: QuotecastTransport | None,
    deadline: float | None = None,
) -> QuotecastTransport:
    if http_session is not None and transport is not None:
        raise ValueError("Pass either http_session or _transport, not both.")
    if transport is not None:
        return transport
    return HttpQuotecastTransport(
        http_session=http_session,
        request_timeout=request_timeout,
        _deadline=deadline,
    )


class QuotecastClient:
    """Entrypoint for DEGIRO Quotecast historical charts and live streaming.

    ``client.charts`` uses the client's transport; each ``open_stream()`` call
    creates a stream with its own sticky HTTP session (unless one is supplied)
    so long-polling never blocks concurrent chart requests. Callers own closing
    each returned ``QuoteStream`` (e.g. ``with client.open_stream() as stream:``).

    Streams are independent, but neither the client nor a stream is thread-safe:
    use one per thread.
    """

    def __init__(
        self,
        user_token: int,
        *,
        http_session: requests.Session | None = None,
        request_timeout: float = 30.0,
        _transport: QuotecastTransport | None = None,
    ) -> None:
        self._user_token = validate_user_token(user_token)
        self._request_timeout = validate_timeout(request_timeout)
        self.transport: QuotecastTransport = _resolve_transport(
            http_session=http_session,
            request_timeout=self._request_timeout,
            transport=_transport,
        )
        self.charts = ChartService(self.transport, self._user_token)

    @property
    def user_token(self) -> int:
        return self._user_token

    def open_stream(
        self,
        *,
        http_session: requests.Session | None = None,
        request_timeout: float | None = None,
        _transport: QuotecastTransport | None = None,
        _deadline: float | None = None,
    ) -> QuoteStream:
        """Open an independent ``QuoteStream`` with its own HTTP session lifecycle."""
        timeout = (
            self._request_timeout
            if request_timeout is None
            else validate_timeout(request_timeout)
        )
        stream_transport = _resolve_transport(
            http_session=http_session,
            request_timeout=timeout,
            transport=_transport,
            deadline=_deadline,
        )
        return QuoteStream(
            transport=stream_transport,
            user_token=self._user_token,
            _deadline=_deadline,
        )

    def close(self) -> None:
        """Close the client's owned chart HTTP pool."""
        self.transport.close()

    def __enter__(self) -> QuotecastClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
