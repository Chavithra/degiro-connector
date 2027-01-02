"""Optional read-only live smoke tests for ``degiro-connector quotecast``.

Run with ``DEGIRO_USER_TOKEN`` set (or ``--user-token``):
    set -a && source .env && set +a
    pytest -m "cli and quotecast and network" -v
"""

from __future__ import annotations

from collections.abc import Callable
import json

import pytest

from degiro_connector.cli import main

pytestmark = [pytest.mark.cli, pytest.mark.quotecast, pytest.mark.network]


def _run_qc_live(
    args: list[str],
    *,
    user_token: int,
    capsys: pytest.CaptureFixture[str],
) -> str:
    rc = main(["quotecast", "--user-token", str(user_token), *args])
    captured = capsys.readouterr()
    token_str = str(user_token)
    if token_str in captured.out:
        pytest.fail(f"CLI leaked user_token to stdout for {args}")
    if token_str in captured.err:
        pytest.fail(f"CLI leaked user_token to stderr for {args}")
    assert rc == 0, f"CLI exited {rc} for {args}: {captured.err}"
    return captured.out


def test_quotecast_chart_live(
    user_token: int,
    capsys: pytest.CaptureFixture[str],
    sleep_network_delay: Callable[[], float],
) -> None:
    out_json = _run_qc_live(
        [
            "--output",
            "json",
            "chart",
            "--issue-id",
            "360148977",
            "--kind",
            "info",
            "--period",
            "P1D",
            "--resolution",
            "PT1H",
        ],
        user_token=user_token,
        capsys=capsys,
    )
    payload = json.loads(out_json)
    assert payload["series"][0]["kind"] == "info"

    sleep_network_delay()
    out_table = _run_qc_live(
        [
            "--output",
            "table",
            "chart",
            "--issue-id",
            "360148977",
            "--kind",
            "info",
            "--period",
            "P1D",
            "--resolution",
            "PT1H",
        ],
        user_token=user_token,
        capsys=capsys,
    )
    assert "field" in out_table and "value" in out_table


def test_quotecast_quote_live(
    user_token: int,
    capsys: pytest.CaptureFixture[str],
    sleep_network_delay: Callable[[], float],
) -> None:
    out_json = _run_qc_live(
        ["--output", "json", "quote", "--vwd-id", "AAPL.BATS,E"],
        user_token=user_token,
        capsys=capsys,
    )
    rows = json.loads(out_json)
    assert isinstance(rows, list)

    sleep_network_delay()
    out_table = _run_qc_live(
        ["--output", "table", "quote", "--vwd-id", "AAPL.BATS,E"],
        user_token=user_token,
        capsys=capsys,
    )
    assert out_table.strip()


def test_quotecast_stream_live(
    user_token: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = _run_qc_live(
        [
            "--output",
            "json",
            "stream",
            "--vwd-id",
            "AAPL.BATS,E",
            "--max-batches",
            "1",
        ],
        user_token=user_token,
        capsys=capsys,
    )
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 1
    assert "vwd_id" in json.loads(lines[0])
