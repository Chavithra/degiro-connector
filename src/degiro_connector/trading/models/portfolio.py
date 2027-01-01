from datetime import date as Date
from enum import Enum

from degiro_connector.core.models.base import DeGiroExtraModel, DeGiroModel


class Period(str, Enum):
    ONE_MONTH = "1M"
    THREE_MONTHS = "3M"
    YTD = "YTD"
    ONE_YEAR = "1Y"


class PortfolioValueRequest(DeGiroModel):
    period: Period


class PortfolioReturnRequest(DeGiroModel):
    period: Period


class PortfolioValue(DeGiroExtraModel):
    date: Date
    value: float


class PortfolioReturn(DeGiroExtraModel):
    date: Date
    value: float
