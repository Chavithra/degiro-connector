import json
from unittest.mock import Mock

from pydantic import SecretStr
import pyotp
import pytest
import requests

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
from degiro_connector.trading.auth import (
    authenticate,
    logout,
    remember_device,
)
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.login import (
    Login,
    LoginError,
    LoginSuccess,
    RememberedDevice,
)
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.transport import build_http_session

pytestmark = pytest.mark.trading


def _resp(status_code: int, body: dict | str) -> requests.Response:
    res = requests.Response()
    res.status_code = status_code
    if isinstance(body, dict):
        res._content = json.dumps(body).encode()
    else:
        res._content = body.encode()
    return res


def test_authenticate_password_and_fetch_int_account(mocker):
    http_session = build_http_session()
    post = mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"sessionId": "SID-1", "status": 0}),
    )
    req = mocker.patch.object(
        http_session,
        "request",
        return_value=_resp(200, {"data": {"intAccount": 987654}}),
    )

    creds = Credentials(username="alice", password="secret")
    session = authenticate(creds, http_session=http_session, request_timeout=15.0)

    assert session == TradingSession(session_id="SID-1", int_account=987654)
    assert post.call_args.args[0] == urls.LOGIN
    assert post.call_args.kwargs["timeout"] == 15.0
    assert req.call_args.kwargs["url"] == urls.CLIENT_DETAILS
    assert req.call_args.kwargs["params"] == {"sessionId": "SID-1"}
    http_session.close()


def test_authenticate_skips_fetch_when_int_account_set_or_disabled(mocker):
    http_session = build_http_session()
    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"sessionId": "SID-2"}),
    )
    req = mocker.patch.object(http_session, "request")

    creds = Credentials(username="alice", password="secret", int_account=123)
    session = authenticate(creds, http_session=http_session)
    assert session.int_account == 123
    req.assert_not_called()

    creds_no_acct = Credentials(username="alice", password="secret")
    session2 = authenticate(
        creds_no_acct,
        http_session=http_session,
        fetch_int_account=False,
    )
    assert session2.int_account is None
    req.assert_not_called()
    http_session.close()


def test_authenticate_totp_in_app_and_secretstr(mocker):
    http_session = build_http_session()
    post = mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"sessionId": "SID-3"}),
    )

    creds_otp = Credentials(
        username="alice",
        password="pw",
        int_account=1,
        one_time_password="012345",
    )
    authenticate(creds_otp, http_session=http_session)
    assert post.call_args.args[0] == f"{urls.LOGIN}/totp"
    assert post.call_args.kwargs["json"]["oneTimePassword"] == "012345"
    assert "queryParams" in post.call_args.kwargs["json"]
    assert "queryTarams" not in post.call_args.kwargs["json"]

    creds_int_otp = Credentials(
        username="alice",
        password="pw",
        int_account=1,
        one_time_password=12345,  # type: ignore[arg-type]
    )
    assert creds_int_otp.one_time_password == "012345"
    authenticate(creds_int_otp, http_session=http_session)
    assert post.call_args.kwargs["json"]["oneTimePassword"] == "012345"

    secret_key = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
    mocker.patch.object(pyotp.TOTP, "now", return_value="042789")
    creds_secret = Credentials(
        username="alice",
        password=SecretStr("secret-pw"),
        totp_secret_key=SecretStr(secret_key),
        int_account=1,
    )
    authenticate(creds_secret, http_session=http_session)
    assert post.call_args.args[0] == f"{urls.LOGIN}/totp"
    assert post.call_args.kwargs["json"]["password"] == "secret-pw"
    assert post.call_args.kwargs["json"]["oneTimePassword"] == "042789"

    creds_in_app = Credentials(
        username="alice",
        password="pw",
        int_account=1,
        in_app_token="tok-abc",
    )
    authenticate(creds_in_app, http_session=http_session)
    assert post.call_args.args[0] == f"{urls.LOGIN}/in-app"
    assert post.call_args.kwargs["json"]["inAppToken"] == "tok-abc"
    http_session.close()


