from datetime import datetime, timezone

import pytest

from degiro_connector.quotecast.models.chart import Series
from degiro_connector.quotecast.tools.series_formatter import SeriesFormatter

pytestmark = pytest.mark.quotecast


def test_series_formatter_price_volume_ohlc_and_empty():
    price_series = Series(
        id="price:issueid:1",
        type="time",
        expires="2026-01-16T00:00:00Z",
        times="2026-01-15T10:00:00Z/PT1H",
        data=[[0, 10.0], [1, 11.5]],
    )
    df_price = SeriesFormatter.format(price_series)
    assert df_price.columns == ["timestamp", "price"]
    assert df_price["timestamp"].to_list() == [
        datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc),
        datetime(2026, 1, 15, 11, 0, tzinfo=timezone.utc),
    ]
    assert df_price["price"].to_list() == [10.0, 11.5]

    vol_series = Series(
        id="volume:issueid:1",
        type="time",
        expires="2026-01-16T00:00:00Z",
        times="2026-01-15/P1D",
        data=[[0, 100], [2, 250]],
    )
    df_vol = SeriesFormatter.format(vol_series)
    assert df_vol.columns == ["timestamp", "volume"]
    assert df_vol["timestamp"].to_list() == [
        datetime(2026, 1, 15, 0, 0),
        datetime(2026, 1, 17, 0, 0),
    ]

    ohlc_series = Series(
        id="ohlc:issueid:1",
        type="ohlc",
        expires="2026-01-16T00:00:00Z",
        times="2026-01-15/P1D",
        data=[[0, 10.0, 12.0, 9.5, 11.0]],
    )
    df_ohlc = SeriesFormatter.format(ohlc_series)
    assert df_ohlc.columns == ["timestamp", "open", "high", "low", "close"]
    assert df_ohlc.height == 1

    empty_series = Series(
        id="price:issueid:1",
        type="time",
        expires="2026-01-16T00:00:00Z",
        times="2026-01-15/P1D",
        data=[],
    )
    df_empty = SeriesFormatter.format(empty_series)
    assert df_empty.columns == ["timestamp", "price"]
    assert df_empty.height == 0


def test_series_formatter_calendar_durations_month_clamping_and_null_steps():
    # Leap year 2024: Jan 31 + 1M = Feb 29; + 13M = 2025-02-28 (non-leap)
    monthly = Series(
        id="price:issueid:1",
        type="time",
        expires="2026-01-16T00:00:00Z",
        times="2024-01-31/P1M",
        data=[[0, 1.0], [1, 2.0], [11, 3.0], [12, 4.0], [13, 5.0], [None, 6.0]],
    )
    df = SeriesFormatter.format(monthly)
    assert df["timestamp"].to_list() == [
        datetime(2024, 1, 31, 0, 0),
        datetime(2024, 2, 29, 0, 0),
        datetime(2024, 12, 31, 0, 0),
        datetime(2025, 1, 31, 0, 0),
        datetime(2025, 2, 28, 0, 0),
        None,
    ]


def test_series_formatter_object_series_and_error_paths():
    obj_series = Series(
        id="issueid:1",
        type="object",
        expires="2026-01-16T00:00:00Z",
        data={"name": "Apple", "quality": "REALTIME"},
    )
    df_obj = SeriesFormatter.format_series(obj_series)
    assert df_obj.to_dicts() == [{"name": "Apple", "quality": "REALTIME"}]

    with pytest.raises(TypeError, match="Only timeseries"):
        SeriesFormatter.format(obj_series)

    no_times = Series(
        id="price:1",
        type="time",
        expires="2026-01-16T00:00:00Z",
        times=None,
        data=[[0, 1.0]],
    )
    with pytest.raises(AttributeError, match="times"):
        SeriesFormatter.format(no_times)

    bad_data = Series(
        id="price:1",
        type="time",
        expires="2026-01-16T00:00:00Z",
        times="2026-01-01/P1D",
        data={},
    )
    with pytest.raises(TypeError, match="Expected list"):
        SeriesFormatter.format(bad_data)
