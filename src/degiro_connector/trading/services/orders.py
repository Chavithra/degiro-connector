from degiro_connector.trading import urls
from degiro_connector.trading.models.order import (
    CheckedOrder,
    CheckingResponse,
    CheckingWrapper,
    ConfirmationResponse,
    ConfirmationWrapper,
    History,
    HistoryRequest,
    OrderRequest,
    bind_checked_order,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.transport import AuthMode, Transport, quote_path_segment


class OrdersService:
    """Orders. A failed update or delete raises ``DeGiroError``, never returns False."""

    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def check(self, order: OrderRequest) -> CheckingResponse:
        res = self._transport.request(
            method="POST",
            url=urls.ORDER_CHECK,
            operation=Operation.ORDERS_CHECK,
            auth=AuthMode.JSESSIONID_PATH,
            json_body=order.to_payload(),
        )
        wire = res.parse_model(CheckingWrapper).data
        checked = bind_checked_order(wire.confirmation_id, order)
        data = wire.model_dump()
        data["response_datetime"] = res.response_datetime
        data["request_duration"] = res.request_duration
        return CheckingResponse(**data, checked_order=checked)

    def confirm(self, order: CheckedOrder) -> ConfirmationResponse:
        encoded_id = quote_path_segment(order.confirmation_id, name="confirmation_id")
        res = self._transport.request(
            method="POST",
            url=f"{urls.ORDER_CONFIRM}/{encoded_id}",
            operation=Operation.ORDERS_CONFIRM,
            auth=AuthMode.JSESSIONID_PATH,
            json_body=order.to_payload(),
        )
        model = res.parse_model(ConfirmationWrapper).data
        return model.model_copy(
            update={
                "response_datetime": res.response_datetime,
                "request_duration": res.request_duration,
            }
        )

    def update(self, order_id: str, order: OrderRequest) -> bool:
        encoded_id = quote_path_segment(order_id, name="order_id")
        res = self._transport.request(
            method="PUT",
            url=f"{urls.ORDER_UPDATE}/{encoded_id}",
            operation=Operation.ORDERS_UPDATE,
            auth=AuthMode.JSESSIONID_PATH,
            json_body=order.to_payload(),
        )
        return res.is_success

    def delete(self, order_id: str) -> bool:
        encoded_id = quote_path_segment(order_id, name="order_id")
        res = self._transport.request(
            method="DELETE",
            url=f"{urls.ORDER_DELETE}/{encoded_id}",
            operation=Operation.ORDERS_DELETE,
            auth=AuthMode.JSESSIONID_PATH,
        )
        return res.is_success

    def get_history(self, request: HistoryRequest) -> History:
        res = self._transport.request(
            method="GET",
            url=urls.ORDERS_HISTORY,
            operation=Operation.ORDERS_GET_HISTORY,
            auth=AuthMode.QUERY,
            params=request.to_payload(),
        )
        return res.parse_model(History)
