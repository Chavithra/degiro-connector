from datetime import date, timedelta
import os

from degiro_connector.trading import (
    Credentials,
    READ_ONLY,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.models.account import (
    Format,
    OverviewRequest,
    ReportRequest,
    UpdateOption,
    UpdateRequest,
)


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET"),
    )
    today = date.today()
    month_ago = today - timedelta(days=30)

    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
        config = client.account.get_config()
        details = client.account.get_client_details()
        info = client.account.get_info()
        print("Config keys:", len(config), "Details keys:", len(details))
        print("Account info keys:", len(info))

        overview = client.account.get_overview(
            OverviewRequest(from_date=month_ago, to_date=today)
        )
        print("Cash movements:", len(overview.cash_movements or []))

        report_req = ReportRequest(
            country="FR",
            lang="fr",
            format=Format.CSV,
            from_date=month_ago,
            to_date=today,
        )
        account_report = client.account.get_account_report(report_req)
        position_report = client.account.get_position_report(report_req)
        print("Account CSV bytes:", len(account_report.content))
        print("Position CSV bytes:", len(position_report.content))

        payments = client.account.get_upcoming_payments()
        print("Upcoming payment:", payments.product, payments.amount)

        snapshot = client.account.get_update(
            [
                UpdateRequest(option=UpdateOption.PORTFOLIO, last_updated=0),
                UpdateRequest(option=UpdateOption.ORDERS, last_updated=0),
                UpdateRequest(option=UpdateOption.TOTAL_PORTFOLIO, last_updated=0),
            ]
        )
        if snapshot.portfolio is not None:
            cursor = snapshot.portfolio.last_updated
            delta = client.account.get_update(
                [UpdateRequest(option=UpdateOption.PORTFOLIO, last_updated=cursor)]
            )
            count = len(delta.portfolio.items) if delta.portfolio else 0
            print("Portfolio delta rows:", count)


if __name__ == "__main__":
    main()
