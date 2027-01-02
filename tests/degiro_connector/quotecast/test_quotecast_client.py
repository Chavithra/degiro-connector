from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from degiro_connector.quotecast import (
    ChartRequest,
    Interval,
    QuotecastClient,
    SeriesSpec,
)

pytestmark = pytest.mark.quotecast


def test_quotecast_client_lifecycle_and_open_stream(
    monkeypatch: pytest.MonkeyPatch,
    make_transport: Callable[..., Any],
) -> None:
    transport = make_transport(
        body=(
            "vwd.hchart.seriesRequestManager.sync_response("
            '{"start":"s","end":"e","resolution":"PT1H","series":[]});'
        )
    )
    with QuotecastClient(user_token=123, _transport=transport) as client:
        assert client.user_token == 123
        same_transport = client.transport is transport
        assert same_transport
        chart = client.charts.get(
            ChartRequest(
                series=[SeriesSpec.price("1")],
                period=Interval.P1D,
                resolution=Interval.PT1H,
            )
        )
        assert chart.series == ()

        stream_transport = make_transport(body='{"sessionId":"sid-stream"}')
        with client.open_stream(_transport=stream_transport) as stream:
            assert stream.connect() == "sid-stream"
        assert stream_transport.closed is True
        # Closing stream must not close client's transport
        assert transport.closed is False

    assert transport.closed is True

    # Default HttpQuotecastTransport construction path
    built_transports: list[Any] = []

    def _fake_http_transport(**kwargs: Any) -> Any:
        t = make_transport()
        t.calls.append(kwargs)
        built_transports.append(t)
        return t

    monkeypatch.setattr(
        "degiro_connector.quotecast.client.HttpQuotecastTransport",
        _fake_http_transport,
    )
    with QuotecastClient(user_token=5, request_timeout=10.0) as client2:
        with client2.open_stream(request_timeout=20.0):
            pass
    assert built_transports[0].calls[0]["request_timeout"] == 10.0
    assert built_transports[1].calls[0]["request_timeout"] == 20.0
    assert built_transports[0].closed is True
    assert built_transports[1].closed is True

    with pytest.raises(ValueError):
        QuotecastClient(user_token=0)
    with pytest.raises(ValueError):
        QuotecastClient(user_token=1, request_timeout=0)
    with pytest.raises(ValueError):
        QuotecastClient(
            user_token=1,
            http_session=object(),  # type: ignore[arg-type]
            _transport=transport,
        )
    with QuotecastClient(user_token=1, _transport=transport) as client3:
        with pytest.raises(ValueError):
            client3.open_stream(
                http_session=object(),  # type: ignore[arg-type]
                _transport=transport,
            )
