# IMPORTATIONS STANDARD
import logging

import pytest
import requests
import urllib3

from degiro_connector.quotecast.api import API as QuotecastAPI
from degiro_connector.quotecast.models.chart import ChartRequest, Interval
from degiro_connector.quotecast.tools.ticker_fetcher import TickerFetcher

# SETUP LOGGING
logging.basicConfig(level=logging.FATAL)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# SETUP FIXTURES
@pytest.fixture(scope="module")
def logger() -> logging.Logger:
    return TickerFetcher.build_logger()


@pytest.fixture(scope="module")
def quotecast(user_token) -> QuotecastAPI:
    return QuotecastAPI(user_token=user_token)


@pytest.fixture(scope="module")
def quotecast_session_id(user_token) -> str | None:
    return TickerFetcher.get_session_id(user_token=user_token)


@pytest.fixture(scope="module")
def session() -> requests.Session:
    return TickerFetcher.build_session()


@pytest.fixture(scope="module")
def stock_request() -> ChartRequest:
    chart_request = ChartRequest(
        culture = "fr-FR",
        # override={
        #     "resolution": "P1D",
        #     "period": "P1W",
        # },
        period = Interval.P1D,
        requestid = "1",
        resolution = Interval.PT1H,
        series=[
            "issueid:360148977",
            # "price:issueid:360148977",
            # "ohlc:issueid:360148977",
            # "volume:issueid:360148977",
            # "vwdkey:AAPL.BATS,E",
            # "price:vwdkey:AAPL.BATS,E",
            # "ohlc:vwdkey:AAPL.BATS,E",
            # "volume:vwdkey:AAPL.BATS,E",
        ],
        tz = "Europe/Paris",
    )

    return chart_request
