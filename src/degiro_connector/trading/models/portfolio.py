from datetime import date as Date
from enum import Enum

from degiro_connector.core.models.base import DeGiroExtraModel, DeGiroRequest


class Period(str, Enum):
    ONE_MONTH = "ONE_MONTH"
    THREE_MONTHS = "THREE_MONTHS"
    YTD = "YTD"
    ONE_YEAR = "ONE_YEAR"

    @classmethod
    def _missing_(cls, value: object) -> "Period | None":
        """Accept the short names used before DEGIRO's own values were known."""
        short = {"1M": cls.ONE_MONTH, "3M": cls.THREE_MONTHS, "1Y": cls.ONE_YEAR}
        return short.get(value) if isinstance(value, str) else None


class PortfolioValueRequest(DeGiroRequest):
    period: Period


class PortfolioReturnRequest(DeGiroRequest):
    period: Period


class PortfolioValue(DeGiroExtraModel):
    date: Date
    value: float


class PortfolioReturn(DeGiroExtraModel):
    date: Date
    value: float
