import os

from degiro_connector.trading import (
    Credentials,
    TradingClient,
    authenticate,
    build_http_session,
    remember_device,
)


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
    )

    # 1. Right after an in-app-approved login, call remember_device on the SAME session.
    with build_http_session() as http_session:
        trading_session = authenticate(credentials, http_session=http_session)
        device = remember_device(http_session)
        # Store `device` as a secret (~30-day TTL).
        print("Remembered device id:", device.device_id)
        _ = TradingClient(
            trading_session=trading_session,
            http_session=http_session,
        )

    # 2. On later logins, pass `device=` to skip in-app approval until tokens expire.
    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            device=device,
            http_session=http_session,
        )
        info = client.products.get_info([331868])
        print("Loaded products:", list(info.data.keys()))


if __name__ == "__main__":
    main()
