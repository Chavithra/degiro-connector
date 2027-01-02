from datetime import date, datetime, timedelta, timezone
import json
from typing import Any
from unittest.mock import Mock

import pytest
import requests

from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.trading import (
    ManagedTradingClient,
    TradingClient,
    TradingSession,
    get_company_logo,
    get_company_logo_url,
    urls,
)
from degiro_connector.trading.models.account import (
    AccountOverview,
    AccountSnapshot,
    Format,
    OverviewRequest,
    ReportRequest,
    UpdateOption,
    UpdateRequest,
)
from degiro_connector.trading.models.agenda import AgendaRequest, CalendarType
from degiro_connector.trading.models.company_logo import CompanyLogo
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.news import LatestRequest, NewsRequest
from degiro_connector.trading.models.note import NoteAddRequest, NoteEditRequest
from degiro_connector.trading.models.order import (
    Action,
    History,
    HistoryRequest as OrdersHistoryRequest,
    LimitOrder,
    MarketOrder,
    OrderType,
    StopLimitOrder,
    StopLossOrder,
    TimeType,
    bind_checked_order,
)
from degiro_connector.trading.models.portfolio import (
    Period,
    PortfolioReturnRequest,
    PortfolioValueRequest,
)
from degiro_connector.trading.models.product_search import (
    LookupRequest,
    StocksRequest,
    UnderlyingsRequest,
)
from degiro_connector.trading.models.transaction import (
    TransactionsHistory,
    HistoryRequest as TransactionsHistoryRequest,
)
from degiro_connector.trading.transport import AuthMode, TransportResponse

pytestmark = pytest.mark.trading


def _tr(body: dict | list | bytes, status_code: int = 200) -> TransportResponse:
    if isinstance(body, bytes):
        content = body
    else:
        content = json.dumps(body).encode()
    return TransportResponse(
        content=content,
        headers={},
        status_code=status_code,
        response_datetime=datetime.now(timezone.utc),
        request_duration=timedelta(milliseconds=5),
    )


def _http_resp(status_code: int, content: bytes = b"{}") -> requests.Response:
    res = requests.Response()
    res.status_code = status_code
    res._content = content
    return res


def test_from_credentials_shares_session_and_closes_on_failure(mocker):
    http_session = Mock(spec=requests.Session)
    http_session.headers = {}
    http_session.cookies = requests.cookies.RequestsCookieJar()
    http_session.post.return_value = _http_resp(
        200, json.dumps({"sessionId": "S1"}).encode()
    )
    http_session.request.return_value = _http_resp(200, b'{"data": {}}')
    mocker.patch(
        "degiro_connector.trading.client.build_http_session",
        return_value=http_session,
    )

    creds = Credentials(username="u", password="p", int_account=1)
    with TradingClient.from_credentials(creds) as client:
        client.account.get_config()
    http_session.close.assert_called_once_with()

    # Closes owned http_session if initial authenticate fails
    failing_session = Mock(spec=requests.Session)
    failing_session.headers = {}
    failing_session.cookies = requests.cookies.RequestsCookieJar()
    failing_session.post.side_effect = requests.ConnectionError("down")
    mocker.patch(
        "degiro_connector.trading.client.build_http_session",
        return_value=failing_session,
    )
    with pytest.raises(DeGiroTransportError):
        TradingClient.from_credentials(creds)
    failing_session.close.assert_called_once_with()


