from datetime import date
from typing import Annotated, Any, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_serializer,
    model_validator,
)
from pydantic.alias_generators import to_camel

_T = TypeVar("_T")


def _reject_bool(value: Any) -> Any:
    if isinstance(value, bool):
        raise ValueError("Value must be a number, not a bool.")
    return value


def _reject_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("Value must not be blank.")
    return value


def _none_to_empty(value: Any) -> Any:
    return [] if value is None else value


# ``bool`` is an ``int`` in Python, so ``True`` would otherwise pass as 1.
NotBool = BeforeValidator(_reject_bool)
Int = Annotated[int, NotBool]
PositiveInt = Annotated[int, Field(gt=0), NotBool]
NonNegativeInt = Annotated[int, Field(ge=0), NotBool]
PositiveFloat = Annotated[float, Field(gt=0), NotBool]
NonBlankStr = Annotated[str, AfterValidator(_reject_blank)]
# DEGIRO sends ``null`` for some empty lists.
ListOrNull = Annotated[list[_T], BeforeValidator(_none_to_empty)]


class DeGiroModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        allow_inf_nan=False,
    )

    def to_payload(self, *, exclude: set[str] | None = None) -> dict[str, Any]:
        return self.model_dump(
            by_alias=True,
            exclude_none=True,
            exclude=exclude,
            mode="json",
        )


class DeGiroExtraModel(DeGiroModel):
    model_config = ConfigDict(extra="allow")


class DeGiroRequest(DeGiroModel):
    """Base for request models: an unknown field is an error, never ignored."""

    model_config = ConfigDict(extra="forbid")


class DateRangeRequest(DeGiroRequest):
    from_date: date
    to_date: date

    @model_validator(mode="after")
    def _validate_date_order(self) -> "DateRangeRequest":
        if self.from_date > self.to_date:
            raise ValueError(
                f"`from_date` ({self.from_date}) must be <= `to_date` ({self.to_date})."
            )
        return self

    @field_serializer("from_date", "to_date")
    def serialize_date(self, v: date) -> str:
        return v.strftime("%d/%m/%Y")