def test_authenticate_with_remembered_device(mocker):
    http_session = build_http_session()
    post = mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"sessionId": "SID-DEV"}),
    )
    tokens = [{"token": "t1"}]
    device = RememberedDevice(
        user_tokens=tokens,
        device_cookies={"deviceUUID": "uuid-9", "deviceToken": "dt-9"},
        device_id="uuid-9",
    )
    creds = Credentials(username="alice", password="pw", int_account=1)
    authenticate(creds, device=device, http_session=http_session)

    body = post.call_args.kwargs["json"]
    assert body["deviceId"] == "uuid-9"
    assert body["userTokens"] == tokens
    assert http_session.cookies.get("deviceUUID", domain="trader.degiro.nl") == "uuid-9"
    http_session.close()


@pytest.mark.parametrize(
    "status_code, body, in_app_token, expected_exc",
    [
        (400, {"status": 6, "statusText": "totp"}, None, TwoFactorRequiredError),
        (
            400,
            {"status": 12, "statusText": "inapp", "inAppToken": "tok-1"},
            None,
            InAppApprovalRequiredError,
        ),
        (
            400,
            {"status": 3, "statusText": "pending"},
            "tok-1",
            InAppApprovalPendingError,
        ),
        (400, {"status": 9, "captchaRequired": True}, None, CaptchaRequiredError),
        (400, {"status": 3, "statusText": "bad creds"}, None, DeGiroAuthError),
        (405, "<html>maintenance</html>", None, MaintenanceError),
        (502, "bad gateway", None, DeGiroHTTPError),
        (200, {"unexpected": True}, None, DeGiroValidationError),
    ],
)
def test_authenticate_error_mapping(
    status_code,
    body,
    in_app_token,
    expected_exc,
    mocker,
):
    http_session = build_http_session()
    mocker.patch.object(http_session, "post", return_value=_resp(status_code, body))
    creds = Credentials(
        username="alice",
        password="pw",
        int_account=1,
        in_app_token=in_app_token,
    )
    with pytest.raises(expected_exc) as exc_info:
        authenticate(creds, http_session=http_session)
    if expected_exc is InAppApprovalRequiredError:
        assert exc_info.value.in_app_token == "tok-1"
    if expected_exc is DeGiroAuthError:
        assert exc_info.value.error_details.status == 3
    http_session.close()


def test_authenticate_invalid_int_account_raises_validation_error(mocker):
    http_session = build_http_session()
    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"sessionId": "SID"}),
    )
    mocker.patch.object(
        http_session,
        "request",
        return_value=_resp(200, {"data": {"intAccount": "not-an-int"}}),
    )
    creds = Credentials(username="alice", password="pw")
    with pytest.raises(DeGiroValidationError):
        authenticate(creds, http_session=http_session)

    mocker.patch.object(http_session, "request", return_value=_resp(200, {"data": {}}))
    with pytest.raises(DeGiroValidationError):
        authenticate(creds, http_session=http_session)
    http_session.close()


def test_remember_device_success_and_missing_tokens(mocker):
    http_session = build_http_session()
    http_session.cookies.set(
        "deviceUUID", "uuid-1", domain="trader.degiro.nl", path="/"
    )
    http_session.cookies.set(
        "deviceToken", "tok-device", domain="trader.degiro.nl", path="/"
    )
    http_session.cookies.set("JSESSIONID", "ignore-me", domain="trader.degiro.nl")

    tokens = [{"token": "u1"}]
    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"data": {"userTokens": tokens}}),
    )
    device = remember_device(http_session)
    assert device.user_tokens == tokens
    assert device.device_id == "uuid-1"
    assert device.device_cookies == {
        "deviceUUID": "uuid-1",
        "deviceToken": "tok-device",
    }
    assert "u1" not in repr(device)
    assert "tok-device" not in repr(device)

    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"data": {"userTokens": []}}),
    )
    with pytest.raises(DeGiroAuthError):
        remember_device(http_session)
    http_session.close()


