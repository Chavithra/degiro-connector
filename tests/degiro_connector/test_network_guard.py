"""Offline unit tests for network rate-limit jitter and block-guard helpers."""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest

from degiro_connector.core.exceptions import (
    CaptchaRequiredError,
    DeGiroHTTPError,
    MaintenanceError,
)

pytest_plugins = ["pytester"]
pytestmark = pytest.mark.trading

HERE = Path(__file__).parent
DELAY = ("--network-min-delay-seconds=0.4", "--network-max-delay-seconds=0.4")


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


@pytest.fixture
def project(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty project using this repository's conftest, without any credentials."""
    for name in (
        "SESSION_ID",
        "INT_ACCOUNT",
        "USERNAME",
        "PASSWORD",
        "TOTP_SECRET",
        "ONE_TIME_PASSWORD",
        "NETWORK_MIN_DELAY_SECONDS",
        "NETWORK_MAX_DELAY_SECONDS",
    ):
        monkeypatch.delenv(f"DEGIRO_{name}", raising=False)
    pytester.makeini("[pytest]\nmarkers =\n    network\n")
    pytester.makeconftest((HERE / "conftest.py").read_text(encoding="utf-8"))
    return pytester.path


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr("time.sleep", recorded.append)
    return recorded


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _request(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a request was sent")

    monkeypatch.setattr("requests.Session.request", _request)


@pytest.mark.parametrize(
    ("flags", "message"),
    [
        (["--network-min-delay-seconds=-0.1"], "must be >= 0"),
        (
            ["--network-min-delay-seconds=2", "--network-max-delay-seconds=1"],
            "must be <=",
        ),
    ],
)
def test_invalid_delay_options_stop_the_run(
    flags: list[str], message: str, project: Path, pytester: pytest.Pytester
) -> None:
    result = pytester.runpytest_inprocess(*flags)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"*{message}*"])


def test_network_tests_are_spaced_and_stop_once_blocked(
    project: Path, pytester: pytest.Pytester, sleeps: list[float]
) -> None:
    pytester.makepyfile("""
        import pytest
        from degiro_connector.core.exceptions import CaptchaRequiredError

        def test_offline_1(): pass
        @pytest.mark.network
        def test_first(): pass
        def test_offline_2(): pass
        @pytest.mark.network
        def test_blocked(): raise CaptchaRequiredError("captcha")
        @pytest.mark.network
        def test_never_runs(): raise AssertionError
        def test_offline_3(): pass
        """)
    result = pytester.runpytest_inprocess("-rs", *DELAY)
    result.assert_outcomes(passed=4, failed=1, skipped=1)
    result.stdout.fnmatch_lines(["*Skipping remaining network tests*CAPTCHA*"])
    assert sleeps == [0.4]  # not before the first one, nor when skipping


