# Trading API Reference

Complete method, model, and transport reference for `TradingClient`. For installation, authentication, safety guards, and error handling, see [README.md](../../../README.md#trading-python-api).

## Table of Contents

- [Service Method Reference](#service-method-reference)
  - [`client.account` (`AccountService`)](#clientaccount-accountservice)
  - [`client.portfolio` (`PortfolioService`)](#clientportfolio-portfolioservice)
  - [`client.orders` (`OrdersService`)](#clientorders-ordersservice)
  - [`client.products` (`ProductsService`)](#clientproducts-productsservice)
  - [`client.company` (`CompanyService` & Public Logo Helpers)](#clientcompany-companyservice--public-logo-helpers)
  - [`client.news` (`NewsService`)](#clientnews-newsservice)
  - [`client.favorites` (`FavoritesService`)](#clientfavorites-favoritesservice)
  - [`client.notes` (`NotesService`)](#clientnotes-notesservice)
  - [`client.securities_lending` (`SecuritiesLendingService`)](#clientsecurities_lending-securitieslendingservice)
- [Raw HTTP Escape Hatch (`client.transport.request`)](#raw-http-escape-hatch-clienttransportrequest)

## Service Method Reference

### `client.account` (`AccountService`)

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

Models (`degiro_connector.trading.models.account`): `OverviewRequest`, `AccountOverview`, `ReportRequest`, `Report`, `Format` (`CSV`, `HTML`, `PDF`, `XLS`), `UpcomingPayments`, `UpdateOption`, `UpdateRequest`, `AccountSnapshot`.

`AccountSnapshot` flattens DEGIRO's nested `[{"name": ..., "value": ...}]` cell arrays while preserving `last_updated: int` cursors and outer `id` / `is_added` / `is_removed` metadata:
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

### `client.portfolio` (`PortfolioService`)

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_value` | `(request: PortfolioValueRequest) -> list[PortfolioValue]` | `Operation.PORTFOLIO_GET_VALUE` |
| `get_return` | `(request: PortfolioReturnRequest) -> list[PortfolioReturn]` | `Operation.PORTFOLIO_GET_RETURN` |
| `get_transactions_history` | `(request: HistoryRequest) -> TransactionsHistory` | `Operation.PORTFOLIO_GET_TRANSACTIONS_HISTORY` |

Models: `degiro_connector.trading.models.portfolio` (`Period`: `ONE_MONTH`, `THREE_MONTHS`, `YTD`, `ONE_YEAR`) and `degiro_connector.trading.models.transaction`.

### `client.orders` (`OrdersService`)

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
| `LimitOrder` | `OrderType.LIMIT` (`0`) | `buy_sell`, `product_id`, `size`, `time_type`, `price` |
| `StopLimitOrder` | `OrderType.STOP_LIMIT` (`1`) | `buy_sell`, `product_id`, `size`, `time_type`, `price`, `stop_price` |
| `MarketOrder` | `OrderType.MARKET` (`2`) | `buy_sell`, `product_id`, `size`, `time_type` |
| `StopLossOrder` | `OrderType.STOP_LOSS` (`3`) | `buy_sell`, `product_id`, `size`, `time_type`, `stop_price` |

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

### `client.products` (`ProductsService`)

| Method | Signature | `Operation` |
|:-|:-|:-|
| `search` | `(request: ProductRequest) -> ProductBatch` | `Operation.PRODUCTS_SEARCH` |
| `get_info` | `(product_ids: list[int]) -> ProductInfo` | `Operation.PRODUCTS_GET_INFO` |
| `get_config` | `() -> dict[str, Any]` | `Operation.PRODUCTS_GET_CONFIG` |
| `get_underlyings` | `(request: UnderlyingsRequest) -> list[Underlying]` | `Operation.PRODUCTS_GET_UNDERLYINGS` |

`ProductRequest` (`degiro_connector.trading.models.product_search`): `LookupRequest`, `BondsRequest`, `ETFsRequest`, `FundsRequest`, `FuturesRequest`, `LeveragedsRequest`, `OptionsRequest`, `StocksRequest`, `WarrantsRequest` (plus `UnderlyingsRequest` and `Underlying`). `ProductInfo` lives in `degiro_connector.trading.models.product`.

### `client.company` (`CompanyService` & Public Logo Helpers)

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_profile` | `(product_isin: str) -> CompanyProfile` | `Operation.COMPANY_GET_PROFILE` |
| `get_ratios` | `(product_isin: str) -> CompanyRatios` | `Operation.COMPANY_GET_RATIOS` |
| `get_financial_statements` | `(product_isin: str) -> FinancialStatements` | `Operation.COMPANY_GET_FINANCIAL_STATEMENTS` |
| `get_estimates_summaries` | `(product_isin: str) -> EstimatesSummaries` | `Operation.COMPANY_GET_ESTIMATES_SUMMARIES` |

Models: `degiro_connector.trading.models.company` and `degiro_connector.trading.models.product`.

**Standalone public company logo helpers** (exported from `degiro_connector.trading`; no `TradingSession` required; not `Operation`s):

| Function | Signature | Notes |
|:-|:-|:-|
| `get_company_logo_url` | `(product_isin: str) -> str` | Pure URL builder; no network I/O |
| `get_company_logo` | `(product_isin: str, *, http_session=None, request_timeout=30.0) -> CompanyLogo` | Fresh cookie-less session by default; returns `CompanyLogo(content, content_type, extension)`; raises `DeGiroTransportError`, `DeGiroHTTPError`, or `DeGiroValidationError` |

```python
from pathlib import Path
from degiro_connector.trading import get_company_logo, get_company_logo_url

url = get_company_logo_url("US0378331005")
logo = get_company_logo("US0378331005")
Path(f"apple-logo{logo.extension}").write_bytes(logo.content)
```

### `client.news` (`NewsService`)

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_agenda` | `(request: AgendaRequest) -> Agenda` | `Operation.NEWS_GET_AGENDA` |
| `get_latest` | `(request: LatestRequest) -> LatestNews` | `Operation.NEWS_GET_LATEST` |
| `get_by_company` | `(request: NewsRequest) -> NewsBatch` | `Operation.NEWS_GET_BY_COMPANY` |
| `get_top_preview` | `(request: PreviewRequest \| None = None, *, product_list: list[int] \| None = None) -> TopNewsPreview` | `Operation.NEWS_GET_TOP_PREVIEW` |

Models: `degiro_connector.trading.models.agenda` and `degiro_connector.trading.models.news`.

### `client.favorites` (`FavoritesService`)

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

### `client.notes` (`NotesService`)

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get` | `(product_id: int \| str) -> NoteBatch` | `Operation.NOTES_GET` |
| `create` | `(note: NoteAddRequest) -> NoteItem` | `Operation.NOTES_CREATE` |
| `edit` | `(note: NoteEditRequest) -> NoteItem` | `Operation.NOTES_EDIT` |
| `delete` | `(note_id: int) -> bool` | `Operation.NOTES_DELETE` |

Model: `degiro_connector.trading.models.note`.

### `client.securities_lending` (`SecuritiesLendingService`)

| Method | Signature | `Operation` |
|:-|:-|:-|
| `get_status` | `() -> SecuritiesLending` | `Operation.SECURITIES_LENDING_GET_STATUS` |
| `get_report_date` | `() -> SecuritiesLendingReportDate` | `Operation.SECURITIES_LENDING_GET_REPORT_DATE` |
| `get_report_snapshot` | `(date: date \| str \| None = None) -> SecuritiesLendingReportSnapshot` | `Operation.SECURITIES_LENDING_GET_REPORT_SNAPSHOT` |

When `date` is omitted, `get_report_snapshot()` fetches the latest date via `get_report_date()`. String dates must be valid `YYYY-MM-DD` values. Model: `degiro_connector.trading.models.securities_lending`.

## Raw HTTP Escape Hatch (`client.transport.request`)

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

Templates containing `{int_account}` (`urls.ACCOUNT_INFO`, `urls.UPDATE`, `urls.UPCOMING_PAYMENTS`) are substituted automatically; missing `int_account` fails fast with `DeGiroAuthError`.

`TransportResponse` fields: `content: bytes`, `headers: Mapping[str, str]` (lowercased), `status_code: int`, `response_datetime: datetime` (UTC), `request_duration: timedelta`, `encoding: str`, `.text -> str`, and `.json() -> Any` (returns `None` on empty body; wraps `JSONDecodeError` in `DeGiroValidationError`).
