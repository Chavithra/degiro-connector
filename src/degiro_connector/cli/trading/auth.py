"""Session lifecycle commands (``degiro-connector trading auth``)."""

from __future__ import annotations

import shlex
import sys
import time
from typing import Annotated

import cyclopts
import requests
from cyclopts import Parameter

from degiro_connector.cli.files import prompt_stderr
from degiro_connector.cli.output import emit_result, validate_output_options
from degiro_connector.cli.query import OutputFormatError
from degiro_connector.cli.trading.runtime import (
    CliContext,
    delete_saved_session,
    get_context,
    load_device_of,
    resolve_allowed_operations,
    resolve_credentials,
    resolve_session_with_source,
    save_session,
)
from degiro_connector.core.exceptions import (
    InAppApprovalPendingError,
    InAppApprovalRequiredError,
    SessionExpiredError,
    TwoFactorRequiredError,
)
from degiro_connector.trading.auth import authenticate, logout as api_logout
from degiro_connector.trading.client import TradingClient
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.login import RememberedDevice
from degiro_connector.trading.models.session import TradingSession

auth_app = cyclopts.App(
    name="auth",
    help="Manage DEGIRO login sessions (session.json).",
)


def _handle_two_factor(
    credentials: Credentials,
    *,
    device: RememberedDevice | None,
    http_session: requests.Session | None,
    request_timeout: float,
) -> TradingSession:
    code_raw = prompt_stderr("6-digit OTP: ").strip()
    if not code_raw:
        raise ValueError("OTP code must not be empty.")
    otp_creds = credentials.model_copy(
        update={
            "one_time_password": code_raw,
            "totp_secret_key": None,
            "in_app_token": None,
        }
    )
    return authenticate(
        otp_creds,
        device=device,
        http_session=http_session,
        request_timeout=request_timeout,
    )


def _poll_in_app_approval(
    poll_creds: Credentials,
    *,
    device: RememberedDevice | None,
    http_session: requests.Session | None,
    request_timeout: float,
    poll_interval: float,
    poll_timeout: float,
) -> TradingSession:
    deadline = time.monotonic() + poll_timeout
    while True:
        try:
            return authenticate(
                poll_creds,
                device=device,
                http_session=http_session,
                request_timeout=request_timeout,
            )
        except InAppApprovalPendingError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(poll_interval)


def _handle_in_app_approval(
    credentials: Credentials,
    *,
    in_app_token: str | None,
    device: RememberedDevice | None,
    http_session: requests.Session | None,
    request_timeout: float,
    wait_in_app: bool,
    poll_interval: float,
    poll_timeout: float,
) -> TradingSession:
    poll_creds = credentials.model_copy(
        update={
            "in_app_token": in_app_token,
            "totp_secret_key": None,
            "one_time_password": None,
        }
    )
    if wait_in_app:
        return _poll_in_app_approval(
            poll_creds,
            device=device,
            http_session=http_session,
            request_timeout=request_timeout,
            poll_interval=poll_interval,
            poll_timeout=poll_timeout,
        )
    prompt_stderr("Approve login in the DEGIRO app, then press Enter...")
    return authenticate(
        poll_creds,
        device=device,
        http_session=http_session,
        request_timeout=request_timeout,
    )


def perform_interactive_login(
    credentials: Credentials,
    *,
    device: RememberedDevice | None = None,
    http_session: requests.Session | None = None,
    request_timeout: float = 30.0,
    wait_in_app: bool = False,
    poll_interval: float = 2.0,
    poll_timeout: float = 120.0,
) -> TradingSession:
    """Authenticate handling optional 2FA OTP and in-app approval flows."""
    try:
        return authenticate(
            credentials,
            device=device,
            http_session=http_session,
            request_timeout=request_timeout,
        )
    except TwoFactorRequiredError:
        if not sys.stdin.isatty():
            raise
        return _handle_two_factor(
            credentials,
            device=device,
            http_session=http_session,
            request_timeout=request_timeout,
        )
    except InAppApprovalRequiredError as err:
        if not wait_in_app and not sys.stdin.isatty():
            raise
        return _handle_in_app_approval(
            credentials,
            in_app_token=err.in_app_token,
            device=device,
            http_session=http_session,
            request_timeout=request_timeout,
            wait_in_app=wait_in_app,
            poll_interval=poll_interval,
            poll_timeout=poll_timeout,
        )


