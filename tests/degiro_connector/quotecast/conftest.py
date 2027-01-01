from collections.abc import Iterator

import pytest
import requests

from degiro_connector.quotecast.models.chart import ChartRequest, Interval
from degiro_connector.quotecast.tools.ticker_fetcher import TickerFetcher


@pytest.fixture(scope="function")
def session() -> Iterator[requests.Session]:
    http_session = TickerFetcher.build_session()
    try:
        yield http_session
    finally:
        http_session.close()


@pytest.fixture(scope="function")
def stock_request() -> ChartRequest:
    return ChartRequest(
        culture="fr-FR",
        period=Interval.P1D,
        requestid="1",
        resolution=Interval.PT1H,
        series=["issueid:360148977"],
        tz="Europe/Paris",
    )
