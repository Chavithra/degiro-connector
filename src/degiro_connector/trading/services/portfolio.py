from pydantic import TypeAdapter

from degiro_connector.trading import urls
from degiro_connector.trading.models.portfolio import (
    PortfolioReturn,
    PortfolioReturnRequest,
    PortfolioValue,
    PortfolioValueRequest,
)
from degiro_connector.trading.models.transaction import (
    HistoryRequest as TransactionsHistoryRequest,
    TransactionsHistory,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.transport import AuthMode, Transport

_PORTFOLIO_VALUE_LIST = TypeAdapter(list[PortfolioValue])
_PORTFOLIO_RETURN_LIST = TypeAdapter(list[PortfolioReturn])


class PortfolioService:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def get_value(self, request: PortfolioValueRequest) -> list[PortfolioValue]:
        res = self._transport.request(
            method="GET",
            url=urls.PORTFOLIO_VALUE,
            operation=Operation.PORTFOLIO_GET_VALUE,
            auth=AuthMode.QUERY,
            params=request.to_payload(),
        )
        return res.parse_adapter(_PORTFOLIO_VALUE_LIST)

    def get_return(self, request: PortfolioReturnRequest) -> list[PortfolioReturn]:
        res = self._transport.request(
            method="GET",
            url=urls.PORTFOLIO_RETURN,
            operation=Operation.PORTFOLIO_GET_RETURN,
            auth=AuthMode.QUERY,
            params=request.to_payload(),
        )
        return res.parse_adapter(_PORTFOLIO_RETURN_LIST)

    def get_transactions_history(
        self,
        request: TransactionsHistoryRequest,
    ) -> TransactionsHistory:
        res = self._transport.request(
            method="GET",
            url=urls.TRANSACTIONS_HISTORY,
            operation=Operation.PORTFOLIO_GET_TRANSACTIONS_HISTORY,
            auth=AuthMode.QUERY,
            params=request.to_payload(),
        )
        return res.parse_model(TransactionsHistory)
