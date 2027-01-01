from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, field_serializer, model_validator
from pydantic.alias_generators import to_camel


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
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)


class DateRangeRequest(DeGiroModel):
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
