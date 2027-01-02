from datetime import datetime, timedelta, timezone
import os

from degiro_connector.trading import (
    Credentials,
    READ_ONLY,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.models.agenda import AgendaRequest, CalendarType
from degiro_connector.trading.models.news import LatestRequest, NewsRequest


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET") or None,
    )
    now = datetime.now(timezone.utc)

    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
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


if __name__ == "__main__":
    main()
