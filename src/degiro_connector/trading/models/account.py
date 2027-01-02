from datetime import datetime
from enum import Enum
from typing import Any, TypeVar

from pydantic import (
    BaseModel,
    Field,
    StrictBytes,
    StrictStr,
    model_validator,
)

from degiro_connector.core.models.base import (
    DateRangeRequest,
    DeGiroExtraModel,
    DeGiroModel,
    DeGiroRequest,
    ListOrNull,
    NonBlankStr,
    NonNegativeInt,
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
    cash_movements: ListOrNull[CashMovements] = Field(default_factory=list)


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
    country: NonBlankStr
    lang: NonBlankStr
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


class UpdateRequest(DeGiroRequest):
    option: UpdateOption
    last_updated: NonNegativeInt = Field(default=0)


class UpcomingPayment(DeGiroExtraModel):
    ca_id: str | None = None
    product: str | None = None
    description: str | None = None
    currency: str | None = None
    amount: str | None = None
    amount_in_base_curr: str | None = None
    pay_date: str | None = None


class UpcomingPayments(DeGiroModel):
    data: ListOrNull[UpcomingPayment] = Field(default_factory=list)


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
    cells = row.get("value")
    if not isinstance(cells, list):
        return dict(row)
    metadata = {key: row[key] for key in ("id", "isAdded", "isRemoved") if key in row}
    known = {key: value for key, value in metadata.items() if value is not None}
    return {**metadata, **_flatten_cells(cells), **known}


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
_ValueT = TypeVar("_ValueT")


def _optional(
    raw: dict[str, Any], key: str, expected: type[_ValueT], *, label: str
) -> _ValueT | None:
    value = raw.get(key)
    if value is not None and not isinstance(value, expected):
        raise TypeError(
            f"Expected {expected.__name__} for {label}, got {type(value).__name__}."
        )
    return value


def _extract_rows(raw: dict[str, Any], key: str) -> list[Any]:
    return _optional(raw, "value", list, label=f"'{key}.value'") or []


def _parse_last_updated(raw_lu: Any, key: str) -> int:
    if raw_lu is None:
        return 0
    if isinstance(raw_lu, bool):
        raise TypeError(f"Expected int for '{key}.lastUpdated', got bool.")
    if isinstance(raw_lu, int):
        return raw_lu
    if isinstance(raw_lu, str):
        return int(raw_lu)
    raise TypeError(
        f"Expected int for '{key}.lastUpdated', got {type(raw_lu).__name__}."
    )


def _parse_typed_rows(
    raw: dict[str, Any],
    key: str,
    row_cls: type[_RowT],
) -> tuple[int, list[_RowT]]:
    rows = _extract_rows(raw, key)
    return (
        _parse_last_updated(raw.get("lastUpdated"), key),
        [row_cls.model_validate(_flatten_row(r)) for r in rows],
    )


def _require_section_dict(
    payload: dict[str, Any],
    key: str,
) -> dict[str, Any] | None:
    return _optional(payload, key, dict, label=f"section '{key}'")


class AccountSnapshot(DeGiroModel):
    portfolio: PortfolioSection | None = None
    orders: OrdersSection | None = None
    historical_orders: OrdersSection | None = None
    cash_funds: CashFundsSection | None = None
    total_portfolio: TotalPortfolioSection | None = None
    transactions: GenericRowsSection | None = None
    alerts: GenericRowsSection | None = None

    @classmethod
    def _parse_typed_section(
        cls,
        payload: dict[str, Any],
        key: str,
        row_cls: type[Any],
        section_cls: type[Any],
    ) -> Any:
        raw = _require_section_dict(payload, key)
        if raw is None:
            return None
        last_updated, items = _parse_typed_rows(raw, key, row_cls)
        return section_cls(last_updated=last_updated, items=items)

    @classmethod
    def _parse_generic_section(
        cls,
        payload: dict[str, Any],
        key: str,
    ) -> GenericRowsSection | None:
        raw = _require_section_dict(payload, key)
        if raw is None:
            return None
        rows = _extract_rows(raw, key)
        return GenericRowsSection(
            last_updated=_parse_last_updated(raw.get("lastUpdated"), key),
            items=[_flatten_row(r) for r in rows],
        )

    @classmethod
    def from_raw(cls, payload: dict[str, Any]) -> "AccountSnapshot":
        total_raw = _require_section_dict(payload, "totalPortfolio")
        total_portfolio: TotalPortfolioSection | None = None
        if total_raw is not None:
            cells = _extract_rows(total_raw, "totalPortfolio")
            total_portfolio = TotalPortfolioSection(
                last_updated=_parse_last_updated(
                    total_raw.get("lastUpdated"), "totalPortfolio"
                ),
                values=_flatten_cells(cells),
            )
        return cls(
            portfolio=cls._parse_typed_section(
                payload, "portfolio", PositionRow, PortfolioSection
            ),
            orders=cls._parse_typed_section(payload, "orders", OrderRow, OrdersSection),
            historical_orders=cls._parse_typed_section(
                payload, "historicalOrders", OrderRow, OrdersSection
            ),
            cash_funds=cls._parse_typed_section(
                payload, "cashFunds", CashFundRow, CashFundsSection
            ),
            total_portfolio=total_portfolio,
            transactions=cls._parse_generic_section(payload, "transactions"),
            alerts=cls._parse_generic_section(payload, "alerts"),
        )
