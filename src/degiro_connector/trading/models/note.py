from datetime import datetime

from pydantic import BaseModel, Field

from degiro_connector.core.models.base import DeGiroModel


class NoteItem(DeGiroModel):
    id: int | None = Field(default=None)
    product_id: int | None = Field(default=None)
    text: str | None = Field(default=None)
    stamp_created: datetime | None = Field(default=None)
    stamp_modified: datetime | None = Field(default=None)


class NoteBatch(BaseModel):
    data: list[NoteItem] = Field(default_factory=list)


class NoteAddRequest(DeGiroModel):
    product_id: int
    text: str


class NoteAddResponse(BaseModel):
    data: NoteItem


class NoteEditRequest(DeGiroModel):
    note_id: int
    text: str


class NoteEditResponse(BaseModel):
    data: NoteItem
