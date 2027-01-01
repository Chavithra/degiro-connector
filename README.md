# Degiro Connector

A typed Python client and CLI for DEGIRO's Trading and Quotecast APIs.

> [!NOTE]
> **v4 (`main`)** — For legacy **v3**, see the `3.x` branch.
>
> To upgrade from v3, read [MIGRATION.md](MIGRATION.md).

Contributions and questions are welcome!

⭐ Hopefully you have starred the project ⭐

## Table of Contents

- [1. Installation](#1-installation)
- [2. Quickstart](#2-quickstart)
  - [2.1. CLI](#21-cli)
  - [2.2. Python (Trading API)](#22-python-trading-api)
- [3. CLI](#3-cli)
  - [3.1. Setup & Authentication](#31-setup--authentication)
  - [3.2. Output Formats, JMESPath Queries & Presets](#32-output-formats-jmespath-queries--presets)
  - [3.3. Safety Allowlists, JSON Input & Exit Codes](#33-safety-allowlists-json-input--exit-codes)
- [4. Trading (Python API)](#4-trading-python-api)
  - [4.1. Client Lifecycle & Credentials](#41-client-lifecycle--credentials)
  - [4.2. Authentication & Managed Client](#42-authentication--managed-client)
  - [4.3. Safety & Error Handling](#43-safety--error-handling)
  - [4.4. Services Overview](#44-services-overview)
- [5. Quotecast (Python API)](#5-quotecast-python-api)
  - [5.1. Public API Overview](#51-public-api-overview)
  - [5.2. Historical Charts (`ChartFetcher` & `SeriesFormatter`)](#52-historical-charts-chartfetcher--seriesformatter)
  - [5.3. Real-Time Streaming (`QuotecastSession` & `TickerFetcher`)](#53-real-time-streaming-quotecastsession--tickerfetcher)
- [6. Reference](#6-reference)
- [7. Examples](#7-examples)
- [8. Contributing](#8-contributing)
- [9. License](#9-license)

## 1. Installation

Requires Python **>= 3.10**. Install everything with `[all]`, or pick only the extras you need:

```bash
# Recommended: full v4 installation (CLI + Quotecast)
pip install "degiro-connector[all]"

# Selective v4 installation
pip install degiro-connector                   # core Trading client only
pip install "degiro-connector[cli]"            # CLI (cyclopts, jmespath, rich)
pip install "degiro-connector[quotecast]"      # polars DataFrame helpers

# Legacy v3 (maintained on the 3.x branch)
pip install "degiro-connector>=3,<4"
```

## 2. Quickstart

Get started in minutes using either the terminal CLI or the typed Python `TradingClient`.

### 2.1. CLI

Configure your account once with `setup`, then run queries directly from the terminal:

```bash
degiro-connector setup
degiro-connector products search stocks --search-text apple
```

### 2.2. Python (Trading API)

Load your DEGIRO credentials from environment variables and pass a managed HTTP session to `TradingClient.from_credentials()`:

```python
import os

from degiro_connector.trading import Credentials, TradingClient, build_http_session

credentials = Credentials(
    username=os.environ["DEGIRO_USERNAME"],
    password=os.environ["DEGIRO_PASSWORD"],
    totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET"),
)

with build_http_session() as http_session:
    client = TradingClient.from_credentials(credentials, http_session=http_session)
    info = client.products.get_info([331868])
```

Looking for historical charts or live quotes? Jump to [Quotecast (Python API)](#5-quotecast-python-api).

## 3. CLI

Install the `[cli]` extra to enable the `degiro-connector` CLI (`cyclopts` + `jmespath`; `polars`-free).

It exposes all `TradingClient` services, the unauthenticated company logo helpers, guided setup, session management, schema inspection, and `json` / `table` / `csv` output.

Quotecast CLI commands are not included yet.

> [!TIP]
> Run `degiro-connector <command> --help` for option types, enum choices, and defaults.
>
> Run `degiro-connector schema [target]` for Pydantic JSON Schemas and available query presets.

### 3.1. Setup & Authentication

The CLI handles interactive or scripted onboarding, local session storage, and credential resolution automatically.

**One-time setup & session management:**

```bash
# Interactive setup (credentials, defaults, optional remember-device & login)
degiro-connector setup

# Or non-interactive setup + login
degiro-connector setup --import-credentials credentials.json --remember-device
degiro-connector auth login

# Inspect resolved config paths/settings (secrets masked) and session status
degiro-connector config show
degiro-connector auth status --verify

# End the active session (deletes session.json only; keeps config/credentials/device)
degiro-connector auth logout
```

**Everyday queries** (table by default, or JSON/CSV with `--output`):

```bash
degiro-connector account get-update \
  --request-list '[{"option":"portfolio"},{"option":"cashFunds"}]' \
  --query-preset portfolio

degiro-connector portfolio get-transactions-history \
  --from-date 2026-01-01 --to-date 2026-03-31 \
  --output csv --csv-delimiter ';' --out transactions.csv

degiro-connector --output json account get-info
```

- **Settings precedence:** CLI flags → `DEGIRO_*` environment variables → `config.json` → built-in defaults.
- **Session precedence:** `--session-id` / `DEGIRO_SESSION_ID` → `session.json` → live login via `DEGIRO_USERNAME` / `DEGIRO_PASSWORD` or `credentials.json`.

  When `device.json` is present, it is attached automatically during live login.

> [!CAUTION]
> There are intentionally **no `--password` or `--totp-secret` CLI flags** so secrets never leak into shell history or process listings.
>
> Use interactive `setup` / `auth login` prompts, `DEGIRO_*` environment variables, or `credentials.json` (`0600`).
>
> The CLI warns on `stderr` if any secret file has permissions wider than `0600`.

### 3.2. Output Formats, JMESPath Queries & Presets

Every command supports multiple output formats, JMESPath filtering, and built-in or user-defined query presets:

- **`--output table`** *(default)*: Styled Rich table in interactive terminals.

  Falls back to plain ASCII (zero ANSI codes) when piped, redirected with `--out`, or run with `--no-rich-help`.
- **`--output json`**: Pydantic-serialized JSON for scripts, `jq`, and pipelines.
- **`--output csv`**: RFC 4180 UTF-8 CSV (`\n` line endings).

  Single objects render vertically as `field,value` (use `--query "[@]"` for a 1-row horizontal CSV).
- **`--query <expr>`**: Custom JMESPath expression applied to the command's JSON output.

  Includes an `entries(obj)` helper that converts any JSON object into `[{"key": k, "value": v}, ...]` rows.

  Mutually exclusive with `--query-preset`; composes with `--columns`.

<details>
<summary>Special output types (<code>schema</code>, <code>Report</code>, <code>CompanyLogo</code>)</summary>

| Command / Type | Default Behavior & Restrictions |
|:-|:-|
| `schema <command>` | Emits Pydantic JSON Schema as JSON by default unless `--output` is passed.<br>`schema` with no target defaults to a table. |
| `Report`<br>(`account get-account-report`,<br>`account get-position-report`) | `--format csv` reports render as a table by default.<br>Use `--output csv`, `--columns`, or `--csv-delimiter` for raw/reshaped CSV.<br>Binary (`pdf`, `xls`) and `html` reports write raw bytes/text without `--output`.<br>They reject explicit `--output`, `--query`, `--query-preset`, or `--columns` with exit code `2`. |
| `CompanyLogo`<br>(`company get-company-logo`) | Requires `--out <path>` and writes raw image bytes by default.<br>Rejects explicit `--output`, `--query`, `--query-preset`, and `--columns`. |

</details>

Built-in presets are applied automatically on `--output table|csv` (or explicitly via `--query-preset <name>`).

Other commands auto-unwrap single-collection payloads or render key/value tables automatically:

| Command / Pattern | Built-In Presets (`*` = default for `table`/`csv`) |
|:-|:-|
| `account.get-update` | `portfolio`, `portfolio-full`, `orders`, `historical-orders`,<br>`cash-funds`, `total-portfolio`, `transactions`, `alerts`<br>*(auto-selected when one section is populated; requires `--query-preset` when multiple are populated)* |
| `account.get-overview` | `summary*`, `full` |
| `products.search.*` | `summary*`, `full` |
| `products.get-info` | `summary*`, `full` |
| `portfolio.get-transactions-history` | `summary*`, `full` |
| `orders.get-history` | `summary*`, `full` |
| `favorites.get` | `summary*`, `full` |
| `notes.get` | `summary*`, `full` |
| `news.get-by-company` | `summary*`, `full` |
| `news.get-latest` | `summary*`, `full` |
| `news.get-agenda` | `summary*` |

Add or override presets per command (or wildcard like `"products.search.*"`) in `~/.config/degiro-connector/query_presets.json`.

Inspect all resolved presets with `degiro-connector schema <command>`:

```json
{
  "account.get-update": {
    "my-positions": {
      "description": "Non-zero positions with break-even price",
      "query": "portfolio.items[?size > `0`].{id: id, size: size, value: value, be: break_even_price}"
    }
  }
}
```

### 3.3. Safety Allowlists, JSON Input & Exit Codes

Pass `--allowlist` (or set `DEGIRO_ALLOWLIST` / `config.json`) to enforce the client-side `GuardedTransport` allowlist.

See [Operation Allowlists](#operation-allowlists) for how presets work, and combine presets with commas (for example, `--allowlist read,order-check`):

| Preset | Allowed Operations |
|:-|:-|
| `all` *(default)* | All operations (no guard) |
| `read-only` / `read` | `READ_ONLY` |
| `order-check` | `ORDER_CHECK_OPERATIONS` (`orders check`) |
| `workspace-write` | `WORKSPACE_WRITE_OPERATIONS` (favorites & notes writes) |
| `trade` | `TRADE_OPERATIONS` (`orders confirm`, `update`, `delete`) |
| `no-trades` | `ALL_OPERATIONS - TRADE_OPERATIONS` |

For scripts and LLM tool-calling, inspect exact input/output JSON Schemas with `schema` and pass structured arguments with `--json`:

```bash
degiro-connector schema
degiro-connector schema orders.check.limit
degiro-connector account get-overview --json '{"from_date":"2026-01-01","to_date":"2026-03-31"}'
echo '{"product_ids":[331868,846772]}' | degiro-connector products get-info --json -
```

Exit codes (all errors are written to `stderr`, never `stdout`):

| Code | Meaning |
|:-|:-|
| `0` | Success |
| `1` | General `DeGiroError` or unexpected error |
| `2` | CLI usage error, Pydantic validation error,<br>`OutputFormatError`, JSON parse error, or missing `[cli]` extra |
| `3` | `DeGiroAuthError`<br>(missing/expired session, 2FA or in-app approval required, login failure) |
| `4` | `OperationNotAllowedError` (blocked by active `--allowlist` guard) |

See [CLI Reference](src/degiro_connector/cli/README.md) for all configuration files, environment variables, global flags, and the full command catalog.

## 4. Trading (Python API)

The `degiro_connector.trading` package provides a typed, service-oriented client for DEGIRO's Trading API.

It features explicit session lifecycle management, a structured error hierarchy, and client-side safety guardrails.

### 4.1. Client Lifecycle & Credentials

Authenticate with `Credentials` and pick the `TradingClient` initialization pattern that matches your script's session and HTTP pooling needs.

#### `Credentials` Rules

Construct `Credentials(username=..., password=..., ...)` from environment variables or a secret manager (see [Quickstart](#22-python-trading-api)):

- `password` and `totp_secret_key` are `SecretStr` fields (plain `str` inputs are accepted and wrapped automatically).
- Set at most **one** of `totp_secret_key`, `one_time_password`, or `in_app_token` (`ValueError` is raised if multiple are set).
- `int_account` is optional; when omitted, `authenticate()` resolves it via `CLIENT_DETAILS` (`fetch_int_account=True` by default).

#### Choosing a Client Pattern

Match your script's lifecycle and authentication needs to one of the client construction patterns below:

| Goal | Recommended Pattern |
|:-|:-|
| Most scripts (recommended default) | `with build_http_session() as s:`<br>`TradingClient.from_credentials(creds, http_session=s)` |
| Self-managed quick script | `with TradingClient.from_credentials(creds) as client:`<br>(owns and closes its own `http_session`; discards `Credentials` after login) |
| Resume a cached `TradingSession` | `TradingClient(trading_session=TradingSession(session_id=..., int_account=...))` |
| Full control over 2FA, proxies, or custom headers | `authenticate(creds, http_session=s)`<br>→ `TradingClient(trading_session=..., http_session=s)` |
| Long-running unattended scripts | `ManagedTradingClient`<br>(auto-reauthenticates once on `SessionExpiredError`) |

```python
from degiro_connector.trading import (
    TradingClient,
    TradingSession,
    authenticate,
    build_http_session,
)

# Resuming a cached TradingSession (frozen value object; session_id masked in repr)
cached = TradingSession(session_id="cached-session-id", int_account=123456)
client = TradingClient(trading_session=cached)

# Explicit login + caller-managed http_session (TCP/TLS reuse, proxies, custom headers, tests)
with build_http_session() as http_session:
    trading_session = authenticate(credentials, http_session=http_session)
    client = TradingClient(
        trading_session=trading_session,
        http_session=http_session,
        request_timeout=30.0,
    )
    info = client.products.get_info([331868])
```

- **Cleanup:** Prefer `with build_http_session() as http_session:` so it is explicit that only the local HTTP connection pool is closed (never `logout()`).

  When `TradingClient` owns the session, `client.close()` closes only that local pool and never closes a caller-supplied `http_session`.
- **Headers & Timeouts:** Missing DEGIRO default headers are filled per request (case-insensitively) without mutating `http_session.headers`.

  Every HTTP call defaults to `request_timeout=30.0` seconds.
- **Thread safety:** `TradingClient` and `ManagedTradingClient` are **not thread-safe** (each owns a `requests.Session`).

  Pass the immutable `TradingSession` to one client per thread.

### 4.2. Authentication & Managed Client

Session-lifecycle functions live in `degiro_connector.trading.auth` and are re-exported from `degiro_connector.trading`.

Keeping them outside `TradingClient` ensures `READ_ONLY` stays strictly read-only and prevents `ManagedTradingClient` from re-authenticating on logout.

#### `authenticate()`

Log in with `Credentials` (and an optional `RememberedDevice`) to obtain an immutable `TradingSession`:

```python
authenticate(
    credentials: Credentials,
    *,
    device: RememberedDevice | None = None,
    http_session: requests.Session | None = None,
    request_timeout: float = 30.0,
    fetch_int_account: bool = True,
) -> TradingSession
```

- Routes automatically to `/login`, `/login/totp` (`one_time_password` or `totp_secret_key`), or `/login/in-app` (`in_app_token`).
- `fetch_int_account=True` (default) resolves `int_account` via `CLIENT_DETAILS` when `credentials.int_account is None`.

  No extra request is made if `int_account` is already set; pass `fetch_int_account=False` to skip.

#### Multi-Step 2FA & In-App Approval

Catch `TwoFactorRequiredError` or `InAppApprovalRequiredError` to prompt the user and retry `authenticate()` on the same `http_session`:

```python
from functools import partial

from degiro_connector.core.exceptions import (
    InAppApprovalPendingError,
    InAppApprovalRequiredError,
    TwoFactorRequiredError,
)
from degiro_connector.trading import TradingClient, authenticate, build_http_session

with build_http_session() as http_session:
    login = partial(authenticate, http_session=http_session, request_timeout=30.0)
    try:
        trading_session = login(credentials)
    except TwoFactorRequiredError:
        code = input("6-digit OTP: ").strip()
        trading_session = login(
            credentials.model_copy(update={"one_time_password": code})
        )
    except InAppApprovalRequiredError as err:
        input("Approve the login in the DEGIRO app, then press Enter...")
        try:
            trading_session = login(
                credentials.model_copy(update={"in_app_token": err.in_app_token})
            )
        except InAppApprovalPendingError:
            raise  # Login status 3 while polling /login/in-app

    client = TradingClient(trading_session=trading_session, http_session=http_session)
```

#### `remember_device()`

DEGIRO's `/login/secure/remember-me` identifies the login strictly from cookies on the **`http_session` that just logged in**:

```python
from degiro_connector.trading import (
    TradingClient,
    authenticate,
    build_http_session,
    remember_device,
)

with build_http_session() as http_session:
    trading_session = authenticate(credentials, http_session=http_session)
    device = remember_device(http_session)  # RememberedDevice (~30-day TTL)

# Subsequent logins skip in-app approval until tokens expire:
with build_http_session() as http_session:
    client = TradingClient.from_credentials(
        credentials,
        device=device,
        http_session=http_session,
    )
    ...
```

> [!CAUTION]
> Treat `RememberedDevice` (`user_tokens`, `device_cookies`, `device_id`) as a credential equal in sensitivity to the account password (~30-day TTL).
>
> Fields are masked in `repr`.
>
> If DEGIRO returns no tokens, `DeGiroAuthError` is raised.

#### `logout()`

Invalidate an active `TradingSession` on DEGIRO's servers with the standalone `logout()` helper:

```python
from degiro_connector.trading import logout

logout(trading_session)  # PUT /trading/secure/logout -> bool
```

Accepts optional `http_session` (left open if supplied) and `request_timeout`.

#### `ManagedTradingClient`

Wraps `TradingClient` and transparently re-authenticates and retries **at most once, only on `SessionExpiredError` (HTTP `401`)**.

By default only `READ_OPERATIONS` are retried (`retry_operations=READ_OPERATIONS`).

Non-idempotent financial mutations (`orders.confirm`, `orders.update`, `orders.delete`) are never blindly replayed unless explicitly opted in.

Network, HTTP, validation, and `OperationNotAllowedError` errors are never retried.

`ManagedTradingClient.from_credentials()` requires repeatable credentials (`totp_secret_key` or `RememberedDevice`).

It raises `ValueError` up front if single-use `one_time_password` or `in_app_token` is set.

```python
from degiro_connector.trading import (
    ManagedTradingClient,
    TradingSession,
    build_http_session,
)

# Unattended TOTP bot (retries READ_OPERATIONS once on HTTP 401)
with build_http_session() as http_session:
    client = ManagedTradingClient.from_credentials(
        credentials,
        http_session=http_session,
    )
    snap = client.account.get_update([...])

# Custom session + reauthenticate callback
client = ManagedTradingClient(
    trading_session=TradingSession(session_id="cached-session-id", int_account=123456),
    reauthenticate=lambda: my_custom_login(),
)
```

> [!WARNING]
> **Opting writes into `retry_operations`:** Only add idempotent operations to `retry_operations`.
>
> Replaying `orders.confirm(...)` after an ambiguous failure can place duplicate orders.
>
> **Thread safety:** Do not share a single `ManagedTradingClient` across threads.
>
> Create one client per thread and coordinate shared `TradingSession` refresh with an outer `threading.Lock`.

### 4.3. Safety & Error Handling

Every call returns a typed value (never `None` on failure) or raises a `DeGiroError` subclass from `degiro_connector.core.exceptions`.

#### Exception Hierarchy

All library errors derive from `DeGiroError`, allowing callers to handle authentication, HTTP, validation, transport, and guardrail failures distinctly:

```mermaid
classDiagram
    Exception <|-- DeGiroError
    DeGiroError <|-- DeGiroAuthError
    DeGiroAuthError <|-- SessionExpiredError
    DeGiroAuthError <|-- TwoFactorRequiredError
    DeGiroAuthError <|-- InAppApprovalRequiredError
    DeGiroAuthError <|-- InAppApprovalPendingError
    DeGiroAuthError <|-- CaptchaRequiredError
    DeGiroError <|-- MaintenanceError
    DeGiroError <|-- DeGiroHTTPError
    DeGiroError <|-- DeGiroValidationError
    DeGiroError <|-- DeGiroTransportError
    DeGiroError <|-- OperationNotAllowedError
```

| Exception | When raised | Key attributes |
|:-|:-|:-|
| `DeGiroError` | Base class for all library errors | — |
| `DeGiroAuthError` | Login refused, missing `int_account`,<br>or `remember_device` returned no tokens | `status_code`,<br>`response_text`,<br>`error_details` |
| `SessionExpiredError` | HTTP `401` or Quotecast session reset | `status_code`,<br>`response_text`,<br>`error_details` |
| `TwoFactorRequiredError` | Login status `6` (OTP required) | `error_details` |
| `InAppApprovalRequiredError` | Login status `12` (app approval required) | `in_app_token`,<br>`error_details` |
| `InAppApprovalPendingError` | Login status `3` while polling `/login/in-app` | `error_details` |
| `CaptchaRequiredError` | Login has `captcha_required=True` | `error_details` |
| `MaintenanceError` | HTTP `405` on login (scheduled maintenance) | `error_details` |
| `DeGiroHTTPError` | Other non-2xx HTTP responses | `status_code`,<br>`url`,<br>`response_text` |
| `DeGiroValidationError` | Invalid JSON, bad payload shape,<br>Pydantic `ValidationError`, or non-image logo response | `raw_data`,<br>`cause` |
| `DeGiroTransportError` | Timeout, DNS failure, connection reset<br>(`requests.RequestException`) | `cause` |
| `OperationNotAllowedError` | Call blocked by `allowed_operations`<br>(incl. raw `operation=None`) | `operation`,<br>`url` |

#### Operation Allowlists

DEGIRO has no read-only tokens, and mixes HTTP verbs/URLs across reads and writes (`products.get_info` is `POST`; notes, favorites, and orders share base URLs).

Passing `allowed_operations` wraps transport in `GuardedTransport`.

Disallowed calls (including raw `operation=None` calls) raise `OperationNotAllowedError` **before any HTTP request**.

Authenticated operations are partitioned into disjoint presets in `degiro_connector.trading.operations`.

`Operation`, `READ_ONLY`, and `ALL_OPERATIONS` are re-exported from `degiro_connector.trading`:

| Preset | Operations |
|:-|:-|
| `READ_OPERATIONS` (`READ_ONLY`) | All read operations<br>(incl. `Operation.PRODUCTS_GET_INFO`) |
| `ORDER_CHECK_OPERATIONS` | `Operation.ORDERS_CHECK` |
| `TRADE_OPERATIONS` | `Operation.ORDERS_CONFIRM`,<br>`Operation.ORDERS_UPDATE`,<br>`Operation.ORDERS_DELETE` |
| `WORKSPACE_WRITE_OPERATIONS` | Favorites and notes mutations |
| `ALL_OPERATIONS` | `frozenset(Operation)` |

```python
from degiro_connector.trading import Operation, READ_ONLY, TradingClient
from degiro_connector.trading.operations import ORDER_CHECK_OPERATIONS

read_only = TradingClient(trading_session=session, allowed_operations=READ_ONLY)
sim_client = TradingClient(
    trading_session=session,
    allowed_operations=READ_ONLY | ORDER_CHECK_OPERATIONS,
)
notes_client = TradingClient(
    trading_session=session,
    allowed_operations=READ_ONLY | {Operation.NOTES_CREATE, Operation.NOTES_EDIT},
)
```

> [!WARNING]
> `allowed_operations` is a **client-side safety guardrail** against bugs, misconfigured scripts, or AI agents — **not** a security boundary.
>
> Any code holding `trading_session.session_id` can still call DEGIRO directly.

### 4.4. Services Overview

`TradingClient` exposes domain services:

| Service | Scope |
|:-|:-|
| `client.account`<br>(`AccountService`) | Config, client details, info, overview,<br>account/position reports, upcoming payments, `get_update` snapshots |
| `client.portfolio`<br>(`PortfolioService`) | Historical portfolio value/return<br>and transactions history |
| `client.orders`<br>(`OrdersService`) | Order `check`, `confirm`, `update`, `delete`,<br>and `get_history` |
| `client.products`<br>(`ProductsService`) | Product search (`LookupRequest`, `StocksRequest`, `ETFsRequest`, etc.),<br>`get_info`, `get_config`, `get_underlyings` |
| `client.company`<br>(`CompanyService`) | Company profile, ratios, financial statements, estimates<br>(+ public logo helpers) |
| `client.news`<br>(`NewsService`) | Economic/earnings agenda, latest news,<br>company news, top news preview |
| `client.favorites`<br>(`FavoritesService`) | Watchlist CRUD and add/remove product |
| `client.notes`<br>(`NotesService`) | Product notes CRUD |
| `client.securities_lending`<br>(`SecuritiesLendingService`) | Lending status, report dates, and report snapshots |

See [Trading API Reference](src/degiro_connector/trading/README.md) for every method signature, model, and the raw HTTP escape hatch.

## 5. Quotecast (Python API)

The `degiro_connector.quotecast` package stays separate from `TradingClient`.

Real-time long-polling requires keeping a single sticky `requests.Session` across `get_session_id` → `subscribe` → `fetch_ticker`.

### 5.1. Public API Overview

The `degiro_connector.quotecast` package exposes fetchers, parsers, and URL constants for historical charts and real-time streaming:

| Component | Import | Purpose |
|:-|:-|:-|
| `ChartFetcher` | `degiro_connector.quotecast.tools.chart_fetcher` | Fetch historical chart data<br>(raises typed `DeGiro*Error` on failure) |
| `SeriesFormatter` | `degiro_connector.quotecast.tools.series_formatter` | Convert chart `Series` into `polars.DataFrame` |
| `QuotecastSession` | `degiro_connector.quotecast.tools.ticker_fetcher` | Stateful context manager keeping HTTP affinity,<br>subscriptions, and `reconnect()` |
| `TickerFetcher` | `degiro_connector.quotecast.tools.ticker_fetcher` | Low-level request session ID,<br>subscribe/unsubscribe, and poll helpers |
| `TickerToMetricList` | `degiro_connector.quotecast.tools.ticker_to_metric_list` | Parse raw `Ticker` payloads into `list[Metric]` |
| `TickerToDF` | `degiro_connector.quotecast.tools.ticker_to_df` | Parse raw `Ticker` payloads into `polars.DataFrame` |
| `urls` | `degiro_connector.quotecast.urls` | `CHART`, `QUOTECAST`, and `QUOTECAST_VERSION` constants |

Models:
- [chart.py](src/degiro_connector/quotecast/models/chart.py) — `Chart`, `ChartRequest`, `Interval`, `Series`
- [ticker.py](src/degiro_connector/quotecast/models/ticker.py) — `Ticker`, `TickerRequest`
- [metric.py](src/degiro_connector/quotecast/models/metric.py) — `Metric`, `MetricType`
- [message.py](src/degiro_connector/quotecast/models/message.py) — parsed wire messages

### 5.2. Historical Charts (`ChartFetcher` & `SeriesFormatter`)

`ChartFetcher` defaults to an owned `requests.Session` (use as a context manager).

It also accepts an optional `http_session` for custom pooling, headers, or proxies:

```python
import os

from degiro_connector.quotecast.models.chart import ChartRequest, Interval
from degiro_connector.quotecast.tools.chart_fetcher import ChartFetcher
from degiro_connector.quotecast.tools.series_formatter import SeriesFormatter

user_token = int(os.environ["DEGIRO_USER_TOKEN"])

with ChartFetcher(user_token=user_token) as fetcher:
    chart = fetcher.get_chart(
        ChartRequest(
            culture="en-US",
            period=Interval.P1D,
            requestid="1",
            resolution=Interval.PT60M,
            series=[
                "issueid:360148977",
                "price:issueid:360148977",
                "ohlc:issueid:360148977",
                "volume:issueid:360148977",
            ],
            tz="Europe/Amsterdam",
        )
    )

for series in chart.series:
    df = SeriesFormatter.format_series(series=series)
    print(df)
```

Runnable scripts: [chart.py](examples/quotecast/chart.py) · [chart_format.py](examples/quotecast/chart_format.py)

### 5.3. Real-Time Streaming (`QuotecastSession` & `TickerFetcher`)

Use `QuotecastSession` as a context manager to subscribe to live market metrics, poll for ticker updates, and reconnect cleanly on session resets:

```python
import os

from degiro_connector.core.exceptions import SessionExpiredError
from degiro_connector.quotecast.models.metric import MetricType
from degiro_connector.quotecast.tools.ticker_fetcher import QuotecastSession
from degiro_connector.quotecast.tools.ticker_to_df import TickerToDF

user_token = int(os.environ["DEGIRO_USER_TOKEN"])
parser = TickerToDF()

with QuotecastSession(user_token=user_token) as qc:
    qc.subscribe(
        {
            "AAPL.BATS,E": [
                MetricType.LastDate,
                MetricType.LastTime,
                MetricType.LastPrice,
                MetricType.LastVolume,
            ],
        }
    )
    try:
        ticker = qc.poll()
        df = parser.parse(ticker=ticker)
        if df is not None:
            print(df)
    except SessionExpiredError:
        parser.reset()
        qc.reconnect()
```

Key protocol notes:
- Call `qc.unsubscribe({...})` to remove metrics from the stream.

  With low-level `TickerFetcher`, pass `TickerRequest(request_type="unsubscription", ...)`.
- The server sends heartbeats every ~5 seconds and times out after ~15 seconds.
- When DEGIRO sends a session reset (`{"m":"sr"}`), `SessionExpiredError` is raised.

  Call `parser.reset()` and `qc.reconnect()` to re-establish the stream and replay subscriptions.
- Use `TickerToMetricList` instead of `TickerToDF` for pure Python `list[Metric]` objects without installing `polars`.

Runnable scripts:

- [connection.py](examples/quotecast/connection.py)
- [realtime_one_shot.py](examples/quotecast/realtime_one_shot.py)
- [realtime_poller.py](examples/quotecast/realtime_poller.py)

## 6. Reference

Consult the dedicated reference guides below for full API signatures, CLI options, testing workflows, and upgrade notes:

- [CLI Reference](src/degiro_connector/cli/README.md) — CLI configuration files, environment variables, global flags, and the full command catalog
- [Trading API Reference](src/degiro_connector/trading/README.md) — `TradingClient` services, standalone logo helpers, and models.

  Also covers the raw `client.transport.request(...)` escape hatch.
- [Testing Guide](tests/README.md) — running offline/network test suites, loading `.env` credentials, markers, and coverage
- [MIGRATION.md](MIGRATION.md) — `v3` → `v4` migration guide and breaking changes

## 7. Examples

Browse runnable scripts covering authentication, every Trading service, historical charts, and live Quotecast streaming:

- [examples/trading/](examples/trading/README.md) — runnable `TradingClient` scripts (`quickstart.py`, `auth/`, and 1-to-1 `services/`)
- [examples/quotecast/](examples/quotecast/) — historical chart and real-time ticker streaming scripts

## 8. Contributing

Follow these branch and testing guidelines when reporting issues or opening pull requests:

- **Branches:** Target **`main`** for v4 changes and **`3.x`** for v3 changes.
- **Tests:** Run `pytest -m "not network"` before opening a PR — see [tests/README.md](tests/README.md) for `.env` setup, test subsets, and coverage.
- **Pull requests & feedback:** Code, documentation, bug reports, and ideas are all welcome — feel free to open an issue or PR.

## 9. License

`degiro-connector` is open-source software distributed under the [BSD-3-Clause License](LICENSE).
