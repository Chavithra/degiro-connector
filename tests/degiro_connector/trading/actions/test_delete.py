import pytest
import requests


@pytest.mark.trading
def test_delete_order(mocker, trading):
    # MOCK
    response = requests.Response()
    response.status_code = 200
    response._content = b""
    send = mocker.patch.object(requests.Session, "send", return_value=response)
    trading.connection_storage.session_id = "MOCKING-SESSION"

    # FETCH DATA
    result = trading.delete_order(order_id="MOCKING-ORDER-ID")

    # CHECK REQUEST
    request = send.call_args.args[0]
    assert request.method == "DELETE"
    assert "/order/MOCKING-ORDER-ID;jsessionid=MOCKING-SESSION" in request.url

    # CHECK DATA
    assert result is True
