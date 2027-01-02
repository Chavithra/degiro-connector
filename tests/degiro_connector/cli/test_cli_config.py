"""``config-setup``, ``config-show`` and ``config-clear`` in both namespaces."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from typing import Any

import pytest

from degiro_connector.cli import main
from degiro_connector.cli.base import TRADING_ONLY_SETTINGS, SharedCliConfig
from degiro_connector.cli.trading.runtime import (
    CliConfig,
    save_credentials,
    save_device,
    save_session,
)
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.login import RememberedDevice
from degiro_connector.trading.models.session import TradingSession

pytestmark = [pytest.mark.cli]

ALICE = Credentials(username="alice", password="alice-pw", int_account=111)
NAMESPACES = ["trading", "quotecast"]
Answer = Callable[..., None]


@pytest.fixture
def cfg_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "cfg"
    path.mkdir(mode=0o700)
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(path))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    return path


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> Answer:
    """Answer the prompts of a terminal, in order."""

    def _answer(*inputs: str, secrets: tuple[str, ...] = ()) -> None:
        text, secret = iter(inputs), iter(secrets)
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        monkeypatch.setattr("builtins.input", lambda: next(text))
        monkeypatch.setattr("getpass.getpass", lambda _prompt: next(secret))

    return _answer


def _write(cfg_dir: Path, settings: object) -> Path:
    path = cfg_dir / "config.json"
    path.write_text(settings if isinstance(settings, str) else json.dumps(settings))
    return path


def _save_secrets(cfg_dir: Path) -> None:
    save_credentials(cfg_dir / "credentials.json", ALICE)
    device = RememberedDevice(
        user_tokens=[{"token": "DEV-TOKEN"}], device_cookies={}, device_id="DEV-1"
    )
    save_device(cfg_dir / "device.json", device, username="alice")
    session = TradingSession(session_id="SID-1", int_account=111)
    save_session(cfg_dir / "session.json", session, username="alice")
    (cfg_dir / "quotecast.json").write_text('{"user_token": 4242}')
    (cfg_dir / "quotecast.json").chmod(0o600)


def _shown(namespace: str, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    capsys.readouterr()
    assert main(["--output", "json", namespace, "config-show"]) == 0
    shown: dict[str, Any] = json.loads(capsys.readouterr().out)
    return shown


# --- names -------------------------------------------------------------------


@pytest.mark.parametrize("namespace", NAMESPACES)
def test_both_namespaces_list_the_same_config_commands(
    namespace: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([namespace, "--help"]) == 0
    shown = capsys.readouterr().out
    for command in ("config-setup", "config-show", "config-clear"):
        assert command in shown


@pytest.mark.parametrize(
    "command",
    ["trading setup", "trading config show", "quotecast config set"],
)
def test_old_commands_are_gone(command: str, cfg_dir: Path) -> None:
    assert main(command.split()) == 2


def test_quotecast_knows_the_settings_of_trading() -> None:
    own = set(CliConfig.model_fields) - set(SharedCliConfig.model_fields)
    assert own == TRADING_ONLY_SETTINGS


# --- config-setup on an invalid config.json ----------------------------------


@pytest.mark.parametrize(
    "settings", [{"allowlist": "raed-only"}, {"allow_list": "read-only"}]
)
def test_setup_never_drops_a_mistyped_allowlist(
    settings: dict[str, str], cfg_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Replacing it with the default would silently allow trades."""
    path = _write(cfg_dir, settings)
    for namespace in NAMESPACES:
        assert main([namespace, "config-setup", "--timeout", "9"]) == 0
    assert next(iter(settings)) in capsys.readouterr().err
    saved = json.loads(path.read_text())
    assert saved["timeout"] == 9.0
    assert saved.items() >= settings.items()
    assert main(["trading", "account", "get-info"]) == 2
    err = capsys.readouterr().err
    assert str(path) in err and "trading config-setup" in err


