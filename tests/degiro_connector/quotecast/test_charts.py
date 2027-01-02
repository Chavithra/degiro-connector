from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import json
from typing import Any

import pytest

from degiro_connector.core.exceptions import DeGiroValidationError
from degiro_connector.quotecast import urls
from degiro_connector.quotecast.charts import ChartService
from degiro_connector.quotecast.models.chart import (
    ChartRequest,
    Interval,
    ObjectSeries,
    OhlcBar,
    OhlcSeries,
    PricePoint,
    PriceSeries,
    RawSeriesSpec,
    RawTimeSeries,
    SeriesSpec,
    VolumePoint,
    VolumeSeries,
)

pytestmark = pytest.mark.quotecast

_DEFAULT_CB = "vwd.hchart.seriesRequestManager.sync_response"


def _jsonp(payload: dict[str, Any], callback: str) -> str:
    return f"{callback}({json.dumps(payload)});"


def _price_request() -> ChartRequest:
    return ChartRequest(
        series=[SeriesSpec.price("1")],
        period=Interval.P1D,
        resolution=Interval.PT1H,
    )


def test_chart_service_parses_all_series_variants(
    make_transport: Callable[..., Any],
) -> None:
    callback = "custom_cb"
    payload = {
        "start": "2026-01-01T00:00:00Z",
        "end": "2026-01-02T00:00:00Z",
        "resolution": "PT1H",
        "series": [
            {
                "id": "issueid:360148977",
                "type": "object",
                "expires": "2026-01-02T01:00:00Z",
                "data": {"issueId": 360148977, "name": "Test"},
            },
            {
                "id": "price:issueid:360148977",
                "type": "time",
                "expires": "2026-01-02T01:00:00Z",
                "times": "2026-01-01T00:00:00Z/PT1H",
                "data": [[0, 100.5], [1, 101], [9.733, 102.5], [None, None]],
            },
            {
                "id": "volume:issueid:360148977",
                "type": "time",
                "expires": "2026-01-02T01:00:00Z",
                "times": "2026-01-01T00:00:00Z/PT1H",
                "data": [[0, 500], [2, None]],
            },
            {
                "id": "ohlc:issueid:360148977",
                "type": "ohlc",
                "expires": "2026-01-02T01:00:00Z",
                "times": "2026-01-31T00:00:00Z/P1M",
                "data": [[0, 10, 12, 9, 11], [1, 11, 13, 10.5, None]],
            },
            {
                "id": "ohlc:alt",
                "type": "time",
                "expires": "2026-01-02T01:00:00Z",
                "times": "2026-01-01T00:00:00Z/PT1H",
                "data": [[0, 1, 2, 0.5, 1.5]],
            },
            {
                "id": "custom:issueid:360148977",
                "type": "time",
                "expires": "2026-01-02T01:00:00Z",
                "times": "2026-01-01T00:00:00Z/PT1H",
                "data": [[0, "foo", 42]],
            },
        ],
    }
    transport = make_transport(body=_jsonp(payload, callback))
    service = ChartService(transport, user_token=12345)
    req = ChartRequest(
        series=[
            SeriesSpec.info("360148977"),
            SeriesSpec.price("360148977"),
            SeriesSpec.volume("360148977"),
            SeriesSpec.ohlc("360148977"),
            RawSeriesSpec("custom:issueid:360148977"),
        ],
        period=Interval.P1D,
        resolution=Interval.PT1H,
        culture="fr-FR",
        tz="Europe/Paris",
        extra_params={"callback": callback, "userToken": "99999"},
    )
    chart = service.get(req)

    call = transport.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == urls.CHART
    assert call["display_url"] == urls.CHART
    assert call["secret"] == "99999"
    assert call["params"]["callback"] == callback
    assert call["params"]["format"] == "json"
    assert call["params"]["requestid"] == "1"
    assert call["params"]["culture"] == "fr-FR"
    assert call["params"]["tz"] == "Europe/Paris"
    assert call["params"]["period"] == "P1D"
    assert call["params"]["resolution"] == "PT1H"
    assert call["params"]["series"] == [
        "issueid:360148977",
        "price:issueid:360148977",
        "volume:issueid:360148977",
        "ohlc:issueid:360148977",
        "custom:issueid:360148977",
    ]

    assert chart.start == "2026-01-01T00:00:00Z"
    assert chart.end == "2026-01-02T00:00:00Z"
    assert chart.resolution == "PT1H"
    s0, s1, s2, s3, s3_alt, s4 = chart.series
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc)

    assert isinstance(s0, ObjectSeries)
    assert dict(s0.data) == {"issueId": 360148977, "name": "Test"}

    assert isinstance(s1, PriceSeries)
    assert s1.points == (
        PricePoint(t0, 100.5),
        PricePoint(t1, 101.0),
        PricePoint(t0 + timedelta(hours=1) * 9.733, 102.5),
        PricePoint(None, None),
    )

    assert isinstance(s2, VolumeSeries)
    assert s2.points == (
        VolumePoint(t0, 500.0),
        VolumePoint(t2, None),
    )

    assert isinstance(s3, OhlcSeries)
    assert s3.bars == (
        OhlcBar(
            datetime(2026, 1, 31, 0, 0, tzinfo=timezone.utc),
            10.0,
            12.0,
            9.0,
            11.0,
        ),
        OhlcBar(
            datetime(2026, 2, 28, 0, 0, tzinfo=timezone.utc),
            11.0,
            13.0,
            10.5,
            None,
        ),
    )

    assert isinstance(s3_alt, OhlcSeries)
    assert s3_alt.bars == (OhlcBar(t0, 1.0, 2.0, 0.5, 1.5),)

    assert isinstance(s4, RawTimeSeries)
    assert s4.rows == ((t0, "foo", 42),)


