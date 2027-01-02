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
    isin = "US0378331005"  # Apple

    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
        profile = client.company.get_profile(isin)
        ratios = client.company.get_ratios(isin)
        statements = client.company.get_financial_statements(isin)
        estimates = client.company.get_estimates_summaries(isin)
        print("Profile keys:", len(profile.data), "Ratios keys:", len(ratios.data))
        print("Statements currency:", statements.currency)
        print("Estimates currency:", estimates.currency)


if __name__ == "__main__":
    main()
