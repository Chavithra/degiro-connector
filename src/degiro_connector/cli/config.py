"""Unified one-time setup and configuration inspection commands."""

from __future__ import annotations

from dataclasses import replace
import getpass
import sys
from pathlib import Path
from typing import Annotated

import cyclopts
from cyclopts import Parameter
from pydantic import SecretStr

from degiro_connector.cli.auth import perform_interactive_login
from degiro_connector.cli.output import emit_result
from degiro_connector.cli.renderers import normalize_csv_delimiter
from degiro_connector.cli.runtime import (
    ALLOWLIST_PRESETS,
    VALID_OUTPUT_FORMATS,
    CliContext,
    OutputFormat,
    delete_saved_credentials,
    delete_saved_device,
    get_context,
    load_cli_config,
    load_saved_credentials,
    load_saved_device,
    load_saved_session,
    parse_allowlist,
    parse_output_format,
    resolve_credentials,
    resolve_session_with_source,
    save_cli_config,
    save_credentials,
    save_device,
    save_session,
    validate_timeout,
)
from degiro_connector.core.exceptions import SessionExpiredError
from degiro_connector.trading.auth import remember_device
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.transport import build_http_session

config_app = cyclopts.App(
    name="config",
    help="Inspect CLI configuration and file paths.",
)


def _prompt_text(label: str, current: str | None) -> str | None:
    hint = current if current is not None else "none"
    raw = input(f"{label} [{hint}]: ").strip()
    if raw == "":
        return current
    if raw == "-":
        return None
    return raw


def _prompt_secret(
    label: str,
    current: str | None,
    *,
    required: bool = False,
) -> str | None:
    if current is not None:
        hint = (
            "*** — Enter to keep"
            if required
            else "*** — Enter to keep, '-' to clear"
        )
    else:
        hint = "required" if required else "none — Enter to skip"
    raw = getpass.getpass(f"{label} [{hint}]: ").strip()
    if raw == "":
        if required and current is None:
            raise ValueError(f"{label} is required.")
        return current
    if raw == "-" and not required:
        return None
    return raw


def _prompt_bool(label: str, current: bool) -> bool:
    hint = "y" if current else "n"
    raw = input(f"{label} (y/n) [{hint}]: ").strip().lower()
    if raw == "":
        return current
    if raw in ("y", "yes", "true", "1"):
        return True
    if raw in ("n", "no", "false", "0"):
        return False
    raise ValueError(f"Invalid yes/no value for {label}: {raw!r}")


def _prompt_float(label: str, current: float) -> float:
    raw = input(f"{label} [{current}]: ").strip()
    if raw == "":
        return current
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid number for {label}: {raw!r}") from exc


def _prompt_allowlist(current: str) -> str:
    choices = ", ".join(ALLOWLIST_PRESETS)
    raw = input(f"allowlist ({choices}) [{current}]: ").strip()
    value = current if raw == "" else raw
    parse_allowlist(value)
    return value


def _prompt_output_format(current: OutputFormat) -> OutputFormat:
    choices = ", ".join(VALID_OUTPUT_FORMATS)
    raw = input(f"output ({choices}) [{current}]: ").strip()
    return current if raw == "" else parse_output_format(raw)


def _prompt_csv_delimiter(current: str) -> str:
    hint = "tab" if current == "\t" else current
    raw = input(f"csv delimiter [{hint}]: ").strip()
    return current if raw == "" else normalize_csv_delimiter(raw)


def _prompt_int(label: str, current: int | None) -> int | None:
    raw = _prompt_text(label, str(current) if current is not None else None)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid integer for {label}: {raw!r}") from exc


