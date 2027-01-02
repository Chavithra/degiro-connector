"""Runtime context, configuration files, secret storage, and session resolution."""

from __future__ import annotations

import getpass
import json
import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import ConfigDict, SecretStr, field_validator

from degiro_connector.cli.base import (
    BaseCliContext,
    SettingResolver,
    SharedCliConfig,
    check_settings,
    env_bool,
    env_int,
    env_str,
    make_default_base_context,
    resolve_path,
    valid_settings,
)
from degiro_connector.cli.files import (
    delete_file,
    load_json_dict,
    prompt_stderr,
    warn_if_insecure_perms,
    write_config_file,
)
from degiro_connector.core.exceptions import DeGiroError, SessionExpiredError
from degiro_connector.trading.auth import authenticate, logout as api_logout
from degiro_connector.trading.client import TradingClient
from degiro_connector.trading.managed_client import ManagedTradingClient
from degiro_connector.trading.models.credentials import Credentials
from degiro_connector.trading.models.login import RememberedDevice
from degiro_connector.trading.models.session import TradingSession
from degiro_connector.trading.operations import (
    ALL_OPERATIONS,
    ORDER_CHECK_OPERATIONS,
    READ_ONLY,
    TRADE_OPERATIONS,
    WORKSPACE_WRITE_OPERATIONS,
    Operation,
)

CREDENTIALS_FILENAME = "credentials.json"
DEVICE_FILENAME = "device.json"
SESSION_FILENAME = "session.json"

_SourceT = TypeVar("_SourceT")
_SavedT = TypeVar("_SavedT")

SessionSource = Literal["cli", "env", "file", "none"]
CredentialsSource = Literal["env", "file", "none"]
ALLOWLIST_PRESETS: dict[str, frozenset[Operation]] = {
    "all": ALL_OPERATIONS,
    "read-only": READ_ONLY,
    "read": READ_ONLY,
    "order-check": ORDER_CHECK_OPERATIONS,
    "workspace-write": WORKSPACE_WRITE_OPERATIONS,
    "trade": TRADE_OPERATIONS,
    "no-trades": ALL_OPERATIONS - TRADE_OPERATIONS,
}


def parse_allowlist(spec: str) -> frozenset[Operation] | None:
    """Parse a comma-separated allowlist preset string into operations.

    Returns ``None`` when the resolved set equals ``ALL_OPERATIONS`` (no guard).
    """
    valid = f"Valid presets: {', '.join(ALLOWLIST_PRESETS)}."
    parts = (part.strip() for part in spec.split(","))
    names = [part.lower().replace("_", "-") for part in parts if part]
    if not names:
        raise ValueError(f"Allowlist cannot be empty. {valid}")
    unknown = [name for name in names if name not in ALLOWLIST_PRESETS]
    if unknown:
        raise ValueError(f"Unknown allowlist preset(s): {', '.join(unknown)}. {valid}")
    allowed = frozenset().union(*map(ALLOWLIST_PRESETS.__getitem__, names))
    return None if allowed == ALL_OPERATIONS else allowed


class CliConfig(SharedCliConfig):
    """Non-secret CLI defaults stored in ``config.json``."""

    model_config = ConfigDict(extra="forbid")

    allowlist: str = "all"
    auto_login: bool = True

    @field_validator("allowlist")
    @classmethod
    def _validate_allowlist(cls, value: str) -> str:
        parse_allowlist(value)
        return value


@dataclass(frozen=True, kw_only=True)
class CliContext(BaseCliContext):
    """Resolved per-invocation configuration for ``degiro-connector trading``."""

    credentials_file: Path
    device_file: Path
    session_file: Path
    session_id: str | None = None
    session_source: Literal["cli", "env"] | None = None
    int_account: int | None = None
    allowlist: str = "all"
    allowed_operations: frozenset[Operation] | None = None
    auto_login: bool = True


