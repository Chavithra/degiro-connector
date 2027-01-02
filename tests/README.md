# Degiro Connector: Tests

This guide explains how to run the `degiro-connector` tests.

**Scope**

- **Covers:** offline and live network tests, `.env` credentials, coverage, static checks, and shared fixtures.
- **Does not cover:** the design of the packages under test (see the [Trading developer guide](../src/degiro_connector/trading/README.md#2-developer-guide)).

## Table of Contents

- [1. Requirements](#1-requirements)
- [2. Loading Credentials from `.env` (Network Tests)](#2-loading-credentials-from-env-network-tests)
- [3. Running Different Kinds of Tests](#3-running-different-kinds-of-tests)
  - [3.1. Offline Unit Tests (No Network)](#31-offline-unit-tests-no-network)
  - [3.2. Live Network Tests](#32-live-network-tests)
  - [3.3. Targeted Runs](#33-targeted-runs)
- [4. Coverage & Static Checks](#4-coverage--static-checks)
- [5. Layout](#5-layout)

## 1. Requirements

Running the tests requires the development and CLI extras (`pytest`, `pytest-mock`, and CLI dependencies):

```bash
pip install -e ".[all,dev]"
```

## 2. Loading Credentials from `.env` (Network Tests)

This section explains how to give the live network tests access to your DEGIRO account.

Each kind of test treats credentials differently:

- **Offline unit tests:** require no credentials or network access.
- **CLI tests:** also scrub host `DEGIRO_*` environment variables, via [conftest.py](degiro_connector/cli/conftest.py).
- **Live `@pytest.mark.network` tests:** read credentials from environment variables (or `pytest` CLI options).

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

- **Random jitter between network calls:** An autouse guard sleeps before each subsequent `@pytest.mark.network` test.

  The delay is random, `2.0`–`4.0` seconds by default.

  Configure bounds via `[--network-min-delay-seconds, --network-max-delay-seconds]`.

  Live CLI tests also apply the same delay between consecutive CLI calls within a test.

  Offline tests never sleep; pass `--network-min-delay-seconds=0 --network-max-delay-seconds=0` to disable jitter.
- **Session-scoped login:** `trading_session` and the read-only `trading_client` fixture reuse `--session-id` / `DEGIRO_SESSION_ID` when provided.

  Otherwise they authenticate once per pytest session and log out on teardown.
- **Stop-on-block guard:** If any network test hits `CaptchaRequiredError`, `MaintenanceError`, or HTTP `429`, execution halts cleanly.

  All remaining `@pytest.mark.network` tests in the session are automatically skipped.

## 3. Running Different Kinds of Tests

This section shows how to select which tests to run, using these `pytest` markers:

- `network`: tests that call DEGIRO.
- `trading`, `quotecast`, `cli`: tests for that part of the package.

Markers are declared in `pytest.ini`, and `--strict-markers` rejects unknown ones.

### 3.1. Offline Unit Tests (No Network)

Offline tests need no credentials, and are the ones CI runs:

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

# Quotecast CLI unit tests only
pytest -m "cli and quotecast and not network"

# All tests marked `trading` (Trading core + offline CLI)
pytest -m "trading and not network"
```

### 3.2. Live Network Tests

Live tests call DEGIRO with your account, so load your credentials first:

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

# Quotecast CLI network tests only
pytest -m "cli and quotecast and network"

# Or pass a single non-secret option directly
pytest -m "quotecast and network" --user-token=<your-user-token>
```

Live network suites live in four files:

- [test_trading_network.py](degiro_connector/trading/test_trading_network.py) — strictly read-only via `trading_client`.
- [test_cli_network.py](degiro_connector/cli/test_cli_network.py) — strictly read-only via `--allowlist read-only`.
- [test_quotecast_network.py](degiro_connector/quotecast/test_quotecast_network.py) — live Quotecast chart and streaming checks.
- [test_cli_quotecast_network.py](degiro_connector/cli/test_cli_quotecast_network.py) — live Quotecast CLI chart, quote, and stream smoke checks.

### 3.3. Targeted Runs

While working on a change, you can run a single file or filter tests by name:

```bash
# Single test file
pytest tests/degiro_connector/trading/test_auth.py

# Filter by test name expression
pytest -m "not network" -k "test_login"
```

## 4. Coverage & Static Checks

This section shows how to measure test coverage, and run the same static checks as CI:

```bash
coverage run --source=degiro_connector -m pytest -m "not network"
coverage report -m

# Static checks (matching CI)
flake8 src tests examples --ignore=E203,E704,W503 --count --show-source --statistics --max-line-length=89
black --check src tests examples
mypy src tests examples
```

## 5. Layout

This section describes the shared test files; the others mirror the package layout under `tests/degiro_connector/`:

- `tests/degiro_connector/conftest.py` — shared CLI options and fixtures:
  - `user_token` / `credentials` — read from CLI options or `DEGIRO_*` variables; the test is skipped when they are missing.
  - `trading_session` / `trading_client` — one login per run and a `READ_ONLY` client built on it.
  - `sleep_network_delay` — call it between two consecutive requests of one live test.
  - Autouse guard (offline): tests without `@pytest.mark.network` fail if they reach the network.
  - Autouse guard (live): network tests are spaced, and skipped once DEGIRO blocks us.
- `tests/degiro_connector/test_network_guard.py` — offline tests of these fixtures and guards, run in a nested `pytest`.
- `tests/degiro_connector/test_response_encoding.py` — decoding of response bodies, shared by all transports.
- `tests/degiro_connector/test_secret_hygiene.py` — secrets never appear in errors, tracebacks or `repr()`.
- `tests/degiro_connector/trading/test_request_contracts.py` — the exact request of every `Operation`; fails when a new one has no entry.
- `tests/degiro_connector/cli/conftest.py` — autouse env/config isolation and block-guard propagation.
