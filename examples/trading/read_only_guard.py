import os

from degiro_connector.core.exceptions import OperationNotAllowedError
from degiro_connector.trading import (
    Credentials,
    Operation,
    READ_ONLY,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.models.order import Action, LimitOrder, TimeType
from degiro_connector.trading.operations import ORDER_CHECK_OPERATIONS


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET"),
    )

    order = LimitOrder(
        buy_sell=Action.BUY,
        price=150.0,
        product_id=331868,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
    )

    # 1. Read-only mode allows POST products.get_info, blocks writes before HTTP.
    with build_http_session() as http_session:
        read_client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY,
        )
        info = read_client.products.get_info([331868])
        print("Read-only product info:", list(info.data.keys()))
        try:
            from degiro_connector.trading.models.order import bind_checked_order

            read_client.orders.confirm(
                bind_checked_order("fake-confirmation-id", order)
            )
        except OperationNotAllowedError as err:
            print(f"Blocked as expected: {err.operation} ({err.url})")

    # 2. Compose presets with standard set operators (|, -).
    with build_http_session() as http_session:
        session_client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY | ORDER_CHECK_OPERATIONS,
        )
        check = session_client.orders.check(order)
        print("Order check id:", check.confirmation_id)

    # 3. Minimal allowlist with explicit Operation members.
    _ = READ_ONLY | {Operation.NOTES_CREATE, Operation.NOTES_EDIT}


if __name__ == "__main__":
    main()