def make_default_context() -> CliContext:
    """Build a default context rooted at ``default_config_dir()``."""
    base = make_default_base_context()
    return CliContext(
        **vars(base),
        credentials_file=base.config_dir / CREDENTIALS_FILENAME,
        device_file=base.config_dir / DEVICE_FILENAME,
        session_file=base.config_dir / SESSION_FILENAME,
    )


_CONTEXT_VAR: ContextVar[CliContext | None] = ContextVar(
    "degiro_cli_context",
    default=None,
)


def get_context() -> CliContext:
    """Return the active CLI context (or a fresh default if unset)."""
    ctx = _CONTEXT_VAR.get()
    return ctx if ctx is not None else make_default_context()


def set_context(ctx: CliContext) -> Token[CliContext | None]:
    """Install ``ctx`` as the active context for this invocation."""
    return _CONTEXT_VAR.set(ctx)


def reset_context(token: Token[CliContext | None]) -> None:
    """Restore the previous context."""
    _CONTEXT_VAR.reset(token)


def load_saved_credentials(path: Path) -> Credentials | None:
    """Load ``Credentials`` from ``path`` (ignoring unknown fields)."""
    if not path.exists():
        return None
    warn_if_insecure_perms(path)
    raw = load_json_dict(path, label="credentials")
    filtered = {k: v for k, v in raw.items() if k in Credentials.model_fields}
    return Credentials.model_validate(filtered)


def save_credentials(path: Path, credentials: Credentials) -> None:
    """Save ``Credentials`` to ``path`` (mode ``0600``)."""
    payload: dict[str, Any] = {
        "username": credentials.username,
        "password": credentials.password.get_secret_value(),
    }
    if credentials.int_account is not None:
        payload["int_account"] = credentials.int_account
    if credentials.totp_secret_key is not None:
        payload["totp_secret_key"] = credentials.totp_secret_key.get_secret_value()
    write_config_file(path, json.dumps(payload, indent=2) + "\n", mode=0o600)


def delete_saved_credentials(path: Path) -> bool:
    """Delete ``credentials.json`` if it exists; return True if removed."""
    return delete_file(path)


def _pop_owner(raw: dict[str, Any], path: Path) -> str | None:
    """Remove and return the user that a device or session file belongs to."""
    owner = raw.pop("username", None)
    if owner is not None and (not isinstance(owner, str) or not owner):
        raise ValueError(f"Invalid username in {path}.")
    return owner


def _write_owned(path: Path, payload: dict[str, Any], username: str | None) -> None:
    if username is not None:
        payload = {"username": username, **payload}
    write_config_file(path, json.dumps(payload, indent=2) + "\n", mode=0o600)


def _read_saved_device(path: Path) -> tuple[RememberedDevice, str | None] | None:
    if not path.exists():
        return None
    warn_if_insecure_perms(path)
    raw = load_json_dict(path, label="device")
    owner = _pop_owner(raw, path)
    return RememberedDevice.model_validate(raw), owner


def load_saved_device(path: Path) -> RememberedDevice | None:
    """Load ``RememberedDevice`` from ``path`` if it exists, whoever owns it."""
    saved = _read_saved_device(path)
    return saved[0] if saved is not None else None


def save_device(
    path: Path, device: RememberedDevice, *, username: str | None = None
) -> None:
    """Save ``RememberedDevice`` and its user to ``path`` (mode ``0600``)."""
    _write_owned(path, device.model_dump(mode="json"), username)


def delete_saved_device(path: Path) -> bool:
    """Delete ``device.json`` if it exists; return True if removed."""
    return delete_file(path)


