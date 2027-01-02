"""End-to-end CLI execution tests using mocked TradingClient transport."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import requests

from degiro_connector.cli import main
from degiro_connector.core.exceptions import DeGiroHTTPError, DeGiroTransportError
from degiro_connector.trading import TradingClient, urls
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.transport import AuthMode, Operation, TransportResponse

pytestmark = [pytest.mark.cli, pytest.mark.trading]


class RecordingTransport:
    """In-memory Transport stub returning canned JSON/text payloads."""

    def __init__(self, handler: Any) -> None:
        self.calls: list[dict[str, Any]] = []
        self._handler = handler

    def request(
        self,
        method: str,
        url: str,
        *,
        operation: Operation | None = None,
        auth: AuthMode = AuthMode.QUERY,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | list[Any] | None = None,
    ) -> TransportResponse:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "operation": operation,
                "auth": auth,
                "params": params,
                "json_body": json_body,
            }
        )
        raw, status = self._handler(method, url, operation, params, json_body)
        content = raw if isinstance(raw, bytes) else json.dumps(raw).encode("utf-8")
        return TransportResponse(
            content=content,
            headers={},
            status_code=status,
            response_datetime=datetime.now(timezone.utc),
            request_duration=timedelta(milliseconds=2),
        )

    def close(self) -> None:
        pass


def _install_mock_client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    handler: Any,
) -> RecordingTransport:
    transport = RecordingTransport(handler)
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("DEGIRO_SESSION_ID", "S-TEST")
    monkeypatch.setenv("DEGIRO_INT_ACCOUNT", "12345")

    real_init = TradingClient.__init__

    def _patched_init(self: TradingClient, trading_session: TradingSession, **kw: Any):
        kw["_transport"] = transport
        real_init(self, trading_session, **kw)

    monkeypatch.setattr(TradingClient, "__init__", _patched_init)
    return transport


def test_account_overview_and_update_and_report(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def handler(method, url, op, params, body):
        if op is Operation.ACCOUNT_GET_OVERVIEW:
            return {"data": {"cashMovements": []}}, 200
        if op is Operation.ACCOUNT_GET_UPDATE:
            return {"portfolio": {"lastUpdated": 1, "value": []}}, 200
        if op is Operation.ACCOUNT_GET_ACCOUNT_REPORT:
            return b"col1,col2\n1,2\n", 200
        raise AssertionError(f"Unexpected {op}")

    transport = _install_mock_client(monkeypatch, tmp_path, handler)

    rc = main(
        [
            "--output",
            "json",
            "trading",
            "account",
            "get-overview",
            "--from-date",
            "2026-01-01",
            "--to-date",
            "2026-03-31",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert json.loads(out) == {"cash_movements": []}

    rc = main(
        [
            "--output",
            "json",
            "trading",
            "account",
            "get-update",
            "--request-list",
            '[{"option":"portfolio","last_updated":0}]',
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert json.loads(out)["portfolio"]["last_updated"] == 1

    payload_file = tmp_path / "update.json"
    payload_file.write_text('[{"option":"cashFunds","last_updated":0}]')
    rc = main(
        ["trading", "account", "get-update", "--request-list", f"@{payload_file}"]
    )
    assert rc == 0
    assert transport.calls[-1]["params"] == {"cashFunds": 0}

    report_path = tmp_path / "statement.csv"
    rc = main(
        [
            "--output",
            "csv",
            "--out",
            str(report_path),
            "trading",
            "account",
            "get-account-report",
            "--country",
            "FR",
            "--lang",
            "fr",
            "--format",
            "csv",
            "--from-date",
            "2026-01-01",
            "--to-date",
            "2026-03-31",
        ]
    )
    assert rc == 0
    assert report_path.read_text(encoding="utf-8") == "col1,col2\n1,2\n"


def test_portfolio_enum_name_and_value(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    transport = _install_mock_client(
        monkeypatch,
        tmp_path,
        lambda *a: ([{"date": "2026-01-02", "value": 100.5}], 200),
    )

    for period_arg, expected in [
        ("YTD", "YTD"),
        ("1M", "ONE_MONTH"),
        ("3M", "THREE_MONTHS"),
        ("one-year", "ONE_YEAR"),
    ]:
        rc = main(["trading", "portfolio", "get-value", "--period", period_arg])
        assert rc == 0
        capsys.readouterr()
        assert transport.calls[-1]["params"] == {"period": expected}


def test_products_union_variants_info_and_underlyings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def handler(method, url, op, params, body):
        if op is Operation.PRODUCTS_SEARCH:
            return {"offset": 0, "total": 0, "products": []}, 200
        if op is Operation.PRODUCTS_GET_INFO:
            return {"data": {"331868": {"id": "331868"}}}, 200
        if op is Operation.PRODUCTS_GET_UNDERLYINGS:
            return [{"isin": "NL0010273215", "name": "ASML"}], 200
        raise AssertionError(f"Unexpected {op}")

    transport = _install_mock_client(monkeypatch, tmp_path, handler)

    assert (
        main(["trading", "products", "search", "lookup", "--search-text", "ASML"]) == 0
    )
    assert transport.calls[-1]["url"] == urls.PRODUCT_SEARCH_LOOKUP
    capsys.readouterr()

    assert (
        main(
            [
                "trading",
                "products",
                "search",
                "funds",
                "--search-text",
                "ETF",
                "--offset",
                "0",
                "--limit",
                "5",
                "--no-require-total",
                "--sort-columns",
                "name",
                "--sort-types",
                "asc",
            ]
        )
        == 0
    )
    assert transport.calls[-1]["url"] == urls.PRODUCT_SEARCH_FUNDS

    assert (
        main(
            [
                "trading",
                "products",
                "search",
                "warrants",
                "--search-text",
                "NVDA",
                "--offset",
                "0",
                "--limit",
                "5",
                "--no-require-total",
                "--sort-columns",
                "name",
                "--sort-types",
                "asc",
            ]
        )
        == 0
    )
    assert transport.calls[-1]["url"] == urls.PRODUCT_SEARCH_WARRANTS

    assert (
        main(["trading", "products", "get-info", "--product-ids", "331868", "846772"])
        == 0
    )
    assert transport.calls[-1]["json_body"] == [331868, 846772]

    assert (
        main(["trading", "products", "get-underlyings", "--option-exchange-id", "2"])
        == 0
    )
    assert transport.calls[-1]["url"] == urls.OPTIONS_UNDERLYINGS
    capsys.readouterr()

    rc = main(["trading", "products", "get-underlyings"])
    assert rc == 2
    assert "One of these parameters" in capsys.readouterr().err

    rc = main(
        [
            "trading",
            "products",
            "get-underlyings",
            "--option-exchange-id",
            "2",
            "--future-exchange-id",
            "6",
        ]
    )
    assert rc == 2
    assert "Can't set both" in capsys.readouterr().err


def test_orders_and_opt_in_guards(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def handler(method, url, op, params, body):
        if op is Operation.ORDERS_CHECK:
            return {"data": {"confirmationId": "C1", "transactionFee": 1.0}}, 200
        if op is Operation.ORDERS_CONFIRM:
            return {"data": {"orderId": "O1"}}, 200
        if op is Operation.FAVORITES_CREATE:
            return {"data": 42}, 200
        raise AssertionError(f"Unexpected {op}")

    _install_mock_client(monkeypatch, tmp_path, handler)

    # Enum name and int value both accepted
    rc = main(
        [
            "--output",
            "json",
            "trading",
            "orders",
            "check",
            "limit",
            "--buy-sell",
            "BUY",
            "--product-id",
            "331868",
            "--size",
            "1",
            "--price",
            "150.0",
            "--time-type",
            "GOOD_TILL_DAY",
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["confirmation_id"] == "C1"

    rc = main(
        [
            "trading",
            "orders",
            "check",
            "limit",
            "--buy-sell",
            "BUY",
            "--product-id",
            "331868",
            "--size",
            "1",
            "--price",
            "150.0",
            "--time-type",
            "1",
        ]
    )
    assert rc == 0
    capsys.readouterr()

    # Default policy is ALL_OPERATIONS (allowed without flags)
    confirm_args = [
        "orders",
        "confirm",
        "limit",
        "--confirmation-id",
        "C1",
        "--buy-sell",
        "BUY",
        "--product-id",
        "331868",
        "--size",
        "1",
        "--price",
        "150.0",
        "--time-type",
        "1",
    ]
    assert main(["--output", "json", "trading", *confirm_args]) == 0
    assert json.loads(capsys.readouterr().out)["order_id"] == "O1"

    # Opt-in --allowlist no-trades blocks confirm, allows workspace writes & check
    assert main(["trading", "--allowlist", "no-trades", *confirm_args]) == 4
    assert "orders.confirm" in capsys.readouterr().err
    assert (
        main(
            [
                "--output",
                "json",
                "trading",
                "--allowlist",
                "no-trades",
                "favorites",
                "create",
                "--name",
                "Watch",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == 42

    # Opt-in --allowlist read-only blocks both trades and workspace writes
    assert main(["trading", "--allowlist", "read-only", *confirm_args]) == 4
    capsys.readouterr()
    assert (
        main(
            [
                "trading",
                "--allowlist",
                "read-only",
                "favorites",
                "create",
                "--name",
                "Watch",
            ]
        )
        == 4
    )
    assert "favorites.create" in capsys.readouterr().err

    # Composed presets: read,order-check allows check, blocks workspace writes
    assert (
        main(
            [
                "trading",
                "--allowlist",
                "read,order-check",
                "orders",
                "check",
                "limit",
                "--buy-sell",
                "BUY",
                "--product-id",
                "331868",
                "--size",
                "1",
                "--price",
                "150.0",
                "--time-type",
                "1",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert (
        main(
            [
                "trading",
                "--allowlist",
                "read,order-check",
                "favorites",
                "create",
                "--name",
                "W",
            ]
        )
        == 4
    )
    capsys.readouterr()

    # Composed presets: read,workspace-write allows favorites, blocks confirm
    assert (
        main(
            [
                "trading",
                "--allowlist",
                "read,workspace-write",
                "favorites",
                "create",
                "--name",
                "W",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(["trading", "--allowlist", "read,workspace-write", *confirm_args]) == 4
    capsys.readouterr()

    # Unknown allowlist preset fails with validation exit code 2
    assert (
        main(["trading", "--allowlist", "bogus", "favorites", "create", "--name", "W"])
        == 2
    )
    assert "Unknown allowlist preset" in capsys.readouterr().err


def test_news_notes_securities_lending_and_public_company_helpers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def handler(method, url, op, params, body):
        if op is Operation.NEWS_GET_TOP_PREVIEW:
            return {"data": {"offset": 0, "total": 0, "items": []}}, 200
        if op is Operation.NOTES_GET:
            return {"data": []}, 200
        if op is Operation.SECURITIES_LENDING_GET_REPORT_DATE:
            return {"data": {"date": "2026-03-01"}}, 200
        if op is Operation.SECURITIES_LENDING_GET_REPORT_SNAPSHOT:
            return {"data": []}, 200
        raise AssertionError(f"Unexpected {op}")

    transport = _install_mock_client(monkeypatch, tmp_path, handler)

    assert main(["trading", "news", "get-top-preview"]) == 0
    assert transport.calls[-1]["params"] is None
    assert transport.calls[-1]["json_body"] is None

    assert (
        main(
            [
                "trading",
                "news",
                "get-top-preview",
                "--limit",
                "5",
                "--product-list",
                "331868",
            ]
        )
        == 0
    )
    assert transport.calls[-1]["params"] == {"limit": 5}
    assert transport.calls[-1]["json_body"] == [331868]

    assert main(["trading", "notes", "get", "--product-id", "331868"]) == 0
    assert main(["trading", "securities-lending", "get-report-snapshot"]) == 0
    assert transport.calls[-1]["params"] == {"date": "2026-03-01"}
    assert (
        main(
            [
                "trading",
                "securities-lending",
                "get-report-snapshot",
                "--date",
                "2026-02-15",
            ]
        )
        == 0
    )
    assert transport.calls[-1]["params"] == {"date": "2026-02-15"}
    capsys.readouterr()

    # Public helpers work with NO session / credentials
    monkeypatch.delenv("DEGIRO_SESSION_ID", raising=False)
    monkeypatch.delenv("DEGIRO_INT_ACCOUNT", raising=False)
    rc = main(
        [
            "--output",
            "json",
            "trading",
            "company",
            "get-company-logo-url",
            "--product-isin",
            "NL0010273215",
        ]
    )
    assert rc == 0
    assert "NL0010273215" in json.loads(capsys.readouterr().out)

    fake_resp = requests.Response()
    fake_resp.status_code = 200
    fake_resp._content = b"\x89PNG"
    fake_resp.headers["Content-Type"] = "image/png"
    monkeypatch.setattr(requests.Session, "get", lambda *a, **kw: fake_resp)

    assert (
        main(
            ["trading", "company", "get-company-logo", "--product-isin", "NL0010273215"]
        )
        == 2
    )
    assert "--out" in capsys.readouterr().err

    logo_path = tmp_path / "logo.png"
    assert (
        main(
            [
                "--out",
                str(logo_path),
                "trading",
                "company",
                "get-company-logo",
                "--product-isin",
                "NL0010273215",
            ]
        )
        == 0
    )
    assert logo_path.read_bytes() == b"\x89PNG"


def test_json_bypass_and_schema_command(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def handler(method, url, op, params, body):
        if op is Operation.ACCOUNT_GET_OVERVIEW:
            return {"data": {"cashMovements": []}}, 200
        if op is Operation.PRODUCTS_SEARCH:
            return {"offset": 0, "total": 1, "products": []}, 200
        if op is Operation.ACCOUNT_GET_UPDATE:
            return {"portfolio": {"lastUpdated": 9, "value": []}}, 200
        raise AssertionError(f"Unexpected {op}")

    transport = _install_mock_client(monkeypatch, tmp_path, handler)

    rc = main(
        [
            "--output",
            "json",
            "trading",
            "account",
            "get-overview",
            "--json",
            '{"from_date":"2026-01-01","to_date":"2026-03-31"}',
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == {"cash_movements": []}

    warrant_file = tmp_path / "warrants.json"
    warrant_file.write_text(
        json.dumps(
            {
                "search_text": "NVDA",
                "offset": 0,
                "limit": 10,
                "require_total": False,
                "sort_columns": "name",
                "sort_types": "asc",
            }
        )
    )
    rc = main(
        ["trading", "products", "search", "warrants", "--json", f"@{warrant_file}"]
    )
    assert rc == 0
    assert transport.calls[-1]["url"] == urls.PRODUCT_SEARCH_WARRANTS
    capsys.readouterr()

    rc = main(
        [
            "--output",
            "json",
            "trading",
            "account",
            "get-update",
            "--json",
            '[{"option":"portfolio","last_updated":0}]',
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["portfolio"]["last_updated"] == 9

    rc = main(["--output", "json", "trading", "schema"])
    assert rc == 0
    index = json.loads(capsys.readouterr().out)
    assert len(index) >= 60
    assert any(item["command"] == "orders.check.limit" for item in index)

    rc = main(["trading", "schema", "orders.check.limit"])
    assert rc == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema["command"] == "orders.check.limit"
    assert "order" in schema["parameters"]
    assert "returns" in schema
    assert "query_presets" in schema


def test_tabular_table_csv_presets_and_queries_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def handler(method, url, op, params, body):
        if op is Operation.PRODUCTS_SEARCH:
            return {
                "offset": 0,
                "total": 2,
                "products": [
                    {
                        "id": "331868",
                        "name": "Apple Inc",
                        "symbol": "AAPL",
                        "isin": "US0378331005",
                        "currency": "USD",
                        "productType": "STOCK",
                        "closePrice": 200.5,
                        "exchangeId": "663",
                        "extraField": "ignored-in-summary",
                    },
                    {
                        "id": "846772",
                        "name": "ASML Holding",
                        "symbol": "ASML",
                        "isin": "NL0010273215",
                        "currency": "EUR",
                        "productType": "STOCK",
                        "closePrice": 810.0,
                        "exchangeId": "200",
                        "extraField": "ignored-in-summary",
                    },
                ],
            }, 200
        if op is Operation.ACCOUNT_GET_UPDATE:
            is_portfolio_only = (
                params is not None
                and "portfolio" in params
                and "cashFunds" not in params
            )
            if len(body or []) == 1 or is_portfolio_only:
                return {
                    "portfolio": {
                        "lastUpdated": 1,
                        "value": [
                            {
                                "id": "331868",
                                "value": [
                                    {"name": "positionType", "value": "PRODUCT"},
                                    {"name": "size", "value": 5},
                                    {"name": "price", "value": 200.0},
                                    {"name": "value", "value": 1000.0},
                                    {"name": "breakEvenPrice", "value": 180.0},
                                    {"name": "plBase", "value": {"EUR": 90.0}},
                                ],
                            }
                        ],
                    }
                }, 200
            return {
                "portfolio": {
                    "lastUpdated": 1,
                    "value": [
                        {
                            "id": "331868",
                            "value": [
                                {"name": "positionType", "value": "PRODUCT"},
                                {"name": "size", "value": 5},
                                {"name": "value", "value": 1000.0},
                            ],
                        }
                    ],
                },
                "cashFunds": {
                    "lastUpdated": 1,
                    "value": [
                        {
                            "id": "EUR",
                            "value": [
                                {"name": "currencyCode", "value": "EUR"},
                                {"name": "value", "value": 420.5},
                            ],
                        }
                    ],
                },
                "totalPortfolio": {
                    "lastUpdated": 1,
                    "value": [
                        {"name": "totalCash", "value": 420.5},
                        {"name": "freeSpaceNew", "value": {"EUR": 420.5}},
                    ],
                },
            }, 200
        if op is Operation.PORTFOLIO_GET_VALUE:
            return [
                {"date": "2026-01-01", "value": 1000.0},
                {"date": "2026-01-02", "value": 1050.25},
            ], 200
        if op is Operation.PRODUCTS_GET_INFO:
            return {
                "data": {
                    "331868": {
                        "id": "331868",
                        "name": "Apple Inc",
                        "symbol": "AAPL",
                        "isin": "US0378331005",
                        "currency": "USD",
                        "productType": "STOCK",
                        "closePrice": 200.5,
                        "exchangeId": "663",
                        "tradable": True,
                    }
                }
            }, 200
        if op is Operation.ACCOUNT_GET_ACCOUNT_REPORT:
            if params and params.get("format") == "pdf":
                return b"%PDF-1.4", 200
            return b"Date,Product,Change\n2026-01-01,AAPL,-200.5\n", 200
        raise AssertionError(f"Unexpected {op}")

    _install_mock_client(monkeypatch, tmp_path, handler)

    # 1. Default preset for products search stocks -> table (no ANSI when captured)
    rc = main(
        [
            "trading",
            "products",
            "search",
            "stocks",
            "--search-text",
            "a",
            "--output",
            "table",
        ]
    )
    assert rc == 0
    tbl = capsys.readouterr().out
    assert "\x1b[" not in tbl
    assert "Apple Inc" in tbl
    assert "ASML Holding" in tbl
    assert "extraField" not in tbl

    # 2. Custom --query with --output csv + --out + European ';' delimiter
    csv_file = tmp_path / "eur_stocks.csv"
    rc = main(
        [
            "trading",
            "products",
            "search",
            "stocks",
            "--search-text",
            "a",
            "--query",
            "products[?currency=='EUR'].{id: id, name: name, close: closePrice}",
            "--output",
            "csv",
            "--csv-delimiter",
            ";",
            "--out",
            str(csv_file),
        ]
    )
    assert rc == 0
    capsys.readouterr()
    assert csv_file.read_text(encoding="utf-8") == (
        "id;name;close\n846772;ASML Holding;810.0\n"
    )

    # 3. --query also filters --output json
    rc = main(
        [
            "--output",
            "json",
            "trading",
            "products",
            "search",
            "stocks",
            "--search-text",
            "a",
            "--query",
            "products[?currency=='EUR'].symbol",
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == ["ASML"]

    # 4. Generic auto-unwrap on portfolio get-value with --columns and --no-header
    rc = main(
        [
            "trading",
            "portfolio",
            "get-value",
            "--period",
            "1M",
            "--columns",
            "value,date",
            "--output",
            "csv",
            "--no-header",
        ]
    )
    assert rc == 0
    assert capsys.readouterr().out == "1000.0,2026-01-01\n1050.25,2026-01-02\n"

    # 5. products get-info default summary preset
    rc = main(
        [
            "trading",
            "products",
            "get-info",
            "--product-ids",
            "331868",
            "--output",
            "csv",
            "--columns",
            "id,symbol,tradable",
        ]
    )
    assert rc == 0
    assert capsys.readouterr().out == "id,symbol,tradable\n331868,AAPL,true\n"

    # 6. account get-update: single-section auto-preset
    rc = main(
        [
            "trading",
            "account",
            "get-update",
            "--request-list",
            '[{"option":"portfolio","last_updated":0}]',
            "--output",
            "csv",
            "--columns",
            "id,size,pl_base",
        ]
    )
    assert rc == 0
    assert capsys.readouterr().out == 'id,size,pl_base\n331868,5.0,"{""EUR"":90.0}"\n'

    # 7. account get-update: multi-section without --query-preset fails with exit 2
    multi_req = (
        '[{"option":"portfolio"},{"option":"cashFunds"},{"option":"totalPortfolio"}]'
    )
    rc = main(
        [
            "trading",
            "account",
            "get-update",
            "--request-list",
            multi_req,
            "--output",
            "table",
        ]
    )
    assert rc == 2
    assert "--query-preset" in capsys.readouterr().err

    # 8. account get-update: multi-section with cash-funds and total-portfolio presets
    rc = main(
        [
            "trading",
            "account",
            "get-update",
            "--request-list",
            multi_req,
            "--query-preset",
            "cash-funds",
            "--output",
            "csv",
        ]
    )
    assert rc == 0
    assert capsys.readouterr().out == "id,currency,value\nEUR,EUR,420.5\n"

    rc = main(
        [
            "trading",
            "account",
            "get-update",
            "--request-list",
            multi_req,
            "--query-preset",
            "total-portfolio",
            "--output",
            "csv",
        ]
    )
    assert rc == 0
    tp_csv = capsys.readouterr().out
    assert tp_csv.startswith("field,value\n")
    assert "totalCash,420.5\n" in tp_csv

    # 9. ReportRequest --format does not collide with global --output
    rc = main(
        [
            "trading",
            "account",
            "get-account-report",
            "--country",
            "FR",
            "--lang",
            "en",
            "--format",
            "csv",
            "--from-date",
            "2026-01-01",
            "--to-date",
            "2026-01-31",
            "--output",
            "table",
        ]
    )
    assert rc == 0
    rep_table = capsys.readouterr().out
    assert "Date" in rep_table and "AAPL" in rep_table and "-200.5" in rep_table

    # Non-CSV report cannot render as table -> exit 2
    rc = main(
        [
            "trading",
            "account",
            "get-account-report",
            "--country",
            "FR",
            "--lang",
            "en",
            "--format",
            "pdf",
            "--from-date",
            "2026-01-01",
            "--to-date",
            "2026-01-31",
            "--output",
            "table",
        ]
    )
    assert rc == 2
    assert "pdf" in capsys.readouterr().err

    # 10. User query_presets.json override via --query-presets-file
    user_presets_path = tmp_path / "custom_presets.json"
    user_presets_path.write_text(
        json.dumps(
            {
                "products.search.*": {
                    "tickers": {
                        "description": "Ticker list only",
                        "query": "products[*].{symbol: symbol, currency: currency}",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    rc = main(
        [
            "trading",
            "products",
            "search",
            "stocks",
            "--search-text",
            "a",
            "--query-presets-file",
            str(user_presets_path),
            "--query-preset",
            "tickers",
            "--output",
            "csv",
        ]
    )
    assert rc == 0
    assert capsys.readouterr().out == "symbol,currency\nAAPL,USD\nASML,EUR\n"

    # 11. schema exposes built-in and user query_presets
    rc = main(
        [
            "trading",
            "schema",
            "account.get-update",
        ]
    )
    assert rc == 0
    snap_schema = json.loads(capsys.readouterr().out)
    preset_names = [p["name"] for p in snap_schema["query_presets"]]
    assert "portfolio" in preset_names
    assert "cash-funds" in preset_names

    # 12. Mutual exclusivity of --query and --query-preset -> exit 2
    rc = main(
        [
            "trading",
            "products",
            "search",
            "stocks",
            "--search-text",
            "a",
            "--query",
            "products",
            "--query-preset",
            "summary",
        ]
    )
    assert rc == 2
    assert "Cannot combine --query and --query-preset" in capsys.readouterr().err


def test_company_logo_rejects_tabular_output_and_setup_persists_output_defaults(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(tmp_path / "cfg"))

    logo_resp = requests.Response()
    logo_resp.status_code = 200
    logo_resp._content = b"\x89PNG"
    logo_resp.headers["Content-Type"] = "image/png"
    monkeypatch.setattr(requests.Session, "get", lambda *a, **kw: logo_resp)

    rc = main(
        [
            "trading",
            "company",
            "get-company-logo",
            "--product-isin",
            "NL0010273215",
            "--output",
            "table",
        ]
    )
    assert rc == 2
    assert "Binary CompanyLogo" in capsys.readouterr().err

    # Persist output & csv_delimiter in config.json via setup
    rc = main(["trading", "config-setup", "--output", "csv", "--csv-delimiter", ";"])
    assert rc == 0
    capsys.readouterr()

    # Explicit --output json overrides config.json for this invocation
    rc = main(["trading", "config-show", "--output", "json"])
    assert rc == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["settings"]["output"] == {"value": "json", "source": "cli"}
    assert shown["settings"]["csv_delimiter"] == {"value": ";", "source": "file"}
    assert "query_presets_file" in shown

    # Without --output flag, config-show inherits output=csv & delimiter=';' from config
    rc = main(["trading", "config-show"])
    assert rc == 0
    csv_shown = capsys.readouterr().out
    assert csv_shown.startswith("name;value;source\n")
    assert "output;csv;file\n" in csv_shown


def test_company_logo_inherits_global_timeout_and_respects_override(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(tmp_path / "cfg"))
    seen_timeouts: list[float] = []

    def fake_get(self: requests.Session, url: str, **kwargs: Any) -> requests.Response:
        seen_timeouts.append(kwargs["timeout"])
        resp = requests.Response()
        resp.status_code = 200
        resp._content = b"\x89PNG"
        resp.headers["Content-Type"] = "image/png"
        return resp

    monkeypatch.setattr(requests.Session, "get", fake_get)

    # Global --timeout applies when --request-timeout is omitted
    out_file = tmp_path / "logo1.png"
    rc = main(
        [
            "--timeout",
            "7",
            "--out",
            str(out_file),
            "trading",
            "company",
            "get-company-logo",
            "--product-isin",
            "NL0010273215",
        ]
    )
    assert rc == 0
    capsys.readouterr()
    assert seen_timeouts[-1] == 7.0

    # Explicit --request-timeout overrides global --timeout
    out_file2 = tmp_path / "logo2.png"
    rc = main(
        [
            "--timeout",
            "7",
            "--out",
            str(out_file2),
            "trading",
            "company",
            "get-company-logo",
            "--product-isin",
            "NL0010273215",
            "--request-timeout",
            "4",
        ]
    )
    assert rc == 0
    capsys.readouterr()
    assert seen_timeouts[-1] == 4.0

    # --json dispatch also injects global --timeout when omitted
    out_file3 = tmp_path / "logo3.png"
    rc = main(
        [
            "--timeout",
            "9",
            "--out",
            str(out_file3),
            "--json",
            '{"product_isin": "NL0010273215"}',
            "trading",
            "company",
            "get-company-logo",
        ]
    )
    assert rc == 0
    capsys.readouterr()
    assert seen_timeouts[-1] == 9.0


def test_json_dispatch_rejects_trailing_args_non_catalog_and_unknown_keys(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    transport = _install_mock_client(
        monkeypatch,
        tmp_path,
        lambda *a: (_ for _ in ()).throw(AssertionError("Should not execute")),
    )

    # 1. Trailing CLI flags with --json -> exit 2
    rc = main(
        [
            "--json",
            '{"buy_sell":"BUY","price":10,"product_id":1,"size":1,"time_type":1}',
            "trading",
            "orders",
            "check",
            "limit",
            "--extra-flag",
            "1",
        ]
    )
    assert rc == 2
    assert "extra arguments" in capsys.readouterr().err
    assert transport.calls == []

    # 2. Non-catalog command with --json -> exit 2
    rc = main(["--json", "{}", "trading", "auth", "status"])
    assert rc == 2
    assert "--json is not supported" in capsys.readouterr().err

    # 3. Parent group with --json -> exit 2
    rc = main(["--json", "{}", "trading", "orders", "check"])
    assert rc == 2
    assert "--json is not supported" in capsys.readouterr().err

    # 4. --json with no command -> exit 2
    rc = main(["--json", "{}"])
    assert rc == 2
    assert "--json requires a target command" in capsys.readouterr().err

    # 5. Unknown keys in multi-parameter JSON payload -> exit 2
    bad_payload = json.dumps(
        {
            "order_id": "o1",
            "order": {
                "buy_sell": "BUY",
                "price": 10.0,
                "product_id": 1,
                "size": 1,
                "time_type": 1,
            },
            "typo_key": 123,
        }
    )
    rc = main(["--json", bad_payload, "trading", "orders", "update", "limit"])
    assert rc == 2
    assert "typo_key" in capsys.readouterr().err
    assert transport.calls == []

    # 6. Invalid --query or --query-preset fails BEFORE calling transport!
    rc = main(
        [
            "--query",
            "data[?",
            "trading",
            "orders",
            "confirm",
            "limit",
            "--confirmation-id",
            "C1",
            "--buy-sell",
            "BUY",
            "--product-id",
            "1",
            "--price",
            "10",
            "--size",
            "1",
            "--time-type",
            "GOOD_TILL_DAY",
        ]
    )
    assert rc == 2
    assert "Invalid --query" in capsys.readouterr().err
    assert transport.calls == []

    rc = main(
        [
            "--query-preset",
            "nonexistent-preset",
            "trading",
            "orders",
            "confirm",
            "limit",
            "--confirmation-id",
            "C1",
            "--buy-sell",
            "BUY",
            "--product-id",
            "1",
            "--price",
            "10",
            "--size",
            "1",
            "--time-type",
            "GOOD_TILL_DAY",
        ]
    )
    assert rc == 2
    assert "nonexistent-preset" in capsys.readouterr().err
    assert transport.calls == []


def test_make_cli_model_and_help_formatter_restoration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from typing import Literal

    from pydantic import BaseModel, ConfigDict, Field, ValidationError
    from pydantic.alias_generators import to_camel

    from degiro_connector.cli.app import build_app
    from degiro_connector.cli.trading.reflect import _make_cli_model

    class SampleModel(BaseModel):
        model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True)

        kind: Literal["FIXED"] = "FIXED"
        side: Literal["BUY", "SELL"]
        min_qty: int = Field(gt=0, description="Positive quantity")
        opt_label: str | None = Field(default=None)

    cli_cls = _make_cli_model(SampleModel)
    assert "kind" not in cli_cls.model_fields
    assert "side" in cli_cls.model_fields
    assert cli_cls.model_fields["min_qty"].alias is None
    assert cli_cls.model_fields["opt_label"].alias is None
    # Source model aliases remain intact
    assert SampleModel.model_fields["min_qty"].alias == "minQty"
    # Field constraints are preserved on the CLI shadow model
    with pytest.raises(ValidationError):
        cli_cls(side="BUY", min_qty=0)
    parsed_cli = cli_cls(side="SELL", min_qty=2)
    assert getattr(parsed_cli, "side") == "SELL"

    # Reusing an app restores help_formatter after --no-rich-help
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    app, _ = build_app()
    orig_app_fmt = app.help_formatter
    orig_meta_fmt = app.meta.help_formatter
    assert type(orig_app_fmt).__name__ == "DefaultFormatter"
    assert type(orig_meta_fmt).__name__ == "DefaultFormatter"
    app.meta(["--no-rich-help", "trading", "schema"])
    capsys.readouterr()
    assert app.help_formatter == orig_app_fmt
    assert app.meta.help_formatter == orig_meta_fmt


def test_env_and_config_allowlist_block_trades_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    transport = _install_mock_client(
        monkeypatch,
        tmp_path,
        lambda *a: (_ for _ in ()).throw(AssertionError("Trade must be blocked")),
    )
    confirm_args = [
        "orders",
        "confirm",
        "limit",
        "--confirmation-id",
        "C1",
        "--buy-sell",
        "BUY",
        "--product-id",
        "1",
        "--price",
        "10",
        "--size",
        "1",
        "--time-type",
        "GOOD_TILL_DAY",
    ]

    # 1. DEGIRO_ALLOWLIST env var blocks live trade
    monkeypatch.setenv("DEGIRO_ALLOWLIST", "read-only")
    assert main(["trading", *confirm_args]) == 4
    assert "orders.confirm" in capsys.readouterr().err
    assert transport.calls == []
    monkeypatch.delenv("DEGIRO_ALLOWLIST")

    # 2. config.json allowlist blocks live trade
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(
        json.dumps({"allowlist": "no-trades"}), encoding="utf-8"
    )
    assert main(["trading", *confirm_args]) == 4
    assert "orders.confirm" in capsys.readouterr().err
    assert transport.calls == []


def test_binary_reports_and_output_options(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pdf_bytes = b"%PDF-1.4\n\xff\xfe\x00binary-report"
    csv_bytes = b"Date,Amount\n2026-01-01,10\n"

    def handler(method, url, op, params, body):
        if op is Operation.ACCOUNT_GET_ACCOUNT_REPORT:
            return (pdf_bytes if url.endswith("/pdf") else csv_bytes), 200
        if op is Operation.ACCOUNT_GET_CONFIG:
            return {"data": {"tradingUrl": "https://example.test"}}, 200
        raise AssertionError(f"Unexpected {op}")

    _install_mock_client(monkeypatch, tmp_path, handler)

    # 1. Binary PDF report without --out -> exit 2 asking for --out
    rc = main(
        [
            "trading",
            "account",
            "get-account-report",
            "--country",
            "FR",
            "--lang",
            "fr",
            "--format",
            "pdf",
            "--from-date",
            "2026-01-01",
            "--to-date",
            "2026-01-31",
        ]
    )
    assert rc == 2
    assert "--out" in capsys.readouterr().err

    # 2. Binary PDF report with --out writes exact raw bytes without UTF-8 corruption
    pdf_out = tmp_path / "statement.pdf"
    rc = main(
        [
            "--out",
            str(pdf_out),
            "trading",
            "account",
            "get-account-report",
            "--country",
            "FR",
            "--lang",
            "fr",
            "--format",
            "pdf",
            "--from-date",
            "2026-01-01",
            "--to-date",
            "2026-01-31",
        ]
    )
    assert rc == 0
    assert pdf_out.read_bytes() == pdf_bytes

    # 3. CSV report with --output json --columns respects --no-pretty-json
    rc = main(
        [
            "--output",
            "json",
            "--no-pretty-json",
            "--columns",
            "Date",
            "trading",
            "account",
            "get-account-report",
            "--country",
            "FR",
            "--lang",
            "fr",
            "--format",
            "csv",
            "--from-date",
            "2026-01-01",
            "--to-date",
            "2026-01-31",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert out == '[{"Date": "2026-01-01"}]\n'

    # 4. Explicit --query does not fail on a corrupt query_presets.json
    bad_presets = tmp_path / "bad_presets.json"
    bad_presets.write_text("{not-valid-json", encoding="utf-8")
    rc = main(
        [
            "--output",
            "json",
            "--query-presets-file",
            str(bad_presets),
            "--query",
            "tradingUrl",
            "trading",
            "account",
            "get-config",
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == "https://example.test"


def test_cli_http_and_auth_error_exit_codes_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise real TradingTransport + emit_error mapping at requests boundary."""
    monkeypatch.setenv("DEGIRO_SESSION_ID", "SID-LIVE-SECRET")
    monkeypatch.setenv("DEGIRO_INT_ACCOUNT", "12345")

    def _resp(status: int, content: bytes) -> requests.Response:
        res = requests.Response()
        res.status_code = status
        res._content = content
        return res

    # HTTP 401 -> SessionExpiredError -> exit 3
    monkeypatch.setattr(
        requests.Session, "request", lambda *a, **kw: _resp(401, b"unauthorized")
    )
    assert main(["trading", "account", "get-config"]) == 3
    err = capsys.readouterr().err
    assert "Auth error" in err
    assert "SID-LIVE-SECRET" not in err

    # HTTP 500 -> DeGiroHTTPError -> exit 1 (and no session_id leaked)
    monkeypatch.setattr(
        requests.Session, "request", lambda *a, **kw: _resp(500, b"server boom")
    )
    assert main(["trading", "account", "get-info"]) == 1
    err = capsys.readouterr().err
    assert "HTTP 500" in err
    assert "SID-LIVE-SECRET" not in err

    # requests.Timeout -> DeGiroTransportError -> exit 1
    def _raise_timeout(*a: Any, **kw: Any) -> requests.Response:
        raise requests.Timeout("connect timed out")

    monkeypatch.setattr(requests.Session, "request", _raise_timeout)
    assert main(["trading", "account", "get-config"]) == 1
    assert "connect timed out" in capsys.readouterr().err


