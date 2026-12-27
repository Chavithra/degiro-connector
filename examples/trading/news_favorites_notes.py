from datetime import datetime, timedelta, timezone
import os

from degiro_connector.trading import (
    Credentials,
    Operation,
    READ_ONLY,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.models.agenda import AgendaRequest, CalendarType
from degiro_connector.trading.models.news import LatestRequest, NewsRequest
from degiro_connector.trading.models.note import NoteAddRequest, NoteEditRequest


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET"),
    )
    now = datetime.now(timezone.utc)
    allowed = READ_ONLY | {
        Operation.FAVORITES_CREATE,
        Operation.FAVORITES_RENAME,
        Operation.FAVORITES_MOVE,
        Operation.FAVORITES_ADD_PRODUCT,
        Operation.FAVORITES_REMOVE_PRODUCT,
        Operation.FAVORITES_DELETE,
        Operation.NOTES_CREATE,
        Operation.NOTES_EDIT,
        Operation.NOTES_DELETE,
    }

    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=allowed,
        )
        # News & agenda
        agenda = client.news.get_agenda(
            AgendaRequest(
                calendar_type=CalendarType.DIVIDEND_CALENDAR,
                start_date=now - timedelta(days=30),
                end_date=now,
                limit=10,
            )
        )
        latest = client.news.get_latest(
            LatestRequest(languages="en", limit=5, offset=0)
        )
        by_company = client.news.get_by_company(
            NewsRequest(isin="US0378331005", languages="en", limit=5)
        )
        preview = client.news.get_top_preview()
        print(
            "Agenda:",
            agenda.total,
            "Latest:",
            latest.total,
            "Company:",
            by_company.total,
            "Preview:",
            preview.total,
        )

        # Favorites CRUD
        list_id = client.favorites.create("Example Watchlist")
        client.favorites.rename(list_id, "Renamed Watchlist")
        client.favorites.move(list_id, 0)
        client.favorites.add_product(list_id, 331868)
        client.favorites.remove_product(list_id, 331868)
        client.favorites.delete(list_id)

        # Notes CRUD
        created = client.notes.create(
            NoteAddRequest(product_id=331868, text="Initial note")
        )
        if created.id is not None:
            client.notes.edit(
                NoteEditRequest(note_id=created.id, text="Updated note")
            )
            notes = client.notes.get(331868)
            print("Notes count:", len(notes.data))
            client.notes.delete(created.id)


if __name__ == "__main__":
    main()
