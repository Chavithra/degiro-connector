from datetime import datetime, timedelta
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from degiro_connector.core.models.base import DateRangeRequest, DeGiroModel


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


OrderTimeType = Literal[TimeType.GOOD_TILL_DAY, TimeType.GOOD_TILL_CANCELED]


class _BaseOrderRequest(DeGiroModel):
    buy_sell: Action
    product_id: int = Field(gt=0)
    size: float = Field(gt=0)
    time_type: OrderTimeType

    def to_payload(self, *, exclude: set[str] | None = None) -> dict[str, Any]:
        return super().to_payload(exclude=exclude)


class LimitOrder(_BaseOrderRequest):
    order_type: Literal[OrderType.LIMIT] = OrderType.LIMIT
    price: float = Field(gt=0)


class MarketOrder(_BaseOrderRequest):
    order_type: Literal[OrderType.MARKET] = OrderType.MARKET


class StopLimitOrder(_BaseOrderRequest):
    order_type: Literal[OrderType.STOP_LIMIT] = OrderType.STOP_LIMIT
    price: float = Field(gt=0)
    stop_price: float = Field(gt=0)


class StopLossOrder(_BaseOrderRequest):
    order_type: Literal[OrderType.STOP_LOSS] = OrderType.STOP_LOSS
    stop_price: float = Field(gt=0)


OrderRequest = LimitOrder | MarketOrder | StopLimitOrder | StopLossOrder


class _CheckedOrderMixin(DeGiroModel):
    confirmation_id: str = Field(min_length=1)

    @field_validator("confirmation_id")
    @classmethod
    def _validate_confirmation_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("confirmation_id must not be blank.")
        return value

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


def bind_checked_order(confirmation_id: str, order: OrderRequest) -> CheckedOrder:
    """Bind a DEGIRO ``confirmation_id`` to the checked order request."""
    data = order.model_dump()
    if isinstance(order, LimitOrder):
        return CheckedLimitOrder(confirmation_id=confirmation_id, **data)
    if isinstance(order, MarketOrder):
        return CheckedMarketOrder(confirmation_id=confirmation_id, **data)
    if isinstance(order, StopLimitOrder):
        return CheckedStopLimitOrder(confirmation_id=confirmation_id, **data)
    return CheckedStopLossOrder(confirmation_id=confirmation_id, **data)


class _CheckingWireResponse(DeGiroModel):
    auto_fx_conversion_rate: float | None = Field(default=None)
    confirmation_id: str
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
    buysell: Literal["B", "S"]
    created: datetime
    current_traded_size: int
    active: bool
    last: datetime
    order_id: str | None = Field(default=None)
    order_time_type_id: TimeType
    order_type_id: OrderType
    price: float
    product_id: int
    size: int
    status: str
    stop_price: float
    total_traded_size: int
    type: str


class History(DeGiroModel):
    data: list[HistoryItem] = Field(default_factory=list)


class HistoryRequest(DateRangeRequest):
    pass
