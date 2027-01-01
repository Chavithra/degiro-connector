from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from degiro_connector.quotecast.models.metric import MetricType

_FORBIDDEN_ID_CHARS = frozenset(";() \t\r\n")


class Ticker(BaseModel):
    """Text JSON message received from Degiro's Quotecast API."""

    json_text: str
    response_datetime: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    request_duration: timedelta


class TickerRequest(BaseModel):
    request_type: Literal["subscription", "unsubscription"]
    request_map: dict[str, list[MetricType]]

    @field_validator("request_map")
    @classmethod
    def _validate_request_map(
        cls,
        value: dict[str, list[MetricType]],
    ) -> dict[str, list[MetricType]]:
        if not value:
            raise ValueError("request_map must not be empty.")
        for vwd_id, metrics in value.items():
            if not vwd_id or any(ch in _FORBIDDEN_ID_CHARS for ch in vwd_id):
                raise ValueError(
                    f"Invalid vwd_id {vwd_id!r}: must be non-empty and contain "
                    "no whitespace or controlData delimiters (';', '(', ')')."
                )
            if not metrics:
                raise ValueError(
                    f"Metric list for vwd_id {vwd_id!r} must not be empty."
                )
        return value
