from datetime import date as Date, datetime
import re

from degiro_connector.trading import urls
from degiro_connector.trading.models.securities_lending import (
    SecuritiesLending,
    SecuritiesLendingReportDate,
    SecuritiesLendingReportSnapshot,
)
from degiro_connector.trading.operations import Operation
from degiro_connector.trading.transport import AuthMode, Transport

DATE_FORMAT = "%Y-%m-%d"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _normalize_date(value: Date | str) -> str:
    if isinstance(value, Date) and not isinstance(value, datetime):
        return value.strftime(DATE_FORMAT)
    if isinstance(value, str):
        if not _DATE_RE.match(value):
            raise ValueError(
                f"Invalid date format: '{value}'. "
                "Expected YYYY-MM-DD format (e.g., '2024-01-15')"
            )
        try:
            Date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"Invalid date value: '{value}'. {exc}") from exc
        return value
    raise TypeError(
        f"Invalid date type: expected date or str, got {type(value).__name__}"
    )


class SecuritiesLendingService:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    def get_status(self) -> SecuritiesLending:
        res = self._transport.request(
            method="GET",
            url=urls.SECURITIES_LENDING,
            operation=Operation.SECURITIES_LENDING_GET_STATUS,
            auth=AuthMode.QUERY,
        )
        return res.parse_model(SecuritiesLending)

    def get_report_date(self) -> SecuritiesLendingReportDate:
        res = self._transport.request(
            method="GET",
            url=urls.SECURITIES_LENDING_REPORT_DATE,
            operation=Operation.SECURITIES_LENDING_GET_REPORT_DATE,
            auth=AuthMode.QUERY,
        )
        return res.parse_model(SecuritiesLendingReportDate)

    def get_report_snapshot(
        self,
        date: Date | str | None = None,
    ) -> SecuritiesLendingReportSnapshot:
        """Fetch a securities lending snapshot.

        When ``date`` is omitted, first calls ``get_report_date()`` (which requires
        ``Operation.SECURITIES_LENDING_GET_REPORT_DATE`` when using an allowlist).
        """
        target_date = self.get_report_date().data.date if date is None else date
        params = {"date": _normalize_date(target_date)}
        res = self._transport.request(
            method="GET",
            url=urls.SECURITIES_LENDING_REPORTING_SNAPSHOT,
            operation=Operation.SECURITIES_LENDING_GET_REPORT_SNAPSHOT,
            auth=AuthMode.QUERY,
            params=params,
        )
        return res.parse_model(SecuritiesLendingReportSnapshot)
