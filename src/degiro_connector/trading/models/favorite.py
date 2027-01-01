from pydantic import BaseModel, Field

from degiro_connector.core.models.base import DeGiroModel


class FavoriteName(DeGiroModel):
    name: str = Field(min_length=1)


class FavoriteId(BaseModel):
    data: int


class FavoritePosition(DeGiroModel):
    position: int
    list_id: int


class FavoriteItem(DeGiroModel):
    default: bool | None = Field(default=None)
    id: int
    is_default: bool | None = Field(default=None)
    name: str | None = Field(default=None)
    product_ids: list[int] = Field(default_factory=list)


class FavoriteBatch(BaseModel):
    data: list[FavoriteItem] = Field(default_factory=list)