def _prompt_credentials(
    *,
    existing: Credentials | None = None,
    username: str | None = None,
    int_account: int | None = None,
    allow_blank_username: bool = False,
) -> Credentials | None:
    cur_user = username if username is not None else (
        existing.username if existing is not None else None
    )
    user = (
        username
        if username is not None
        else _prompt_text("DEGIRO username", cur_user)
    )
    if not user:
        if allow_blank_username:
            return None
        raise ValueError("Username is required.")
    cur_pass = (
        existing.password.get_secret_value() if existing is not None else None
    )
    password = _prompt_secret(
        "DEGIRO password",
        cur_pass,
        required=True,
    )
    if not password:
        raise ValueError("Password is required.")
    cur_totp = (
        existing.totp_secret_key.get_secret_value()
        if existing is not None and existing.totp_secret_key is not None
        else None
    )
    totp = _prompt_secret("TOTP secret key", cur_totp, required=False)
    cur_acct = (
        int_account
        if int_account is not None
        else (existing.int_account if existing is not None else None)
    )
    acct = (
        int_account
        if int_account is not None
        else _prompt_int("int_account", cur_acct)
    )
    return Credentials(
        username=user,
        password=SecretStr(password),
        totp_secret_key=SecretStr(totp) if totp else None,
        int_account=acct,
    )


def _do_remember_device(
    ctx: CliContext,
    summary: dict[str, object],
    *,
    request_timeout: float,
    wait_in_app: bool,
    int_account: int | None = None,
) -> None:
    effective_ctx = (
        replace(ctx, int_account=int_account) if int_account is not None else ctx
    )
    creds_obj = resolve_credentials(effective_ctx, prompt_if_tty=True)
    if creds_obj is None:
        raise SessionExpiredError("No credentials available to register device.")
    with build_http_session() as http_session:
        session = perform_interactive_login(
            creds_obj,
            device=None,
            http_session=http_session,
            request_timeout=request_timeout,
            wait_in_app=wait_in_app,
        )
        device = remember_device(
            http_session,
            request_timeout=request_timeout,
        )
    save_device(ctx.device_file, device)
    save_session(ctx.session_file, session)
    summary["device_file"] = {
        "path": str(ctx.device_file),
        "action": "saved",
        "device_id": device.device_id,
    }
    summary["session_file"] = {
        "path": str(ctx.session_file),
        "action": "saved",
        "int_account": session.int_account,
    }


def _do_login(
    ctx: CliContext,
    summary: dict[str, object],
    *,
    request_timeout: float,
    wait_in_app: bool,
    int_account: int | None = None,
) -> None:
    effective_ctx = (
        replace(ctx, int_account=int_account) if int_account is not None else ctx
    )
    creds_obj = resolve_credentials(effective_ctx, prompt_if_tty=True)
    if creds_obj is None:
        raise SessionExpiredError("No credentials available to log in.")
    existing_device = load_saved_device(ctx.device_file)
    session = perform_interactive_login(
        creds_obj,
        device=existing_device,
        request_timeout=request_timeout,
        wait_in_app=wait_in_app,
    )
    save_session(ctx.session_file, session)
    summary["session_file"] = {
        "path": str(ctx.session_file),
        "action": "saved",
        "int_account": session.int_account,
    }


