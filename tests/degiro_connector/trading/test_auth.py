import json
from unittest.mock import Mock

from pydantic import SecretStr, ValidationError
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
    assert creds_int_otp.one_time_password is not None
    assert creds_int_otp.one_time_password.get_secret_value() == "012345"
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
        totp_secret_key="JBSWY3DPEHPK3PXP",
    )
    assert isinstance(creds.password, SecretStr)
    assert isinstance(creds.totp_secret_key, SecretStr)
    rendered = repr(creds)
    assert "super-secret-password" not in rendered
    assert "JBSWY3DPEHPK3PXP" not in rendered
    dumped = str(creds.model_dump())
    assert "super-secret-password" not in dumped
    assert "JBSWY3DPEHPK3PXP" not in dumped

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
        {"totp_secret_key": "JBSWY3DPEHPK3PXP", "one_time_password": "123456"},
        {"totp_secret_key": "JBSWY3DPEHPK3PXP", "in_app_token": "tok"},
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
        user_tokens=[{"token": "utok"}],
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


def test_authenticate_preserves_jsessionid_cookie_for_remember_device(mocker):
    http_session = build_http_session()
    seen_remember_cookie: dict[str, str | None] = {}

    def fake_post(url, **kwargs):
        if url.endswith("/login"):
            resp = _resp(200, {"sessionId": "LOGIN-SID"})
            http_session.cookies.set(
                "JSESSIONID",
                "LOGIN-SID",
                domain="trader.degiro.nl",
                path="/",
            )
            return resp
        if url.endswith("/remember-me"):
            seen_remember_cookie["jsessionid"] = http_session.cookies.get(
                "JSESSIONID", domain="trader.degiro.nl"
            )
            return _resp(200, {"data": {"userTokens": [{"token": "tok-1"}]}})
        raise AssertionError(f"Unexpected POST url: {url}")

    def fake_request(method, url, **kwargs):
        assert method == "GET"
        assert "client" in url
        return _resp(200, {"data": {"intAccount": 123456}})

    mocker.patch.object(http_session, "post", side_effect=fake_post)
    mocker.patch.object(http_session, "request", side_effect=fake_request)

    creds = Credentials(username="alice", password="pw")
    session = authenticate(creds, http_session=http_session)
    assert session.int_account == 123456
    assert (
        http_session.cookies.get("JSESSIONID", domain="trader.degiro.nl") == "LOGIN-SID"
    )

    device = remember_device(http_session)
    assert seen_remember_cookie["jsessionid"] == "LOGIN-SID"
    assert device.user_tokens == [{"token": "tok-1"}]
    http_session.close()


def test_auth_post_disables_redirects_and_redacts_all_secrets(mocker):
    http_session = build_http_session()
    seen_kwargs: list[dict[str, object]] = []

    def post_otp_error(url, **kwargs):
        seen_kwargs.append(kwargs)
        raise requests.ConnectionError("failed OTP=654321 PW=hunter2")

    mocker.patch.object(http_session, "post", side_effect=post_otp_error)
    with pytest.raises(DeGiroTransportError) as otp_exc:
        authenticate(
            Credentials(
                username="alice",
                password="hunter2",
                one_time_password="654321",
                int_account=1,
            ),
            http_session=http_session,
        )
    assert seen_kwargs[-1]["allow_redirects"] is False
    assert "654321" not in str(otp_exc.value)
    assert "hunter2" not in str(otp_exc.value)

    def post_in_app_error(url, **kwargs):
        seen_kwargs.append(kwargs)
        raise requests.ConnectionError("failed tok=INAPP-TOK-99")

    mocker.patch.object(http_session, "post", side_effect=post_in_app_error)
    with pytest.raises(DeGiroTransportError) as in_app_exc:
        authenticate(
            Credentials(
                username="alice",
                password="pw",
                in_app_token="INAPP-TOK-99",
                int_account=1,
            ),
            http_session=http_session,
        )
    assert seen_kwargs[-1]["allow_redirects"] is False
    assert "INAPP-TOK-99" not in str(in_app_exc.value)

    def post_device_error(url, **kwargs):
        seen_kwargs.append(kwargs)
        raise requests.ConnectionError("failed dev=DEV-TOK-77")

    mocker.patch.object(http_session, "post", side_effect=post_device_error)
    with pytest.raises(DeGiroTransportError) as dev_exc:
        authenticate(
            Credentials(username="alice", password="pw", int_account=1),
            device=RememberedDevice(
                user_tokens=[{"token": "DEV-TOK-77"}],
                device_cookies={},
            ),
            http_session=http_session,
        )
    assert seen_kwargs[-1]["allow_redirects"] is False
    assert "DEV-TOK-77" not in str(dev_exc.value)

    mocker.patch.object(
        http_session,
        "post",
        side_effect=lambda url, **kw: (
            seen_kwargs.append(kw),
            _resp(200, {"data": {"userTokens": [{"token": "ok"}]}}),
        )[1],
    )
    remember_device(http_session)
    assert seen_kwargs[-1]["allow_redirects"] is False
    http_session.close()