def test_chart_service_rejects_invalid_user_token(
    make_transport: Callable[..., Any],
) -> None:
    with pytest.raises(ValueError):
        ChartService(make_transport(), user_token=0)


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"start": 1, "end": "e", "resolution": "PT1H", "series": []},
        {"start": "s", "end": "e", "resolution": "PT1H", "series": "bad"},
        {"start": "s", "end": "e", "resolution": "PT1H", "series": [123]},
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "issueid:1",
                    "type": "object",
                    "expires": "2026-01-01T00:00:00Z",
                    "data": [1, 2],
                }
            ],
        },
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "price:issueid:1",
                    "type": "time",
                    "expires": "2026-01-01T00:00:00Z",
                    "times": None,
                    "data": [],
                }
            ],
        },
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "price:issueid:1",
                    "type": "time",
                    "expires": "2026-01-01T00:00:00Z",
                    "times": "2026-01-01T00:00:00Z/PT1H",
                    "data": {},
                }
            ],
        },
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "price:issueid:1",
                    "type": "time",
                    "expires": "2026-01-01T00:00:00Z",
                    "times": "2026-01-01T00:00:00Z/PT1H",
                    "data": [[0, 1, 2]],
                }
            ],
        },
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "price:issueid:1",
                    "type": "time",
                    "expires": "2026-01-01T00:00:00Z",
                    "times": "2026-01-01T00:00:00Z/PT1H",
                    "data": [[0, True]],
                }
            ],
        },
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "price:issueid:1",
                    "type": "time",
                    "expires": "2026-01-01T00:00:00Z",
                    "times": "2026-01-01T00:00:00Z/PT1H",
                    "data": [[True, 1.0]],
                }
            ],
        },
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "ohlc:issueid:1",
                    "type": "ohlc",
                    "expires": "2026-01-01T00:00:00Z",
                    "times": "2026-01-01T00:00:00Z/PT1H",
                    "data": [[0, 1, 2]],
                }
            ],
        },
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "custom:issueid:1",
                    "type": "time",
                    "expires": "2026-01-01T00:00:00Z",
                    "times": "2026-01-01T00:00:00Z/PT1H",
                    "data": [[]],
                }
            ],
        },
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "price:issueid:1",
                    "type": "time",
                    "expires": "2026-01-01T00:00:00Z",
                    "times": "2026-01-01T00:00:00Z/PT1H",
                    "data": ["not-a-row"],
                }
            ],
        },
        {
            "start": "s",
            "end": "e",
            "resolution": "PT1H",
            "series": [
                {
                    "id": "x:1",
                    "type": "mystery",
                    "expires": "2026-01-01T00:00:00Z",
                    "data": [],
                }
            ],
        },
    ],
)
def test_chart_service_rejects_malformed_payload(
    make_transport: Callable[..., Any],
    bad_payload: dict[str, Any],
) -> None:
    service = ChartService(
        make_transport(body=_jsonp(bad_payload, _DEFAULT_CB)),
        user_token=1,
    )
    with pytest.raises(DeGiroValidationError):
        service.get(_price_request())


