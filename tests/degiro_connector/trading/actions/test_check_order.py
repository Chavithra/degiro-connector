import json

import pytest
import requests

from degiro_connector.trading.models.order import (
    Action,
    CheckingResponse,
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
def test_check_order(mocker, trading):
    # MOCK
    content = {
        "data": {
            "confirmationId": "MOCKING-CONFIRMATION-ID",
            "freeSpaceNew": 1.23,
            "transactionFees": [{"id": 3, "amount": 1.23, "currency": "EUR"}],
        }
    }
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(content).encode()
    send = mocker.patch.object(requests.Session, "send", return_value=response)
    trading.connection_storage.session_id = "MOCKING-SESSION"

    # FETCH DATA
    checking_response = trading.check_order(order=build_order())

    # CHECK REQUEST
    request = send.call_args.args[0]
    assert request.method == "POST"
    assert "/checkOrder;jsessionid=MOCKING-SESSION" in request.url
    assert json.loads(request.body) == ORDER_PAYLOAD

    # CHECK DATA
    assert isinstance(checking_response, CheckingResponse)
    assert checking_response.confirmation_id == "MOCKING-CONFIRMATION-ID"
    assert checking_response.free_space_new == 1.23
    assert checking_response.transaction_fees == content["data"]["transactionFees"]
