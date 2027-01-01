# Trading Package

Library user reference and internal developer guide for `degiro_connector.trading`.

## Table of Contents

- [1. Library User Reference](#1-library-user-reference)
  - [1.1. Service Method Reference](#11-service-method-reference)
    - [`client.account` (`AccountService`)](#clientaccount-accountservice)
    - [`client.portfolio` (`PortfolioService`)](#clientportfolio-portfolioservice)
    - [`client.orders` (`OrdersService`)](#clientorders-ordersservice)
    - [`client.products` (`ProductsService`)](#clientproducts-productsservice)
    - [`client.company` (`CompanyService` & Public Logo Helpers)](#clientcompany-companyservice--public-logo-helpers)
    - [`client.news` (`NewsService`)](#clientnews-newsservice)
    - [`client.favorites` (`FavoritesService`)](#clientfavorites-favoritesservice)
    - [`client.notes` (`NotesService`)](#clientnotes-notesservice)
    - [`client.securities_lending` (`SecuritiesLendingService`)](#clientsecurities_lending-securitieslendingservice)
  - [1.2. Raw HTTP Escape Hatch (`client.transport.request`)](#12-raw-http-escape-hatch-clienttransportrequest)
- [2. Developer Guide](#2-developer-guide)
  - [2.1. Module Layout](#21-module-layout)
  - [2.2. Transport & Guardrail Layering](#22-transport--guardrail-layering)
  - [2.3. Design Invariants](#23-design-invariants)
  - [2.4. Adding a New Endpoint or Service](#24-adding-a-new-endpoint-or-service)
  - [2.5. Running Tests](#25-running-tests)

## 1. Library User Reference

This section documents every `TradingClient` domain service, its request/response models, and the raw HTTP transport escape hatch.

### 1.1. Service Method Reference

Each service attribute on `TradingClient` groups related DEGIRO endpoints, typed Pydantic models, and `Operation` guard identifiers.

#### `client.account` (`AccountService`)

Access account configuration, client details, cash overviews, reports, upcoming payments, and incremental state snapshots:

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

#### `client.portfolio` (`PortfolioService`)

Fetch historical portfolio value and return series alongside executed transaction records:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_value` | `(request: PortfolioValueRequest) -> list[PortfolioValue]` | `Operation.PORTFOLIO_GET_VALUE` |
| `get_return` | `(request: PortfolioReturnRequest) -> list[PortfolioReturn]` | `Operation.PORTFOLIO_GET_RETURN` |
| `get_transactions_history` | `(request: HistoryRequest) -> TransactionsHistory` | `Operation.PORTFOLIO_GET_TRANSACTIONS_HISTORY` |

Portfolio models live in `degiro_connector.trading.models.portfolio` (`Period`: `ONE_MONTH`, `THREE_MONTHS`, `YTD`, `ONE_YEAR`).

Transaction models live in `degiro_connector.trading.models.transaction`.

#### `client.orders` (`OrdersService`)

Validate, confirm, modify, and cancel orders, or query historical order activity:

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
confirmed = client.orders.confirm(check.checked_order)
client.orders.update(confirmed.order_id, order.model_copy(update={"price": 149.0}))
client.orders.delete(confirmed.order_id)
```

#### `client.products` (`ProductsService`)

Search instruments by asset class, fetch product metadata and configuration, and look up derivative underlyings:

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

#### `client.company` (`CompanyService` & Public Logo Helpers)

Retrieve authenticated company profiles, financial ratios, statements, and analyst estimates, or download public company logos:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_profile` | `(product_isin: str) -> CompanyProfile` | `Operation.COMPANY_GET_PROFILE` |
| `get_ratios` | `(product_isin: str) -> CompanyRatios` | `Operation.COMPANY_GET_RATIOS` |
| `get_financial_statements` | `(product_isin: str) -> FinancialStatements` | `Operation.COMPANY_GET_FINANCIAL_STATEMENTS` |
| `get_estimates_summaries` | `(product_isin: str) -> EstimatesSummaries` | `Operation.COMPANY_GET_ESTIMATES_SUMMARIES` |

Models: `degiro_connector.trading.models.company` and `degiro_connector.trading.models.product`.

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

#### `client.news` (`NewsService`)

Query financial agendas, latest market news, company-specific articles, and top news previews:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_agenda` | `(request: AgendaRequest) -> Agenda` | `Operation.NEWS_GET_AGENDA` |
| `get_latest` | `(request: LatestRequest) -> LatestNews` | `Operation.NEWS_GET_LATEST` |
| `get_by_company` | `(request: NewsRequest) -> NewsBatch` | `Operation.NEWS_GET_BY_COMPANY` |
| `get_top_preview` | `(request: PreviewRequest \| None = None, *, product_list: list[int] \| None = None) -> TopNewsPreview` | `Operation.NEWS_GET_TOP_PREVIEW` |

Models: `degiro_connector.trading.models.agenda` and `degiro_connector.trading.models.news`.

#### `client.favorites` (`FavoritesService`)

Manage personal watchlists and add or remove products from them:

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

#### `client.notes` (`NotesService`)

Read, create, edit, and delete personal notes linked to individual products:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get` | `(product_id: int \| str) -> NoteBatch` | `Operation.NOTES_GET` |
| `create` | `(note: NoteAddRequest) -> NoteItem` | `Operation.NOTES_CREATE` |
| `edit` | `(note: NoteEditRequest) -> NoteItem` | `Operation.NOTES_EDIT` |
| `delete` | `(note_id: int) -> bool` | `Operation.NOTES_DELETE` |

Model: `degiro_connector.trading.models.note`.

#### `client.securities_lending` (`SecuritiesLendingService`)

Inspect securities lending status, available report dates, and dated report snapshots:

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_status` | `() -> SecuritiesLending` | `Operation.SECURITIES_LENDING_GET_STATUS` |
| `get_report_date` | `() -> SecuritiesLendingReportDate` | `Operation.SECURITIES_LENDING_GET_REPORT_DATE` |
| `get_report_snapshot` | `(date: date \| str \| None = None) -> SecuritiesLendingReportSnapshot` | `Operation.SECURITIES_LENDING_GET_REPORT_SNAPSHOT` |

When `date` is omitted, `get_report_snapshot()` fetches the latest date via `get_report_date()`.

String dates must be valid `YYYY-MM-DD` values; models live in `degiro_connector.trading.models.securities_lending`.

### 1.2. Raw HTTP Escape Hatch (`client.transport.request`)

Call undocumented or custom DEGIRO endpoints directly through the client's authenticated transport layer:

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

| `AuthMode` | Wire injection | Requires `int_account` |
|:-|:-|:-|
| `AuthMode.QUERY` | `intAccount` + `sessionId` query params | Yes |
| `AuthMode.SESSION_QUERY` | `sessionId` query param | Only if `{int_account}` in URL |
| `AuthMode.COOKIE` | `cookie: JSESSIONID=<sid>` header | Only if `{int_account}` in URL |
| `AuthMode.QUERY_AND_COOKIE` | `intAccount` + `sessionId` params + `JSESSIONID` cookie | Yes |
| `AuthMode.JSESSIONID_PATH` | `;jsessionid=<sid>` path suffix + `intAccount`/`sessionId` params | Yes |

Templates containing `{int_account}` (`urls.ACCOUNT_INFO`, `urls.UPDATE`, `urls.UPCOMING_PAYMENTS`) are substituted automatically.

A missing `int_account` fails fast with `DeGiroAuthError`.

`TransportResponse` fields: `content: bytes`, `headers: Mapping[str, str]` (lowercased), and `status_code: int`.

Metadata fields: `response_datetime: datetime` (UTC), `request_duration: timedelta`, and `encoding: str`.

Helper methods: `.text -> str` and `.json() -> Any` (returns `None` on empty body; wraps `JSONDecodeError` in `DeGiroValidationError`).

## 2. Developer Guide

This guide explains the internal architecture and design invariants for contributors working on `degiro_connector.trading`.

It also covers the workflow for adding endpoints and running the test suite.

### 2.1. Module Layout

The `degiro_connector.trading` package separates public exports, transport guardrails, authentication, services, and models into focused modules:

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

- Placing `GuardedTransport` on the outside ensures disallowed calls (and raw `operation=None` calls) raise `OperationNotAllowedError` before any retry or network I/O occurs.
- `RetryingTransport` defaults to `retry_operations=READ_OPERATIONS` and coordinates refreshes with a `threading.Lock`.

  This prevents blind replay of financial mutations (`orders.confirm`, `orders.update`, `orders.delete`) unless explicitly opted in.
- `TradingTransport` clears `JSESSIONID` cookies for DEGIRO domains on initialization and session refresh so explicit `AuthMode` injection is always authoritative.

  It fills missing default headers without mutating caller-owned sessions, and redacts `session_id` from `DeGiroTransportError` messages.

### 2.3. Design Invariants

Contributors must preserve the following architectural invariants when changing or extending the package:

- **Disjoint `Operation` partitions:** Every `Operation` member must belong to exactly one preset.

  The four disjoint presets are `READ_OPERATIONS`, `ORDER_CHECK_OPERATIONS`, `TRADE_OPERATIONS`, and `WORKSPACE_WRITE_OPERATIONS`.

  This partition invariant is enforced by unit tests in `tests/degiro_connector/trading/test_operations_and_guard.py`.
- **`READ_ONLY` stays strictly read-only:** Session-lifecycle functions live in [`auth.py`](auth.py) rather than on `TradingClient`.

  As a result, `READ_ONLY` never permits `logout()` and `ManagedTradingClient` never re-authenticates on logout.
- **Session & resource ownership:** `TradingClient.close()` closes only an HTTP pool created by the client itself.

  It never closes a caller-supplied `http_session` and never calls `logout()`.
- **Fail-fast typing:** Services never return `None` on failure.

  All HTTP, transport, auth, and Pydantic validation failures surface as typed `DeGiroError` subclasses via `TransportResponse.parse_model` / `parse_adapter` / `parse_dict`.
- **Unattended login guard:** `ManagedTradingClient.from_credentials()` rejects single-use `one_time_password` and `in_app_token` credentials up front with `ValueError`.

### 2.4. Adding a New Endpoint or Service

Follow these steps to wire a new DEGIRO endpoint or domain service into `TradingClient` and the CLI:

1. **URL:** Add the endpoint constant or `{int_account}` template in [`urls.py`](urls.py).
2. **Operation:** Add an `Operation` enum member in [`operations.py`](operations.py).

   Place it in exactly one preset (`READ_OPERATIONS`, `ORDER_CHECK_OPERATIONS`, `TRADE_OPERATIONS`, or `WORKSPACE_WRITE_OPERATIONS`).
3. **Models:** Define typed Pydantic request/response models under [`models/`](models/).
4. **Service method:** Implement the method in the matching class under [`services/`](services/) (or add a new service class and wire it in [`client.py`](client.py)).

   Pass both `operation=Operation.<NAME>` and the required `auth=AuthMode.<MODE>` to `self._transport.request(...)`.

   Parse the response via `res.parse_model(...)`, `res.parse_adapter(...)`, or `res.parse_dict()`.
5. **CLI & exports:** Re-export new top-level public types in [`__init__.py`](__init__.py) if appropriate.

   The CLI reflects `TradingClient` services automatically (verified by `tests/degiro_connector/cli/test_cli_discovery.py`).
6. **Tests & docs:** Add offline unit tests under `tests/degiro_connector/trading/` and update the [1.1. Service Method Reference](#11-service-method-reference) table above.

### 2.5. Running Tests

Install development and optional extras from the repository root:

```bash
pip install -e ".[all,dev]"
```

#### Offline Unit Tests & Quality Checks

All tests under `tests/degiro_connector/trading/` run fully offline with mocked HTTP sessions and require no credentials:

```bash
# Trading core unit tests only (auth, transport, guardrails, clients, services)
pytest tests/degiro_connector/trading

# All tests marked `trading` (Trading core + CLI)
pytest -m "trading and not network"

# Single test module or keyword filter
pytest tests/degiro_connector/trading/test_auth.py
pytest tests/degiro_connector/trading -k "test_login"

# Coverage for the trading package
coverage run --source=degiro_connector.trading -m pytest tests/degiro_connector/trading
coverage report -m

# Static checks (matching CI)
flake8 src tests examples --ignore=E203,E704,W503 --count --show-source --statistics --max-line-length=89
mypy src
```

#### Credentials & Live Network Tests

Tests requesting the shared `credentials` fixture (`tests/degiro_connector/conftest.py`) load credentials from environment variables or `pytest` CLI options.

They skip automatically if `DEGIRO_USERNAME` or `DEGIRO_PASSWORD` is unset.

Copy `.env.example` to `.env` (gitignored) at the repository root and load it before running network tests:

```bash
cp .env.example .env
set -a && source .env && set +a
pytest -m "trading and network"

# Or with uv (no manual export needed):
uv run --env-file .env pytest -m "trading and network"
```

Supported trading credential variables and CLI overrides (CLI flags take precedence over environment variables):

| Environment Variable | Pytest CLI Option | Notes |
|:-|:-|:-|
| `DEGIRO_SESSION_ID` | `--session-id` | Optional; reuses an active session in `trading_session` / `trading_client`<br>without calling `/login` |
| `DEGIRO_USERNAME` | `--username` | Required for `credentials` fixture |
| `DEGIRO_PASSWORD` | `--password` | Required for `credentials` fixture |
| `DEGIRO_INT_ACCOUNT` | `--int-account` | Optional; auto-fetched on login when omitted |
| `DEGIRO_TOTP_SECRET` | `--totp-secret-key` | Optional; mutually exclusive with one-time password |
| `DEGIRO_ONE_TIME_PASSWORD` | `--one-time-password` | Optional; single-use OTP code |
| `DEGIRO_NETWORK_MIN_DELAY_SECONDS` | `--network-min-delay-seconds` | Minimum random delay in seconds between `@pytest.mark.network` tests<br>(default `2.0`) |
| `DEGIRO_NETWORK_MAX_DELAY_SECONDS` | `--network-max-delay-seconds` | Maximum random delay in seconds between `@pytest.mark.network` tests<br>(default `4.0`) |

> [!CAUTION]
> Prefer `.env` over `--password` or `--totp-secret-key` CLI flags so secrets never appear in shell history or process listings.

Live `@pytest.mark.network` runs automatically insert a random delay in `[--network-min-delay-seconds, --network-max-delay-seconds]` seconds between consecutive network tests.

They share a single session-scoped login via `trading_session` and the read-only `trading_client` fixture.

If DEGIRO responds with `CaptchaRequiredError`, `MaintenanceError`, or HTTP `429`, all remaining network tests are skipped.
