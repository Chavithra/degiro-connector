import os

from degiro_connector.trading import TradingClient, TradingSession, build_http_session
from degiro_connector.trading.models.product_search import LookupRequest


def main() -> None:
    trading_session = TradingSession(
        session_id=os.environ["DEGIRO_SESSION_ID"],
        int_account=int(os.environ["DEGIRO_INT_ACCOUNT"]),
    )

    with build_http_session() as http_session:
        client = TradingClient(
            trading_session=trading_session,
            http_session=http_session,
            request_timeout=30.0,
        )
        products = client.products.search(LookupRequest(search_text="AAPL", limit=3))
        print(f"Found {len(products.products or [])} matching products")


if __name__ == "__main__":
    main()
