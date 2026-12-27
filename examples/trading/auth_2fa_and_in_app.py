from functools import partial
import os

from degiro_connector.core.exceptions import (
    InAppApprovalPendingError,
    InAppApprovalRequiredError,
    TwoFactorRequiredError,
)
from degiro_connector.trading import (
    Credentials,
    TradingClient,
    authenticate,
    build_http_session,
    logout,
)


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
    )

    with build_http_session() as http_session:
        login = partial(authenticate, http_session=http_session, request_timeout=30.0)
        try:
            trading_session = login(credentials)
        except TwoFactorRequiredError:
            code = input("6-digit OTP: ").strip()
            trading_session = login(
                credentials.model_copy(update={"one_time_password": code})
            )
        except InAppApprovalRequiredError as err:
            input("Approve the login in the DEGIRO app, then press Enter...")
            try:
                trading_session = login(
                    credentials.model_copy(update={"in_app_token": err.in_app_token})
                )
            except InAppApprovalPendingError:
                print("Approval still pending; retry polling after approving.")
                return

        client = TradingClient(
            trading_session=trading_session,
            http_session=http_session,
        )
        details = client.account.get_client_details()
        print("Logged in as:", details.get("data", {}).get("username"))

        logged_out = logout(trading_session, http_session=http_session)
        print("Logged out:", logged_out)


if __name__ == "__main__":
    main()
