# Migration Guide (`v3` → `v4`)

`v4.0.0` replaces the legacy v3 `API` / `trading/actions/*` architecture with the typed `TradingClient` service architecture and removes the old v3 modules.

Users who need to stay on the v3 API can pin `degiro-connector<4` (`3.1.0`).

## Table of Contents

- [1. Before (`v3`, `<= 3.1.0`) vs After (`v4.0.0`)](#1-before-v3--310-vs-after-v400)
- [2. Complete Mapping of Legacy Actions](#2-complete-mapping-of-legacy-actions)
  - [2.1. Session Lifecycle (`degiro_connector.trading.auth`)](#21-session-lifecycle-degiro_connectortradingauth)
  - [2.2. Standalone Public Helpers (`degiro_connector.trading`)](#22-standalone-public-helpers-degiro_connectortrading)
  - [2.3. Authenticated Domain Services](#23-authenticated-domain-services)
- [3. Other Breaking Changes in `4.0.0`](#3-other-breaking-changes-in-400)
- [4. Migration Checklist](#4-migration-checklist)

## 1. Before (`v3`, `<= 3.1.0`) vs After (`v4.0.0`)

The table below contrasts the legacy v3 `API` design with the v4 `TradingClient` and Quotecast architecture:

| Concern | Legacy `v3` (`<= 3.1.0`, removed in `4.0.0`) | New (`TradingClient`, `4.0.0+`) |
|:-|:-|:-|
| Import | `from degiro_connector.trading.api import API` | `from degiro_connector.trading import (`<br>`  TradingClient, TradingSession, authenticate`<br>`)` |
| Auth & client init | `API(credentials=creds);`<br>`api.connect()` | `TradingClient.from_credentials(creds)`<br>(or `authenticate(creds)` + `TradingClient(trading_session=...)`) |
| Resume session | Dummy password +<br>mutate `connection_storage.session_id` | `TradingClient(`<br>`  trading_session=TradingSession(session_id=..., int_account=...)`<br>`)` |
| Session lifecycle | Internal `ModelConnection` +<br>`ModelSession` + `wrapt` locks | External `TradingSession`;<br>caller/wrapper owns caching, 2FA, expiry, re-login |
| Call style | `api.check_order(order=order)` or<br>`ActionCheckOrder.check_order(...)` | `client.orders.check(order)` |
| Return type | `Model \| dict \| None` | Always typed model / value (never `None`) |
| Errors | `return None` (logged at `FATAL`) /<br>`DeGiroConnectionError` | Raises `DeGiroError` subclass:<br>`DeGiroAuthError`, `SessionExpiredError`, `TwoFactorRequiredError`,<br>`InAppApprovalRequiredError`, `InAppApprovalPendingError`, `CaptchaRequiredError`,<br>`DeGiroHTTPError`, `DeGiroValidationError`, `DeGiroTransportError`,<br>`MaintenanceError`, `OperationNotAllowedError` |
| HTTP timeout | None (could hang indefinitely) | `request_timeout=30.0` |
| Raw JSON | `raw=True` flag on every method | `client.transport.request(...)` |
| Order request model | Monolithic `Order` + `ORDER_FIELD_MAP` | `LimitOrder`, `MarketOrder`, `StopLimitOrder`, `StopLossOrder`<br>+ `CheckedOrder` (`checking.checked_order` for `confirm`) |
| Account update model | `AccountUpdate`<br>(untyped `dict \| None` fields) | `AccountSnapshot`<br>(typed parsed rows + flattened dicts) |
| Operation blocking | None | `allowed_operations=READ_ONLY` /<br>composable `Operation` sets |
| Secrets | Plain `str` (visible in `repr`) | `SecretStr` on `Credentials.password` / `totp_secret_key`<br>(plain `str` inputs still accepted) |
| Remembered device | Fields on `Credentials`<br>(`device_id`, `user_tokens`, `device_cookies`) | Standalone `RememberedDevice`<br>passed via `device=` |
| Credentials loader | `build_credentials(...)` | Load in app code (env vars / secret manager) |
| URL constants | `core.constants.urls` | `trading.urls` / `quotecast.urls` |
| Quotecast | `quotecast.api.API`,<br>`ChartFetcher` + `SeriesFormatter` in `chart_fetcher` | `QuotecastSession`, `TickerFetcher`, `ChartFetcher`,<br>and `series_formatter.SeriesFormatter` |

## 2. Complete Mapping of Legacy Actions

Use the tables below to map every legacy v3 action to its v4 replacement across session helpers, public utilities, and domain services.

### 2.1. Session Lifecycle (`degiro_connector.trading.auth`)

Session authentication, device trust, and logout are now standalone functions in `degiro_connector.trading.auth`:

| Legacy action | New function |
|:-|:-|
| `connect` | `authenticate(credentials, *, device=None, http_session=None, request_timeout=30.0, fetch_int_account=True)` |
| `remember_device` | `remember_device(http_session, *, request_timeout=30.0)` |
| `logout` | `logout(trading_session, *, http_session=None, request_timeout=30.0)` |

### 2.2. Standalone Public Helpers (`degiro_connector.trading`)

Unauthenticated company logo helpers are exported directly from `degiro_connector.trading`:

| Legacy action | New function |
|:-|:-|
| `get_company_logo` | `get_company_logo(product_isin, *, http_session=None, request_timeout=30.0)` |
| `get_company_logo_url` | `get_company_logo_url(product_isin)` |

### 2.3. Authenticated Domain Services

Authenticated trading actions are now grouped into typed domain services on `TradingClient`:

| Domain | Legacy action | New method |
|:-|:-|:-|
| `account` | `get_config` | `client.account.get_config()` |
| `account` | `get_client_details` | `client.account.get_client_details()` |
| `account` | `get_account_info` | `client.account.get_info()` |
| `account` | `get_account_overview` | `client.account.get_overview(request)` |
| `account` | `get_account_report` | `client.account.get_account_report(request)` |
| `account` | `get_position_report` | `client.account.get_position_report(request)` |
| `account` | `get_upcoming_payments` | `client.account.get_upcoming_payments()` |
| `account` | `get_update` | `client.account.get_update(request_list)` |
| `portfolio` | `get_portfolio_value` | `client.portfolio.get_value(request)` |
| `portfolio` | `get_portfolio_return` | `client.portfolio.get_return(request)` |
| `portfolio` | `get_transactions_history` | `client.portfolio.get_transactions_history(request)` |
| `orders` | `check_order` | `client.orders.check(order)` |
| `orders` | `confirm_order` | `client.orders.confirm(checked_order)`<br>*(pass `checking.checked_order` from `check()` or `bind_checked_order(confirmation_id, order)`)* |
| `orders` | `update_order` | `client.orders.update(order_id, order)` |
| `orders` | `delete_order` | `client.orders.delete(order_id)` |
| `orders` | `get_orders_history` | `client.orders.get_history(request)` |
| `products` | `product_search` | `client.products.search(request)` |
| `products` | `get_products_info` | `client.products.get_info(product_ids)` |
| `products` | `get_products_config` | `client.products.get_config()` |
| `products` | `get_underlyings` | `client.products.get_underlyings(request)` |
| `company` | `get_company_profile` | `client.company.get_profile(product_isin)` |
| `company` | `get_company_ratios` | `client.company.get_ratios(product_isin)` |
| `company` | `get_financial_statements` | `client.company.get_financial_statements(product_isin)` |
| `company` | `get_estimates_summaries` | `client.company.get_estimates_summaries(product_isin)` |
| `news` | `get_agenda` | `client.news.get_agenda(request)` |
| `news` | `get_latest_news` | `client.news.get_latest(request)` |
| `news` | `get_news_by_company` | `client.news.get_by_company(request)` |
| `news` | `get_top_news_preview` | `client.news.get_top_preview(request=None, *, product_list=None)` |
| `favorites` | `get_favorite` | `client.favorites.get()` |
| `favorites` | `create_favorite` | `client.favorites.create(name)` |
| `favorites` | `rename_favorite` | `client.favorites.rename(list_id, name)` |
| `favorites` | `move_favorite` | `client.favorites.move(list_id, position)` |
| `favorites` | `delete_favorite` | `client.favorites.delete(list_id)` |
| `favorites` | `put_favorite_product` | `client.favorites.add_product(list_id, product_id)` |
| `favorites` | `delete_favorite_product` | `client.favorites.remove_product(list_id, product_id)` |
| `notes` | `get_notes` | `client.notes.get(product_id)` |
| `notes` | `create_note` | `client.notes.create(note)` |
| `notes` | `edit_note` | `client.notes.edit(note)` |
| `notes` | `delete_note` | `client.notes.delete(note_id)` |
| `securities_lending` | `get_securities_lending` | `client.securities_lending.get_status()` |
| `securities_lending` | `get_securities_lending_report_date` | `client.securities_lending.get_report_date()` |
| `securities_lending` | `get_securities_lending_report_snapshot` | `client.securities_lending.get_report_snapshot(date=None)` |

## 3. Other Breaking Changes in `4.0.0`

In addition to the new client layout, `4.0.0` removes legacy modules and tightens exceptions, signatures, models, and dependencies:

- **Removed modules & symbols**: `trading/api.py`, `trading/actions/`,
  `quotecast/api.py`, `core/abstracts/abstract_action.py`,
  `core/helpers/lazy_loader.py`, `core/models/model_connection.py`,
  `core/models/model_session.py`, `core/constants/urls.py`,
  `DeGiroConnectionError`, `Order`, `ORDER_FIELD_MAP`, `AccountUpdate`,
  `ProductsConfig` (and `product_search.ProductInfo`), and `build_credentials()`.
- **Exception hierarchy**: `MaintenanceError` inherits from `DeGiroError`, and `CaptchaRequiredError` inherits from `DeGiroAuthError` rather than `ConnectionError`.

  `authenticate()` also raises dedicated `DeGiroAuthError` subclasses for interactive auth flows:

  `TwoFactorRequiredError`, `InAppApprovalRequiredError` (with `.in_app_token`), and `InAppApprovalPendingError`.
- **Signature & behavioral changes on trading methods**:
  - `client.orders.confirm(checked_order)` takes a `CheckedOrder` (typically
    `checking_response.checked_order` from `client.orders.check(order)` or
    `bind_checked_order(confirmation_id, order)`) instead of separate
    `(confirmation_id, order)` arguments.
  - `get_company_logo(product_isin, *, http_session=None, request_timeout=30.0)`
    removed `include_metadata` and `timeout`, and always returns `CompanyLogo`
    (use `.content` for raw bytes).
  - `client.favorites.rename(list_id, name)` renamed parameter `id` to `list_id`
    and returns `bool` instead of `int | None`.
  - Service methods standardize request parameter names to `request` (replacing
    `overview_request`, `report_request`, `product_request`, `history_request`,
    `agenda_request`, `latest_request`, `news_request`, `transaction_request`,
    and `underlyings_request`), and `client.products.get_info(product_ids)`
    renamed `product_list` to `product_ids`.
  - `client.account.get_update(request_list)` raises `ValueError` on an empty
    list or duplicate `UpdateOption` entries.
- **Model, constant & validation updates**:
  - `Credentials.password` and `Credentials.totp_secret_key` use `SecretStr`;
    `one_time_password` is `str | None` (preserving leading zeros; `int` values
    are coerced to 6-digit strings); remembered-device fields moved to
    `RememberedDevice`.
  - `Login.query_tarams` renamed to `Login.query_params`.
  - `EstimatesSummaries` attributes renamed to snake_case: `last_updated`,
    `last_retrieved`, `preferred_measure`.
  - `NoteAddRequest` and `NoteEditRequest` require non-`None` fields.
  - Order requests enforce `product_id > 0`, `size > 0`, `price > 0`,
    `stop_price > 0`, and restrict `time_type` to `TimeType.GOOD_TILL_DAY` or
    `TimeType.GOOD_TILL_CANCELED`; search and news request models enforce
    `limit > 0` and `offset >= 0`.
  - Date-range models (`OverviewRequest`, `ReportRequest`, `order.HistoryRequest`,
    `transaction.HistoryRequest`, `AgendaRequest`) validate `from_date <= to_date`
    / `start_date <= end_date`, and no longer carry unused `int_account` /
    `session_id` fields (nor does `UnderlyingsRequest`).
  - `StocksRequest` defaults fixed to `offset=0, limit=10`; search/agenda request
    models use `DeGiroModel` (`extra="ignore"`).
  - `Report.content` is `bytes` for binary formats (`Format.PDF`, `Format.XLS`)
    and `str` for text formats (`Format.CSV`, `Format.HTML`).
  - `ProductBatch.response_datetime` and `Ticker.response_datetime` are now
    UTC-aware (`timezone.utc`).
  - `core.constants.headers.HEADERS` is now an immutable `MappingProxyType`
    (mutating it in place raises `TypeError`).
- **Quotecast updates**:
  - `degiro_connector.quotecast.api` (`API`) was removed after `3.1.0`; use
    `QuotecastSession`, `TickerFetcher`, or `ChartFetcher` instead.
  - `SeriesFormatter` moved from `degiro_connector.quotecast.tools.chart_fetcher`
    to `degiro_connector.quotecast.tools.series_formatter` so `ChartFetcher` no
    longer requires `polars` at import time.
  - `ChartFetcher` removed `connection_storage`, `session_storage`, and
    `build_logger()` (pass `http_session=` instead; supports `with ChartFetcher(...)`
    and `.close()`).
  - `TickerFetcher.build_credentials()` removed; `subscribe()` returns `None`
    instead of `bool`.
  - `ChartFetcher` and `TickerFetcher` now raise `DeGiroError` subclasses
    (`SessionExpiredError` on `sr` session reset or HTTP 401, `DeGiroHTTPError`,
    `DeGiroTransportError`, `DeGiroValidationError`) instead of returning
    `None`/`False`.
  - Added `QuotecastSession` (`degiro_connector.quotecast.tools.ticker_fetcher`)
    as a stateful context-managed Quotecast client with subscription tracking
    and `reconnect()`.
  - `TickerRequest.request_map` requires `MetricType` enums (no raw `str` lists)
    and rejects empty maps or `vwd_id` values containing whitespace or `;()`.
  - `TickerToMetricList` changed `reference_map` from `dict[int, list]` to
    `dict[int, tuple[str, MetricType]]`, and `from_ticker_to_message_list()`
    raises `ValueError` (instead of `AttributeError`) on rejected/unknown messages.
  - `quotecast.models.message` classes are frozen slotted dataclasses.
- **Dependencies & extras**: Dropped `orjson` and `wrapt`; removed the `qrcode`
  optional extra (`opencv-python`) and added `cli` and `all` optional extras.

## 4. Migration Checklist

Work through this checklist to update an existing v3 codebase to `4.0.0`:

- [ ] Replace `from degiro_connector.trading.api import API` with `from degiro_connector.trading import TradingClient, TradingSession, authenticate`.
- [ ] Replace `API(credentials=...)` + `api.connect()` with `TradingClient.from_credentials(credentials)` (or `authenticate()` + `TradingClient(trading_session=...)`).
- [ ] Replace dummy-password session resumption with `TradingClient(trading_session=TradingSession(session_id=..., int_account=...))`.
- [ ] Replace `api.<action>(...)` and `Action*` calls using the mapping table above, updating renamed keyword arguments (`request`, `product_ids`, `list_id`).
- [ ] Replace `if res is None:` checks and `except DeGiroConnectionError:` with `try / except DeGiroError`.

  Handle specific subclasses as needed: `SessionExpiredError`, `DeGiroAuthError`, `TwoFactorRequiredError`, `InAppApprovalRequiredError`, `InAppApprovalPendingError`.

  Also handle `CaptchaRequiredError`, `DeGiroHTTPError`, `DeGiroValidationError`, `DeGiroTransportError`, and `MaintenanceError`.
- [ ] Remove `raw=True` flags; use typed models (`AccountSnapshot`, etc.) or `client.transport.request(...)`.
- [ ] Replace monolithic `Order(...)` with `LimitOrder`, `MarketOrder`, `StopLimitOrder`, or `StopLossOrder`.

  Pass `checking.checked_order` to `client.orders.confirm(...)`, and pass `order_id` explicitly to `client.orders.update(order_id, order)`.
- [ ] Update `get_company_logo(...)` calls to remove `include_metadata` / `timeout` (use `request_timeout=`) and read `.content` from the returned `CompanyLogo`.
- [ ] Pass remembered devices as `device=RememberedDevice(...)` instead of fields on `Credentials`.

  Use `.get_secret_value()` if you inspect `credentials.password` or `credentials.totp_secret_key`.
- [ ] Move session caching, 2FA prompts, and re-login into a wrapper around `TradingClient`, or opt into `ManagedTradingClient`.
- [ ] Replace `build_credentials()` with explicit credential loading in application code.
- [ ] Replace `core.constants.urls` imports with `trading.urls` or `quotecast.urls`.
- [ ] Update Quotecast code: replace `quotecast.api.API` with `QuotecastSession`, `TickerFetcher`, or `ChartFetcher`.

  Import `SeriesFormatter` from `degiro_connector.quotecast.tools.series_formatter` and handle `SessionExpiredError` / `DeGiroError`.

  Replace `connection_storage` / `session_storage` on `ChartFetcher(...)` with `http_session=`.
- [ ] *(Long-running services)* Call `client.close()` or use `with TradingClient(...) as client:` (or inject `build_http_session()`).
