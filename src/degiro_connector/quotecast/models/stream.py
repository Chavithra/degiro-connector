from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from degiro_connector.quotecast.models.metric import (
    Metric,
    MetricKey,
    validate_response_timing,
)


@dataclass(frozen=True, slots=True)
class RegistrationFrame:
    key: MetricKey
    reference: int


@dataclass(frozen=True, slots=True)
class UnregistrationFrame:
    key: MetricKey
    reference: int


@dataclass(frozen=True, slots=True)
class NumericFrame:
    reference: int
    value: float


@dataclass(frozen=True, slots=True)
class TextFrame:
    reference: int
    value: str


@dataclass(frozen=True, slots=True)
class RejectionFrame:
    """A refused subscription; ``key`` is ``None`` when it cannot be identified."""

    key: MetricKey | None
    detail: str


WireFrame = (
    RegistrationFrame | UnregistrationFrame | NumericFrame | TextFrame | RejectionFrame
)


@dataclass(frozen=True, slots=True)
class QuoteBatch:
    metrics: tuple[Metric, ...]
    unregistered: tuple[MetricKey, ...]
    response_datetime: datetime
    request_duration: timedelta
    rejected: tuple[RejectionFrame, ...] = ()

    def __post_init__(self) -> None:
        utc_dt = validate_response_timing(self.response_datetime, self.request_duration)
        object.__setattr__(self, "response_datetime", utc_dt)
        for name in ("metrics", "unregistered", "rejected"):
            object.__setattr__(self, name, tuple(getattr(self, name)))

    @property
    def is_heartbeat(self) -> bool:
        return not self.metrics and not self.unregistered and not self.rejected
