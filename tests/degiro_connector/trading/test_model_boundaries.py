"""Illegal requests and orders cannot be built, and odd responses are not misread."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import json
from typing import Any
from unittest.mock import Mock

from pydantic import BaseModel, ValidationError
import pytest
import requests

from degiro_connector.core.exceptions import DeGiroValidationError
from degiro_connector.trading import TradingClient, TradingSession, urls
from degiro_connector.trading.models.account import (
    AccountOverview,
    AccountSnapshot,
    Format,
    ReportRequest,
    UpcomingPayments,
    UpdateRequest,
)
from degiro_connector.trading.models.agenda import Agenda, AgendaRequest
from degiro_connector.trading.models.company import CompanyProfile, CompanyRatios
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.favorite import (
    FavoriteBatch,
    FavoriteName,
    FavoritePosition,
)
from degiro_connector.trading.models.news import (
    LatestRequest,
    NewsRequest,
    PreviewRequest,
)
from degiro_connector.trading.models.note import (
    NoteAddRequest,
    NoteBatch,
    NoteEditRequest,
)
from degiro_connector.trading.models.order import (
    CheckedLimitOrder,
    History,
    LimitOrder,
    MarketOrder,
    StopLimitOrder,
    StopLossOrder,
    bind_checked_order,
)
from degiro_connector.trading.models.product_search import (
    BondsRequest,
    LookupRequest,
    StocksRequest,
    UnderlyingsRequest,
)
from degiro_connector.trading.models.securities_lending import (
    SecuritiesLendingReportSnapshot,
)
from degiro_connector.trading.models.transaction import TransactionsHistory

pytestmark = pytest.mark.trading

ORDER: dict[str, Any] = {"buy_sell": "BUY", "product_id": 1, "size": 1, "time_type": 1}
DATES: dict[str, Any] = {"from_date": "2026-01-01", "to_date": "2026-01-02"}
AGENDA: dict[str, Any] = {
    "calendar_type": "DividendCalendar",
    "start_date": datetime(2026, 1, 1),
    "end_date": datetime(2026, 1, 2),
}
BONDS: dict[str, Any] = {
    "search_text": "x",
    "offset": 0,
    "limit": 1,
    "require_total": True,
    "sort_columns": "name",
    "sort_types": "asc",
    "bond_issuer_type_id": 0,
    "bond_exchange_id": 0,
}


def _client(
    content: bytes, content_type: str | None = "application/json"
) -> tuple[TradingClient, Mock]:
    response = requests.Response()
    response.status_code = 200
    response._content = content
    if content_type is not None:
        response.headers["Content-Type"] = content_type
    http_session = Mock(spec=requests.Session, headers={})
    http_session.request.return_value = response
    session = TradingSession(session_id="SID", int_account=1)
    return TradingClient(session, http_session=http_session), http_session


@pytest.mark.parametrize("field", ["size", "price", "buy_sell", "confirmation_id"])
def test_checked_order_cannot_change_after_the_check(field: str) -> None:
    checked = bind_checked_order("C-1", LimitOrder(**ORDER, price=10))
    with pytest.raises(ValidationError, match="frozen"):
        setattr(checked, field, "SELL" if field == "buy_sell" else 99)
    with pytest.raises(ValidationError, match="extra_forbidden"):
        CheckedLimitOrder.model_validate(
            {**ORDER, "price": 10, "confirmation_id": "C-1", "typo": 1}
        )


@pytest.mark.parametrize(
    ("model", "valid", "field"),
    [
        *((LimitOrder, {**ORDER, "price": 1}, f) for f in ("product_id", "size")),
        *((LimitOrder, {**ORDER, "price": 1}, f) for f in ("price", "time_type")),
        (LimitOrder, {**ORDER, "price": 1}, "order_type"),
        (MarketOrder, ORDER, "order_type"),
        (StopLimitOrder, {**ORDER, "price": 1, "stop_price": 1}, "price"),
        (StopLimitOrder, {**ORDER, "price": 1, "stop_price": 1}, "stop_price"),
        (StopLimitOrder, {**ORDER, "price": 1, "stop_price": 1}, "order_type"),
        (StopLossOrder, {**ORDER, "stop_price": 1}, "stop_price"),
        *((AgendaRequest, AGENDA, f) for f in ("limit", "offset")),
        *(
            (NewsRequest, {"isin": "X", "languages": "en"}, f)
            for f in ("limit", "offset")
        ),
        *(
            (LatestRequest, {"languages": "en", "limit": 1, "offset": 0}, f)
            for f in ("limit", "offset")
        ),
        (PreviewRequest, {}, "limit"),
        *(
            (BondsRequest, BONDS, f)
            for f in ("limit", "offset", "bond_issuer_type_id", "bond_exchange_id")
        ),
        *(
            (LookupRequest, {"search_text": "x"}, f)
            for f in ("limit", "offset", "product_type_id")
        ),
        *(
            (StocksRequest, {}, f)
            for f in ("limit", "offset", "index_id", "exchange_id", "stock_country_id")
        ),
        (UnderlyingsRequest, {}, "option_exchange_id"),
        (Credentials, {"username": "a", "password": "p"}, "int_account"),
        (UpdateRequest, {"option": "orders"}, "last_updated"),
        (FavoritePosition, {"position": 1, "list_id": 1}, "position"),
        (FavoritePosition, {"position": 1, "list_id": 1}, "list_id"),
        (NoteAddRequest, {"product_id": 1, "text": "t"}, "product_id"),
        (NoteEditRequest, {"note_id": 1, "text": "t"}, "note_id"),
    ],
)
def test_numbers_reject_bool(
    model: type[BaseModel], valid: dict[str, Any], field: str
) -> None:
    for flag in (True, False):
        with pytest.raises(ValidationError, match="not a bool"):
            model.model_validate({**valid, field: flag})


@pytest.mark.parametrize(
    ("model", "valid", "field"),
    [
        (NewsRequest, {"isin": "X", "languages": "en"}, "isin"),
        (NewsRequest, {"isin": "X", "languages": "en"}, "languages"),
        (LatestRequest, {"languages": "en", "limit": 1, "offset": 0}, "languages"),
        (ReportRequest, {**DATES, "country": "FR", "lang": "fr"}, "country"),
        (ReportRequest, {**DATES, "country": "FR", "lang": "fr"}, "lang"),
        (Credentials, {"username": "a", "password": "p"}, "username"),
        (Credentials, {"username": "a", "password": "p"}, "in_app_token"),
        (FavoriteName, {"name": "x"}, "name"),
        (CheckedLimitOrder, {**ORDER, "price": 1}, "confirmation_id"),
    ],
)
def test_required_text_rejects_blank(
    model: type[BaseModel], valid: dict[str, Any], field: str
) -> None:
    for blank in ("", " \t"):
        with pytest.raises(ValidationError, match="must not be blank"):
            model.model_validate({**valid, field: blank})


@pytest.mark.parametrize("convert", [float, Decimal])
def test_order_computed_with_decimal_has_no_binary_artifacts(convert: Any) -> None:
    size = convert(Decimal("0.1") + Decimal("0.2"))
    order = LimitOrder(**{**ORDER, "size": size}, price=convert(Decimal("10.07")))
    client, http = _client(b'{"data": {"confirmationId": "C-1"}}')
    client.orders.check(order)
    body = json.dumps(http.request.call_args.kwargs["json"])
    assert '"size": 0.3,' in body
    assert '"price": 10.07' in body


@pytest.mark.parametrize("product_list", [[], [True], [0], [-5], ["1"]])
def test_top_preview_rejects_invalid_product_list(product_list: Any) -> None:
    client, http = _client(b"{}")
    with pytest.raises(ValueError, match="product_list"):
        client.news.get_top_preview(product_list=product_list)
    http.request.assert_not_called()


@pytest.mark.parametrize("product_id", ["abc", "12 ", "-1", "0", "1.5", "²", "", " "])
def test_notes_get_rejects_non_numeric_text_id(product_id: str) -> None:
    client, http = _client(b"{}")
    with pytest.raises(ValueError, match="product_id"):
        client.notes.get(product_id)
    http.request.assert_not_called()


def test_notes_get_accepts_numeric_text_id() -> None:
    client, http = _client(b'{"data": []}')
    client.notes.get("331868")
    assert http.request.call_args.kwargs["params"]["productId"] == "331868"


def _report(format_: Format, content: bytes, content_type: str | None) -> Any:
    client, _ = _client(content, content_type)
    request = ReportRequest(
        from_date=date(2026, 1, 1),
        to_date=date(2026, 1, 2),
        country="FR",
        lang="fr",
        format=format_,
    )
    return client.account.get_account_report(request).content


@pytest.mark.parametrize(
    ("format_", "content", "content_type"),
    [
        (Format.PDF, b"", "application/pdf"),
        (Format.XLS, b"", None),
        (Format.PDF, b"x", "text/csv"),
        (Format.PDF, b"x", "application/problem+json"),
        (Format.XLS, b"x", "application/xhtml+xml; charset=utf-8"),
        (Format.XLS, b"x", "application/xml"),
        (Format.PDF, b"x", "application/json"),
        (Format.CSV, b"<html>", "text/html; charset=utf-8"),
        (Format.CSV, b"{}", "application/json"),
    ],
)
def test_report_rejects_a_body_that_is_not_the_report(
    format_: Format, content: bytes, content_type: str | None
) -> None:
    with pytest.raises(DeGiroValidationError, match="report"):
        _report(format_, content, content_type)


@pytest.mark.parametrize(
    ("format_", "content", "content_type", "expected"),
    [
        (Format.PDF, b"%PDF", "application/pdf", b"%PDF"),
        (Format.PDF, b"%PDF", None, b"%PDF"),
        (
            Format.XLS,
            b"PK",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            b"PK",
        ),
        (Format.CSV, b"a,b", "text/csv", "a,b"),
        (Format.CSV, b"", "text/plain", ""),
        (Format.HTML, b"<p>", "text/html", "<p>"),
    ],
)
def test_report_accepts_matching_content(
    format_: Format, content: bytes, content_type: str | None, expected: bytes | str
) -> None:
    assert _report(format_, content, content_type) == expected


def test_row_cell_does_not_replace_row_metadata() -> None:
    cells = [{"name": "id", "value": "CELL"}, {"name": "isAdded", "value": False}]
    row = {"id": "ROW", "isAdded": True, "isRemoved": None, "value": cells}
    only_cell = {"id": None, "value": cells}
    snapshot = AccountSnapshot.from_raw({"orders": {"value": [row, only_cell]}})
    assert snapshot.orders is not None
    first, second = snapshot.orders.items
    assert (first.id, first.is_added, first.is_removed) == ("ROW", True, None)
    assert (second.id, second.is_added) == ("CELL", False)


@pytest.mark.parametrize(
    ("model", "attribute", "payload"),
    [
        (AccountOverview, "cash_movements", {"cashMovements": None}),
        (UpcomingPayments, "data", {"data": None}),
        (History, "data", {"data": None}),
        (FavoriteBatch, "data", {"data": None}),
        (NoteBatch, "data", {"data": None}),
        (TransactionsHistory, "data", {"data": None}),
        (SecuritiesLendingReportSnapshot, "data", {"data": None}),
    ],
)
def test_null_list_is_an_empty_list(
    model: type[BaseModel], attribute: str, payload: dict[str, Any]
) -> None:
    assert getattr(model.model_validate(payload), attribute) == []


def test_search_accepts_request_subclasses() -> None:
    class MyLookup(LookupRequest):
        pass

    client, http = _client(b'{"products": []}')
    client.products.search(MyLookup(search_text="x"))
    assert http.request.call_args.kwargs["url"] == urls.PRODUCT_SEARCH_LOOKUP


@pytest.mark.parametrize("model", [Agenda, CompanyProfile, CompanyRatios])
def test_response_models_share_the_library_config(model: type[BaseModel]) -> None:
    assert model.model_config["allow_inf_nan"] is False
