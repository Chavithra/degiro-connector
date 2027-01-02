from degiro_connector.core.http import require_positive_int
from degiro_connector.trading import urls
from degiro_connector.trading.models.favorite import (
    FavoriteBatch,
    FavoriteId,
    FavoriteName,
    FavoritePosition,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.transport import AuthMode, Transport


class FavoritesService:
    """Favorites lists. A failed write raises ``DeGiroError``, never returns False."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def get(self) -> FavoriteBatch:
        res = self._transport.request(
            method="GET",
            url=urls.FAVOURITES_LIST,
            operation=Operation.FAVORITES_GET,
            auth=AuthMode.QUERY,
        )
        return res.parse_model(FavoriteBatch)

    def create(self, name: str) -> int:
        res = self._transport.request(
            method="POST",
            url=urls.FAVOURITES_LIST,
            operation=Operation.FAVORITES_CREATE,
            auth=AuthMode.QUERY,
            json_body=FavoriteName(name=name).to_payload(),
        )
        return res.parse_model(FavoriteId).data

    def rename(self, list_id: int, name: str) -> bool:
        valid_id = require_positive_int(list_id, name="list_id")
        res = self._transport.request(
            method="PUT",
            url=f"{urls.FAVOURITES_LIST}/{valid_id}",
            operation=Operation.FAVORITES_RENAME,
            auth=AuthMode.QUERY,
            json_body=FavoriteName(name=name).to_payload(),
        )
        return res.is_success

    def move(self, list_id: int, position: int) -> bool:
        res = self._transport.request(
            method="PUT",
            url=f"{urls.FAVOURITES_LIST}/reorder",
            operation=Operation.FAVORITES_MOVE,
            auth=AuthMode.QUERY,
            json_body=FavoritePosition(list_id=list_id, position=position).to_payload(),
        )
        return res.is_success

    def delete(self, list_id: int) -> bool:
        valid_id = require_positive_int(list_id, name="list_id")
        res = self._transport.request(
            method="DELETE",
            url=f"{urls.FAVOURITES_LIST}/{valid_id}",
            operation=Operation.FAVORITES_DELETE,
            auth=AuthMode.QUERY,
        )
        return res.is_success

    def _change_product(
        self, method: str, operation: Operation, *, list_id: int, product_id: int
    ) -> bool:
        valid_list_id = require_positive_int(list_id, name="list_id")
        valid_product_id = require_positive_int(product_id, name="product_id")
        res = self._transport.request(
            method=method,
            url=f"{urls.FAVOURITES_LIST}/{valid_list_id}/products/{valid_product_id}",
            operation=operation,
            auth=AuthMode.QUERY,
        )
        return res.is_success

    def add_product(self, list_id: int, product_id: int) -> bool:
        return self._change_product(
            "PUT",
            Operation.FAVORITES_ADD_PRODUCT,
            list_id=list_id,
            product_id=product_id,
        )

    def remove_product(self, list_id: int, product_id: int) -> bool:
        return self._change_product(
            "DELETE",
            Operation.FAVORITES_REMOVE_PRODUCT,
            list_id=list_id,
            product_id=product_id,
        )
