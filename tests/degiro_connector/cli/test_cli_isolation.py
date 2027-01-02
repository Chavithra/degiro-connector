"""The CLI never mixes DEGIRO users and never lets server text drive the terminal."""

from __future__ import annotations

from collections.abc import Callable
import io
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from rich.console import Console

from degiro_connector.cli import main
from degiro_connector.cli.output import emit_error
from degiro_connector.cli.quotecast.streaming import _warn_reconnect, _warn_rejected
from degiro_connector.cli.renderers import build_rich_table, render_csv, render_table
from degiro_connector.cli.tabular import ColumnSpec, TableDataset
from degiro_connector.cli.trading.runtime import (
    load_saved_device,
    load_saved_session,
    save_credentials,
    save_device,
    save_session,
)
from degiro_connector.core.exceptions import SessionExpiredError
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.login import RememberedDevice
from degiro_connector.trading.models.session import TradingSession

pytestmark = [pytest.mark.cli, pytest.mark.trading]

TOTP = "JBSWY3DPEHPK3PXP"
DEVICE = RememberedDevice(
    user_tokens=[{"token": "alice-tok"}],
    device_cookies={"deviceUUID": "alice-uuid"},
    device_id="alice-uuid",
)
ALICE_SESSION = TradingSession(session_id="SID-ALICE", int_account=111)
ALICE = Credentials(
    username="alice", password="alice-pw", totp_secret_key=TOTP, int_account=111
)
BOB = Credentials(username="bob", password="bob-pw")


@pytest.fixture
def cfg_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "cfg"
    path.mkdir(mode=0o700)
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(path))
    return path


