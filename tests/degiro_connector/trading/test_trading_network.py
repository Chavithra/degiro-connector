# IMPORTATIONS STANDARD
import datetime
import logging
import random
import time

import pytest
import urllib3

from degiro_connector.trading.models.account import (
    AccountOverview,
    AccountUpdate,
    Format,
    OverviewRequest,
    Report,
    ReportRequest,
    UpdateOption,
    UpdateRequest,
)
from degiro_connector.trading.models.agenda import (
    Agenda,
    AgendaRequest,
    CalendarType,
)
from degiro_connector.trading.models.company import CompanyProfile, CompanyRatios
from degiro_connector.trading.models.favorite import FavoriteBatch
from degiro_connector.trading.models.news import (
    LatestNews,
    LatestRequest,
    NewsBatch,
    NewsRequest,
    TopNewsPreview,
)
from degiro_connector.trading.models.order import History as OrdersHistory
from degiro_connector.trading.models.order import HistoryRequest as OrdersRequest
from degiro_connector.trading.models.product import FinancialStatements, ProductInfo
from degiro_connector.trading.models.product_search import LookupRequest, ProductBatch
from degiro_connector.trading.models.transaction import (
    HistoryRequest as TransactionsRequest,
)
from degiro_connector.trading.models.transaction import TransactionsHistory

logging.basicConfig(level=logging.FATAL)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# TESTS FEATURES
@pytest.mark.network
@pytest.mark.trading
def test_config_table(user_token, trading_connected):
    time.sleep(random.uniform(0, 2))

    real_user_token = user_token
    real_session_id = trading_connected.connection_storage.session_id
    config_table = trading_connected.get_config()
    user_token = config_table["clientId"]
    session_id = config_table["sessionId"]

    assert user_token == real_user_token
    assert session_id == real_session_id


@pytest.mark.network
@pytest.mark.trading
def test_config_table_urls(trading_connected):
    time.sleep(random.uniform(0, 2))

    config_table = trading_connected.get_config()

    assert config_table["paUrl"] == "https://trader.degiro.nl/pa/secure/"
    assert (
        config_table["productSearchUrl"]
        == "https://trader.degiro.nl/product_search/secure/"
    )
    assert (
        config_table["companiesServiceUrl"]
        == "https://trader.degiro.nl/dgtbxdsservice/"
    )
    assert (
        config_table["reportingUrl"]
        == "https://trader.degiro.nl/portfolio-reports/secure/"
    )
    assert config_table["tradingUrl"] == "https://trader.degiro.nl/trading/secure/"


