import pytest

from degiro_connector.quotecast.models.ticker import TickerRequest
from degiro_connector.quotecast.tools.chart_fetcher import ChartFetcher
from degiro_connector.quotecast.tools.ticker_fetcher import TickerFetcher


# TESTS FEATURES
@pytest.mark.network
@pytest.mark.quotecast
def test_chart(stock_request, user_token):
    chart_fetcher = ChartFetcher(user_token=user_token)

    # FETCH DATA
    chart = chart_fetcher.get_chart(
        chart_request=stock_request,
        raw=True,
    )

    b_series_0_data_keys = [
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
    ]

    # The API may add new fields: only check that none is missing
    missing_keys = set(b_series_0_data_keys) - set(chart["series"][0]["data"])

    assert not missing_keys
    assert chart["requestid"] == "1"
    assert chart["resolution"] == stock_request.resolution.value
    assert chart["series"][0]["data"]["quality"] in {"REALTIME", "DELAYED", "EOD"}
    assert chart["series"][0]["data"]["issueId"] == 360148977


@pytest.mark.quotecast
@pytest.mark.network
def test_format_chart(stock_request, user_token):
    pytest.importorskip("polars")
    from degiro_connector.quotecast.tools.series_formatter import SeriesFormatter

    chart_request = stock_request.model_copy(
        update={"series": ["price:issueid:360148977"]},
    )

    with ChartFetcher(user_token=user_token) as fetcher:
        chart = fetcher.get_chart(
            chart_request=chart_request,
            raw=False,
        )

    series = chart.series[0]
    df = SeriesFormatter.format(series=series)

    assert df.columns == ["timestamp", "price"]
    assert df["price"].to_list() == [row[1] for row in series.data]


@pytest.mark.quotecast
@pytest.mark.network
def test_quotecast(session, user_token):
    pl = pytest.importorskip("polars")
    from degiro_connector.quotecast.models.metric import MetricType
    from degiro_connector.quotecast.tools.ticker_to_df import TickerToDF

    ticker_to_df = TickerToDF()
    ticker_request = TickerRequest(
        request_type="subscription",
        request_map={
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
        },
    )

    session_id = TickerFetcher.get_session_id(
        user_token=user_token,
        session=session,
    )
    TickerFetcher.subscribe(
        ticker_request=ticker_request,
        session_id=session_id,
        session=session,
    )
    ticker = TickerFetcher.fetch_ticker(session_id=session_id, session=session)
    df = ticker_to_df.parse(ticker=ticker)

    assert isinstance(df, pl.DataFrame)
    assert "product_id" in df.columns
