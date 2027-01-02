from unittest.mock import Mock

from pydantic import ValidationError
import pytest
import requests

from degiro_connector.core.exceptions import (
    OperationNotAllowedError,
    SessionExpiredError,
)
from degiro_connector.trading import (
    ManagedTradingClient,
    TradingClient,
    TradingSession,
    urls,
)
from degiro_connector.trading.managed_client import RetryingTransport
from degiro_connector.trading.models.account import UpdateRequest
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.note import NoteAddRequest
from degiro_connector.trading.models.order import (
    Action,
    HistoryRequest as OrdersHistoryRequest,
    LimitOrder,
    MarketOrder,
    StopLimitOrder,
    StopLossOrder,
    TimeType,
    bind_checked_order,
)
from degiro_connector.trading.models.product_search import LookupRequest
from degiro_connector.trading.operations import (
    ALL_OPERATIONS,
    ORDER_CHECK_OPERATIONS,
    READ_ONLY,
    READ_OPERATIONS,
    TRADE_OPERATIONS,
    WORKSPACE_WRITE_OPERATIONS,
    Operation,
)
from degiro_connector.trading.transport import (
    AuthMode,
    GuardedTransport,
    TradingTransport,
)

pytestmark = pytest.mark.trading


def _response(status_code: int, content: bytes = b"") -> requests.Response:
    response = requests.Response()
    response.status_code = status_code
    response._content = content
    return response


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
        urls.PRODUCTS_INFO,
        operation=Operation.PRODUCTS_GET_INFO,
        params={"k": "v"},
        json_body=[1, 2],
    )
    assert res is expected
    inner.request.assert_called_once_with(
        "POST",
        urls.PRODUCTS_INFO,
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


_ORDER = {"buy_sell": "BUY", "product_id": 1, "size": 1, "time_type": 1}


@pytest.mark.parametrize(
    ("model_cls", "payload"),
    [
        (MarketOrder, {**_ORDER, "price": 10}),
        (StopLossOrder, {**_ORDER, "stop_price": 9, "price": 10}),
        (
            OrdersHistoryRequest,
            {"from_date": "2026-01-01", "to_date": "2026-01-02", "x": 1},
        ),
        (LookupRequest, {"search_text": "AAPL", "limitt": 1}),
        (UpdateRequest, {"option": "orders", "last_updatedd": 5}),
        (NoteAddRequest, {"product_id": 1, "text": "t", "x": 1}),
    ],
)
def test_request_models_reject_unknown_fields(model_cls, payload):
    with pytest.raises(ValidationError, match="extra_forbidden"):
        model_cls.model_validate(payload)


def test_managed_client_from_credentials_enforces_allowlist(mocker):
    session = Mock(spec=requests.Session)
    session.headers = {}
    mocker.patch(
        "degiro_connector.trading.managed_client._authenticate_with_session",
        return_value=(TradingSession("SID", 1), session, False),
    )
    client = ManagedTradingClient.from_credentials(
        Credentials(username="u", password="p"),
        allowed_operations=READ_ONLY,
    )

    with pytest.raises(OperationNotAllowedError):
        client.orders.delete("ord-1")
    session.request.assert_not_called()


def test_retry_after_expiry_resends_the_same_request():
    http_session = Mock(spec=requests.Session, headers={})
    http_session.request.side_effect = [_response(401), _response(200)]
    retrying = RetryingTransport(
        TradingTransport(TradingSession("OLD", 1), http_session=http_session),
        reauthenticate=lambda: TradingSession("NEW", 1),
    )

    response = retrying.request(
        "POST",
        "https://example.test/x",
        operation=Operation.PRODUCTS_GET_INFO,
        auth=AuthMode.SESSION_QUERY,
        params={"k": "v"},
        json_body=[1],
    )
    assert response.status_code == 200
    first, second = (c.kwargs for c in http_session.request.call_args_list)
    assert first["params"] == {"k": "v", "sessionId": "OLD"}
    assert second == {**first, "params": {"k": "v", "sessionId": "NEW"}}


@pytest.mark.parametrize(
    "order",
    [
        MarketOrder(
            buy_sell=Action.BUY,
            product_id=1,
            size=1,
            time_type=TimeType.GOOD_TILL_DAY,
        ),
        StopLimitOrder(
            buy_sell=Action.BUY,
            product_id=1,
            size=1,
            time_type=TimeType.GOOD_TILL_DAY,
            price=5,
            stop_price=4,
        ),
        StopLossOrder(
            buy_sell=Action.BUY,
            product_id=1,
            size=1,
            time_type=TimeType.GOOD_TILL_DAY,
            stop_price=4,
        ),
    ],
)
def test_checked_order_keeps_every_field_of_the_original(order):
    checked = bind_checked_order("C-1", order)
    assert checked.confirmation_id == "C-1"
    assert checked.to_payload() == order.to_payload()


@pytest.mark.parametrize(
    "operations",
    [
        Operation.ACCOUNT_GET_INFO,
        "account.get_info",
        b"account.get_info",
        ["account.get_info"],
        [Operation.ACCOUNT_GET_INFO, None],
    ],
    ids=["bare-operation", "str", "bytes", "list-of-str", "list-with-none"],
)
@pytest.mark.parametrize(
    "build",
    [
        lambda ops: GuardedTransport(Mock(), ops),
        lambda ops: RetryingTransport(
            Mock(), reauthenticate=Mock(), retry_operations=ops
        ),
        lambda ops: TradingClient(TradingSession("SID", 1), allowed_operations=ops),
    ],
    ids=["guard", "retry", "client"],
)
def test_operation_collections_reject_anything_but_operations(build, operations):
    with pytest.raises(TypeError, match="collection of Operation"):
        build(operations)


def test_guard_allowlist_cannot_be_replaced():
    guarded = GuardedTransport(Mock(), [Operation.ACCOUNT_GET_INFO])
    assert guarded.allowed_operations == {Operation.ACCOUNT_GET_INFO}
    with pytest.raises(AttributeError):
        guarded.allowed_operations = ALL_OPERATIONS


def test_guard_blocks_operation_given_as_a_string():
    inner = Mock()
    guarded = GuardedTransport(inner, READ_ONLY)
    with pytest.raises(OperationNotAllowedError) as exc_info:
        guarded.request("GET", urls.CONFIG, operation="account.get_config")
    assert exc_info.value.operation == "account.get_config"
    inner.request.assert_not_called()


@pytest.mark.parametrize(
    ("method", "url", "operation"),
    [
        ("DELETE", f"{urls.ORDER_DELETE}/123", Operation.ACCOUNT_GET_INFO),
        ("post", urls.ORDER_CHECK, Operation.ORDERS_GET_HISTORY),
        ("POST", f"{urls.ORDER_CONFIRM}/1", Operation.PRODUCTS_GET_INFO),
        ("PUT", urls.PRODUCTS_INFO, Operation.PRODUCTS_GET_INFO),
    ],
)
def test_guard_blocks_writes_labelled_as_reads(method, url, operation):
    http_session = Mock(spec=requests.Session, headers={})
    client = TradingClient(
        TradingSession("SID", 1),
        http_session=http_session,
        allowed_operations=READ_ONLY,
    )
    with pytest.raises(OperationNotAllowedError):
        client.transport.request(method, url, operation=operation)
    http_session.request.assert_not_called()


def test_guard_allows_lowercase_get_and_allowed_writes():
    inner = Mock()
    guarded = GuardedTransport(inner, ALL_OPERATIONS)
    guarded.request("get", urls.CONFIG, operation=Operation.ACCOUNT_GET_CONFIG)
    guarded.request("DELETE", urls.ORDER_DELETE, operation=Operation.ORDERS_DELETE)
    assert inner.request.call_count == 2


def test_clients_expose_the_current_session():
    session = TradingSession("SID", 1)
    plain = TradingClient(session, allowed_operations=READ_ONLY)
    assert plain.trading_session is session
    with pytest.raises(AttributeError):
        plain.trading_session = session

    http_session = Mock(spec=requests.Session, headers={})
    http_session.request.side_effect = [
        _response(401),
        _response(200, b'{"data": {}}'),
    ]
    managed = ManagedTradingClient(
        session,
        reauthenticate=lambda: TradingSession("SID-2", 1),
        http_session=http_session,
        allowed_operations=READ_ONLY,
    )
    assert managed.trading_session is session
    managed.account.get_config()
    assert managed.trading_session == TradingSession("SID-2", 1)