@pytest.mark.network
@pytest.mark.trading
def test_get_account_info(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    account_info_table = trading_connected.get_account_info()

    data_keys = [
        "clientId",
        "baseCurrency",
        "currencyPairs",
        "marginType",
        "cashFunds",
    ]

    assert isinstance(account_info_table, dict)
    assert not set(data_keys) - set(account_info_table["data"])


@pytest.mark.network
@pytest.mark.trading
def test_get_account_overview(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    today = datetime.date.today()
    account_overview = trading_connected.get_account_overview(
        overview_request=OverviewRequest(
            from_date=today - datetime.timedelta(days=30),
            to_date=today,
        ),
        raw=False,
    )

    assert isinstance(account_overview, AccountOverview)


@pytest.mark.network
@pytest.mark.trading
def test_get_agenda(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    now = datetime.datetime.now()
    agenda = trading_connected.get_agenda(
        agenda_request=AgendaRequest(
            calendar_type=CalendarType.DIVIDEND_CALENDAR,
            start_date=now - datetime.timedelta(days=30),
            end_date=now,
            offset=0,
            limit=25,  # 0 < limit <= 100
        ),
        raw=False,
    )

    assert isinstance(agenda, Agenda)


@pytest.mark.network
@pytest.mark.trading
def test_get_account_report(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    today = datetime.date.today()
    report = trading_connected.get_account_report(
        report_request=ReportRequest(
            country="FR",
            lang="fr",
            format=Format.CSV,
            from_date=today - datetime.timedelta(days=30),
            to_date=today,
        ),
        raw=False,
    )

    assert isinstance(report, Report)
    assert report.format == Format.CSV
    assert isinstance(report.content, str)


@pytest.mark.network
@pytest.mark.trading
def test_get_client_details(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    client_details_table = trading_connected.get_client_details()

    data_keys = [
        "id",
        "intAccount",
        "loggedInPersonId",
        "clientRole",
        "effectiveClientRole",
        "contractType",
        "username",
        "displayName",
        "email",
        "firstContact",
        "address",
        "cellphoneNumber",
        "locale",
        "language",
        "culture",
        "displayLanguage",
        "bankAccount",
        "flatexBankAccount",
        "memberCode",
        "isWithdrawalAvailable",
        "isAllocationAvailable",
        "isIskClient",
    ]

    assert isinstance(client_details_table, dict)
    assert not set(data_keys) - set(client_details_table["data"])


@pytest.mark.network
@pytest.mark.trading
def test_get_company_profile(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    product_isin = "FR0000131906"
    company_profile = trading_connected.get_company_profile(
        product_isin=product_isin,
        raw=False,
    )

    assert isinstance(company_profile, CompanyProfile)


@pytest.mark.network
@pytest.mark.trading
def test_get_company_ratios(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    product_isin = "FR0000131906"
    company_ratios = trading_connected.get_company_ratios(
        product_isin=product_isin,
        raw=False,
    )

    assert isinstance(company_ratios, CompanyRatios)


@pytest.mark.network
@pytest.mark.trading
def test_get_favorite(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    favorite_batch = trading_connected.get_favorite(raw=False)

    assert isinstance(favorite_batch, FavoriteBatch)


@pytest.mark.network
@pytest.mark.trading
def test_get_financial_statements(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    product_isin = "FR0000131906"
    financial_statements = trading_connected.get_financial_statements(
        product_isin=product_isin,
        raw=False,
    )

    assert isinstance(financial_statements, FinancialStatements)


@pytest.mark.network
@pytest.mark.trading
def test_get_latest_news(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    latest_news = trading_connected.get_latest_news(
        latest_request=LatestRequest(
            offset=0,
            languages="en,fr",
            limit=20,
        ),
        raw=False,
    )

    assert isinstance(latest_news, LatestNews)


@pytest.mark.network
@pytest.mark.trading
def test_get_news_by_company(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    news_batch = trading_connected.get_news_by_company(
        news_request=NewsRequest(
            isin="NL0000235190",
            limit=10,
            offset=0,
            languages="en,fr",
        ),
        raw=False,
    )

    assert isinstance(news_batch, NewsBatch)


@pytest.mark.network
@pytest.mark.trading
def test_get_orders_history(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    today = datetime.date.today()
    orders_history = trading_connected.get_orders_history(
        history_request=OrdersRequest(
            from_date=today - datetime.timedelta(days=30),
            to_date=today,
        ),
        raw=False,
    )

    assert isinstance(orders_history, OrdersHistory)


@pytest.mark.network
@pytest.mark.trading
def test_product_search(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    product_batch = trading_connected.product_search(
        product_request=LookupRequest(
            search_text="APPLE",
            limit=2,
            offset=0,
            product_type_id=1,
        ),
        raw=False,
    )

    assert isinstance(product_batch, ProductBatch)
    assert product_batch.products


@pytest.mark.network
@pytest.mark.trading
def test_get_products_config(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    products_config = trading_connected.get_products_config()

    assert isinstance(products_config, dict)
    assert products_config


@pytest.mark.network
@pytest.mark.trading
def test_get_products_info(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    product_info = trading_connected.get_products_info(
        product_list=[96008, 1153605, 5462588],
        raw=False,
    )

    assert isinstance(product_info, ProductInfo)
    assert product_info.data


@pytest.mark.network
@pytest.mark.trading
def test_get_top_news_preview(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    top_news_preview = trading_connected.get_top_news_preview(raw=False)

    assert isinstance(top_news_preview, TopNewsPreview)


@pytest.mark.network
@pytest.mark.trading
def test_get_transactions_history(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    today = datetime.date.today()
    transactions_history = trading_connected.get_transactions_history(
        transaction_request=TransactionsRequest(
            from_date=today - datetime.timedelta(days=30),
            to_date=today,
        ),
        raw=False,
    )

    assert isinstance(transactions_history, TransactionsHistory)


@pytest.mark.network
@pytest.mark.trading
def test_get_update(trading_connected):
    time.sleep(random.uniform(0, 2))

    # FETCH DATA
    account_update = trading_connected.get_update(
        request_list=[
            UpdateRequest(option=UpdateOption.ORDERS, last_updated=0),
            UpdateRequest(option=UpdateOption.PORTFOLIO, last_updated=0),
            UpdateRequest(option=UpdateOption.TOTAL_PORTFOLIO, last_updated=0),
        ],
        raw=False,
    )

    assert isinstance(account_update, AccountUpdate)
