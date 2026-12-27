from unittest.mock import Mock

import pytest

from degiro_connector.core.exceptions import (
    OperationNotAllowedError,
    SessionExpiredError,
)
from degiro_connector.trading import ManagedTradingClient, TradingClient, TradingSession
from degiro_connector.trading.models.order import Action, LimitOrder, TimeType
from degiro_connector.trading.operations import (
    ALL_OPERATIONS,
    ORDER_CHECK_OPERATIONS,
    READ_ONLY,
    READ_OPERATIONS,
    TRADE_OPERATIONS,
    WORKSPACE_WRITE_OPERATIONS,
    Operation,
)
from degiro_connector.trading.transport import AuthMode, GuardedTransport

pytestmark = pytest.mark.trading


def test_presets_partition_all_operations():
    groups = [
        READ_OPERATIONS,
        ORDER_CHECK_OPERATIONS,
        TRADE_OPERATIONS,
        WORKSPACE_WRITE_OPERATIONS,
    ]
    seen: set[Operation] = set()
    for group in groups:
        assert not (seen & group), f"Overlapping operations: {seen & group}"
        seen |= group
    assert seen == ALL_OPERATIONS == frozenset(Operation)
    assert len(ALL_OPERATIONS) == 42
    assert READ_ONLY == READ_OPERATIONS


def test_guarded_transport_blocks_disallowed_and_raw_calls():
    inner = Mock()
    expected = object()
    inner.request.return_value = expected
    guarded = GuardedTransport(inner, READ_ONLY)

    with pytest.raises(OperationNotAllowedError) as exc_info:
        guarded.request(
            "POST",
            "https://example.test/order",
            operation=Operation.ORDERS_CONFIRM,
        )
    assert exc_info.value.operation == Operation.ORDERS_CONFIRM.value
    inner.request.assert_not_called()

    with pytest.raises(OperationNotAllowedError) as raw_exc:
        guarded.request("GET", "https://example.test/raw", operation=None)
    assert raw_exc.value.operation is None
    inner.request.assert_not_called()

    # POST products.get_info is allowed under READ_ONLY and forwards args + return
    res = guarded.request(
        "POST",
        "https://example.test/products/info",
        operation=Operation.PRODUCTS_GET_INFO,
        params={"k": "v"},
        json_body=[1, 2],
    )
    assert res is expected
    inner.request.assert_called_once_with(
        "POST",
        "https://example.test/products/info",
        operation=Operation.PRODUCTS_GET_INFO,
        auth=AuthMode.QUERY,
        params={"k": "v"},
        json_body=[1, 2],
    )


def test_managed_client_does_not_retry_operation_not_allowed():
    reauth = Mock(return_value=TradingSession(session_id="NEW", int_account=1))
    client = ManagedTradingClient(
        trading_session=TradingSession(session_id="SID", int_account=1),
        reauthenticate=reauth,
        allowed_operations=READ_ONLY,
    )
    from degiro_connector.trading.models.order import bind_checked_order

    order = LimitOrder(
        buy_sell=Action.BUY,
        price=10.0,
        product_id=123,
        size=1,
        time_type=TimeType.GOOD_TILL_DAY,
    )
    with pytest.raises(OperationNotAllowedError):
        client.orders.confirm(bind_checked_order("cid", order))
    reauth.assert_not_called()
    client.close()


def test_trading_client_read_only_blocks_write(mocker):
    client = TradingClient(
        trading_session=TradingSession(session_id="SID", int_account=1),
        allowed_operations=READ_ONLY,
    )
    req = mocker.patch("requests.Session.request")
    with pytest.raises(OperationNotAllowedError):
        client.orders.delete("ord-1")
    req.assert_not_called()

    # Guard allows SessionExpiredError from inner transport to propagate
    inner = Mock()
    inner.request.side_effect = SessionExpiredError("expired", status_code=401)
    guarded = GuardedTransport(inner, READ_ONLY)
    with pytest.raises(SessionExpiredError):
        guarded.request(
            "GET",
            "https://example.test/config",
            operation=Operation.ACCOUNT_GET_CONFIG,
        )
    guarded.close()
    inner.close.assert_called_once_with()
    client.close()
