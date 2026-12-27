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
        res = self._transport.request(
            method="PUT",
            url=f"{urls.FAVOURITES_LIST}/{list_id}",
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
        res = self._transport.request(
            method="DELETE",
            url=f"{urls.FAVOURITES_LIST}/{list_id}",
            operation=Operation.FAVORITES_DELETE,
            auth=AuthMode.QUERY,
        )
        return res.is_success

    def add_product(self, list_id: int, product_id: int) -> bool:
        res = self._transport.request(
            method="PUT",
            url=f"{urls.FAVOURITES_LIST}/{list_id}/products/{product_id}",
            operation=Operation.FAVORITES_ADD_PRODUCT,
            auth=AuthMode.QUERY,
        )
        return res.is_success

    def remove_product(self, list_id: int, product_id: int) -> bool:
        res = self._transport.request(
            method="DELETE",
            url=f"{urls.FAVOURITES_LIST}/{list_id}/products/{product_id}",
            operation=Operation.FAVORITES_REMOVE_PRODUCT,
            auth=AuthMode.QUERY,
        )
        return res.is_success
