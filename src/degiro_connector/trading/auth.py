from collections.abc import Collection, Iterator
from contextlib import contextmanager
import copy
from http.cookiejar import Cookie
import json
from typing import Any, NoReturn

import pyotp
import requests
from pydantic import SecretStr, ValidationError

from degiro_connector.core.exceptions import (
    CaptchaRequiredError,
    DeGiroAuthError,
    DeGiroHTTPError,
    DeGiroTransportError,
    InAppApprovalPendingError,
    InAppApprovalRequiredError,
    MaintenanceError,
    SessionExpiredError,
    TwoFactorRequiredError,
)
from degiro_connector.core.http import (
    build_validation_error,
    decode_response_text,
    raise_for_status,
    redact_request_error_secrets,
    redact_secret_fields,
    redact_secrets,
    require_positive_int,
)
from degiro_connector.trading import urls
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.login import (
    Login,
    LoginError,
    LoginSuccess,
    RememberedDevice,
)
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.transport import (
    DEGIRO_DOMAIN,
    AuthMode,
    TradingTransport,
    build_http_session,
    degiro_cookies,
    missing_default_headers,
    remove_degiro_cookies,
)

DEVICE_COOKIE_PREFIX = "device"  # deviceUUID, deviceToken

__all__ = [
    "RememberedDevice",
    "authenticate",
    "remember_device",
    "logout",
]


def _unwrap_secret(value: str | SecretStr) -> str:
    return value.get_secret_value() if isinstance(value, SecretStr) else value


def _restore_degiro_cookies(
    http_session: requests.Session, snapshot: list[Cookie]
) -> None:
    remove_degiro_cookies(http_session)
    for cookie in snapshot:
        http_session.cookies.set_cookie(cookie)


def _missing_default_headers(http_session: requests.Session) -> dict[str, str] | None:
    return missing_default_headers(http_session) or None


_SECRET_KEY_TOKENS = ("token", "secret", "key", "auth", "pass")


def _scrub(text: str, secrets: Collection[str]) -> str:
    return redact_secrets(redact_secret_fields(text), secrets)


def _post(
    http_session: requests.Session,
    url: str,
    *,
    secrets: Collection[str] = (),
    **kwargs: Any,
) -> requests.Response:
    """POST without letting a network error carry the request and its secrets."""
    try:
        return http_session.post(url, allow_redirects=False, **kwargs)
    except requests.RequestException as exc:
        failure = redact_request_error_secrets(exc, secrets)
    # Raised outside ``except`` so the raw error is not kept as context.
    raise DeGiroTransportError(str(failure), failure) from failure


def _parse_login_response(
    response: requests.Response,
    *,
    url: str,
    secrets: Collection[str],
) -> str:
    text = decode_response_text(response)
    if response.status_code == 200:
        try:
            session_id = LoginSuccess.model_validate_json(text).session_id
            return TradingSession(session_id=session_id).session_id
        except ValueError as exc:
            failure = build_validation_error(text, exc, lambda t: _scrub(t, secrets))
        # Raised outside ``except`` so the raw error is not kept as context.
        raise failure from failure.cause
    if response.status_code == 405:
        raise MaintenanceError("Scheduled maintenance.", None)
    try:
        error = LoginError.model_validate_json(text)
    except ValidationError:
        error = None
    if error is None:
        raise DeGiroHTTPError(
            status_code=response.status_code,
            url=url,
            response_text=_scrub(text, secrets),
        )
    _raise_login_error(
        error,
        status_code=response.status_code,
        is_in_app_poll=url.endswith("/in-app"),
    )


def _may_be_secret(key: object, value: object) -> bool:
    if not isinstance(value, str) or len(value) >= 6:
        return True
    return any(tok in str(key).lower() for tok in _SECRET_KEY_TOKENS)


def _token_secrets(tokens: object) -> list[str]:
    """Collect token values from ``userTokens``, whatever shape it has."""
    if isinstance(tokens, str):
        return [tokens]
    if isinstance(tokens, list):
        return [secret for item in tokens for secret in _token_secrets(item)]
    if isinstance(tokens, dict):
        return [
            secret
            for key, value in tokens.items()
            if _may_be_secret(key, value)
            for secret in _token_secrets(value)
        ]
    return []


