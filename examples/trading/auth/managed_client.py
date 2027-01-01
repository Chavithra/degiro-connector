import os

from degiro_connector.trading import (
    Credentials,
    ManagedTradingClient,
    build_http_session,
)
from degiro_connector.trading.models.account import UpdateOption, UpdateRequest


def main() -> None:
    # Unattended TOTP bot: re-authenticates and retries once on SessionExpiredError.
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ["DEGIRO_TOTP_SECRET"],
    )

    with build_http_session() as http_session:
        client = ManagedTradingClient.from_credentials(
            credentials,
            http_session=http_session,
        )
        snapshot = client.account.get_update(
            [UpdateRequest(option=UpdateOption.PORTFOLIO)]
        )
        if snapshot.portfolio is not None:
            print(f"Portfolio rows: {len(snapshot.portfolio.items)}")


if __name__ == "__main__":
    main()
