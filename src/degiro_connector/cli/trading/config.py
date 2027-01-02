"""Trading ``config-setup``, ``config-show`` and ``config-clear`` commands."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
import getpass
import sys
from pathlib import Path
from typing import Annotated, Any

from cyclopts import Parameter
from pydantic import SecretStr

from degiro_connector.cli.trading.auth import perform_interactive_login
from degiro_connector.cli.base import (
    config_error,
    valid_settings,
    validate_timeout,
)
from degiro_connector.cli.files import prompt_stderr
from degiro_connector.cli.output import emit_result, validate_output_options
from degiro_connector.cli.settings import (
    clear_settings,
    file_kept,
    file_removal,
    file_status,
    note_config_error,
    prompt_bool,
    prompt_shared_settings,
    require_readable_config,
    save_settings,
    shared_status,
    shared_updates,
)
from degiro_connector.cli.trading.runtime import (
    ALLOWLIST_PRESETS,
    CliConfig,
    CliContext,
    active_username,
    claim_saved_files,
    delete_saved_credentials,
    delete_saved_device,
    delete_saved_session,
    find_credentials,
    get_context,
    if_readable,
    load_device_of,
    load_saved_credentials,
    load_session_of,
    parse_allowlist,
    resolve_credentials,
    resolve_session_with_source,
    save_credentials,
    save_device,
    save_session,
)
from degiro_connector.core.exceptions import SessionExpiredError
from degiro_connector.trading.auth import remember_device
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.transport import build_http_session


def _prompt_text(label: str, current: str | None) -> str | None:
    hint = current if current is not None else "none"
    raw = prompt_stderr(f"{label} [{hint}]: ").strip()
    if raw == "":
        return current
    if raw == "-":
        return None
    return raw


def _secret_hint(has_current: bool, required: bool) -> str:
    if has_current:
        return "*** — Enter to keep" + ("" if required else ", '-' to clear")
    return "required" if required else "none — Enter to skip"


def _prompt_secret(
    label: str,
    current: str | None,
    *,
    required: bool = False,
    strip: bool = False,
) -> str | None:
    raw = getpass.getpass(f"{label} [{_secret_hint(current is not None, required)}]: ")
    if strip:
        raw = raw.strip()
    if raw == "":
        if required and current is None:
            raise ValueError(f"{label} is required.")
        return current
    return None if raw == "-" and not required else raw


def _prompt_allowlist(current: str | None) -> str:
    """Ask for the allowlist; without a *current* one, Enter is refused."""
    choices = ", ".join(ALLOWLIST_PRESETS)
    hint = current if current is not None else "required"
    value = prompt_stderr(f"allowlist ({choices}) [{hint}]: ").strip() or current or ""
    parse_allowlist(value)
    return value


def _prompt_int(label: str, current: int | None) -> int | None:
    raw = _prompt_text(label, str(current) if current is not None else None)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid integer for {label}: {raw!r}") from exc


def _existing_secret(existing: Credentials | None, attr: str) -> str | None:
    if existing is None:
        return None
    val = getattr(existing, attr)
    return val.get_secret_value() if val is not None else None


def _require_username(
    existing: Credentials | None, username: str | None, *, allow_blank: bool
) -> str | None:
    if username is None:
        current = existing.username if existing is not None else None
        username = _prompt_text("DEGIRO username", current)
    if not username and not allow_blank:
        raise ValueError("Username is required.")
    return username or None


def _prompt_credentials(
    *,
    existing: Credentials | None = None,
    username: str | None = None,
    int_account: int | None = None,
    allow_blank_username: bool = False,
) -> Credentials | None:
    user = _require_username(existing, username, allow_blank=allow_blank_username)
    if user is None:
        return None
    if existing is not None and existing.username != user:
        existing = None  # Never offer one user's secrets to another.
    password = _prompt_secret(
        "DEGIRO password", _existing_secret(existing, "password"), required=True
    )
    totp = _prompt_secret(
        "TOTP secret key", _existing_secret(existing, "totp_secret_key"), strip=True
    )
    if int_account is None:
        int_account = _prompt_int(
            "int_account", existing.int_account if existing is not None else None
        )
    return Credentials(
        username=user,
        password=SecretStr(password or ""),
        totp_secret_key=SecretStr(totp) if totp else None,
        int_account=int_account,
    )


def _resolve_action_credentials(
    ctx: CliContext,
    *,
    credentials: Credentials | None,
    int_account: int | None,
) -> Credentials | None:
    if credentials is not None:
        if int_account is not None:
            return credentials.model_copy(update={"int_account": int_account})
        return credentials
    effective_ctx = (
        replace(ctx, int_account=int_account) if int_account is not None else ctx
    )
    return resolve_credentials(effective_ctx, prompt_if_tty=True)


def _do_remember_device(
    ctx: CliContext,
    summary: dict[str, object],
    *,
    request_timeout: float,
    wait_in_app: bool,
    int_account: int | None = None,
    credentials: Credentials | None = None,
) -> None:
    creds_obj = _resolve_action_credentials(
        ctx, credentials=credentials, int_account=int_account
    )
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
    save_device(ctx.device_file, device, username=creds_obj.username)
    save_session(ctx.session_file, session, username=creds_obj.username)
    summary["device_file"] = {
        "path": str(ctx.device_file),
        "action": "saved",
        "device_id": "***" if device.device_id else None,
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
    credentials: Credentials | None = None,
) -> None:
    creds_obj = _resolve_action_credentials(
        ctx, credentials=credentials, int_account=int_account
    )
    if creds_obj is None:
        raise SessionExpiredError("No credentials available to log in.")
    session = perform_interactive_login(
        creds_obj,
        device=load_device_of(ctx, creds_obj.username),
        request_timeout=request_timeout,
        wait_in_app=wait_in_app,
    )
    save_session(ctx.session_file, session, username=creds_obj.username)
    summary["session_file"] = {
        "path": str(ctx.session_file),
        "action": "saved",
        "int_account": session.int_account,
    }


def _prompt_repairs(ctx: CliContext) -> tuple[str, ...]:
    """Ask before dropping what ``config.json`` says; return the names to remove."""
    note_config_error(ctx)
    if ctx.config_load_error is not None and not prompt_bool(
        "replace this file", False
    ):
        raise ValueError("Setup stopped: fix or delete config.json.")
    return tuple(
        name
        for name in ctx.unknown_settings
        if prompt_bool(f"remove unknown setting {name!r}", True)
    )


def _is_allowlist_unclear(ctx: CliContext) -> bool:
    """Return True if the file may have asked for an allowlist that was not read."""
    return (
        ctx.config_load_error is not None
        or "allowlist" in ctx.config_problems
        or (bool(ctx.unknown_settings) and "allowlist" not in ctx.file_config)
    )


def _wizard_save_settings(ctx: CliContext) -> tuple[dict[str, object], float]:
    """Ask for and save the settings; return the outcome and the new timeout."""
    removed = _prompt_repairs(ctx)
    current = valid_settings(CliConfig, ctx.file_config, ctx.config_problems)
    updates: dict[str, Any] = {
        "allowlist": _prompt_allowlist(
            None if _is_allowlist_unclear(ctx) else current.allowlist
        ),
        **prompt_shared_settings(current),
        "auto_login": prompt_bool("auto-login", current.auto_login),
    }
    is_valid = ctx.config_file.exists() and config_error(ctx) is None
    if is_valid and updates == current.model_dump():
        return file_kept(ctx.config_file), current.timeout
    result = save_settings(ctx, CliConfig, updates, removed=removed)
    note_config_error(replace(ctx, config_load_error=None), fixed={*updates, *removed})
    return result, updates["timeout"]


def _existing_credentials(ctx: CliContext) -> Credentials | None:
    """Load ``credentials.json`` to edit it; a corrupt one can only be replaced."""
    try:
        return load_saved_credentials(ctx.credentials_file)
    except ValueError as exc:
        sys.stderr.write(f"Note: {exc}\n")
        return None


def _wizard_save_credentials(
    ctx: CliContext,
    summary: dict[str, object],
    *,
    int_account: int | None,
) -> Credentials | None:
    existing_creds = _existing_credentials(ctx)
    new_creds = _prompt_credentials(
        existing=existing_creds,
        int_account=int_account,
        allow_blank_username=True,
    )
    if new_creds is None or new_creds == existing_creds:
        summary["credentials_file"] = file_kept(ctx.credentials_file)
    else:
        claim_saved_files(ctx)
        save_credentials(ctx.credentials_file, new_creds)
        summary["credentials_file"] = {
            "path": str(ctx.credentials_file),
            "action": "saved",
        }
    return new_creds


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
    new_creds = _wizard_save_credentials(ctx, summary, int_account=int_account)

    summary["config_file"], request_timeout = _wizard_save_settings(ctx)

    if prompt_bool("remember device now", False):
        _do_remember_device(
            ctx,
            summary,
            request_timeout=request_timeout,
            wait_in_app=wait_in_app,
            int_account=int_account,
            credentials=new_creds,
        )
        return

    summary["device_file"] = file_kept(ctx.device_file)
    username = new_creds.username if new_creds is not None else active_username(ctx)
    existing_session = if_readable(partial(load_session_of, ctx), username)
    if prompt_bool("log in now", existing_session is None):
        _do_login(
            ctx,
            summary,
            request_timeout=request_timeout,
            wait_in_app=wait_in_app,
            int_account=int_account,
            credentials=new_creds,
        )
    else:
        summary["session_file"] = file_kept(ctx.session_file)


def _validate_setup_actions(
    *,
    import_credentials: Path | None,
    username: str | None,
    remember_device_flag: bool,
    login_now: bool,
    session_id: str | None,
) -> None:
    if import_credentials is not None and username is not None:
        raise ValueError("Cannot combine --import-credentials and --username.")
    if sum([remember_device_flag, login_now, session_id is not None]) > 1:
        raise ValueError("Cannot combine --remember-device, --login, and --session-id.")


def _trading_updates(
    *, allowlist: str | None, auto_login: bool | None
) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    if allowlist is not None:
        parse_allowlist(allowlist)
        updates["allowlist"] = allowlist
    if auto_login is not None:
        updates["auto_login"] = auto_login
    return updates


def _validate_setup_companion_flags(
    *,
    wait_in_app: bool,
    login_now: bool,
    remember_device_flag: bool,
    int_account: int | None,
    username: str | None,
    session_id: str | None,
) -> None:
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


def _prompt_and_save_credentials(
    ctx: CliContext,
    summary: dict[str, object],
    *,
    username: str,
    int_account: int | None,
) -> Credentials:
    if not sys.stdin.isatty():
        raise ValueError(
            "Interactive credential setup requires a TTY; "
            "use --import-credentials <file> instead."
        )
    existing_creds = _existing_credentials(ctx)
    creds = _prompt_credentials(
        existing=existing_creds,
        username=username,
        int_account=int_account,
    )
    if creds is None:
        raise ValueError("Credentials are required.")
    claim_saved_files(ctx)
    save_credentials(ctx.credentials_file, creds)
    summary["credentials_file"] = {"path": str(ctx.credentials_file), "action": "saved"}
    return creds


def _apply_setup_credentials(
    ctx: CliContext,
    summary: dict[str, object],
    *,
    import_credentials: Path | None,
    username: str | None,
    int_account: int | None,
) -> Credentials | None:
    if import_credentials is not None:
        imported = load_saved_credentials(import_credentials.expanduser())
        if imported is None:
            raise ValueError(f"Credentials file not found: {import_credentials}")
        claim_saved_files(ctx)
        save_credentials(ctx.credentials_file, imported)
        summary["credentials_file"] = {
            "path": str(ctx.credentials_file),
            "action": "imported",
        }
        return imported
    if username is not None:
        return _prompt_and_save_credentials(
            ctx, summary, username=username, int_account=int_account
        )
    return None


def _apply_setup_device_and_session(
    ctx: CliContext,
    summary: dict[str, object],
    *,
    remember_device_flag: bool,
    login_now: bool,
    validated_session: TradingSession | None,
    effective_timeout: float,
    wait_in_app: bool,
    int_account: int | None,
    credentials: Credentials | None = None,
) -> None:
    if remember_device_flag:
        _do_remember_device(
            ctx,
            summary,
            request_timeout=effective_timeout,
            wait_in_app=wait_in_app,
            int_account=int_account,
            credentials=credentials,
        )
    elif login_now:
        _do_login(
            ctx,
            summary,
            request_timeout=effective_timeout,
            wait_in_app=wait_in_app,
            int_account=int_account,
            credentials=credentials,
        )
    elif validated_session is not None:
        save_session(ctx.session_file, validated_session)
        summary["session_file"] = {
            "path": str(ctx.session_file),
            "action": "saved",
            "int_account": validated_session.int_account,
        }


def config_setup(
    *,
    timeout: Annotated[
        float | None,
        Parameter(help="Default HTTP timeout in seconds (config.json)."),
    ] = None,
    pretty_json: Annotated[
        bool | None,
        Parameter(help="Format JSON output with indentation by default (config.json)."),
    ] = None,
    rich_help: Annotated[
        bool | None,
        Parameter(help="Use Rich styling for --help in terminals (config.json)."),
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
        Parameter(help="Import credentials JSON file into credentials.json (0600)."),
    ] = None,
    remember_device_flag: Annotated[
        bool,
        Parameter(
            name="--remember-device",
            help="Log in and save RememberedDevice to device.json (0600).",
        ),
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
    """Save settings (config.json), credentials, remembered device, and session.

    Without flags, asks for each value.
    """
    ctx = get_context()
    validate_output_options(ctx, command_id="config-setup")
    summary: dict[str, object] = {}
    _validate_setup_actions(
        import_credentials=import_credentials,
        username=username,
        remember_device_flag=remember_device_flag,
        login_now=login_now,
        session_id=session_id,
    )
    cfg_updates = {
        **shared_updates(
            timeout=timeout,
            pretty_json=pretty_json,
            rich_help=rich_help,
            output=output,
            csv_delimiter=csv_delimiter,
        ),
        **_trading_updates(allowlist=allowlist, auto_login=auto_login),
    }
    has_actions = any(
        [
            cfg_updates,
            username is not None,
            import_credentials is not None,
            remember_device_flag,
            login_now,
            session_id is not None,
        ]
    )
    if not has_actions:
        if not sys.stdin.isatty():
            raise ValueError(
                "Interactive setup requires a TTY; pass flags such as "
                "--timeout, --output, --allowlist, --auto-login/--no-auto-login, "
                "--import-credentials, --login, or --session-id."
            )
        _run_interactive_wizard(
            ctx, summary, int_account=int_account, wait_in_app=wait_in_app
        )
        emit_result(summary, ctx=ctx, command_id="config-setup")
        return

    _validate_setup_companion_flags(
        wait_in_app=wait_in_app,
        login_now=login_now,
        remember_device_flag=remember_device_flag,
        int_account=int_account,
        username=username,
        session_id=session_id,
    )
    validated_session = (
        TradingSession(session_id=session_id, int_account=int_account)
        if session_id is not None
        else None
    )
    if cfg_updates:
        require_readable_config(ctx)
        summary["config_file"] = save_settings(ctx, CliConfig, cfg_updates)

    saved_creds = _apply_setup_credentials(
        ctx,
        summary,
        import_credentials=import_credentials,
        username=username,
        int_account=int_account,
    )
    effective_timeout = (
        validate_timeout(timeout) if timeout is not None else ctx.request_timeout
    )
    _apply_setup_device_and_session(
        ctx,
        summary,
        remember_device_flag=remember_device_flag,
        login_now=login_now,
        validated_session=validated_session,
        effective_timeout=effective_timeout,
        wait_in_app=wait_in_app,
        int_account=int_account,
        credentials=saved_creds,
    )
    note_config_error(ctx, fixed=cfg_updates)
    emit_result(summary, ctx=ctx, command_id="config-setup")


def _credentials_status(ctx: CliContext) -> dict[str, object]:
    source, creds = find_credentials(ctx)
    has_totp = creds is not None and creds.totp_secret_key is not None
    account = creds.int_account if creds is not None else None
    return {
        **file_status(ctx.credentials_file),
        "active_source": source,
        "username": creds.username if creds is not None else None,
        "password": "***" if creds is not None else None,
        "totp_secret_key": "***" if has_totp else None,
        "int_account": ctx.int_account if ctx.int_account is not None else account,
    }


def _device_status(ctx: CliContext) -> dict[str, object]:
    device = load_device_of(ctx, active_username(ctx))
    return {
        **file_status(ctx.device_file),
        "active_source": "file" if device is not None else "none",
        "device_id": "***" if device is not None and device.device_id else None,
        "user_token_count": len(device.user_tokens) if device is not None else 0,
        "device_cookie_count": len(device.device_cookies) if device is not None else 0,
    }


def _session_status(ctx: CliContext) -> dict[str, object]:
    source, session = resolve_session_with_source(ctx)
    return {
        **file_status(ctx.session_file),
        "active_source": source,
        "session_id": "***" if session is not None else None,
        "int_account": session.int_account if session is not None else None,
    }


def config_show() -> None:
    """Show each setting and secret (masked), and where they come from."""
    ctx = get_context()
    validate_output_options(ctx, command_id="config-show")
    payload = {
        **shared_status(ctx, allowlist=ctx.allowlist, auto_login=ctx.auto_login),
        "credentials_file": _credentials_status(ctx),
        "device_file": _device_status(ctx),
        "session_file": _session_status(ctx),
    }
    emit_result(payload, ctx=ctx, command_id="config-show")


def config_clear(
    *,
    credentials: Annotated[
        bool, Parameter(help="Delete credentials.json.", negative="")
    ] = False,
    device: Annotated[bool, Parameter(help="Delete device.json.", negative="")] = False,
    session: Annotated[
        bool,
        Parameter(
            help="Delete session.json without ending the session (see auth logout).",
            negative="",
        ),
    ] = False,
    everything: Annotated[
        bool,
        Parameter(
            name="--all",
            help="Also delete config.json, whose settings quotecast uses too.",
            negative="",
        ),
    ] = False,
) -> None:
    """Delete credentials.json, device.json and session.json, or only those chosen.

    config.json is kept, unless ``--all`` is given. To end the session at DEGIRO,
    run ``auth logout`` first.
    """
    ctx = get_context()
    validate_output_options(ctx, command_id="config-clear")
    is_partial = credentials or device or session
    if everything and is_partial:
        raise ValueError(
            "Cannot combine --all with --credentials, --device, or --session."
        )
    summary: dict[str, object] = {}
    if credentials:
        claim_saved_files(ctx)
    if credentials or not is_partial:
        removed = delete_saved_credentials(ctx.credentials_file)
        summary["credentials_file"] = file_removal(ctx.credentials_file, removed)
    if device or not is_partial:
        removed = delete_saved_device(ctx.device_file)
        summary["device_file"] = file_removal(ctx.device_file, removed)
    if session or not is_partial:
        removed = delete_saved_session(ctx.session_file)
        summary["session_file"] = file_removal(ctx.session_file, removed)
        if removed:
            sys.stderr.write(
                "Note: the saved session was deleted, not ended; "
                "it stays open at DEGIRO until it expires.\n"
            )
    summary["config_file"] = clear_settings(ctx, delete=everything)
    emit_result(summary, ctx=ctx, command_id="config-clear")
