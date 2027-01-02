import pytest

from degiro_connector.quotecast import (
    ChartRequest,
    Interval,
    MetricType,
    ObjectSeries,
    OhlcSeries,
    PriceSeries,
    QuoteSnapshot,
    QuotecastClient,
    SeriesSpec,
    VolumeSeries,
)


@pytest.mark.network
@pytest.mark.quotecast
def test_chart(stock_request: ChartRequest, user_token: int) -> None:
    with QuotecastClient(user_token=user_token) as client:
        chart = client.charts.get(stock_request)

    required_keys = {
        "issueId",
        "companyId",
        "name",
        "identifier",
        "isin",
        "alfa",
        "market",
        "currency",
        "type",
        "quality",
        "lastPrice",
        "lastTime",
        "absDiff",
        "relDiff",
        "highPrice",
        "highTime",
        "lowPrice",
        "lowTime",
        "openPrice",
        "openTime",
        "closePrice",
        "closeTime",
        "cumulativeVolume",
        "previousClosePrice",
        "previousCloseTime",
        "tradingStartTime",
        "tradingEndTime",
        "tradingAddedTime",
        "lowPriceP1Y",
        "highPriceP1Y",
        "windowStart",
        "windowEnd",
        "windowFirst",
        "windowLast",
        "windowHighTime",
        "windowHighPrice",
        "windowLowTime",
        "windowLowPrice",
        "windowOpenTime",
        "windowOpenPrice",
        "windowPreviousCloseTime",
        "windowPreviousClosePrice",
        "windowTrend",
    }

    series = chart.series[0]
    assert isinstance(series, ObjectSeries)
    missing_keys = required_keys - set(series.data)
    assert not missing_keys
    assert chart.resolution == stock_request.resolution.value
    assert series.data["quality"] in {"REALTIME", "DELAYED", "EOD"}
    assert series.data["issueId"] == 360148977


@pytest.mark.quotecast
@pytest.mark.network
def test_timeseries_chart(user_token: int) -> None:
    chart_request = ChartRequest(
        series=[
            SeriesSpec.price("360148977"),
            SeriesSpec.ohlc("360148977"),
            SeriesSpec.volume("360148977"),
        ],
        period=Interval.P1D,
        resolution=Interval.PT1H,
        culture="fr-FR",
        tz="Europe/Paris",
    )

    with QuotecastClient(user_token=user_token) as client:
        chart = client.charts.get(chart_request)

    price_series, ohlc_series, volume_series = chart.series
    assert isinstance(price_series, PriceSeries)
    assert isinstance(ohlc_series, OhlcSeries)
    assert isinstance(volume_series, VolumeSeries)
    assert all(
        p.timestamp is not None for p in price_series.points if p.price is not None
    )
    assert all(b.timestamp is not None for b in ohlc_series.bars)
    assert all(
        p.timestamp is not None for p in volume_series.points if p.volume is not None
    )


@pytest.mark.quotecast
@pytest.mark.network
def test_quotecast(user_token: int) -> None:
    snapshot = QuoteSnapshot()
    with QuotecastClient(user_token=user_token) as client:
        with client.open_stream() as stream:
            stream.subscribe(
                {
                    "360015751": [
                        MetricType.LastDate,
                        MetricType.LastTime,
                        MetricType.LastPrice,
                        MetricType.LastVolume,
                    ],
                    "AAPL.BATS,E": [
                        MetricType.LastDate,
                        MetricType.LastTime,
                        MetricType.LastPrice,
                        MetricType.LastVolume,
                    ],
                }
            )
            batch = stream.poll()
            snapshot = snapshot.apply(batch)

    rows = snapshot.to_rows()
    assert rows
    assert "vwd_id" in rows[0]
