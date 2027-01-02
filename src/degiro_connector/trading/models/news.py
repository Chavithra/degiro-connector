from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from degiro_connector.core.models.base import (
    DeGiroModel,
    DeGiroRequest,
    NonBlankStr,
    NonNegativeInt,
    PositiveInt,
)


class NewsRequest(DeGiroRequest):
    isin: NonBlankStr
    limit: PositiveInt = Field(default=10)
    offset: NonNegativeInt = Field(default=0)
    languages: NonBlankStr


class NewsItem(DeGiroModel):
    brief: str | None = Field(default=None)
    category: str | None = Field(default=None)
    content: str
    date: datetime
    html_content: bool
    id: str
    isins: list[str]
    language: str
    last_updated: datetime | None = Field(default=None)
    picture_url: str | None = Field(default=None)
    provider: str
    source: str
    title: str


class NewsBatch(DeGiroModel):
    items: list[NewsItem] = Field(default_factory=list)
    offset: int
    total: int


class BatchWrapper(BaseModel):
    data: NewsBatch


class PreviewRequest(DeGiroRequest):
    limit: PositiveInt = Field(default=20)
    category: str | None = Field(default=None)


class TopNewsPreview(DeGiroModel):
    offset: int
    items: list[dict[str, Any]]
    total: int


class PreviewWrapper(BaseModel):
    data: TopNewsPreview


class LatestRequest(DeGiroRequest):
    languages: NonBlankStr
    limit: PositiveInt
    offset: NonNegativeInt


class LatestNews(DeGiroModel):
    offset: int
    items: list[dict[str, Any]]
    total: int


class LatestWrapper(BaseModel):
    data: LatestNews