def _read_saved_session(path: Path) -> tuple[TradingSession, str | None] | None:
    if not path.exists():
        return None
    warn_if_insecure_perms(path)
    raw = load_json_dict(path, label="session")
    if not isinstance(raw.get("session_id"), str) or not raw["session_id"]:
        raise ValueError(f"Invalid session file: {path}.")
    int_account = raw.get("int_account")
    if int_account is not None and (
        not isinstance(int_account, int) or isinstance(int_account, bool)
    ):
        raise ValueError(f"Invalid int_account in session file: {path}.")
    session = TradingSession(session_id=raw["session_id"], int_account=int_account)
    return session, _pop_owner(raw, path)


def load_saved_session(path: Path) -> TradingSession | None:
    """Load ``TradingSession`` from ``path`` if it exists, whoever owns it."""
    saved = _read_saved_session(path)
    return saved[0] if saved is not None else None


def save_session(
    path: Path, session: TradingSession, *, username: str | None = None
) -> None:
    """Save ``TradingSession`` and its user to ``path`` (mode ``0600``)."""
    payload = {
        "session_id": session.session_id,
        "int_account": session.int_account,
    }
    _write_owned(path, payload, username)


def delete_saved_session(path: Path) -> bool:
    """Delete ``session.json`` if it exists; return True if removed."""
    return delete_file(path)


def _saved_username(ctx: CliContext) -> str | None:
    """Return the ``credentials.json`` user without loading the secrets."""
    if not ctx.credentials_file.exists():
        return None
    username = load_json_dict(ctx.credentials_file, label="credentials").get("username")
    return username if isinstance(username, str) else None


def active_username(ctx: CliContext) -> str | None:
    """Return the user that ``resolve_credentials()`` would log in."""
    env_username = os.environ.get("DEGIRO_USERNAME")
    if env_username and os.environ.get("DEGIRO_PASSWORD"):
        return env_username
    return _saved_username(ctx)


def _is_another_users(
    ctx: CliContext, path: Path, *, owner: str | None, username: str | None
) -> bool:
    """Return True, and say so, if *path* does not belong to *username*.

    A file without an owner comes from an older version or from
    ``config-setup --session-id``: it is taken to belong to ``credentials.json``.
    """
    owner = owner if owner is not None else _saved_username(ctx)
    if username is None or owner is None or owner == username:
        return False
    sys.stderr.write(f"Note: {path} belongs to another DEGIRO user; ignoring it.\n")
    return True


def _unless_another_users(
    ctx: CliContext,
    path: Path,
    saved: tuple[_SavedT, str | None] | None,
    username: str | None,
) -> _SavedT | None:
    if saved is None:
        return None
    content, owner = saved
    if _is_another_users(ctx, path, owner=owner, username=username):
        return None
    return content


def load_device_of(ctx: CliContext, username: str | None) -> RememberedDevice | None:
    """Load ``device.json`` unless it belongs to another user than *username*."""
    saved = _read_saved_device(ctx.device_file)
    return _unless_another_users(ctx, ctx.device_file, saved, username)


def load_session_of(ctx: CliContext, username: str | None) -> TradingSession | None:
    """Load ``session.json`` unless it belongs to another user than *username*."""
    saved = _read_saved_session(ctx.session_file)
    return _unless_another_users(ctx, ctx.session_file, saved, username)


def claim_saved_files(ctx: CliContext) -> None:
    """Record whose ``device.json`` and ``session.json`` are, if they do not say.

    Call it before ``credentials.json`` changes, which would change their owner.
    """
    username = if_readable(_saved_username, ctx)
    if username is None:
        return
    device = if_readable(_read_saved_device, ctx.device_file)
    if device is not None and device[1] is None:
        save_device(ctx.device_file, device[0], username=username)
    session = if_readable(_read_saved_session, ctx.session_file)
    if session is not None and session[1] is None:
        save_session(ctx.session_file, session[0], username=username)


def if_readable(
    read: Callable[[_SourceT], _SavedT | None], source: _SourceT
) -> _SavedT | None:
    """Read *source*, treating a corrupt file, which nobody can use, as absent."""
    try:
        return read(source)
    except ValueError:
        return None


