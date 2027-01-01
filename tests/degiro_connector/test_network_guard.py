"""Offline unit tests for network rate-limit jitter and block-guard helpers."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from degiro_connector.core.exceptions import (
    CaptchaRequiredError,
    DeGiroHTTPError,
    MaintenanceError,
)
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.session import TradingSession

pytestmark = pytest.mark.trading


@pytest.fixture(scope="module")
def root_conftest(request: pytest.FixtureRequest) -> ModuleType:
    target = Path(__file__).with_name("conftest.py").resolve()
    for plugin in request.config.pluginmanager.get_plugins():
        mod_file = getattr(plugin, "__file__", None)
        if mod_file and Path(mod_file).resolve() == target:
            assert isinstance(plugin, ModuleType)
            return plugin
    raise RuntimeError(f"Expected pytest to have loaded {target}")


def test_is_api_block_error_matches_only_block_or_rate_limit_errors(
    root_conftest: ModuleType,
) -> None:
    assert root_conftest.is_api_block_error(CaptchaRequiredError("captcha")) is not None
    assert root_conftest.is_api_block_error(MaintenanceError("maint")) is not None
    assert (
        root_conftest.is_api_block_error(
            DeGiroHTTPError(status_code=429, url="https://example.test")
        )
        is not None
    )

    assert (
        root_conftest.is_api_block_error(
            DeGiroHTTPError(status_code=500, url="https://example.test")
        )
        is None
    )
    assert root_conftest.is_api_block_error(ValueError("bad input")) is None
    assert root_conftest.is_api_block_error(None) is None


def test_compute_network_delay_bounds(root_conftest: ModuleType) -> None:
    assert root_conftest.compute_network_delay(0.0, 0.0) == 0.0
    assert root_conftest.compute_network_delay(0.75, 0.75) == 0.75

    for _ in range(20):
        delay = root_conftest.compute_network_delay(0.25, 0.75)
        assert 0.25 <= delay <= 0.75


def test_resolve_network_delay_bounds_validation(
    root_conftest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _make_cfg(opt_min: float | None, opt_max: float | None) -> SimpleNamespace:
        opts = {
            "--network-min-delay-seconds": opt_min,
            "--network-max-delay-seconds": opt_max,
        }
        return SimpleNamespace(getoption=opts.get)

    monkeypatch.delenv("DEGIRO_NETWORK_MIN_DELAY_SECONDS", raising=False)
    monkeypatch.delenv("DEGIRO_NETWORK_MAX_DELAY_SECONDS", raising=False)
    assert root_conftest._resolve_network_delay_bounds(_make_cfg(None, None)) == (
        root_conftest.DEFAULT_NETWORK_MIN_DELAY_SECONDS,
        root_conftest.DEFAULT_NETWORK_MAX_DELAY_SECONDS,
    )

    monkeypatch.setenv("DEGIRO_NETWORK_MIN_DELAY_SECONDS", "0.2")
    monkeypatch.setenv("DEGIRO_NETWORK_MAX_DELAY_SECONDS", "0.8")
    assert root_conftest._resolve_network_delay_bounds(_make_cfg(None, None)) == (
        0.2,
        0.8,
    )
    assert root_conftest._resolve_network_delay_bounds(_make_cfg(0.0, 0.0)) == (
        0.0,
        0.0,
    )

    with pytest.raises(pytest.UsageError, match="must be >= 0"):
        root_conftest._resolve_network_delay_bounds(_make_cfg(-0.1, 1.0))

    with pytest.raises(pytest.UsageError, match="must be <="):
        root_conftest._resolve_network_delay_bounds(_make_cfg(2.0, 1.0))


def test_network_rate_limit_guard_skips_offline_and_sleeps_between_network_tests(
    root_conftest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(root_conftest.time, "sleep", sleeps.append)

    stash: dict[object, object] = {
        root_conftest._BLOCKED_REASON_KEY: None,
        root_conftest._NETWORK_TEST_SEEN_KEY: False,
    }
    opts = {"--network-min-delay-seconds": 0.4, "--network-max-delay-seconds": 0.4}
    config = SimpleNamespace(stash=stash, getoption=opts.get)

    offline_req = SimpleNamespace(
        config=config,
        node=SimpleNamespace(get_closest_marker=lambda _name: None),
    )
    network_req = SimpleNamespace(
        config=config,
        node=SimpleNamespace(get_closest_marker=lambda _name: object()),
    )

    guard_fn = root_conftest._network_rate_limit_guard.__wrapped__

    # Offline tests never sleep or mark network state
    guard_fn(offline_req)
    assert sleeps == []
    assert stash[root_conftest._NETWORK_TEST_SEEN_KEY] is False

    # First network test runs immediately without sleeping
    guard_fn(network_req)
    assert sleeps == []
    assert stash[root_conftest._NETWORK_TEST_SEEN_KEY] is True

    # Second network test sleeps before running
    guard_fn(network_req)
    assert sleeps == [0.4]

    # Once blocked, subsequent network tests skip immediately without sleeping
    stash[root_conftest._BLOCKED_REASON_KEY] = "DEGIRO requested a CAPTCHA"
    with pytest.raises(pytest.skip.Exception, match="CAPTCHA"):
        guard_fn(network_req)
    assert sleeps == [0.4]


def test_trading_session_reuses_session_id_without_login_or_logout(
    root_conftest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    auth_mock = Mock()
    logout_mock = Mock()
    monkeypatch.setattr(root_conftest, "authenticate", auth_mock)
    monkeypatch.setattr(root_conftest, "logout", logout_mock)
    monkeypatch.setenv("DEGIRO_SESSION_ID", "existing-sid")
    monkeypatch.setenv("DEGIRO_INT_ACCOUNT", "123456")

    stash: dict[object, object] = {root_conftest._BLOCKED_REASON_KEY: None}
    opts = {"--session-id": None, "--int-account": None}
    req = SimpleNamespace(
        config=SimpleNamespace(stash=stash, getoption=opts.get),
        getfixturevalue=Mock(side_effect=AssertionError("should not load credentials")),
    )

    gen = root_conftest.trading_session.__wrapped__(req)
    session = next(gen)
    assert session == TradingSession(session_id="existing-sid", int_account=123456)
    with pytest.raises(StopIteration):
        next(gen)

    auth_mock.assert_not_called()
    logout_mock.assert_not_called()


def test_trading_session_authenticates_once_and_records_block_error(
    root_conftest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DEGIRO_SESSION_ID", raising=False)
    monkeypatch.delenv("DEGIRO_INT_ACCOUNT", raising=False)

    creds = Credentials(username="alice", password="secret")
    stash: dict[object, object] = {root_conftest._BLOCKED_REASON_KEY: None}
    opts = {"--session-id": None, "--int-account": None}
    req = SimpleNamespace(
        config=SimpleNamespace(stash=stash, getoption=opts.get),
        getfixturevalue=lambda name: creds if name == "credentials" else None,
    )

    monkeypatch.setattr(
        root_conftest,
        "authenticate",
        Mock(side_effect=CaptchaRequiredError("captcha required")),
    )

    gen = root_conftest.trading_session.__wrapped__(req)
    with pytest.raises(CaptchaRequiredError):
        next(gen)

    assert stash[root_conftest._BLOCKED_REASON_KEY] is not None


@pytest.fixture(scope="module")
def cli_conftest() -> ModuleType:
    target = Path(__file__).parent / "cli" / "conftest.py"
    spec = importlib.util.spec_from_file_location("_cli_conftest_under_test", target)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sleep_network_delay_respects_bounds_and_zero(
    root_conftest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(root_conftest.time, "sleep", sleeps.append)

    def _make_req(opt_min: float, opt_max: float) -> SimpleNamespace:
        opts = {
            "--network-min-delay-seconds": opt_min,
            "--network-max-delay-seconds": opt_max,
        }
        return SimpleNamespace(config=SimpleNamespace(getoption=opts.get))

    sleep_fn = root_conftest.sleep_network_delay.__wrapped__(_make_req(0.3, 0.3))
    assert sleep_fn() == 0.3
    assert sleeps == [0.3]

    zero_fn = root_conftest.sleep_network_delay.__wrapped__(_make_req(0.0, 0.0))
    assert zero_fn() == 0.0
    assert sleeps == [0.3]


def test_isolate_cli_environment_preserves_network_delay_vars(
    cli_conftest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DEGIRO_SESSION_ID", "secret-sid")
    monkeypatch.setenv("DEGIRO_USERNAME", "alice")
    monkeypatch.setenv("DEGIRO_NETWORK_MIN_DELAY_SECONDS", "1.5")
    monkeypatch.setenv("DEGIRO_NETWORK_MAX_DELAY_SECONDS", "2.5")

    cli_conftest._isolate_cli_environment.__wrapped__(monkeypatch, tmp_path)

    assert "DEGIRO_SESSION_ID" not in os.environ
    assert "DEGIRO_USERNAME" not in os.environ
    assert os.environ["DEGIRO_NETWORK_MIN_DELAY_SECONDS"] == "1.5"
    assert os.environ["DEGIRO_NETWORK_MAX_DELAY_SECONDS"] == "2.5"
    assert os.environ["DEGIRO_CONFIG_DIR"] == str(tmp_path / "isolated-cfg")


def test_cli_network_block_guard_reraises_block_errors_only_for_network_tests(
    cli_conftest: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from degiro_connector.cli import app as cli_app
    from degiro_connector.cli import main

    orig_emit_error = cli_app.emit_error

    # Offline test -> no-op
    offline_req = SimpleNamespace(
        node=SimpleNamespace(get_closest_marker=lambda _name: None)
    )
    cli_conftest._cli_network_block_guard.__wrapped__(offline_req, monkeypatch)
    assert cli_app.emit_error is orig_emit_error

    # Network test -> wraps emit_error
    network_req = SimpleNamespace(
        node=SimpleNamespace(get_closest_marker=lambda _name: object())
    )
    cli_conftest._cli_network_block_guard.__wrapped__(network_req, monkeypatch)
    assert cli_app.emit_error is not orig_emit_error

    # Direct block exceptions propagate instead of returning exit codes
    with pytest.raises(CaptchaRequiredError):
        cli_app.emit_error(CaptchaRequiredError("captcha"))
    with pytest.raises(MaintenanceError):
        cli_app.emit_error(MaintenanceError("maintenance"))
    with pytest.raises(DeGiroHTTPError):
        cli_app.emit_error(DeGiroHTTPError(status_code=429, url="https://example.test"))

    # Through main(): HTTP 429 propagates, while HTTP 500 still returns exit code 1
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("DEGIRO_SESSION_ID", "SID-TEST")
    monkeypatch.setenv("DEGIRO_INT_ACCOUNT", "12345")

    def _resp(status: int, content: bytes) -> requests.Response:
        res = requests.Response()
        res.status_code = status
        res._content = content
        return res

    monkeypatch.setattr(
        requests.Session, "request", lambda *a, **kw: _resp(429, b"rate limited")
    )
    with pytest.raises(DeGiroHTTPError) as exc_info:
        main(["account", "get-config"])
    assert exc_info.value.status_code == 429

    monkeypatch.setattr(
        requests.Session, "request", lambda *a, **kw: _resp(500, b"server error")
    )
    assert main(["account", "get-config"]) == 1
    assert "HTTP 500" in capsys.readouterr().err