def test_remember_device_domain_filtering_and_error_hardening(mocker):
    http_session = build_http_session()
    http_session.cookies.set(
        "deviceUUID", "uuid-ok", domain="trader.degiro.nl", path="/"
    )
    http_session.cookies.set("deviceToken", "tok-parent", domain=".degiro.nl", path="/")
    http_session.cookies.set("deviceEvil", "tok-evil", domain="evil.com", path="/")
    http_session.cookies.set(
        "deviceSpoof", "tok-spoof", domain="notdegiro.nl", path="/"
    )
    http_session.cookies.set(
        "deviceSubSpoof", "tok-sub", domain="trader.degiro.nl.evil.com", path="/"
    )
    http_session.cookies.set("deviceNoDomain", "tok-empty", domain="", path="/")

    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"data": {"userTokens": [{"token": "u1"}]}}),
    )
    device = remember_device(http_session)
    assert device.device_cookies == {
        "deviceUUID": "uuid-ok",
        "deviceToken": "tok-parent",
    }
    assert device.device_id == "uuid-ok"

    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(401, "expired"),
    )
    with pytest.raises(SessionExpiredError) as exc_info:
        remember_device(http_session)
    assert exc_info.value.status_code == 401

    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(403, "forbidden"),
    )
    with pytest.raises(DeGiroHTTPError) as forbidden_exc:
        remember_device(http_session)
    assert forbidden_exc.value.status_code == 403

    for bad_body in (
        {"data": None},
        {"data": []},
        "[]",
        "not-json",
        {"data": {"userTokens": ["not-a-dict"]}},
        {"data": {"userTokens": "not-a-list"}},
    ):
        mocker.patch.object(
            http_session,
            "post",
            return_value=_resp(200, bad_body),
        )
        with pytest.raises(DeGiroValidationError):
            remember_device(http_session)

    http_session.close()


def test_logout_sends_put_and_respects_session_ownership():
    session = Mock(spec=requests.Session)
    session.headers = {}
    session.request.return_value = _resp(200, "")

    ok = logout(
        TradingSession(session_id="SID-99", int_account=7), http_session=session
    )
    assert ok is True
    kwargs = session.request.call_args.kwargs
    assert kwargs["method"] == "PUT"
    assert kwargs["url"] == f"{urls.LOGOUT};jsessionid=SID-99"
    assert kwargs["params"] == {"intAccount": 7, "sessionId": "SID-99"}
    session.close.assert_not_called()


def test_credentials_mask_secrets_and_validate_one_of():
    creds = Credentials(
        username="alice",
        password="super-secret-password",
        totp_secret_key="TOTPSECRET",
    )
    assert isinstance(creds.password, SecretStr)
    assert isinstance(creds.totp_secret_key, SecretStr)
    rendered = repr(creds)
    assert "super-secret-password" not in rendered
    assert "TOTPSECRET" not in rendered
    dumped = str(creds.model_dump())
    assert "super-secret-password" not in dumped
    assert "TOTPSECRET" not in dumped

    device = RememberedDevice(
        user_tokens=[{"token": "utok"}],
        device_cookies={"deviceToken": "dcook"},
    )
    device_repr = repr(device)
    assert "utok" not in device_repr
    assert "dcook" not in device_repr

    creds_in_app = Credentials(
        username="alice",
        password="pw",
        in_app_token="INAPPSECRET",
    )
    assert "INAPPSECRET" not in repr(creds_in_app)

    creds_otp = Credentials(
        username="alice",
        password="pw",
        one_time_password="054321",
    )
    assert "054321" not in repr(creds_otp)

    assert "SID-LOGIN" not in repr(LoginSuccess(session_id="SID-LOGIN"))
    assert "ERR-INAPP" not in repr(LoginError(status=12, in_app_token="ERR-INAPP"))
    login_repr = repr(
        Login(
            username="alice",
            password="LOGIN-PW",
            one_time_password="012345",
            in_app_token="LOGIN-INAPP",
            user_tokens=[{"token": "LOGIN-UTOK"}],
        )
    )
    for secret in ("LOGIN-PW", "012345", "LOGIN-INAPP", "LOGIN-UTOK"):
        assert secret not in login_repr

    for invalid_combo in (
        {"totp_secret_key": "SECRET", "one_time_password": "123456"},
        {"totp_secret_key": "SECRET", "in_app_token": "tok"},
        {"one_time_password": "123456", "in_app_token": "tok"},
    ):
        with pytest.raises(ValueError, match="2FA/challenge"):
            Credentials(username="alice", password="pw", **invalid_combo)

    for bad_otp in ("", "   ", True, -1):
        with pytest.raises(ValueError):
            Credentials(
                username="alice",
                password="pw",
                one_time_password=bad_otp,  # type: ignore[arg-type]
            )