def test_login_success_validation_error_redacts_session_id(mocker):
    http_session = build_http_session()
    bad_payload = '{"sessionId": "SECRET-SID-999", "status": "not-an-int"}'
    resp = requests.Response()
    resp.status_code = 200
    resp.headers["Content-Type"] = "application/json"
    resp._content = bad_payload.encode("utf-8")
    resp.encoding = "utf-8"
    mocker.patch.object(http_session, "post", return_value=resp)

    with pytest.raises(DeGiroValidationError) as exc_info:
        authenticate(
            Credentials(username="alice", password="pw", int_account=1),
            http_session=http_session,
        )
    assert "SECRET-SID-999" not in str(exc_info.value.raw_data)
    assert "SECRET-SID-999" not in str(exc_info.value)
    http_session.close()


def test_logout_is_idempotent_and_preserves_external_cookies(mocker):
    http_session = build_http_session()
    http_session.cookies.set(
        "JSESSIONID", "KEEP-ME", domain="trader.degiro.nl", path="/"
    )
    mocker.patch.object(http_session, "request", return_value=_resp(401, "expired"))
    assert logout(TradingSession("SID-1", 1), http_session=http_session) is True
    assert (
        http_session.cookies.get("JSESSIONID", domain="trader.degiro.nl") == "KEEP-ME"
    )
    http_session.close()


def test_credentials_and_device_strict_boundary_validation():
    with pytest.raises(ValidationError):
        Credentials.model_validate(
            {"username": "a", "password": "pw", "totp_secret": "typo"}
        )
    with pytest.raises(ValidationError):
        Credentials(username="   ", password="pw")
    with pytest.raises(ValidationError):
        Credentials(username="a", password="pw", in_app_token="   ")
    with pytest.raises(ValidationError) as bad_b32:
        Credentials(username="a", password="pw", totp_secret_key="NOT!BASE32!!!")
    assert "NOT!BASE32!!!" not in str(bad_b32.value)
    with pytest.raises(ValidationError):
        RememberedDevice.model_validate(
            {"user_tokens": [], "device_cookies": {}, "extra_field": 1}
        )


def test_invalid_secret_models_do_not_print_their_input():
    with pytest.raises(ValidationError) as creds_exc:
        Credentials.model_validate(
            {"password": "hunter2", "totp_secret_key": "JBSWY3DP"}
        )
    assert "username" in str(creds_exc.value)
    assert "hunter2" not in str(creds_exc.value)
    assert "JBSWY3DP" not in str(creds_exc.value)

    with pytest.raises(ValidationError) as device_exc:
        RememberedDevice.model_validate({"device_cookies": {"deviceToken": "tok-9"}})
    assert "tok-9" not in str(device_exc.value)


def test_login_network_errors_do_not_carry_the_password():
    class OfflineSession(requests.Session):
        def send(self, request, **kwargs):
            raise requests.ConnectionError("offline", request=request)

    with pytest.raises(DeGiroTransportError, match="offline") as login_exc:
        authenticate(
            Credentials(username="u", password=SecretStr("hunter2")),
            http_session=OfflineSession(),
        )
    with pytest.raises(DeGiroTransportError, match="offline") as device_exc:
        remember_device(OfflineSession())

    for error in (login_exc.value, device_exc.value):
        assert isinstance(error.cause, requests.ConnectionError)
        assert error.cause.request is None
        assert error.__context__ is None


