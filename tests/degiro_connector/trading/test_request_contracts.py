"""What each operation sends to DEGIRO, spelled out without using library constants."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Any, NamedTuple

import pytest

from degiro_connector.trading import get_company_logo_url, urls
from degiro_connector.trading.models.account import (
    Format,
    OverviewRequest,
    ReportRequest,
    UpdateOption,
    UpdateRequest,
)
from degiro_connector.trading.models.agenda import AgendaRequest, CalendarType
from degiro_connector.trading.models.news import (
    LatestRequest,
    NewsRequest,
    PreviewRequest,
)
from degiro_connector.trading.models.note import NoteAddRequest, NoteEditRequest
from degiro_connector.trading.models.order import (
    Action,
    HistoryRequest as OrdersHistoryRequest,
    LimitOrder,
    TimeType,
    bind_checked_order,
)
from degiro_connector.trading.models.portfolio import (
    Period,
    PortfolioReturnRequest,
    PortfolioValueRequest,
)
from degiro_connector.trading.models.product_search import (
    BondsRequest,
    ETFsRequest,
    FundsRequest,
    FuturesRequest,
    LeveragedsRequest,
    LookupRequest,
    OptionsRequest,
    StocksRequest,
    UnderlyingsRequest,
    WarrantsRequest,
)
from degiro_connector.trading.models.transaction import (
    HistoryRequest as TransactionsHistoryRequest,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.services import (
    AccountService,
    CompanyService,
    FavoritesService,
    NewsService,
    NotesService,
    OrdersService,
    PortfolioService,
    ProductsService,
    SecuritiesLendingService,
)
from degiro_connector.trading.transport import AuthMode

pytestmark = pytest.mark.trading

HOST = "https://trader.degiro.nl"
SERVICES = {
    "account": AccountService,
    "company": CompanyService,
    "favorites": FavoritesService,
    "news": NewsService,
    "notes": NotesService,
    "orders": OrdersService,
    "portfolio": PortfolioService,
    "products": ProductsService,
    "securities_lending": SecuritiesLendingService,
}

START, END = date(2026, 1, 1), date(2026, 1, 31)
RANGE: dict[str, Any] = {"from_date": START, "to_date": END}
SENT_RANGE = {"fromDate": "01/01/2026", "toDate": "31/01/2026"}
REPORT = ReportRequest(**RANGE, country="FR", lang="fr", format=Format.PDF)
SENT_REPORT = {**SENT_RANGE, "country": "FR", "lang": "fr"}
ORDER = LimitOrder(
    buy_sell=Action.BUY,
    price=10.5,
    product_id=331868,
    size=2,
    time_type=TimeType.GOOD_TILL_DAY,
)
SENT_ORDER = {
    "buySell": "BUY",
    "orderType": 0,
    "price": 10.5,
    "productId": 331868,
    "size": 2,
    "timeType": 1,
}
PAGE: dict[str, Any] = {
    "search_text": "apple",
    "offset": 0,
    "limit": 5,
    "require_total": True,
    "sort_columns": "name",
    "sort_types": "asc",
}
SENT_PAGE = {
    "searchText": "apple",
    "offset": 0,
    "limit": 5,
    "requireTotal": True,
    "sortColumns": "name",
    "sortTypes": "asc",
}
AGGREGATES: dict[str, Any] = {
    "input_aggregate_types": "t",
    "input_aggregate_values": "v",
}
SENT_AGGREGATES = {"inputAggregateTypes": "t", "inputAggregateValues": "v"}


class Sent(NamedTuple):
    method: str
    path: str
    auth: AuthMode
    params: dict[str, Any] | None = None
    json_body: Any = None


class _Stop(Exception):
    """Ends a call once its request is recorded."""


class _Recorder:
    def __init__(self) -> None:
        self.sent: list[tuple[Operation | None, Sent]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        operation: Operation | None = None,
        auth: AuthMode = AuthMode.QUERY,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
    ) -> Any:
        assert url.startswith(HOST)
        sent = Sent(method, url.removeprefix(HOST), auth, params, json_body)
        self.sent.append((operation, sent))
        raise _Stop

    def close(self) -> None:
        pass


QUERY = AuthMode.QUERY
PATH = AuthMode.JSESSIONID_PATH
BOTH = AuthMode.QUERY_AND_COOKIE
REPORTS = "/portfolio-reports/secure"
METRICS = "/portfolio-metrics/secure/api/v1/portfolio"
ORDERS = "/trading/secure/v5"
SEARCH = "/product_search/secure/v5"
MARKET = "/dgtbxdsservice/secure"
FAVORITES = "/favorites/secure/v1"
NOTES = "/product-notes-service/secure/notes"
LENDING = "/securities-lending-reporting/secure/report"

CONTRACTS: list[tuple[str, Callable[[Any], object], Sent]] = [
    (
        "account.get_config",
        lambda s: s.get_config(),
        Sent("GET", "/login/secure/config", AuthMode.COOKIE),
    ),
    (
        "account.get_client_details",
        lambda s: s.get_client_details(),
        Sent("GET", "/pa/secure/client", AuthMode.SESSION_QUERY),
    ),
    (
        "account.get_info",
        lambda s: s.get_info(),
        Sent("GET", f"{ORDERS}/account/info/{{int_account}}", PATH),
    ),
    (
        "account.get_overview",
        lambda s: s.get_overview(OverviewRequest(**RANGE)),
        Sent("GET", f"{REPORTS}/v6/accountoverview", QUERY, SENT_RANGE),
    ),
    (
        "account.get_account_report",
        lambda s: s.get_account_report(REPORT),
        Sent("GET", f"{REPORTS}/v3/cashAccountReport/pdf", QUERY, SENT_REPORT),
    ),
    (
        "account.get_position_report",
        lambda s: s.get_position_report(REPORT),
        Sent("GET", f"{REPORTS}/v3/positionReport/pdf", QUERY, SENT_REPORT),
    ),
    (
        "account.get_upcoming_payments",
        lambda s: s.get_upcoming_payments(),
        Sent("GET", f"{REPORTS}/v3/ca/{{int_account}}", QUERY),
    ),
    (
        "account.get_update",
        lambda s: s.get_update(
            [
                UpdateRequest(option=UpdateOption.CASH_FUNDS, last_updated=3),
                UpdateRequest(option=UpdateOption.PORTFOLIO),
            ]
        ),
        Sent(
            "GET",
            f"{ORDERS}/update/{{int_account}}",
            PATH,
            {"cashFunds": 3, "portfolio": 0},
        ),
    ),
    (
        "portfolio.get_value",
        lambda s: s.get_value(PortfolioValueRequest(period=Period.ONE_MONTH)),
        Sent("GET", f"{METRICS}/value", QUERY, {"period": "ONE_MONTH"}),
    ),
    (
        "portfolio.get_return",
        lambda s: s.get_return(PortfolioReturnRequest(period=Period.YTD)),
        Sent("GET", f"{METRICS}/return", QUERY, {"period": "YTD"}),
    ),
    (
        "portfolio.get_transactions_history",
        lambda s: s.get_transactions_history(
            TransactionsHistoryRequest(**RANGE, group_transactions_by_order=True)
        ),
        Sent(
            "GET",
            f"{REPORTS}/v4/transactions",
            QUERY,
            {**SENT_RANGE, "groupTransactionsByOrder": True},
        ),
    ),
    (
        "orders.check",
        lambda s: s.check(ORDER),
        Sent("POST", f"{ORDERS}/checkOrder", PATH, None, SENT_ORDER),
    ),
    (
        "orders.confirm",
        lambda s: s.confirm(bind_checked_order("c-1", ORDER)),
        Sent("POST", f"{ORDERS}/order/c-1", PATH, None, SENT_ORDER),
    ),
    (
        "orders.update",
        lambda s: s.update("o-1", ORDER),
        Sent("PUT", f"{ORDERS}/order/o-1", PATH, None, SENT_ORDER),
    ),
    (
        "orders.delete",
        lambda s: s.delete("o-1"),
        Sent("DELETE", f"{ORDERS}/order/o-1", PATH),
    ),
    (
        "orders.get_history",
        lambda s: s.get_history(OrdersHistoryRequest(**RANGE)),
        Sent("GET", f"{REPORTS}/v4/order-history", QUERY, SENT_RANGE),
    ),
    (
        "products.search",
        lambda s: s.search(
            BondsRequest(**PAGE, bond_issuer_type_id=1, bond_exchange_id=2)
        ),
        Sent(
            "GET",
            f"{SEARCH}/bonds",
            QUERY,
            {**SENT_PAGE, "bondIssuerTypeId": 1, "bondExchangeId": 2},
        ),
    ),
    (
        "products.search",
        lambda s: s.search(ETFsRequest(**PAGE, **AGGREGATES, popular_only=False)),
        Sent(
            "GET",
            f"{SEARCH}/etfs",
            QUERY,
            {**SENT_PAGE, **SENT_AGGREGATES, "popularOnly": False},
        ),
    ),
    (
        "products.search",
        lambda s: s.search(FundsRequest(**PAGE)),
        Sent("GET", f"{SEARCH}/funds", QUERY, SENT_PAGE),
    ),
    (
        "products.search",
        lambda s: s.search(
            FuturesRequest(**PAGE, future_exchange_id=1, underlying_isin="I")
        ),
        Sent(
            "GET",
            f"{SEARCH}/futures",
            QUERY,
            {**SENT_PAGE, "futureExchangeId": 1, "underlyingIsin": "I"},
        ),
    ),
    (
        "products.search",
        lambda s: s.search(
            LeveragedsRequest(
                **PAGE,
                **AGGREGATES,
                popular_only=True,
                underlying_product_id=7,
                shortlong="1",
            )
        ),
        Sent(
            "GET",
            f"{SEARCH}/leverageds",
            QUERY,
            {
                **SENT_PAGE,
                **SENT_AGGREGATES,
                "popularOnly": True,
                "underlyingProductId": 7,
                "shortlong": "1",
            },
        ),
    ),
    (
        "products.search",
        lambda s: s.search(LookupRequest(search_text="apple", product_type_id=1)),
        Sent(
            "GET",
            f"{SEARCH}/products/lookup",
            QUERY,
            {"searchText": "apple", "limit": 5, "offset": 0, "productTypeId": 1},
        ),
    ),
    (
        "products.search",
        lambda s: s.search(
            OptionsRequest(
                **PAGE, **AGGREGATES, option_exchange_id=3, underlying_isin="I"
            )
        ),
        Sent(
            "GET",
            f"{SEARCH}/options",
            QUERY,
            {
                **SENT_PAGE,
                **SENT_AGGREGATES,
                "optionExchangeId": 3,
                "underlyingIsin": "I",
            },
        ),
    ),
    (
        "products.search",
        lambda s: s.search(
            StocksRequest(
                isInUSGreenList=True,
                index_id=5,
                stock_country_id=846,
                exchange_id=1,
            )
        ),
        Sent(
            "GET",
            "/productsearch/secure/v1/stocks",
            QUERY,
            {
                "isInUSGreenList": True,
                "indexId": 5,
                "stockCountryId": 846,
                "exchangeId": 1,
                "offset": 0,
                "limit": 10,
                "requireTotal": False,
                "sortColumns": "name",
                "sortTypes": "asc",
            },
        ),
    ),
    (
        "products.search",
        lambda s: s.search(WarrantsRequest(**PAGE)),
        Sent("GET", f"{SEARCH}/warrants", QUERY, SENT_PAGE),
    ),
    (
        "products.get_info",
        lambda s: s.get_info([331868, 1]),
        Sent("POST", f"{SEARCH}/products/info", QUERY, None, [331868, 1]),
    ),
    (
        "products.get_config",
        lambda s: s.get_config(),
        Sent("GET", "/productsearch/secure/v1/config/dictionary", QUERY),
    ),
    (
        "products.get_underlyings",
        lambda s: s.get_underlyings(UnderlyingsRequest(future_exchange_id=1)),
        Sent("GET", f"{SEARCH}/futures/underlyings", QUERY, {"futureExchangeId": 1}),
    ),
    (
        "products.get_underlyings",
        lambda s: s.get_underlyings(UnderlyingsRequest(option_exchange_id=3)),
        Sent("GET", f"{SEARCH}/options/underlyings", QUERY, {"optionExchangeId": 3}),
    ),
    (
        "company.get_profile",
        lambda s: s.get_profile("US 1"),
        Sent("GET", f"{MARKET}/company-profile/v2/US%201", BOTH),
    ),
    (
        "company.get_ratios",
        lambda s: s.get_ratios("US1"),
        Sent("GET", f"{MARKET}/company-ratios/US1", BOTH),
    ),
    (
        "company.get_financial_statements",
        lambda s: s.get_financial_statements("US1"),
        Sent("GET", f"{MARKET}/financial-statements/US1", BOTH),
    ),
    (
        "company.get_estimates_summaries",
        lambda s: s.get_estimates_summaries("US1"),
        Sent("GET", f"{MARKET}/estimates-summaries/US1", BOTH),
    ),
    (
        "news.get_agenda",
        lambda s: s.get_agenda(
            AgendaRequest(
                calendar_type=CalendarType.EARNINGS_CALENDAR,
                start_date=datetime(2026, 1, 1),
                end_date=datetime(2026, 1, 31),
                company_name="Apple",
            )
        ),
        Sent(
            "GET",
            f"{MARKET}/agenda/v2",
            QUERY,
            {
                "calendarType": "EarningsCalendar",
                "startDate": "2026-01-01T00:00:00Z",
                "endDate": "2026-01-31T00:00:00Z",
                "companyName": "Apple",
                "limit": 25,
                "offset": 0,
                "sortColumn": "date",
                "sortType": "asc",
            },
        ),
    ),
    (
        "news.get_latest",
        lambda s: s.get_latest(LatestRequest(languages="en,fr", limit=5, offset=0)),
        Sent(
            "GET",
            f"{MARKET}/newsfeed/v2/latest-news",
            BOTH,
            {"languages": "en,fr", "limit": 5, "offset": 0},
        ),
    ),
    (
        "news.get_by_company",
        lambda s: s.get_by_company(NewsRequest(isin="US1", languages="en")),
        Sent(
            "GET",
            f"{MARKET}/newsfeed/v2/news-by-company",
            BOTH,
            {"isin": "US1", "languages": "en", "limit": 10, "offset": 0},
        ),
    ),
    (
        "news.get_top_preview",
        lambda s: s.get_top_preview(
            PreviewRequest(limit=3, category="c"), product_list=[1, 2]
        ),
        Sent(
            "GET",
            f"{MARKET}/newsfeed/v2/top-news-preview",
            BOTH,
            {"limit": 3, "category": "c"},
            [1, 2],
        ),
    ),
    (
        "favorites.get",
        lambda s: s.get(),
        Sent("GET", FAVORITES, QUERY),
    ),
    (
        "favorites.create",
        lambda s: s.create("Tech"),
        Sent("POST", FAVORITES, QUERY, None, {"name": "Tech"}),
    ),
    (
        "favorites.rename",
        lambda s: s.rename(4, "Tech"),
        Sent("PUT", f"{FAVORITES}/4", QUERY, None, {"name": "Tech"}),
    ),
    (
        "favorites.move",
        lambda s: s.move(4, 0),
        Sent("PUT", f"{FAVORITES}/reorder", QUERY, None, {"listId": 4, "position": 0}),
    ),
    (
        "favorites.delete",
        lambda s: s.delete(4),
        Sent("DELETE", f"{FAVORITES}/4", QUERY),
    ),
    (
        "favorites.add_product",
        lambda s: s.add_product(4, 9),
        Sent("PUT", f"{FAVORITES}/4/products/9", QUERY),
    ),
    (
        "favorites.remove_product",
        lambda s: s.remove_product(4, 9),
        Sent("DELETE", f"{FAVORITES}/4/products/9", QUERY),
    ),
    (
        "notes.get",
        lambda s: s.get(331868),
        Sent("GET", NOTES, QUERY, {"productId": "331868"}),
    ),
    (
        "notes.create",
        lambda s: s.create(NoteAddRequest(product_id=331868, text="Buy")),
        Sent("POST", NOTES, QUERY, None, {"productId": 331868, "text": "Buy"}),
    ),
    (
        "notes.edit",
        lambda s: s.edit(NoteEditRequest(note_id=8, text="Sell")),
        Sent("PUT", f"{NOTES}/8", QUERY, None, {"text": "Sell"}),
    ),
    (
        "notes.delete",
        lambda s: s.delete(8),
        Sent("DELETE", f"{NOTES}/8", QUERY),
    ),
    (
        "securities_lending.get_status",
        lambda s: s.get_status(),
        Sent("GET", "/pa/secure/securities-lending", QUERY),
    ),
    (
        "securities_lending.get_report_date",
        lambda s: s.get_report_date(),
        Sent("GET", f"{LENDING}/date", QUERY),
    ),
    (
        "securities_lending.get_report_snapshot",
        lambda s: s.get_report_snapshot(date(2026, 1, 15)),
        Sent("GET", f"{LENDING}/snapshot", QUERY, {"date": "2026-01-15"}),
    ),
]


@pytest.mark.parametrize(
    ("name", "call", "expected"),
    CONTRACTS,
    ids=[f"{name}-{sent.path.rsplit('/', 1)[-1]}" for name, _, sent in CONTRACTS],
)
def test_request_contract(
    name: str, call: Callable[[Any], object], expected: Sent
) -> None:
    recorder = _Recorder()
    with pytest.raises(_Stop):
        call(SERVICES[name.partition(".")[0]](recorder))
    assert recorder.sent == [(Operation(name), expected)]


def test_every_operation_has_a_contract() -> None:
    assert {name for name, _, _ in CONTRACTS} == {op.value for op in Operation}


def test_urls_used_outside_operations() -> None:
    assert get_company_logo_url("US 1") == f"{HOST}/logos/api/logos/isin/US%201"
    assert urls.LOGIN == f"{HOST}/login/secure/login"
    assert urls.REMEMBER_ME == f"{HOST}/login/secure/remember-me"
    assert urls.LOGOUT == f"{HOST}/trading/secure/logout"
