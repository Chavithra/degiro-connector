from collections.abc import Callable, Iterator
import os
import random
import time

import pytest

from degiro_connector.core.exceptions import (
    CaptchaRequiredError,
    DeGiroHTTPError,
    MaintenanceError,
)
from degiro_connector.trading import (
    READ_ONLY,
    TradingClient,
    TradingSession,
    authenticate,
    build_http_session,
    logout,
)
from degiro_connector.trading.models.credentials import Credentials

DEFAULT_NETWORK_MIN_DELAY_SECONDS = 2.0
DEFAULT_NETWORK_MAX_DELAY_SECONDS = 4.0

_BLOCKED_REASON_KEY = pytest.StashKey[str | None]()
_NETWORK_TEST_SEEN_KEY = pytest.StashKey[bool]()


def _env_int(name: str) -> int | None:
    raw = os.environ.get(name)
    return int(raw) if raw else None


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return float(raw) if raw else default


def is_api_block_error(exc: BaseException | None) -> str | None:
    """Return a short reason string if *exc* signals an API block or rate limit."""
    if isinstance(exc, CaptchaRequiredError):
        return "DEGIRO requested a CAPTCHA (CaptchaRequiredError)"
    if isinstance(exc, MaintenanceError):
        return "DEGIRO is under maintenance (MaintenanceError)"
    if isinstance(exc, DeGiroHTTPError) and exc.status_code == 429:
        return "DEGIRO returned HTTP 429 Too Many Requests"
    return None


def compute_network_delay(min_delay: float, max_delay: float) -> float:
    """Return a random delay in ``[min_delay, max_delay]`` seconds."""
    if max_delay <= 0:
        return 0.0
    if min_delay == max_delay:
        return min_delay
    return random.uniform(min_delay, max_delay)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--user-token",
        action="store",
        default=None,
        help="Quotecast credentials: `user_token`",
        type=int,
    )
    parser.addoption(
        "--session-id",
        action="store",
        default=None,
        help="Trading credentials: existing `session_id` (skips live login)",
        type=str,
    )
    parser.addoption(
        "--int-account",
        action="store",
        default=None,
        help="Trading credentials: `int_account`",
        type=int,
    )
    parser.addoption(
        "--username",
        action="store",
        default=None,
        help="Trading credentials: `username`",
        type=str,
    )
    parser.addoption(
        "--password",
        action="store",
        default=None,
        help="Trading credentials: `password`",
        type=str,
    )
    parser.addoption(
        "--totp-secret-key",
        action="store",
        default=None,
        help="Trading credentials: `totp_secret_key`",
        type=str,
    )
    parser.addoption(
        "--one-time-password",
        action="store",
        default=None,
        help="Trading credentials: `one_time_password`",
        type=str,
    )
    parser.addoption(
        "--network-min-delay-seconds",
        action="store",
        default=None,
        help=(
            "Minimum random delay in seconds between @pytest.mark.network tests "
            f"(default: {DEFAULT_NETWORK_MIN_DELAY_SECONDS}, or "
            "DEGIRO_NETWORK_MIN_DELAY_SECONDS)."
        ),
        type=float,
    )
    parser.addoption(
        "--network-max-delay-seconds",
        action="store",
        default=None,
        help=(
            "Maximum random delay in seconds between @pytest.mark.network tests "
            f"(default: {DEFAULT_NETWORK_MAX_DELAY_SECONDS}, or "
            "DEGIRO_NETWORK_MAX_DELAY_SECONDS)."
        ),
        type=float,
    )


def _resolve_network_delay_bounds(config: pytest.Config) -> tuple[float, float]:
    opt_min = config.getoption("--network-min-delay-seconds")
    opt_max = config.getoption("--network-max-delay-seconds")
    try:
        min_delay = (
            opt_min
            if opt_min is not None
            else _env_float(
                "DEGIRO_NETWORK_MIN_DELAY_SECONDS",
                DEFAULT_NETWORK_MIN_DELAY_SECONDS,
            )
        )
        max_delay = (
            opt_max
            if opt_max is not None
            else _env_float(
                "DEGIRO_NETWORK_MAX_DELAY_SECONDS",
                DEFAULT_NETWORK_MAX_DELAY_SECONDS,
            )
        )
    except ValueError as exc:
        raise pytest.UsageError(
            "DEGIRO_NETWORK_MIN_DELAY_SECONDS / "
            "DEGIRO_NETWORK_MAX_DELAY_SECONDS must be floats."
        ) from exc

    if min_delay < 0 or max_delay < 0:
        raise pytest.UsageError(
            "--network-min-delay-seconds and --network-max-delay-seconds must be >= 0."
        )
    if min_delay > max_delay:
        raise pytest.UsageError(
            "--network-min-delay-seconds must be <= --network-max-delay-seconds "
            f"(got {min_delay} > {max_delay})."
        )
    return min_delay, max_delay


