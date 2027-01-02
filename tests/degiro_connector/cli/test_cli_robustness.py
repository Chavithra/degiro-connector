"""The CLI exits cleanly and validates its input the same way everywhere."""

from __future__ import annotations

from collections.abc import Callable
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Annotated, Any, get_args, get_origin, get_type_hints
from unittest.mock import Mock

from cyclopts import Parameter
import pytest

from degiro_connector.cli import app as cli_app, main
from degiro_connector.cli.base import build_base_context
from degiro_connector.cli.presets import QueryPreset
from degiro_connector.cli.quotecast.streaming import _DeferredFile
from degiro_connector.cli.trading.app import build_trading_app
from degiro_connector.cli.quotecast.app import (
    build_quotecast_app,
    config_setup as quotecast_config_setup,
)
from degiro_connector.cli.trading.config import config_setup
from degiro_connector.cli.trading.runtime import (
    build_trading_context_from_base,
    open_trading_client,
    save_credentials,
    save_session,
)
from degiro_connector.core.exceptions import DeGiroHTTPError, SessionExpiredError
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.session import TradingSession

pytestmark = [pytest.mark.cli, pytest.mark.trading]

ALICE = Credentials(username="alice", password="alice-pw", int_account=111)


@pytest.fixture
def cfg_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "cfg"
    path.mkdir(mode=0o700)
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(path))
    return path


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> Mock:
    request = Mock(side_effect=AssertionError("a request was sent"))
    monkeypatch.setattr("requests.Session.request", request)
    monkeypatch.setenv("DEGIRO_SESSION_ID", "S-1")
    monkeypatch.setenv("DEGIRO_INT_ACCOUNT", "1")
    return request


# --- stdout that goes away (M18) ---------------------------------------------


def _run_cli(*args: str, stdout: int) -> tuple[int, str]:
    code = "import sys; from degiro_connector.cli import main; sys.exit(main())"
    done = subprocess.run(
        [sys.executable, "-c", code, *args],
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=subprocess.PIPE,
        timeout=60,
        text=True,
    )
    return done.returncode, done.stderr


@pytest.mark.skipif(os.name != "posix", reason="POSIX pipes")
@pytest.mark.parametrize(
    "args",
    [
        ["--output", "json", "trading", "schema"],  # more than one buffer
        ["--output", "json", "trading", "config-show"],  # less than one buffer
        ["trading", "--help"],
    ],
    ids=["large", "small", "help"],
)
def test_closed_pipe_is_a_quiet_success(args: list[str]) -> None:
    reader, writer = os.pipe()
    os.close(reader)
    try:
        assert _run_cli(*args, stdout=writer) == (0, "")
    finally:
        os.close(writer)


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
def test_full_disk_is_an_error_without_traceback() -> None:
    with open("/dev/full", "wb") as full:
        code, err = _run_cli("trading", "config-show", stdout=full.fileno())
    assert code == 1
    assert err.startswith("Error: ") and "Traceback" not in err


# --- --json and --request-list (M21) -----------------------------------------