def _run_interactive_wizard(
    ctx: CliContext,
    summary: dict[str, object],
    *,
    int_account: int | None = None,
    wait_in_app: bool,
) -> None:
    sys.stderr.write(
        f"Setup ({ctx.config_dir}) — Enter keeps current, '-' clears optional:\n"
    )

    # 1. Credentials (flat inline prompts; blank username skips credentials)
    existing_creds = load_saved_credentials(ctx.credentials_file)
    new_creds = _prompt_credentials(
        existing=existing_creds,
        int_account=int_account,
        allow_blank_username=True,
    )
    if new_creds is not None:
        if existing_creds is not None and new_creds == existing_creds:
            summary["credentials_file"] = {
                "path": str(ctx.credentials_file),
                "action": "kept",
            }
        else:
            save_credentials(ctx.credentials_file, new_creds)
            summary["credentials_file"] = {
                "path": str(ctx.credentials_file),
                "action": "saved",
            }
    else:
        summary["credentials_file"] = {
            "path": str(ctx.credentials_file),
            "action": "kept" if existing_creds is not None else "absent",
        }

    # 2. Config (flat inline prompts)
    current = load_cli_config(ctx.config_file)
    chosen_allowlist = _prompt_allowlist(current.allowlist)
    chosen_output = _prompt_output_format(current.output)
    chosen_delimiter = (
        _prompt_csv_delimiter(current.csv_delimiter)
        if chosen_output == "csv"
        else current.csv_delimiter
    )
    updated = current.model_copy(
        update={
            "allowlist": chosen_allowlist,
            "output": chosen_output,
            "csv_delimiter": chosen_delimiter,
            "timeout": validate_timeout(
                _prompt_float("timeout (seconds)", current.timeout)
            ),
            "pretty_json": _prompt_bool("pretty JSON", current.pretty_json),
            "rich_help": _prompt_bool("rich --help", current.rich_help),
            "auto_login": _prompt_bool("auto-login", current.auto_login),
        }
    )
    if ctx.config_file.exists() and updated == current:
        summary["config_file"] = {"path": str(ctx.config_file), "action": "kept"}
    else:
        save_cli_config(ctx.config_file, updated)
        summary["config_file"] = {"path": str(ctx.config_file), "action": "updated"}

    # 3. Device & 4. Session (two flat yes/no prompts)
    if _prompt_bool("remember device now", False):
        _do_remember_device(
            ctx,
            summary,
            request_timeout=updated.timeout,
            wait_in_app=wait_in_app,
            int_account=int_account,
        )
        return

    summary["device_file"] = {
        "path": str(ctx.device_file),
        "action": "kept" if ctx.device_file.exists() else "absent",
    }
    existing_session = load_saved_session(ctx.session_file)
    if _prompt_bool("log in now", existing_session is None):
        _do_login(
            ctx,
            summary,
            request_timeout=updated.timeout,
            wait_in_app=wait_in_app,
            int_account=int_account,
        )
    else:
        summary["session_file"] = {
            "path": str(ctx.session_file),
            "action": "kept" if existing_session is not None else "absent",
        }


