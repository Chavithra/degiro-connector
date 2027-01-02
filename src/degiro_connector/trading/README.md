# Trading Package

This is the reference for the `degiro_connector.trading` package.

**Scope**

- **Covers:** logging in, errors, allowlists, and every service, plus a guide for contributors.
- **Does not cover:** charts and live quotes (see [Quotecast](../quotecast/README.md)), or the command line (see [CLI](../cli/README.md)).

## Table of Contents

- [1. Library User Reference](#1-library-user-reference)
  - [1.1. Client Lifecycle & Credentials](#11-client-lifecycle--credentials)
    - [1.1.1. `Credentials` Rules](#111-credentials-rules)
    - [1.1.2. Choosing a Client Pattern](#112-choosing-a-client-pattern)
  - [1.2. Authentication & Managed Client](#12-authentication--managed-client)
    - [1.2.1. `authenticate()`](#121-authenticate)
    - [1.2.2. Multi-Step 2FA & In-App Approval](#122-multi-step-2fa--in-app-approval)
    - [1.2.3. `remember_device()`](#123-remember_device)
    - [1.2.4. `logout()`](#124-logout)
    - [1.2.5. `ManagedTradingClient`](#125-managedtradingclient)
  - [1.3. Safety & Error Handling](#13-safety--error-handling)
    - [1.3.1. Exception Hierarchy](#131-exception-hierarchy)
    - [1.3.2. Operation Allowlists](#132-operation-allowlists)
  - [1.4. Service Method Reference](#14-service-method-reference)
    - [1.4.1. `client.account` (`AccountService`)](#141-clientaccount-accountservice)
    - [1.4.2. `client.portfolio` (`PortfolioService`)](#142-clientportfolio-portfolioservice)
    - [1.4.3. `client.orders` (`OrdersService`)](#143-clientorders-ordersservice)
    - [1.4.4. `client.products` (`ProductsService`)](#144-clientproducts-productsservice)
    - [1.4.5. `client.company` (`CompanyService` & Public Logo Helpers)](#145-clientcompany-companyservice--public-logo-helpers)
    - [1.4.6. `client.news` (`NewsService`)](#146-clientnews-newsservice)
    - [1.4.7. `client.favorites` (`FavoritesService`)](#147-clientfavorites-favoritesservice)
    - [1.4.8. `client.notes` (`NotesService`)](#148-clientnotes-notesservice)
    - [1.4.9. `client.securities_lending` (`SecuritiesLendingService`)](#149-clientsecurities_lending-securitieslendingservice)
  - [1.5. Raw HTTP Escape Hatch (`client.transport.request`)](#15-raw-http-escape-hatch-clienttransportrequest)
- [2. Developer Guide](#2-developer-guide)
  - [2.1. Module Layout](#21-module-layout)
  - [2.2. Transport & Guardrail Layering](#22-transport--guardrail-layering)
  - [2.3. Design Invariants](#23-design-invariants)
  - [2.4. Adding a New Endpoint or Service](#24-adding-a-new-endpoint-or-service)
  - [2.5. Running Tests](#25-running-tests)

## 1. Library User Reference

This part explains how to use the library: logging in, handling errors, and calling each service.

### 1.1. Client Lifecycle & Credentials

This section explains how to build your credentials, and how to create and close a `TradingClient`.

#### 1.1.1. `Credentials` Rules

Build `Credentials` from environment variables or a secret manager (see this [example](../../../README.md#4-trading-python-api)), following these rules:

- `password`, `totp_secret_key`, `one_time_password` and `in_app_token` are `SecretStr` fields.

  Plain `str` inputs are wrapped automatically, including in `model_copy(update=...)`.

  Read one back with `.get_secret_value()`.
- Set at most **one** of `totp_secret_key`, `one_time_password`, or `in_app_token` (`ValueError` is raised if multiple are set).
- `int_account` is optional; when omitted, `authenticate()` resolves it via `CLIENT_DETAILS` (`fetch_int_account=True` by default).

#### 1.1.2. Choosing a Client Pattern

This table helps you choose a pattern, based on how your script logs in and how long it runs:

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

These points apply to every pattern:

- **Cleanup:** Prefer `with build_http_session() as http_session:`.

  It makes explicit that only the local HTTP connection pool is closed (never `logout()`).

  When `TradingClient` owns the session, `client.close()` closes only that local pool and never closes a caller-supplied `http_session`.
- **Headers & Timeouts:** Missing DEGIRO default headers are filled per request (case-insensitively) without mutating `http_session.headers`.

  Every HTTP call defaults to `request_timeout=30.0` seconds.
- **Thread safety:** `TradingClient` and `ManagedTradingClient` are **not thread-safe** (each owns a `requests.Session`).

  Pass the immutable `TradingSession` (`client.trading_session`) to one client per thread.

### 1.2. Authentication & Managed Client

This section covers logging in, 2FA, remembered devices, logging out, and automatic re-login.

The functions live in `degiro_connector.trading.auth`, and are re-exported from `degiro_connector.trading`.

Keeping them outside `TradingClient` has two benefits:

- `READ_ONLY` stays strictly read-only.
- `ManagedTradingClient` never re-authenticates on logout.

#### 1.2.1. `authenticate()`

`authenticate()` logs in with `Credentials` (and an optional `RememberedDevice`), and returns an immutable `TradingSession`:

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

#### 1.2.2. Multi-Step 2FA & In-App Approval

Some logins need a second step: a one-time code, or an approval in the DEGIRO app.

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

#### 1.2.3. `remember_device()`

`remember_device()` registers a trusted device, so that later logins skip in-app approval.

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
> Treat `RememberedDevice` (`user_tokens`, `device_cookies`, `device_id`) as a credential (~30-day TTL).
>
> It is equal in sensitivity to the account password.
>
> Fields are masked in `repr`.
>
> If DEGIRO returns no tokens, `DeGiroAuthError` is raised.

#### 1.2.4. `logout()`

`logout()` invalidates an active `TradingSession` on DEGIRO's servers:

```python
from degiro_connector.trading import logout

logout(trading_session)  # PUT /trading/secure/logout -> True, or raises DeGiroError
logout(client.trading_session)  # the current one, after any ManagedTradingClient refresh
```

Accepts optional `http_session` (left open if supplied) and `request_timeout`.

#### 1.2.5. `ManagedTradingClient`

`ManagedTradingClient` wraps `TradingClient`, and logs in again when the session expires:

- **When it retries:** **at most once, only on `SessionExpiredError` (HTTP `401`)**.

  Network, HTTP, validation, and `OperationNotAllowedError` errors are never retried.
- **What it retries:** only `READ_OPERATIONS` by default (`retry_operations=READ_OPERATIONS`).

  Non-idempotent financial mutations (`orders.confirm`, `orders.update`, `orders.delete`) are never blindly replayed unless explicitly opted in.
- **Credentials:** `from_credentials()` requires repeatable ones (`totp_secret_key` or `RememberedDevice`).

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

### 1.3. Safety & Error Handling

This section explains which errors to expect, and how to block operations you do not want.

Every call returns a typed value (never `None` on failure) or raises a `DeGiroError` subclass from `degiro_connector.core.exceptions`.

#### 1.3.1. Exception Hierarchy

All library errors derive from `DeGiroError`, so you can catch them together or one by one.

These also derive from `DeGiroAuthError`:

- `SessionExpiredError`, `CaptchaRequiredError`.
- `TwoFactorRequiredError`, `InAppApprovalRequiredError`, `InAppApprovalPendingError`.

Each exception has its own cause and attributes:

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

#### 1.3.2. Operation Allowlists

An operation allowlist limits which DEGIRO calls a client can make:

- **Why it exists:** DEGIRO has no read-only tokens, and mixes HTTP verbs/URLs across reads and writes.

  For example, `products.get_info` is `POST`, while notes, favorites, and orders share base URLs.
- **How it works:** passing `allowed_operations` wraps transport in `GuardedTransport`.

  Disallowed calls (including raw `operation=None` calls) raise `OperationNotAllowedError` **before any HTTP request**.
- **Where it lives:** the presets are in `degiro_connector.trading.operations`.

  `Operation`, `READ_ONLY`, and `ALL_OPERATIONS` are re-exported from `degiro_connector.trading`.

The presets split authenticated operations into disjoint groups:

| Preset | Operations |
|:-|:-|
| `READ_OPERATIONS` (`READ_ONLY`) | All read operations<br>(incl. `Operation.PRODUCTS_GET_INFO`) |
| `ORDER_CHECK_OPERATIONS` | `Operation.ORDERS_CHECK` |
| `TRADE_OPERATIONS` | `Operation.ORDERS_CONFIRM`,<br>`Operation.ORDERS_UPDATE`,<br>`Operation.ORDERS_DELETE` |
| `WORKSPACE_WRITE_OPERATIONS` | Favorites and notes mutations |
| `ALL_OPERATIONS` | `frozenset(Operation)`<br>(the four groups above together) |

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

### 1.4. Service Method Reference

This section lists every method of each service.

The `Operation` column shows what an allowlist must include to permit the method.

#### 1.4.1. `client.account` (`AccountService`)

`client.account` reads account details, cash overviews, reports, and live portfolio state:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_config` | `() -> dict[str, Any]` | `Operation.ACCOUNT_GET_CONFIG` |
| `get_client_details` | `() -> dict[str, Any]` | `Operation.ACCOUNT_GET_CLIENT_DETAILS` |
| `get_info` | `() -> dict[str, Any]` | `Operation.ACCOUNT_GET_INFO` |
| `get_overview` | `(request: OverviewRequest) -> AccountOverview` | `Operation.ACCOUNT_GET_OVERVIEW` |
| `get_account_report` | `(request: ReportRequest) -> Report` | `Operation.ACCOUNT_GET_ACCOUNT_REPORT` |
| `get_position_report` | `(request: ReportRequest) -> Report` | `Operation.ACCOUNT_GET_POSITION_REPORT` |
| `get_upcoming_payments` | `() -> UpcomingPayments` | `Operation.ACCOUNT_GET_UPCOMING_PAYMENTS` |
| `get_update` | `(request_list: list[UpdateRequest]) -> AccountSnapshot` | `Operation.ACCOUNT_GET_UPDATE` |

Models live in `degiro_connector.trading.models.account`:

- Requests & reports: `OverviewRequest`, `AccountOverview`, `ReportRequest`, `Report`, `Format` (`CSV`, `HTML`, `PDF`, `XLS`).
- Payments & snapshots: `UpcomingPayment`, `UpcomingPayments`, `UpdateOption`, `UpdateRequest`, `AccountSnapshot`.

`AccountSnapshot` flattens DEGIRO's nested `[{"name": ..., "value": ...}]` cell arrays.

It preserves `last_updated: int` cursors and outer `id` / `is_added` / `is_removed` metadata:
- `portfolio: PortfolioSection | None` (`items: list[PositionRow]`, `extra="allow"`)
- `orders` / `historical_orders: OrdersSection | None` (`items: list[OrderRow]`)
- `cash_funds: CashFundsSection | None` (`items: list[CashFundRow]`)
- `total_portfolio: TotalPortfolioSection | None` (`values: dict[str, Any]`)
- `transactions` / `alerts: GenericRowsSection | None` (`items: list[dict[str, Any]]`)

```python
from degiro_connector.trading.models.account import UpdateOption, UpdateRequest

snap = client.account.get_update([UpdateRequest(option=UpdateOption.PORTFOLIO)])
if snap.portfolio is not None:
    delta = client.account.get_update(
        [
            UpdateRequest(
                option=UpdateOption.PORTFOLIO,
                last_updated=snap.portfolio.last_updated,
            )
        ]
    )
```

#### 1.4.2. `client.portfolio` (`PortfolioService`)

`client.portfolio` reads historical portfolio value, returns, and transactions:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_value` | `(request: PortfolioValueRequest) -> list[PortfolioValue]` | `Operation.PORTFOLIO_GET_VALUE` |
| `get_return` | `(request: PortfolioReturnRequest) -> list[PortfolioReturn]` | `Operation.PORTFOLIO_GET_RETURN` |
| `get_transactions_history` | `(request: HistoryRequest) -> TransactionsHistory` | `Operation.PORTFOLIO_GET_TRANSACTIONS_HISTORY` |

Portfolio models live in `degiro_connector.trading.models.portfolio` (`Period`: `ONE_MONTH`, `THREE_MONTHS`, `YTD`, `ONE_YEAR`).

Transaction models live in `degiro_connector.trading.models.transaction`.

#### 1.4.3. `client.orders` (`OrdersService`)

`client.orders` checks, places, changes, and cancels orders, and reads their history:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `check` | `(order: OrderRequest) -> CheckingResponse` | `Operation.ORDERS_CHECK` |
| `confirm` | `(order: CheckedOrder) -> ConfirmationResponse` | `Operation.ORDERS_CONFIRM` |
| `update` | `(order_id: str, order: OrderRequest) -> bool` | `Operation.ORDERS_UPDATE` |
| `delete` | `(order_id: str) -> bool` | `Operation.ORDERS_DELETE` |
| `get_history` | `(request: HistoryRequest) -> History` | `Operation.ORDERS_GET_HISTORY` |

`OrderRequest` variants (`degiro_connector.trading.models.order`; enums `Action`, `OrderType`, `TimeType`):

| Model | `order_type` | Required fields |
|:-|:-|:-|
| `LimitOrder` | `OrderType.LIMIT` (`0`) | `buy_sell`, `product_id`, `size`,<br>`time_type`, `price` |
| `StopLimitOrder` | `OrderType.STOP_LIMIT` (`1`) | `buy_sell`, `product_id`, `size`,<br>`time_type`, `price`, `stop_price` |
| `MarketOrder` | `OrderType.MARKET` (`2`) | `buy_sell`, `product_id`, `size`,<br>`time_type` |
| `StopLossOrder` | `OrderType.STOP_LOSS` (`3`) | `buy_sell`, `product_id`, `size`,<br>`time_type`, `stop_price` |

```python
from degiro_connector.trading.models.order import Action, LimitOrder, TimeType

order = LimitOrder(
    buy_sell=Action.BUY,
    price=150.0,
    product_id=331868,
    size=1,
    time_type=TimeType.GOOD_TILL_DAY,
)
check = client.orders.check(order)
# WARNING: Uncommenting confirm/update/delete below executes REAL financial orders.
# Use allowed_operations=READ_ONLY | ORDER_CHECK_OPERATIONS for dry-run checks.
# confirmed = client.orders.confirm(check.checked_order)
# client.orders.update(confirmed.order_id, order.model_copy(update={"price": 149.0}))
# client.orders.delete(confirmed.order_id)
```

#### 1.4.4. `client.products` (`ProductsService`)

`client.products` searches products by type, or looks them up by ID:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `search` | `(request: ProductRequest) -> ProductBatch` | `Operation.PRODUCTS_SEARCH` |
| `get_info` | `(product_ids: list[int]) -> ProductInfo` | `Operation.PRODUCTS_GET_INFO` |
| `get_config` | `() -> dict[str, Any]` | `Operation.PRODUCTS_GET_CONFIG` |
| `get_underlyings` | `(request: UnderlyingsRequest) -> list[Underlying]` | `Operation.PRODUCTS_GET_UNDERLYINGS` |

`ProductRequest` variants live in `degiro_connector.trading.models.product_search`:

- `LookupRequest`, `BondsRequest`, `ETFsRequest`, `FundsRequest`, `FuturesRequest`, `LeveragedsRequest`, `OptionsRequest`, `StocksRequest`, `WarrantsRequest`.
- Derivative underlyings: `UnderlyingsRequest` and `Underlying`.

`ProductInfo` lives in `degiro_connector.trading.models.product`.

#### 1.4.5. `client.company` (`CompanyService` & Public Logo Helpers)

`client.company` reads company fundamentals by ISIN; separate helpers download logos without logging in:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_profile` | `(product_isin: str) -> CompanyProfile` | `Operation.COMPANY_GET_PROFILE` |
| `get_ratios` | `(product_isin: str) -> CompanyRatios` | `Operation.COMPANY_GET_RATIOS` |
| `get_financial_statements` | `(product_isin: str) -> FinancialStatements` | `Operation.COMPANY_GET_FINANCIAL_STATEMENTS` |
| `get_estimates_summaries` | `(product_isin: str) -> EstimatesSummaries` | `Operation.COMPANY_GET_ESTIMATES_SUMMARIES` |

Models: `degiro_connector.trading.models.company`, `degiro_connector.trading.models.company_logo`, and `degiro_connector.trading.models.product`.

**Standalone public company logo helpers** are exported from `degiro_connector.trading`.

They require no `TradingSession` and are not tracked as `Operation`s:

| Function | Signature | Notes |
|:-|:-|:-|
| `get_company_logo_url` | `(product_isin: str) -> str` | Pure URL builder;<br>no network I/O |
| `get_company_logo` | `(product_isin: str, *, http_session=None, request_timeout=30.0) -> CompanyLogo` | Fresh cookie-less session by default.<br>Returns `CompanyLogo(content, content_type, extension)`.<br>Raises `DeGiroTransportError`, `DeGiroHTTPError`, or `DeGiroValidationError`. |

```python
from pathlib import Path
from degiro_connector.trading import get_company_logo, get_company_logo_url

url = get_company_logo_url("US0378331005")
logo = get_company_logo("US0378331005")
Path(f"apple-logo{logo.extension}").write_bytes(logo.content)
```

#### 1.4.6. `client.news` (`NewsService`)

`client.news` reads the latest news, company news, and the economic calendar:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_agenda` | `(request: AgendaRequest) -> Agenda` | `Operation.NEWS_GET_AGENDA` |
| `get_latest` | `(request: LatestRequest) -> LatestNews` | `Operation.NEWS_GET_LATEST` |
| `get_by_company` | `(request: NewsRequest) -> NewsBatch` | `Operation.NEWS_GET_BY_COMPANY` |
| `get_top_preview` | `(request: PreviewRequest \| None = None, *,`<br>`  product_list: list[int] \| None = None) -> TopNewsPreview` | `Operation.NEWS_GET_TOP_PREVIEW` |

Models: `degiro_connector.trading.models.agenda` and `degiro_connector.trading.models.news`.

#### 1.4.7. `client.favorites` (`FavoritesService`)

`client.favorites` manages your watchlists and the products in them:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get` | `() -> FavoriteBatch` | `Operation.FAVORITES_GET` |
| `create` | `(name: str) -> int` | `Operation.FAVORITES_CREATE` |
| `rename` | `(list_id: int, name: str) -> bool` | `Operation.FAVORITES_RENAME` |
| `move` | `(list_id: int, position: int) -> bool` | `Operation.FAVORITES_MOVE` |
| `delete` | `(list_id: int) -> bool` | `Operation.FAVORITES_DELETE` |
| `add_product` | `(list_id: int, product_id: int) -> bool` | `Operation.FAVORITES_ADD_PRODUCT` |
| `remove_product` | `(list_id: int, product_id: int) -> bool` | `Operation.FAVORITES_REMOVE_PRODUCT` |

Model: `degiro_connector.trading.models.favorite`.

#### 1.4.8. `client.notes` (`NotesService`)

`client.notes` manages your personal notes on a product:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get` | `(product_id: int \| str) -> NoteBatch` | `Operation.NOTES_GET` |
| `create` | `(note: NoteAddRequest) -> NoteItem` | `Operation.NOTES_CREATE` |
| `edit` | `(note: NoteEditRequest) -> NoteItem` | `Operation.NOTES_EDIT` |
| `delete` | `(note_id: int) -> bool` | `Operation.NOTES_DELETE` |

Model: `degiro_connector.trading.models.note`.

#### 1.4.9. `client.securities_lending` (`SecuritiesLendingService`)

`client.securities_lending` reads your securities lending status and reports:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_status` | `() -> SecuritiesLending` | `Operation.SECURITIES_LENDING_GET_STATUS` |
| `get_report_date` | `() -> SecuritiesLendingReportDate` | `Operation.SECURITIES_LENDING_GET_REPORT_DATE` |
| `get_report_snapshot` | `(date: date \| str \| None = None) -> SecuritiesLendingReportSnapshot` | `Operation.SECURITIES_LENDING_GET_REPORT_SNAPSHOT` |

When `date` is omitted, `get_report_snapshot()` fetches the latest date via `get_report_date()`.

String dates must be valid `YYYY-MM-DD` values; models live in `degiro_connector.trading.models.securities_lending`.

### 1.5. Raw HTTP Escape Hatch (`client.transport.request`)

`client.transport.request` calls undocumented or custom DEGIRO endpoints, using the client's session:

```python
from degiro_connector.trading import urls
from degiro_connector.trading.transport import AuthMode

res = client.transport.request(
    "POST",
    urls.ORDER_CHECK,
    auth=AuthMode.JSESSIONID_PATH,
    json_body=order.to_payload(),
)
payload = res.json()
```

The `auth` argument sets how the session is sent:

| `AuthMode` | Wire injection | Requires `int_account` |
|:-|:-|:-|
| `AuthMode.QUERY` | `intAccount` + `sessionId` query params | Yes |
| `AuthMode.SESSION_QUERY` | `sessionId` query param | Only if `{int_account}` in URL |
| `AuthMode.COOKIE` | `cookie: JSESSIONID=<sid>` header | Only if `{int_account}` in URL |
| `AuthMode.QUERY_AND_COOKIE` | `intAccount` + `sessionId` params + `JSESSIONID` cookie | Yes |
| `AuthMode.JSESSIONID_PATH` | `;jsessionid=<sid>` path suffix + `intAccount`/`sessionId` params | Yes |

URL templates containing `{int_account}` are filled in automatically:

- These are `urls.ACCOUNT_INFO`, `urls.UPDATE`, and `urls.UPCOMING_PAYMENTS`.
- A missing `int_account` fails fast with `DeGiroAuthError`.

The call returns a `TransportResponse`, which provides:

- **Response:** `content: bytes`, `headers: Mapping[str, str]` (lowercased), and `status_code: int`.
- **Metadata:** `response_datetime: datetime` (UTC), `request_duration: timedelta`, and `encoding: str`.
- **Helpers:** `.text -> str` and `.json() -> Any`.

  `.json()` returns `None` on an empty body, and wraps `JSONDecodeError` in `DeGiroValidationError`.

## 2. Developer Guide

This part explains how the package is built, and how to extend it, for contributors.

### 2.1. Module Layout

This table lists each module and what it is responsible for:

| Module / Directory | Responsibility |
|:-|:-|
| [`__init__.py`](__init__.py) | Public package surface (`__all__`)<br>re-exported from `degiro_connector.trading` |
| [`urls.py`](urls.py) | DEGIRO endpoint URL templates<br>(including `{int_account}` placeholders) |
| [`operations.py`](operations.py) | `Operation` enum and disjoint permission presets:<br>`READ_OPERATIONS`, `ORDER_CHECK_OPERATIONS`,<br>`TRADE_OPERATIONS`, `WORKSPACE_WRITE_OPERATIONS`, `ALL_OPERATIONS` |
| [`transport.py`](transport.py) | `Transport` protocol, `TradingTransport`, `GuardedTransport`, `AuthMode`,<br>and `TransportResponse` parsers (`parse_model`, `parse_adapter`, `parse_dict`) |
| [`auth.py`](auth.py) | Session lifecycle functions (`authenticate`, `remember_device`, `logout`)<br>kept outside `TradingClient` and `Operation` |
| [`client.py`](client.py) | `TradingClient` facade composing transport/guardrails<br>and attaching domain services |
| [`managed_client.py`](managed_client.py) | `RetryingTransport` and `ManagedTradingClient`<br>(single re-auth retry on HTTP `401`) |
| [`services/`](services/) | Thin domain service classes delegating HTTP calls to `Transport`<br>and validating responses into models |
| [`models/`](models/) | Pydantic request/response models<br>(`Credentials`, `TradingSession`, `RememberedDevice`, and per-domain schemas) |

### 2.2. Transport & Guardrail Layering

Requests flow through composable `Transport` wrappers before reaching `requests.Session`:

```text
Service method (passes Operation + AuthMode)
  └─> GuardedTransport   (optional, outermost when allowed_operations is set)
        └─> RetryingTransport  (ManagedTradingClient only; 1 retry on 401 for retry_operations)
              └─> TradingTransport   (substitutes {int_account}, injects auth, maps HTTP errors)
                    └─> requests.Session
```

Each layer has a specific role:

- `GuardedTransport` sits on the outside, so disallowed calls (and raw `operation=None` calls) raise `OperationNotAllowedError`.

  This happens before any retry or network I/O occurs.
- `RetryingTransport` defaults to `retry_operations=READ_OPERATIONS` and coordinates refreshes with a `threading.Lock`.

  This prevents blind replay of financial mutations (`orders.confirm`, `orders.update`, `orders.delete`) unless explicitly opted in.
- `TradingTransport` clears `JSESSIONID` cookies for DEGIRO domains on initialization and session refresh.

  Explicit `AuthMode` injection is therefore always authoritative.

  It fills missing default headers without mutating caller-owned sessions, and redacts `session_id` from `DeGiroTransportError` messages.

### 2.3. Design Invariants

These rules must stay true when you change the package:

- **Disjoint `Operation` partitions:** Every `Operation` member must belong to exactly one preset.

  The four disjoint presets are `READ_OPERATIONS`, `ORDER_CHECK_OPERATIONS`, `TRADE_OPERATIONS`, and `WORKSPACE_WRITE_OPERATIONS`.

  This partition invariant is enforced by unit tests in `tests/degiro_connector/trading/test_operations_and_guard.py`.
- **`READ_ONLY` stays strictly read-only:** Session-lifecycle functions live in [`auth.py`](auth.py) rather than on `TradingClient`.

  As a result, `READ_ONLY` never permits `logout()` and `ManagedTradingClient` never re-authenticates on logout.
- **Session & resource ownership:** `TradingClient.close()` closes only an HTTP pool created by the client itself.

  It never closes a caller-supplied `http_session` and never calls `logout()`.
- **Fail-fast typing:** Services never return `None` on failure.

  All HTTP, transport, auth, and Pydantic validation failures surface as typed `DeGiroError` subclasses.

  Responses are parsed via `TransportResponse.parse_model` / `parse_adapter` / `parse_dict`.
- **Unattended login guard:** `ManagedTradingClient.from_credentials()` rejects single-use credentials up front with `ValueError`.

  These are `one_time_password` and `in_app_token`.

### 2.4. Adding a New Endpoint or Service

These steps add a new DEGIRO endpoint or domain service to `TradingClient` and the CLI:

1. **URL:** Add the endpoint constant or `{int_account}` template in [`urls.py`](urls.py).
2. **Operation:** Add an `Operation` enum member in [`operations.py`](operations.py).

   Place it in exactly one preset (`READ_OPERATIONS`, `ORDER_CHECK_OPERATIONS`, `TRADE_OPERATIONS`, or `WORKSPACE_WRITE_OPERATIONS`).
3. **Models:** Define typed Pydantic request/response models under [`models/`](models/).
4. **Service method:** Implement the method in the matching class under [`services/`](services/) (or add a new service class and wire it in [`client.py`](client.py)).

   Pass both `operation=Operation.<NAME>` and the required `auth=AuthMode.<MODE>` to `self._transport.request(...)`.

   Parse the response via `res.parse_model(...)`, `res.parse_adapter(...)`, or `res.parse_dict()`.
5. **CLI & exports:** Re-export new top-level public types in [`__init__.py`](__init__.py) if appropriate.

   The CLI reflects `TradingClient` services automatically (verified by `tests/degiro_connector/cli/test_cli_discovery.py`).
6. **Tests & docs:** Add offline unit tests under `tests/degiro_connector/trading/` and update the [1.4. Service Method Reference](#14-service-method-reference) tables above.

### 2.5. Running Tests

This command runs the offline tests of the package, which should pass before you open a pull request:

```bash
pytest tests/degiro_connector/trading -m "not network"
```

See the [Testing Guide](../../../tests/README.md) for live network tests, credentials, coverage, and static checks.
