import os

from degiro_connector.trading import (
    Credentials,
    READ_ONLY,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.models.note import NoteAddRequest, NoteEditRequest
from degiro_connector.trading.operations import WORKSPACE_WRITE_OPERATIONS


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET") or None,
    )
    # Use READ_ONLY | WORKSPACE_WRITE_OPERATIONS to enable the CRUD block below.
    _ = WORKSPACE_WRITE_OPERATIONS

    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
        notes = client.notes.get(331868)
        print("Notes:", len(notes.data))

        # Uncomment with allowed_operations=READ_ONLY | WORKSPACE_WRITE_OPERATIONS
        # to create, edit, and delete product notes:
        # created = client.notes.create(
        #     NoteAddRequest(product_id=331868, text="Initial note")
        # )
        # if created.id is not None:
        #     client.notes.edit(
        #         NoteEditRequest(note_id=created.id, text="Updated note")
        #     )
        #     client.notes.delete(created.id)
        _ = (NoteAddRequest, NoteEditRequest)


if __name__ == "__main__":
    main()
