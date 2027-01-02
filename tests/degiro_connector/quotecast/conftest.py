from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from degiro_connector.quotecast import (
    ChartRequest,
    Interval,
    QuotecastResponse,
    SeriesSpec,
)

_DEFAULT_DT = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _build_response(
    body: str,
    *,
    dt: datetime | None = None,
    duration: timedelta = timedelta(milliseconds=5),
) -> QuotecastResponse:
    return QuotecastResponse(
        content=body.encode("utf-8"),
        status_code=200,
        response_datetime=_DEFAULT_DT if dt is None else dt,
        request_duration=duration,
    )


class FakeTransport:
    """In-memory ``QuotecastTransport`` supporting static or queued responses."""

    def __init__(
        self,
        items: Sequence[QuotecastResponse | Exception] | None = None,
        *,
        body: str = "",
    ) -> None:
        self._items = None if items is None else list(items)
        self._body = body
        self.calls: list[dict[str, Any]] = []
        self.closed = False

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
        self.calls.append(
            {
                "method": method,
                "url": url,
                "display_url": display_url,
                "secret": secret,
                "params": dict(params) if params is not None else None,
                "data": data,
                "unauthorized_message": unauthorized_message,
            }
        )
        if self._items is None:
            return _build_response(self._body)
        item = self._items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


@pytest.fixture(scope="function")
def stock_request() -> ChartRequest:
    return ChartRequest(
        series=[SeriesSpec.info("360148977")],
        period=Interval.P1D,
        resolution=Interval.PT1H,
        culture="fr-FR",
        tz="Europe/Paris",
    )


@pytest.fixture(scope="function")
def make_response() -> Callable[..., QuotecastResponse]:
    return _build_response


@pytest.fixture(scope="function")
def make_transport() -> Callable[..., FakeTransport]:
    def _factory(
        items: Sequence[QuotecastResponse | Exception] | None = None,
        *,
        body: str = "",
    ) -> FakeTransport:
        return FakeTransport(items=items, body=body)

    return _factory
