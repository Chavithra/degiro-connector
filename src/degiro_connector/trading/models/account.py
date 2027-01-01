from datetime import datetime
from enum import Enum
from typing import Any, TypeVar

from pydantic import BaseModel, Field, StrictBytes, StrictStr, model_validator

from degiro_connector.core.models.base import (
    DateRangeRequest,
    DeGiroExtraModel,
    DeGiroModel,
)


class OverviewRequest(DateRangeRequest):
    pass


class CashMovements(DeGiroModel):
    balance: dict[str, Any] | None = Field(default=None)
    change: float | None = Field(default=None)
    currency: str | None = Field(default=None)
    date: datetime | None = Field(default=None)
    description: str | None = Field(default=None)
    id: int | None = Field(default=None)
    product_id: int | None = Field(default=None)
    type: str | None = Field(default=None)
    value_date: datetime | None = Field(default=None)


class AccountOverview(DeGiroModel):
    cash_movements: list[CashMovements] | None = Field(default=None)


class OverviewWrapper(BaseModel):
    data: AccountOverview


class Format(str, Enum):
    CSV = "csv"
    HTML = "html"
    PDF = "pdf"
    XLS = "xls"

    @property
    def is_binary(self) -> bool:
        return self in (Format.PDF, Format.XLS)


class ReportRequest(DateRangeRequest):
    country: str
    lang: str
    format: Format = Field(default=Format.CSV)


class Report(BaseModel):
    content: StrictBytes | StrictStr
    format: Format

    @model_validator(mode="after")
    def _validate_content_matches_format(self) -> "Report":
        is_bytes = isinstance(self.content, bytes)
        if is_bytes != self.format.is_binary:
            expected = "bytes" if self.format.is_binary else "str"
            actual = type(self.content).__name__
            raise ValueError(
                f"Report format {self.format.value!r} requires {expected} "
                f"content, got {actual}."
            )
        return self

    @property
    def is_binary(self) -> bool:
        return self.format.is_binary


class UpdateOption(str, Enum):
    ALERTS = "alerts"
    CASH_FUNDS = "cashFunds"
    HISTORICAL_ORDERS = "historicalOrders"
    ORDERS = "orders"
    PORTFOLIO = "portfolio"
    TOTAL_PORTFOLIO = "totalPortfolio"
    TRANSACTIONS = "transactions"


class UpdateRequest(BaseModel):
    option: UpdateOption
    last_updated: int = Field(default=0)


class UpcomingPayment(DeGiroExtraModel):
    ca_id: str | None = None
    product: str | None = None
    description: str | None = None
    currency: str | None = None
    amount: str | None = None
    amount_in_base_curr: str | None = None
    pay_date: str | None = None


class UpcomingPayments(BaseModel):
    data: list[UpcomingPayment] = Field(default_factory=list)


