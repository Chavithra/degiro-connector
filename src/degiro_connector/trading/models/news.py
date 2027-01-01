from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from degiro_connector.core.models.base import DeGiroModel


class NewsRequest(DeGiroModel):
    isin: str
    limit: int = Field(default=10, gt=0)
    offset: int = Field(default=0, ge=0)
    languages: str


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


class NewsBatch(BaseModel):
    items: list[NewsItem] = Field(default_factory=list)
    offset: int
    total: int


class BatchWrapper(BaseModel):
    data: NewsBatch


class PreviewRequest(DeGiroModel):
    limit: int = Field(default=20, gt=0)
    category: str | None = Field(default=None)


class TopNewsPreview(BaseModel):
    offset: int
    items: list[dict[str, Any]]
    total: int


class PreviewWrapper(BaseModel):
    data: TopNewsPreview


class LatestRequest(DeGiroModel):
    languages: str
    limit: int = Field(gt=0)
    offset: int = Field(ge=0)


class LatestNews(BaseModel):
    offset: int
    items: list[dict[str, Any]]
    total: int


class LatestWrapper(BaseModel):
    data: LatestNews
