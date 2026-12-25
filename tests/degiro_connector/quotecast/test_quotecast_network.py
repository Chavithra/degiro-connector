import logging
import random
import time

import polars as pl
import pytest
import urllib3

from degiro_connector.core.models.model_connection import ModelConnection
from degiro_connector.quotecast.tools.chart_fetcher import ChartFetcher, SeriesFormatter
from degiro_connector.quotecast.models.ticker import TickerRequest
from degiro_connector.quotecast.tools.ticker_fetcher import TickerFetcher
from degiro_connector.quotecast.tools.ticker_to_df import TickerToDF


# SETUP LOGGING
logging.basicConfig(level=logging.FATAL)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# TESTS FEATURES
@pytest.mark.network
@pytest.mark.quotecast
def test_chart(stock_request, user_token):
    time.sleep(random.uniform(0, 2))

    chart_fetcher = ChartFetcher(
        user_token=user_token,
        connection_storage=ModelConnection(timeout=600)
    )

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
    assert chart["series"][0]["data"]["quality"] == "REALTIME"
    assert chart["series"][0]["data"]["issueId"] == 360148977


@pytest.mark.quotecast
@pytest.mark.network
def test_format_chart(stock_request, user_token):
    time.sleep(random.uniform(0, 2))

    chart_request = stock_request.model_copy(
        update={"series": ["price:issueid:360148977"]},
    )

    # FETCH DATA
    chart = ChartFetcher(user_token=user_token).get_chart(
        chart_request=chart_request,
        raw=False,
    )

    assert chart is not None

    series = chart.series[0]
    df = SeriesFormatter.format(series=series)

    assert df.columns == ["timestamp", "price"]
    assert df["price"].to_list() == [row[1] for row in series.data]


@pytest.mark.quotecast
@pytest.mark.network
def test_quotecast(session, user_token):
    time.sleep(random.uniform(0, 2))

    ticker_to_df = TickerToDF()
    ticker_request = TickerRequest(
        request_type="subscription",
        request_map={
            "360015751": [
                "LastDate",
                "LastTime",
                "LastPrice",
                "LastVolume",
            ],
            "AAPL.BATS,E": [
                'LastDate',
                'LastTime',
                'LastPrice',
                'LastVolume',
            ],
        },
    )

    # A `session_id` only exists on the server which created it: all the calls
    # must share the same connection, otherwise they may reach another server.
    session_id = TickerFetcher.get_session_id(
        user_token=user_token,
        session=session,
    )

    if session_id is None:
        raise TypeError("`session_id` is None")

    subscribed = TickerFetcher.subscribe(
        ticker_request=ticker_request,
        session_id=session_id,
        session=session,
    )

    assert subscribed is True

    ticker = TickerFetcher.fetch_ticker(session_id=session_id, session=session)

    if ticker is None:
        raise TypeError("`ticker` is None")

    df = ticker_to_df.parse(ticker=ticker)

    assert isinstance(df, pl.DataFrame)
