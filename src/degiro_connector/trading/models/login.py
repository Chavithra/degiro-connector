from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from degiro_connector.core.models.base import DeGiroModel


class LoginSuccess(DeGiroModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    is_pass_code_enabled: bool | None = Field(default=None)
    locale: str | None = Field(default=None)
    redirect_url: str | None = Field(default=None)
    session_id: str = Field(repr=False)
    status: int | None = Field(default=None)
    status_text: str | None = Field(default=None)


class LoginError(DeGiroModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    login_failures: int | None = Field(default=None)
    error: str | None = Field(default=None)
    path: str | None = Field(default=None)
    status: int
    status_text: str | None = Field(default=None)
    timestamp: Any = Field(default=None)  # as sent; must never hide the error
    in_app_token: str | None = Field(default=None, repr=False)
    captcha_required: bool | None = Field(default=None)


class Login(DeGiroModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    username: str
    password: str = Field(repr=False)
    is_pass_code_reset: bool = Field(default=False)
    is_redirect_to_mobile: bool = Field(default=False)
    query_params: dict[str, Any] = Field(default_factory=dict)
    one_time_password: str | None = Field(default=None, repr=False)
    in_app_token: str | None = Field(default=None, repr=False)
    device_id: str | None = Field(default=None, repr=False)
    user_tokens: list[dict[str, Any]] | None = Field(default=None, repr=False)


class RememberedDevice(BaseModel):
    """What a later login needs to skip in-app approval; treat as secret."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    user_tokens: list[dict[str, Any]] = Field(min_length=1, repr=False)
    device_cookies: dict[str, str] = Field(repr=False)
    device_id: str | None = Field(default=None, repr=False)
