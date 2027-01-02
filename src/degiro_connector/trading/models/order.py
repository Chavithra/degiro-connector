from datetime import datetime, timedelta
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from degiro_connector.core.models.base import (
    DateRangeRequest,
    DeGiroModel,
    DeGiroRequest,
    ListOrNull,
    NonBlankStr,
    NotBool,
    PositiveFloat,
    PositiveInt,
)


class Action(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(int, Enum):
    LIMIT = 0
    MARKET = 2
    STOP_LIMIT = 1
    STOP_LOSS = 3


class TimeType(int, Enum):
    GOOD_TILL_CANCELED = 3
    GOOD_TILL_DAY = 1
    UNKNOWN_0 = 0
    UNKNOWN_2 = 2


OrderTimeType = Annotated[
    Literal[TimeType.GOOD_TILL_DAY, TimeType.GOOD_TILL_CANCELED], NotBool
]


class _BaseOrderRequest(DeGiroRequest):
    """Sizes and prices are sent with the shortest decimals that identify the float.

    Compute with ``Decimal`` and pass ``float(value)``: in floats, ``0.1 + 0.2`` is
    ``0.30000000000000004`` and would be sent that way.
    """

    buy_sell: Action
    product_id: PositiveInt
    size: PositiveFloat
    time_type: OrderTimeType


class LimitOrder(_BaseOrderRequest):
    order_type: Annotated[Literal[OrderType.LIMIT], NotBool] = OrderType.LIMIT
    price: PositiveFloat


class MarketOrder(_BaseOrderRequest):
    order_type: Annotated[Literal[OrderType.MARKET], NotBool] = OrderType.MARKET


class StopLimitOrder(_BaseOrderRequest):
    order_type: Annotated[Literal[OrderType.STOP_LIMIT], NotBool] = OrderType.STOP_LIMIT
    price: PositiveFloat
    stop_price: PositiveFloat


class StopLossOrder(_BaseOrderRequest):
    order_type: Annotated[Literal[OrderType.STOP_LOSS], NotBool] = OrderType.STOP_LOSS
    stop_price: PositiveFloat


OrderRequest = LimitOrder | MarketOrder | StopLimitOrder | StopLossOrder


class _CheckedOrderMixin(DeGiroModel):
    """Frozen: what ``confirm()`` sends is exactly what DEGIRO checked."""

    model_config = ConfigDict(frozen=True)

    confirmation_id: NonBlankStr

    def to_payload(self, *, exclude: set[str] | None = None) -> dict[str, Any]:
        merged = (
            {"confirmation_id"} if exclude is None else exclude | {"confirmation_id"}
        )
        return super().to_payload(exclude=merged)


class CheckedLimitOrder(_CheckedOrderMixin, LimitOrder):
    pass


class CheckedMarketOrder(_CheckedOrderMixin, MarketOrder):
    pass


class CheckedStopLimitOrder(_CheckedOrderMixin, StopLimitOrder):
    pass


class CheckedStopLossOrder(_CheckedOrderMixin, StopLossOrder):
    pass


CheckedOrder = (
    CheckedLimitOrder
    | CheckedMarketOrder
    | CheckedStopLimitOrder
    | CheckedStopLossOrder
)


_CHECKED_ORDERS: dict[type[OrderRequest], type[CheckedOrder]] = {
    LimitOrder: CheckedLimitOrder,
    MarketOrder: CheckedMarketOrder,
    StopLimitOrder: CheckedStopLimitOrder,
    StopLossOrder: CheckedStopLossOrder,
}


def bind_checked_order(confirmation_id: str, order: OrderRequest) -> CheckedOrder:
    """Bind a DEGIRO ``confirmation_id`` to the checked order request."""
    for order_cls, checked_cls in _CHECKED_ORDERS.items():
        if isinstance(order, order_cls):
            fields = order.model_dump(exclude={"confirmation_id"})
            return checked_cls(confirmation_id=confirmation_id, **fields)
    raise TypeError(f"Unsupported order type: {type(order).__name__}.")


class _CheckingWireResponse(DeGiroModel):
    auto_fx_conversion_rate: float | None = Field(default=None)
    confirmation_id: NonBlankStr
    free_space_new: float | None = Field(default=None)
    response_datetime: datetime | None = Field(default=None)
    request_duration: timedelta | None = Field(default=None)
    transaction_auto_fx_opposite_surcharges: list[dict[str, Any]] | None = Field(
        default=None
    )
    transaction_auto_fx_surcharges: list[dict[str, Any]] | None = Field(default=None)
    transaction_fee: float | None = Field(default=None)
    transaction_fees: list[dict[str, Any]] | None = Field(default=None)
    transaction_opposite_fees: list[dict[str, Any]] | None = Field(default=None)
    transaction_taxes: list[dict[str, Any]] | None = Field(default=None)
    show_ex_ante_report_link: bool | None = Field(default=None)


class CheckingResponse(_CheckingWireResponse):
    checked_order: CheckedOrder


class CheckingWrapper(BaseModel):
    data: _CheckingWireResponse


class ConfirmationResponse(DeGiroModel):
    order_id: str
    response_datetime: datetime | None = Field(default=None)
    request_duration: timedelta | None = Field(default=None)


class ConfirmationWrapper(BaseModel):
    data: ConfirmationResponse


class HistoryItem(DeGiroModel):
    """One order; an order or time type unknown to this library is kept as an int."""

    buysell: Literal["B", "S"]
    created: datetime
    current_traded_size: int | float
    active: bool
    last: datetime
    order_id: str | None = Field(default=None)
    order_time_type_id: TimeType | int = Field(union_mode="left_to_right")
    order_type_id: OrderType | int = Field(union_mode="left_to_right")
    price: float | None = Field(default=None)
    product_id: int
    size: int | float
    status: str
    stop_price: float | None = Field(default=None)
    total_traded_size: int | float
    type: str


class History(DeGiroModel):
    data: ListOrNull[HistoryItem] = Field(default_factory=list)


class HistoryRequest(DateRangeRequest):
    pass