def pytest_configure(config: pytest.Config) -> None:
    _resolve_network_delay_bounds(config)
    config.stash[_BLOCKED_REASON_KEY] = None
    config.stash[_NETWORK_TEST_SEEN_KEY] = False


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
    call: pytest.CallInfo[object],
) -> Iterator[None]:
    outcome = yield
    _ = outcome
    if (
        item.get_closest_marker("network") is not None
        and call.excinfo is not None
        and call.when in ("setup", "call")
    ):
        reason = is_api_block_error(call.excinfo.value)
        if reason is not None:
            item.config.stash[_BLOCKED_REASON_KEY] = reason


@pytest.fixture(autouse=True)
def _offline_guard(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail a test that reaches the network without ``@pytest.mark.network``."""
    if request.node.get_closest_marker("network") is not None:
        return

    def _refuse(host: object, *_args: object, **_kwargs: object) -> None:
        raise AssertionError(f"Mock the request to {host!r} or use mark.network.")

    monkeypatch.setattr("socket.getaddrinfo", _refuse)


@pytest.fixture(autouse=True)
def _network_rate_limit_guard(request: pytest.FixtureRequest) -> None:
    """Apply random jitter between network tests and abort if the API blocks us."""
    if request.node.get_closest_marker("network") is None:
        return

    blocked_reason = request.config.stash.get(_BLOCKED_REASON_KEY, None)
    if blocked_reason is not None:
        pytest.skip(f"Skipping remaining network tests: {blocked_reason}.")

    if request.config.stash.get(_NETWORK_TEST_SEEN_KEY, False):
        min_delay, max_delay = _resolve_network_delay_bounds(request.config)
        delay = compute_network_delay(min_delay, max_delay)
        if delay > 0:
            time.sleep(delay)
    request.config.stash[_NETWORK_TEST_SEEN_KEY] = True


@pytest.fixture(scope="function")
def sleep_network_delay(request: pytest.FixtureRequest) -> Callable[[], float]:
    """Return a callable that sleeps one configured random network delay."""

    def _sleep() -> float:
        min_delay, max_delay = _resolve_network_delay_bounds(request.config)
        delay = compute_network_delay(min_delay, max_delay)
        if delay > 0:
            time.sleep(delay)
        return delay

    return _sleep


@pytest.fixture(scope="session")  # read before the CLI tests clear DEGIRO_* vars
def user_token(request: pytest.FixtureRequest) -> int:
    token = request.config.getoption("--user-token")
    if token is None:
        token = _env_int("DEGIRO_USER_TOKEN")
    if token is None:
        pytest.skip(
            "Pass --user-token or set DEGIRO_USER_TOKEN to run network quotecast tests."
        )
    return int(token)


@pytest.fixture(scope="session")
def credentials(request: pytest.FixtureRequest) -> Credentials:
    int_account = request.config.getoption("--int-account")
    if int_account is None:
        int_account = _env_int("DEGIRO_INT_ACCOUNT")
    username = request.config.getoption("--username") or os.environ.get(
        "DEGIRO_USERNAME"
    )
    password = request.config.getoption("--password") or os.environ.get(
        "DEGIRO_PASSWORD"
    )
    totp_secret_key = (
        request.config.getoption("--totp-secret-key")
        or os.environ.get("DEGIRO_TOTP_SECRET")
        or None
    )
    one_time_password = (
        request.config.getoption("--one-time-password")
        or os.environ.get("DEGIRO_ONE_TIME_PASSWORD")
        or None
    )

    if not username or not password:
        pytest.skip(
            "Pass --username/--password or set DEGIRO_USERNAME/DEGIRO_PASSWORD "
            "to run network trading tests."
        )

    return Credentials(
        int_account=int_account,
        username=username,
        password=password,
        totp_secret_key=totp_secret_key,
        one_time_password=one_time_password,
    )


@pytest.fixture(scope="session")
def trading_session(request: pytest.FixtureRequest) -> Iterator[TradingSession]:
    """Reuse an existing session ID or authenticate once per pytest session."""
    blocked_reason = request.config.stash.get(_BLOCKED_REASON_KEY, None)
    if blocked_reason is not None:
        pytest.skip(f"Skipping remaining network tests: {blocked_reason}.")

    session_id = request.config.getoption("--session-id") or os.environ.get(
        "DEGIRO_SESSION_ID"
    )
    int_account = request.config.getoption("--int-account")
    if int_account is None:
        int_account = _env_int("DEGIRO_INT_ACCOUNT")

    if session_id:
        yield TradingSession(session_id=session_id, int_account=int_account)
        return

    creds: Credentials = request.getfixturevalue("credentials")
    with build_http_session() as http_session:
        try:
            session = authenticate(creds, http_session=http_session)
        except BaseException as exc:
            reason = is_api_block_error(exc)
            if reason is not None:
                request.config.stash[_BLOCKED_REASON_KEY] = reason
            raise
        try:
            yield session
        finally:
            try:
                logout(session, http_session=http_session)
            except Exception:
                pass


@pytest.fixture(scope="session")
def trading_client(trading_session: TradingSession) -> Iterator[TradingClient]:
    """Session-scoped read-only TradingClient for live network tests."""
    with build_http_session() as http_session:
        yield TradingClient(
            trading_session=trading_session,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
