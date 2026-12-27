import os

from degiro_connector.trading import (
    Credentials,
    READ_ONLY,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.models.product_search import (
    LookupRequest,
    StocksRequest,
    UnderlyingsRequest,
)


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET"),
    )
    isin = "US0378331005"  # Apple

    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
        lookup = client.products.search(LookupRequest(search_text="APPLE", limit=5))
        print("Lookup matches:", lookup.total)

        stocks = client.products.search(
            StocksRequest(
                search_text="AAPL",
                offset=0,
                limit=5,
                require_total=True,
            )
        )
        print("Stock matches:", stocks.total)

        info = client.products.get_info([331868])
        print("Product info keys:", list(info.data.keys()))

        config = client.products.get_config()
        print("Product config keys:", list(config.keys()))

        underlyings = client.products.get_underlyings(
            UnderlyingsRequest(option_exchange_id=1)
        )
        print("Underlyings count:", len(underlyings))

        profile = client.company.get_profile(isin)
        ratios = client.company.get_ratios(isin)
        statements = client.company.get_financial_statements(isin)
        estimates = client.company.get_estimates_summaries(isin)
        print("Profile keys:", len(profile.data), "Ratios keys:", len(ratios.data))
        print("Statements currency:", statements.currency)
        print("Estimates currency:", estimates.currency)


if __name__ == "__main__":
    main()