def test_unit10_chart_overflow_custom_prefix_and_redaction(
    make_transport: Callable[..., Any],
) -> None:
    from degiro_connector.quotecast.models.chart import RawTimeSeries

    # Overflow step wraps as DeGiroValidationError and redacts user_token
    overflow_payload = {
        "start": "2026-01-01T00:00:00Z",
        "end": "2026-01-02T00:00:00Z",
        "resolution": "PT1H",
        "series": [
            {
                "id": "price:issueid:1",
                "type": "time",
                "expires": "2026-01-02T00:00:00Z",
                "times": "2026-01-01T00:00:00Z/PT1H",
                "data": [[1e20, 100.0]],
            }
        ],
    }
    raw_body = _jsonp(overflow_payload, _DEFAULT_CB) + " 987654321"
    with pytest.raises(DeGiroValidationError) as exc_info:
        ChartService(make_transport(body=raw_body), user_token=987654321).get(
            _price_request()
        )
    assert "987654321" not in str(exc_info.value.raw_data)

    # Custom prefix 'priceAdjusted:issueid:1' routes to RawTimeSeries, not PriceSeries
    custom_payload = {
        "start": "2026-01-01T00:00:00Z",
        "end": "2026-01-02T00:00:00Z",
        "resolution": "PT1H",
        "series": [
            {
                "id": "priceAdjusted:issueid:1",
                "type": "time",
                "expires": "2026-01-02T00:00:00Z",
                "times": "2026-01-01T00:00:00Z/PT1H",
                "data": [[0, 100.0, 200.0]],
            }
        ],
    }
    chart = ChartService(
        make_transport(body=_jsonp(custom_payload, _DEFAULT_CB)),
        user_token=1,
    ).get(_price_request())
    assert isinstance(chart.series[0], RawTimeSeries)


def test_chart_service_redacts_secret_from_cause_raw_data_and_traceback(
    make_transport: Callable[..., Any],
) -> None:
    import traceback

    secret = "987654321"
    # 1. strip_jsonp() failure echoing user_token
    with pytest.raises(DeGiroValidationError) as jsonp_exc:
        ChartService(
            make_transport(body=f"broken_{secret}"),
            user_token=int(secret),
        ).get(_price_request())
    tb_jsonp = "".join(traceback.format_exception(jsonp_exc.value))
    assert secret not in str(jsonp_exc.value.raw_data)
    assert secret not in str(jsonp_exc.value)
    assert secret not in str(jsonp_exc.value.cause)
    assert secret not in tb_jsonp
    assert jsonp_exc.value.__cause__ is None
    assert jsonp_exc.value.__context__ is None

    # 2. _parse_chart() ValueError embedding user_token
    bad_payload = {
        "start": "2026-01-01T00:00:00Z",
        "end": "2026-01-02T00:00:00Z",
        "resolution": "PT1H",
        "series": [
            {
                "id": "price:issueid:1",
                "type": f"bad_{secret}",
                "expires": "2026-01-02T00:00:00Z",
            }
        ],
    }
    with pytest.raises(DeGiroValidationError) as parse_exc:
        ChartService(
            make_transport(body=_jsonp(bad_payload, _DEFAULT_CB)),
            user_token=int(secret),
        ).get(_price_request())
    tb_parse = "".join(traceback.format_exception(parse_exc.value))
    assert secret not in str(parse_exc.value.raw_data)
    assert secret not in str(parse_exc.value)
    assert secret not in str(parse_exc.value.cause)
    assert secret not in tb_parse
    assert parse_exc.value.__cause__ is None
    assert parse_exc.value.__context__ is None


def test_chart_service_routes_bare_timeseries_ids(
    make_transport: Callable[..., Any],
) -> None:
    payload = {
        "start": "2026-01-01T00:00:00Z",
        "end": "2026-01-02T00:00:00Z",
        "resolution": "PT1H",
        "series": [
            {
                "id": "price",
                "type": "time",
                "expires": "2026-01-02T00:00:00Z",
                "times": "2026-01-01T00:00:00Z/PT1H",
                "data": [[0, 10.0]],
            },
            {
                "id": "volume",
                "type": "time",
                "expires": "2026-01-02T00:00:00Z",
                "times": "2026-01-01T00:00:00Z/PT1H",
                "data": [[0, 50.0]],
            },
            {
                "id": "ohlc",
                "type": "time",
                "expires": "2026-01-02T00:00:00Z",
                "times": "2026-01-01T00:00:00Z/PT1H",
                "data": [[0, 1.0, 2.0, 0.5, 1.5]],
            },
        ],
    }
    chart = ChartService(
        make_transport(body=_jsonp(payload, _DEFAULT_CB)),
        user_token=1,
    ).get(_price_request())
    assert isinstance(chart.series[0], PriceSeries)
    assert isinstance(chart.series[1], VolumeSeries)
    assert isinstance(chart.series[2], OhlcSeries)
