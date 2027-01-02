from typing import Any

from pydantic import TypeAdapter

from degiro_connector.core.http import require_positive_int
from degiro_connector.trading import urls
from degiro_connector.trading.models.product import ProductInfo
from degiro_connector.trading.models.product_search import (
    BondsRequest,
    ETFsRequest,
    FundsRequest,
    FuturesRequest,
    LeveragedsRequest,
    LookupRequest,
    OptionsRequest,
    ProductBatch,
    StocksRequest,
    Underlying,
    UnderlyingsRequest,
    WarrantsRequest,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.transport import AuthMode, Transport

ProductRequest = (
    BondsRequest
    | ETFsRequest
    | FundsRequest
    | FuturesRequest
    | LeveragedsRequest
    | LookupRequest
    | OptionsRequest
    | StocksRequest
    | WarrantsRequest
)

URL_MATCHING: dict[type[ProductRequest], str] = {
    BondsRequest: urls.PRODUCT_SEARCH_BONDS,
    ETFsRequest: urls.PRODUCT_SEARCH_ETFS,
    FundsRequest: urls.PRODUCT_SEARCH_FUNDS,
    FuturesRequest: urls.PRODUCT_SEARCH_FUTURES,
    LeveragedsRequest: urls.PRODUCT_SEARCH_LEVERAGEDS,
    LookupRequest: urls.PRODUCT_SEARCH_LOOKUP,
    OptionsRequest: urls.PRODUCT_SEARCH_OPTIONS,
    StocksRequest: urls.PRODUCT_SEARCH_STOCKS,
    WarrantsRequest: urls.PRODUCT_SEARCH_WARRANTS,
}

_UNDERLYING_LIST = TypeAdapter(list[Underlying])


class ProductsService:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def search(self, request: ProductRequest) -> ProductBatch:
        url = next(
            (url for cls, url in URL_MATCHING.items() if isinstance(request, cls)),
            None,
        )
        if url is None:
            raise TypeError(
                f"Unsupported product search request type: {type(request).__name__}."
            )
        res = self._transport.request(
            method="GET",
            url=url,
            operation=Operation.PRODUCTS_SEARCH,
            auth=AuthMode.QUERY,
            params=request.to_payload(),
        )
        return res.parse_model(ProductBatch).model_copy(
            update={"response_datetime": res.response_datetime}
        )

    def get_info(self, product_ids: list[int]) -> ProductInfo:
        if not product_ids:
            raise ValueError("product_ids must not be empty.")
        validated_ids = [
            require_positive_int(pid, name="product_id") for pid in product_ids
        ]
        res = self._transport.request(
            method="POST",
            url=urls.PRODUCTS_INFO,
            operation=Operation.PRODUCTS_GET_INFO,
            auth=AuthMode.QUERY,
            json_body=validated_ids,
        )
        return res.parse_model(ProductInfo)

    def get_config(self) -> dict[str, Any]:
        res = self._transport.request(
            method="GET",
            url=urls.PRODUCT_SEARCH_DICTIONARY,
            operation=Operation.PRODUCTS_GET_CONFIG,
            auth=AuthMode.QUERY,
        )
        return res.parse_dict()

    def get_underlyings(self, request: UnderlyingsRequest) -> list[Underlying]:
        url = (
            urls.FUTURES_UNDERLYINGS
            if request.future_exchange_id is not None
            else urls.OPTIONS_UNDERLYINGS
        )
        res = self._transport.request(
            method="GET",
            url=url,
            operation=Operation.PRODUCTS_GET_UNDERLYINGS,
            auth=AuthMode.QUERY,
            params=request.to_payload(),
        )
        return res.parse_adapter(_UNDERLYING_LIST)