def build_trading_context_from_base(
    base: BaseCliContext,
    *,
    credentials_file: Path | None = None,
    device_file: Path | None = None,
    session_file: Path | None = None,
    session_id: str | None = None,
    int_account: int | None = None,
    allowlist: str | None = None,
    auto_login: bool | None = None,
) -> CliContext:
    """Extend a shared ``BaseCliContext`` with Trading-only flags, env, and config."""
    resolved_creds = resolve_path(
        credentials_file,
        "DEGIRO_CREDENTIALS_FILE",
        base.config_dir / CREDENTIALS_FILENAME,
    )
    resolved_device = resolve_path(
        device_file, "DEGIRO_DEVICE_FILE", base.config_dir / DEVICE_FILENAME
    )
    resolved_session = resolve_path(
        session_file, "DEGIRO_SESSION_FILE", base.config_dir / SESSION_FILENAME
    )
    unknown = dict.fromkeys(
        base.unknown_settings, "unknown setting, remove it from the file"
    )
    known = {k: v for k, v in base.file_config.items() if k not in unknown}
    problems = check_settings(CliConfig, known)
    file_cfg = valid_settings(CliConfig, known, problems)
    resolve = SettingResolver(file_cfg)
    resolved_allowlist = resolve("allowlist", allowlist, env_str, file_cfg.allowlist)
    parsed_allowed = parse_allowlist(resolved_allowlist)
    resolved_auto_login = resolve(
        "auto_login", auto_login, env_bool, file_cfg.auto_login
    )
    if session_id is not None:
        TradingSession(session_id=session_id)
        resolved_sid: str | None = session_id
        resolved_session_source: Literal["cli", "env"] | None = "cli"
    elif (env_sid := os.environ.get("DEGIRO_SESSION_ID")) is not None and env_sid != "":
        TradingSession(session_id=env_sid)
        resolved_sid = env_sid
        resolved_session_source = "env"
    else:
        resolved_sid = None
        resolved_session_source = None
    resolved_acct = (
        int_account if int_account is not None else env_int("DEGIRO_INT_ACCOUNT")
    )

    shared = {
        **vars(base),
        # Unlike Quotecast, refuse unknown names: one may be a mistyped allowlist.
        "config_problems": {**problems, **unknown},
        "setting_sources": {**base.setting_sources, **resolve.sources},
    }
    return CliContext(
        **shared,
        credentials_file=resolved_creds,
        device_file=resolved_device,
        session_file=resolved_session,
        session_id=resolved_sid,
        session_source=resolved_session_source,
        int_account=resolved_acct,
        allowlist=resolved_allowlist,
        allowed_operations=parsed_allowed,
        auto_login=resolved_auto_login,
    )


def resolve_allowed_operations(ctx: CliContext) -> frozenset[Operation] | None:
    """Return the opt-in GuardedTransport allowlist, or None for ALL_OPERATIONS."""
    if ctx.allowed_operations is not None:
        return ctx.allowed_operations
    return parse_allowlist(ctx.allowlist)


def _credentials_from_env() -> Credentials | None:
    username = os.environ.get("DEGIRO_USERNAME")
    password = os.environ.get("DEGIRO_PASSWORD")
    if not username or not password:
        return None
    otp = (os.environ.get("DEGIRO_ONE_TIME_PASSWORD") or "").strip() or None
    totp = os.environ.get("DEGIRO_TOTP_SECRET") or None
    if otp is not None and totp is not None:
        totp = None
    return Credentials(
        username=username,
        password=SecretStr(password),
        totp_secret_key=SecretStr(totp) if totp is not None else None,
        one_time_password=otp,
        int_account=env_int("DEGIRO_INT_ACCOUNT"),
    )


def _belongs_to(creds: Credentials | None, username: str | None) -> bool:
    return creds is not None and username in (None, creds.username)