@pytest.mark.parametrize(
    "timestamp", ["2026-01-01T12:34:56.789+00:00", "2026-01-01", 1767270896789, "?"]
)
def test_login_error_timestamp_never_hides_the_reason(mocker, timestamp):
    http_session = build_http_session()
    body = {"status": 6, "statusText": "totpNeeded", "timestamp": timestamp}
    mocker.patch.object(http_session, "post", return_value=_resp(400, body))

    with pytest.raises(TwoFactorRequiredError):
        authenticate(
            Credentials(username="u", password=SecretStr("p")),
            http_session=http_session,
        )


def test_credentials_normalizes_totp_and_enforces_account_and_password_bounds(mocker):
    creds = Credentials(
        username="alice",
        password=" pw ",
        totp_secret_key="jbsw y3dp ehpk 3pxp jbsw y3dp ehpk 3pxp",
        int_account=42,
    )
    assert creds.password.get_secret_value() == " pw "
    assert creds.totp_secret_key is not None
    assert creds.totp_secret_key.get_secret_value() == (
        "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
    )

    http_session = build_http_session()
    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"sessionId": "SID-TOTP"}),
    )
    session = authenticate(creds, http_session=http_session)
    assert session.session_id == "SID-TOTP"
    http_session.close()

    with pytest.raises(ValidationError) as short_exc:
        Credentials(username="alice", password="pw", totp_secret_key="JBSWY3DP")
    assert "JBSWY3DP" not in str(short_exc.value)

    for bad_account in (0, -1, True, False):
        with pytest.raises(ValidationError):
            Credentials(username="alice", password="pw", int_account=bad_account)

    with pytest.raises(ValidationError):
        Credentials(username="alice", password="")


def test_remember_device_rejects_3xx_and_redacts_secrets(mocker):
    http_session = build_http_session()
    http_session.cookies.set("JSESSIONID", "SESS-COOKIE-99", domain="trader.degiro.nl")
    http_session.cookies.set("deviceUUID", "UUID-COOKIE-88", domain="trader.degiro.nl")
    http_session.cookies.set("deviceToken", "TOK-COOKIE-77", domain="trader.degiro.nl")

    # 302 redirect must be DeGiroHTTPError, not DeGiroValidationError
    mocker.patch.object(http_session, "post", return_value=_resp(302, "redirect"))
    with pytest.raises(DeGiroHTTPError) as redir_exc:
        remember_device(http_session)
    assert redir_exc.value.status_code == 302

    # Validation error / malformed JSON must not leak userTokens
    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(
            200, '{"data":{"userTokens":[{"token":"SUPER-SECRET-TOK"}]}}'[:-1]
        ),
    )
    with pytest.raises(DeGiroValidationError) as bad_json:
        remember_device(http_session)
    assert "SUPER-SECRET-TOK" not in str(bad_json.value.raw_data)
    assert "SUPER-SECRET-TOK" not in str(bad_json.value)

    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(
            200, {"data": {"userTokens": [{"token": "SUPER-SECRET-TOK"}]}}
        ),
    )
    # Force RememberedDevice validation error via invalid cookie value type/empty
    mocker.patch(
        "degiro_connector.trading.auth.RememberedDevice",
        side_effect=ValidationError.from_exception_data(
            "RememberedDevice",
            [],
        ),
    )
    with pytest.raises(DeGiroValidationError) as val_exc:
        remember_device(http_session)
    assert "SUPER-SECRET-TOK" not in str(val_exc.value.raw_data)
    mocker.stopall()

    # Transport error redacts session/device cookies
    mocker.patch.object(
        http_session,
        "post",
        side_effect=requests.ConnectionError(
            "err SESS-COOKIE-99 UUID-COOKIE-88 TOK-COOKIE-77"
        ),
    )
    with pytest.raises(DeGiroTransportError) as net_exc:
        remember_device(http_session)
    for secret in ("SESS-COOKIE-99", "UUID-COOKIE-88", "TOK-COOKIE-77"):
        assert secret not in str(net_exc.value)

    # device_id is hidden from repr
    device = RememberedDevice(
        user_tokens=[{"token": "u1"}],
        device_cookies={"deviceUUID": "uuid-99"},
        device_id="uuid-99",
    )
    assert "uuid-99" not in repr(device)
    http_session.close()


