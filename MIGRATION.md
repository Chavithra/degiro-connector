# Migration Guide

This guide explains how to upgrade your code to the latest version of `degiro-connector`.

**Scope**

- **Covers:**
  - **Trading:** `v3` → `v4.0.0+`, where `TradingClient` replaces the `API` / `trading/actions/*` architecture.
  - **Quotecast:** `v3` / `4.0.0` → `4.1.0`, where `QuotecastClient` replaces the `quotecast/tools/*` classes.
  - **CLI:** `4.0.0` → `4.1.0`, which adds the `trading` and `quotecast` namespaces.
- **Does not cover:** how to use the new APIs (see the [README](README.md)).

To stay on the v3 API, pin `degiro-connector<4` (`3.1.0`).

## Table of Contents

- [1. Trading (`v3` → `v4`)](#1-trading-v3--v4)
  - [1.1. Before (`v3`, `<= 3.1.0`) vs After (`4.0.0+`)](#11-before-v3--310-vs-after-400)
  - [1.2. Complete Mapping of Legacy Actions](#12-complete-mapping-of-legacy-actions)
    - [1.2.1. Session Lifecycle (`degiro_connector.trading.auth`)](#121-session-lifecycle-degiro_connectortradingauth)
    - [1.2.2. Standalone Public Helpers (`degiro_connector.trading`)](#122-standalone-public-helpers-degiro_connectortrading)
    - [1.2.3. Authenticated Domain Services](#123-authenticated-domain-services)
  - [1.3. Other Breaking Changes in `4.0.0`](#13-other-breaking-changes-in-400)
  - [1.4. Trading Migration Checklist](#14-trading-migration-checklist)
  - [1.5. Stricter Request Models (`4.0.0` → `4.1.0`)](#15-stricter-request-models-400--410)
  - [1.6. Other Trading Changes (`4.0.0` → `4.1.0`)](#16-other-trading-changes-400--410)
- [2. Quotecast (`v3` / `4.0.0` → `4.1.0`)](#2-quotecast-v3--400--410)
  - [2.1. Before (`v3` / `4.0.0`) vs After (`4.1.0`)](#21-before-v3--400-vs-after-410)
  - [2.2. Breaking Changes](#22-breaking-changes)
  - [2.3. Quotecast Migration Checklist](#23-quotecast-migration-checklist)
  - [2.4. CLI Namespace Split (`4.0.0` → `4.1.0`)](#24-cli-namespace-split-400--410)

## 1. Trading (`v3` → `v4`)

This part covers the move from the v3 `API` class to `TradingClient`, then the Trading changes in `4.1.0`.

### 1.1. Before (`v3`, `<= 3.1.0`) vs After (`4.0.0+`)

This table shows each v3 concept and its v4 equivalent:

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
| URL constants | `core.constants.urls` | `trading.urls` |

### 1.2. Complete Mapping of Legacy Actions

This section maps every v3 action to its replacement, grouped by where it now lives.

#### 1.2.1. Session Lifecycle (`degiro_connector.trading.auth`)

Login, device trust, and logout are now standalone functions:

| Legacy action | New function |
|:-|:-|
| `connect` | `authenticate(credentials, *, device=None, http_session=None,`<br>`  request_timeout=30.0, fetch_int_account=True)` |
| `remember_device` | `remember_device(http_session, *, request_timeout=30.0)` |
| `logout` | `logout(trading_session, *, http_session=None, request_timeout=30.0)` |

#### 1.2.2. Standalone Public Helpers (`degiro_connector.trading`)

The logo helpers need no login, so they are also standalone functions:

| Legacy action | New function |
|:-|:-|
| `get_company_logo` | `get_company_logo(product_isin, *, http_session=None, request_timeout=30.0)` |
| `get_company_logo_url` | `get_company_logo_url(product_isin)` |

#### 1.2.3. Authenticated Domain Services

All other actions are now methods on a `TradingClient` service:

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

### 1.3. Other Breaking Changes in `4.0.0`

This section lists the changes that can break v3 code, beyond the renamed calls above:

- **Removed modules & symbols**:
  - Modules: `trading/api.py`, `trading/actions/`, `core/constants/urls.py`.
  - Abstractions & helpers: `core/abstracts/abstract_action.py`, `core/helpers/lazy_loader.py`.
  - Connection models: `core/models/model_connection.py`, `core/models/model_session.py`.
  - Symbols: `DeGiroConnectionError`, `Order`, `ORDER_FIELD_MAP`, `AccountUpdate`, `build_credentials()`.
  - Product symbols: `ProductsConfig` (and `product_search.ProductInfo`).
- **Exception hierarchy**: `MaintenanceError` inherits from `DeGiroError`.

  `CaptchaRequiredError` inherits from `DeGiroAuthError` rather than `ConnectionError`.

  `authenticate()` also raises dedicated `DeGiroAuthError` subclasses for interactive auth flows:

  `TwoFactorRequiredError`, `InAppApprovalRequiredError` (with `.in_app_token`), and `InAppApprovalPendingError`.
- **Signature & behavioral changes on trading methods**:
  - `client.orders.confirm(checked_order)` takes a `CheckedOrder` instead of separate `(confirmation_id, order)` arguments.

    Typically, this is `checking_response.checked_order` from `client.orders.check(order)`.

    You can also build one with `bind_checked_order(confirmation_id, order)`.
  - `get_company_logo(product_isin, *, http_session=None, request_timeout=30.0)` removed `include_metadata` and `timeout`.

    It always returns `CompanyLogo` (use `.content` for raw bytes).
  - `client.favorites.rename(list_id, name)` renamed parameter `id` to `list_id`
    and returns `bool` instead of `int | None`.
  - Service methods standardize request parameter names to `request`. It replaces:
    - `overview_request`, `report_request`, `product_request`, `history_request`, `agenda_request`.
    - `latest_request`, `news_request`, `transaction_request`, `underlyings_request`.
  - `client.products.get_info(product_ids)` renamed `product_list` to `product_ids`.
  - `client.account.get_update(request_list)` raises `ValueError` on an empty
    list or duplicate `UpdateOption` entries.
- **Model, constant & validation updates**:
  - `Credentials.password` and `Credentials.totp_secret_key` use `SecretStr`.
  - `Credentials.one_time_password` is `str | None`, which preserves leading zeros.

    `int` values are coerced to 6-digit strings.

    It becomes `SecretStr` in `4.1.0`, see [1.6](#16-other-trading-changes-400--410).
  - Remembered-device fields moved from `Credentials` to `RememberedDevice`.
  - `Login.query_tarams` renamed to `Login.query_params`.
  - `EstimatesSummaries` attributes renamed to snake_case: `last_updated`,
    `last_retrieved`, `preferred_measure`.
  - `NoteAddRequest` and `NoteEditRequest` require non-`None` fields.
  - Order requests enforce `product_id > 0`, `size > 0`, `price > 0` and `stop_price > 0`.

    They restrict `time_type` to `TimeType.GOOD_TILL_DAY` or `TimeType.GOOD_TILL_CANCELED`.
  - Search and news request models enforce `limit > 0` and `offset >= 0`.
  - Date-range models validate `from_date <= to_date` / `start_date <= end_date`.

    These are `OverviewRequest`, `ReportRequest`, `order.HistoryRequest`, `transaction.HistoryRequest` and `AgendaRequest`.

    They no longer carry unused `int_account` / `session_id` fields (nor does `UnderlyingsRequest`).
  - `StocksRequest` defaults fixed to `offset=0, limit=10`.
  - Search/agenda request models use `DeGiroModel` (`extra="ignore"`).

    This changed in `4.1.0`, see [1.5](#15-stricter-request-models-400--410).
  - `Report.content` is `bytes` for binary formats (`Format.PDF`, `Format.XLS`)
    and `str` for text formats (`Format.CSV`, `Format.HTML`).
  - `ProductBatch.response_datetime` is now UTC-aware (`timezone.utc`).
  - `core.constants.headers.HEADERS` is now an immutable `MappingProxyType`
    (mutating it in place raises `TypeError`).
- **Dependencies & extras**: Dropped `orjson` and `wrapt`; removed the `qrcode`
  optional extra (`opencv-python`) and added `cli` and `all` optional extras.

### 1.4. Trading Migration Checklist

This checklist covers the remaining steps, once you have applied the tables and breaking changes above:

- [ ] Read `credentials.password` and `credentials.totp_secret_key` with `.get_secret_value()`.
- [ ] Move session caching, 2FA prompts, and re-login into a wrapper around `TradingClient`, or opt into `ManagedTradingClient`.
- [ ] *(Long-running services)* Call `client.close()` or use `with TradingClient(...) as client:` (or inject `build_http_session()`).

### 1.5. Stricter Request Models (`4.0.0` → `4.1.0`)

This section describes how `4.1.0` validates Trading requests more strictly:

- **Change:** request models raise a pydantic `ValidationError` on unknown fields instead of silently ignoring them.
- **Reason:** previously, a `MarketOrder` given a `price` dropped it and was sent with no limit.
- **Affected:** order, account, history, portfolio, product search, agenda, news, note, and favorites requests.

  This applies in Python and through the CLI `--json` flag.

  Response models still accept unknown fields.
- **Action:** remove extra or misspelled fields from requests. To set a limit price, use `LimitOrder` or `StopLimitOrder`.

### 1.6. Other Trading Changes (`4.0.0` → `4.1.0`)

This section lists the other Trading changes in `4.1.0`, with the action to take where one is needed:

- **`Period` values:** now `ONE_MONTH`, `THREE_MONTHS`, `YTD` and `ONE_YEAR`.

  DEGIRO rejects `1M`, `3M` and `1Y` with HTTP `400`.

  The short names still work as input.
- **`AccountOverview.cash_movements`:** always a list, and empty when there are no movements. It was `None`.

  Replace `cash_movements is None` checks with `not cash_movements`.
- **Order history:** sizes can be fractional (`int | float`).

  An order or time type unknown to this library is kept as an `int`, so `order_type_id` and `order_time_type_id` may not be enum members.
- **Transaction and securities lending quantities:** can be fractional (`int | float`).
- **`LoginError.timestamp`:** kept as DEGIRO sends it, no longer converted to a `date`.
- **Checked orders:** cannot be edited between `check()` and `confirm()`. Check a new order instead.
- **`allowed_operations`:** must be a collection such as `[Operation.ORDERS_CHECK]`.

  A single `Operation` or a `str` raises `TypeError`; it was accepted, but never matched the operation.

  Wrap a single operation in a list.
- **Booleans:** refused for product ids, sizes, prices and other numbers in requests. `True` was read as `1`.
- **`Credentials.one_time_password` and `in_app_token`:** now `SecretStr`, like `password`.

  As a result, `model_dump()` no longer shows them. Read them with `.get_secret_value()`.

  Plain strings still work as input.
- **Redirects:** never followed. A `3xx` reply raises an error.
- **CLI `device.json` and `session.json`:** now record their username, and are ignored when you log in as someone else.
- **CLI `--output json` on a CSV report:** prints one JSON object per row instead of CSV. Columns without a name are called `col_<position>`.

  Scripts that need CSV must now pass `--output csv`.

## 2. Quotecast (`v3` / `4.0.0` → `4.1.0`)

This part covers the redesign of `degiro_connector.quotecast` in `4.1.0`, which has four goals:

- Align with `TradingClient`.
- Eliminate split protocol state and double JSON parsing.
- Make illegal states unrepresentable.
- Drop the `polars` dependency completely.

The rest of the package changes less:

- **Trading Python API:** keeps its layout, with stricter request models (see [1.5](#15-stricter-request-models-400--410)).
- **CLI:** adopts a two-namespace layout (see [2.4](#24-cli-namespace-split-400--410)).

### 2.1. Before (`v3` / `4.0.0`) vs After (`4.1.0`)

This table shows what was removed or changed, and what to use instead:

| Category | Removed / Changed (`v3` / `4.0.0`) | Replacement in `4.1.0` |
|:--|:--|:--|
| **Entrypoint** | `quotecast.api.API` *(removed in `4.0.0`)*,<br>`ChartFetcher`, `TickerFetcher`, `QuotecastSession` | `QuotecastClient(user_token=...)`<br>with `.charts` (`ChartService`) and `.open_stream()` (`QuoteStream`) |
| **Package layout** | `quotecast/tools/*`,<br>`models/message.py`, `models/ticker.py` | Flat layout: `client.py`, `transport.py`, `charts.py`, `stream.py`,<br>`codec.py`, `snapshot.py`, `models/*`, `urls.py` |
| **Raw HTTP escape hatch** | `ChartFetcher.get_chart(..., raw=True)` | `client.transport.request(...)` |
| **Dead params & factories** | `connection_storage`, `session_storage`,<br>`logger=` args, per-call `session=`,<br>`build_session()`, `build_logger()`,<br>`TickerFetcher.build_credentials()` | Pass `http_session=` or `_transport=` to `QuotecastClient` / `open_stream()`.<br>Use `core.http.build_http_session()`. |
| **Errors** | Returning `None` / `False` (`v3`) | Raises `DeGiroError` subclasses:<br>`SessionExpiredError`, `DeGiroHTTPError`,<br>`DeGiroTransportError`, `DeGiroValidationError` |
| **Chart request model** | `ChartRequest(callback, format, requestid, override,`<br>`  user_token, series: list[str], ...)` | `ChartRequest(series: Sequence[SeriesSpec \| RawSeriesSpec],`<br>`  period, resolution, culture="en-US", tz="UTC",`<br>`  extra_params=None)` |
| **Chart response model** | Single `Series(type: str, data: list \| dict, times: str \| None)` | Discriminated union with resolved `datetime` timestamps:<br>`PriceSeries \| VolumeSeries \| OhlcSeries`<br>`\| RawTimeSeries \| ObjectSeries` |
| **Wire decoding & state** | `Ticker(json_text, ...)`, `TickerRequest`,<br>`TickerToMetricList` (split `reference_map`) | Internal `codec.py` decoding JSON once.<br>`QuoteStream` owns `session_id`, `subscriptions`, and `reference_map`.<br>It emits `QuoteBatch`. |
| **Metric naming & types** | `Metric(product_id, metric_type, value: str \| float)` | `MetricKey(vwd_id, metric_type)`,<br>`NumericMetric(vwd_id, metric_type, value: float)`,<br>`TextMetric(vwd_id, metric_type, value: str)` |
| **Timezone consistency** | Naive UTC datetimes in `TickerToDF` | UTC-aware `datetime` everywhere, via stdlib `zoneinfo` in<br>`InstrumentSnapshot.last_datetime_utc()` / `QuoteSnapshot.to_rows()` |
| **Polars dependency** | `SeriesFormatter`, stateful `TickerToDF`,<br>`[quotecast]` extra | **Dropped**.<br>Pure-Python `ChartSeries` and `snapshot.to_rows(source_tz="Europe/Paris")`<br>plug directly into any DataFrame library. |
| **URL constants** | `core.constants.urls` (`v3`) | `quotecast.urls` |
| **Testability** | Monkeypatching `requests.Session.send` | Injectable `QuotecastTransport` protocol |

### 2.2. Breaking Changes

This section lists the changes that can break `v3` or `4.0.0` code, beyond the replacements above:

- **Removed modules & symbols**:
  - `quotecast/api.py` (`v3`), `quotecast/models/message.py`, and `quotecast/models/ticker.py`.
  - `quotecast/tools/*`: `chart_fetcher.py`, `series_formatter.py`, `ticker_fetcher.py`, `ticker_to_df.py`, `ticker_to_metric_list.py`.
- **Removed optional extra**: The `[quotecast]` extra (`polars>=1.33.0`) has been removed from `pyproject.toml`.

  `pip install degiro-connector` includes both Trading and Quotecast with zero DataFrame dependencies.
- **Strict domain models & invariants**:
  - `MetricType` enums are required everywhere (no raw strings).
  - `vwd_id` replaces `product_id` and rejects empty values, whitespace, and `;()`.
  - `PricePoint`, `VolumePoint`, `OhlcBar`, and `NumericMetric` reject `bool` and non-finite floats (`NaN` / `Infinity`).
  - `ObjectSeries.data` is deeply frozen (`MappingProxyType` / `tuple`) and rejects non-finite floats recursively.
  - `RawTimeSeries.rows` enforces non-empty uniform-width rows and finite numeric values.
  - `ChartRequest.extra_params["callback"]` rejects blank values at construction time.
  - `QuotecastResponse`, `QuoteBatch`, and `InstrumentSnapshot` enforce two invariants:
    - `response_datetime` is timezone-aware and UTC-normalized.
    - `request_duration` is non-negative.
- **Fractional chart step timestamps**: DEGIRO returns fractional float step offsets across live `price`, `ohlc`, and `volume` series.

  `codec.resolve_step_timestamp` handles them directly for `timedelta` resolutions.

  It interpolates linearly for calendar `isodate.Duration` resolutions.
- **Atomic streaming & single-source session reset**:
  - `QuoteStream.poll()` decodes JSON once and prioritizes `{"m":"sr"}` over malformed frames.

    It validates `a_rel` key consistency, and builds `QuoteBatch` before committing `reference_map`.
  - `QuoteStream.connect()` rejects whitespace-only `sessionId` values and clears stale state on `SessionExpiredError`.
  - `QuoteStream.reconnect()` resets `reference_map` automatically and replays tracked subscriptions.
  - `QuoteStream.unsubscribe()` is idempotent before `connect()`.
- **No invented trade time**: `LastDatetimeUTC` is `None` when `LastTime` is missing, or when the date or time is unreadable.

  `4.0.0` used midnight for a missing time.

### 2.3. Quotecast Migration Checklist

This checklist covers the remaining steps, once you have applied the table and breaking changes above:

- [ ] Replace raw chart series strings (`"price:issueid:..."`) with `SeriesSpec.info/price/volume/ohlc(...)`.

  Use `RawSeriesSpec(...)` for custom prefixes.
- [ ] Pass `series.points` / `series.bars` directly to your DataFrame library, if you use one.
- [ ] Replace `TickerToDF` / `TickerToMetricList` state with the immutable `snapshot = snapshot.apply(batch)`.
- [ ] Remove manual `parser.reset()` calls.

  `QuoteStream.reconnect()` and `stream.iter_batches(auto_reconnect=True)` reset protocol references automatically.

### 2.4. CLI Namespace Split (`4.0.0` → `4.1.0`)

This section covers the split of the CLI into two namespaces, `trading` and `quotecast`.

They are strictly isolated, each with its own flags, under a single `degiro-connector` binary:

- **Trading commands moved under `trading`:** Prefix all existing CLI commands with `degiro-connector trading`. For example:
  - `degiro-connector auth login` → `degiro-connector trading auth login`
  - `degiro-connector account get-info` → `degiro-connector trading account get-info`
- **Configuration commands:** Both namespaces have `config-setup`, `config-show` and `config-clear`:
  - `setup` → `trading config-setup`
  - `config show` → `trading config-show`
  - `setup --clear-credentials` → `trading config-clear --credentials`
  - `setup --forget-device` → `trading config-clear --device`

  In `--output json`, each entry of `settings` is now `{"value": ..., "source": ...}`, and `config_file.values` is removed.
- **Per-namespace `schema`:** Root `degiro-connector schema` is replaced by one command per namespace:
  - `degiro-connector trading schema [target]`
  - `degiro-connector quotecast schema [target]`
- **Scoped flags:** Only shared formatting, config, and HTTP flags remain at root:
  - Output: `--output`, `--query`, `--query-preset`, `--query-presets-file`, `--columns`, `--csv-delimiter`, `--no-header`, `--out`.
  - Styling: `--pretty-json`, `--rich-help`.
  - Input, config & HTTP: `--json`, `--config-dir`, `--config`, `--timeout`.

  Trading auth/allowlist flags live under `degiro-connector trading` only:
  - `--allowlist`, `--auto-login`, `--session-id`, `--int-account`.
  - `--credentials-file`, `--device-file`, `--session-file`.

  `--user-token` / `--quotecast-file` live under `degiro-connector quotecast` only.
- **New `quotecast` namespace:** Adds commands under `degiro-connector quotecast`:
  - Configuration: `config-setup`, `config-show`, `config-clear`.
  - Data: `chart`, `quote`, `stream`, and `schema`.

  They authenticate via `user_token` / `DEGIRO_USER_TOKEN` / `quotecast.json`.
- **Trading CLI modules moved:** `degiro_connector.cli.auth`, `.config`, `.reflect`, and `.runtime` are now under `degiro_connector.cli.trading`.

  For example, `degiro_connector.cli.runtime` → `degiro_connector.cli.trading.runtime`.

  This only affects code that imports them directly.