def run_setup(
    *,
    timeout: Annotated[
        float | None,
        Parameter(help="Default HTTP timeout in seconds (config.json)."),
    ] = None,
    pretty_json: Annotated[
        bool | None,
        Parameter(
            help="Format JSON output with indentation by default (config.json)."
        ),
    ] = None,
    rich_help: Annotated[
        bool | None,
        Parameter(
            help="Use Rich styling for --help in terminals (config.json)."
        ),
    ] = None,
    allowlist: Annotated[
        str | None,
        Parameter(
            help=(
                "Default operation allowlist preset(s) in config.json "
                "(all, read-only, read, order-check, workspace-write, "
                "trade, no-trades)."
            ),
        ),
    ] = None,
    output: Annotated[
        str | None,
        Parameter(
            help="Default output format in config.json (table, json, csv).",
        ),
    ] = None,
    csv_delimiter: Annotated[
        str | None,
        Parameter(
            help="Default CSV delimiter in config.json (e.g. ',', ';', 'tab').",
        ),
    ] = None,
    auto_login: Annotated[
        bool | None,
        Parameter(
            help=(
                "Automatically log in and save session.json when no active "
                "session exists (config.json)."
            ),
        ),
    ] = None,
    username: Annotated[
        str | None,
        Parameter(help="Username for interactive credentials.json setup."),
    ] = None,
    import_credentials: Annotated[
        Path | None,
        Parameter(
            help="Import credentials JSON file into credentials.json (0600)."
        ),
    ] = None,
    clear_credentials: Annotated[
        bool,
        Parameter(help="Delete credentials.json."),
    ] = False,
    remember_device_flag: Annotated[
        bool,
        Parameter(
            name="--remember-device",
            help="Log in and save RememberedDevice to device.json (0600).",
        ),
    ] = False,
    forget_device: Annotated[
        bool,
        Parameter(help="Delete device.json."),
    ] = False,
    login_now: Annotated[
        bool,
        Parameter(
            name="--login",
            help="Authenticate now and save session.json (0600).",
        ),
    ] = False,
    session_id: Annotated[
        str | None,
        Parameter(help="Save an existing session_id directly into session.json."),
    ] = None,
    int_account: Annotated[
        int | None,
        Parameter(help="Account ID stored with credentials.json or session.json."),
    ] = None,
    wait_in_app: Annotated[
        bool,
        Parameter(help="Poll until DEGIRO in-app approval completes."),
    ] = False,
) -> None:
    """Configure config.json, credentials.json, device.json, and session.json."""
    ctx = get_context()
    summary: dict[str, object] = {}

    cred_actions = sum(
        [
            import_credentials is not None,
            clear_credentials,
            username is not None,
        ]
    )
    if cred_actions > 1:
        raise ValueError(
            "Cannot combine --import-credentials, --clear-credentials, and --username."
        )
    if remember_device_flag and forget_device:
        raise ValueError("Cannot combine --remember-device and --forget-device.")
    session_actions = sum(
        [
            remember_device_flag,
            login_now,
            session_id is not None,
        ]
    )
    if session_actions > 1:
        raise ValueError(
            "Cannot combine --remember-device, --login, and --session-id."
        )

    # 1. Config (config.json, 0644, non-secret defaults only)
    cfg_updates: dict[str, object] = {}
    if timeout is not None:
        cfg_updates["timeout"] = validate_timeout(timeout)
    if pretty_json is not None:
        cfg_updates["pretty_json"] = pretty_json
    if rich_help is not None:
        cfg_updates["rich_help"] = rich_help
    if allowlist is not None:
        parse_allowlist(allowlist)
        cfg_updates["allowlist"] = allowlist
    if output is not None:
        cfg_updates["output"] = parse_output_format(output)
    if csv_delimiter is not None:
        cfg_updates["csv_delimiter"] = normalize_csv_delimiter(csv_delimiter)
    if auto_login is not None:
        cfg_updates["auto_login"] = auto_login

    no_flags_given = not any(
        [
            cfg_updates,
            username is not None,
            import_credentials is not None,
            clear_credentials,
            remember_device_flag,
            forget_device,
            login_now,
            session_id is not None,
        ]
    )
    if no_flags_given:
        if not sys.stdin.isatty():
            raise ValueError(
                "Interactive setup requires a TTY; pass flags such as "
                "--timeout, --output, --allowlist, --auto-login/--no-auto-login, "
                "--import-credentials, --login, or --session-id."
            )
        _run_interactive_wizard(
            ctx,
            summary,
            int_account=int_account,
            wait_in_app=wait_in_app,
        )
        emit_result(summary, ctx=ctx, command_id="setup")
        return

    if wait_in_app and not (login_now or remember_device_flag):
        raise ValueError(
            "--wait-in-app requires --login, --remember-device, or interactive setup."
        )
    if int_account is not None and not (
        username is not None
        or session_id is not None
        or login_now
        or remember_device_flag
    ):
        raise ValueError(
            "--int-account requires --session-id, --username, --login, "
            "--remember-device, or interactive setup."
        )

    effective_timeout = (
        validate_timeout(timeout) if timeout is not None else ctx.request_timeout
    )

    if cfg_updates:
        current = load_cli_config(ctx.config_file)
        updated = current.model_copy(update=cfg_updates)
        save_cli_config(ctx.config_file, updated)
        summary["config_file"] = {"path": str(ctx.config_file), "action": "updated"}

    # 2. Credentials (credentials.json, 0600)
    if clear_credentials:
        removed = delete_saved_credentials(ctx.credentials_file)
        summary["credentials_file"] = {
            "path": str(ctx.credentials_file),
            "action": "deleted" if removed else "absent",
        }
    elif import_credentials is not None:
        imported = load_saved_credentials(import_credentials.expanduser())
        if imported is None:
            raise ValueError(f"Credentials file not found: {import_credentials}")
        save_credentials(ctx.credentials_file, imported)
        summary["credentials_file"] = {
            "path": str(ctx.credentials_file),
            "action": "imported",
        }
    elif username is not None:
        if not sys.stdin.isatty():
            raise ValueError(
                "Interactive credential setup requires a TTY; "
                "use --import-credentials <file> instead."
            )
        existing_creds = load_saved_credentials(ctx.credentials_file)
        creds = _prompt_credentials(
            existing=existing_creds,
            username=username,
            int_account=int_account,
        )
        assert creds is not None
        save_credentials(ctx.credentials_file, creds)
        summary["credentials_file"] = {
            "path": str(ctx.credentials_file),
            "action": "saved",
        }

    # 3. Device (device.json, 0600) & 4. Session (session.json, 0600)
    if forget_device:
        removed = delete_saved_device(ctx.device_file)
        summary["device_file"] = {
            "path": str(ctx.device_file),
            "action": "deleted" if removed else "absent",
        }

    if remember_device_flag:
        _do_remember_device(
            ctx,
            summary,
            request_timeout=effective_timeout,
            wait_in_app=wait_in_app,
            int_account=int_account,
        )
    elif login_now:
        _do_login(
            ctx,
            summary,
            request_timeout=effective_timeout,
            wait_in_app=wait_in_app,
            int_account=int_account,
        )
    elif session_id is not None:
        session = TradingSession(session_id=session_id, int_account=int_account)
        save_session(ctx.session_file, session)
        summary["session_file"] = {
            "path": str(ctx.session_file),
            "action": "saved",
            "int_account": session.int_account,
        }

    emit_result(summary, ctx=ctx, command_id="setup")


