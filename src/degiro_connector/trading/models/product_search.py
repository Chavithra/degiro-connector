from datetime import datetime, timezone
from typing import Any

from pydantic import Field, model_validator

from degiro_connector.core.models.base import (
    DeGiroExtraModel,
    DeGiroModel,
    DeGiroRequest,
    Int,
    NonNegativeInt,
    PositiveInt,
)


class _SearchRequest(DeGiroRequest):
    pass


class _PaginatedSearchRequest(_SearchRequest):
    search_text: str
    offset: NonNegativeInt
    limit: PositiveInt
    require_total: bool
    sort_columns: str
    sort_types: str


class BondsRequest(_PaginatedSearchRequest):
    bond_issuer_type_id: Int
    bond_exchange_id: Int


class ETFsRequest(_PaginatedSearchRequest):
    popular_only: bool
    input_aggregate_types: str
    input_aggregate_values: str


class FundsRequest(_PaginatedSearchRequest):
    pass


class FuturesRequest(_PaginatedSearchRequest):
    future_exchange_id: Int
    underlying_isin: str


class LeveragedsRequest(_PaginatedSearchRequest):
    popular_only: bool
    input_aggregate_types: str
    input_aggregate_values: str
    underlying_product_id: Int | None = Field(default=None)
    shortlong: str | None = Field(default=None)


class LookupRequest(_SearchRequest):
    search_text: str
    limit: PositiveInt = Field(default=5)
    offset: NonNegativeInt = Field(default=0)
    product_type_id: Int | None = Field(default=None)


class OptionsRequest(_PaginatedSearchRequest):
    input_aggregate_types: str
    input_aggregate_values: str
    option_exchange_id: Int
    underlying_isin: str


class StocksRequest(_SearchRequest):
    exchange_id: Int | None = Field(default=None)
    is_in_us_green_list: bool | None = Field(default=None, alias="isInUSGreenList")
    index_id: Int | None = Field(default=None)
    offset: NonNegativeInt = Field(default=0)
    limit: PositiveInt = Field(default=10)
    require_total: bool = Field(default=False)
    search_text: str | None = Field(default=None)
    sort_columns: str = Field(default="name")
    sort_types: str = Field(default="asc")
    stock_country_id: Int | None = Field(default=None)


class WarrantsRequest(_PaginatedSearchRequest):
    pass


class ProductBatch(DeGiroModel):
    offset: int = Field(default=0)
    products: list[dict[str, Any]] | None = Field(default=None)
    response_datetime: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    total: int = Field(default=0)


class UnderlyingsRequest(_SearchRequest):
    future_exchange_id: Int | None = Field(default=None)
    option_exchange_id: Int | None = Field(default=None)

    @model_validator(mode="after")
    def one_of(self) -> "UnderlyingsRequest":
        has_future = self.future_exchange_id is not None
        has_option = self.option_exchange_id is not None
        if has_future and has_option:
            raise ValueError(
                "Can't set both: `future_exchange_id` and `option_exchange_id`."
            )
        if not has_future and not has_option:
            raise ValueError(
                "One of these parameters should be set: "
                "`future_exchange_id` or `option_exchange_id`."
            )
        return self


class Underlying(DeGiroExtraModel):
    contract_type: int | None = Field(default=None)
    isin: str | None = Field(default=None)
    name: str | None = Field(default=None)
    symbol: str | None = Field(default=None)
    underlying_name: str | None = Field(default=None)
    underlying_product_id: int | None = Field(default=None)