def test_authenticate_redacts_generated_otp_longest_first_and_in_app_token(mocker):
    http_session = build_http_session()
    totp_key = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
    sent_otps: list[str] = []

    def post_totp_err(url, **kwargs):
        sent_otp = kwargs["json"]["oneTimePassword"]
        sent_otps.append(sent_otp)
        raise requests.ConnectionError(f"failed totp={sent_otp}")

    mocker.patch.object(http_session, "post", side_effect=post_totp_err)
    with pytest.raises(DeGiroTransportError) as totp_exc:
        authenticate(
            Credentials(
                username="alice",
                password="pw",
                totp_secret_key=totp_key,
                int_account=1,
            ),
            http_session=http_session,
        )
    assert len(sent_otps) == 1
    assert sent_otps[0] not in str(totp_exc.value)
    assert "[REDACTED]" in str(totp_exc.value)

    # Longest-first redaction prevents substring leak; short metadata is not scrubbed
    mocker.patch.object(
        http_session,
        "post",
        side_effect=requests.ConnectionError(
            "pw=secret tok=prefix-secret-suffix meta=ok flag=1 dev=TOK-LONG-99"
        ),
    )
    with pytest.raises(DeGiroTransportError) as order_exc:
        authenticate(
            Credentials(
                username="alice",
                password="secret",
                in_app_token="prefix-secret-suffix",
                int_account=1,
            ),
            device=RememberedDevice(
                user_tokens=[{"token": "TOK-LONG-99", "status": "ok", "ver": "1"}],
                device_cookies={},
            ),
            http_session=http_session,
        )
    msg = str(order_exc.value)
    assert "secret" not in msg
    assert "prefix-" not in msg
    assert "-suffix" not in msg
    assert "TOK-LONG-99" not in msg
    assert "meta=ok" in msg
    assert "flag=1" in msg

    # Non-200 malformed JSON redacts inAppToken
    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(400, '{"status": 12, "inAppToken": "SECRET-INAPP", "bad":'),
    )
    with pytest.raises(DeGiroHTTPError) as http_exc:
        authenticate(
            Credentials(username="alice", password="pw", int_account=1),
            http_session=http_session,
        )
    assert "SECRET-INAPP" not in http_exc.value.response_text
    assert "[REDACTED]" in http_exc.value.response_text
    http_session.close()


@pytest.mark.parametrize("bad_sid", ["bad;sid", "bad sid"])
def test_authenticate_rejects_invalid_session_id_as_validation_error(mocker, bad_sid):
    http_session = build_http_session()
    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"sessionId": bad_sid}),
    )
    with pytest.raises(DeGiroValidationError) as exc_info:
        authenticate(
            Credentials(username="alice", password="pw", int_account=1),
            http_session=http_session,
        )
    assert bad_sid not in str(exc_info.value.raw_data)
    http_session.close()


@pytest.mark.parametrize("bad_account", [0, -5])
def test_authenticate_rejects_non_positive_resolved_int_account(mocker, bad_account):
    http_session = build_http_session()
    mocker.patch.object(
        http_session,
        "post",
        return_value=_resp(200, {"sessionId": "SID-OK"}),
    )
    mocker.patch.object(
        http_session,
        "request",
        return_value=_resp(200, {"data": {"intAccount": bad_account}}),
    )
    with pytest.raises(DeGiroValidationError):
        authenticate(
            Credentials(username="alice", password="pw"),
            http_session=http_session,
        )
    http_session.close()


def test_failed_login_rolls_back_only_degiro_cookies(mocker):
    http_session = requests.Session()
    http_session.cookies.set("JSESSIONID", "OLD", domain="trader.degiro.nl")
    http_session.cookies.set("other", "before", domain="example.com")

    def fake_post(url, **kwargs):
        http_session.cookies.set("JSESSIONID", "NEW", domain="trader.degiro.nl")
        http_session.cookies.set("deviceToken", "NEW", domain=".degiro.nl")
        http_session.cookies.set("other", "after", domain="example.com")
        return _resp(500, "down")

    mocker.patch.object(http_session, "post", side_effect=fake_post)
    with pytest.raises(DeGiroHTTPError):
        authenticate(
            Credentials(username="alice", password="pw"), http_session=http_session
        )
    assert {cookie.name: cookie.value for cookie in http_session.cookies} == {
        "JSESSIONID": "OLD",
        "other": "after",
    }


