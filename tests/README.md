# Degiro Connector: Tests

Guide to running offline unit tests, live network tests, `.env` credential loading, and coverage for `degiro-connector`.

## Table of Contents

- [1. Requirements](#1-requirements)
- [2. Loading Credentials from `.env` (Network Tests)](#2-loading-credentials-from-env-network-tests)
- [3. Running Different Kinds of Tests](#3-running-different-kinds-of-tests)
  - [3.1. Offline Unit Tests (No Network)](#31-offline-unit-tests-no-network)
  - [3.2. Live Network Tests](#32-live-network-tests)
  - [3.3. Targeted Runs](#33-targeted-runs)
- [4. Coverage](#4-coverage)
- [5. Layout](#5-layout)

## 1. Requirements

Install the development and optional extras (`pytest`, `pytest-mock`, CLI, and Quotecast dependencies):

```bash
pip install -e ".[all,dev]"
```

## 2. Loading Credentials from `.env` (Network Tests)

Offline unit tests require no credentials or network access.

CLI tests also automatically scrub host `DEGIRO_*` environment variables via [conftest.py](degiro_connector/cli/conftest.py).

Live `@pytest.mark.network` tests read credentials from environment variables (or `pytest` CLI options).

Copy `.env.example` to `.env` (gitignored) at the repository root and load it before running `pytest`:

```bash
cp .env.example .env
set -a && source .env && set +a
pytest -m network

# Or with uv (no manual export needed):
uv run --env-file .env pytest -m network
```

Supported environment variables and `pytest` CLI overrides are defined in [conftest.py](degiro_connector/conftest.py).

CLI flags take precedence over environment variables, and tests are skipped automatically if required values are missing:

| Environment Variable | Pytest CLI Option | Fixture / Scope |
|:-|:-|:-|
| `DEGIRO_USER_TOKEN` | `--user-token` | `user_token` (network Quotecast tests) |
| `DEGIRO_SESSION_ID` | `--session-id` | `trading_session` / `trading_client`<br>(reuses session without calling `/login`) |
| `DEGIRO_USERNAME` | `--username` | `credentials` / `trading_session`<br>(network Trading tests) |
| `DEGIRO_PASSWORD` | `--password` | `credentials` / `trading_session`<br>(network Trading tests) |
| `DEGIRO_INT_ACCOUNT` | `--int-account` | `credentials` / `trading_session` (optional) |
| `DEGIRO_TOTP_SECRET` | `--totp-secret-key` | `credentials` (optional) |
| `DEGIRO_ONE_TIME_PASSWORD` | `--one-time-password` | `credentials` (optional) |
| `DEGIRO_NETWORK_MIN_DELAY_SECONDS` | `--network-min-delay-seconds` | Minimum random delay in seconds between `@pytest.mark.network` tests<br>(default `2.0`) |
| `DEGIRO_NETWORK_MAX_DELAY_SECONDS` | `--network-max-delay-seconds` | Maximum random delay in seconds between `@pytest.mark.network` tests<br>(default `4.0`) |

> [!CAUTION]
> Prefer `.env` over CLI flags like `--password` or `--totp-secret-key` so secrets do not end up in shell history or process listings.

To reduce the risk of DEGIRO rate limits or CAPTCHA blocks during live runs, [conftest.py](degiro_connector/conftest.py) applies three built-in safeguards:

- **Random jitter between network calls:** An autouse guard sleeps a random delay (`2.0`–`4.0` seconds by default) before each subsequent `@pytest.mark.network` test.

  Configure bounds via `[--network-min-delay-seconds, --network-max-delay-seconds]`; live CLI tests also apply the same delay between consecutive CLI calls within a test.

  Offline tests never sleep; pass `--network-min-delay-seconds=0 --network-max-delay-seconds=0` to disable jitter.
- **Session-scoped login:** `trading_session` and the read-only `trading_client` fixture reuse `--session-id` / `DEGIRO_SESSION_ID` when provided.

  Otherwise they authenticate once per pytest session and log out on teardown.
- **Stop-on-block guard:** If any network test hits `CaptchaRequiredError`, `MaintenanceError`, or HTTP `429`, execution halts cleanly.

  All remaining `@pytest.mark.network` tests in the session are automatically skipped.

## 3. Running Different Kinds of Tests

Markers are configured with `--strict-markers` in `pytest.ini` (`trading`, `quotecast`, `cli`, `network`).

### 3.1. Offline Unit Tests (No Network)

Run the offline unit test suite without credentials or network access using the commands below:

```bash
# All offline unit tests (recommended default; matches CI)
pytest -m "not network"

# Trading core unit tests only
pytest tests/degiro_connector/trading -m "not network"

# CLI unit tests only
pytest -m "cli and not network"
pytest tests/degiro_connector/cli -m "not network"

# Quotecast unit tests only
pytest -m "quotecast and not network"

# All tests marked `trading` (Trading core + offline CLI)
pytest -m "trading and not network"
```

### 3.2. Live Network Tests

Run the live read-only smoke suites against DEGIRO endpoints after loading credentials from `.env`:

```bash
# All live network tests (with .env loaded; default 2.0–4.0s random delay)
pytest -m network

# Customize or disable inter-test random delay (in seconds)
pytest -m network --network-min-delay-seconds=1.0 --network-max-delay-seconds=3.0
pytest -m network --network-min-delay-seconds=0 --network-max-delay-seconds=0

# Trading network tests only (read-only smoke suite)
pytest -m "trading and network"

# CLI network tests only (read-only smoke suite)
pytest -m "cli and network"

# Quotecast network tests only
pytest -m "quotecast and network"

# Or pass a single non-secret option directly
pytest -m "quotecast and network" --user-token=<your-user-token>
```

Live network suites live in three files:

- [test_trading_network.py](degiro_connector/trading/test_trading_network.py) — strictly read-only via `trading_client`.
- [test_cli_network.py](degiro_connector/cli/test_cli_network.py) — strictly read-only via `--allowlist read-only`.
- [test_quotecast_network.py](degiro_connector/quotecast/test_quotecast_network.py) — live Quotecast chart and streaming checks.

### 3.3. Targeted Runs

Run a single test module or filter tests by name expression when iterating locally:

```bash
# Single test file
pytest tests/degiro_connector/trading/test_auth.py

# Filter by test name expression
pytest -m "not network" -k "test_login"
```

## 4. Coverage

Measure offline code coverage across the package with `coverage`:

```bash
coverage run --source=degiro_connector -m pytest -m "not network"
coverage report -m
```

## 5. Layout

Tests mirror the package layout under `tests/degiro_connector/`:

- `tests/degiro_connector/conftest.py` — shared CLI options and `user_token` / `credentials` fixtures.
- `tests/degiro_connector/trading/` — auth, transport, guardrails, `TradingClient`, `ManagedTradingClient`, domain services, and read-only live Trading network tests.
- `tests/degiro_connector/cli/` — CLI auth/config, command reflection/discovery, execution, tabular/CSV rendering, and read-only live CLI network tests.

  Includes autouse env/config isolation and block-guard propagation in `cli/conftest.py`.
- `tests/degiro_connector/quotecast/` — `ChartFetcher`, `SeriesFormatter`, `TickerFetcher`, ticker parsing, and live Quotecast network tests.
