import re

from degiro_connector.core.http import require_positive_int
from degiro_connector.trading import urls
from degiro_connector.trading.models.note import (
    NoteAddRequest,
    NoteAddResponse,
    NoteBatch,
    NoteEditRequest,
    NoteEditResponse,
    NoteItem,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.transport import AuthMode, Transport


class NotesService:
    """Product notes. A failed write raises ``DeGiroError``, never returns False."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def get(self, product_id: int | str) -> NoteBatch:
        if isinstance(product_id, str) and re.fullmatch("[0-9]+", product_id):
            product_id = int(product_id)
        param = str(require_positive_int(product_id, name="product_id"))
        res = self._transport.request(
            method="GET",
            url=urls.NOTES_LIST,
            operation=Operation.NOTES_GET,
            auth=AuthMode.QUERY,
            params={"productId": param},
        )
        return res.parse_model(NoteBatch)

    def create(self, note: NoteAddRequest) -> NoteItem:
        res = self._transport.request(
            method="POST",
            url=urls.NOTES_LIST,
            operation=Operation.NOTES_CREATE,
            auth=AuthMode.QUERY,
            json_body=note.to_payload(),
        )
        return res.parse_model(NoteAddResponse).data

    def edit(self, note: NoteEditRequest) -> NoteItem:
        res = self._transport.request(
            method="PUT",
            url=f"{urls.NOTES_LIST}/{note.note_id}",
            operation=Operation.NOTES_EDIT,
            auth=AuthMode.QUERY,
            json_body=note.to_payload(exclude={"note_id"}),
        )
        return res.parse_model(NoteEditResponse).data

    def delete(self, note_id: int) -> bool:
        valid_id = require_positive_int(note_id, name="note_id")
        res = self._transport.request(
            method="DELETE",
            url=f"{urls.NOTES_LIST}/{valid_id}",
            operation=Operation.NOTES_DELETE,
            auth=AuthMode.QUERY,
        )
        return res.is_success
