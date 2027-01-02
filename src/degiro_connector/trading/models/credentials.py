import base64
import binascii
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from degiro_connector.core.models.base import NonBlankStr, PositiveInt

MIN_TOTP_SECRET_BYTES = 10

_SECRET_FIELDS = frozenset(
    {"password", "totp_secret_key", "one_time_password", "in_app_token"}
)


class Credentials(BaseModel):
    """What ``authenticate()`` needs to log in; treat as secret.

    Every secret is a ``SecretStr``, masked in ``repr()`` and ``model_dump()``. Plain
    strings are accepted; read one back with ``.get_secret_value()``.
    """

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    int_account: PositiveInt | None = Field(default=None)
    username: NonBlankStr
    password: SecretStr
    totp_secret_key: SecretStr | None = Field(default=None)
    one_time_password: SecretStr | None = Field(default=None)
    in_app_token: SecretStr | None = Field(default=None)

    if TYPE_CHECKING:
        # Pydantic also accepts plain strings; type checkers need to be told.
        def __init__(
            self,
            *,
            username: str,
            password: str | SecretStr,
            int_account: int | None = None,
            totp_secret_key: str | SecretStr | None = None,
            one_time_password: str | int | SecretStr | None = None,
            in_app_token: str | SecretStr | None = None,
        ) -> None: ...

    def model_copy(
        self, *, update: Mapping[str, Any] | None = None, deep: bool = False
    ) -> "Credentials":
        """Copy, also wrapping secrets that *update* gives as plain strings."""
        wrapped = {
            name: (
                SecretStr(str(value))
                if name in _SECRET_FIELDS and isinstance(value, (str, int))
                else value
            )
            for name, value in (update or {}).items()
        }
        return super().model_copy(update=wrapped, deep=deep)

    @field_validator("password")
    @classmethod
    def _validate_password(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value():
            raise ValueError("`password` must not be empty.")
        return value

    @field_validator("totp_secret_key")
    @classmethod
    def _validate_totp_secret_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        if not raw:
            raise ValueError("`totp_secret_key` must not be empty.")
        normalized = "".join(raw.split()).upper()
        padding = (-len(normalized)) % 8
        try:
            decoded = base64.b32decode(normalized + ("=" * padding), casefold=False)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Invalid base32 `totp_secret_key`.") from exc
        if len(decoded) < MIN_TOTP_SECRET_BYTES:
            raise ValueError("`totp_secret_key` must decode to at least 80 bits.")
        return SecretStr(normalized)

    @field_validator("one_time_password", mode="before")
    @classmethod
    def _normalize_otp(cls, value: Any) -> Any:
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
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

    @field_validator("in_app_token")
    @classmethod
    def _validate_in_app_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("`in_app_token` must not be blank.")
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