@pytest.fixture
def logins(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Record each login instead of sending it; its session is ``SID-<user>``."""
    calls: list[dict[str, Any]] = []

    def _authenticate(creds: Credentials, **kwargs: Any) -> TradingSession:
        calls.append({"creds": creds, **kwargs})
        return TradingSession(session_id=f"SID-NEW-{creds.username}", int_account=222)

    for module in ("auth", "runtime"):
        monkeypatch.setattr(
            f"degiro_connector.cli.trading.{module}.authenticate", _authenticate
        )
    return calls


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the session id used by each Trading request."""
    used: list[str] = []

    def _request(
        _transport: Any, session: TradingSession, *_args: Any, **_kwargs: Any
    ) -> Mock:
        used.append(session.session_id)
        return Mock(parse_dict=lambda: {"data": {}})

    monkeypatch.setattr(
        "degiro_connector.trading.transport.TradingTransport._request_with_session",
        _request,
    )
    return used


def _as_env_user(monkeypatch: pytest.MonkeyPatch, creds: Credentials) -> None:
    monkeypatch.setenv("DEGIRO_USERNAME", creds.username)
    monkeypatch.setenv("DEGIRO_PASSWORD", creds.password.get_secret_value())


def _answer(
    monkeypatch: pytest.MonkeyPatch, *, secrets: list[str], inputs: list[str]
) -> None:
    secret, text = iter(secrets), iter(inputs)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("getpass.getpass", lambda _p="": next(secret))
    monkeypatch.setattr("builtins.input", lambda _p="": next(text))


def _owner(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8")).get("username")


# --- credentials (H9) --------------------------------------------------------


def test_setup_for_another_user_inherits_no_secret(
    cfg_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds_file = cfg_dir / "credentials.json"
    save_credentials(creds_file, ALICE)

    # Enter at the password prompt must not reuse alice's password.
    _answer(monkeypatch, secrets=["", ""], inputs=[""])
    assert main(["trading", "config-setup", "--username", "bob"]) == 2
    assert json.loads(creds_file.read_text())["username"] == "alice"

    _answer(monkeypatch, secrets=["bob-pw", ""], inputs=[""])
    assert main(["trading", "config-setup", "--username", "bob"]) == 0
    saved = json.loads(creds_file.read_text())
    assert saved == {"username": "bob", "password": "bob-pw"}


def test_wizard_for_another_user_inherits_no_secret(
    cfg_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds_file = cfg_dir / "credentials.json"
    save_credentials(creds_file, ALICE)
    _answer(
        monkeypatch,
        secrets=["bob-pw", ""],
        inputs=["bob", "", "", "", "", "", "", "", "n", "n"],
    )
    assert main(["trading", "config-setup"]) == 0
    saved = json.loads(creds_file.read_text())
    assert saved == {"username": "bob", "password": "bob-pw"}


def test_setup_for_the_same_user_keeps_secrets(
    cfg_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds_file = cfg_dir / "credentials.json"
    save_credentials(creds_file, ALICE)
    before = creds_file.read_text()
    _answer(monkeypatch, secrets=["", ""], inputs=[""])
    assert main(["trading", "config-setup", "--username", "alice"]) == 0
    assert creds_file.read_text() == before


# --- device.json (H10) -------------------------------------------------------


def _login_from_env(monkeypatch: pytest.MonkeyPatch) -> int:
    _as_env_user(monkeypatch, BOB)
    return main(["trading", "auth", "login"])


def _login_with_flag(monkeypatch: pytest.MonkeyPatch) -> int:
    _answer(monkeypatch, secrets=["bob-pw"], inputs=[])
    return main(["trading", "auth", "login", "--username", "bob"])


def _setup_username_login(monkeypatch: pytest.MonkeyPatch) -> int:
    _answer(monkeypatch, secrets=["bob-pw", ""], inputs=[""])
    return main(["trading", "config-setup", "--username", "bob", "--login"])


def _setup_import_login(monkeypatch: pytest.MonkeyPatch) -> int:
    path = Path.cwd() / "bob.json"
    save_credentials(path, BOB)
    return main(
        ["trading", "config-setup", "--import-credentials", str(path), "--login"]
    )


def _auto_login(monkeypatch: pytest.MonkeyPatch) -> int:
    _as_env_user(monkeypatch, BOB)
    return main(["trading", "account", "get-info"])


LOGINS = [
    _login_from_env,
    _login_with_flag,
    _setup_username_login,
    _setup_import_login,
    _auto_login,
]


@pytest.mark.parametrize("has_credentials", [True, False])
@pytest.mark.parametrize("login", LOGINS)
def test_device_of_another_user_is_not_sent(
    login: Callable[[pytest.MonkeyPatch], int],
    has_credentials: bool,
    cfg_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
    sent: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    save_device(cfg_dir / "device.json", DEVICE, username="alice")
    if has_credentials:
        save_credentials(cfg_dir / "credentials.json", ALICE)
    assert login(monkeypatch) == 0, capsys.readouterr().err
    assert [call["creds"].username for call in logins] == ["bob"]
    assert logins[0]["device"] is None
    assert "another DEGIRO user" in capsys.readouterr().err
    assert _owner(cfg_dir / "session.json") == "bob"
    assert _owner(cfg_dir / "device.json") == "alice"  # kept for alice


@pytest.mark.parametrize("login", LOGINS)
def test_untagged_device_belongs_to_the_saved_credentials(
    login: Callable[[pytest.MonkeyPatch], int],
    cfg_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
    sent: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Files written by an older version do not say whose they are."""
    monkeypatch.chdir(tmp_path)
    (cfg_dir / "device.json").write_text(DEVICE.model_dump_json())
    save_credentials(cfg_dir / "credentials.json", ALICE)
    assert login(monkeypatch) == 0, capsys.readouterr().err
    assert logins[0]["device"] is None


def test_untagged_device_outlives_cleared_credentials_as_their_users(
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
) -> None:
    (cfg_dir / "device.json").write_text(DEVICE.model_dump_json())
    save_credentials(cfg_dir / "credentials.json", ALICE)
    assert main(["trading", "config-clear", "--credentials"]) == 0
    assert _login_from_env(monkeypatch) == 0
    assert logins[0]["device"] is None


@pytest.mark.parametrize("tagged", [True, False])
def test_device_of_the_same_user_is_sent(
    tagged: bool,
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
) -> None:
    device_file = cfg_dir / "device.json"
    if tagged:
        save_device(device_file, DEVICE, username="alice")
    else:
        device_file.write_text(DEVICE.model_dump_json())
    _as_env_user(monkeypatch, ALICE)
    assert main(["trading", "auth", "login"]) == 0
    assert logins[0]["device"] == DEVICE


def test_remember_device_records_its_user(
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    save_credentials(cfg_dir / "credentials.json", ALICE)
    monkeypatch.setattr(
        "degiro_connector.cli.trading.config.remember_device", lambda *_a, **_k: DEVICE
    )
    assert (
        main(["--output", "json", "trading", "config-setup", "--remember-device"]) == 0
    )
    assert "alice-uuid" not in capsys.readouterr().out
    assert _owner(cfg_dir / "device.json") == "alice"
    assert _owner(cfg_dir / "session.json") == "alice"
    assert load_saved_device(cfg_dir / "device.json") == DEVICE

    assert main(["--output", "json", "trading", "config-show"]) == 0
    shown = capsys.readouterr().out
    assert "alice-uuid" not in shown
    assert json.loads(shown)["device_file"]["device_id"] == "***"


@pytest.mark.parametrize("action", ["clear", "import"])
def test_corrupt_credentials_can_be_cleared_or_replaced(
    action: str, cfg_dir: Path, tmp_path: Path
) -> None:
    creds_file = cfg_dir / "credentials.json"
    creds_file.write_text("{not-json")
    (cfg_dir / "device.json").write_text("{not-json")
    save_credentials(tmp_path / "bob.json", BOB)
    args = {
        "clear": ["config-clear", "--credentials"],
        "import": ["config-setup", "--import-credentials", str(tmp_path / "bob.json")],
    }
    assert main(["trading", *args[action]]) == 0
    assert creds_file.exists() is (action == "import")


# --- session.json (H10) ------------------------------------------------------


@pytest.mark.parametrize("tagged", [True, False])
def test_session_of_another_user_is_replaced_by_a_login(
    tagged: bool,
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
    sent: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_file = cfg_dir / "session.json"
    save_session(session_file, ALICE_SESSION, username="alice" if tagged else None)
    save_credentials(cfg_dir / "credentials.json", ALICE)
    _as_env_user(monkeypatch, BOB)

    assert main(["trading", "--no-auto-login", "account", "get-info"]) == 3
    assert (sent, logins) == ([], [])
    assert "another DEGIRO user" in capsys.readouterr().err

    assert main(["trading", "account", "get-info"]) == 0
    assert sent == ["SID-NEW-bob"]
    assert _owner(session_file) == "bob"


def test_new_credentials_do_not_take_over_the_saved_session(
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
    sent: list[str],
) -> None:
    save_session(cfg_dir / "session.json", ALICE_SESSION)
    save_credentials(cfg_dir / "credentials.json", ALICE)
    _answer(monkeypatch, secrets=["bob-pw", ""], inputs=[""])
    assert main(["trading", "config-setup", "--username", "bob"]) == 0
    assert main(["trading", "account", "get-info"]) == 0
    assert sent == ["SID-NEW-bob"]


@pytest.mark.parametrize("owner", ["alice", None])
@pytest.mark.parametrize("credentials", ["env", "file", "none"])
def test_session_is_used_when_no_other_user_is_active(
    owner: str | None,
    credentials: str,
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
    sent: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    save_session(cfg_dir / "session.json", ALICE_SESSION, username=owner)
    if credentials == "env":
        _as_env_user(monkeypatch, ALICE)
    elif credentials == "file":
        save_credentials(cfg_dir / "credentials.json", ALICE)
    assert main(["trading", "account", "get-info"]) == 0
    assert (sent, logins) == (["SID-ALICE"], [])
    assert capsys.readouterr().err == ""


def test_status_hides_and_logout_ends_the_session_of_another_user(
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session_file = cfg_dir / "session.json"
    save_session(session_file, ALICE_SESSION, username="alice")
    _as_env_user(monkeypatch, BOB)
    assert main(["--output", "json", "trading", "auth", "status"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert (shown["source"], shown["int_account"]) == ("none", None)

    logout = Mock(return_value=True)
    monkeypatch.setattr("degiro_connector.cli.trading.auth.api_logout", logout)
    assert main(["trading", "auth", "logout"]) == 0
    assert logout.call_args.args[0].session_id == "SID-ALICE"
    assert not session_file.exists()


@pytest.mark.parametrize("bad_owner", [5, "", ["alice"]])
def test_unreadable_owner_is_an_error(bad_owner: object, tmp_path: Path) -> None:
    path = tmp_path / "file.json"
    path.write_text(json.dumps({"session_id": "S", "username": bad_owner}))
    with pytest.raises(ValueError, match="username"):
        load_saved_session(path)
    path.write_text(json.dumps({**DEVICE.model_dump(), "username": bad_owner}))
    with pytest.raises(ValueError, match="username"):
        load_saved_device(path)


# --- terminal output (H11) ---------------------------------------------------

OSC_LINK = "\x1b]8;;https://evil.example\x07here\x1b]8;;\x07"
HOSTILE = [
    ("[link=https://example.com]here[/link]", "[link=https://example.com]here[/link]"),
    ("[i]Share[/i] [/]", "[i]Share[/i] [/]"),
    (":smile: 1", ":smile: 1"),
    (OSC_LINK, "here"),
    ("\x1b]0;title\x1b\\x", "x"),
    ("\x1b[2J\x1b[31mred\x1b[0m", "red"),
    ("\x9b31mred", "red"),
    ("\x9d0;title\x9cx", "x"),
    ("a\x08\x00\x7f\x85\rb", "ab"),
    ("\x1b]8;;unterminated", "]8;;unterminated"),
    ("\x1bP1;2|payload\x1b\\x", "x"),
]


def _plain(rendered: str) -> str:
    return rendered.replace("\x1b[1m", "").replace("\x1b[0m", "")


@pytest.mark.parametrize("styled", [True, False])
@pytest.mark.parametrize(("raw", "shown"), HOSTILE)
def test_tables_show_server_text_literally(raw: str, shown: str, styled: bool) -> None:
    dataset = TableDataset(columns=(ColumnSpec(key=raw),), rows=((raw,), ([raw],)))
    rendered = _plain(render_table(dataset, styled=styled, width=100))
    lines = [line for line in rendered.splitlines() if shown in line]
    assert len(lines) >= 2  # header and cell
    assert not any(ord(ch) < 32 and ch != "\n" for ch in rendered)
    assert "\x7f" not in rendered and not any(0x80 <= ord(c) < 0xA0 for c in rendered)

    buffer = io.StringIO()
    console = Console(file=buffer, force_terminal=True, width=100)  # markup stays on
    console.print(build_rich_table(dataset, styled=True, no_header=False))
    assert _plain(buffer.getvalue()).count(shown) >= 2
    assert "\x1b]" not in buffer.getvalue()


def test_tables_keep_line_breaks_and_csv_keeps_the_data() -> None:
    dataset = TableDataset(columns=(ColumnSpec(key="t"),), rows=(("one\ntwo",),))
    rendered = render_table(dataset, styled=False)
    assert "one" in rendered and "two" in rendered and "one\ntwo" not in rendered
    hostile = TableDataset(columns=(ColumnSpec(key="t"),), rows=((OSC_LINK,),))
    assert OSC_LINK in render_csv(hostile)


def test_messages_on_stderr_cannot_drive_the_terminal(
    capsys: pytest.CaptureFixture[str],
) -> None:
    emit_error(ValueError(f"[b]bad[/b] {OSC_LINK}"))
    emit_error(SessionExpiredError("\x1b[2Jgone"))
    _warn_rejected(Mock(rejected=[Mock(detail=OSC_LINK)]))
    _warn_reconnect(ValueError("\x1b[2Jreset"), 0)
    err = capsys.readouterr().err
    assert "[b]bad[/b] here" in err and "gone" in err and "reset" in err
    assert "\x1b" not in err and "\x07" not in err


# --- auth login --print-env (M20) and auth status --verify (M24) --------------


@pytest.mark.parametrize(
    "flags",
    [
        ["--out", "env.sh"],
        ["--output", "json"],
        ["--query", "session"],
        ["--query-preset", "summary"],
        ["--columns", "session"],
    ],
    ids=lambda flags: flags[0],
)
def test_print_env_rejects_output_flags_before_login(
    flags: list[str],
    cfg_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    _as_env_user(monkeypatch, ALICE)
    assert main([*flags, "trading", "auth", "login", "--print-env"]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "--print-env" in captured.err
    assert logins == [] and not (tmp_path / "env.sh").exists()


def test_print_env_ignores_configured_output_format(
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    logins: list[dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_OUTPUT", "json")
    _as_env_user(monkeypatch, ALICE)
    assert main(["trading", "auth", "login", "--print-env"]) == 0
    assert "export DEGIRO_SESSION_ID=SID-NEW-alice" in capsys.readouterr().out


def test_auth_status_verify_obeys_the_allowlist(
    cfg_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = Mock(side_effect=AssertionError("a blocked request was sent"))
    monkeypatch.setattr("requests.Session.request", request)
    verify = ["--session-id", "S-1", "auth", "status", "--verify"]
    assert main(["trading", "--allowlist", "trade", *verify]) == 4
    request.assert_not_called()