def _reject_output_options(ctx: CliContext) -> None:
    """``--print-env`` writes shell code to stdout: nothing may reshape it."""
    if any(
        option is not None
        for option in (
            ctx.out,
            ctx.output_override,
            ctx.query,
            ctx.query_preset,
            ctx.columns,
        )
    ):
        raise OutputFormatError(
            "--print-env cannot be combined with --out, --output, --query, "
            "--query-preset, or --columns."
        )


@auth_app.command(name="login")
def login(
    *,
    username: str | None = None,
    otp: str | None = None,
    wait_in_app: Annotated[
        bool,
        Parameter(help="Poll until DEGIRO in-app approval completes."),
    ] = False,
    no_save: Annotated[
        bool,
        Parameter(help="Do not write session.json."),
    ] = False,
    print_env: Annotated[
        bool,
        Parameter(help="Print shell export lines for session variables."),
    ] = False,
) -> None:
    """Authenticate and save ``session.json`` (0600) by default."""
    ctx = get_context()
    if print_env:
        _reject_output_options(ctx)
    else:
        validate_output_options(ctx, command_id="auth.login")
    creds = resolve_credentials(ctx, username=username, otp=otp, prompt_if_tty=True)
    if creds is None:
        raise SessionExpiredError(
            "No credentials found. Set DEGIRO_USERNAME/DEGIRO_PASSWORD, "
            "run 'degiro-connector trading config-setup', or run login interactively."
        )
    session = perform_interactive_login(
        creds,
        device=load_device_of(ctx, creds.username),
        request_timeout=ctx.request_timeout,
        wait_in_app=wait_in_app,
    )
    if not no_save:
        save_session(ctx.session_file, session, username=creds.username)

    if print_env:
        sys.stdout.write(
            f"export DEGIRO_SESSION_ID={shlex.quote(session.session_id)}\n"
        )
        if session.int_account is not None:
            sys.stdout.write(f"export DEGIRO_INT_ACCOUNT={session.int_account}\n")
        return

    emit_result(
        {
            "logged_in": True,
            "int_account": session.int_account,
            "session_saved": not no_save,
            "session_file": str(ctx.session_file),
        },
        ctx=ctx,
        command_id="auth.login",
    )


@auth_app.command(name="status")
def status(
    *,
    verify: Annotated[
        bool,
        Parameter(help="Call account.get_client_details() to verify the session."),
    ] = False,
) -> None:
    """Show active session source and account id (never prints session_id)."""
    ctx = get_context()
    validate_output_options(ctx, command_id="auth.status")
    source, session = resolve_session_with_source(ctx)
    payload: dict[str, object] = {
        "source": source,
        "session_file": str(ctx.session_file),
        "exists": ctx.session_file.exists(),
        "int_account": session.int_account if session is not None else None,
        "device_saved": ctx.device_file.exists(),
    }
    if verify:
        if session is None:
            raise SessionExpiredError(
                "No active session to verify. "
                "Run 'degiro-connector trading auth login'."
            )
        with TradingClient(
            trading_session=session,
            request_timeout=ctx.request_timeout,
            allowed_operations=resolve_allowed_operations(ctx),
        ) as client:
            details = client.account.get_client_details()
        payload["verified"] = True
        data = details.get("data") if isinstance(details, dict) else None
        if isinstance(data, dict) and "username" in data:
            payload["username"] = data["username"]
    emit_result(payload, ctx=ctx, command_id="auth.status")


@auth_app.command(name="logout")
def logout() -> None:
    """Terminate the active session on DEGIRO and delete ``session.json`` only."""
    ctx = get_context()
    validate_output_options(ctx, command_id="auth.logout")
    source, session = resolve_session_with_source(ctx, any_owner=True)
    if session is None:
        emit_result(
            {"logged_out": False, "session_file_removed": False},
            ctx=ctx,
            command_id="auth.logout",
        )
        return
    try:
        logged_out = api_logout(session, request_timeout=ctx.request_timeout)
    except SessionExpiredError:
        logged_out = False
    removed = delete_saved_session(ctx.session_file) if source == "file" else False
    emit_result(
        {
            "logged_out": logged_out,
            "session_file_removed": removed,
        },
        ctx=ctx,
        command_id="auth.logout",
    )