@pytest.mark.parametrize(
    ("command", "payload"),
    [
        ("account get-update", [{"option": "portfolio", "last_updated": True}]),
        ("account get-update", [{"option": "portfolio", "lastUpdated": True}]),
        ("account get-update", {"request_list": [{"option": "x"}]}),
        ("notes create", {"product_id": True, "text": "t"}),
        ("notes edit", {"note_id": True, "text": "t"}),
        ("notes get", {"product_id": True}),
        ("notes get", True),
        ("favorites delete", {"list_id": True}),
        ("favorites move", {"list_id": 1, "position": True}),
        ("orders check limit", {"product_id": 1, "size": True, "price": 1}),
    ],
)
def test_json_payload_is_validated_by_the_real_models(
    command: str,
    payload: Any,
    cfg_dir: Path,
    no_network: Mock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--json", json.dumps(payload), "trading", *command.split()]) == 2
    assert capsys.readouterr().err.startswith("Validation error: ")
    no_network.assert_not_called()


@pytest.fixture
def updates(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    seen: list[Any] = []

    def _execute(_spec: Any, kwargs: dict[str, Any], _ctx: Any) -> dict[str, Any]:
        for item in kwargs["request_list"]:
            seen.append((item.option.value, item.last_updated))
        return {}

    monkeypatch.setattr("degiro_connector.cli.trading.reflect._execute_spec", _execute)
    return seen


@pytest.mark.parametrize("name", ["cashFunds", "CASH_FUNDS", "cash-funds"])
@pytest.mark.parametrize("key", ["last_updated", "lastUpdated"])
@pytest.mark.parametrize("via_json", [True, False])
def test_update_options_accept_the_same_names_everywhere(
    name: str, key: str, via_json: bool, cfg_dir: Path, updates: list[Any]
) -> None:
    payload = json.dumps([{"option": name, key: 3}])
    command = ["trading", "account", "get-update"]
    if via_json:
        assert main(["--json", payload, *command]) == 0
    else:
        assert main([*command, "--request-list", payload]) == 0
    assert updates == [("cashFunds", 3)]


# --- help and JSON files (M22) -----------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["config-setup", "--help"],
        ["config-setup", "-h"],
        ["config-setup", "--timeout", "3", "--help"],
        ["config-setup", "--out", "x", "--help"],
    ],
)
def test_setup_help_works_with_a_broken_configuration(
    args: list[str],
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (cfg_dir / "config.json").write_text("{bad")
    monkeypatch.setenv("DEGIRO_TIMEOUT", "soon")
    assert main(["trading", *args]) == 0
    assert "--import-credentials" in capsys.readouterr().out


CONTENTS: dict[str, Callable[[Path], object]] = {
    "directory": lambda path: path.mkdir(),
    "not-utf8": lambda path: path.write_bytes(b'{"a": "\xff"}'),
    "not-json": lambda path: path.write_text("{bad"),
    "not-object": lambda path: path.write_text("[1]"),
}


@pytest.mark.parametrize("content", CONTENTS)
@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("config.json", ["trading", "config-show"]),
        ("config.json", ["quotecast", "config-show"]),
        ("credentials.json", ["trading", "config-show"]),
        ("device.json", ["trading", "config-show"]),
        ("session.json", ["trading", "config-show"]),
        ("quotecast.json", ["quotecast", "config-show"]),
        ("query_presets.json", ["--query-preset", "x", "trading", "config-show"]),
    ],
)
def test_unreadable_json_file_exits_2_and_is_named(
    name: str,
    args: list[str],
    content: str,
    cfg_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    CONTENTS[content](cfg_dir / name)
    assert main(args) == 2
    err = capsys.readouterr().err
    assert str(cfg_dir / name) in err and "Traceback" not in err


def test_json_argument_file_must_be_utf8(
    cfg_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "args.json"
    path.write_bytes(b"\xff")
    assert main(["--json", f"@{path}", "trading", "notes", "get"]) == 2
    assert str(path) in capsys.readouterr().err


# --- --out through a symlink (M23) -------------------------------------------


@pytest.mark.skipif(os.name != "posix", reason="POSIX symlinks")
def test_stream_output_follows_a_dangling_symlink(tmp_path: Path) -> None:
    link = tmp_path / "latest.csv"
    target = tmp_path / "new" / "dir" / "quotes.csv"
    link.symlink_to(target)
    sink = _DeferredFile(link)
    sink.write("a\n")
    sink.close()
    assert target.read_text() == "a\n"
    assert link.is_symlink()


# --- polish ------------------------------------------------------------------


def test_setup_int_account_overrides_imported_credentials(
    cfg_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_credentials(tmp_path / "alice.json", ALICE)
    login = Mock(return_value=TradingSession(session_id="S", int_account=222))
    monkeypatch.setattr(
        "degiro_connector.cli.trading.config.perform_interactive_login", login
    )
    source = str(tmp_path / "alice.json")
    flags = ["--import-credentials", source, "--int-account", "222", "--login"]
    assert main(["trading", "config-setup", *flags]) == 0
    assert login.call_args.args[0].int_account == 222


@pytest.mark.parametrize("timeout", [0, -1, "nan", "inf"])
@pytest.mark.parametrize("via_json", [True, False])
def test_company_logo_timeout_is_validated(
    timeout: object,
    via_json: bool,
    cfg_dir: Path,
    tmp_path: Path,
    no_network: Mock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    command = ["trading", "company", "get-company-logo"]
    out = ["--out", str(tmp_path / "logo.png")]
    if via_json:
        value = float(timeout) if isinstance(timeout, str) else timeout
        payload = {"product_isin": "US0378331005", "request_timeout": value}
        args = [*out, "--json", json.dumps(payload), *command]
    else:
        isin = ["--product-isin", "US0378331005"]
        args = [*out, *command, *isin, f"--request-timeout={timeout}"]
    assert main(args) == 2
    assert "imeout must be a finite positive number" in capsys.readouterr().err


@pytest.mark.parametrize("namespace", ["trading", "quotecast"])
def test_schema_validates_output_options(
    namespace: str, cfg_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--out", str(tmp_path), namespace, "schema"]) == 2
    assert "directory" in capsys.readouterr().err


@pytest.mark.parametrize(
    "target", ["Trading.Account.Get-Update", " account.get-update ", "ACCOUNT GET-INFO"]
)
def test_trading_schema_target_ignores_case_and_spaces(
    target: str, cfg_dir: Path
) -> None:
    assert main(["trading", "schema", target]) == 0


def test_preset_columns_must_not_be_empty() -> None:
    with pytest.raises(ValueError, match="columns"):
        QueryPreset(name="x", query="a", columns=[])


def test_quotecast_json_with_extra_arguments_says_so(
    cfg_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["--json", "{}", "quotecast", "chart", "--issue-id", "1"]
    assert main(args) == 2
    err = capsys.readouterr().err
    assert "--json cannot be combined with extra arguments ('--issue-id 1')" in err


@pytest.mark.parametrize("renewal_fails", [True, False])
def test_expired_session_message_matches_what_happened(
    renewal_fails: bool,
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    save_credentials(cfg_dir / "credentials.json", ALICE)
    save_session(cfg_dir / "session.json", TradingSession("SID-OLD", 111))
    monkeypatch.setattr(
        "degiro_connector.trading.transport.TradingTransport._request_with_session",
        Mock(side_effect=SessionExpiredError("expired")),
    )
    monkeypatch.setattr(
        "degiro_connector.cli.trading.runtime.authenticate",
        Mock(side_effect=SessionExpiredError("new session refused")),
    )
    with pytest.raises(SessionExpiredError):
        with open_trading_client(
            build_trading_context_from_base(build_base_context())
        ) as client:
            if renewal_fails:
                client.account.get_info()  # a read: renewed, then retried
            else:
                client.favorites.create("x")  # a write: never retried
    err = capsys.readouterr().err
    assert ("was not retried" in err) is not renewal_fails
    assert "expired and was removed" in err
    assert not (cfg_dir / "session.json").exists()


def test_exit_code_of_a_failure_survives_a_closed_pipe(
    cfg_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        "degiro_connector.cli.trading.reflect._execute_spec",
        Mock(side_effect=DeGiroHTTPError(500, "https://x")),
    )
    with monkeypatch.context() as patch:
        patch.setattr("sys.stdout.flush", Mock(side_effect=BrokenPipeError))
        assert main(["trading", "account", "get-info"]) == 1
    assert "HTTP 500" in capsys.readouterr().err


# --- shared context, flag lists and presets ----------------------------------


def _flags(function: Callable[..., Any] | None) -> tuple[set[str], set[str]]:
    """Return the value flags and the boolean flags that Cyclopts gives *function*."""
    assert function is not None
    values: set[str] = set()
    booleans: set[str] = set()
    hints = get_type_hints(function, include_extras=True)
    for name, param in inspect.signature(function).parameters.items():
        if param.kind is not inspect.Parameter.KEYWORD_ONLY:
            continue
        annotation = hints[name]
        # Python 3.10 wraps the hint of a ``None`` default in ``Optional``.
        for arg in get_args(annotation):
            if get_origin(arg) is Annotated:
                annotation = arg
        hint, *extras = get_args(annotation) or (annotation,)
        names = [list(e.name)[0] for e in extras if isinstance(e, Parameter) and e.name]
        flag = names[0] if names else "--" + name.replace("_", "-")
        if bool in (hint, *get_args(hint)):
            booleans |= {flag, "--no-" + flag.removeprefix("--")}
        else:
            values.add(flag)
    return values, booleans


def test_setup_flag_lists_match_the_commands() -> None:
    """``config-setup`` arguments are sorted by hardcoded lists: keep them exact."""
    app, _ = cli_app.build_app()
    root_values, root_booleans = _flags(app.meta.default_command)
    assert root_values == cli_app._ROOT_META_VALUE_FLAGS
    assert root_booleans == cli_app._ROOT_META_BOOL_FLAGS

    trading, _ = build_trading_app()
    trading_values, _ = _flags(trading.meta.default_command)
    assert trading_values == cli_app._TRADING_META_VALUE_FLAGS

    quotecast, _ = build_quotecast_app()
    quotecast_values, _ = _flags(quotecast.meta.default_command)
    assert quotecast_values == cli_app._QUOTECAST_META_VALUE_FLAGS
    quotecast_setup_values, _ = _flags(quotecast_config_setup)
    assert quotecast_setup_values == cli_app._ROOT_SHARED_VALUE_FLAGS

    setup_values, setup_booleans = _flags(config_setup)
    shared = cli_app._ROOT_SHARED_VALUE_FLAGS | cli_app._TRADING_SETUP_VALUE_FLAGS
    assert setup_values == shared
    only_root = cli_app._ROOT_META_ONLY_VALUE_FLAGS | cli_app._ROOT_META_ONLY_BOOL_FLAGS
    assert not only_root & (setup_values | setup_booleans)


@pytest.mark.parametrize("command", [["config-show"], ["schema"]])
def test_config_file_is_read_once(
    command: list[str], cfg_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = cfg_dir / "config.json"
    path.write_text('{"allowlist": "read-only"}', encoding="utf-8")
    reads: list[Path] = []
    real_read = Path.read_text

    def _read(self: Path, *args: Any, **kwargs: Any) -> str:
        reads.append(self)
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _read)
    assert main(["--output", "json", "trading", *command]) == 0
    assert reads.count(path) == 1


def test_chart_presets_do_not_depend_on_building_the_app() -> None:
    code = (
        "from degiro_connector.cli.presets import list_presets_for_command as f;"
        "print([p.name for p in f('quotecast.chart')])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert "ohlc" in result.stdout


def test_empty_allowlist_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["trading", "--allowlist", " , ", "config-show"]) == 2
    assert "Allowlist cannot be empty" in capsys.readouterr().err
