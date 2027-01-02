import os

from degiro_connector.core.exceptions import OperationNotAllowedError
from degiro_connector.trading import (
    Credentials,
    Operation,
    READ_ONLY,
    TradingClient,
    authenticate,
    build_http_session,
    logout,
)
from degiro_connector.trading.models.order import (
    Action,
    LimitOrder,
    TimeType,
    bind_checked_order,
)
from degiro_connector.trading.operations import ORDER_CHECK_OPERATIONS


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET") or None,
    )

    order = LimitOrder(
        buy_sell=Action.BUY,
        price=150.0,
        product_id=331868,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
    )

    # Authenticate once and reuse the session across clients with different allowlists.
    with build_http_session() as http_session:
        session = authenticate(credentials, http_session=http_session)
        try:
            # 1. Read-only mode allows POST products.get_info, blocks writes locally.
            read_client = TradingClient(
                trading_session=session,
                http_session=http_session,
                allowed_operations=READ_ONLY,
            )
            info = read_client.products.get_info([331868])
            print("Read-only product info:", list(info.data.keys()))
            try:
                read_client.orders.confirm(
                    bind_checked_order("fake-confirmation-id", order)
                )
            except OperationNotAllowedError as err:
                print(f"Blocked as expected: {err.operation} ({err.url})")

            # 2. Compose presets with standard set operators (|, -).
            check_client = TradingClient(
                trading_session=session,
                http_session=http_session,
                allowed_operations=READ_ONLY | ORDER_CHECK_OPERATIONS,
            )
            check = check_client.orders.check(order)
            print("Order check id:", check.confirmation_id)
        finally:
            logout(session, http_session=http_session)

    # 3. Minimal allowlist with explicit Operation members.
    _ = READ_ONLY | {Operation.NOTES_CREATE, Operation.NOTES_EDIT}


if __name__ == "__main__":
    main()
