import os

from degiro_connector.core.exceptions import (
    DeGiroError,
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.trading import Credentials, TradingClient, build_http_session
from degiro_connector.trading.models.account import UpdateOption, UpdateRequest
from degiro_connector.trading.models.product_search import LookupRequest


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET") or None,
    )

    try:
        with build_http_session() as http_session:
            client = TradingClient.from_credentials(
                credentials,
                http_session=http_session,
            )
            batch = client.products.search(LookupRequest(search_text="AAPL", limit=5))
            print(f"Found {len(batch.products or [])} products")

            snapshot = client.account.get_update(
                [
                    UpdateRequest(option=UpdateOption.PORTFOLIO),
                    UpdateRequest(option=UpdateOption.TOTAL_PORTFOLIO),
                ]
            )
            if snapshot.portfolio is not None:
                print(f"Portfolio rows: {len(snapshot.portfolio.items)}")
    except SessionExpiredError:
        print("Session expired; re-authenticate and build a new client.")
    except DeGiroHTTPError as err:
        print(f"HTTP {err.status_code} for {err.url}: {err.response_text}")
    except DeGiroValidationError as err:
        print(f"Validation failed: {err.cause}")
    except DeGiroTransportError as err:
        print(f"Network error: {err.cause}")
    except DeGiroError as err:
        print(f"DEGIRO error: {err}")


if __name__ == "__main__":
    main()
