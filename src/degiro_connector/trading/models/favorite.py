from pydantic import BaseModel, Field

from degiro_connector.core.models.base import (
    DeGiroModel,
    DeGiroRequest,
    ListOrNull,
    NonBlankStr,
    NonNegativeInt,
    PositiveInt,
)


class FavoriteName(DeGiroRequest):
    name: NonBlankStr


class FavoriteId(BaseModel):
    data: int


class FavoritePosition(DeGiroRequest):
    position: NonNegativeInt
    list_id: PositiveInt


class FavoriteItem(DeGiroModel):
    default: bool | None = Field(default=None)
    id: int
    is_default: bool | None = Field(default=None)
    name: str | None = Field(default=None)
    product_ids: list[int] = Field(default_factory=list)


class FavoriteBatch(DeGiroModel):
    data: ListOrNull[FavoriteItem] = Field(default_factory=list)
