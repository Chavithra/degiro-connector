import copy
from http.cookiejar import Cookie, CookieJar
from typing import Any, NoReturn

import pyotp
import requests
from pydantic import SecretStr, ValidationError

from degiro_connector.core.exceptions import (
    CaptchaRequiredError,
    DeGiroAuthError,
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    InAppApprovalPendingError,
    InAppApprovalRequiredError,
    MaintenanceError,
    SessionExpiredError,
    TwoFactorRequiredError,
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
    is_degiro_cookie_domain,
    missing_default_headers,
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


_is_degiro_cookie_domain = is_degiro_cookie_domain


def _snapshot_cookies(http_session: requests.Session) -> list[Cookie] | None:
    jar = getattr(http_session, "cookies", None)
    if not isinstance(jar, CookieJar):
        return None
    return [copy.copy(cookie) for cookie in jar]


def _restore_cookies(
    http_session: requests.Session,
    snapshot: list[Cookie] | None,
) -> None:
    if snapshot is None:
        return
    jar = getattr(http_session, "cookies", None)
    if not isinstance(jar, CookieJar):
        return
    jar.clear()
    for cookie in snapshot:
        jar.set_cookie(cookie)


def _missing_default_headers(http_session: requests.Session) -> dict[str, str] | None:
    return missing_default_headers(http_session) or None


def _parse_login_response(
    response: requests.Response,
    *,
    url: str,
) -> str:
    if response.status_code == 200:
        try:
            session_id = LoginSuccess.model_validate_json(response.text).session_id
        except ValidationError as exc:
            raise DeGiroValidationError(raw_data=response.text, cause=exc) from exc
        if not session_id:
            raise DeGiroValidationError(
                raw_data=response.text,
                cause=ValueError("Login returned an empty session_id."),
            )
        return session_id
    if response.status_code == 405:
        raise MaintenanceError("Scheduled maintenance.", None)
    try:
        error = LoginError.model_validate_json(response.text)
    except ValidationError:
        raise DeGiroHTTPError(
            status_code=response.status_code,
            url=url,
            response_text=response.text,
        ) from None
    _raise_login_error(
        error,
        status_code=response.status_code,
        is_in_app_poll=url.endswith("/in-app"),
    )


def authenticate(
    credentials: Credentials,
    *,
    device: RememberedDevice | None = None,
    http_session: requests.Session | None = None,
    request_timeout: float = 30.0,
    fetch_int_account: bool = True,
) -> TradingSession:
    """Perform network authentication and return a pure TradingSession."""
    owns_http_session = http_session is None
    active_http_session = (
        http_session if http_session is not None else build_http_session()
    )
    cookie_snapshot = (
        None if owns_http_session else _snapshot_cookies(active_http_session)
    )
    try:
        device_cookies = device.device_cookies if device is not None else {}
        for name, value in device_cookies.items():
            active_http_session.cookies.set(
                name,
                value,
                domain=DEGIRO_DOMAIN,
                path="/",
            )

        url, payload = _prepare_login(credentials, device=device)
        headers = (
            None
            if owns_http_session
            else _missing_default_headers(active_http_session)
        )
        try:
            response = active_http_session.post(
                url,
                json=payload,
                headers=headers,
                timeout=request_timeout,
            )
        except requests.RequestException as exc:
            raise DeGiroTransportError(str(exc), exc) from exc

        session_id = _parse_login_response(response, url=url)

        int_account = credentials.int_account
        if int_account is None and fetch_int_account:
            int_account = _resolve_int_account(
                active_http_session,
                session_id,
                request_timeout=request_timeout,
            )

        return TradingSession(session_id=session_id, int_account=int_account)
    except BaseException:
        if not owns_http_session:
            _restore_cookies(active_http_session, cookie_snapshot)
        raise
    finally:
        if owns_http_session:
            active_http_session.close()


def remember_device(
    http_session: requests.Session,
    *,
    request_timeout: float = 30.0,
) -> RememberedDevice:
    """Ask DEGIRO to remember this device using the cookies on the login session."""
    headers = _missing_default_headers(http_session)
    try:
        response = http_session.post(
            urls.REMEMBER_ME,
            headers=headers,
            timeout=request_timeout,
        )
    except requests.RequestException as exc:
        raise DeGiroTransportError(str(exc), exc) from exc

    if response.status_code == 401:
        raise SessionExpiredError(
            "DEGIRO session expired.",
            status_code=response.status_code,
            response_text=response.text,
        )
    if not response.ok:
        raise DeGiroHTTPError(
            status_code=response.status_code,
            url=urls.REMEMBER_ME,
            response_text=response.text,
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise DeGiroValidationError(raw_data=response.text, cause=exc) from exc
    if not isinstance(payload, dict):
        raise DeGiroValidationError(
            raw_data=response.text,
            cause=TypeError(f"Expected JSON object, got {type(payload).__name__}"),
        )
    data = payload.get("data", payload)
    if not isinstance(data, dict):
        raise DeGiroValidationError(
            raw_data=response.text,
            cause=TypeError(
                f"Expected JSON object in 'data', got {type(data).__name__}"
            ),
        )
    user_tokens = data.get("userTokens") or data.get("tokens") or []
    device_cookies = {
        cookie.name: cookie.value
        for cookie in http_session.cookies
        if _is_degiro_cookie_domain(cookie.domain)
        and cookie.name.startswith(DEVICE_COOKIE_PREFIX)
        and cookie.value
    }
    if not user_tokens:
        raise DeGiroAuthError("remember_device returned no user tokens.")

    try:
        return RememberedDevice(
            user_tokens=user_tokens,
            device_cookies=device_cookies,
            device_id=device_cookies.get("deviceUUID"),
        )
    except ValidationError as exc:
        raise DeGiroValidationError(raw_data=response.text, cause=exc) from exc


def logout(
    trading_session: TradingSession,
    *,
    http_session: requests.Session | None = None,
    request_timeout: float = 30.0,
) -> bool:
    """Terminate an active DEGIRO session without involving TradingClient."""
    transport = TradingTransport(
        trading_session,
        http_session=http_session,
        request_timeout=request_timeout,
    )
    try:
        res = transport.request(
            "PUT",
            urls.LOGOUT,
            auth=AuthMode.JSESSIONID_PATH,
        )
        return 200 <= res.status_code < 300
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
        otp = str(credentials.one_time_password)
    elif credentials.totp_secret_key is not None:
        url = f"{urls.LOGIN}/totp"
        otp = pyotp.TOTP(_unwrap_secret(credentials.totp_secret_key)).now()
    elif credentials.in_app_token is not None:
        url = f"{urls.LOGIN}/in-app"
        in_app_token = credentials.in_app_token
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
    if error.captcha_required:
        raise CaptchaRequiredError(
            "Captcha required.",
            error,
            status_code=status_code,
            response_text=error.error or "",
        )
    if error.status == 6:
        raise TwoFactorRequiredError(
            "2FA OTP required.",
            error,
            status_code=status_code,
            response_text=error.error or "",
        )
    if error.status == 12:
        raise InAppApprovalRequiredError(
            "Approve login in the DEGIRO app.",
            in_app_token=error.in_app_token,
            status_code=status_code,
            response_text=error.error or "",
            error_details=error,
        )
    if is_in_app_poll and error.status == 3:
        raise InAppApprovalPendingError(
            "Waiting for in-app login approval.",
            status_code=status_code,
            response_text=error.error or "",
            error_details=error,
        )
    raise DeGiroAuthError(
        error.status_text or "Login refused.",
        status_code=status_code,
        response_text=error.error or "",
        error_details=error,
    )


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
    )
    res = transport.request(
        "GET",
        urls.CLIENT_DETAILS,
        auth=AuthMode.SESSION_QUERY,
    )
    payload = res.json()
    try:
        int_account = payload["data"]["intAccount"]
    except (KeyError, TypeError) as exc:
        raise DeGiroValidationError(raw_data=res.text, cause=exc) from exc
    if not isinstance(int_account, int) or isinstance(int_account, bool):
        raise DeGiroValidationError(
            raw_data=res.text,
            cause=TypeError(
                f"Expected int intAccount, got {type(int_account).__name__}"
            ),
        )
    return int_account