def _prompt_tty_credentials(
    ctx: CliContext,
    username: str | None,
) -> Credentials | None:
    prompted_user = username or prompt_stderr("DEGIRO username: ").strip()
    prompted_pass = getpass.getpass("DEGIRO password: ")
    if not (prompted_user and prompted_pass):
        return None
    return Credentials(
        username=prompted_user,
        password=SecretStr(prompted_pass),
        int_account=ctx.int_account,
    )


def _apply_credential_overrides(
    creds: Credentials,
    *,
    int_account: int | None,
    otp: str | None,
) -> Credentials:
    updates: dict[str, Any] = {}
    if int_account is not None:
        updates["int_account"] = int_account
    if otp is not None:
        stripped_otp = otp.strip()
        if not stripped_otp:
            raise ValueError("OTP code must not be empty.")
        updates.update(
            one_time_password=stripped_otp,
            totp_secret_key=None,
            in_app_token=None,
        )
    return creds.model_copy(update=updates) if updates else creds


def find_credentials(
    ctx: CliContext, *, username: str | None = None
) -> tuple[CredentialsSource, Credentials | None]:
    """Return ``(source, credentials)`` from env vars, else ``credentials.json``.

    With ``username``, credentials that belong to another user are skipped.
    """
    creds = _credentials_from_env()
    if _belongs_to(creds, username):
        return "env", creds
    creds = load_saved_credentials(ctx.credentials_file)
    if _belongs_to(creds, username):
        return "file", creds
    return "none", None


def resolve_credentials(
    ctx: CliContext,
    *,
    username: str | None = None,
    otp: str | None = None,
    prompt_if_tty: bool = False,
) -> Credentials | None:
    """Resolve credentials: env vars -> credentials.json -> interactive prompt.

    With ``username``, credentials that belong to another user are skipped.
    """
    _, creds = find_credentials(ctx, username=username)
    if creds is None and prompt_if_tty and sys.stdin.isatty():
        creds = _prompt_tty_credentials(ctx, username)
    if creds is None:
        return None
    return _apply_credential_overrides(creds, int_account=ctx.int_account, otp=otp)


def _load_active_session(ctx: CliContext) -> TradingSession | None:
    if not ctx.session_file.exists():
        return None
    return load_session_of(ctx, active_username(ctx))


def resolve_session_with_source(
    ctx: CliContext,
    *,
    any_owner: bool = False,
) -> tuple[SessionSource, TradingSession | None]:
    """Return ``(source, session)`` checking CLI/env flags then ``session.json``.

    A saved session of another user than the active credentials is ignored,
    unless ``any_owner`` is set.
    """
    if ctx.session_id:
        source: SessionSource = ctx.session_source or "env"
        return (
            source,
            TradingSession(session_id=ctx.session_id, int_account=ctx.int_account),
        )
    saved = (
        load_saved_session(ctx.session_file) if any_owner else _load_active_session(ctx)
    )
    if saved is not None:
        if ctx.int_account is not None:
            saved = TradingSession(
                session_id=saved.session_id,
                int_account=ctx.int_account,
            )
        return ("file", saved)
    return ("none", None)


def _login_and_save(ctx: CliContext, creds: Credentials) -> tuple[TradingSession, bool]:
    """Log in and save ``session.json``, returning ``(session, is_ephemeral)``."""
    session = authenticate(
        creds,
        device=load_device_of(ctx, creds.username),
        request_timeout=ctx.request_timeout,
    )
    try:
        save_session(ctx.session_file, session, username=creds.username)
    except OSError as exc:
        sys.stderr.write(
            f"Warning: could not save session to {ctx.session_file} ({exc}); "
            "will log out on exit.\n"
        )
        return session, True
    return session, False


