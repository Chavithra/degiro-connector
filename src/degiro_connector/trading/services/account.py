from typing import Any

from pydantic import ValidationError

from degiro_connector.core.exceptions import DeGiroValidationError
from degiro_connector.trading import urls
from degiro_connector.trading.models.account import (
    AccountOverview,
    AccountSnapshot,
    OverviewRequest,
    OverviewWrapper,
    Report,
    ReportRequest,
    UpcomingPayments,
    UpdateRequest,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.transport import AuthMode, Transport


class AccountService:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def get_config(self) -> dict[str, Any]:
        res = self._transport.request(
            method="GET",
            url=urls.CONFIG,
            operation=Operation.ACCOUNT_GET_CONFIG,
            auth=AuthMode.COOKIE,
        )
        payload = res.parse_dict()
        data = payload.get("data")
        if not isinstance(data, dict):
            raise DeGiroValidationError(
                raw_data=res.text,
                cause=TypeError("Expected dict with dict 'data' field."),
            )
        return data

    def get_client_details(self) -> dict[str, Any]:
        res = self._transport.request(
            method="GET",
            url=urls.CLIENT_DETAILS,
            operation=Operation.ACCOUNT_GET_CLIENT_DETAILS,
            auth=AuthMode.SESSION_QUERY,
        )
        return res.parse_dict()

    def get_info(self) -> dict[str, Any]:
        res = self._transport.request(
            method="GET",
            url=urls.ACCOUNT_INFO,
            operation=Operation.ACCOUNT_GET_INFO,
            auth=AuthMode.JSESSIONID_PATH,
        )
        return res.parse_dict()

    def get_overview(self, request: OverviewRequest) -> AccountOverview:
        res = self._transport.request(
            method="GET",
            url=urls.ACCOUNT_OVERVIEW,
            operation=Operation.ACCOUNT_GET_OVERVIEW,
            auth=AuthMode.QUERY,
            params=request.to_payload(),
        )
        return res.parse_model(OverviewWrapper).data

    def _get_report(
        self,
        *,
        base_url: str,
        operation: Operation,
        request: ReportRequest,
    ) -> Report:
        res = self._transport.request(
            method="GET",
            url=f"{base_url}/{request.format.value}",
            operation=operation,
            auth=AuthMode.QUERY,
            params=request.to_payload(exclude={"format"}),
        )
        content: bytes | str = res.content if request.format.is_binary else res.text
        return Report(content=content, format=request.format)

    def get_account_report(self, request: ReportRequest) -> Report:
        return self._get_report(
            base_url=urls.CASH_ACCOUNT_REPORT,
            operation=Operation.ACCOUNT_GET_ACCOUNT_REPORT,
            request=request,
        )

    def get_position_report(self, request: ReportRequest) -> Report:
        return self._get_report(
            base_url=urls.POSITION_REPORT,
            operation=Operation.ACCOUNT_GET_POSITION_REPORT,
            request=request,
        )

    def get_upcoming_payments(self) -> UpcomingPayments:
        res = self._transport.request(
            method="GET",
            url=urls.UPCOMING_PAYMENTS,
            operation=Operation.ACCOUNT_GET_UPCOMING_PAYMENTS,
            auth=AuthMode.JSESSIONID_PATH,
        )
        return res.parse_model(UpcomingPayments)

    def get_update(self, request_list: list[UpdateRequest]) -> AccountSnapshot:
        if not request_list:
            raise ValueError("request_list must contain at least one UpdateRequest.")
        params: dict[str, int] = {}
        for req in request_list:
            key = req.option.value
            if key in params:
                raise ValueError(f"Duplicate UpdateOption in request_list: {key!r}.")
            params[key] = req.last_updated
        res = self._transport.request(
            method="GET",
            url=urls.UPDATE,
            operation=Operation.ACCOUNT_GET_UPDATE,
            auth=AuthMode.JSESSIONID_PATH,
            params=params,
        )
        payload = res.parse_dict()
        try:
            return AccountSnapshot.from_raw(payload)
        except (ValidationError, TypeError) as exc:
            raise DeGiroValidationError(raw_data=res.text, cause=exc) from exc
