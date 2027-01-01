"""End-to-end CLI execution tests using mocked TradingClient transport."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import requests

from degiro_connector.cli import main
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
    rc = main(["account", "get-update", "--request-list", f"@{payload_file}"])
    assert rc == 0
    assert transport.calls[-1]["params"] == {"cashFunds": 0}

    report_path = tmp_path / "statement.csv"
    rc = main(
        [
            "--output",
            "csv",
            "--out",
            str(report_path),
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

    for period_arg, expected in [("YTD", "YTD"), ("1M", "1M"), ("ONE_MONTH", "1M")]:
        rc = main(["portfolio", "get-value", "--period", period_arg])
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

    assert main(["products", "search", "lookup", "--search-text", "ASML"]) == 0
    assert transport.calls[-1]["url"] == urls.PRODUCT_SEARCH_LOOKUP
    capsys.readouterr()

    assert (
        main(
            [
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

    assert main(["products", "get-info", "--product-ids", "331868", "846772"]) == 0
    assert transport.calls[-1]["json_body"] == [331868, 846772]

    assert main(["products", "get-underlyings", "--option-exchange-id", "2"]) == 0
    assert transport.calls[-1]["url"] == urls.OPTIONS_UNDERLYINGS
    capsys.readouterr()

    rc = main(["products", "get-underlyings"])
    assert rc == 2
    assert "One of these parameters" in capsys.readouterr().err

    rc = main(
        [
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
    assert main(["--output", "json", *confirm_args]) == 0
    assert json.loads(capsys.readouterr().out)["order_id"] == "O1"

    # Opt-in --allowlist no-trades blocks confirm, allows workspace writes & check
    assert main(["--allowlist", "no-trades", *confirm_args]) == 4
    assert "orders.confirm" in capsys.readouterr().err
    assert (
        main(
            [
                "--output",
                "json",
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
    assert main(["--allowlist", "read-only", *confirm_args]) == 4
    capsys.readouterr()
    assert (
        main(["--allowlist", "read-only", "favorites", "create", "--name", "Watch"])
        == 4
    )
    assert "favorites.create" in capsys.readouterr().err

    # Composed presets: read,order-check allows check, blocks workspace writes
    assert (
        main(
            [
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
        main(["--allowlist", "read,order-check", "favorites", "create", "--name", "W"])
        == 4
    )
    capsys.readouterr()

    # Composed presets: read,workspace-write allows favorites, blocks confirm
    assert (
        main(
            [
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
    assert main(["--allowlist", "read,workspace-write", *confirm_args]) == 4
    capsys.readouterr()

    # Unknown allowlist preset fails with validation exit code 2
    assert main(["--allowlist", "bogus", "favorites", "create", "--name", "W"]) == 2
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

    assert main(["news", "get-top-preview"]) == 0
    assert transport.calls[-1]["params"] is None
    assert transport.calls[-1]["json_body"] is None

    assert (
        main(
            [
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

    assert main(["notes", "get", "--product-id", "331868"]) == 0
    assert main(["securities-lending", "get-report-snapshot"]) == 0
    assert transport.calls[-1]["params"] == {"date": "2026-03-01"}
    assert (
        main(["securities-lending", "get-report-snapshot", "--date", "2026-02-15"]) == 0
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

    assert main(["company", "get-company-logo", "--product-isin", "NL0010273215"]) == 2
    assert "--out" in capsys.readouterr().err

    logo_path = tmp_path / "logo.png"
    assert (
        main(
            [
                "--out",
                str(logo_path),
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
    rc = main(["products", "search", "warrants", "--json", f"@{warrant_file}"])
    assert rc == 0
    assert transport.calls[-1]["url"] == urls.PRODUCT_SEARCH_WARRANTS
    capsys.readouterr()

    rc = main(
        [
            "--output",
            "json",
            "account",
            "get-update",
            "--json",
            '[{"option":"portfolio","last_updated":0}]',
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["portfolio"]["last_updated"] == 9

    rc = main(["--output", "json", "schema"])
    assert rc == 0
    index = json.loads(capsys.readouterr().out)
    assert len(index) >= 60
    assert any(item["command"] == "orders.check.limit" for item in index)

    rc = main(["schema", "orders.check.limit"])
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
    rc = main(["setup", "--output", "csv", "--csv-delimiter", ";"])
    assert rc == 0
    capsys.readouterr()

    # Explicit --output json overrides config.json for this invocation
    rc = main(["config", "show", "--output", "json"])
    assert rc == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["settings"]["output"] == "json"
    assert shown["settings"]["csv_delimiter"] == ";"
    assert shown["config_file"]["values"]["output"] == "csv"
    assert shown["config_file"]["values"]["csv_delimiter"] == ";"
    assert "query_presets_file" in shown

    # Without --output flag, config show inherits output=csv & delimiter=';' from config
    rc = main(["config", "show"])
    assert rc == 0
    csv_shown = capsys.readouterr().out
    assert csv_shown.startswith("field;value\n")
    assert '""output"":""csv""' in csv_shown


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
    rc = main(["--json", "{}", "auth", "status"])
    assert rc == 2
    assert "--json is not supported" in capsys.readouterr().err

    # 3. Parent group with --json -> exit 2
    rc = main(["--json", "{}", "orders", "check"])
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
    rc = main(["--json", bad_payload, "orders", "update", "limit"])
    assert rc == 2
    assert "typo_key" in capsys.readouterr().err
    assert transport.calls == []

    # 6. Invalid --query or --query-preset fails BEFORE calling transport!
    rc = main(
        [
            "--query",
            "data[?",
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
    from degiro_connector.cli.reflect import _make_cli_model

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
    app.meta(["--no-rich-help", "schema"])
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
    assert main(confirm_args) == 4
    assert "orders.confirm" in capsys.readouterr().err
    assert transport.calls == []
    monkeypatch.delenv("DEGIRO_ALLOWLIST")

    # 2. config.json allowlist blocks live trade
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(
        json.dumps({"allowlist": "no-trades"}), encoding="utf-8"
    )
    assert main(confirm_args) == 4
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
    assert main(["account", "get-config"]) == 3
    err = capsys.readouterr().err
    assert "Auth error" in err
    assert "SID-LIVE-SECRET" not in err

    # HTTP 500 -> DeGiroHTTPError -> exit 1 (and no session_id leaked)
    monkeypatch.setattr(
        requests.Session, "request", lambda *a, **kw: _resp(500, b"server boom")
    )
    assert main(["account", "get-info"]) == 1
    err = capsys.readouterr().err
    assert "HTTP 500" in err
    assert "SID-LIVE-SECRET" not in err

    # requests.Timeout -> DeGiroTransportError -> exit 1
    def _raise_timeout(*a: Any, **kw: Any) -> requests.Response:
        raise requests.Timeout("connect timed out")

    monkeypatch.setattr(requests.Session, "request", _raise_timeout)
    assert main(["account", "get-config"]) == 1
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
    assert main(["account", "get-info"]) == 0
    table_out = capsys.readouterr().out
    assert "field" in table_out and "value" in table_out
    assert "clientId" in table_out and "42" in table_out
    assert "baseCurrency" in table_out and "EUR" in table_out

    # 2. --output json returns raw JSON
    assert main(["--output", "json", "account", "get-info"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "data": {"clientId": 42, "baseCurrency": "EUR"}
    }

    # 3. schema (list) defaults to table; schema <target> defaults to JSON
    assert main(["schema"]) == 0
    schema_list_out = capsys.readouterr().out
    assert "command" in schema_list_out and "account.get-info" in schema_list_out

    assert main(["schema", "account.get-info"]) == 0
    schema_detail = json.loads(capsys.readouterr().out)
    assert schema_detail["command"] == "account.get-info"

    # 4. Binary PDF and HTML reports work under default table without --output
    pdf_out = tmp_path / "rep.pdf"
    assert (
        main(
            [
                "--out",
                str(pdf_out),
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
                "company",
                "get-company-logo",
                "--product-isin",
                "US0378331005",
            ]
        )
        == 2
    )
    capsys.readouterr()
