from datetime import datetime

from pydantic import BaseModel, Field

from degiro_connector.core.models.base import (
    DateRangeRequest,
    DeGiroExtraModel,
    ListOrNull,
)


class HistoryRequest(DateRangeRequest):
    group_transactions_by_order: bool = Field(default=False)


class HistoryItem(DeGiroExtraModel):
    auto_fx_fee_in_base_currency: float | None = Field(default=None)
    buysell: str | None = Field(default=None)
    counter_party: str | None = Field(default=None)
    date: datetime | None = Field(default=None)
    executing_entity_id: str | None = Field(default=None)
    fee_in_base_currency: float | None = Field(default=None)
    fx_rate: float | None = Field(default=None)
    gross_fx_rate: float | None = Field(default=None)
    id: int | None = Field(default=None)
    nett_fx_rate: float | None = Field(default=None)
    order_type_id: int | None = Field(default=None)
    price: float | None = Field(default=None)
    product_id: int | None = Field(default=None)
    quantity: int | float | None = Field(default=None)
    total: float | None = Field(default=None)
    total_fees_in_base_currency: float | None = Field(default=None)
    total_in_base_currency: float | None = Field(default=None)
    total_plus_all_fees_in_base_currency: float | None = Field(default=None)
    total_plus_fee_in_base_currency: float | None = Field(default=None)
    transfered: bool | None = Field(default=None)
    trading_venue: str | None = Field(default=None)
    transaction_type_id: int | None = Field(default=None)


class TransactionsHistory(BaseModel):
    data: ListOrNull[HistoryItem] = Field(default_factory=list)
