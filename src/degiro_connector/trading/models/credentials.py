from typing import Any

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator


class Credentials(BaseModel):
    int_account: int | None = Field(default=None)
    username: str
    password: SecretStr
    totp_secret_key: SecretStr | None = Field(default=None)
    one_time_password: str | None = Field(default=None, repr=False)
    in_app_token: str | None = Field(default=None, repr=False)

    @field_validator("one_time_password", mode="before")
    @classmethod
    def _normalize_otp(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("`one_time_password` must be a string, not a bool.")
        if isinstance(value, int):
            if value < 0:
                raise ValueError("`one_time_password` must not be negative.")
            return f"{value:06d}"
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("`one_time_password` must not be empty.")
            return stripped
        return value

    @model_validator(mode="after")
    def one_of(self) -> "Credentials":
        provided = [
            name
            for name, value in (
                ("totp_secret_key", self.totp_secret_key),
                ("one_time_password", self.one_time_password),
                ("in_app_token", self.in_app_token),
            )
            if value is not None
        ]
        if len(provided) > 1:
            joined = ", ".join(f"`{name}`" for name in provided)
            raise ValueError(
                f"You can't set multiple 2FA/challenge fields together: {joined}."
            )
        return self
