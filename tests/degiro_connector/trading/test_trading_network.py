"""Read-only live network smoke tests for the Trading API.

Run with credentials loaded from `.env` (or `--session-id` / `--username` +
`--password`):
    set -a && source .env && set +a
    pytest -m "trading and network"
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta

import pytest

from degiro_connector.trading import TradingClient, get_company_logo
from degiro_connector.trading.models.account import (
    AccountOverview,
    AccountSnapshot,
    OverviewRequest,
    UpdateOption,
    UpdateRequest,
)
from degiro_connector.trading.models.company import CompanyProfile, CompanyRatios
from degiro_connector.trading.models.favorite import FavoriteBatch
from degiro_connector.trading.models.news import (
    LatestNews,
    LatestRequest,
    NewsBatch,
    NewsRequest,
)
from degiro_connector.trading.models.note import NoteBatch
from degiro_connector.trading.models.order import (
    History as OrderHistory,
    HistoryRequest as OrderHistoryRequest,
)
from degiro_connector.trading.models.portfolio import (
    Period,
    PortfolioValueRequest,
)
from degiro_connector.trading.models.product import ProductInfo
from degiro_connector.trading.models.product_search import (
    LookupRequest,
    ProductBatch,
)
from degiro_connector.trading.models.securities_lending import (
    SecuritiesLending,
    SecuritiesLendingReportDate,
)
from degiro_connector.trading.models.transaction import (
    HistoryRequest as TransactionHistoryRequest,
    TransactionsHistory,
)

pytestmark = [pytest.mark.trading, pytest.mark.network]

APPLE_PRODUCT_ID = 331868
APPLE_ISIN = "US0378331005"


def test_company_logo() -> None:
    logo = get_company_logo(APPLE_ISIN)
    assert len(logo.content) > 0
    assert logo.content_type.startswith("image/")
    assert logo.extension.startswith(".")


def test_account_metadata(
    trading_client: TradingClient, sleep_network_delay: Callable[[], float]
) -> None:
    config = trading_client.account.get_config()
    sleep_network_delay()
    details = trading_client.account.get_client_details()
    sleep_network_delay()
    info = trading_client.account.get_info()

    assert isinstance(config, dict) and config
    assert isinstance(details, dict) and details
    assert isinstance(info, dict) and info


def test_account_overview_and_update(
    trading_client: TradingClient, sleep_network_delay: Callable[[], float]
) -> None:
    today = date.today()
    overview = trading_client.account.get_overview(
        OverviewRequest(from_date=today - timedelta(days=30), to_date=today)
    )
    assert isinstance(overview, AccountOverview)

    sleep_network_delay()
    snapshot = trading_client.account.get_update(
        [
            UpdateRequest(option=UpdateOption.PORTFOLIO, last_updated=0),
            UpdateRequest(option=UpdateOption.TOTAL_PORTFOLIO, last_updated=0),
        ]
    )
    assert isinstance(snapshot, AccountSnapshot)


def test_portfolio_read(
    trading_client: TradingClient, sleep_network_delay: Callable[[], float]
) -> None:
    today = date.today()
    for period in Period:
        values = trading_client.portfolio.get_value(
            PortfolioValueRequest(period=period)
        )
        assert isinstance(values, list)
        sleep_network_delay()

    transactions = trading_client.portfolio.get_transactions_history(
        TransactionHistoryRequest(
            from_date=today - timedelta(days=30),
            to_date=today,
        )
    )
    assert isinstance(transactions, TransactionsHistory)


def test_orders_history(trading_client: TradingClient) -> None:
    today = date.today()
    history = trading_client.orders.get_history(
        OrderHistoryRequest(
            from_date=today - timedelta(days=30),
            to_date=today,
        )
    )
    assert isinstance(history, OrderHistory)


def test_products_search_and_info(
    trading_client: TradingClient, sleep_network_delay: Callable[[], float]
) -> None:
    batch = trading_client.products.search(LookupRequest(search_text="APPLE", limit=5))
    assert isinstance(batch, ProductBatch)
    assert batch.products

    sleep_network_delay()
    info = trading_client.products.get_info([APPLE_PRODUCT_ID])
    assert isinstance(info, ProductInfo)
    assert APPLE_PRODUCT_ID in info.data

    sleep_network_delay()
    config = trading_client.products.get_config()
    assert isinstance(config, dict) and config


def test_company_profile_and_ratios(
    trading_client: TradingClient, sleep_network_delay: Callable[[], float]
) -> None:
    profile = trading_client.company.get_profile(APPLE_ISIN)
    sleep_network_delay()
    ratios = trading_client.company.get_ratios(APPLE_ISIN)

    assert isinstance(profile, CompanyProfile)
    assert isinstance(ratios, CompanyRatios)


def test_news_latest_and_company(
    trading_client: TradingClient, sleep_network_delay: Callable[[], float]
) -> None:
    latest = trading_client.news.get_latest(
        LatestRequest(languages="en", limit=5, offset=0)
    )
    sleep_network_delay()
    by_company = trading_client.news.get_by_company(
        NewsRequest(isin=APPLE_ISIN, languages="en", limit=5)
    )

    assert isinstance(latest, LatestNews)
    assert isinstance(by_company, NewsBatch)


def test_favorites_and_notes_read(
    trading_client: TradingClient, sleep_network_delay: Callable[[], float]
) -> None:
    favorites = trading_client.favorites.get()
    sleep_network_delay()
    notes = trading_client.notes.get(APPLE_PRODUCT_ID)

    assert isinstance(favorites, FavoriteBatch)
    assert isinstance(notes, NoteBatch)


def test_securities_lending_read(
    trading_client: TradingClient, sleep_network_delay: Callable[[], float]
) -> None:
    status = trading_client.securities_lending.get_status()
    sleep_network_delay()
    report_date = trading_client.securities_lending.get_report_date()

    assert isinstance(status, SecuritiesLending)
    assert isinstance(report_date, SecuritiesLendingReportDate)
