"""Offline tests for ``degiro-connector quotecast`` and namespace isolation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from itertools import chain, repeat
import json
import os
from pathlib import Path
import signal
import stat
from typing import Any
from unittest.mock import Mock

import pytest
import requests

from degiro_connector.cli import main
from degiro_connector.cli.app import build_app
from degiro_connector.core.exceptions import DeGiroTransportError
from degiro_connector.quotecast import (
    QuotecastClient,
    QuotecastResponse,
)

pytestmark = [pytest.mark.cli, pytest.mark.quotecast]

_DEFAULT_DT = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
_CALLBACK = "vwd.hchart.seriesRequestManager.sync_response"


def _make_response(
    body: str,
    *,
    dt: datetime | None = None,
    duration: timedelta = timedelta(milliseconds=12),
) -> QuotecastResponse:
    return QuotecastResponse(
        content=body.encode("utf-8"),
        status_code=200,
        response_datetime=_DEFAULT_DT if dt is None else dt,
        request_duration=duration,
    )


def _jsonp(payload: dict[str, Any]) -> str:
    return f"{_CALLBACK}({json.dumps(payload)});"


class _FakeTransport:
    """In-memory QuotecastTransport returning queued responses or exceptions."""

    def __init__(
        self,
        items: Sequence[QuotecastResponse | BaseException] | None = None,
        *,
        body: str = "",
    ) -> None:
        self._items = None if items is None else list(items)
        self._body = body
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    def request(
        self,
        method: str,
        url: str,
        *,
        display_url: str | None = None,
        secret: str = "",
        params: Mapping[str, Any] | None = None,
        data: str | None = None,
        unauthorized_message: str = "Quotecast request unauthorized.",
    ) -> QuotecastResponse:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "display_url": display_url,
                "secret": secret,
                "params": dict(params) if params is not None else None,
                "data": data,
                "unauthorized_message": unauthorized_message,
            }
        )
        if self._items is None:
            return _make_response(self._body)
        if not self._items:
            raise AssertionError("FakeTransport ran out of queued responses.")
        item = self._items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


def _install_mock_quotecast(
    monkeypatch: pytest.MonkeyPatch,
    *,
    chart_transport: _FakeTransport | None = None,
    stream_transports: Sequence[_FakeTransport] | None = None,
) -> dict[str, Any]:
    created_clients: list[dict[str, Any]] = []
    stream_queue = list(stream_transports or [])
    real_init = QuotecastClient.__init__
    real_open_stream = QuotecastClient.open_stream

    def _patched_init(self: QuotecastClient, user_token: int, **kw: Any) -> None:
        created_clients.append({"user_token": user_token, **kw})
        if chart_transport is not None and "_transport" not in kw:
            kw["_transport"] = chart_transport
        real_init(self, user_token, **kw)

    def _patched_open_stream(self: QuotecastClient, **kw: Any) -> Any:
        if stream_queue and "_transport" not in kw:
            kw["_transport"] = stream_queue.pop(0)
        return real_open_stream(self, **kw)

    monkeypatch.setattr(QuotecastClient, "__init__", _patched_init)
    monkeypatch.setattr(QuotecastClient, "open_stream", _patched_open_stream)
    return {"clients": created_clients}


def _block_network(*args: object, **kwargs: object) -> None:
    raise AssertionError(f"Unexpected network call: {args} {kwargs}")


def _sample_chart_payload(*series: dict[str, Any]) -> dict[str, Any]:
    return {
        "start": "2026-01-01T00:00:00Z",
        "end": "2026-06-01T00:00:00Z",
        "resolution": "P1M",
        "series": list(series),
    }


def _info_series() -> dict[str, Any]:
    return {
        "id": "issueid:360148977",
        "type": "object",
        "expires": "2026-06-01T12:00:00Z",
        "data": {
            "issueId": 360148977,
            "name": "Example Corp",
            "nested": {"tags": ["a", "b"]},
        },
    }


def _price_series() -> dict[str, Any]:
    return {
        "id": "price:issueid:360148977",
        "type": "time",
        "expires": "2026-06-01T12:00:00Z",
        "times": "2026-01-01T00:00:00Z/P1M",
        "data": [[0, 100.5], [1, 102.0]],
    }


def _volume_series() -> dict[str, Any]:
    return {
        "id": "volume:issueid:360148977",
        "type": "time",
        "expires": "2026-06-01T12:00:00Z",
        "times": "2026-01-01T00:00:00Z/P1M",
        "data": [[0, 1500], [1, 2300]],
    }


def _ohlc_series() -> dict[str, Any]:
    return {
        "id": "ohlc:issueid:360148977",
        "type": "ohlc",
        "expires": "2026-06-01T12:00:00Z",
        "times": "2026-01-01T00:00:00Z/PT1H",
        "data": [[0, 10.0, 12.0, 9.5, 11.5], [1, 11.5, 13.0, 11.0, 12.5]],
    }


def _raw_series() -> dict[str, Any]:
    return {
        "id": "custom:issueid:360148977",
        "type": "time",
        "expires": "2026-06-01T12:00:00Z",
        "times": "2026-01-01T00:00:00Z/PT1H",
        "data": [[0, "foo", 42], [1, "bar", 43]],
    }


# ---------------------------------------------------------------------------
# Discovery & strict namespace flag isolation
# ---------------------------------------------------------------------------


def test_strict_namespace_flag_isolation_and_help(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(requests.Session, "request", _block_network)
    _, catalog = build_app()
    assert ("quotecast", "chart") in catalog
    assert ("quotecast", "quote") in catalog
    assert ("quotecast", "stream") in catalog

    trading_flags = (
        "--session-id",
        "--int-account",
        "--allowlist",
        "--auto-login",
        "--credentials-file",
        "--device-file",
        "--session-file",
    )
    quotecast_flags = ("--user-token", "--quotecast-file")

    # Root --help has neither Trading nor Quotecast flags
    assert main(["--help"]) == 0
    root_help = capsys.readouterr().out
    assert "trading" in root_help and "quotecast" in root_help
    for flag in (*trading_flags, *quotecast_flags):
        assert flag not in root_help

    # trading --help has Trading flags and ZERO Quotecast flags
    assert main(["trading", "--help"]) == 0
    trading_help = capsys.readouterr().out
    assert "--allowlist" in trading_help and "--session-id" in trading_help
    for flag in quotecast_flags:
        assert flag not in trading_help

    # quotecast --help has Quotecast flags and ZERO Trading flags
    assert main(["quotecast", "--help"]) == 0
    qc_help = capsys.readouterr().out
    assert "--user-token" in qc_help and "--quotecast-file" in qc_help
    for flag in trading_flags:
        assert flag not in qc_help

    # Cross-namespace flags are rejected with exit code 2
    assert main(["quotecast", "--allowlist", "read-only", "config-show"]) == 2
    capsys.readouterr()
    assert main(["trading", "--user-token", "12345", "config-show"]) == 2
    capsys.readouterr()

    for path in (
        ("quotecast", "config-setup"),
        ("quotecast", "config-show"),
        ("quotecast", "config-clear"),
        ("quotecast", "chart"),
        ("quotecast", "quote"),
        ("quotecast", "stream"),
        ("quotecast", "schema"),
    ):
        rc = main([*path, "--help"])
        captured = capsys.readouterr()
        assert rc == 0, f"--help failed for {path}: {captured.err}"
        assert captured.out.strip()


def test_schema_is_strictly_per_namespace(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["schema"]) == 2
    capsys.readouterr()

    rc = main(["--output", "json", "quotecast", "schema"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    qc_commands = {row["command"] for row in json.loads(captured.out)}
    assert qc_commands == {"quotecast.chart", "quotecast.quote", "quotecast.stream"}

    rc = main(["--output", "json", "trading", "schema"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    trading_commands = {row["command"] for row in json.loads(captured.out)}
    assert not any(cmd.startswith("quotecast") for cmd in trading_commands)

    rc = main(["quotecast", "schema", "chart"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    detail = json.loads(captured.out)
    assert detail["command"] == "quotecast.chart"
    assert detail["cli"] == "degiro-connector quotecast chart"


def test_loads_shared_config_json_and_ignores_trading_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.json").write_text(
        json.dumps(
            {
                "timeout": 42.0,
                "output": "json",
                "csv_delimiter": ";",
                "allowlist": "read-only",
                "auto_login": False,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))

    rc = main(["quotecast", "config-show"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    payload = json.loads(captured.out)
    assert payload["settings"]["timeout"] == {"value": 42.0, "source": "file"}
    assert payload["settings"]["output"]["value"] == "json"
    assert payload["settings"]["csv_delimiter"]["value"] == ";"
    assert "allowlist" not in payload["settings"]


# ---------------------------------------------------------------------------
# quotecast config & token resolution
# ---------------------------------------------------------------------------


def test_quotecast_config_lifecycle_and_permissions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))

    rc = main(["--output", "json", "quotecast", "config-show"])
    captured = capsys.readouterr()
    assert rc == 0
    payload = json.loads(captured.out)["quotecast_file"]
    assert payload["path"] == str(cfg_dir / "quotecast.json")
    assert payload["exists"] is False
    assert payload["active_source"] == "none"
    assert payload["user_token"] is None

    # Save token with flag AFTER subcommand
    rc = main(
        ["--output", "json", "quotecast", "config-setup", "--user-token", "1234567"]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert "1234567" not in captured.out
    qc_file = cfg_dir / "quotecast.json"
    assert qc_file.exists()
    if os.name == "posix":
        assert stat.S_IMODE(qc_file.stat().st_mode) == 0o600
    assert json.loads(qc_file.read_text(encoding="utf-8")) == {"user_token": 1234567}

    # Save token with flag BEFORE subcommand
    rc = main(
        ["--output", "json", "quotecast", "--user-token", "7654321", "config-setup"]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert "7654321" not in captured.out
    assert json.loads(qc_file.read_text(encoding="utf-8")) == {"user_token": 7654321}

    rc = main(["--output", "json", "quotecast", "config-show"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "7654321" not in captured.out
    assert json.loads(captured.out)["quotecast_file"]["active_source"] == "file"
    assert json.loads(captured.out)["quotecast_file"]["user_token"] == "***"

    monkeypatch.setenv("DEGIRO_USER_TOKEN", "2222222")
    rc = main(["--output", "json", "quotecast", "config-show"])
    assert rc == 0
    assert (
        json.loads(capsys.readouterr().out)["quotecast_file"]["active_source"] == "env"
    )

    rc = main(
        ["--output", "json", "quotecast", "--user-token", "3333333", "config-show"]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "3333333" not in out
    assert json.loads(out)["quotecast_file"]["active_source"] == "cli"

    rc = main(["--output", "json", "quotecast", "config-clear"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["quotecast_file"]["action"] == "deleted"
    assert not qc_file.exists()

    rc = main(["--output", "json", "quotecast", "config-clear"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["quotecast_file"]["action"] == "absent"


def test_quotecast_config_tty_prompt_and_non_tty_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    rc = main(["quotecast", "config-setup"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "TTY" in captured.err

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "987654")
    monkeypatch.setattr("builtins.input", lambda: "")
    rc = main(["--output", "json", "quotecast", "config-setup"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "987654" not in captured.out
    assert json.loads(captured.out)["quotecast_file"]["action"] == "saved"


def test_quotecast_file_env_override_and_insecure_perms_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    env_file = tmp_path / "env_qc.json"
    flag_file = tmp_path / "flag_qc.json"
    env_file.write_text(json.dumps({"user_token": 11111}), encoding="utf-8")
    flag_file.write_text(json.dumps({"user_token": 22222}), encoding="utf-8")
    if os.name == "posix":
        os.chmod(env_file, 0o644)
        os.chmod(flag_file, 0o600)

    monkeypatch.setenv("DEGIRO_QUOTECAST_FILE", str(env_file))
    rc = main(["--output", "json", "quotecast", "config-show"])
    captured = capsys.readouterr()
    assert rc == 0
    assert json.loads(captured.out)["quotecast_file"]["path"] == str(env_file)
    if os.name == "posix":
        assert "overly permissive mode" in captured.err

    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "--quotecast-file",
            str(flag_file),
            "config-show",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert json.loads(captured.out)["quotecast_file"]["path"] == str(flag_file)


def test_auth_logout_leaves_quotecast_file_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    qc_file = cfg_dir / "quotecast.json"
    session_file = cfg_dir / "session.json"
    cfg_dir.mkdir(parents=True)
    qc_file.write_text(json.dumps({"user_token": 55555}), encoding="utf-8")
    session_file.write_text(
        json.dumps({"session_id": "SID-1", "int_account": 1}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "degiro_connector.cli.trading.auth.api_logout",
        lambda *a, **kw: True,
    )

    rc = main(["--output", "json", "trading", "auth", "logout"])
    assert rc == 0
    capsys.readouterr()
    assert not session_file.exists()
    assert qc_file.exists()


def test_missing_user_token_exits_3_with_no_trading_calls(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(requests.Session, "request", _block_network)
    rc = main(["quotecast", "chart", "--issue-id", "360148977"])
    captured = capsys.readouterr()
    assert rc == 3
    assert "DEGIRO_USER_TOKEN" in captured.err
    assert "trading account get-client-details" in captured.err


def test_invalid_quotecast_file_raises_validation_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bad_file = tmp_path / "bad_qc.json"
    bad_file.write_text('{"user_token": "not-an-int"}', encoding="utf-8")
    rc = main(["quotecast", "--quotecast-file", str(bad_file), "config-show"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "Invalid quotecast file" in captured.err


# ---------------------------------------------------------------------------
# quotecast chart
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("series_payload", "expected_kind", "expected_header"),
    [
        (_price_series(), "price", "price"),
        (_volume_series(), "volume", "volume"),
        (_ohlc_series(), "ohlc", "open"),
        (_info_series(), "info", "example corp"),
        (_raw_series(), "raw", "foo"),
    ],
)
def test_chart_single_series_variants_json_table_csv(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    series_payload: dict[str, Any],
    expected_kind: str,
    expected_header: str,
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")
    body = _jsonp(_sample_chart_payload(series_payload))

    for fmt in ("json", "table", "csv"):
        transport = _FakeTransport(body=body)
        _install_mock_quotecast(monkeypatch, chart_transport=transport)
        rc = main(
            [
                "--output",
                fmt,
                "quotecast",
                "chart",
                "--issue-id",
                "360148977",
                "--kind",
                "price",
                "--period",
                "p1y",
                "--resolution",
                "p1m",
            ]
        )
        captured = capsys.readouterr()
        assert rc == 0, captured.err
        if fmt == "json":
            parsed = json.loads(captured.out)
            assert parsed["series"][0]["kind"] == expected_kind
            assert parsed["resolution"] == "P1M"
            assert transport.calls[0]["params"]["period"] == "P1Y"
            assert transport.calls[0]["params"]["resolution"] == "P1M"
        else:
            assert expected_header in captured.out.lower()


def test_chart_multi_series_presets_prefix_raw_series_and_extra_params(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")
    body = _jsonp(_sample_chart_payload(_info_series(), _price_series()))

    default_transport = _FakeTransport(body=body)
    _install_mock_quotecast(monkeypatch, chart_transport=default_transport)
    rc = main(["quotecast", "chart", "--issue-id", "360148977"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert "issueid:360148977" in captured.out
    assert "price:issueid:360148977" in captured.out
    assert default_transport.calls[0]["params"]["series"] == [
        "issueid:360148977",
        "price:issueid:360148977",
        "ohlc:issueid:360148977",
        "volume:issueid:360148977",
    ]
    assert default_transport.calls[0]["params"]["period"] == "P1D"
    assert default_transport.calls[0]["params"]["resolution"] == "PT60M"
    assert default_transport.calls[0]["params"]["culture"] == "fr-FR"
    assert default_transport.calls[0]["params"]["tz"] == "Europe/Paris"

    transport = _FakeTransport(body=body)
    _install_mock_quotecast(monkeypatch, chart_transport=transport)
    rc = main(
        [
            "--output",
            "csv",
            "--query-preset",
            "series",
            "quotecast",
            "chart",
            "--issue-id",
            "AAPL.BATS,E",
            "--prefix",
            "vwdkey",
            "--kind",
            "info",
            "--kind",
            "price",
            "--series",
            "volume:vwdkey:AAPL.BATS,E",
            "--extra-param",
            "foo=bar",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert "id,kind,expires,start,resolution" in captured.out
    assert transport.calls[0]["params"]["series"] == [
        "vwdkey:AAPL.BATS,E",
        "price:vwdkey:AAPL.BATS,E",
        "volume:vwdkey:AAPL.BATS,E",
    ]
    assert transport.calls[0]["params"]["foo"] == "bar"

    _install_mock_quotecast(monkeypatch, chart_transport=_FakeTransport(body=body))
    rc = main(
        [
            "--output",
            "json",
            "--query-preset",
            "price",
            "quotecast",
            "chart",
            "--issue-id",
            "360148977",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert [row["price"] for row in json.loads(captured.out)] == [100.5, 102.0]

    _install_mock_quotecast(monkeypatch, chart_transport=_FakeTransport(body=body))
    rc = main(
        [
            "--output",
            "json",
            "--query",
            "series[?kind=='price'].points[].price",
            "quotecast",
            "chart",
            "--issue-id",
            "360148977",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert json.loads(captured.out) == [100.5, 102.0]


def test_chart_validation_json_and_schema(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")

    for bad_args in (
        ["quotecast", "chart"],
        ["quotecast", "chart", "--kind", "price"],
        [
            "quotecast",
            "chart",
            "--issue-id",
            "360148977",
            "--extra-param",
            "missing_eq",
        ],
    ):
        rc = main(bad_args)
        assert rc == 2
        capsys.readouterr()

    body = _jsonp(_sample_chart_payload(_price_series()))
    _install_mock_quotecast(monkeypatch, chart_transport=_FakeTransport(body=body))
    rc = main(
        [
            "--output",
            "json",
            "--json",
            '{"issue_id":"360148977","kind":["price"],"period":"p1d"}',
            "quotecast",
            "chart",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert json.loads(captured.out)["series"][0]["kind"] == "price"

    rc = main(["quotecast", "schema", "chart"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    schema = json.loads(captured.out)
    assert schema["requires_auth"] is True
    preset_names = {p["name"] for p in schema["query_presets"]}
    assert {"series", "price", "volume", "ohlc", "info", "raw"} <= preset_names


# ---------------------------------------------------------------------------
# quotecast quote
# ---------------------------------------------------------------------------


def _stream_frames(*frames: dict[str, Any]) -> QuotecastResponse:
    return _make_response(json.dumps(list(frames)))


def test_quote_comma_vwd_id_metrics_heartbeats_and_multi_poll(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")
    stream_t = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-1"})),
            _make_response(""),
            _stream_frames({"m": "h"}),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "a_req", "v": ["AAPL.BATS,E.BidPrice", 2]},
                {"m": "un", "v": [1, 195.25]},
            ),
            _stream_frames({"m": "un", "v": [2, 195.10]}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_t])
    out_file = tmp_path / "quote.json"

    rc = main(
        [
            "--output",
            "json",
            "--out",
            str(out_file),
            "quotecast",
            "quote",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "last-price",
            "--metric",
            "BID_PRICE",
            "--polls",
            "2",
            "--max-heartbeats",
            "2",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert captured.out == ""
    rows = json.loads(out_file.read_text(encoding="utf-8"))
    assert len(rows) == 1
    assert rows[0]["vwd_id"] == "AAPL.BATS,E"
    assert rows[0]["LastPrice"] == 195.25
    assert rows[0]["BidPrice"] == 195.10
    control = json.loads(stream_t.calls[1]["data"])["controlData"]
    assert "a_req(AAPL.BATS,E.LastPrice);" in control
    assert "a_req(AAPL.BATS,E.BidPrice);" in control


def test_quote_max_heartbeats_json_subscriptions_and_schema(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")
    stream_t = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-HB"})),
            _make_response(""),
            _stream_frames({"m": "h"}),
            _stream_frames({"m": "h"}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_t])
    rc = main(
        [
            "--output",
            "json",
            "--json",
            '{"subscriptions":{"360015751":["LastPrice"]},"max_heartbeats":1}',
            "quotecast",
            "quote",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert json.loads(captured.out) == []

    rc = main(["quotecast", "schema", "quote"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert json.loads(captured.out)["requires_auth"] is True


# ---------------------------------------------------------------------------
# quotecast stream
# ---------------------------------------------------------------------------


def test_stream_ndjson_snapshot_and_csv_deterministic_header(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")

    stream_json = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-J"})),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "a_req", "v": ["AAPL.BATS,E.LastVolume", 2]},
                {"m": "un", "v": [1, 190.0]},
            ),
            _stream_frames({"m": "un", "v": [2, 1000.0]}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_json])
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "LastPrice",
            "--metric",
            "LastVolume",
            "--max-batches",
            "2",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    lines = [json.loads(line) for line in captured.out.splitlines()]
    assert len(lines) == 2
    assert lines[0]["LastPrice"] == 190.0
    assert lines[0]["LastVolume"] is None
    assert lines[1]["LastVolume"] == 1000.0

    stream_csv = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-C"})),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "a_req", "v": ["AAPL.BATS,E.LastVolume", 2]},
                {"m": "un", "v": [1, 190.0]},
            ),
            _stream_frames({"m": "un", "v": [2, 1000.0]}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_csv])
    csv_out = tmp_path / "stream.csv"
    rc = main(
        [
            "--output",
            "csv",
            "--csv-delimiter",
            ";",
            "--columns",
            "vwd_id,LastPrice,LastVolume",
            "--out",
            str(csv_out),
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "LastPrice",
            "--metric",
            "LastVolume",
            "--max-batches",
            "2",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert csv_out.read_text(encoding="utf-8").splitlines() == [
        "vwd_id;LastPrice;LastVolume",
        "AAPL.BATS,E;190.0;",
        "AAPL.BATS,E;190.0;1000.0",
    ]


def test_stream_batch_mode_unregistration_heartbeats_and_plain_table(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")
    stream_t = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-B"})),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "un", "v": [1, 200.5]},
            ),
            _stream_frames({"m": "h"}),
            _stream_frames({"m": "a_rel", "v": ["AAPL.BATS,E.LastPrice", 1]}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_t])
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "LastPrice",
            "--mode",
            "batch",
            "--include-heartbeats",
            "--max-batches",
            "3",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    events = [json.loads(line)["event"] for line in captured.out.splitlines()]
    assert events == ["update", "heartbeat", "unregistered"]

    stream_tbl = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-T"})),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "un", "v": [1, 201.0]},
            ),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_tbl])
    rc = main(
        [
            "--output",
            "table",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "LastPrice",
            "--no-live",
            "--max-batches",
            "1",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert "AAPL.BATS,E" in captured.out
    assert "201.0" in captured.out


def test_stream_reconnect_duration_timeout_keyboard_interrupt_and_schema(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")

    stream_rc = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-1"})),
            _make_response(""),
            _stream_frames({"m": "sr"}),
            _make_response(json.dumps({"sessionId": "QS-2"})),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "un", "v": [1, 205.0]},
            ),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_rc])
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "LastPrice",
            "--auto-reconnect",
            "--max-batches",
            "1",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert json.loads(captured.out)["LastPrice"] == 205.0

    stream_nr = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-1"})),
            _make_response(""),
            _stream_frames({"m": "sr"}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_nr])
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "LastPrice",
            "--no-auto-reconnect",
        ]
    )
    assert rc == 3
    capsys.readouterr()

    times = chain([100.0, 100.0], repeat(101.0))
    monkeypatch.setattr("time.monotonic", lambda: next(times))
    stream_to = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-TO"})),
            _make_response(""),
            DeGiroTransportError("timed out", requests.ReadTimeout("timeout")),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_to])
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "LastPrice",
            "--duration",
            "0.5",
        ]
    )
    assert rc == 0
    capsys.readouterr()

    stream_ki = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-KI"})),
            _make_response(""),
            KeyboardInterrupt(),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_ki])
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "LastPrice",
        ]
    )
    assert rc == 0
    capsys.readouterr()

    stream_js = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-JS"})),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "un", "v": [1, 210.0]},
            ),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_js])
    rc = main(
        [
            "--output",
            "json",
            "--json",
            '{"vwd_ids":["AAPL.BATS,E"],"metrics":["last-price"],"max_batches":1}',
            "quotecast",
            "stream",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert json.loads(captured.out)["LastPrice"] == 210.0

    rc = main(["quotecast", "schema", "stream"])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert json.loads(captured.out)["requires_auth"] is True


def test_chart_repeatable_issue_id_series_id_and_clean_errors(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")

    # Clean one-line validation error (no Pydantic URL noise)
    rc = main(["quotecast", "chart"])
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.err.strip() == (
        "Validation error: Provide at least one of --issue-id or --series."
    )
    assert "errors.pydantic.dev" not in captured.err

    # Repeatable --issue-id with same kind includes series_id and auto-selects preset
    p1 = {
        "id": "price:issueid:360148977",
        "type": "time",
        "expires": "2026-06-01T12:00:00Z",
        "times": "2026-01-01T00:00:00Z/P1M",
        "data": [[0, 100.5]],
    }
    p2 = {
        "id": "price:issueid:360015751",
        "type": "time",
        "expires": "2026-06-01T12:00:00Z",
        "times": "2026-01-01T00:00:00Z/P1M",
        "data": [[0, 200.5]],
    }
    transport = _FakeTransport(body=_jsonp(_sample_chart_payload(p1, p2)))
    _install_mock_quotecast(monkeypatch, chart_transport=transport)
    rc = main(
        [
            "--output",
            "csv",
            "quotecast",
            "chart",
            "--issue-id",
            "360148977",
            "--issue-id",
            "360015751",
            "--kind",
            "price",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert transport.calls[0]["params"]["series"] == [
        "price:issueid:360148977",
        "price:issueid:360015751",
    ]
    lines = captured.out.splitlines()
    assert lines[0] == "series_id,timestamp,price"
    assert "price:issueid:360148977" in lines[1]
    assert "price:issueid:360015751" in lines[2]

    # Single-series price omits series_id
    single_t = _FakeTransport(body=_jsonp(_sample_chart_payload(p1)))
    _install_mock_quotecast(monkeypatch, chart_transport=single_t)
    rc = main(
        [
            "--output",
            "csv",
            "quotecast",
            "chart",
            "--issue-id",
            "360148977",
            "--kind",
            "price",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert captured.out.splitlines()[0] == "timestamp,price"


def test_subscribe_flag_merging_and_validation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")

    for bad_args in (
        ["quotecast", "quote"],
        ["quotecast", "quote", "--metric", "LastPrice"],
        ["quotecast", "quote", "--subscribe", "AAPL.BATS,E"],
        ["quotecast", "quote", "--subscribe", "AAPL.BATS,E="],
        ["quotecast", "quote", "--subscribe", "=LastPrice"],
        ["quotecast", "stream"],
        ["quotecast", "stream", "--metric", "LastPrice"],
    ):
        rc = main(bad_args)
        captured = capsys.readouterr()
        assert rc == 2, f"Expected exit 2 for {bad_args}, got {rc}"
        assert "errors.pydantic.dev" not in captured.err

    stream_t = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-SUB"})),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "a_req", "v": ["360015751.HighPrice", 2]},
                {"m": "un", "v": [1, 199.5]},
                {"m": "un", "v": [2, 210.0]},
            ),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_t])
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "quote",
            "--subscribe",
            "AAPL.BATS,E=LastPrice,bid-price",
            "--subscribe",
            "360015751=high_price",
            "--vwd-id",
            "AAPL.BATS,E",
            "--metric",
            "LastVolume",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    control = json.loads(stream_t.calls[1]["data"])["controlData"]
    assert "a_req(AAPL.BATS,E.LastVolume);" in control
    assert "a_req(AAPL.BATS,E.LastPrice);" in control
    assert "a_req(AAPL.BATS,E.BidPrice);" in control
    assert "a_req(360015751.HighPrice);" in control
    assert control.count("a_req(AAPL.BATS,E.LastPrice);") == 1


def test_stream_evict_on_unsubscribe_flag(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "77777")

    # Default (evict_on_unsubscribe=True): unregistration clears metric
    stream_evict = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-EV1"})),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "a_req", "v": ["AAPL.BATS,E.BidPrice", 2]},
                {"m": "un", "v": [1, 190.0]},
                {"m": "un", "v": [2, 189.5]},
            ),
            _stream_frames({"m": "a_rel", "v": ["AAPL.BATS,E.BidPrice", 2]}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_evict])
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "stream",
            "--subscribe",
            "AAPL.BATS,E=LastPrice,BidPrice",
            "--max-batches",
            "2",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    lines = [json.loads(line) for line in captured.out.splitlines()]
    assert lines[0]["BidPrice"] == 189.5
    assert lines[1]["BidPrice"] is None

    # --no-evict-on-unsubscribe: metric stays in snapshot
    stream_keep = _FakeTransport(
        items=[
            _make_response(json.dumps({"sessionId": "QS-EV2"})),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.BATS,E.LastPrice", 1]},
                {"m": "a_req", "v": ["AAPL.BATS,E.BidPrice", 2]},
                {"m": "un", "v": [1, 190.0]},
                {"m": "un", "v": [2, 189.5]},
            ),
            _stream_frames({"m": "a_rel", "v": ["AAPL.BATS,E.BidPrice", 2]}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[stream_keep])
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "stream",
            "--subscribe",
            "AAPL.BATS,E=LastPrice,BidPrice",
            "--no-evict-on-unsubscribe",
            "--max-batches",
            "2",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    lines = [json.loads(line) for line in captured.out.splitlines()]
    assert lines[1]["BidPrice"] == 189.5


@pytest.mark.parametrize(
    "command",
    [["quote"], ["stream", "--max-batches", "1"]],
)
def test_rejected_symbol_is_warned_about_and_valid_quote_is_shown(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
) -> None:
    transport = _FakeTransport(
        [
            _make_response('{"sessionId":"sid-12345"}'),
            _make_response(""),
            _make_response('[{"m":"d","v":["BAD.LastPrice"]}]'),
            _make_response(
                '[{"m":"a_req","v":["GOOD.LastPrice",1]},{"m":"un","v":[1,10]}]'
            ),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[transport])
    symbols = ["--vwd-id", "GOOD", "--vwd-id", "BAD", "--metric", "LastPrice"]

    rc = main(
        ["--output", "json", "quotecast", "--user-token", "1", *command, *symbols]
    )

    captured = capsys.readouterr()
    assert rc == 0
    assert "10.0" in captured.out
    assert "BAD.LastPrice" in captured.err


def _run_csv_stream(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    mode: str = "snapshot",
) -> int:
    transport = _FakeTransport(
        [
            _make_response('{"sessionId":"sid-12345"}'),
            _make_response(""),
            _stream_frames(
                {"m": "a_req", "v": ["A.LastPrice", 1]},
                {"m": "a_req", "v": ["A.BidPrice", 2]},
                {"m": "un", "v": [2, 9]},
            ),
            _stream_frames({"m": "un", "v": [1, 10]}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[transport])
    options = ["--output", "csv", "--query", query, "quotecast", "--user-token", "1"]
    metrics = ["--metric", "LastPrice", "--metric", "BidPrice"]
    return main(
        [*options, "stream", "--vwd-id", "A", *metrics, "--mode", mode]
        + ["--max-batches", "2"]
    )


def test_csv_stream_with_query_has_every_column_from_the_start(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _run_csv_stream(monkeypatch, "[*]") == 0

    lines = [line.split(",")[:3] for line in capsys.readouterr().out.splitlines()]
    assert lines == [
        ["vwd_id", "LastPrice", "BidPrice"],
        ["A", "", "9.0"],
        ["A", "10.0", "9.0"],
    ]


def test_csv_stream_keeps_header_when_query_columns_change(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    query = (
        "[?metric=='BidPrice'].{id: vwd_id, bid: value} || "
        "[?metric=='LastPrice'].{last: value, id: vwd_id}"
    )
    assert _run_csv_stream(monkeypatch, query, mode="batch") == 0

    captured = capsys.readouterr()
    assert captured.out.splitlines() == ["id,bid", "A,9.0", "A,"]
    assert "last" in captured.err


@pytest.mark.parametrize("polls", ["slow", "resetting"])
def test_stream_duration_is_not_overrun(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    polls: str,
) -> None:
    clock = [100.0]

    def advance(seconds: float) -> None:
        clock[0] += seconds

    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    monkeypatch.setattr("time.sleep", advance)
    poll_count = 0

    def fake_request(
        self: requests.Session, method: str, url: str, **kwargs: Any
    ) -> requests.Response:
        nonlocal poll_count
        response = requests.Response()
        response.status_code = 200
        response._content = b""
        if url.endswith("request_session"):
            response._content = b'{"sessionId":"s"}'
        elif method == "GET" and polls == "resetting":
            response._content = b'[{"m":"sr"}]'
        elif method == "GET":
            poll_count += 1
            if poll_count > 1:  # the server holds the request open
                advance(kwargs["timeout"])
                raise requests.ReadTimeout("timed out")
            advance(9.9)
            response._content = b'[{"m":"h"}]'
        return response

    monkeypatch.setattr(requests.Session, "request", fake_request)
    rc = main(
        ["--output", "json", "quotecast", "--user-token", "1", "stream"]
        + ["--vwd-id", "A", "--metric", "LastPrice", "--duration", "10"]
    )

    assert rc == 0, capsys.readouterr().err
    expected = 7.0 if polls == "resetting" else 10.0
    assert clock[0] - 100.0 == pytest.approx(expected, abs=0.01)


def test_stream_keeps_existing_out_file_until_it_has_a_result(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "capture.ndjson"
    out.write_text("earlier\n", encoding="utf-8")
    args = ["--output", "json", "--out", str(out), "quotecast", "stream"]
    args += ["--vwd-id", "AAPL", "--metric", "LastPrice", "--max-batches", "1"]

    # No token.
    assert main(args) == 3
    assert out.read_text(encoding="utf-8") == "earlier\n"

    # The only symbol is rejected by the first poll.
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "123")
    session = _make_response('{"sessionId":"S-1"}')
    rejected = _FakeTransport(
        [
            session,
            _make_response(""),
            _stream_frames({"m": "d", "v": ["AAPL.LastPrice"]}),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[rejected])
    assert main(args) == 1
    assert out.read_text(encoding="utf-8") == "earlier\n"

    # A capture that ends without quotes must not look like the earlier one.
    empty = _FakeTransport([session, _make_response(""), KeyboardInterrupt()])
    _install_mock_quotecast(monkeypatch, stream_transports=[empty])
    assert main(args) == 0
    assert out.read_text(encoding="utf-8") == ""
    capsys.readouterr()


def test_stream_reports_each_reconnect_on_stderr(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "123")
    monkeypatch.setattr("time.sleep", lambda _: None)
    session = _make_response('{"sessionId":"S"}')
    down = DeGiroTransportError("network down")
    quote = _stream_frames(
        {"m": "a_req", "v": ["AAPL.LastPrice", 1]}, {"m": "un", "v": [1, 5.0]}
    )
    control = _make_response("")
    items: list[QuotecastResponse | BaseException] = [
        session,
        control,
        _stream_frames({"m": "sr"}),
        down,
        session,
        control,
    ]
    args = ["--output", "json", "quotecast", "stream", "--vwd-id", "AAPL"]
    args += ["--metric", "LastPrice", "--max-batches", "1"]

    _install_mock_quotecast(
        monkeypatch, stream_transports=[_FakeTransport([*items, quote])]
    )
    assert main(args) == 0

    captured = capsys.readouterr()
    assert json.loads(captured.out)["LastPrice"] == 5.0
    first, second = captured.err.splitlines()
    assert "stream interrupted" in first and "reconnecting now" in first
    assert "network down" in second and "reconnecting in 1 s" in second

    # Reaching --duration is a normal end, not an interruption.
    clock = chain([100.0, 100.0], repeat(101.0))
    monkeypatch.setattr("time.monotonic", lambda: next(clock))
    _install_mock_quotecast(
        monkeypatch, stream_transports=[_FakeTransport([session, control, down])]
    )
    assert main([*args, "--duration", "0.5"]) == 0
    assert capsys.readouterr().err == ""


def test_quote_ignores_rejection_only_batch_for_max_heartbeats(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "123")
    session = _make_response('{"sessionId":"S"}')
    control = _make_response("")
    rejected = _stream_frames({"m": "d", "v": ["BAD.LastPrice"]})
    quote = _stream_frames(
        {"m": "a_req", "v": ["AAPL.LastPrice", 1]}, {"m": "un", "v": [1, 42.0]}
    )
    _install_mock_quotecast(
        monkeypatch,
        stream_transports=[_FakeTransport([session, control, rejected, quote])],
    )
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "quote",
            "--vwd-id",
            "AAPL",
            "--vwd-id",
            "BAD",
            "--metric",
            "LastPrice",
            "--max-heartbeats",
            "0",
        ]
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert "subscription rejected" in captured.err
    assert json.loads(captured.out)[0]["LastPrice"] == 42.0


@pytest.mark.parametrize("output_fmt", ["json", "csv", "table"])
def test_stream_query_with_projected_columns(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    output_fmt: str,
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "123")
    session = _make_response('{"sessionId":"S"}')
    control = _make_response("")
    quote = _stream_frames(
        {"m": "a_req", "v": ["AAPL.LastPrice", 1]}, {"m": "un", "v": [1, 77.5]}
    )
    _install_mock_quotecast(
        monkeypatch,
        stream_transports=[_FakeTransport([session, control, quote])],
    )
    rc = main(
        [
            "--output",
            output_fmt,
            "--query",
            "[].{sym: vwd_id, px: LastPrice}",
            "--columns",
            "px",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL",
            "--metric",
            "LastPrice",
            "--max-batches",
            "1",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "77.5" in out
    assert "AAPL" not in out
    if output_fmt == "json":
        assert json.loads(out) == {"px": 77.5}


def test_quotecast_config_set_does_not_echo_invalid_secret_input(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "super-secret-pw")
    rc = main(["quotecast", "config-setup"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "super-secret-pw" not in err
    assert "Invalid integer" in err


def test_stream_snapshot_include_heartbeats_and_query_max_batches(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "123")
    session = _make_response('{"sessionId":"S"}')
    control = _make_response("")
    heartbeat = _stream_frames({"m": "h"})
    _install_mock_quotecast(
        monkeypatch,
        stream_transports=[_FakeTransport([session, control, heartbeat])],
    )
    rc = main(
        [
            "--output",
            "json",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL",
            "--metric",
            "LastPrice",
            "--mode",
            "snapshot",
            "--include-heartbeats",
            "--max-batches",
            "1",
        ]
    )
    assert rc == 0
    hb_row = json.loads(capsys.readouterr().out)
    assert hb_row["event"] == "heartbeat"

    # --max-batches counts emitted rows after --query filtering
    miss = _stream_frames(
        {"m": "a_req", "v": ["AAPL.LastPrice", 1]}, {"m": "un", "v": [1, 10.0]}
    )
    hit = _stream_frames({"m": "un", "v": [1, 200.0]})
    _install_mock_quotecast(
        monkeypatch,
        stream_transports=[_FakeTransport([session, control, miss, hit])],
    )
    rc = main(
        [
            "--output",
            "json",
            "--query",
            "[?value > `100`]",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL",
            "--metric",
            "LastPrice",
            "--mode",
            "batch",
            "--max-batches",
            "1",
        ]
    )
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["value"] == 200.0


def test_quotecast_build_rich_table_renders_columns_and_rows() -> None:
    from degiro_connector.cli.quotecast.streaming import _rows_to_dataset
    from degiro_connector.cli.renderers import build_rich_table

    dataset = _rows_to_dataset(
        [{"vwd_id": "AAPL", "LastPrice": 123.5}],
        ["vwd_id", "LastPrice"],
    )
    table = build_rich_table(dataset, styled=True, no_header=False)
    assert [str(col.header) for col in table.columns] == ["vwd_id", "LastPrice"]
    assert table.row_count == 1


def test_stream_csv_snapshot_heartbeat_before_quote_keeps_columns(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "123")
    transport = _FakeTransport(
        [
            _make_response('{"sessionId":"sid-12345"}'),
            _make_response(""),
            _stream_frames({"m": "h"}),
            _stream_frames(
                {"m": "a_req", "v": ["AAPL.LastPrice", 1]},
                {"m": "un", "v": [1, 123.5]},
            ),
        ]
    )
    _install_mock_quotecast(monkeypatch, stream_transports=[transport])

    rc = main(
        [
            "--output",
            "csv",
            "quotecast",
            "stream",
            "--vwd-id",
            "AAPL",
            "--metric",
            "LastPrice",
            "--mode",
            "snapshot",
            "--include-heartbeats",
            "--max-batches",
            "2",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert "Warning:" not in captured.err
    lines = captured.out.splitlines()
    assert lines[0] == "vwd_id,LastPrice,request_duration_s,response_datetime_utc"
    assert len(lines) == 3
    assert lines[2].startswith("AAPL,123.5,")


def test_run_cli_handles_broken_pipe_cleanly(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from degiro_connector.cli import app as cli_app

    def _raise_pipe(_args: list[str]) -> None:
        raise BrokenPipeError("broken")

    class _FakeApp:
        def meta(self, args: list[str]) -> None:
            _raise_pipe(args)

    monkeypatch.setattr(cli_app, "build_app", lambda: (_FakeApp(), {}))
    rc = cli_app.run_cli(["quotecast", "schema"])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""


def test_deferred_file_flush_before_write_keeps_existing_file(tmp_path: Path) -> None:
    from degiro_connector.cli.quotecast.streaming import _DeferredFile

    target = tmp_path / "existing.csv"
    target.write_text("keep-me", encoding="utf-8")
    deferred = _DeferredFile(target)
    deferred.flush()
    deferred.close()
    assert target.read_text(encoding="utf-8") == "keep-me"


def test_quotecast_config_commands_validate_out_before_mutating(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    qc_file = tmp_path / "quotecast.json"
    out_dir = tmp_path / "is_a_dir"
    out_dir.mkdir()
    monkeypatch.setenv("DEGIRO_QUOTECAST_FILE", str(qc_file))

    rc_set = main(
        [
            "--out",
            str(out_dir),
            "quotecast",
            "--user-token",
            "123",
            "config-setup",
        ]
    )
    assert rc_set == 2
    assert not qc_file.exists()
    capsys.readouterr()

    qc_file.write_text('{"user_token": 123}', encoding="utf-8")
    rc_clear = main(["--out", str(out_dir), "quotecast", "config-clear"])
    assert rc_clear == 2
    assert qc_file.exists()
    capsys.readouterr()


_LAST_PRICE_FRAMES = (
    {"m": "a_req", "v": ["AAPL.LastPrice", 1]},
    {"m": "un", "v": [1, 123.5]},
)


def _run_stream(
    monkeypatch: pytest.MonkeyPatch,
    root_flags: list[str],
    *frames: QuotecastResponse,
    stream_flags: Sequence[str] = ("--max-batches", "1"),
) -> int:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "123")
    replies = [_make_response('{"sessionId":"sid-12345"}'), _make_response("")]
    _install_mock_quotecast(
        monkeypatch, stream_transports=[_FakeTransport([*replies, *frames])]
    )
    command = ["quotecast", "stream", "--vwd-id", "AAPL", "--metric", "LastPrice"]
    return main([*root_flags, *command, *stream_flags])


@pytest.fixture
def stream_presets(tmp_path: Path) -> Path:
    path = tmp_path / "presets.json"
    presets = {
        "quotecast.stream": {
            "px": {"query": "[*].{id: vwd_id, px: LastPrice}", "columns": ["px"]},
            "ids": {"query": "[*].{id: vwd_id}", "default": True},
        }
    }
    path.write_text(json.dumps(presets), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        (["--output", "csv", "--query-preset", "px"], "px\n123.5\n"),
        (["--output", "json", "--query-preset", "px"], '{"px":123.5}\n'),
        (["--output", "csv"], "id\nAAPL\n"),  # the user's default preset
        (["--output", "csv", "--query-preset", "px", "--columns", "id"], "id\nAAPL\n"),
        (["--output", "csv", "--query", "[*].{p: LastPrice}"], "p\n123.5\n"),
    ],
)
def test_stream_applies_query_presets(
    flags: list[str],
    expected: str,
    stream_presets: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = ["--query-presets-file", str(stream_presets), *flags]
    assert _run_stream(monkeypatch, root, _stream_frames(*_LAST_PRICE_FRAMES)) == 0
    assert capsys.readouterr().out == expected


def test_stream_json_ignores_the_default_preset(
    stream_presets: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = ["--query-presets-file", str(stream_presets), "--output", "json"]
    assert _run_stream(monkeypatch, root, _stream_frames(*_LAST_PRICE_FRAMES)) == 0
    assert json.loads(capsys.readouterr().out)["LastPrice"] == 123.5


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        (["--query", "[?LastPrice > `1`].LastPrice"], "123.5\n"),
        (["--columns", "LastPrice"], '{"LastPrice":null}\n{"LastPrice":123.5}\n'),
    ],
)
def test_heartbeat_before_a_quote_obeys_query_and_columns(
    flags: list[str],
    expected: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    batches = expected.count("\n")
    code = _run_stream(
        monkeypatch,
        ["--output", "json", *flags],
        _stream_frames({"m": "h"}),
        _stream_frames(*_LAST_PRICE_FRAMES),
        stream_flags=("--include-heartbeats", "--max-batches", str(batches)),
    )
    assert code == 0
    assert capsys.readouterr().out == expected


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("csv", ["vwd_id,LastPrice", "", "", "AAPL,123.5"]),
        ("table", ["heartbeat", "heartbeat", "123.5"]),
    ],
)
def test_heartbeats_share_the_stream_output(
    output: str,
    expected: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    heartbeat = _stream_frames({"m": "h"})
    code = _run_stream(
        monkeypatch,
        ["--output", output],
        heartbeat,
        heartbeat,
        _stream_frames(*_LAST_PRICE_FRAMES),
        stream_flags=("--include-heartbeats", "--max-batches", "3"),
    )
    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    if output == "csv":
        assert lines[0].startswith(expected[0]) and len(lines) == 4
        assert lines[-1].startswith(expected[-1])
    else:
        found = [word for line in lines for word in expected[1:] if word in line]
        assert found == expected


def test_live_table_keeps_the_tail_of_matching_rows(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    updates = [_stream_frames({"m": "un", "v": [1, v]}) for v in (22.5, 1.25, 33.5)]
    code = _run_stream(
        monkeypatch,
        [
            "--output",
            "table",
            "--query",
            "[?value > `5`].{\"[b]v\": value, id: '[b]x'}",
        ],
        _stream_frames(*_LAST_PRICE_FRAMES),
        *updates,
        stream_flags=("--live", "--mode", "batch", "--max-batches", "3"),
    )
    out = capsys.readouterr().out
    last_table = out[out.rindex("123.5") :]
    assert code == 0
    assert "22.5" in last_table and "33.5" in last_table
    assert "1.25" not in out  # filtered out, and not counted as a batch
    assert "[b]x" in last_table and "[b]v" in out  # data, not Rich markup


def test_stream_compiles_the_query_once_however_many_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import jmespath

    compile_expression = Mock(side_effect=jmespath.compile)
    monkeypatch.setattr(jmespath, "compile", compile_expression)
    counts = []
    for batches in (1, 3):
        compile_expression.reset_mock()
        code = _run_stream(
            monkeypatch,
            ["--output", "json", "--query", "[*].LastPrice"],
            *[_stream_frames(*_LAST_PRICE_FRAMES)] * batches,
            stream_flags=("--max-batches", str(batches)),
        )
        assert code == 0
        counts.append(compile_expression.call_count)
    assert counts[0] == counts[1] > 0


@pytest.mark.skipif(os.name != "posix", reason="Sends a real SIGTERM")
def test_sigterm_ends_a_stream_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    class _TerminatedWhilePolling(_FakeTransport):
        def request(self, method: str, url: str, **kwargs: Any) -> QuotecastResponse:
            if len(self.calls) == 2:
                os.kill(os.getpid(), signal.SIGTERM)
            return super().request(method, url, **kwargs)

    monkeypatch.setenv("DEGIRO_USER_TOKEN", "123")
    replies = [_make_response('{"sessionId":"sid-12345"}'), _make_response("")]
    transport = _TerminatedWhilePolling(replies)
    _install_mock_quotecast(monkeypatch, stream_transports=[transport])
    received: list[int] = []
    previous = signal.signal(signal.SIGTERM, lambda signum, _f: received.append(signum))
    try:
        command = ["quotecast", "stream", "--vwd-id", "AAPL", "--metric", "LastPrice"]
        assert main(command) == 0
        assert transport.closed and received == []
        os.kill(os.getpid(), signal.SIGTERM)  # the caller's handler is back
        assert received == [signal.SIGTERM]
    finally:
        signal.signal(signal.SIGTERM, previous)
