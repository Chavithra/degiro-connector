"""Read-only live network smoke tests for the ``degiro-connector`` CLI.

Run with credentials loaded from ``.env`` (or ``--session-id`` / ``--username``
+ ``--password``):
    set -a && source .env && set +a
    pytest -m "cli and network"
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
import json
from pathlib import Path

import pytest

from degiro_connector.cli import main
from degiro_connector.trading.models.session import TradingSession

pytestmark = [pytest.mark.cli, pytest.mark.network]

APPLE_PRODUCT_ID = 331868
APPLE_ISIN = "US0378331005"


@pytest.fixture()
def run_cli_live(
    trading_session: TradingSession,
    capsys: pytest.CaptureFixture[str],
    sleep_network_delay: Callable[[], float],
) -> Callable[..., str]:
    """Invoke CLI ``main()`` read-only with per-call temporization and leak checks."""
    call_count = 0

    def _run(
        args: list[str],
        *,
        expected_rc: int = 0,
        allow_session_in_stdout: bool = False,
    ) -> str:
        nonlocal call_count
        if call_count > 0:
            sleep_network_delay()
        call_count += 1

        prefix = [
            "trading",
            "--allowlist",
            "read-only",
            "--no-auto-login",
            "--session-id",
            trading_session.session_id,
        ]
        if trading_session.int_account is not None:
            prefix.extend(["--int-account", str(trading_session.int_account)])

        rc = main([*prefix, *args])
        captured = capsys.readouterr()
        if not allow_session_in_stdout and trading_session.session_id in captured.out:
            pytest.fail(f"CLI leaked session_id to stdout for {args}")
        if trading_session.session_id in captured.err:
            pytest.fail(f"CLI leaked session_id to stderr for {args}")
        assert rc == expected_rc, (
            f"CLI exited with {rc} (expected {expected_rc}) for {args}: "
            f"{captured.err}"
        )
        return captured.out

    return _run


def test_company_logo(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    logo_path = tmp_path / "apple_logo.png"
    rc = main(
        [
            "trading",
            "--out",
            str(logo_path),
            "company",
            "get-company-logo",
            "--product-isin",
            APPLE_ISIN,
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert logo_path.exists()
    assert len(logo_path.read_bytes()) > 0


def test_account_metadata(run_cli_live: Callable[..., str]) -> None:
    status = json.loads(
        run_cli_live(["--output", "json", "auth", "status", "--verify"])
    )
    assert status["source"] == "cli"
    assert status["verified"] is True

    config = json.loads(
        run_cli_live(
            ["--output", "json", "account", "get-config"],
            allow_session_in_stdout=True,
        )
    )
    assert isinstance(config, dict) and config

    info_table = run_cli_live(["account", "get-info"])
    assert "field" in info_table and "value" in info_table


def test_account_overview_and_update(run_cli_live: Callable[..., str]) -> None:
    today = date.today()
    from_date = (today - timedelta(days=30)).isoformat()
    to_date = today.isoformat()

    overview = json.loads(
        run_cli_live(
            [
                "--output",
                "json",
                "account",
                "get-overview",
                "--from-date",
                from_date,
                "--to-date",
                to_date,
            ]
        )
    )
    assert isinstance(overview, dict)
    assert isinstance(overview["cash_movements"], list)

    csv_update = run_cli_live(
        [
            "--output",
            "csv",
            "--query-preset",
            "total-portfolio",
            "account",
            "get-update",
            "--request-list",
            (
                '[{"option":"portfolio","last_updated":0},'
                '{"option":"totalPortfolio","last_updated":0}]'
            ),
        ]
    )
    assert csv_update.startswith("field,value\n")


def test_portfolio_read(run_cli_live: Callable[..., str]) -> None:
    today = date.today()
    from_date = (today - timedelta(days=30)).isoformat()
    to_date = today.isoformat()

    values = json.loads(
        run_cli_live(["--output", "json", "portfolio", "get-value", "--period", "YTD"])
    )
    assert isinstance(values, list)

    transactions = json.loads(
        run_cli_live(
            [
                "--output",
                "json",
                "portfolio",
                "get-transactions-history",
                "--from-date",
                from_date,
                "--to-date",
                to_date,
            ]
        )
    )
    assert isinstance(transactions, dict)
    assert isinstance(transactions["data"], list)


def test_orders_history(run_cli_live: Callable[..., str]) -> None:
    today = date.today()
    from_date = (today - timedelta(days=30)).isoformat()
    to_date = today.isoformat()

    history = json.loads(
        run_cli_live(
            [
                "--output",
                "json",
                "orders",
                "get-history",
                "--from-date",
                from_date,
                "--to-date",
                to_date,
            ]
        )
    )
    assert isinstance(history, dict)
    assert isinstance(history["data"], list)


def test_products_search_and_info(run_cli_live: Callable[..., str]) -> None:
    batch = json.loads(
        run_cli_live(
            [
                "--output",
                "json",
                "products",
                "search",
                "lookup",
                "--search-text",
                "APPLE",
                "--limit",
                "5",
            ]
        )
    )
    assert isinstance(batch, dict)
    assert batch["products"]

    info_csv = run_cli_live(
        [
            "--output",
            "csv",
            "--columns",
            "id,name,symbol",
            "products",
            "get-info",
            "--product-ids",
            str(APPLE_PRODUCT_ID),
        ]
    )
    assert info_csv.startswith("id,name,symbol\n")
    assert str(APPLE_PRODUCT_ID) in info_csv

    config = json.loads(run_cli_live(["--output", "json", "products", "get-config"]))
    assert isinstance(config, dict) and config


def test_company_profile_and_ratios(run_cli_live: Callable[..., str]) -> None:
    profile = json.loads(
        run_cli_live(
            [
                "--output",
                "json",
                "company",
                "get-profile",
                "--product-isin",
                APPLE_ISIN,
            ]
        )
    )
    assert isinstance(profile, dict) and "data" in profile

    ratios = json.loads(
        run_cli_live(
            [
                "--output",
                "json",
                "company",
                "get-ratios",
                "--product-isin",
                APPLE_ISIN,
            ]
        )
    )
    assert isinstance(ratios, dict) and "data" in ratios


def test_news_latest_and_company(run_cli_live: Callable[..., str]) -> None:
    latest = json.loads(
        run_cli_live(
            [
                "--output",
                "json",
                "news",
                "get-latest",
                "--languages",
                "en",
                "--limit",
                "5",
                "--offset",
                "0",
            ]
        )
    )
    assert isinstance(latest, dict) and "items" in latest

    by_company = json.loads(
        run_cli_live(
            [
                "--output",
                "json",
                "news",
                "get-by-company",
                "--isin",
                APPLE_ISIN,
                "--languages",
                "en",
                "--limit",
                "5",
            ]
        )
    )
    assert isinstance(by_company, dict) and "items" in by_company


def test_favorites_and_notes_read(run_cli_live: Callable[..., str]) -> None:
    favorites = json.loads(run_cli_live(["--output", "json", "favorites", "get"]))
    assert isinstance(favorites, dict) and "data" in favorites

    notes = json.loads(
        run_cli_live(
            [
                "--output",
                "json",
                "notes",
                "get",
                "--product-id",
                str(APPLE_PRODUCT_ID),
            ]
        )
    )
    assert isinstance(notes, dict) and "data" in notes


def test_securities_lending_read(run_cli_live: Callable[..., str]) -> None:
    status = json.loads(
        run_cli_live(["--output", "json", "securities-lending", "get-status"])
    )
    assert isinstance(status, dict) and "data" in status

    report_date = json.loads(
        run_cli_live(["--output", "json", "securities-lending", "get-report-date"])
    )
    assert isinstance(report_date, dict) and "data" in report_date