def _collect_auth_secrets(
    credentials: Credentials,
    device: RememberedDevice | None,
    *,
    generated_otp: str | None = None,
) -> list[str]:
    secrets: list[str] = [_unwrap_secret(credentials.password)]
    if credentials.one_time_password:
        secrets.append(_unwrap_secret(credentials.one_time_password))
    if generated_otp:
        secrets.append(generated_otp)
    if credentials.in_app_token:
        secrets.append(_unwrap_secret(credentials.in_app_token))
    if device is not None:
        if device.device_id:
            secrets.append(device.device_id)
        secrets.extend(_token_secrets(device.user_tokens))
        secrets.extend(v for v in device.device_cookies.values() if v)
    return secrets


def _collect_session_cookie_secrets(http_session: requests.Session) -> list[str]:
    return [
        cookie.value
        for cookie in degiro_cookies(http_session)
        if cookie.value
        and (
            cookie.name == "JSESSIONID" or cookie.name.startswith(DEVICE_COOKIE_PREFIX)
        )
    ]


def _set_device_cookies(
    http_session: requests.Session, device: RememberedDevice | None
) -> None:
    device_cookies = device.device_cookies if device is not None else {}
    for name, value in device_cookies.items():
        http_session.cookies.set(name, value, domain=DEGIRO_DOMAIN, path="/")


@contextmanager
def _login_http_session(
    http_session: requests.Session | None, device: RememberedDevice | None
) -> Iterator[requests.Session]:
    """Yield a session with the device cookies: a temporary one, or the caller's.

    The caller's cookies are put back if the login fails.
    """
    if http_session is None:
        owned = build_http_session()
        try:
            _set_device_cookies(owned, device)
            yield owned
        finally:
            owned.close()
        return
    cookie_snapshot = [copy.copy(c) for c in degiro_cookies(http_session)]
    try:
        _set_device_cookies(http_session, device)
        yield http_session
    except BaseException:
        _restore_degiro_cookies(http_session, cookie_snapshot)
        raise


def authenticate(
    credentials: Credentials,
    *,
    device: RememberedDevice | None = None,
    http_session: requests.Session | None = None,
    request_timeout: float = 30.0,
    fetch_int_account: bool = True,
) -> TradingSession:
    """Perform network authentication and return a pure TradingSession."""
    with _login_http_session(http_session, device) as active_http_session:
        url, payload = _prepare_login(credentials, device=device)
        secrets = _collect_auth_secrets(
            credentials, device, generated_otp=payload.get("oneTimePassword")
        )
        response = _post(
            active_http_session,
            url,
            secrets=secrets,
            json=payload,
            headers=(
                None
                if http_session is None
                else _missing_default_headers(active_http_session)
            ),
            timeout=request_timeout,
        )
        session_id = _parse_login_response(response, url=url, secrets=secrets)
        int_account = credentials.int_account
        if int_account is None and fetch_int_account:
            int_account = _resolve_int_account(
                active_http_session, session_id, request_timeout=request_timeout
            )
        return TradingSession(session_id=session_id, int_account=int_account)


def _parse_user_tokens(text: str) -> Any:
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise TypeError(f"Expected JSON object, got {type(payload).__name__}")
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise TypeError(f"Expected JSON object in 'data', got {type(data).__name__}")
    user_tokens = data.get("userTokens") or data.get("tokens")
    if not user_tokens:
        raise DeGiroAuthError("remember_device returned no user tokens.")
    return user_tokens


def _collect_device_cookies(http_session: requests.Session) -> dict[str, str]:
    return {
        cookie.name: cookie.value
        for cookie in degiro_cookies(http_session)
        if cookie.name.startswith(DEVICE_COOKIE_PREFIX) and cookie.value
    }


