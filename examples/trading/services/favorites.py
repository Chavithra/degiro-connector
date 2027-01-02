import os

from degiro_connector.trading import (
    Credentials,
    READ_ONLY,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.operations import WORKSPACE_WRITE_OPERATIONS


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET") or None,
    )
    # Use READ_ONLY | WORKSPACE_WRITE_OPERATIONS to enable the CRUD block below.
    _ = WORKSPACE_WRITE_OPERATIONS

    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
        favorites = client.favorites.get()
        print("Favorite lists:", len(favorites.data))

        # Uncomment with allowed_operations=READ_ONLY | WORKSPACE_WRITE_OPERATIONS
        # to create, modify, and delete favorite lists:
        # list_id = client.favorites.create("Example Watchlist")
        # client.favorites.rename(list_id, "Renamed Watchlist")
        # client.favorites.move(list_id, 0)
        # client.favorites.add_product(list_id, 331868)
        # client.favorites.remove_product(list_id, 331868)
        # client.favorites.delete(list_id)


if __name__ == "__main__":
    main()
