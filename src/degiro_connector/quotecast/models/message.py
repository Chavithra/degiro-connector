from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MessageRegistration:
    metric_name: str  # f"{product_id}.{metric_type}"
    reference: int


@dataclass(frozen=True, slots=True)
class MessageUnregistration:
    metric_name: str
    reference: int


@dataclass(frozen=True, slots=True)
class MessageNumeric:
    reference: int
    value: float


@dataclass(frozen=True, slots=True)
class MessageText:
    reference: int
    value: str


# A message from the list of messages received from Degiro's Quotecast API.
Message = MessageRegistration | MessageUnregistration | MessageNumeric | MessageText
