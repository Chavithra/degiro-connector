import os

import pytest

from degiro_connector.trading.models.credentials import Credentials


def _env_int(name: str) -> int | None:
    raw = os.environ.get(name)
    return int(raw) if raw else None


def pytest_addoption(parser):
    parser.addoption(
        "--user-token",
        action="store",
        default=None,
        help="Quotecast credentials: `user_token`",
        type=int,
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


@pytest.fixture(scope="function")
def user_token(request) -> int:
    token = request.config.getoption("--user-token")
    if token is None:
        token = _env_int("DEGIRO_USER_TOKEN")
    if token is None:
        pytest.skip(
            "Pass --user-token or set DEGIRO_USER_TOKEN to run network quotecast tests."
        )
    return int(token)


@pytest.fixture(scope="function")
def credentials(request) -> Credentials:
    int_account = request.config.getoption("--int-account")
    if int_account is None:
        int_account = _env_int("DEGIRO_INT_ACCOUNT")
    username = request.config.getoption("--username") or os.environ.get(
        "DEGIRO_USERNAME"
    )
    password = request.config.getoption("--password") or os.environ.get(
        "DEGIRO_PASSWORD"
    )
    totp_secret_key = request.config.getoption("--totp-secret-key") or os.environ.get(
        "DEGIRO_TOTP_SECRET"
    )
    one_time_password = request.config.getoption(
        "--one-time-password"
    ) or os.environ.get("DEGIRO_ONE_TIME_PASSWORD")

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
