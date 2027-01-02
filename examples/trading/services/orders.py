from datetime import date, timedelta
import os

from degiro_connector.trading import (
    READ_ONLY,
    Credentials,
    TradingClient,
    build_http_session,
)
from degiro_connector.trading.operations import ORDER_CHECK_OPERATIONS
from degiro_connector.trading.models.order import (
    Action,
    HistoryRequest,
    LimitOrder,
    MarketOrder,
    StopLimitOrder,
    StopLossOrder,
    TimeType,
)


def main() -> None:
    credentials = Credentials(
        username=os.environ["DEGIRO_USERNAME"],
        password=os.environ["DEGIRO_PASSWORD"],
        totp_secret_key=os.environ.get("DEGIRO_TOTP_SECRET") or None,
    )

    # All four typed OrderRequest variants:
    limit_order = LimitOrder(
        buy_sell=Action.BUY,
        price=150.0,
        product_id=331868,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    _ = MarketOrder(
        buy_sell=Action.BUY,
        product_id=331868,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    _ = StopLimitOrder(
        buy_sell=Action.SELL,
        price=140.0,
        stop_price=142.0,
        product_id=331868,
        size=1,
        time_type=TimeType.GOOD_TILL_CANCELED,
    )
    _ = StopLossOrder(
        buy_sell=Action.SELL,
        stop_price=135.0,
        product_id=331868,
        size=1,
        time_type=TimeType.GOOD_TILL_CANCELED,
    )

    today = date.today()
    with build_http_session() as http_session:
        client = TradingClient.from_credentials(
            credentials,
            http_session=http_session,
            allowed_operations=READ_ONLY | ORDER_CHECK_OPERATIONS,
        )
        check = client.orders.check(limit_order)
        print("Checked order:", check.confirmation_id, check.transaction_fee)

        # WARNING: Uncommenting below executes REAL financial orders.
        # Import TRADE_OPERATIONS from degiro_connector.trading.operations and
        # add it to allowed_operations only when ready:
        # confirmed = client.orders.confirm(check.checked_order)
        # client.orders.update(
        #     confirmed.order_id,
        #     limit_order.model_copy(update={"price": 149.0}),
        # )
        # client.orders.delete(confirmed.order_id)

        history = client.orders.get_history(
            HistoryRequest(from_date=today - timedelta(days=30), to_date=today)
        )
        print(f"Order history entries: {len(history.data)}")


if __name__ == "__main__":
    main()