def _flatten_cells(cells: list[Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for cell in cells:
        if not isinstance(cell, dict) or "name" not in cell:
            raise TypeError(f"Expected cell dict with 'name' key, got {cell!r}.")
        result[str(cell["name"])] = cell.get("value")
    return result


def _flatten_row(row: Any) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise TypeError(f"Expected row dict, got {type(row).__name__}.")
    result: dict[str, Any] = {}
    value = row.get("value")
    if isinstance(value, list):
        for meta_key in ("id", "isAdded", "isRemoved"):
            if meta_key in row:
                result[meta_key] = row[meta_key]
        result.update(_flatten_cells(value))
    else:
        result.update(row)
    return result


class PositionRow(DeGiroExtraModel):
    id: str | None = None
    position_type: str | None = None
    size: float | None = None
    price: float | None = None
    value: float | None = None
    accrued_interest: float | None = None
    pl_base: dict[str, float] | None = None
    today_pl_base: dict[str, float] | None = None
    portfolio_value_correction: float | None = None
    break_even_price: float | None = None
    average_fx_rate: float | None = None
    realized_product_pl: float | None = None
    realized_fx_pl: float | None = None
    today_realized_product_pl: float | None = None
    today_realized_fx_pl: float | None = None
    is_added: bool | None = None
    is_removed: bool | None = None


class OrderRow(DeGiroExtraModel):
    id: str | None = None
    date: str | None = None
    product_id: int | None = None
    product: str | None = None
    contract_type: int | None = None
    contract_size: float | None = None
    currency: str | None = None
    buysell: str | None = None
    size: float | None = None
    quantity: float | None = None
    price: float | None = None
    stop_price: float | None = None
    total_order_value: float | None = None
    order_type_id: int | None = None
    order_time_type_id: int | None = None
    order_type: str | None = None
    order_time_type: str | None = None
    is_modifiable: bool | None = None
    is_deletable: bool | None = None
    is_added: bool | None = None
    is_removed: bool | None = None


class CashFundRow(DeGiroExtraModel):
    id: str | int | None = None
    currency_code: str | None = None
    value: float | None = None
    is_added: bool | None = None
    is_removed: bool | None = None


class PortfolioSection(DeGiroModel):
    last_updated: int = 0
    items: list[PositionRow] = Field(default_factory=list)


class OrdersSection(DeGiroModel):
    last_updated: int = 0
    items: list[OrderRow] = Field(default_factory=list)


class CashFundsSection(DeGiroModel):
    last_updated: int = 0
    items: list[CashFundRow] = Field(default_factory=list)


class TotalPortfolioSection(DeGiroModel):
    last_updated: int = 0
    values: dict[str, Any] = Field(default_factory=dict)


class GenericRowsSection(DeGiroModel):
    last_updated: int = 0
    items: list[dict[str, Any]] = Field(default_factory=list)


_RowT = TypeVar("_RowT", bound=BaseModel)


def _extract_rows(raw: dict[str, Any], key: str) -> list[Any]:
    rows = raw.get("value")
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise TypeError(f"Expected list for '{key}.value', got {type(rows).__name__}.")
    return rows


def _parse_typed_rows(
    raw: dict[str, Any],
    key: str,
    row_cls: type[_RowT],
) -> tuple[int, list[_RowT]]:
    rows = _extract_rows(raw, key)
    last_updated = raw.get("lastUpdated")
    return (
        0 if last_updated is None else last_updated,
        [row_cls.model_validate(_flatten_row(r)) for r in rows],
    )


def _require_section_dict(
    payload: dict[str, Any],
    key: str,
) -> dict[str, Any] | None:
    section = payload.get(key)
    if section is None:
        return None
    if not isinstance(section, dict):
        raise TypeError(
            f"Expected dict for section '{key}', got {type(section).__name__}."
        )
    return section


class AccountSnapshot(DeGiroModel):
    portfolio: PortfolioSection | None = None
    orders: OrdersSection | None = None
    historical_orders: OrdersSection | None = None
    cash_funds: CashFundsSection | None = None
    total_portfolio: TotalPortfolioSection | None = None
    transactions: GenericRowsSection | None = None
    alerts: GenericRowsSection | None = None

    @classmethod
    def from_raw(cls, payload: dict[str, Any]) -> "AccountSnapshot":
        portfolio_raw = _require_section_dict(payload, "portfolio")
        portfolio: PortfolioSection | None = None
        if portfolio_raw is not None:
            last_updated, pos_items = _parse_typed_rows(
                portfolio_raw, "portfolio", PositionRow
            )
            portfolio = PortfolioSection(last_updated=last_updated, items=pos_items)

        orders_raw = _require_section_dict(payload, "orders")
        orders: OrdersSection | None = None
        if orders_raw is not None:
            last_updated, order_items = _parse_typed_rows(
                orders_raw, "orders", OrderRow
            )
            orders = OrdersSection(last_updated=last_updated, items=order_items)

        historical_raw = _require_section_dict(payload, "historicalOrders")
        historical_orders: OrdersSection | None = None
        if historical_raw is not None:
            last_updated, hist_items = _parse_typed_rows(
                historical_raw, "historicalOrders", OrderRow
            )
            historical_orders = OrdersSection(
                last_updated=last_updated, items=hist_items
            )

        cash_raw = _require_section_dict(payload, "cashFunds")
        cash_funds: CashFundsSection | None = None
        if cash_raw is not None:
            last_updated, cash_items = _parse_typed_rows(
                cash_raw, "cashFunds", CashFundRow
            )
            cash_funds = CashFundsSection(last_updated=last_updated, items=cash_items)

        total_raw = _require_section_dict(payload, "totalPortfolio")
        total_portfolio: TotalPortfolioSection | None = None
        if total_raw is not None:
            cells = _extract_rows(total_raw, "totalPortfolio")
            raw_lu = total_raw.get("lastUpdated")
            total_portfolio = TotalPortfolioSection(
                last_updated=0 if raw_lu is None else int(raw_lu),
                values=_flatten_cells(cells),
            )

        tx_raw = _require_section_dict(payload, "transactions")
        transactions: GenericRowsSection | None = None
        if tx_raw is not None:
            rows = _extract_rows(tx_raw, "transactions")
            raw_lu = tx_raw.get("lastUpdated")
            transactions = GenericRowsSection(
                last_updated=0 if raw_lu is None else int(raw_lu),
                items=[_flatten_row(r) for r in rows],
            )

        alerts_raw = _require_section_dict(payload, "alerts")
        alerts: GenericRowsSection | None = None
        if alerts_raw is not None:
            rows = _extract_rows(alerts_raw, "alerts")
            raw_lu = alerts_raw.get("lastUpdated")
            alerts = GenericRowsSection(
                last_updated=0 if raw_lu is None else int(raw_lu),
                items=[_flatten_row(r) for r in rows],
            )

        return cls(
            portfolio=portfolio,
            orders=orders,
            historical_orders=historical_orders,
            cash_funds=cash_funds,
            total_portfolio=total_portfolio,
            transactions=transactions,
            alerts=alerts,
        )
