from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import Field, field_serializer, model_validator

from degiro_connector.core.models.base import (
    DeGiroModel,
    DeGiroRequest,
    NonNegativeInt,
    PositiveInt,
)


class CalendarType(str, Enum):
    DIVIDEND_CALENDAR = "DividendCalendar"
    ECONOMIC_CALENDAR = "EconomicCalendar"
    EARNINGS_CALENDAR = "EarningsCalendar"
    HOLIDAY_CALENDAR = "HolidayCalendar"
    IPO_CALENDAR = "IpoCalendar"
    SPLIT_CALENDAR = "SplitCalendar"


class AgendaRequest(DeGiroRequest):
    calendar_type: CalendarType
    classifications: str | None = Field(default=None)
    company_name: str | None = Field(default=None)
    countries: str | None = Field(default=None)
    end_date: datetime
    limit: PositiveInt = Field(default=25)
    offset: NonNegativeInt = Field(default=0)
    sort_column: str | None = Field(default="date")
    sort_type: str | None = Field(default="asc")
    start_date: datetime
    units: str | None = Field(default=None)
    isin: str | None = Field(default=None)

    @model_validator(mode="after")
    def _validate_date_order(self) -> "AgendaRequest":
        start = (
            self.start_date.astimezone(timezone.utc)
            if self.start_date.tzinfo is not None
            else self.start_date.replace(tzinfo=timezone.utc)
        )
        end = (
            self.end_date.astimezone(timezone.utc)
            if self.end_date.tzinfo is not None
            else self.end_date.replace(tzinfo=timezone.utc)
        )
        if start > end:
            raise ValueError(
                f"`start_date` ({self.start_date}) must be <= `end_date` "
                f"({self.end_date})."
            )
        return self

    @field_serializer("start_date", "end_date")
    def serialize_datetime(self, v: datetime) -> str:
        dt = v.astimezone(timezone.utc) if v.tzinfo is not None else v
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class Agenda(DeGiroModel):
    items: list[dict[str, Any]]
    offset: int
    total: int