def _acquire_trading_session(
    ctx: CliContext,
    *,
    existing: TradingSession | None = None,
    loaded: bool = False,
) -> tuple[TradingSession, bool]:
    """Resolve an active TradingSession, returning ``(session, is_ephemeral)``.

    When no active session exists and ``ctx.auto_login`` is enabled, authenticates
    with available credentials and saves ``session.json`` for reuse. If writing
    ``session.json`` fails (e.g. read-only filesystem), warns to stderr and marks
    the session ephemeral so ``open_trading_client()`` logs out on exit.
    """
    if not loaded:
        _, existing = resolve_session_with_source(ctx)
    if existing is not None:
        return existing, False

    if not ctx.auto_login:
        raise SessionExpiredError(
            "No active session found and --no-auto-login is set. "
            "Run 'degiro-connector trading auth login'."
        )

    creds = resolve_credentials(ctx, prompt_if_tty=False)
    if creds is not None:
        return _login_and_save(ctx, creds)

    raise SessionExpiredError(
        "No active session or credentials found. "
        "Run 'degiro-connector trading auth login' or "
        "'degiro-connector trading config-setup'."
    )


def resolve_trading_session(ctx: CliContext) -> TradingSession:
    """Resolve an active TradingSession: env/flags -> session.json -> auto-login."""
    session, _ = _acquire_trading_session(ctx)
    return session


def _renewal_credentials(
    ctx: CliContext,
    *,
    session_source: str | None,
) -> Credentials | None:
    """Return credentials able to replace a saved session, if there is one."""
    if not ctx.auto_login or session_source != "file":
        return None
    creds = resolve_credentials(ctx, prompt_if_tty=False)
    if creds is None:
        return None
    if creds.one_time_password is not None or creds.in_app_token is not None:
        return None
    return creds


def _logout_quietly(ctx: CliContext, session: TradingSession) -> None:
    try:
        api_logout(session, request_timeout=ctx.request_timeout)
    except DeGiroError:
        pass


@contextmanager
def _open_renewing_client(
    ctx: CliContext,
    creds: Credentials,
    *,
    saved: TradingSession,
) -> Iterator[TradingClient]:
    """Open the saved session, logging in again if the server says it expired.

    Only reads are retried. Anything else fails without being sent twice, and
    the expired session is removed so that the next command logs in.
    """
    renewed: list[tuple[TradingSession, bool]] = []
    renewal_tried = False

    def _renew() -> TradingSession:
        nonlocal renewal_tried
        renewal_tried = True
        renewed.append(_login_and_save(ctx, creds))
        return renewed[-1][0]

    try:
        with ManagedTradingClient(
            trading_session=saved,
            reauthenticate=_renew,
            request_timeout=ctx.request_timeout,
            allowed_operations=resolve_allowed_operations(ctx),
        ) as client:
            yield client
    except SessionExpiredError:
        if not renewed:
            delete_saved_session(ctx.session_file)
            advice = (
                "Logging in again failed."
                if renewal_tried
                else "This command was not retried; run the command again to log in."
            )
            sys.stderr.write(f"The saved session expired and was removed. {advice}\n")
        raise
    finally:
        for session, ephemeral in renewed:
            if ephemeral:
                _logout_quietly(ctx, session)


@contextmanager
def open_trading_client(ctx: CliContext) -> Iterator[TradingClient]:
    """Open a TradingClient lazily, logging out only ephemeral auto-login sessions."""
    session_source, existing = resolve_session_with_source(ctx)
    renewal_creds = _renewal_credentials(ctx, session_source=session_source)
    if renewal_creds is not None and existing is not None:
        with _open_renewing_client(ctx, renewal_creds, saved=existing) as client:
            yield client
        return
    session, ephemeral = _acquire_trading_session(
        ctx,
        existing=existing,
        loaded=True,
    )
    allowed = resolve_allowed_operations(ctx)
    try:
        with TradingClient(
            trading_session=session,
            request_timeout=ctx.request_timeout,
            allowed_operations=allowed,
        ) as client:
            yield client
    finally:
        if ephemeral:
            _logout_quietly(ctx, session)
