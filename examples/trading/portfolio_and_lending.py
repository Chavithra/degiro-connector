from datetime import date, timedelta
import os

from degiro_connector.trading import (
    Credentials,
    READ_ONLY,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.models.portfolio import (
    Period,
    PortfolioReturnRequest,
    PortfolioValueRequest,
)
from degiro_connector.trading.models.transaction import HistoryRequest


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET"),
    )
    today = date.today()

    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
        values = client.portfolio.get_value(PortfolioValueRequest(period=Period.YTD))
        returns = client.portfolio.get_return(PortfolioReturnRequest(period=Period.YTD))
        print(f"Value points: {len(values)}, Return points: {len(returns)}")

        transactions = client.portfolio.get_transactions_history(
            HistoryRequest(from_date=today - timedelta(days=30), to_date=today)
        )
        print(f"Transactions: {len(transactions.data)}")

        lending_status = client.securities_lending.get_status()
        report_date = client.securities_lending.get_report_date()
        snapshot = client.securities_lending.get_report_snapshot(
            date=report_date.data.date
        )
        print("Securities lending:", lending_status.data.status)
        print("Snapshot entries:", len(snapshot.data))


if __name__ == "__main__":
    main()