@pytest.mark.parametrize(
    ("namespace", "invalid", "flags"),
    [
        ("trading", {"allowlist": "nope"}, ["--allowlist", "read-only"]),
        ("trading", {"timeout": -1}, ["--timeout", "5"]),
        ("quotecast", {"timeout": -1}, ["--timeout", "5"]),
        ("quotecast", {"output": 3}, ["--output", "csv"]),
    ],
)
def test_setup_repairs_the_setting_it_is_given(
    namespace: str,
    invalid: dict[str, object],
    flags: list[str],
    cfg_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write(cfg_dir, {**invalid, "rich_help": False})
    assert main([namespace, "config-show"]) == 2
    capsys.readouterr()
    assert main([namespace, "config-setup", *flags]) == 0
    assert capsys.readouterr().err == ""
    shown = _shown(namespace, capsys)
    assert shown["settings"]["rich_help"] == {"value": False, "source": "file"}


@pytest.mark.parametrize("namespace", NAMESPACES)
def test_setup_flags_do_not_replace_an_unreadable_file(
    namespace: str, cfg_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(cfg_dir, "{bad")
    assert main([namespace, "config-setup", "--timeout", "9"]) == 2
    assert str(path) in capsys.readouterr().err
    assert path.read_text() == "{bad"


def test_wizard_replaces_an_unreadable_file_only_when_told(
    cfg_dir: Path, answer: Answer
) -> None:
    path = _write(cfg_dir, "{bad")
    answer("", "n")
    assert main(["trading", "config-setup"]) == 2
    answer("", "y", "")  # Enter does not choose an allowlist
    assert main(["trading", "config-setup"]) == 2
    assert path.read_text() == "{bad"
    answer("", "y", "read-only", "", "", "", "", "", "n", "n")
    assert main(["trading", "config-setup"]) == 0
    assert json.loads(path.read_text())["allowlist"] == "read-only"


@pytest.mark.parametrize("remove", [True, False])
def test_wizard_asks_before_removing_an_unknown_setting(
    remove: bool, cfg_dir: Path, answer: Answer, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(cfg_dir, {"allow_list": "read-only"})
    choice = "y" if remove else "n"
    answer("", choice, "read-only", "", "", "", "", "", "n", "n")
    assert main(["trading", "config-setup"]) == 0
    assert ("allow_list" in json.loads(path.read_text())) is not remove
    assert main(["trading", "config-show"]) == (0 if remove else 2)


def test_wizard_replaces_corrupt_credentials(cfg_dir: Path, answer: Answer) -> None:
    for name in ("credentials.json", "session.json"):
        (cfg_dir / name).write_text("{bad")
    inputs = ("alice", "", "", "", "", "", "", "", "n", "n")
    answer(*inputs, secrets=("alice-pw", ""))
    assert main(["trading", "config-setup"]) == 0
    saved = json.loads((cfg_dir / "credentials.json").read_text())
    assert saved == {"username": "alice", "password": "alice-pw"}


# --- quotecast config-setup --------------------------------------------------


def test_quotecast_setup_keeps_the_trading_settings(cfg_dir: Path) -> None:
    path = _write(cfg_dir, {"allowlist": "read-only", "auto_login": False})
    flags = ["--user-token", "42", "--output", "csv", "--no-rich-help"]
    assert main(["--output", "json", "quotecast", "config-setup", *flags]) == 0
    saved = json.loads(path.read_text())
    assert (saved["allowlist"], saved["auto_login"]) == ("read-only", False)
    assert (saved["output"], saved["rich_help"]) == ("csv", False)
    assert json.loads((cfg_dir / "quotecast.json").read_text()) == {"user_token": 42}


def test_quotecast_wizard(cfg_dir: Path, answer: Answer) -> None:
    token_file = cfg_dir / "quotecast.json"
    answer(secrets=("",))
    assert main(["quotecast", "config-setup"]) == 2  # no token to keep
    answer("", "12", "", "", secrets=("42",))
    assert main(["quotecast", "config-setup"]) == 0
    assert json.loads(token_file.read_text()) == {"user_token": 42}
    config = (cfg_dir / "config.json").read_text()
    assert json.loads(config)["timeout"] == 12.0

    answer("", "", "", "", secrets=("",))  # Enter keeps everything
    assert main(["quotecast", "config-setup"]) == 0
    assert json.loads(token_file.read_text()) == {"user_token": 42}
    assert (cfg_dir / "config.json").read_text() == config


def test_quotecast_token_can_be_saved_despite_an_unreadable_config(
    cfg_dir: Path, answer: Answer
) -> None:
    path = _write(cfg_dir, "{bad")
    assert main(["quotecast", "config-setup", "--user-token", "42"]) == 0
    answer(secrets=("43",))
    assert main(["quotecast", "config-setup"]) == 0
    assert json.loads((cfg_dir / "quotecast.json").read_text()) == {"user_token": 43}
    assert path.read_text() == "{bad"


def test_quotecast_reports_a_typo_and_still_runs(
    cfg_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(cfg_dir, {"timout": 5, "allowlist": "nope"})
    assert main(["quotecast", "config-show"]) == 0
    err = capsys.readouterr().err
    assert "'timout'" in err and str(path) in err
    assert "allowlist" not in err


@pytest.mark.parametrize(
    "command", [["config-setup", "--user-token", "42"], ["config-clear"]]
)
def test_an_invalid_token_variable_does_not_block_a_repair(
    command: list[str],
    cfg_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DEGIRO_USER_TOKEN", "abc")
    (cfg_dir / "quotecast.json").write_text("{bad")
    assert main(["quotecast", *command]) == 0
    capsys.readouterr()
    assert main(["quotecast", "quote", "--vwd-id", "X", "--metric", "LastPrice"]) == 2
    assert "DEGIRO_USER_TOKEN" in capsys.readouterr().err


# --- config-show -------------------------------------------------------------


def test_show_tells_where_each_value_comes_from(
    cfg_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(cfg_dir, {"rich_help": False, "allowlist": "read-only"})
    monkeypatch.setenv("DEGIRO_TIMEOUT", "12")
    shared = {
        "timeout": {"value": 12.0, "source": "env"},
        "pretty_json": {"value": True, "source": "default"},
        "rich_help": {"value": False, "source": "file"},
        "output": {"value": "json", "source": "cli"},
        "csv_delimiter": {"value": ",", "source": "default"},
    }
    assert _shown("quotecast", capsys)["settings"] == shared
    assert _shown("trading", capsys)["settings"] == {
        **shared,
        "allowlist": {"value": "read-only", "source": "file"},
        "auto_login": {"value": True, "source": "default"},
    }


def test_show_reports_the_credentials_that_would_be_used(
    cfg_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _shown("trading", capsys)["credentials_file"]["active_source"] == "none"
    _save_secrets(cfg_dir)
    shown = _shown("trading", capsys)
    for name in ("credentials_file", "device_file", "session_file"):
        assert shown[name]["active_source"] == "file"

    monkeypatch.setenv("DEGIRO_USERNAME", "bob")
    monkeypatch.setenv("DEGIRO_PASSWORD", "bob-pw")
    shown = _shown("trading", capsys)
    credentials = shown["credentials_file"]
    assert (credentials["active_source"], credentials["username"]) == ("env", "bob")
    assert credentials["int_account"] is None
    # Files that belong to alice are not used for bob.
    assert shown["device_file"]["active_source"] == "none"
    assert shown["session_file"]["active_source"] == "none"


@pytest.mark.parametrize("namespace", NAMESPACES)
@pytest.mark.parametrize("output", ["table", "json", "csv"])
def test_show_masks_every_secret(
    namespace: str, output: str, cfg_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_secrets(cfg_dir)
    assert main(["--output", output, namespace, "config-show"]) == 0
    shown = capsys.readouterr().out
    assert "***" in shown
    for secret in ("alice-pw", "DEV-1", "DEV-TOKEN", "SID-1", "4242"):
        assert secret not in shown


def test_show_prints_one_row_per_value(
    cfg_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_secrets(cfg_dir)
    assert main(["--output", "csv", "trading", "config-show"]) == 0
    rows = capsys.readouterr().out.splitlines()
    assert rows[0] == "name,value,source"
    assert {"timeout,30.0,default", "username,alice,file"} <= set(rows)
    assert main(["--output", "csv", "quotecast", "config-show"]) == 0
    assert "user_token,***,file" in capsys.readouterr().out.splitlines()


# --- config-clear ------------------------------------------------------------

ALL_FILES = {
    "config.json",
    "credentials.json",
    "device.json",
    "session.json",
    "quotecast.json",
}


TRADING_SECRETS = {"credentials.json", "device.json", "session.json"}


@pytest.mark.parametrize(
    ("command", "deleted"),
    [
        ("trading config-clear", TRADING_SECRETS),
        ("trading config-clear --credentials", {"credentials.json"}),
        ("trading config-clear --device", {"device.json"}),
        ("trading config-clear --session", {"session.json"}),
        (
            "trading config-clear --device --credentials",
            {"credentials.json", "device.json"},
        ),
        ("trading config-clear --all", TRADING_SECRETS | {"config.json"}),
        ("quotecast config-clear", {"quotecast.json"}),
        ("quotecast config-clear --all", {"quotecast.json", "config.json"}),
    ],
)
@pytest.mark.parametrize("corrupt", [False, True])
def test_clear_deletes_only_what_it_says(
    command: str,
    deleted: set[str],
    corrupt: bool,
    cfg_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write(cfg_dir, "{}")
    _save_secrets(cfg_dir)
    if corrupt:
        for name in ALL_FILES:
            (cfg_dir / name).write_text("{bad")
    args = ["--output", "json", *command.split()]
    assert main(args) == 0
    captured = capsys.readouterr()
    assert {path.name for path in cfg_dir.iterdir()} == ALL_FILES - deleted
    actions = {name: done["action"] for name, done in json.loads(captured.out).items()}
    assert actions == {"config_file": "kept"} | {
        name.replace(".json", "_file"): "deleted" for name in deleted
    }
    assert ("stays open at DEGIRO" in captured.err) is ("session.json" in deleted)
    assert ("allows trades" in captured.err) is ("config.json" in deleted)

    assert main(args) == 0
    captured = capsys.readouterr()
    again = json.loads(captured.out)
    assert {again[name.replace(".json", "_file")]["action"] for name in deleted} == {
        "absent"
    }
    assert captured.err == ""


@pytest.mark.parametrize("flag", ["--credentials", "--device", "--session"])
def test_clear_all_cannot_be_narrowed(flag: str, cfg_dir: Path) -> None:
    _write(cfg_dir, "{}")
    _save_secrets(cfg_dir)
    assert main(["trading", "config-clear", "--all", flag]) == 2
    assert {path.name for path in cfg_dir.iterdir()} == ALL_FILES
