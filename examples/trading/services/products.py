import os

from degiro_connector.trading import (
    Credentials,
    READ_ONLY,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.models.product_search import (
    BondsRequest,
    ETFsRequest,
    FundsRequest,
    FuturesRequest,
    LeveragedsRequest,
    LookupRequest,
    OptionsRequest,
    StocksRequest,
    UnderlyingsRequest,
    WarrantsRequest,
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
        # Product search across all supported request models
        lookup = client.products.search(LookupRequest(search_text="APPLE", limit=5))
        print("Lookup matches:", len(lookup.products or []))

        stocks = client.products.search(
            StocksRequest(
                search_text="AAPL",
                offset=0,
                limit=5,
                require_total=True,
            )
        )
        print("Stock matches:", stocks.total)

        etfs = client.products.search(
            ETFsRequest(
                search_text="Vanguard",
                offset=0,
                limit=5,
                require_total=True,
                sort_columns="name",
                sort_types="asc",
                popular_only=False,
                input_aggregate_types="",
                input_aggregate_values="",
            )
        )
        funds = client.products.search(
            FundsRequest(
                search_text="Vanguard",
                offset=0,
                limit=5,
                require_total=True,
                sort_columns="name",
                sort_types="asc",
            )
        )
        bonds = client.products.search(
            BondsRequest(
                search_text="",
                offset=0,
                limit=5,
                require_total=True,
                sort_columns="name",
                sort_types="asc",
                bond_issuer_type_id=0,
                bond_exchange_id=5002,
            )
        )
        leverageds = client.products.search(
            LeveragedsRequest(
                search_text="AAPL",
                offset=0,
                limit=5,
                require_total=True,
                sort_columns="name",
                sort_types="asc",
                popular_only=False,
                input_aggregate_types="",
                input_aggregate_values="",
            )
        )
        warrants = client.products.search(
            WarrantsRequest(
                search_text="AAPL",
                offset=0,
                limit=5,
                require_total=True,
                sort_columns="name",
                sort_types="asc",
            )
        )
        print(
            f"ETFs: {etfs.total}, Funds: {funds.total}, Bonds: {bonds.total}, "
            f"Leverageds: {leverageds.total}, Warrants: {warrants.total}"
        )

        # Underlyings (options & futures) + derivative search
        option_underlyings = client.products.get_underlyings(
            UnderlyingsRequest(option_exchange_id=1)
        )
        future_underlyings = client.products.get_underlyings(
            UnderlyingsRequest(future_exchange_id=1)
        )
        print(
            f"Option underlyings: {len(option_underlyings)}, "
            f"Future underlyings: {len(future_underlyings)}"
        )

        options = client.products.search(
            OptionsRequest(
                search_text="",
                offset=0,
                limit=5,
                require_total=True,
                sort_columns="expirationDate",
                sort_types="asc",
                option_exchange_id=1,
                underlying_isin="NL0010273215",  # ASML
                input_aggregate_types="",
                input_aggregate_values="",
            )
        )
        future_isin = (
            future_underlyings[0].isin
            if future_underlyings and future_underlyings[0].isin
            else "NL0000000107"
        )
        futures = client.products.search(
            FuturesRequest(
                search_text="",
                offset=0,
                limit=5,
                require_total=True,
                sort_columns="name",
                sort_types="asc",
                future_exchange_id=1,
                underlying_isin=future_isin,
            )
        )
        print(f"Options: {options.total}, Futures: {futures.total}")

        info = client.products.get_info([331868])
        print("Product info keys:", list(info.data.keys()))

        config = client.products.get_config()
        print("Product config keys:", len(config))


if __name__ == "__main__":
    main()
