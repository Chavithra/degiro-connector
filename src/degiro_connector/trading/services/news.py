from degiro_connector.core.http import require_positive_int
from degiro_connector.trading import urls
from degiro_connector.trading.models.agenda import Agenda, AgendaRequest
from degiro_connector.trading.models.news import (
    BatchWrapper,
    LatestNews,
    LatestRequest,
    LatestWrapper,
    NewsBatch,
    NewsRequest,
    PreviewRequest,
    PreviewWrapper,
    TopNewsPreview,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.transport import AuthMode, Transport


class NewsService:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def get_agenda(self, request: AgendaRequest) -> Agenda:
        res = self._transport.request(
            method="GET",
            url=urls.AGENDA,
            operation=Operation.NEWS_GET_AGENDA,
            auth=AuthMode.QUERY,
            params=request.to_payload(),
        )
        return res.parse_model(Agenda)

    def get_latest(self, request: LatestRequest) -> LatestNews:
        res = self._transport.request(
            method="GET",
            url=urls.LATEST_NEWS,
            operation=Operation.NEWS_GET_LATEST,
            auth=AuthMode.QUERY_AND_COOKIE,
            params=request.to_payload(),
        )
        return res.parse_model(LatestWrapper).data

    def get_by_company(self, request: NewsRequest) -> NewsBatch:
        res = self._transport.request(
            method="GET",
            url=urls.NEWS_BY_COMPANY,
            operation=Operation.NEWS_GET_BY_COMPANY,
            auth=AuthMode.QUERY_AND_COOKIE,
            params=request.to_payload(),
        )
        return res.parse_model(BatchWrapper).data

    def get_top_preview(
        self,
        request: PreviewRequest | None = None,
        *,
        product_list: list[int] | None = None,
    ) -> TopNewsPreview:
        if product_list is not None:
            if not product_list:
                raise ValueError("product_list must not be empty.")
            product_list = [
                require_positive_int(product_id, name="product_list item")
                for product_id in product_list
            ]
        res = self._transport.request(
            method="GET",
            url=urls.TOP_NEWS_PREVIEW,
            operation=Operation.NEWS_GET_TOP_PREVIEW,
            auth=AuthMode.QUERY_AND_COOKIE,
            params=request.to_payload() if request is not None else None,
            json_body=product_list,
        )
        return res.parse_model(PreviewWrapper).data
