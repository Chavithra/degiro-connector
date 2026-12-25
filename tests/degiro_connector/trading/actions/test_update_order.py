import json

import pytest
import requests

from degiro_connector.trading.models.order import (
    Action,
    Order,
    OrderType,
    TimeType,
)


def build_order(**kwargs) -> Order:
    return Order(
        buy_sell=Action.BUY,
        order_type=OrderType.LIMIT,
        price=10,
        product_id=71981,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
        **kwargs,
    )


ORDER_PAYLOAD = {
    "buySell": "BUY",
    "orderType": 0,
    "price": 10.0,
    "productId": 71981,
    "size": 1.0,
    "timeType": 1,
}


@pytest.mark.trading
def test_update_order(mocker, trading):
    # MOCK
    response = requests.Response()
    response.status_code = 200
    response._content = b""
    send = mocker.patch.object(requests.Session, "send", return_value=response)
    trading.connection_storage.session_id = "MOCKING-SESSION"

    # FETCH DATA
    result = trading.update_order(order=build_order(id="MOCKING-ORDER-ID"))

    # CHECK REQUEST
    request = send.call_args.args[0]
    assert request.method == "PUT"
    assert "/order/MOCKING-ORDER-ID;jsessionid=MOCKING-SESSION" in request.url
    assert json.loads(request.body) == ORDER_PAYLOAD

    # CHECK DATA
    assert result is True