def test_authenticate_totp_branch_does_not_leak_in_app_token_or_misclassify(mocker):
    http_session = build_http_session()
    post = mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(400, {"status": 3, "statusText": "bad totp"}),
    )
    mixed = Credentials.model_construct(
        username="alice",
        password=SecretStr("pw"),
        int_account=1,
        totp_secret_key=None,
        one_time_password="012345",
        in_app_token="stale-token",
    )
    with pytest.raises(DeGiroAuthError) as exc_info:
        authenticate(mixed, http_session=http_session)
    assert not isinstance(exc_info.value, InAppApprovalPendingError)
    assert post.call_args.args[0] == f"{urls.LOGIN}/totp"
    assert "inAppToken" not in post.call_args.kwargs["json"]
    http_session.close()


def test_authenticate_rolls_back_external_session_cookies_on_mid_flight_failure(
    mocker,
):
    http_session = requests.Session()
    http_session.cookies.set(
        "JSESSIONID", "PREV-SID", domain="trader.degiro.nl", path="/"
    )

    def fake_post(url, **kwargs):
        http_session.cookies.set(
            "JSESSIONID", "NEW-LEAKED-SID", domain="trader.degiro.nl", path="/"
        )
        return _resp(200, {"sessionId": "NEW-LEAKED-SID"})

    mocker.patch.object(http_session, "post", side_effect=fake_post)
    mocker.patch.object(
        http_session,
        "request",
        side_effect=requests.ConnectionError("intAccount lookup failed"),
    )

    device = RememberedDevice(
        device_id="dev-1",
        device_cookies={"deviceUUID": "dev-1"},
        user_tokens=[],
    )
    with pytest.raises(DeGiroTransportError):
        authenticate(
            Credentials(username="alice", password="pw"),
            device=device,
            http_session=http_session,
            fetch_int_account=True,
        )

    assert (
        http_session.cookies.get("JSESSIONID", domain="trader.degiro.nl") == "PREV-SID"
    )
    assert http_session.cookies.get("deviceUUID", domain="trader.degiro.nl") is None
    http_session.close()


def test_exception_hierarchy_status_code_and_empty_session_id(mocker):
    assert issubclass(CaptchaRequiredError, DeGiroAuthError)
    assert not issubclass(CaptchaRequiredError, ConnectionError)
    assert not issubclass(MaintenanceError, ConnectionError)

    http_session = build_http_session()
    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"sessionId": ""}),
    )
    creds = Credentials(username="alice", password="pw", int_account=1)
    with pytest.raises(DeGiroValidationError):
        authenticate(creds, http_session=http_session)

    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(400, {"status": 6, "statusText": "totp"}),
    )
    with pytest.raises(TwoFactorRequiredError) as exc_info:
        authenticate(creds, http_session=http_session)
    assert exc_info.value.status_code == 400
    http_session.close()