def remember_device(
    http_session: requests.Session,
    *,
    request_timeout: float = 30.0,
) -> RememberedDevice:
    """Ask DEGIRO to remember this device using the cookies on the login session."""
    headers = _missing_default_headers(http_session)
    cookie_secrets = _collect_session_cookie_secrets(http_session)
    response = _post(
        http_session,
        urls.REMEMBER_ME,
        secrets=cookie_secrets,
        headers=headers,
        timeout=request_timeout,
    )
    text = decode_response_text(response)
    raise_for_status(
        response.status_code,
        url=urls.REMEMBER_ME,
        read_text=lambda: _scrub(text, cookie_secrets),
    )
    device_cookies = _collect_device_cookies(http_session)
    user_tokens = None
    try:
        user_tokens = _parse_user_tokens(text)
        return RememberedDevice(
            user_tokens=user_tokens,
            device_cookies=device_cookies,
            device_id=device_cookies.get("deviceUUID"),
        )
    except (TypeError, ValueError) as exc:
        secrets = [
            *cookie_secrets,
            *device_cookies.values(),
            *_token_secrets(user_tokens),
        ]
        failure = build_validation_error(text, exc, lambda t: _scrub(t, secrets))
    # Raised outside ``except`` so the raw error is not kept as context.
    raise failure from failure.cause


def logout(
    trading_session: TradingSession,
    *,
    http_session: requests.Session | None = None,
    request_timeout: float = 30.0,
) -> bool:
    """Terminate an active DEGIRO session without involving TradingClient.

    Return True once the session is closed, including when it had already expired.
    Any other failure raises a ``DeGiroError``; this never returns False.
    """
    transport = TradingTransport(
        trading_session,
        http_session=http_session,
        request_timeout=request_timeout,
        _clear_session_cookies=False,
    )
    try:
        res = transport.request(
            "PUT",
            urls.LOGOUT,
            auth=AuthMode.JSESSIONID_PATH,
        )
        return res.is_success
    except SessionExpiredError:
        return True
    finally:
        transport.close()


def _prepare_login(
    credentials: Credentials,
    *,
    device: RememberedDevice | None = None,
) -> tuple[str, dict[str, Any]]:
    otp: str | None = None
    in_app_token: str | None = None
    if credentials.one_time_password is not None:
        url = f"{urls.LOGIN}/totp"
        otp = _unwrap_secret(credentials.one_time_password)
    elif credentials.totp_secret_key is not None:
        url = f"{urls.LOGIN}/totp"
        otp = pyotp.TOTP(_unwrap_secret(credentials.totp_secret_key)).now()
    elif credentials.in_app_token is not None:
        url = f"{urls.LOGIN}/in-app"
        in_app_token = _unwrap_secret(credentials.in_app_token)
    else:
        url = urls.LOGIN

    device_cookies = device.device_cookies if device is not None else {}
    device_id = (
        device.device_id if device is not None else None
    ) or device_cookies.get("deviceUUID")
    user_tokens = device.user_tokens if device is not None else None

    login = Login(
        username=credentials.username,
        password=_unwrap_secret(credentials.password),
        is_pass_code_reset=False,
        is_redirect_to_mobile=False,
        one_time_password=otp,
        in_app_token=in_app_token,
        device_id=device_id,
        user_tokens=user_tokens,
    )
    return url, login.model_dump(by_alias=True, exclude_none=True, mode="json")


def _raise_login_error(
    error: LoginError,
    *,
    status_code: int | None = None,
    is_in_app_poll: bool = False,
) -> NoReturn:
    details: dict[str, Any] = {
        "status_code": status_code,
        "response_text": error.error or "",
        "error_details": error,
    }
    if error.captcha_required:
        raise CaptchaRequiredError("Captcha required.", **details)
    if error.status == 6:
        raise TwoFactorRequiredError("2FA OTP required.", **details)
    if error.status == 12:
        raise InAppApprovalRequiredError(
            "Approve login in the DEGIRO app.",
            in_app_token=error.in_app_token,
            **details,
        )
    if is_in_app_poll and error.status == 3:
        raise InAppApprovalPendingError("Waiting for in-app login approval.", **details)
    raise DeGiroAuthError(error.status_text or "Login refused.", **details)


def _resolve_int_account(
    http_session: requests.Session,
    session_id: str,
    *,
    request_timeout: float,
) -> int:
    transport = TradingTransport(
        TradingSession(session_id=session_id),
        http_session=http_session,
        request_timeout=request_timeout,
        _clear_session_cookies=False,
    )
    res = transport.request(
        "GET",
        urls.CLIENT_DETAILS,
        auth=AuthMode.SESSION_QUERY,
    )
    payload = res.json()
    try:
        return require_positive_int(payload["data"]["intAccount"], name="intAccount")
    except (KeyError, TypeError, ValueError) as exc:
        failure = res.validation_error(exc)
    raise failure from failure.cause
