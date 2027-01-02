from collections.abc import Collection
from enum import Enum


class Operation(str, Enum):
    # account
    ACCOUNT_GET_CONFIG = "account.get_config"
    ACCOUNT_GET_CLIENT_DETAILS = "account.get_client_details"
    ACCOUNT_GET_INFO = "account.get_info"
    ACCOUNT_GET_OVERVIEW = "account.get_overview"
    ACCOUNT_GET_ACCOUNT_REPORT = "account.get_account_report"
    ACCOUNT_GET_POSITION_REPORT = "account.get_position_report"
    ACCOUNT_GET_UPCOMING_PAYMENTS = "account.get_upcoming_payments"
    ACCOUNT_GET_UPDATE = "account.get_update"

    # portfolio
    PORTFOLIO_GET_VALUE = "portfolio.get_value"
    PORTFOLIO_GET_RETURN = "portfolio.get_return"
    PORTFOLIO_GET_TRANSACTIONS_HISTORY = "portfolio.get_transactions_history"

    # orders
    ORDERS_CHECK = "orders.check"
    ORDERS_CONFIRM = "orders.confirm"
    ORDERS_UPDATE = "orders.update"
    ORDERS_DELETE = "orders.delete"
    ORDERS_GET_HISTORY = "orders.get_history"

    # products
    PRODUCTS_SEARCH = "products.search"
    PRODUCTS_GET_INFO = "products.get_info"
    PRODUCTS_GET_CONFIG = "products.get_config"
    PRODUCTS_GET_UNDERLYINGS = "products.get_underlyings"

    # company
    COMPANY_GET_PROFILE = "company.get_profile"
    COMPANY_GET_RATIOS = "company.get_ratios"
    COMPANY_GET_FINANCIAL_STATEMENTS = "company.get_financial_statements"
    COMPANY_GET_ESTIMATES_SUMMARIES = "company.get_estimates_summaries"

    # news
    NEWS_GET_AGENDA = "news.get_agenda"
    NEWS_GET_LATEST = "news.get_latest"
    NEWS_GET_BY_COMPANY = "news.get_by_company"
    NEWS_GET_TOP_PREVIEW = "news.get_top_preview"

    # favorites
    FAVORITES_GET = "favorites.get"
    FAVORITES_CREATE = "favorites.create"
    FAVORITES_RENAME = "favorites.rename"
    FAVORITES_MOVE = "favorites.move"
    FAVORITES_DELETE = "favorites.delete"
    FAVORITES_ADD_PRODUCT = "favorites.add_product"
    FAVORITES_REMOVE_PRODUCT = "favorites.remove_product"

    # notes
    NOTES_GET = "notes.get"
    NOTES_CREATE = "notes.create"
    NOTES_EDIT = "notes.edit"
    NOTES_DELETE = "notes.delete"

    # securities_lending
    SECURITIES_LENDING_GET_STATUS = "securities_lending.get_status"
    SECURITIES_LENDING_GET_REPORT_DATE = "securities_lending.get_report_date"
    SECURITIES_LENDING_GET_REPORT_SNAPSHOT = "securities_lending.get_report_snapshot"


READ_OPERATIONS: frozenset[Operation] = frozenset(
    {
        Operation.ACCOUNT_GET_CONFIG,
        Operation.ACCOUNT_GET_CLIENT_DETAILS,
        Operation.ACCOUNT_GET_INFO,
        Operation.ACCOUNT_GET_OVERVIEW,
        Operation.ACCOUNT_GET_ACCOUNT_REPORT,
        Operation.ACCOUNT_GET_POSITION_REPORT,
        Operation.ACCOUNT_GET_UPCOMING_PAYMENTS,
        Operation.ACCOUNT_GET_UPDATE,
        Operation.PORTFOLIO_GET_VALUE,
        Operation.PORTFOLIO_GET_RETURN,
        Operation.PORTFOLIO_GET_TRANSACTIONS_HISTORY,
        Operation.ORDERS_GET_HISTORY,
        Operation.PRODUCTS_SEARCH,
        Operation.PRODUCTS_GET_INFO,  # HTTP POST, still a read
        Operation.PRODUCTS_GET_CONFIG,
        Operation.PRODUCTS_GET_UNDERLYINGS,
        Operation.COMPANY_GET_PROFILE,
        Operation.COMPANY_GET_RATIOS,
        Operation.COMPANY_GET_FINANCIAL_STATEMENTS,
        Operation.COMPANY_GET_ESTIMATES_SUMMARIES,
        Operation.NEWS_GET_AGENDA,
        Operation.NEWS_GET_LATEST,
        Operation.NEWS_GET_BY_COMPANY,
        Operation.NEWS_GET_TOP_PREVIEW,
        Operation.FAVORITES_GET,
        Operation.NOTES_GET,
        Operation.SECURITIES_LENDING_GET_STATUS,
        Operation.SECURITIES_LENDING_GET_REPORT_DATE,
        Operation.SECURITIES_LENDING_GET_REPORT_SNAPSHOT,
    }
)

ORDER_CHECK_OPERATIONS: frozenset[Operation] = frozenset(
    {
        Operation.ORDERS_CHECK,
    }
)

TRADE_OPERATIONS: frozenset[Operation] = frozenset(
    {
        Operation.ORDERS_CONFIRM,
        Operation.ORDERS_UPDATE,
        Operation.ORDERS_DELETE,
    }
)

WORKSPACE_WRITE_OPERATIONS: frozenset[Operation] = frozenset(
    {
        Operation.FAVORITES_CREATE,
        Operation.FAVORITES_RENAME,
        Operation.FAVORITES_MOVE,
        Operation.FAVORITES_DELETE,
        Operation.FAVORITES_ADD_PRODUCT,
        Operation.FAVORITES_REMOVE_PRODUCT,
        Operation.NOTES_CREATE,
        Operation.NOTES_EDIT,
        Operation.NOTES_DELETE,
    }
)


def freeze_operations(operations: Collection[Operation]) -> frozenset[Operation]:
    """Copy *operations*, refusing a bare ``Operation`` (itself a ``str``) or names."""
    if isinstance(operations, (str, bytes)) or not all(
        isinstance(operation, Operation) for operation in operations
    ):
        raise TypeError(
            "Expected a collection of Operation members, e.g. "
            "[Operation.ACCOUNT_GET_INFO]."
        )
    return frozenset(operations)


READ_ONLY: frozenset[Operation] = READ_OPERATIONS
ALL_OPERATIONS: frozenset[Operation] = frozenset(Operation)