def test_default_table_output_account_info_schema_and_raw_artifacts(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pdf_bytes = b"%PDF-1.4\nraw-pdf"
    html_bytes = b"<html><body>report</body></html>"

    def handler(method, url, op, params, body):
        if op is Operation.ACCOUNT_GET_INFO:
            return {"data": {"clientId": 42, "baseCurrency": "EUR"}}, 200
        if op is Operation.ACCOUNT_GET_ACCOUNT_REPORT:
            return (pdf_bytes if url.endswith("/pdf") else html_bytes), 200
        raise AssertionError(f"Unexpected {op}")

    _install_mock_client(monkeypatch, tmp_path, handler)

    # 1. account get-info defaults to a vertical field/value table
    assert main(["trading", "account", "get-info"]) == 0
    table_out = capsys.readouterr().out
    assert "field" in table_out and "value" in table_out
    assert "clientId" in table_out and "42" in table_out
    assert "baseCurrency" in table_out and "EUR" in table_out

    # 2. --output json returns raw JSON
    assert main(["--output", "json", "trading", "account", "get-info"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "data": {"clientId": 42, "baseCurrency": "EUR"}
    }

    # 3. schema (list) defaults to table; schema <target> defaults to JSON
    assert main(["trading", "schema"]) == 0
    schema_list_out = capsys.readouterr().out
    assert "command" in schema_list_out and "account.get-info" in schema_list_out

    assert main(["trading", "schema", "account.get-info"]) == 0
    schema_detail = json.loads(capsys.readouterr().out)
    assert schema_detail["command"] == "account.get-info"

    # 4. Binary PDF and HTML reports work under default table without --output
    pdf_out = tmp_path / "rep.pdf"
    assert (
        main(
            [
                "--out",
                str(pdf_out),
                "trading",
                "account",
                "get-account-report",
                "--country",
                "FR",
                "--lang",
                "fr",
                "--format",
                "pdf",
                "--from-date",
                "2026-01-01",
                "--to-date",
                "2026-01-31",
            ]
        )
        == 0
    )
    assert pdf_out.read_bytes() == pdf_bytes
    capsys.readouterr()

    assert (
        main(
            [
                "trading",
                "account",
                "get-account-report",
                "--country",
                "FR",
                "--lang",
                "fr",
                "--format",
                "html",
                "--from-date",
                "2026-01-01",
                "--to-date",
                "2026-01-31",
            ]
        )
        == 0
    )
    assert "<html><body>report</body></html>" in capsys.readouterr().out

    # 5. Explicit --output on binary PDF fails with exit 2
    for explicit in ("table", "csv", "json"):
        assert (
            main(
                [
                    "--output",
                    explicit,
                    "--out",
                    str(pdf_out),
                    "trading",
                    "account",
                    "get-account-report",
                    "--country",
                    "FR",
                    "--lang",
                    "fr",
                    "--format",
                    "pdf",
                    "--from-date",
                    "2026-01-01",
                    "--to-date",
                    "2026-01-31",
                ]
            )
            == 2
        )
        capsys.readouterr()

    # 6. CompanyLogo succeeds under default table and rejects explicit --output
    logo_resp = requests.Response()
    logo_resp.status_code = 200
    logo_resp._content = b"<svg/>"
    logo_resp.headers["Content-Type"] = "image/svg+xml"
    monkeypatch.setattr(requests.Session, "get", lambda *a, **kw: logo_resp)
    logo_out = tmp_path / "logo.svg"
    assert (
        main(
            [
                "--out",
                str(logo_out),
                "trading",
                "company",
                "get-company-logo",
                "--product-isin",
                "US0378331005",
            ]
        )
        == 0
    )
    assert logo_out.read_bytes() == b"<svg/>"
    assert (
        main(
            [
                "--output",
                "json",
                "--out",
                str(logo_out),
                "trading",
                "company",
                "get-company-logo",
                "--product-isin",
                "US0378331005",
            ]
        )
        == 2
    )
    capsys.readouterr()


_CONFIRM_ARGS = [
    "trading",
    "orders",
    "confirm",
    "limit",
    "--confirmation-id",
    "C-1",
    "--buy-sell",
    "BUY",
    "--product-id",
    "1",
    "--size",
    "1",
    "--time-type",
    "GOOD_TILL_DAY",
    "--price",
    "5",
]


def _confirm_handler(method, url, op, params, body):
    return {"data": {"orderId": "ORD-1"}}, 200


@pytest.mark.parametrize("flags", [["--columns", "bogus"], ["--query", "abs(@)"]])
def test_placed_order_is_reported_when_output_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    transport = _install_mock_client(monkeypatch, tmp_path, _confirm_handler)

    rc = main([*flags, *_CONFIRM_ARGS])

    captured = capsys.readouterr()
    assert len(transport.calls) == 1
    assert rc == 5
    assert captured.out == ""
    assert "ORD-1" in captured.err
    assert "Do not repeat" in captured.err


def test_unwritable_out_path_stops_before_the_order_is_sent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    transport = _install_mock_client(monkeypatch, tmp_path, _confirm_handler)
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")

    for bad_out in (blocker / "order.json", tmp_path):
        assert main(["--out", str(bad_out), *_CONFIRM_ARGS]) == 2
        assert str(bad_out) in capsys.readouterr().err
    assert transport.calls == []


def test_json_market_order_with_a_price_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    transport = _install_mock_client(monkeypatch, tmp_path, _confirm_handler)
    payload = '{"buySell":"BUY","productId":1,"size":1,"timeType":1,"price":10}'

    rc = main(["--json", payload, "trading", "orders", "check", "market"])

    assert rc == 2
    assert "price" in capsys.readouterr().err
    assert transport.calls == []


class _ExpiredSessionCase:
    """A CLI home whose saved session ``OLD`` is refused by the server."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.session_file = tmp_path / "session.json"
        self.session_file.write_text('{"session_id": "OLD", "int_account": 1}')
        self.session_file.chmod(0o600)
        self.sent: list[tuple[str, bool]] = []
        self.logins = 0
        monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(tmp_path))
        monkeypatch.setenv("DEGIRO_USERNAME", "alice")
        monkeypatch.setenv("DEGIRO_PASSWORD", "secret")
        monkeypatch.setattr(
            "degiro_connector.cli.trading.runtime.authenticate", self._login
        )
        monkeypatch.setattr(requests.Session, "request", self._request)

    def _login(self, *args: Any, **kwargs: Any) -> TradingSession:
        self.logins += 1
        return TradingSession(session_id="NEW", int_account=1)

    def _request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        expired = "OLD" in f"{url} {kwargs}"
        self.sent.append((method, expired))
        response = requests.Response()
        response.status_code = 401 if expired else 200
        response._content = b'{"data": {"ok": true}}'
        return response

    def saved_session_id(self) -> str | None:
        if not self.session_file.exists():
            return None
        return str(json.loads(self.session_file.read_text())["session_id"])


_READ = ["--output", "json", "trading", "account", "get-config"]
_DELETE = ["trading", "orders", "delete", "ord-1"]


def test_expired_saved_session_is_renewed_for_reads(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    case = _ExpiredSessionCase(monkeypatch, tmp_path)

    assert main(_READ) == 0, capsys.readouterr().err
    assert json.loads(capsys.readouterr().out) == {"ok": True}
    assert case.sent == [("GET", True), ("GET", False)]
    assert case.logins == 1
    assert case.saved_session_id() == "NEW"


def test_expired_saved_session_never_resends_an_order_change(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    case = _ExpiredSessionCase(monkeypatch, tmp_path)

    assert main(_DELETE) == 3
    assert case.sent == [("DELETE", True)]
    assert case.saved_session_id() is None
    assert "run the command again" in capsys.readouterr().err.lower()

    assert main(_DELETE) == 0  # the rerun logs in first
    assert case.sent[1:] == [("DELETE", False)]


@pytest.mark.parametrize("blocker", ["--no-auto-login", "no-credentials", "flag"])
def test_expired_session_is_kept_when_auto_login_cannot_replace_it(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    blocker: str,
) -> None:
    case = _ExpiredSessionCase(monkeypatch, tmp_path)
    args = list(_READ)
    if blocker == "--no-auto-login":
        args.insert(3, blocker)
    elif blocker == "no-credentials":
        monkeypatch.delenv("DEGIRO_USERNAME")
    else:
        args[3:3] = ["--session-id", "OLD-FLAG"]

    assert main(args) == 3
    assert case.logins == 0
    assert case.saved_session_id() == "OLD"


def test_renewed_session_keeps_the_allowlist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    case = _ExpiredSessionCase(monkeypatch, tmp_path)
    args = ["trading", "--allowlist", "read-only", "orders", "delete", "ord-1"]
    assert main(args) != 0
    assert case.sent == []


def _raise_timeout(*_args: Any) -> Any:
    raise DeGiroTransportError("read timed out", requests.ReadTimeout())


def _raise_bad_gateway(*_args: Any) -> Any:
    raise DeGiroHTTPError(502, urls.ORDER_CONFIRM)


def _refused_order_or_failed_read(
    method: str, url: str, op: Operation, *_args: Any
) -> Any:
    if op is Operation.ORDERS_CONFIRM:
        raise DeGiroHTTPError(400, url)
    return _raise_timeout()


def _unparseable(*_args: Any) -> Any:
    return {"data": {}}, 200


@pytest.mark.parametrize("handler", [_raise_timeout, _raise_bad_gateway, _unparseable])
def test_order_with_unknown_outcome_warns_before_repeating(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    handler: Any,
) -> None:
    transport = _install_mock_client(monkeypatch, tmp_path, handler)

    rc = main(_CONFIRM_ARGS)

    captured = capsys.readouterr()
    assert len(transport.calls) == 1
    assert rc == 1
    assert captured.out == ""
    assert "may have taken effect" in captured.err


def test_refused_orders_and_failed_reads_do_not_warn_about_the_outcome(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_mock_client(monkeypatch, tmp_path, _refused_order_or_failed_read)
    assert main(_CONFIRM_ARGS) == 1
    assert "may have taken effect" not in capsys.readouterr().err

    assert main(["trading", "account", "get-info"]) == 1
    captured = capsys.readouterr()
    assert "read timed out" in captured.err
    assert "may have taken effect" not in captured.err


@pytest.mark.skipif(os.name != "posix", reason="POSIX links and permissions")
def test_out_keeps_the_link_and_permissions_of_an_existing_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _install_mock_client(monkeypatch, tmp_path, lambda *a: ({"data": {"a": 1}}, 200))
    target = tmp_path / "shared" / "config.json"
    target.parent.mkdir()
    target.write_text("old")
    target.chmod(0o644)
    link = tmp_path / "link.json"
    link.symlink_to(target)

    args = ["--output", "json", "--out", str(link), "trading", "account", "get-config"]
    assert main(args) == 0

    assert link.is_symlink()
    assert json.loads(target.read_text()) == {"a": 1}
    assert target.stat().st_mode & 0o777 == 0o644


def test_csv_report_as_json_keeps_unnamed_and_repeated_columns(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = b"Date,Change,,Balance,,Date\n2026-01-01,EUR,-5,EUR,95,2026-01-02\n"
    _install_mock_client(monkeypatch, tmp_path, lambda *a: (report, 200))
    args = ["--output", "json", "trading", "account", "get-account-report"]
    args += ["--country", "FR", "--lang", "fr", "--format", "csv"]
    args += ["--from-date", "2026-01-01", "--to-date", "2026-01-31"]

    assert main(args) == 0

    assert json.loads(capsys.readouterr().out) == [
        {
            "Date": "2026-01-01",
            "Change": "EUR",
            "col_2": "-5",
            "Balance": "EUR",
            "col_4": "95",
            "Date_5": "2026-01-02",
        }
    ]


def test_xls_report_hint_names_the_real_file_type(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_mock_client(monkeypatch, tmp_path, lambda *a: (b"PK\x03\x04", 200))
    args = ["trading", "account", "get-account-report", "--format", "xls"]
    args += ["--country", "FR", "--lang", "fr"]
    args += ["--from-date", "2026-01-01", "--to-date", "2026-01-31"]

    assert main(args) == 2
    assert "--out report.xlsx." in capsys.readouterr().err


def test_emit_error_result_output_error_falls_back_to_repr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from degiro_connector.cli.output import ResultOutputError, emit_error

    class _Unserializable:
        def __repr__(self) -> str:
            return "<OrderReceipt id=99>"

    exc = ResultOutputError("orders.confirm", _Unserializable(), RuntimeError("boom"))
    assert emit_error(exc) == 5
    err = capsys.readouterr().err
    assert "Do not repeat the command." in err
    assert "<OrderReceipt id=99>" in err


def test_out_expands_tilde(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("HOMEDRIVE", raising=False)
    monkeypatch.delenv("HOMEPATH", raising=False)
    _install_mock_client(
        monkeypatch, tmp_path, lambda *a: ({"data": {"ok": True}}, 200)
    )
    rc = main(
        [
            "--output",
            "json",
            "--out",
            "~/subdir/out.json",
            "trading",
            "account",
            "get-config",
        ]
    )
    assert rc == 0, capsys.readouterr().err
    target = tmp_path / "subdir" / "out.json"
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True}


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions check")
def test_out_rejects_readonly_file_respects_umask_and_allows_dev_null(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import stat

    _install_mock_client(
        monkeypatch, tmp_path, lambda *a: ({"data": {"ok": True}}, 200)
    )

    # 1. Existing read-only file fails eagerly without clobbering (skip as root)
    if getattr(os, "geteuid", lambda: 0)() != 0:
        ro = tmp_path / "ro.json"
        ro.write_text("keep", encoding="utf-8")
        ro.chmod(0o444)
        rc = main(
            [
                "--output",
                "json",
                "--out",
                str(ro),
                "trading",
                "account",
                "get-config",
            ]
        )
        assert rc == 2
        assert ro.read_text(encoding="utf-8") == "keep"
        capsys.readouterr()

    # 2. New file respects the umask, without changing the one of this process.
    # Reading it means setting it, and the value set meanwhile must be private.
    masks: list[int] = []

    def _umask(mask: int) -> int:
        masks.append(mask)
        return 0o022

    monkeypatch.setattr(os, "umask", _umask)
    new_file = tmp_path / "new.json"
    command = ["trading", "account", "get-config"]
    rc = main(["--output", "json", "--out", str(new_file), *command])
    assert rc == 0, capsys.readouterr().err
    assert stat.S_IMODE(new_file.stat().st_mode) == 0o644
    assert masks == [0o077, 0o022]

    # 3. /dev/null succeeds
    rc = main(
        ["--output", "json", "--out", "/dev/null", "trading", "account", "get-config"]
    )
    assert rc == 0, capsys.readouterr().err


def test_json_single_optional_param_empty_object_and_csv_columns_unique_labels(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = b"Date,Change,,Balance,,Date\n2026-01-01,EUR,-5,EUR,95,2026-01-02\n"

    def _handler(method: str, url: str, *a: Any) -> tuple[Any, int]:
        if "cashAccountReport" in url:
            return report, 200
        if "date" in url:
            return {"data": {"date": "2026-01-15"}}, 200
        return {"data": []}, 200

    _install_mock_client(monkeypatch, tmp_path, _handler)
    rc = main(
        [
            "--output",
            "json",
            "--json",
            "{}",
            "trading",
            "securities-lending",
            "get-report-snapshot",
        ]
    )
    assert rc == 0, capsys.readouterr().err
    capsys.readouterr()

    rc = main(
        [
            "--output",
            "csv",
            "--columns",
            "col_2,Date_5",
            "trading",
            "account",
            "get-account-report",
            "--country",
            "FR",
            "--lang",
            "fr",
            "--format",
            "csv",
            "--from-date",
            "2026-01-01",
            "--to-date",
            "2026-01-31",
        ]
    )
    assert rc == 0, capsys.readouterr().err
    assert capsys.readouterr().out.splitlines() == ["col_2,Date_5", "-5,2026-01-02"]


@pytest.mark.skipif(
    os.name != "posix" or getattr(os, "geteuid", lambda: 0)() == 0,
    reason="POSIX non-root directory permission check",
)
def test_out_rejects_existing_file_in_unwritable_parent_before_request(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    locked_dir = tmp_path / "locked"
    locked_dir.mkdir()
    target = locked_dir / "out.json"
    target.write_text("old", encoding="utf-8")
    target.chmod(0o644)
    locked_dir.chmod(0o555)
    called = False

    def _handler(*_a: object) -> tuple[dict[str, object], int]:
        nonlocal called
        called = True
        return ({"data": {"ok": True}}, 200)

    _install_mock_client(monkeypatch, tmp_path, _handler)
    try:
        rc = main(
            [
                "--output",
                "json",
                "--out",
                str(target),
                "trading",
                "account",
                "get-config",
            ]
        )
    finally:
        locked_dir.chmod(0o755)
    assert rc == 2
    assert called is False
    assert target.read_text(encoding="utf-8") == "old"
    capsys.readouterr()


def test_write_atomic_cleans_temp_file_on_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from degiro_connector.cli.files import write_atomic

    target = tmp_path / "secret.json"

    def _boom(_fd: int) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "fsync", _boom)
    with pytest.raises(KeyboardInterrupt):
        write_atomic(target, b"secret-data", mode=0o600)
    assert list(tmp_path.iterdir()) == []


def test_json_mode_accepts_enum_names_inside_base_models(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from degiro_connector.trading.models.order import LimitOrder, TimeType

    seen_urls: list[str] = []

    def _handler(method: str, url: str, *_args: object):
        seen_urls.append(f"{method} {url}")
        if "checkOrder" in url:
            return (
                {
                    "data": {
                        "confirmationId": "C-1",
                        "freeSpaceNew": 100.0,
                        "transactionFees": [],
                    }
                },
                200,
            )
        return ({"portfolio": {"lastUpdated": 1, "value": []}}, 200)

    _install_mock_client(monkeypatch, tmp_path, _handler)

    # 1. snake_case with enum names in single BaseModel JSON
    rc1 = main(
        [
            "--output",
            "json",
            "--json",
            (
                '{"buy_sell":"BUY","product_id":1,"size":1,'
                '"price":10,"time_type":"GOOD_TILL_DAY"}'
            ),
            "trading",
            "orders",
            "check",
            "limit",
        ]
    )
    assert rc1 == 0, capsys.readouterr().err
    capsys.readouterr()

    # 2. camelCase numeric JSON continues to work
    rc2 = main(
        [
            "--output",
            "json",
            "--json",
            '{"buySell":"BUY","productId":1,"size":1,"price":10,"timeType":1}',
            "trading",
            "orders",
            "check",
            "limit",
        ]
    )
    assert rc2 == 0, capsys.readouterr().err
    capsys.readouterr()

    # 3. list[BaseModel] with enum name in JSON
    rc3 = main(
        [
            "--output",
            "json",
            "--json",
            '[{"option":"PORTFOLIO","last_updated":0}]',
            "trading",
            "account",
            "get-update",
        ]
    )
    assert rc3 == 0, capsys.readouterr().err
    capsys.readouterr()

    # Direct check on _extract_json_call_kwargs returning real LimitOrder
    from degiro_connector.cli.app import build_app
    from degiro_connector.cli.trading.reflect import _extract_json_call_kwargs

    _, catalog = build_app()
    spec = catalog[("trading", "orders", "check", "limit")]
    kwargs = _extract_json_call_kwargs(
        spec,
        {
            "buy_sell": "BUY",
            "product_id": 1,
            "size": 1,
            "price": 10,
            "time_type": "GOOD_TILL_DAY",
        },
    )
    assert isinstance(kwargs["order"], LimitOrder)
    assert kwargs["order"].time_type is TimeType.GOOD_TILL_DAY
    assert len(seen_urls) == 3


def test_cli_main_catches_dotted_optional_dependency_imports(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import builtins
    import sys

    real_import = builtins.__import__

    for missing in ("rich.console", "jmespath.exceptions"):
        sys.modules.pop("degiro_connector.cli.app", None)

        def _fake_import(name, *args, _missing=missing, **kwargs):
            if name == "degiro_connector.cli.app":
                raise ModuleNotFoundError(
                    f"No module named '{_missing}'", name=_missing
                )
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", _fake_import)
        assert main(["trading", "--help"]) == 2
        assert "degiro-connector[cli]" in capsys.readouterr().err

    def _unrelated(name, *args, **kwargs):
        if name == "degiro_connector.cli.app":
            raise ModuleNotFoundError("No module named 'other_pkg'", name="other_pkg")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _unrelated)
    with pytest.raises(ModuleNotFoundError, match="other_pkg"):
        main(["trading", "--help"])


def test_env_bool_and_json_input_edge_cases(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import io

    from degiro_connector.cli.base import env_bool

    for truthy in ("1", "true", "YES"):
        monkeypatch.setenv("DEGIRO_TEST_BOOL", truthy)
        assert env_bool("DEGIRO_TEST_BOOL") is True
    for falsy in ("0", "false", "off"):
        monkeypatch.setenv("DEGIRO_TEST_BOOL", falsy)
        assert env_bool("DEGIRO_TEST_BOOL") is False
    monkeypatch.setenv("DEGIRO_TEST_BOOL", "")
    assert env_bool("DEGIRO_TEST_BOOL") is None
    monkeypatch.setenv("DEGIRO_TEST_BOOL", "maybe")
    with pytest.raises(ValueError, match="Invalid boolean"):
        env_bool("DEGIRO_TEST_BOOL")

    _install_mock_client(monkeypatch, tmp_path, lambda *a: ({"data": {}}, 200))
    monkeypatch.setattr("sys.stdin", io.StringIO('{"product_ids":[331868]}'))
    assert (
        main(["--output", "json", "--json", "-", "trading", "products", "get-info"])
        == 0
    )
    capsys.readouterr()

    assert (
        main(
            [
                "--output",
                "json",
                "--json",
                f"@{tmp_path / 'missing.json'}",
                "trading",
                "products",
                "get-config",
            ]
        )
        == 2
    )
    capsys.readouterr()

    assert (
        main(
            [
                "--output",
                "json",
                "--json",
                '{"x":1}',
                "trading",
                "products",
                "get-config",
            ]
        )
        == 2
    )
    capsys.readouterr()
