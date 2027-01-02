import os

from degiro_connector.trading import (
    Credentials,
    READ_ONLY,
    TradingClient,
    build_http_session,
)


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET") or None,
    )

    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
        lending_status = client.securities_lending.get_status()
        report_date = client.securities_lending.get_report_date()
        snapshot = client.securities_lending.get_report_snapshot(
            date=report_date.data.date
        )
        print("Securities lending:", lending_status.data.status)
        print("Report date:", report_date.data.date)
        print("Snapshot entries:", len(snapshot.data))


if __name__ == "__main__":
    main()