@config_app.command(name="show")
def show_config() -> None:
    """Show resolved CLI settings and all 5 file paths with secrets masked."""
    ctx = get_context()
    file_cfg = load_cli_config(ctx.config_file)
    creds = load_saved_credentials(ctx.credentials_file)
    device = load_saved_device(ctx.device_file)
    session_source, session = resolve_session_with_source(ctx)

    payload = {
        "settings": {
            "timeout": ctx.request_timeout,
            "pretty_json": ctx.pretty_json,
            "rich_help": ctx.rich_help,
            "allowlist": ctx.allowlist,
            "output": ctx.output,
            "csv_delimiter": ctx.csv_delimiter,
            "auto_login": ctx.auto_login,
        },
        "config_file": {
            "path": str(ctx.config_file),
            "exists": ctx.config_file.exists(),
            "values": file_cfg.model_dump(),
        },
        "query_presets_file": {
            "path": str(ctx.query_presets_file),
            "exists": ctx.query_presets_file.exists(),
        },
        "credentials_file": {
            "path": str(ctx.credentials_file),
            "exists": ctx.credentials_file.exists(),
            "username": creds.username if creds is not None else None,
            "password": "***" if creds is not None else None,
            "totp_secret_key": (
                "***" if creds is not None and creds.totp_secret_key else None
            ),
            "int_account": creds.int_account if creds is not None else None,
        },
        "device_file": {
            "path": str(ctx.device_file),
            "exists": ctx.device_file.exists(),
            "device_id": device.device_id if device is not None else None,
            "user_token_count": (
                len(device.user_tokens) if device is not None else 0
            ),
            "device_cookie_count": (
                len(device.device_cookies) if device is not None else 0
            ),
        },
        "session_file": {
            "path": str(ctx.session_file),
            "exists": ctx.session_file.exists(),
            "active_source": session_source,
            "session_id": "***" if session is not None else None,
            "int_account": session.int_account if session is not None else None,
        },
    }
    emit_result(payload, ctx=ctx, command_id="config.show")
