"""Tests for unified setup, config show, 4-file storage, and auth lifecycle."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests

from degiro_connector.cli import main
from degiro_connector.cli.runtime import (
    build_context,
    resolve_credentials,
    resolve_session_with_source,
    resolve_trading_session,
    save_session,
)
from degiro_connector.trading.models.login import RememberedDevice
from degiro_connector.trading.models.session import TradingSession

pytestmark = pytest.mark.trading


def test_setup_manages_all_four_files_with_permissions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))

    # 1. Non-secret config.json
    rc = main(
        [
            "setup",
            "--timeout",
            "45",
            "--no-pretty-json",
            "--allowlist",
            "read,order-check",
        ]
    )
    assert rc == 0
    capsys.readouterr()
    config_path = cfg_dir / "config.json"
    assert config_path.exists()
    cfg_data = json.loads(config_path.read_text())
    assert cfg_data["timeout"] == 45.0
    assert cfg_data["pretty_json"] is False
    assert cfg_data["rich_help"] is True
    assert cfg_data["allowlist"] == "read,order-check"
    assert "password" not in cfg_data
    if os.name == "posix":
        assert stat.S_IMODE(config_path.stat().st_mode) == 0o644

    # 2. credentials.json imported from config_template-style JSON (ignores user_token)
    src_creds = tmp_path / "legacy_config.json"
    src_creds.write_text(
        json.dumps(
            {
                "user_token": 999,
                "int_account": 111,
                "username": "alice",
                "password": "secret-password",
                "totp_secret_key": "JBSWY3DPEHPK3PXP",
            }
        )
    )
    rc = main(["setup", "--import-credentials", str(src_creds)])
    assert rc == 0
    capsys.readouterr()
    creds_path = cfg_dir / "credentials.json"
    assert creds_path.exists()
    if os.name == "posix":
        assert stat.S_IMODE(creds_path.stat().st_mode) == 0o600

    # 3. device.json + session.json via --remember-device sharing http_session
    shared_http = Mock(spec=requests.Session)
    shared_http.__enter__ = Mock(return_value=shared_http)
    shared_http.__exit__ = Mock(return_value=None)
    monkeypatch.setattr(
        "degiro_connector.cli.config.build_http_session",
        lambda: shared_http,
    )
    auth_calls: list[dict[str, object]] = []

    def fake_auth(creds, **kwargs):
        auth_calls.append({"creds": creds, **kwargs})
        return TradingSession(session_id="SID-SETUP", int_account=111)

    device_obj = RememberedDevice(
        user_tokens=[{"token": "tok1"}],
        device_cookies={"deviceUUID": "uuid-1"},
        device_id="uuid-1",
    )
    monkeypatch.setattr("degiro_connector.cli.auth.authenticate", fake_auth)
    remember_mock = Mock(return_value=device_obj)
    monkeypatch.setattr(
        "degiro_connector.cli.config.remember_device",
        remember_mock,
    )

    rc = main(["setup", "--remember-device"])
    assert rc == 0
    capsys.readouterr()
    assert auth_calls[0]["http_session"] is shared_http
    remember_mock.assert_called_once()
    assert remember_mock.call_args.args[0] is shared_http

    device_path = cfg_dir / "device.json"
    session_path = cfg_dir / "session.json"
    assert device_path.exists() and session_path.exists()
    if os.name == "posix":
        assert stat.S_IMODE(device_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(session_path.stat().st_mode) == 0o600

    # 4. config show masks every secret (both default table and --output json)
    rc = main(["--output", "json", "config", "show"])
    assert rc == 0
    shown = capsys.readouterr().out
    assert "secret-password" not in shown
    assert "JBSWY3DPEHPK3PXP" not in shown
    assert "SID-SETUP" not in shown
    assert "tok1" not in shown
    parsed = json.loads(shown)
    assert parsed["settings"]["allowlist"] == "read,order-check"
    assert parsed["credentials_file"]["username"] == "alice"
    assert parsed["credentials_file"]["password"] == "***"
    assert "sec***" not in shown
    assert parsed["session_file"]["session_id"] == "***"
    assert parsed["device_file"]["device_id"] == "uuid-1"
    assert parsed["device_file"]["user_token_count"] == 1

    # 5. Cleanup flags
    assert main(["setup", "--forget-device"]) == 0
    assert not device_path.exists()
    assert main(["setup", "--clear-credentials"]) == 0
    assert not creds_path.exists()
    assert config_path.exists()
    assert session_path.exists()


def test_setup_direct_session_id_and_auth_logout_preserves_other_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))

    assert main(["setup", "--timeout", "20"]) == 0
    src_creds = tmp_path / "creds.json"
    src_creds.write_text(json.dumps({"username": "bob", "password": "pw"}))
    assert main(["setup", "--import-credentials", str(src_creds)]) == 0
    assert (
        main(
            [
                "setup",
                "--session-id",
                "SID-DIRECT",
                "--int-account",
                "777",
            ]
        )
        == 0
    )
    capsys.readouterr()

    # Fake device.json
    (cfg_dir / "device.json").write_text(
        RememberedDevice(
            user_tokens=[{"t": "x"}],
            device_cookies={"deviceUUID": "d1"},
            device_id="d1",
        ).model_dump_json()
    )
    if os.name == "posix":
        os.chmod(cfg_dir / "device.json", 0o600)

    # auth status never prints session_id
    assert main(["--output", "json", "auth", "status"]) == 0
    status_out = capsys.readouterr().out
    assert "SID-DIRECT" not in status_out
    assert json.loads(status_out)["int_account"] == 777

    # auth logout removes ONLY session.json
    logout_mock = Mock(return_value=True)
    monkeypatch.setattr("degiro_connector.cli.auth.api_logout", logout_mock)
    assert main(["auth", "logout"]) == 0
    logout_mock.assert_called_once()
    assert not (cfg_dir / "session.json").exists()
    assert (cfg_dir / "config.json").exists()
    assert (cfg_dir / "credentials.json").exists()
    assert (cfg_dir / "device.json").exists()


def test_auth_login_reuses_device_and_supports_print_env_and_no_save(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("DEGIRO_USERNAME", "alice")
    monkeypatch.setenv("DEGIRO_PASSWORD", "pw")

    cfg_dir.mkdir(parents=True)
    (cfg_dir / "device.json").write_text(
        RememberedDevice(
            user_tokens=[{"t": "x"}],
            device_cookies={"deviceUUID": "d1"},
            device_id="d1",
        ).model_dump_json()
    )
    if os.name == "posix":
        os.chmod(cfg_dir / "device.json", 0o600)

    captured_device: list[object] = []

    def fake_auth(creds, **kwargs):
        captured_device.append(kwargs.get("device"))
        return TradingSession(session_id="SID-LOGIN", int_account=222)

    monkeypatch.setattr("degiro_connector.cli.auth.authenticate", fake_auth)

    # --no-save + --print-env
    assert main(["auth", "login", "--no-save", "--print-env"]) == 0
    out = capsys.readouterr().out
    assert "export DEGIRO_SESSION_ID=SID-LOGIN" in out
    assert "export DEGIRO_INT_ACCOUNT=222" in out
    assert not (cfg_dir / "session.json").exists()
    assert captured_device[0] is not None

    # Default saves session.json (0600) and hides session_id
    assert main(["auth", "login"]) == 0
    out = capsys.readouterr().out
    assert "SID-LOGIN" not in out
    assert (cfg_dir / "session.json").exists()
    if os.name == "posix":
        assert stat.S_IMODE((cfg_dir / "session.json").stat().st_mode) == 0o600


def test_insecure_credentials_warning_and_precedence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    cfg_dir.mkdir(parents=True)
    creds_path = cfg_dir / "credentials.json"
    creds_path.write_text(json.dumps({"username": "alice", "password": "pw"}))
    if os.name == "posix":
        os.chmod(creds_path, 0o644)

    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    assert main(["--output", "json", "config", "show"]) == 0
    err = capsys.readouterr().err
    if os.name == "posix":
        assert "overly permissive" in err

    # Session precedence: CLI/env > session.json > live login
    (cfg_dir / "session.json").write_text(
        json.dumps({"session_id": "FROM-FILE", "int_account": 10})
    )
    if os.name == "posix":
        os.chmod(cfg_dir / "session.json", 0o600)

    ctx_file = build_context()
    assert resolve_trading_session(ctx_file).session_id == "FROM-FILE"

    monkeypatch.setenv("DEGIRO_SESSION_ID", "FROM-ENV")
    ctx_env = build_context()
    assert resolve_trading_session(ctx_env).session_id == "FROM-ENV"

    ctx_cli = build_context(session_id="FROM-CLI", int_account=99)
    session_cli = resolve_trading_session(ctx_cli)
    assert session_cli.session_id == "FROM-CLI"
    assert session_cli.int_account == 99


def test_short_password_is_fully_masked(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    cfg_dir.mkdir(parents=True)
    creds_path = cfg_dir / "credentials.json"
    creds_path.write_text(json.dumps({"username": "alice", "password": "abc"}))
    if os.name == "posix":
        os.chmod(creds_path, 0o600)
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))

    assert main(["--output", "json", "config", "show"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["credentials_file"]["password"] == "***"


def test_interactive_setup_shows_existing_and_keeps_on_enter(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.json").write_text(
        json.dumps(
            {
                "timeout": 55.0,
                "pretty_json": False,
                "rich_help": True,
                "allowlist": "read-only",
            }
        )
    )
    (cfg_dir / "credentials.json").write_text(
        json.dumps(
            {
                "username": "alice",
                "password": "secret-password",
                "totp_secret_key": "JBSWY3DPEHPK3PXP",
                "int_account": 111,
            }
        )
    )
    (cfg_dir / "device.json").write_text(
        RememberedDevice(
            user_tokens=[{"t": "x"}],
            device_cookies={"deviceUUID": "d1"},
            device_id="d1",
        ).model_dump_json()
    )
    (cfg_dir / "session.json").write_text(
        json.dumps({"session_id": "SID-KEEP", "int_account": 111})
    )
    if os.name == "posix":
        for name in ("credentials.json", "device.json", "session.json"):
            os.chmod(cfg_dir / name, 0o600)

    seen_prompts: list[str] = []

    def fake_input(prompt: str = "") -> str:
        seen_prompts.append(prompt)
        return ""

    def fake_getpass(prompt: str = "") -> str:
        seen_prompts.append(prompt)
        return ""

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr("getpass.getpass", fake_getpass)

    rc = main(["--output", "json", "setup"])
    assert rc == 0
    captured = capsys.readouterr()
    joined = "\n".join(seen_prompts)
    assert "alice" in joined
    assert "sec***" not in joined
    assert "***" in joined
    assert "read-only" in joined
    assert "55.0" in joined
    assert "secret-password" not in joined
    assert "JBSWY3DPEHPK3PXP" not in joined
    assert "SID-KEEP" not in joined
    summary = json.loads(captured.out)
    assert summary["config_file"]["action"] == "kept"
    assert summary["credentials_file"]["action"] == "kept"
    assert summary["device_file"]["action"] == "kept"
    assert summary["session_file"]["action"] == "kept"


def test_interactive_setup_selective_update(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.json").write_text(
        json.dumps(
            {
                "timeout": 55.0,
                "pretty_json": False,
                "rich_help": True,
                "allowlist": "read-only",
            }
        )
    )
    (cfg_dir / "credentials.json").write_text(
        json.dumps(
            {
                "username": "alice",
                "password": "secret-password",
                "totp_secret_key": "JBSWY3DPEHPK3PXP",
                "int_account": 111,
            }
        )
    )
    if os.name == "posix":
        os.chmod(cfg_dir / "credentials.json", 0o600)

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    inputs = iter(
        [
            "",     # keep username=alice
            "222",  # change int_account -> 222
            "",     # keep allowlist=read-only
            "csv",  # change output -> csv
            ";",    # change csv_delimiter -> ;
            "90",   # change timeout -> 90.0
            "",     # keep pretty_json=False
            "",     # keep rich_help=True
            "n",    # change auto_login -> False
            "n",    # skip remember device
            "n",    # skip log in now
        ]
    )
    secrets = iter(
        [
            "",     # keep existing password
            "-",    # clear optional totp_secret_key
        ]
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": next(inputs))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(secrets))

    assert main(["--output", "json", "setup"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["credentials_file"]["action"] == "saved"
    assert summary["config_file"]["action"] == "updated"
    assert summary["device_file"]["action"] == "absent"
    assert summary["session_file"]["action"] == "absent"

    cfg = json.loads((cfg_dir / "config.json").read_text())
    assert cfg == {
        "timeout": 90.0,
        "pretty_json": False,
        "rich_help": True,
        "allowlist": "read-only",
        "output": "csv",
        "csv_delimiter": ";",
        "auto_login": False,
    }

    creds = json.loads((cfg_dir / "credentials.json").read_text())
    assert creds["username"] == "alice"
    assert creds["password"] == "secret-password"
    assert "totp_secret_key" not in creds
    assert creds["int_account"] == 222
    if os.name == "posix":
        assert stat.S_IMODE((cfg_dir / "credentials.json").stat().st_mode) == 0o600


def test_atomic_secret_writes_and_existing_parent_dir_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    existing_dir = tmp_path / "shared"
    existing_dir.mkdir(mode=0o755)
    if os.name == "posix":
        os.chmod(existing_dir, 0o755)

    session_path = existing_dir / "session.json"
    session_path.write_text('{"session_id": "OLD", "int_account": 1}\n')
    if os.name == "posix":
        os.chmod(session_path, 0o644)

    save_session(session_path, TradingSession(session_id="NEW", int_account=2))
    assert json.loads(session_path.read_text())["session_id"] == "NEW"
    assert list(existing_dir.glob(".*.tmp")) == []
    if os.name == "posix":
        assert stat.S_IMODE(existing_dir.stat().st_mode) == 0o755
        assert stat.S_IMODE(session_path.stat().st_mode) == 0o600

    # New directory created by save_session gets 0700
    new_dir = tmp_path / "fresh-cfg"
    save_session(new_dir / "session.json", TradingSession(session_id="S1"))
    if os.name == "posix":
        assert stat.S_IMODE(new_dir.stat().st_mode) == 0o700

    # Failed atomic replace preserves previous content and cleans up temp file
    monkeypatch.setattr(
        "degiro_connector.cli.runtime.os.replace",
        Mock(side_effect=OSError("disk full")),
    )
    with pytest.raises(OSError, match="disk full"):
        save_session(session_path, TradingSession(session_id="BROKEN"))
    assert json.loads(session_path.read_text())["session_id"] == "NEW"
    assert list(existing_dir.glob(".*.tmp")) == []


def test_auth_logout_preserves_session_file_for_cli_and_env_sessions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    session_path = cfg_dir / "session.json"
    save_session(session_path, TradingSession(session_id="SID-FILE", int_account=10))

    logout_mock = Mock(return_value=True)
    monkeypatch.setattr("degiro_connector.cli.auth.api_logout", logout_mock)

    # CLI --session-id logs out the CLI session and keeps session.json intact
    assert (
        main(
            [
                "--output",
                "json",
                "--session-id",
                "SID-CLI",
                "--int-account",
                "99",
                "auth",
                "status",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["source"] == "cli"

    assert (
        main(
            [
                "--output",
                "json",
                "--session-id",
                "SID-CLI",
                "--int-account",
                "99",
                "auth",
                "logout",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out == {"logged_out": True, "session_file_removed": False}
    assert logout_mock.call_args.args[0] == TradingSession(
        session_id="SID-CLI", int_account=99
    )
    assert session_path.exists()

    # Env DEGIRO_SESSION_ID also keeps session.json intact
    monkeypatch.setenv("DEGIRO_SESSION_ID", "SID-ENV")
    monkeypatch.setenv("DEGIRO_INT_ACCOUNT", "88")
    assert main(["--output", "json", "auth", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["source"] == "env"

    assert main(["--output", "json", "auth", "logout"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"logged_out": True, "session_file_removed": False}
    assert logout_mock.call_args.args[0] == TradingSession(
        session_id="SID-ENV", int_account=88
    )
    assert session_path.exists()


def test_int_account_override_applies_to_file_backed_session_and_credentials(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    monkeypatch.delenv("DEGIRO_SESSION_ID", raising=False)
    monkeypatch.delenv("DEGIRO_INT_ACCOUNT", raising=False)
    monkeypatch.delenv("DEGIRO_USERNAME", raising=False)
    monkeypatch.delenv("DEGIRO_PASSWORD", raising=False)

    save_session(
        cfg_dir / "session.json",
        TradingSession(session_id="SID-FILE", int_account=10),
    )
    creds_path = cfg_dir / "credentials.json"
    creds_path.write_text(
        json.dumps({"username": "alice", "password": "pw", "int_account": 111})
    )
    if os.name == "posix":
        os.chmod(creds_path, 0o600)

    # Without override, saved values win
    ctx_plain = build_context()
    assert resolve_session_with_source(ctx_plain) == (
        "file",
        TradingSession(session_id="SID-FILE", int_account=10),
    )
    plain_creds = resolve_credentials(ctx_plain)
    assert plain_creds is not None and plain_creds.int_account == 111

    # CLI --int-account overrides file-backed session and credentials
    ctx_cli = build_context(int_account=999)
    assert resolve_session_with_source(ctx_cli) == (
        "file",
        TradingSession(session_id="SID-FILE", int_account=999),
    )
    cli_creds = resolve_credentials(ctx_cli)
    assert cli_creds is not None and cli_creds.int_account == 999

    # Env DEGIRO_INT_ACCOUNT also overrides file-backed session and credentials
    monkeypatch.setenv("DEGIRO_INT_ACCOUNT", "888")
    ctx_env = build_context()
    assert resolve_session_with_source(ctx_env) == (
        "file",
        TradingSession(session_id="SID-FILE", int_account=888),
    )
    env_creds = resolve_credentials(ctx_env)
    assert env_creds is not None and env_creds.int_account == 888


def test_cli_preserves_leading_zero_otp_across_env_flag_and_prompt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from degiro_connector.core.exceptions import TwoFactorRequiredError

    cfg_dir = tmp_path / "degiro-cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("DEGIRO_USERNAME", "alice")
    monkeypatch.setenv("DEGIRO_PASSWORD", "pw")
    monkeypatch.setenv("DEGIRO_ONE_TIME_PASSWORD", "012345")

    seen_otps: list[str | None] = []

    def fake_auth(creds, **kwargs):
        seen_otps.append(creds.one_time_password)
        return TradingSession(session_id="SID-OTP", int_account=1)

    monkeypatch.setattr("degiro_connector.cli.auth.authenticate", fake_auth)

    # 1. Env var preserves leading zero
    assert main(["auth", "login", "--no-save"]) == 0
    capsys.readouterr()
    assert seen_otps[-1] == "012345"

    # 2. --otp flag preserves leading zero
    monkeypatch.delenv("DEGIRO_ONE_TIME_PASSWORD")
    assert main(["auth", "login", "--no-save", "--otp", "004200"]) == 0
    capsys.readouterr()
    assert seen_otps[-1] == "004200"

    # 3. Interactive 2FA prompt preserves leading zero
    prompt_calls = 0

    def fake_2fa_auth(creds, **kwargs):
        nonlocal prompt_calls
        prompt_calls += 1
        seen_otps.append(creds.one_time_password)
        if prompt_calls == 1:
            raise TwoFactorRequiredError("2FA required")
        return TradingSession(session_id="SID-2FA", int_account=1)

    monkeypatch.setattr("degiro_connector.cli.auth.authenticate", fake_2fa_auth)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": "000789")

    assert main(["auth", "login", "--no-save"]) == 0
    capsys.readouterr()
    assert seen_otps[-1] == "000789"


def test_setup_rejects_conflicting_flags_invalid_timeout_and_uses_updated_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "degiro-cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("DEGIRO_USERNAME", "alice")
    monkeypatch.setenv("DEGIRO_PASSWORD", "pw")

    # Conflicting credential flags -> exit 2
    assert main(["setup", "--username", "alice", "--clear-credentials"]) == 2
    assert "Cannot combine" in capsys.readouterr().err

    # Conflicting session/login flags -> exit 2
    assert main(["setup", "--login", "--session-id", "SID-1"]) == 2
    assert "Cannot combine" in capsys.readouterr().err
    assert main(["setup", "--remember-device", "--login"]) == 2
    assert "Cannot combine" in capsys.readouterr().err

    # Invalid timeout (<= 0 / NaN / inf) -> exit 2
    for bad_timeout in ("0", "-5", "nan", "inf"):
        assert main(["setup", "--timeout", bad_timeout]) == 2
        assert "Timeout" in capsys.readouterr().err

    # setup --timeout 12 --login passes the newly updated timeout (12.0) to authenticate
    seen_timeouts: list[float] = []

    def fake_auth(creds, **kwargs):
        seen_timeouts.append(kwargs["request_timeout"])
        return TradingSession(session_id="SID-T", int_account=1)

    monkeypatch.setattr("degiro_connector.cli.auth.authenticate", fake_auth)
    assert main(["setup", "--timeout", "12", "--login"]) == 0
    capsys.readouterr()
    assert seen_timeouts == [12.0]


def test_unit5_cli_safety_config_logout_verify_and_auto_login(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from degiro_connector.core.exceptions import SessionExpiredError

    cfg_dir = tmp_path / "cfg"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))

    # 1. Unknown key in config.json (e.g. typo allow_list) fails validation (exit 2)
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.json").write_text(
        json.dumps({"allow_list": "read-only"}), encoding="utf-8"
    )
    rc = main(["config", "show"])
    assert rc == 2
    assert "allow_list" in capsys.readouterr().err
    (cfg_dir / "config.json").unlink()

    # 2. --session-id "" fails loudly instead of silently falling through
    rc = main(["--session-id", "", "auth", "status"])
    assert rc == 2
    assert capsys.readouterr().err

    # 3. auth logout is idempotent: no session -> exit 0; expired session -> deletes file
    assert main(["--output", "json", "auth", "logout"]) == 0
    out_none = json.loads(capsys.readouterr().out)
    assert out_none == {"logged_out": False, "session_file_removed": False}

    session_file = cfg_dir / "session.json"
    save_session(session_file, TradingSession(session_id="SID-EXPIRED", int_account=7))
    monkeypatch.setattr(
        "degiro_connector.cli.auth.api_logout",
        Mock(side_effect=SessionExpiredError("already expired")),
    )
    assert main(["--output", "json", "auth", "logout"]) == 0
    out_exp = json.loads(capsys.readouterr().out)
    assert out_exp == {"logged_out": False, "session_file_removed": True}
    assert not session_file.exists()

    # 4. auth status --verify uses resolved session directly even under --allowlist trade
    save_session(session_file, TradingSession(session_id="SID-LIVE", int_account=7))
    fake_client = Mock()
    fake_client.__enter__ = Mock(return_value=fake_client)
    fake_client.__exit__ = Mock(return_value=False)
    fake_client.account.get_client_details.return_value = {
        "data": {"username": "alice"}
    }
    client_ctor = Mock(return_value=fake_client)
    monkeypatch.setattr("degiro_connector.cli.auth.TradingClient", client_ctor)
    assert (
        main(["--output", "json", "--allowlist", "trade", "auth", "status", "--verify"])
        == 0
    )
    verified = json.loads(capsys.readouterr().out)
    assert verified["verified"] is True
    assert verified["username"] == "alice"
    assert client_ctor.call_args.kwargs["trading_session"] == TradingSession(
        session_id="SID-LIVE", int_account=7
    )
    session_file.unlink()

    # 5. Option B fallback auto-login saves session.json, and --no-auto-login blocks it
    monkeypatch.setenv("DEGIRO_USERNAME", "alice")
    monkeypatch.setenv("DEGIRO_PASSWORD", "secret")
    auth_mock = Mock(return_value=TradingSession(session_id="SID-AUTO", int_account=42))
    monkeypatch.setattr("degiro_connector.cli.runtime.authenticate", auth_mock)

    rc = main(["--no-auto-login", "account", "get-config"])
    assert rc == 3
    auth_mock.assert_not_called()
    assert not session_file.exists()
    capsys.readouterr()

    fake_http_client = Mock()
    fake_http_client.__enter__ = Mock(return_value=fake_http_client)
    fake_http_client.__exit__ = Mock(return_value=False)
    fake_http_client.account.get_config.return_value = {"ok": True}
    monkeypatch.setattr(
        "degiro_connector.cli.runtime.TradingClient",
        Mock(return_value=fake_http_client),
    )
    assert main(["account", "get-config"]) == 0
    auth_mock.assert_called_once()
    assert session_file.exists()
    saved_data = json.loads(session_file.read_text(encoding="utf-8"))
    assert saved_data["session_id"] == "SID-AUTO"
    assert saved_data["int_account"] == 42
    capsys.readouterr()

    # 6. If saving session.json fails (e.g. read-only FS), warn & logout on exit
    session_file.unlink()
    auth_mock.reset_mock()
    logout_mock = Mock()
    monkeypatch.setattr("degiro_connector.cli.runtime.api_logout", logout_mock)
    monkeypatch.setattr(
        "degiro_connector.cli.runtime.save_session",
        Mock(side_effect=PermissionError("read-only")),
    )
    assert main(["account", "get-config"]) == 0
    err = capsys.readouterr().err
    assert "Warning:" in err
    logout_mock.assert_called_once()


def test_perform_interactive_login_in_app_polling_and_non_tty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import SecretStr

    from degiro_connector.cli.auth import perform_interactive_login
    from degiro_connector.core.exceptions import (
        InAppApprovalPendingError,
        InAppApprovalRequiredError,
        TwoFactorRequiredError,
    )
    from degiro_connector.trading.models.credentials import Credentials

    creds = Credentials(username="alice", password=SecretStr("secret"))

    # 1. --wait-in-app polls InAppApprovalPendingError until approved
    auth_calls = Mock(
        side_effect=[
            InAppApprovalRequiredError("approve", in_app_token="tok-inapp"),
            InAppApprovalPendingError("pending"),
            TradingSession(session_id="SID-INAPP", int_account=7),
        ]
    )
    monkeypatch.setattr("degiro_connector.cli.auth.authenticate", auth_calls)
    monkeypatch.setattr("degiro_connector.cli.auth.time.sleep", lambda _: None)
    session = perform_interactive_login(creds, wait_in_app=True, poll_interval=0.01)
    assert session == TradingSession(session_id="SID-INAPP", int_account=7)
    assert auth_calls.call_count == 3

    # 2. Non-TTY re-raises TwoFactorRequiredError and InAppApprovalRequiredError
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr(
        "degiro_connector.cli.auth.authenticate",
        Mock(side_effect=TwoFactorRequiredError("otp needed")),
    )
    with pytest.raises(TwoFactorRequiredError):
        perform_interactive_login(creds)

    monkeypatch.setattr(
        "degiro_connector.cli.auth.authenticate",
        Mock(
            side_effect=InAppApprovalRequiredError(
                "approve", in_app_token="tok-inapp"
            )
        ),
    )
    with pytest.raises(InAppApprovalRequiredError):
        perform_interactive_login(creds, wait_in_app=False)


def test_setup_flag_partitioning_with_meta_flags_and_help(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "custom-cfg"

    # Leading --output json controls this invocation's output; trailing
    # --output/--csv-delimiter persist to config.json, while trailing
    # meta-only --config-dir still targets cfg_dir.
    rc = main(
        [
            "--output",
            "json",
            "setup",
            "--output",
            "csv",
            "--csv-delimiter",
            ";",
            "--config-dir",
            str(cfg_dir),
        ]
    )
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["config_file"]["action"] == "updated"
    saved = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
    assert saved["output"] == "csv"
    assert saved["csv_delimiter"] == ";"

    # setup --help works cleanly after partitioning
    assert main(["setup", "--help"]) == 0
    help_out = capsys.readouterr().out
    assert "--import-credentials" in help_out

    # A flag value literally named "setup" does not trigger setup partitioning
    assert main(["--config-dir", "setup", "--output", "json", "config", "show"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert Path(shown["config_file"]["path"]).parent.name == "setup"


def test_setup_auto_login_int_account_forwarding_and_non_tty_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_dir = tmp_path / "setup-gaps"
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("DEGIRO_USERNAME", "alice")
    monkeypatch.setenv("DEGIRO_PASSWORD", "pw")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)

    # 1. --no-auto-login persists to config.json and --auto-login re-enables it
    assert main(["setup", "--no-auto-login"]) == 0
    capsys.readouterr()
    saved = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
    assert saved["auto_login"] is False

    assert main(["setup", "--auto-login"]) == 0
    capsys.readouterr()
    saved = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
    assert saved["auto_login"] is True

    # 2. --int-account is forwarded into --login (and --remember-device)
    seen_accounts: list[int | None] = []

    def fake_auth(creds, **kwargs):
        seen_accounts.append(creds.int_account)
        return TradingSession(session_id="SID-ACCT", int_account=creds.int_account)

    monkeypatch.setattr("degiro_connector.cli.auth.authenticate", fake_auth)
    assert main(["setup", "--login", "--int-account", "777"]) == 0
    capsys.readouterr()
    assert seen_accounts == [777]
    saved_sess = json.loads((cfg_dir / "session.json").read_text(encoding="utf-8"))
    assert saved_sess["int_account"] == 777

    # 3. Non-TTY no-op and orphan modifier flags fail cleanly with exit code 2
    assert main(["setup"]) == 2
    assert "requires a TTY" in capsys.readouterr().err

    assert main(["setup", "--timeout", "10", "--wait-in-app"]) == 2
    assert "--wait-in-app requires" in capsys.readouterr().err

    assert main(["setup", "--timeout", "10", "--int-account", "777"]) == 2
    assert "--int-account requires" in capsys.readouterr().err