def test_only_network_tests_can_reach_the_network(
    project: Path, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("socket.getaddrinfo", lambda *_a, **_k: ["resolved"])
    pytester.makepyfile("""
        import socket
        import pytest
        import requests

        def test_offline():
            with pytest.raises(AssertionError, match="mark.network"):
                requests.get("https://trader.degiro.nl", timeout=1)

        @pytest.mark.network
        def test_live():
            assert socket.getaddrinfo("trader.degiro.nl", 443) == ["resolved"]
        """)
    pytester.runpytest_inprocess().assert_outcomes(passed=2)


def test_delay_bounds_can_come_from_the_environment(
    project: Path,
    pytester: pytest.Pytester,
    sleeps: list[float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEGIRO_NETWORK_MIN_DELAY_SECONDS", "0.3")
    monkeypatch.setenv("DEGIRO_NETWORK_MAX_DELAY_SECONDS", "0.3")
    pytester.makepyfile("""
        def test_sleep(sleep_network_delay):
            assert sleep_network_delay() in (0.0, 0.3)
        """)
    pytester.runpytest_inprocess().assert_outcomes(passed=1)
    zero = ("--network-min-delay-seconds=0", "--network-max-delay-seconds=0")
    pytester.runpytest_inprocess(*zero).assert_outcomes(passed=1)
    assert sleeps == [0.3]


def test_trading_session_reuses_an_existing_session_id(
    project: Path,
    pytester: pytest.Pytester,
    no_network: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DEGIRO_SESSION_ID", "existing-sid")
    monkeypatch.setenv("DEGIRO_INT_ACCOUNT", "123456")
    pytester.makepyfile("""
        def test_session(trading_session):
            assert trading_session.session_id == "existing-sid"
            assert trading_session.int_account == 123456
        """)
    pytester.runpytest_inprocess().assert_outcomes(passed=1)


def test_refused_login_is_not_repeated(
    project: Path, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    logins: list[object] = []

    def _authenticate(credentials: object, **_kwargs: object) -> None:
        logins.append(credentials)
        raise CaptchaRequiredError("captcha required")

    monkeypatch.setattr("degiro_connector.trading.authenticate", _authenticate)
    monkeypatch.setenv("DEGIRO_USERNAME", "alice")
    monkeypatch.setenv("DEGIRO_PASSWORD", "secret")
    pytester.makepyfile("""
        import pytest

        pytestmark = pytest.mark.network

        def test_1(trading_session): pass
        def test_2(trading_session): pass
        """)
    zero = ("--network-min-delay-seconds=0", "--network-max-delay-seconds=0")
    result = pytester.runpytest_inprocess(*zero)
    result.assert_outcomes(errors=2)
    assert len(logins) == 1


def test_empty_optional_credentials_count_as_missing(
    project: Path, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEGIRO_USERNAME", "alice")
    monkeypatch.setenv("DEGIRO_PASSWORD", "secret")
    monkeypatch.setenv("DEGIRO_TOTP_SECRET", "")
    monkeypatch.setenv("DEGIRO_ONE_TIME_PASSWORD", "")
    pytester.makepyfile("""
        def test_credentials(credentials):
            assert credentials.totp_secret_key is None
            assert credentials.one_time_password is None
        """)
    pytester.runpytest_inprocess().assert_outcomes(passed=1)


@pytest.fixture
def cli_project(project: Path) -> Path:
    path = project / "cli"
    path.mkdir()
    source = (HERE / "cli" / "conftest.py").read_text(encoding="utf-8")
    (path / "conftest.py").write_text(source, encoding="utf-8")
    return path


def test_cli_tests_do_not_see_the_hosts_configuration(
    cli_project: Path, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEGIRO_SESSION_ID", "secret-sid")
    monkeypatch.setenv("DEGIRO_USERNAME", "alice")
    monkeypatch.setenv("DEGIRO_CONFIG_DIR", "/home/alice/.config/degiro-connector")
    monkeypatch.setenv("DEGIRO_NETWORK_MIN_DELAY_SECONDS", "1.5")
    (cli_project / "test_env.py").write_text("""
import os

def test_env(tmp_path):
    left = {k: v for k, v in os.environ.items() if k.startswith("DEGIRO_")}
    assert left == {
        "DEGIRO_CONFIG_DIR": str(tmp_path / "isolated-cfg"),
        "DEGIRO_NETWORK_MIN_DELAY_SECONDS": "1.5",
    }
""")
    pytester.runpytest_inprocess().assert_outcomes(passed=1)


@pytest.mark.cli
def test_cli_block_errors_stop_network_tests_only(
    cli_project: Path, pytester: pytest.Pytester
) -> None:
    (cli_project / "test_block.py").write_text("""
import pytest
import requests
from degiro_connector.cli import main

ARGS = ["trading", "--session-id", "S", "--int-account", "1", "account", "get-config"]

def _reply(monkeypatch, status):
    response = requests.Response()
    response.status_code = status
    response._content = b"refused"
    monkeypatch.setattr("requests.Session.request", lambda *a, **k: response)

def test_offline(monkeypatch):
    _reply(monkeypatch, 429)
    assert main(ARGS) == 1

@pytest.mark.network
def test_server_error(monkeypatch):
    _reply(monkeypatch, 500)
    assert main(ARGS) == 1

@pytest.mark.network
def test_rate_limited(monkeypatch):
    _reply(monkeypatch, 429)
    main(ARGS)

@pytest.mark.network
def test_never_runs():
    raise AssertionError
""")
    zero = ("--network-min-delay-seconds=0", "--network-max-delay-seconds=0")
    result = pytester.runpytest_inprocess("-rs", *zero)
    result.assert_outcomes(passed=2, failed=1, skipped=1)
    result.stdout.fnmatch_lines(["*Skipping remaining network tests*429*"])