def test_remember_device_reads_cookies_under_lock_and_ignores_domainless(mocker):
    http_session = requests.Session()
    http_session.cookies.set("deviceUUID", "UUID-1", domain="trader.degiro.nl")
    http_session.cookies.set("deviceToken", "STRAY")
    lock = Mock(wraps=http_session.cookies._cookies_lock)
    lock.__enter__ = Mock(side_effect=lambda: lock.acquire())
    lock.__exit__ = Mock(side_effect=lambda *args: lock.release())
    http_session.cookies._cookies_lock = lock
    response = _resp(200, {"userTokens": [{"token": "tok"}]})
    mocker.patch.object(http_session, "post", return_value=response)

    device = remember_device(http_session)
    assert device.device_cookies == {"deviceUUID": "UUID-1"}
    assert lock.__enter__.call_count >= 2


def test_remember_device_accepts_a_session_without_cookie_jar():
    http_session = Mock(spec=requests.Session, headers={}, cookies={})
    http_session.post.return_value = _resp(200, {"userTokens": [{"token": "tok"}]})
    assert remember_device(http_session).device_cookies == {}


_SECRET_VALUES = {
    "password": "PASSWORD-1",
    "totp_secret_key": "JBSWY3DPEHPK3PXP",
    "one_time_password": "054321",
    "in_app_token": "INAPP-TOKEN-1",
}


@pytest.mark.parametrize("wrap", [str, SecretStr], ids=["str", "SecretStr"])
@pytest.mark.parametrize("copied", [False, True], ids=["constructor", "model_copy"])
@pytest.mark.parametrize("field", _SECRET_VALUES)
def test_credentials_never_dump_a_secret(field, copied, wrap):
    secret = _SECRET_VALUES[field]
    values = {"username": "alice", "password": "pw"}
    if copied:
        creds = Credentials(**values).model_copy(update={field: wrap(secret)})
    else:
        creds = Credentials(**{**values, field: wrap(secret)})

    assert getattr(creds, field).get_secret_value() == secret
    for text in (repr(creds), str(creds.model_dump()), creds.model_dump_json()):
        assert secret not in text


@pytest.mark.parametrize(
    "field, wire_name",
    [("one_time_password", "oneTimePassword"), ("in_app_token", "inAppToken")],
)
def test_a_wrapped_challenge_is_sent_in_clear_and_redacted_from_errors(
    mocker, field, wire_name
):
    secret = _SECRET_VALUES[field]
    http_session = requests.Session()
    post = mocker.patch.object(
        http_session, "post", side_effect=requests.ConnectionError(f"sent {secret}")
    )
    creds = Credentials(username="alice", password="pw").model_copy(
        update={field: secret}
    )
    with pytest.raises(DeGiroTransportError) as exc_info:
        authenticate(creds, http_session=http_session)
    assert post.call_args.kwargs["json"][wire_name] == secret
    assert secret not in str(exc_info.value)


def test_model_copy_keeps_cleared_and_ordinary_fields():
    creds = Credentials(username="alice", password="pw", one_time_password="054321")
    copied = creds.model_copy(update={"one_time_password": None, "int_account": 7})
    assert copied.one_time_password is None
    assert (copied.int_account, copied.username) == (7, "alice")
    assert copied.password == creds.password


def test_model_copy_accepts_a_numeric_one_time_password(mocker):
    http_session = requests.Session()
    post = mocker.patch.object(
        http_session, "post", return_value=_resp(200, {"sessionId": "S"})
    )
    creds = Credentials(username="alice", password="pw", int_account=1)
    authenticate(
        creds.model_copy(update={"one_time_password": 123456}),
        http_session=http_session,
    )
    assert post.call_args.kwargs["json"]["oneTimePassword"] == "123456"