def test_managed_client_retries_once_on_session_expired():
    http_session = Mock(spec=requests.Session)
    http_session.headers = {}
    http_session.request.side_effect = [
        _http_resp(401, b"expired"),
        _http_resp(200, b'{"data": {"ok": 1}}'),
    ]
    reauth = Mock(return_value=TradingSession(session_id="SID-NEW", int_account=1))

    client = ManagedTradingClient(
        trading_session=TradingSession(session_id="SID-OLD", int_account=1),
        reauthenticate=reauth,
        http_session=http_session,
    )
    assert client.account.get_config() == {"ok": 1}
    reauth.assert_called_once()
    assert http_session.request.call_count == 2
    assert (
        http_session.request.call_args_list[0].kwargs["headers"]["cookie"]
        == "JSESSIONID=SID-OLD"
    )
    assert (
        http_session.request.call_args_list[1].kwargs["headers"]["cookie"]
        == "JSESSIONID=SID-NEW"
    )

    # Second consecutive 401 propagates without retrying a third time
    http_session.request.side_effect = [
        _http_resp(401, b"expired"),
        _http_resp(401, b"still expired"),
    ]
    reauth.reset_mock()
    with pytest.raises(SessionExpiredError):
        client.account.get_config()
    reauth.assert_called_once()
    assert http_session.request.call_count == 4

    # HTTP 403 is an authorization error, not session expiry — never retried
    http_session.request.side_effect = [_http_resp(403, b"forbidden")]
    reauth.reset_mock()
    with pytest.raises(DeGiroHTTPError) as forbidden_exc:
        client.account.get_config()
    assert forbidden_exc.value.status_code == 403
    reauth.assert_not_called()

    # Non-idempotent write operations (e.g. orders.confirm) are never retried by default
    http_session.request.side_effect = [_http_resp(401, b"expired")]
    reauth.reset_mock()
    order = LimitOrder(
        buy_sell=Action.BUY,
        price=10.0,
        product_id=1,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    from degiro_connector.trading.models.order import bind_checked_order

    with pytest.raises(SessionExpiredError):
        client.orders.confirm(bind_checked_order("conf-1", order))
    reauth.assert_not_called()

    # Transport error is never retried
    http_session.request.side_effect = requests.Timeout("timeout")
    reauth.reset_mock()
    with pytest.raises(DeGiroTransportError):
        client.account.get_config()
    reauth.assert_not_called()


def test_managed_client_cas_refresh_avoids_duplicate_concurrent_logins():
    import threading

    http_session = requests.Session()
    http_session.cookies.set(
        "JSESSIONID", "STALE-JAR", domain="trader.degiro.nl", path="/"
    )
    barrier = threading.Barrier(2)
    reauth_calls = 0

    def fake_request(method, url, **kwargs):
        cookie = (kwargs.get("headers") or {}).get("cookie", "")
        if "SID-OLD" in cookie:
            barrier.wait(timeout=5)
            return _http_resp(401, b"expired")
        return _http_resp(200, b'{"data": {"ok": 1}}')

    def slow_reauth() -> TradingSession:
        nonlocal reauth_calls
        reauth_calls += 1
        return TradingSession(session_id="SID-NEW", int_account=1)

    http_session.request = fake_request  # type: ignore[method-assign]
    client = ManagedTradingClient(
        trading_session=TradingSession(session_id="SID-OLD", int_account=1),
        reauthenticate=slow_reauth,
        http_session=http_session,
    )
    results: list[dict] = []
    errors: list[BaseException] = []

    def worker():
        try:
            results.append(client.account.get_config())
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    http_session.close()
    assert errors == []
    assert results == [{"ok": 1}, {"ok": 1}]
    assert reauth_calls == 1


def test_account_snapshot_flattens_update_payloads():
    update_raw = {
        "orders": {
            "lastUpdated": 21,
            "value": [
                {
                    "id": "ord-1",
                    "isAdded": True,
                    "value": [
                        {"name": "product", "value": "Archos"},
                        {"name": "price", "value": 1.25},
                    ],
                }
            ],
        },
        "portfolio": {
            "lastUpdated": 289,
            "value": [
                {
                    "id": "331972",
                    "value": [
                        {"name": "size", "value": 10},
                        {"name": "plBase", "value": {"EUR": -406.9}},
                    ],
                }
            ],
        },
        "totalPortfolio": {
            "lastUpdated": 289,
            "value": [
                {"name": "marginCallStatus", "value": "NO_MARGIN_CALL"},
                {"name": "marginCallDeadline", "value": None},
            ],
        },
    }
    snapshot = AccountSnapshot.from_raw(update_raw)
    assert snapshot.orders is not None
    assert snapshot.orders.last_updated == 21
    assert snapshot.orders.items[0].product == "Archos"
    assert snapshot.orders.items[0].is_added is True
    assert snapshot.portfolio is not None
    assert snapshot.portfolio.last_updated == 289
    assert snapshot.portfolio.items[0].id == "331972"
    assert snapshot.portfolio.items[0].accrued_interest is None
    assert snapshot.portfolio.items[0].pl_base == {"EUR": -406.9}
    assert snapshot.total_portfolio is not None
    assert snapshot.total_portfolio.values["marginCallStatus"] == "NO_MARGIN_CALL"
    assert snapshot.total_portfolio.values["marginCallDeadline"] is None

    removed_raw = {
        "orders": {
            "lastUpdated": 22,
            "value": [
                {
                    "id": "2f5318c4-589d-4c28-8c54-03ad5a81a3f4",
                    "isRemoved": True,
                    "value": [],
                }
            ],
        },
        "transactions": {
            "lastUpdated": 22,
            "value": [
                {
                    "id": "tx-1",
                    "isAdded": True,
                    "value": [{"name": "product", "value": "Archos"}],
                }
            ],
        },
        "portfolio": {
            "lastUpdated": 22,
            "value": [{"id": "866283", "value": [{"name": "size", "value": 5}]}],
        },
    }
    removed_snap = AccountSnapshot.from_raw(removed_raw)
    assert removed_snap.orders is not None
    assert removed_snap.orders.items[0].id == "2f5318c4-589d-4c28-8c54-03ad5a81a3f4"
    assert removed_snap.orders.items[0].is_removed is True
    assert removed_snap.transactions is not None
    assert removed_snap.transactions.items[0]["product"] == "Archos"
    assert removed_snap.transactions.items[0]["isAdded"] is True
    assert removed_snap.portfolio is not None
    assert removed_snap.portfolio.items[0].id == "866283"


def test_orders_service_request_contracts():
    from degiro_connector.trading.operations import Operation
    from degiro_connector.trading.transport import AuthMode

    transport = Mock()
    client = TradingClient(
        TradingSession(session_id="SID", int_account=42),
        _transport=transport,
    )
    order = LimitOrder(
        buy_sell=Action.BUY,
        price=10.5,
        product_id=123,
        size=2,
        time_type=TimeType.GOOD_TILL_DAY,
    )

    transport.request.return_value = _tr({"data": {"confirmationId": "conf-9"}})
    checked = client.orders.check(order)
    assert transport.request.call_args.kwargs == {
        "method": "POST",
        "url": urls.ORDER_CHECK,
        "operation": Operation.ORDERS_CHECK,
        "auth": AuthMode.JSESSIONID_PATH,
        "json_body": order.to_payload(),
    }

    transport.request.return_value = _tr({"data": {"orderId": "ord-9"}})
    confirmed = client.orders.confirm(checked.checked_order)
    assert confirmed.order_id == "ord-9"
    assert transport.request.call_args.kwargs == {
        "method": "POST",
        "url": f"{urls.ORDER_CONFIRM}/conf-9",
        "operation": Operation.ORDERS_CONFIRM,
        "auth": AuthMode.JSESSIONID_PATH,
        "json_body": order.to_payload(),
    }

    transport.request.return_value = _tr(b"", status_code=200)
    assert client.orders.update("ord-9", order) is True
    assert transport.request.call_args.kwargs == {
        "method": "PUT",
        "url": f"{urls.ORDER_UPDATE}/ord-9",
        "operation": Operation.ORDERS_UPDATE,
        "auth": AuthMode.JSESSIONID_PATH,
        "json_body": order.to_payload(),
    }

    assert client.orders.delete("ord-9") is True
    assert transport.request.call_args.kwargs == {
        "method": "DELETE",
        "url": f"{urls.ORDER_DELETE}/ord-9",
        "operation": Operation.ORDERS_DELETE,
        "auth": AuthMode.JSESSIONID_PATH,
    }

    transport.request.return_value = _tr({"data": []})
    client.orders.get_history(
        OrdersHistoryRequest(from_date=date(2025, 1, 1), to_date=date(2025, 1, 2))
    )
    assert transport.request.call_args.kwargs == {
        "method": "GET",
        "url": urls.ORDERS_HISTORY,
        "operation": Operation.ORDERS_GET_HISTORY,
        "auth": AuthMode.QUERY,
        "params": {"fromDate": "01/01/2025", "toDate": "02/01/2025"},
    }


def test_stocks_request_defaults():
    from degiro_connector.trading.models.product_search import StocksRequest

    req = StocksRequest()
    assert req.offset == 0
    assert req.limit == 10


def test_order_request_variants_payloads():
    limit = LimitOrder(
        buy_sell=Action.BUY,
        price=10.5,
        product_id=1,
        size=2,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    assert limit.to_payload() == {
        "buySell": "BUY",
        "orderType": 0,
        "price": 10.5,
        "productId": 1,
        "size": 2.0,
        "timeType": 1,
    }
    market = MarketOrder(
        buy_sell=Action.SELL,
        product_id=1,
        size=3,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    assert "price" not in market.to_payload()
    assert market.to_payload()["orderType"] == 2

    stop_limit = StopLimitOrder(
        buy_sell=Action.BUY,
        price=11.0,
        stop_price=10.0,
        product_id=1,
        size=1,
        time_type=TimeType.GOOD_TILL_CANCELED,
    )
    assert stop_limit.to_payload()["stopPrice"] == 10.0
    assert stop_limit.to_payload()["orderType"] == 1

    stop_loss = StopLossOrder(
        buy_sell=Action.SELL,
        stop_price=9.5,
        product_id=1,
        size=1,
        time_type=TimeType.GOOD_TILL_CANCELED,
    )
    assert "price" not in stop_loss.to_payload()
    assert stop_loss.to_payload()["orderType"] == 3


def test_all_nine_services_smoke():
    transport = Mock()
    client = TradingClient(
        TradingSession(session_id="SID", int_account=1),
        _transport=transport,
    )

    # AccountService
    transport.request.return_value = _tr({"data": {"tradingUrl": "u"}})
    assert client.account.get_config() == {"tradingUrl": "u"}

    transport.request.return_value = _tr({"data": {"intAccount": 1}})
    assert client.account.get_client_details() == {"data": {"intAccount": 1}}

    transport.request.return_value = _tr({"data": {"clientId": 1}})
    assert client.account.get_info() == {"data": {"clientId": 1}}

    transport.request.return_value = _tr({"data": {"cashMovements": []}})
    assert (
        client.account.get_overview(
            OverviewRequest(from_date=date(2025, 1, 1), to_date=date(2025, 1, 2))
        ).cash_movements
        == []
    )

    transport.request.return_value = _tr(b"col1,col2\n1,2\n")
    rep_req = ReportRequest(
        country="FR",
        lang="fr",
        format=Format.CSV,
        from_date=date(2025, 1, 1),
        to_date=date(2025, 1, 2),
    )
    assert client.account.get_account_report(rep_req).content == "col1,col2\n1,2\n"
    assert client.account.get_position_report(rep_req).format is Format.CSV

    raw_pdf = b"%PDF-1.4\n\xff\xfe\x00binary\n"
    transport.request.return_value = _tr(raw_pdf)
    pdf_req = rep_req.model_copy(update={"format": Format.PDF})
    pdf_report = client.account.get_account_report(pdf_req)
    assert pdf_report.is_binary is True
    assert pdf_report.content == raw_pdf
    xls_req = rep_req.model_copy(update={"format": Format.XLS})
    xls_report = client.account.get_position_report(xls_req)
    assert xls_report.is_binary is True
    assert xls_report.content == raw_pdf

    transport.request.return_value = _tr(
        {
            "data": [
                {
                    "caId": "1",
                    "product": "AAPL",
                    "description": "div",
                    "currency": "USD",
                    "amount": "1",
                    "amountInBaseCurr": "0.9",
                    "payDate": "2025-02-01",
                }
            ]
        }
    )
    upcoming = client.account.get_upcoming_payments()
    assert len(upcoming.data) == 1
    assert upcoming.data[0].ca_id == "1"
    assert transport.request.call_args.kwargs["auth"] is AuthMode.QUERY

    transport.request.return_value = _tr(
        {
            "cashFunds": {
                "lastUpdated": 5,
                "value": [{"currencyCode": "EUR", "value": 10.0}],
            }
        }
    )
    snap = client.account.get_update([UpdateRequest(option=UpdateOption.CASH_FUNDS)])
    assert snap.cash_funds is not None
    assert snap.cash_funds.items[0].currency_code == "EUR"

    # PortfolioService
    transport.request.return_value = _tr([{"date": "2025-01-01", "value": 100.0}])
    assert (
        len(client.portfolio.get_value(PortfolioValueRequest(period=Period.YTD))) == 1
    )
    assert (
        len(client.portfolio.get_return(PortfolioReturnRequest(period=Period.YTD))) == 1
    )
    transport.request.return_value = _tr({"data": []})
    assert (
        client.portfolio.get_transactions_history(
            TransactionsHistoryRequest(
                from_date=date(2025, 1, 1), to_date=date(2025, 1, 2)
            )
        ).data
        == []
    )

    # OrdersService
    order = LimitOrder(
        buy_sell=Action.BUY,
        price=10.0,
        product_id=1,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    transport.request.return_value = _tr({"data": {"confirmationId": "c1"}})
    chk = client.orders.check(order)
    assert chk.confirmation_id == "c1"
    assert chk.checked_order.confirmation_id == "c1"
    assert chk.checked_order.to_payload() == order.to_payload()
    assert chk.response_datetime is not None
    transport.request.return_value = _tr({"data": {"orderId": "o1"}})
    assert client.orders.confirm(chk.checked_order).order_id == "o1"
    transport.request.return_value = _tr(b"", status_code=200)
    assert client.orders.update("o1", order) is True
    assert client.orders.delete("o1") is True
    transport.request.return_value = _tr({"data": []})
    assert (
        client.orders.get_history(
            OrdersHistoryRequest(from_date=date(2025, 1, 1), to_date=date(2025, 1, 2))
        ).data
        == []
    )

    # ProductsService
    transport.request.return_value = _tr({"offset": 0, "products": [], "total": 0})
    assert client.products.search(LookupRequest(search_text="AAPL")).total == 0
    # /productsearch/secure/v1/stocks omits `offset` in live responses
    transport.request.return_value = _tr({"products": [{"id": "331868"}], "total": 1})
    stocks_batch = client.products.search(StocksRequest(search_text="AAPL"))
    assert stocks_batch.offset == 0
    assert stocks_batch.total == 1
    transport.request.return_value = _tr({"data": {"1": {"name": "Apple"}}})
    assert client.products.get_info([1]).data[1].name == "Apple"
    transport.request.return_value = _tr({"values": {}})
    assert client.products.get_config() == {"values": {}}
    transport.request.return_value = _tr([{"name": "AAPL"}])
    assert (
        client.products.get_underlyings(UnderlyingsRequest(option_exchange_id=1))[
            0
        ].name
        == "AAPL"
    )

    # CompanyService
    transport.request.return_value = _tr({"data": {"isin": "US0378331005"}})
    assert client.company.get_profile("US0378331005").data == {"isin": "US0378331005"}
    assert client.company.get_ratios("US0378331005").data == {"isin": "US0378331005"}
    transport.request.return_value = _tr({"data": {"currency": "USD"}})
    assert client.company.get_financial_statements("US0378331005").currency == "USD"
    assert client.company.get_estimates_summaries("US0378331005").currency == "USD"

    # NewsService
    transport.request.return_value = _tr({"items": [], "offset": 0, "total": 0})
    assert (
        client.news.get_agenda(
            AgendaRequest(
                calendar_type=CalendarType.DIVIDEND_CALENDAR,
                start_date=datetime(2025, 1, 1),
                end_date=datetime(2025, 1, 2),
            )
        ).total
        == 0
    )
    transport.request.return_value = _tr(
        {"data": {"items": [], "offset": 0, "total": 0}}
    )
    assert (
        client.news.get_latest(LatestRequest(languages="en", limit=5, offset=0)).total
        == 0
    )
    assert (
        client.news.get_by_company(
            NewsRequest(isin="US0378331005", languages="en")
        ).total
        == 0
    )
    assert client.news.get_top_preview().total == 0

    # FavoritesService
    transport.request.return_value = _tr({"data": []})
    assert client.favorites.get().data == []
    transport.request.return_value = _tr({"data": 7})
    assert client.favorites.create("Watchlist") == 7
    transport.request.return_value = _tr(b"", status_code=200)
    assert client.favorites.rename(7, "Tech") is True
    assert client.favorites.move(7, 0) is True
    assert client.favorites.add_product(7, 331868) is True
    assert client.favorites.remove_product(7, 331868) is True
    assert client.favorites.delete(7) is True

    # NotesService
    transport.request.return_value = _tr({"data": []})
    assert client.notes.get(331868).data == []
    transport.request.return_value = _tr({"data": {"id": 9, "text": "hi"}})
    assert client.notes.create(NoteAddRequest(product_id=331868, text="hi")).id == 9
    assert client.notes.edit(NoteEditRequest(note_id=9, text="bye")).id == 9
    with pytest.raises(ValueError):
        NoteEditRequest(note_id=None, text="missing")  # type: ignore[arg-type]
    transport.request.return_value = _tr(b"", status_code=200)
    assert client.notes.delete(9) is True

    # SecuritiesLendingService
    transport.request.return_value = _tr(
        {"data": {"status": "ACTIVE", "isAvailable": True}}
    )
    assert client.securities_lending.get_status().data.is_available is True
    transport.request.side_effect = [
        _tr({"data": {"date": "2025-01-15"}}),
        _tr(
            {
                "data": [
                    {
                        "accrual": 0,
                        "initialAccrual": 0,
                        "revenueStatus": "Provisional",
                        "accrualCcy": "EUR",
                        "collateralValueCcy": "EUR",
                        "earningToDateCcy": "EUR",
                        "positions": [],
                    }
                ]
            }
        ),
    ]
    snapshot = client.securities_lending.get_report_snapshot()
    assert len(snapshot.data) == 1
    assert snapshot.data[0].positions == []
    assert snapshot.data[0].client_id is None
    assert transport.request.call_args.kwargs["params"] == {"date": "2025-01-15"}
    with pytest.raises(ValueError):
        client.securities_lending.get_report_snapshot("2025-13-45")
    with pytest.raises(TypeError):
        client.securities_lending.get_report_snapshot(
            datetime(2025, 1, 15, 10, 0)  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="at least one"):
        client.account.get_update([])
    with pytest.raises(ValueError, match="Duplicate"):
        client.account.get_update(
            [
                UpdateRequest(option=UpdateOption.PORTFOLIO),
                UpdateRequest(option=UpdateOption.PORTFOLIO),
            ]
        )


def test_standalone_company_logo_helpers(mocker):
    assert get_company_logo_url("US0378331005") == (f"{urls.COMPANY_LOGO}/US0378331005")
    session = Mock(spec=requests.Session)
    ok_res = _http_resp(200, b"<svg/>")
    ok_res.headers["Content-Type"] = "image/svg+xml; charset=utf-8"
    session.get.return_value = ok_res

    logo = get_company_logo("US0378331005", http_session=session, request_timeout=9)
    assert isinstance(logo, CompanyLogo)
    assert logo.content_type == "image/svg+xml"
    assert logo.extension == ".svg"
    session.close.assert_not_called()

    bad_ct = _http_resp(200, b"<html>err</html>")
    bad_ct.headers["Content-Type"] = "text/html"
    session.get.return_value = bad_ct
    with pytest.raises(DeGiroValidationError):
        get_company_logo("US0378331005", http_session=session)

    session.get.return_value = _http_resp(404, b"missing")
    with pytest.raises(DeGiroHTTPError):
        get_company_logo("US0378331005", http_session=session)

    owned = Mock(spec=requests.Session)
    owned.get.side_effect = requests.Timeout("slow")
    mocker.patch(
        "degiro_connector.trading.services.company.build_http_session",
        return_value=owned,
    )
    with pytest.raises(DeGiroTransportError):
        get_company_logo("US0378331005")
    owned.close.assert_called_once_with()


def test_company_logo_extension_mapping():
    svg = CompanyLogo(content=b"<svg/>", content_type="image/svg+xml")
    assert svg.extension == ".svg"
    png = CompanyLogo(content=b"\x89PNG", content_type="image/png")
    assert png.extension == ".png"


def test_underlyings_request_one_of_ignores_explicit_none():
    from pydantic import ValidationError

    req_future = UnderlyingsRequest(future_exchange_id=6, option_exchange_id=None)
    assert req_future.future_exchange_id == 6
    assert req_future.option_exchange_id is None

    req_option = UnderlyingsRequest(option_exchange_id=2, future_exchange_id=None)
    assert req_option.option_exchange_id == 2
    assert req_option.future_exchange_id is None

    with pytest.raises(ValidationError):
        UnderlyingsRequest(future_exchange_id=6, option_exchange_id=2)

    with pytest.raises(ValidationError):
        UnderlyingsRequest()

    with pytest.raises(ValidationError):
        UnderlyingsRequest(future_exchange_id=None, option_exchange_id=None)


def test_company_and_orders_quote_and_validate_path_segments():
    transport = Mock()
    client = TradingClient(
        TradingSession(session_id="SID", int_account=1),
        _transport=transport,
    )
    tricky = "../orders?x=1#frag;jsessionid=evil"
    encoded = "..%2Forders%3Fx%3D1%23frag%3Bjsessionid%3Devil"

    assert get_company_logo_url(tricky) == f"{urls.COMPANY_LOGO}/{encoded}"

    transport.request.return_value = _tr({"data": {}})
    client.company.get_profile(tricky)
    assert (
        transport.request.call_args.kwargs["url"] == f"{urls.COMPANY_PROFILE}/{encoded}"
    )

    client.company.get_ratios(tricky)
    assert (
        transport.request.call_args.kwargs["url"] == f"{urls.COMPANY_RATIOS}/{encoded}"
    )

    transport.request.return_value = _tr({"data": {"currency": "USD"}})
    client.company.get_financial_statements(tricky)
    assert (
        transport.request.call_args.kwargs["url"]
        == f"{urls.FINANCIAL_STATEMENTS}/{encoded}"
    )

    client.company.get_estimates_summaries(tricky)
    assert (
        transport.request.call_args.kwargs["url"]
        == f"{urls.ESTIMATES_SUMMARIES}/{encoded}"
    )

    order = LimitOrder(
        buy_sell=Action.BUY,
        price=10.0,
        product_id=1,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    from degiro_connector.trading.models.order import bind_checked_order

    transport.request.return_value = _tr({"data": {"orderId": "o1"}})
    client.orders.confirm(bind_checked_order(tricky, order))
    assert (
        transport.request.call_args.kwargs["url"] == f"{urls.ORDER_CONFIRM}/{encoded}"
    )

    transport.request.return_value = _tr(b"", status_code=200)
    client.orders.update(tricky, order)
    assert transport.request.call_args.kwargs["url"] == f"{urls.ORDER_UPDATE}/{encoded}"

    client.orders.delete(tricky)
    assert transport.request.call_args.kwargs["url"] == f"{urls.ORDER_DELETE}/{encoded}"

    transport.request.reset_mock()
    for empty in ("", "   "):
        with pytest.raises(ValueError):
            get_company_logo_url(empty)
        with pytest.raises(ValueError):
            client.company.get_profile(empty)
        with pytest.raises(ValueError):
            bind_checked_order(empty, order)
        with pytest.raises(ValueError):
            client.orders.update(empty, order)
        with pytest.raises(ValueError):
            client.orders.delete(empty)
    transport.request.assert_not_called()


def test_unit6_service_edge_cases():
    transport = Mock()
    client = TradingClient(
        TradingSession(session_id="SID", int_account=1),
        _transport=transport,
    )

    # future_exchange_id=0 must route to FUTURES_UNDERLYINGS, not OPTIONS_UNDERLYINGS
    transport.request.return_value = _tr([{"name": "ES"}])
    client.products.get_underlyings(UnderlyingsRequest(future_exchange_id=0))
    assert transport.request.call_args.kwargs["url"] == urls.FUTURES_UNDERLYINGS

    # Unknown product search request raises TypeError, not KeyError
    with pytest.raises(TypeError, match="Unsupported product search"):
        client.products.search(object())  # type: ignore[arg-type]

    # 204 No Content returns True for boolean mutation methods
    transport.request.return_value = _tr(b"", status_code=204)
    assert client.orders.delete("o1") is True
    assert client.favorites.delete(7) is True
    assert client.notes.delete(9) is True

    # Non-iterable section value in get_update raises DeGiroValidationError
    transport.request.return_value = _tr({"portfolio": {"lastUpdated": 1, "value": 42}})
    with pytest.raises(DeGiroValidationError):
        client.account.get_update([UpdateRequest(option=UpdateOption.PORTFOLIO)])


def test_unit7_model_invariants_and_snapshot_null_last_updated():
    from datetime import timedelta, timezone

    from pydantic import ValidationError

    from degiro_connector.trading.models.account import AccountSnapshot

    # Date-range ordering enforced
    with pytest.raises(ValidationError):
        OverviewRequest(from_date=date(2025, 2, 1), to_date=date(2025, 1, 1))
    with pytest.raises(ValidationError):
        AgendaRequest(
            calendar_type=CalendarType.DIVIDEND_CALENDAR,
            start_date=datetime(2025, 2, 1),
            end_date=datetime(2025, 1, 1),
        )

    # Aware AgendaRequest datetimes converted to UTC before formatting 'Z'
    tz_plus2 = timezone(timedelta(hours=2))
    agenda_req = AgendaRequest(
        calendar_type=CalendarType.DIVIDEND_CALENDAR,
        start_date=datetime(2025, 1, 1, 12, 0, tzinfo=tz_plus2),
        end_date=datetime(2025, 1, 1, 14, 0, tzinfo=tz_plus2),
    )
    dumped = agenda_req.model_dump(by_alias=True, mode="json")
    assert dumped["startDate"] == "2025-01-01T10:00:00Z"
    assert dumped["endDate"] == "2025-01-01T12:00:00Z"

    # Outgoing order requests reject non-positive size/price and UNKNOWN time types
    with pytest.raises(ValidationError):
        LimitOrder(
            buy_sell=Action.BUY,
            price=0.0,
            product_id=1,
            size=1,
            time_type=TimeType.GOOD_TILL_DAY,
        )
    with pytest.raises(ValidationError):
        MarketOrder(
            buy_sell=Action.BUY,
            product_id=1,
            size=-1,
            time_type=TimeType.GOOD_TILL_DAY,
        )
    with pytest.raises(ValidationError):
        MarketOrder(
            buy_sell=Action.BUY,
            product_id=1,
            size=1,
            time_type=TimeType.UNKNOWN_0,
        )

    # AccountSnapshot handles explicit lastUpdated: None
    snap = AccountSnapshot.from_raw(
        {
            "portfolio": {"lastUpdated": None, "value": []},
            "totalPortfolio": {"lastUpdated": None, "value": []},
        }
    )
    assert snap.portfolio is not None and snap.portfolio.last_updated == 0
    assert snap.total_portfolio is not None and snap.total_portfolio.last_updated == 0


def test_managed_client_from_credentials_and_cleanup(mocker):
    creds = Credentials(username="alice", password="pw", int_account=7)

    # 1. Happy path uses an isolated ephemeral http_session for retry reauth
    owned_http = Mock(spec=requests.Session)
    owned_http.headers = {}
    owned_http.cookies = requests.cookies.RequestsCookieJar()
    owned_http.post.return_value = _http_resp(
        200, json.dumps({"sessionId": "SID-1"}).encode()
    )
    owned_http.request.side_effect = [
        _http_resp(401, b"expired"),
        _http_resp(200, b'{"data": {"ok": true}}'),
    ]
    reauth_http = Mock(spec=requests.Session)
    reauth_http.headers = {}
    reauth_http.cookies = requests.cookies.RequestsCookieJar()
    reauth_http.post.return_value = _http_resp(
        200, json.dumps({"sessionId": "SID-2"}).encode()
    )
    reauth_http.__enter__ = Mock(return_value=reauth_http)
    reauth_http.__exit__ = Mock(return_value=False)
    mocker.patch(
        "degiro_connector.trading.managed_client.build_http_session",
        side_effect=[owned_http, reauth_http],
    )
    with ManagedTradingClient.from_credentials(creds) as client:
        assert client.account.get_config() == {"ok": True}
    assert owned_http.post.call_count == 1
    assert reauth_http.post.call_count == 1
    reauth_http.__exit__.assert_called_once()
    assert (
        owned_http.request.call_args_list[0].kwargs["headers"]["cookie"]
        == "JSESSIONID=SID-1"
    )
    assert (
        owned_http.request.call_args_list[1].kwargs["headers"]["cookie"]
        == "JSESSIONID=SID-2"
    )
    owned_http.close.assert_called_once_with()

    # 2. Owned http_session closed if initial auth fails
    failing_http = Mock(spec=requests.Session)
    failing_http.headers = {}
    failing_http.cookies = requests.cookies.RequestsCookieJar()
    failing_http.post.side_effect = requests.ConnectionError("down")
    mocker.patch(
        "degiro_connector.trading.managed_client.build_http_session",
        side_effect=[failing_http],
    )
    with pytest.raises(DeGiroTransportError):
        ManagedTradingClient.from_credentials(creds)
    failing_http.close.assert_called_once_with()

    # 3. External http_session is never closed on failure or close()
    ext_http = Mock(spec=requests.Session)
    ext_http.headers = {}
    ext_http.cookies = requests.cookies.RequestsCookieJar()
    ext_http.post.return_value = _http_resp(
        200, json.dumps({"sessionId": "SID-EXT"}).encode()
    )
    with ManagedTradingClient.from_credentials(creds, http_session=ext_http):
        pass
    ext_http.close.assert_not_called()

    # 4. Rejects single-use 2FA credentials eagerly without issuing HTTP requests
    for bad_creds in (
        Credentials(username="alice", password="pw", one_time_password="123456"),
        Credentials(username="alice", password="pw", in_app_token="tok-1"),
    ):
        untouched_http = Mock(spec=requests.Session)
        with pytest.raises(ValueError, match="single-use"):
            ManagedTradingClient.from_credentials(
                bad_creds,
                http_session=untouched_http,
            )
        untouched_http.post.assert_not_called()


def test_retry_uses_a_session_installed_while_the_request_was_in_flight():
    from degiro_connector.trading.managed_client import RetryingTransport
    from degiro_connector.trading.operations import Operation
    from degiro_connector.trading.transport import TradingTransport

    http = Mock(spec=requests.Session)
    http.headers = {}
    http.cookies = requests.cookies.RequestsCookieJar()
    reauthenticate = Mock(side_effect=AssertionError("must not log in again"))
    inner = TradingTransport(
        TradingSession(session_id="S1", int_account=7), http_session=http
    )
    responses = iter(
        [_http_resp(401, b"s1-expired"), _http_resp(200, b'{"data": {"ok": true}}')]
    )

    def _send(**_kwargs: Any) -> Any:
        # Another thread refreshes the session before the first reply arrives.
        inner.trading_session = TradingSession(session_id="S2", int_account=7)
        return next(responses)

    http.request.side_effect = _send
    response = RetryingTransport(inner, reauthenticate=reauthenticate).request(
        "GET",
        "https://example.test/config",
        operation=Operation.ACCOUNT_GET_CONFIG,
        auth=AuthMode.COOKIE,
    )
    assert response.json() == {"data": {"ok": True}}
    cookies = [c.kwargs["headers"]["cookie"] for c in http.request.call_args_list]
    assert cookies == ["JSESSIONID=S1", "JSESSIONID=S2"]


def test_unit4_domain_model_invariants():
    from pydantic import ValidationError

    from degiro_connector.trading.models.account import Report
    from degiro_connector.trading.models.agenda import CalendarType
    from degiro_connector.trading.models.note import NoteItem

    # 1. NoteItem parses DEGIRO camelCase fields instead of silently dropping them
    note = NoteItem.model_validate(
        {
            "id": 9,
            "productId": 331972,
            "text": "hello",
            "stampCreated": "2026-01-01T10:00:00Z",
            "stampModified": "2026-01-02T12:00:00Z",
        }
    )
    assert note.product_id == 331972
    assert note.stamp_created is not None
    assert note.stamp_modified is not None

    # 2. OrderRequest rejects non-finite floats and non-positive product_id
    with pytest.raises(ValidationError):
        LimitOrder(
            buy_sell=Action.BUY,
            price=float("inf"),
            product_id=1,
            size=1,
            time_type=TimeType.GOOD_TILL_DAY,
        )
    with pytest.raises(ValidationError):
        LimitOrder(
            buy_sell=Action.BUY,
            price=10.0,
            product_id=1,
            size=float("inf"),
            time_type=TimeType.GOOD_TILL_DAY,
        )
    with pytest.raises(ValidationError):
        LimitOrder(
            buy_sell=Action.BUY,
            price=10.0,
            product_id=0,
            size=1,
            time_type=TimeType.GOOD_TILL_DAY,
        )

    # 3. AgendaRequest rejects inverted range even when mixing naive and aware datetimes
    with pytest.raises(ValidationError):
        AgendaRequest(
            calendar_type=CalendarType.EARNINGS_CALENDAR,
            start_date=datetime(2026, 12, 31, 0, 0),
            end_date=datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc),
        )

    # 4. Report rejects contradictory (format, content) pairs
    with pytest.raises(ValidationError):
        Report(content="not-bytes", format=Format.PDF)
    with pytest.raises(ValidationError):
        Report(content=b"bytes", format=Format.CSV)

    # 5. AccountSnapshot.from_raw rejects malformed sections, rows, and cells
    with pytest.raises(TypeError):
        AccountSnapshot.from_raw({"portfolio": "not-a-dict"})
    with pytest.raises(TypeError):
        AccountSnapshot.from_raw({"totalPortfolio": {"value": "not-a-list"}})
    with pytest.raises(TypeError):
        AccountSnapshot.from_raw({"portfolio": {"value": ["garbage"]}})
    with pytest.raises(TypeError):
        AccountSnapshot.from_raw({"totalPortfolio": {"value": [{"missing_name": 1}]}})


def test_services_wrap_malformed_json_as_validation_error():
    transport = Mock()
    transport.request.return_value = _tr(b"{not-valid-json")
    client = TradingClient(
        TradingSession(session_id="SID", int_account=1),
        _transport=transport,
    )
    order = LimitOrder(
        buy_sell=Action.BUY,
        price=10.0,
        product_id=1,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    calls = [
        lambda: client.account.get_config(),
        lambda: client.account.get_client_details(),
        lambda: client.account.get_info(),
        lambda: client.account.get_overview(
            OverviewRequest(from_date=date(2025, 1, 1), to_date=date(2025, 1, 2))
        ),
        lambda: client.account.get_upcoming_payments(),
        lambda: client.portfolio.get_value(PortfolioValueRequest(period=Period.YTD)),
        lambda: client.portfolio.get_return(PortfolioReturnRequest(period=Period.YTD)),
        lambda: client.portfolio.get_transactions_history(
            TransactionsHistoryRequest(
                from_date=date(2025, 1, 1), to_date=date(2025, 1, 2)
            )
        ),
        lambda: client.orders.check(order),
        lambda: client.orders.confirm(bind_checked_order("c1", order)),
        lambda: client.orders.get_history(
            OrdersHistoryRequest(from_date=date(2025, 1, 1), to_date=date(2025, 1, 2))
        ),
        lambda: client.products.search(LookupRequest(search_text="AAPL")),
        lambda: client.products.get_info([1]),
        lambda: client.products.get_config(),
        lambda: client.products.get_underlyings(
            UnderlyingsRequest(option_exchange_id=1)
        ),
        lambda: client.company.get_profile("US0378331005"),
        lambda: client.company.get_ratios("US0378331005"),
        lambda: client.company.get_financial_statements("US0378331005"),
        lambda: client.company.get_estimates_summaries("US0378331005"),
        lambda: client.news.get_agenda(
            AgendaRequest(
                calendar_type=CalendarType.DIVIDEND_CALENDAR,
                start_date=datetime(2025, 1, 1),
                end_date=datetime(2025, 1, 2),
            )
        ),
        lambda: client.news.get_latest(
            LatestRequest(languages="en", limit=5, offset=0)
        ),
        lambda: client.news.get_by_company(
            NewsRequest(isin="US0378331005", languages="en")
        ),
        lambda: client.news.get_top_preview(),
        lambda: client.favorites.get(),
        lambda: client.favorites.create("Tech"),
        lambda: client.notes.get(1),
        lambda: client.notes.create(NoteAddRequest(product_id=1, text="x")),
        lambda: client.notes.edit(NoteEditRequest(note_id=1, text="x")),
        lambda: client.securities_lending.get_status(),
        lambda: client.securities_lending.get_report_date(),
        lambda: client.securities_lending.get_report_snapshot("2025-01-15"),
    ]
    for fn in calls:
        with pytest.raises(DeGiroValidationError):
            fn()


def test_history_keeps_fractional_sizes_and_unknown_order_types():
    def order(size: float, order_type_id: int, time_type_id: int) -> dict[str, Any]:
        return {
            "buysell": "B",
            "created": "2026-01-02T10:00:00+01:00",
            "last": "2026-01-02T10:00:00+01:00",
            "active": False,
            "price": 10.0,
            "stopPrice": 0.0,
            "productId": 1,
            "size": size,
            "currentTradedSize": size,
            "totalTradedSize": size,
            "orderTypeId": order_type_id,
            "orderTimeTypeId": time_type_id,
            "status": "CONFIRMED",
            "type": "CREATE",
        }

    history = History.model_validate({"data": [order(2, 0, 1), order(0.5, 13, 9)]})
    usual, unusual = history.data

    assert usual.order_type_id is OrderType.LIMIT
    assert usual.order_time_type_id is TimeType.GOOD_TILL_DAY
    assert (unusual.order_type_id, unusual.order_time_type_id) == (13, 9)
    assert unusual.size == unusual.current_traded_size == 0.5
    assert unusual.total_traded_size == 0.5

    # Whole sizes are still written as 2, not 2.0.
    dumped = json.loads(history.model_dump_json())["data"]
    assert [repr(row["size"]) for row in dumped] == ["2", "0.5"]
    assert [row["order_type_id"] for row in dumped] == [0, 13]

    transactions = TransactionsHistory.model_validate(
        {"data": [{"id": 1, "quantity": 0.5}, {"id": 2, "quantity": -3}]}
    )
    assert [repr(item.quantity) for item in transactions.data] == ["0.5", "-3"]


@pytest.mark.parametrize("data", [{}, {"cashMovements": None}])
def test_overview_without_movements_is_an_empty_list(data):
    assert AccountOverview.model_validate(data).cash_movements == []


@pytest.mark.parametrize(
    "payload",
    [
        {"totalPortfolio": {"lastUpdated": "not-an-int", "value": []}},
        {"transactions": {"lastUpdated": True, "value": []}},
        {"alerts": {"lastUpdated": 1.5, "value": []}},
        {"portfolio": {"lastUpdated": True, "value": []}},
    ],
)
def test_account_get_update_rejects_invalid_last_updated_as_validation_error(payload):
    from degiro_connector.trading.models.account import UpdateOption, UpdateRequest

    transport = Mock()
    transport.request.return_value = _tr(payload)
    client = TradingClient(
        trading_session=TradingSession(session_id="SID", int_account=1),
        _transport=transport,
    )
    with pytest.raises(DeGiroValidationError):
        client.account.get_update([UpdateRequest(option=UpdateOption.PORTFOLIO)])


def test_orders_check_rejects_blank_confirmation_id_and_accepts_checked_order():
    from degiro_connector.trading.models.order import (
        Action,
        LimitOrder,
        bind_checked_order,
    )

    order = LimitOrder(
        buy_sell=Action.BUY,
        product_id=1,
        size=1,
        price=10.0,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    transport = Mock()
    transport.request.return_value = _tr({"data": {"confirmationId": "   "}})
    client = TradingClient(
        trading_session=TradingSession(session_id="SID", int_account=1),
        _transport=transport,
    )
    with pytest.raises(DeGiroValidationError):
        client.orders.check(order)

    checked_first = bind_checked_order("C-1", order)
    checked_second = bind_checked_order("C-2", checked_first)
    assert checked_second.confirmation_id == "C-2"

    transport.request.return_value = _tr({"data": {"confirmationId": "C-3"}})
    res = client.orders.check(checked_first)
    assert res.checked_order.confirmation_id == "C-3"


def test_unit9_medium_model_and_service_hardening(mocker):
    from pydantic import ValidationError

    from degiro_connector.trading.models.account import Format, ReportRequest
    from degiro_connector.trading.models.agenda import AgendaRequest, CalendarType
    from degiro_connector.trading.models.company_logo import CompanyLogo
    from degiro_connector.trading.models.order import HistoryItem
    from degiro_connector.trading.models.securities_lending import (
        SecuritiesLendingReportSnapshotItem,
    )
    from degiro_connector.trading.services.company import get_company_logo

    now = datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc)
    with pytest.raises(ValidationError):
        AgendaRequest(
            calendar_type=CalendarType.EARNINGS_CALENDAR,
            start_date=now,
            end_date=now,
            limit=0,
        )
    with pytest.raises(ValidationError):
        AgendaRequest(
            calendar_type=CalendarType.EARNINGS_CALENDAR,
            start_date=now,
            end_date=now,
            offset=-1,
        )

    transport = Mock()
    client = TradingClient(
        trading_session=TradingSession(session_id="SID", int_account=1),
        _transport=transport,
    )
    with pytest.raises(ValueError, match="product_ids"):
        client.products.get_info([])

    transport.request.return_value = TransportResponse(
        content=b"<html>err</html>",
        headers={"content-type": "text/html; charset=utf-8"},
        status_code=200,
        response_datetime=now,
        request_duration=timedelta(milliseconds=5),
    )
    with pytest.raises(DeGiroValidationError):
        client.account.get_account_report(
            ReportRequest(
                country="FR",
                lang="fr",
                from_date=now.date(),
                to_date=now.date(),
                format=Format.PDF,
            )
        )

    # ProductBatch uses TransportResponse.response_datetime
    transport.request.return_value = TransportResponse(
        content=b'{"offset": 0, "total": 0, "products": []}',
        headers={},
        status_code=200,
        response_datetime=now,
        request_duration=timedelta(milliseconds=5),
    )
    batch = client.products.search(LookupRequest(search_text="aapl", limit=1, offset=0))
    assert batch.response_datetime == now

    # Nullable price/stop_price on HistoryItem & ccy on lending snapshot item
    item = HistoryItem.model_validate(
        {
            "buysell": "B",
            "created": now,
            "last": now,
            "active": False,
            "productId": 1,
            "size": 1,
            "currentTradedSize": 1,
            "totalTradedSize": 1,
            "orderTypeId": 1,
            "orderTimeTypeId": 1,
            "status": "CONFIRMED",
            "type": "CREATE",
        }
    )
    assert item.price is None and item.stop_price is None
    snap_item = SecuritiesLendingReportSnapshotItem.model_validate(
        {"accrual": 0.0, "accrualCcy": "EUR", "initialAccrual": 0.0}
    )
    assert snap_item.collateral_value_ccy is None

    # Logo deterministic extensions, empty-body rejection, and redacted transport error
    assert CompanyLogo(content=b"x", content_type="image/jpeg").extension == ".jpg"
    assert CompanyLogo(content=b"x", content_type="image/webp").extension == ".webp"

    sess = Mock(spec=requests.Session)
    sess.headers = {}
    empty_resp = _http_resp(200, b"")
    empty_resp.headers["Content-Type"] = "image/png"
    sess.get.return_value = empty_resp
    with pytest.raises(DeGiroValidationError, match="empty"):
        get_company_logo("US0378331005", http_session=sess)

    req_obj = requests.Request("GET", "https://example.test/logo").prepare()
    sess.get.side_effect = requests.ConnectionError("boom", request=req_obj)
    with pytest.raises(DeGiroTransportError) as logo_err:
        get_company_logo("US0378331005", http_session=sess)
    assert logo_err.value.cause.request is None
    assert logo_err.value.__context__ is None


def test_get_company_logo_rejects_3xx_and_decodes_utf8_error_text():
    sess = Mock(spec=requests.Session)
    sess.headers = {}

    redir = _http_resp(304, b"")
    sess.get.return_value = redir
    with pytest.raises(DeGiroHTTPError) as redir_exc:
        get_company_logo("US0378331005", http_session=sess)
    assert redir_exc.value.status_code == 304

    utf8_err = _http_resp(200, b"caf\xc3\xa9")
    utf8_err.headers["Content-Type"] = "text/plain"
    sess.get.return_value = utf8_err
    with pytest.raises(DeGiroValidationError) as ct_exc:
        get_company_logo("US0378331005", http_session=sess)
    assert ct_exc.value.raw_data == "café"


def test_trading_transport_concurrent_cookie_jar_swap_is_safe():
    import threading

    from degiro_connector.trading.transport import TradingTransport

    http_session = requests.Session()
    http_session.cookies.set("JSESSIONID", "INIT", domain="trader.degiro.nl", path="/")
    http_session.cookies.set("keep", "value", domain="other.example.com", path="/")
    transport = TradingTransport(
        TradingSession(session_id="S-0", int_account=7),
        http_session=http_session,
    )
    errors: list[BaseException] = []

    def swapper() -> None:
        try:
            for i in range(1, 200):
                http_session.cookies.set(
                    "JSESSIONID",
                    f"OLD-{i}",
                    domain="trader.degiro.nl",
                    path="/",
                )
                transport.trading_session = TradingSession(
                    session_id=f"S-{i}", int_account=7
                )
        except BaseException as exc:
            errors.append(exc)

    def mutator() -> None:
        try:
            for i in range(200):
                http_session.cookies.set(
                    "JSESSIONID",
                    f"NEW-{i}",
                    domain="trader.degiro.nl",
                    path="/",
                )
                _ = list(http_session.cookies)
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=swapper)
    t2 = threading.Thread(target=mutator)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert errors == []
    transport.trading_session = TradingSession(session_id="FINAL", int_account=7)
    assert http_session.cookies.get("JSESSIONID", domain="trader.degiro.nl") is None
    assert http_session.cookies.get("keep", domain="other.example.com") == "value"
    http_session.close()


def test_managed_client_external_http_session_reauths_on_401_without_closing():
    creds = Credentials(username="alice", password="pw", int_account=7)
    ext_http = Mock(spec=requests.Session)
    ext_http.headers = {}
    ext_http.cookies = requests.cookies.RequestsCookieJar()
    ext_http.post.side_effect = [
        _http_resp(200, json.dumps({"sessionId": "SID-EXT-1"}).encode()),
        _http_resp(200, json.dumps({"sessionId": "SID-EXT-2"}).encode()),
    ]
    ext_http.request.side_effect = [
        _http_resp(401, b"expired"),
        _http_resp(200, b'{"data": {"ok": true}}'),
    ]

    with ManagedTradingClient.from_credentials(creds, http_session=ext_http) as client:
        assert client.account.get_config() == {"ok": True}

    assert ext_http.post.call_count == 2
    assert (
        ext_http.request.call_args_list[0].kwargs["headers"]["cookie"]
        == "JSESSIONID=SID-EXT-1"
    )
    assert (
        ext_http.request.call_args_list[1].kwargs["headers"]["cookie"]
        == "JSESSIONID=SID-EXT-2"
    )
    ext_http.close.assert_not_called()


def test_trading_request_response_and_service_id_boundaries():
    from pydantic import ValidationError

    from degiro_connector.trading.models.account import (
        ReportRequest,
        UpcomingPayments,
        UpdateOption,
        UpdateRequest,
    )
    from degiro_connector.trading.models.favorite import (
        FavoriteBatch,
        FavoriteName,
        FavoritePosition,
    )
    from degiro_connector.trading.models.news import (
        LatestNews,
        LatestRequest,
        NewsBatch,
        NewsRequest,
        TopNewsPreview,
    )
    from degiro_connector.trading.models.note import (
        NoteAddRequest,
        NoteBatch,
        NoteEditRequest,
    )
    from degiro_connector.trading.models.order import bind_checked_order
    from degiro_connector.trading.services.favorites import FavoritesService
    from degiro_connector.trading.services.notes import NotesService
    from degiro_connector.trading.services.products import ProductsService

    upd = UpdateRequest.model_validate({"option": "portfolio", "lastUpdated": 5})
    assert upd.option is UpdateOption.PORTFOLIO
    assert upd.last_updated == 5

    for bad_upd in (-1, True):
        with pytest.raises(ValidationError):
            UpdateRequest(option=UpdateOption.PORTFOLIO, last_updated=bad_upd)

    with pytest.raises(ValidationError):
        ReportRequest(
            country="",
            lang="en",
            from_date=date(2026, 1, 1),
            to_date=date(2026, 1, 2),
        )
    with pytest.raises(ValidationError):
        ReportRequest(
            country="NL",
            lang="   ",
            from_date=date(2026, 1, 1),
            to_date=date(2026, 1, 2),
        )

    with pytest.raises(ValidationError):
        FavoriteName(name="   ")
    with pytest.raises(ValidationError):
        FavoritePosition(position=-1, list_id=1)
    with pytest.raises(ValidationError):
        FavoritePosition(position=0, list_id=0)
    with pytest.raises(ValidationError):
        FavoritePosition(position=True, list_id=1)

    with pytest.raises(ValidationError):
        NoteAddRequest(product_id=0, text="x")
    with pytest.raises(ValidationError):
        NoteEditRequest(note_id=-1, text="x")

    with pytest.raises(ValidationError):
        NewsRequest(isin="  ", languages="en")
    with pytest.raises(ValidationError):
        LatestRequest(languages="  ", limit=5, offset=0)

    with pytest.raises(TypeError, match="Unsupported order type"):
        bind_checked_order("cid", object())  # type: ignore[arg-type]

    transport = Mock()
    fav = FavoritesService(transport)
    notes = NotesService(transport)
    prods = ProductsService(transport)
    for bad_id in (0, -1, True):
        with pytest.raises(ValueError):
            fav.rename(bad_id, "list")
        with pytest.raises(ValueError):
            fav.delete(bad_id)
        with pytest.raises(ValueError):
            fav.add_product(1, bad_id)
        with pytest.raises(ValueError):
            fav.remove_product(bad_id, 1)
        with pytest.raises(ValueError):
            notes.delete(bad_id)
        with pytest.raises(ValueError):
            notes.get(bad_id)
        with pytest.raises(ValueError):
            prods.get_info([bad_id])
    with pytest.raises(ValueError):
        notes.get("   ")
    transport.request.assert_not_called()

    for model_cls, bad_payload in (
        (NewsBatch, {"items": [], "offset": 0, "total": float("nan")}),
        (TopNewsPreview, {"items": [], "offset": 0, "total": float("inf")}),
        (LatestNews, {"items": [], "offset": 0, "total": float("nan")}),
        (UpcomingPayments, {"data": [{"amount": float("nan")}]}),
        (FavoriteBatch, {"data": [{"id": float("nan")}]}),
        (NoteBatch, {"data": [{"id": float("nan")}]}),
    ):
        with pytest.raises(ValidationError):
            model_cls.model_validate(bad_payload)


def test_trading_mutation_survivor_edge_cases():
    from degiro_connector.trading.models.account import AccountSnapshot
    from degiro_connector.trading.models.news import PreviewRequest
    from degiro_connector.trading.models.portfolio import Period
    from degiro_connector.trading.services.news import NewsService
    from degiro_connector.trading.services.securities_lending import (
        SecuritiesLendingService,
    )

    # Period._missing_ aliases
    assert Period("1M") is Period.ONE_MONTH
    assert Period("3M") is Period.THREE_MONTHS
    assert Period("1Y") is Period.ONE_YEAR
    with pytest.raises(ValueError):
        Period("UNKNOWN")

    # AccountSnapshot historicalOrders & alerts sections
    snap = AccountSnapshot.from_raw(
        {
            "historicalOrders": {"lastUpdated": "42", "value": []},
            "alerts": {"lastUpdated": 5, "value": [{"id": "a1"}]},
        }
    )
    assert snap.historical_orders is not None
    assert snap.historical_orders.last_updated == 42
    assert snap.alerts is not None
    assert snap.alerts.items == [{"id": "a1"}]

    # Logo octet-stream & missing Content-Type -> .bin
    sess = Mock(spec=requests.Session)
    sess.headers = {}
    octet_resp = _http_resp(200, b"\x89PNG")
    octet_resp.headers["Content-Type"] = "application/octet-stream"
    sess.get.return_value = octet_resp
    logo = get_company_logo("US0378331005", http_session=sess)
    assert logo.extension == ".bin"

    no_ct_resp = _http_resp(200, b"data")
    no_ct_resp.headers.pop("Content-Type", None)
    sess.get.return_value = no_ct_resp
    assert get_company_logo("US0378331005", http_session=sess).extension == ".bin"

    # SecuritiesLendingService date object & bad string
    transport = Mock()
    transport.request.return_value = _tr({"data": []})
    sl = SecuritiesLendingService(transport)
    sl.get_report_snapshot(date(2026, 1, 15))
    assert transport.request.called
    with pytest.raises(ValueError):
        sl.get_report_snapshot("2026/01/15")

    # NewsService.get_top_preview with request and product_list
    transport.request.reset_mock()
    transport.request.return_value = _tr(
        {"data": {"offset": 0, "items": [], "total": 0}}
    )
    NewsService(transport).get_top_preview(
        PreviewRequest(limit=5), product_list=[331868]
    )
    assert transport.request.call_args.kwargs["params"]["limit"] == 5
    assert transport.request.call_args.kwargs["json_body"] == [331868]


def test_managed_client_closes_its_session_if_it_cannot_be_built(mocker):
    http = Mock(spec=requests.Session)
    mocker.patch(
        "degiro_connector.trading.managed_client.build_http_session", return_value=http
    )
    mocker.patch(
        "degiro_connector.trading.client.authenticate",
        return_value=TradingSession(session_id="S", int_account=1),
    )
    with pytest.raises(TypeError, match="Operation"):
        ManagedTradingClient.from_credentials(
            Credentials(username="alice", password="pw"),
            allowed_operations=["orders.confirm"],  # type: ignore[list-item]
        )
    http.close.assert_called()
