"""Runtime context, configuration files, secret storage, and session resolution."""

from __future__ import annotations

import getpass
import json
import math
import os
import stat
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, SecretStr, field_validator

from degiro_connector.cli.query import OutputFormatError, compile_query
from degiro_connector.cli.renderers import normalize_csv_delimiter
from degiro_connector.cli.tabular import parse_columns_arg
from degiro_connector.core.exceptions import DeGiroError, SessionExpiredError
from degiro_connector.trading.auth import authenticate, logout as api_logout
from degiro_connector.trading.client import TradingClient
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

APP_DIR_NAME = "degiro-connector"
CONFIG_FILENAME = "config.json"
CREDENTIALS_FILENAME = "credentials.json"
DEVICE_FILENAME = "device.json"
SESSION_FILENAME = "session.json"
QUERY_PRESETS_FILENAME = "query_presets.json"

OutputFormat = Literal["json", "table", "csv"]
SessionSource = Literal["cli", "env", "file", "none"]
VALID_OUTPUT_FORMATS: tuple[OutputFormat, ...] = ("json", "table", "csv")


def parse_output_format(raw: str) -> OutputFormat:
    """Validate and normalize an ``--output`` format string."""
    normalized = raw.strip().lower()
    if normalized == "json":
        return "json"
    if normalized == "table":
        return "table"
    if normalized == "csv":
        return "csv"
    valid = ", ".join(VALID_OUTPUT_FORMATS)
    raise OutputFormatError(
        f"Invalid output format: {raw!r}. Valid choices: {valid}."
    )


ALLOWLIST_PRESETS: dict[str, frozenset[Operation]] = {
    "all": ALL_OPERATIONS,
    "read-only": READ_ONLY,
    "read": READ_ONLY,
    "order-check": ORDER_CHECK_OPERATIONS,
    "workspace-write": WORKSPACE_WRITE_OPERATIONS,
    "trade": TRADE_OPERATIONS,
    "no-trades": ALL_OPERATIONS - TRADE_OPERATIONS,
}

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"0", "false", "no", "off"})


def parse_allowlist(spec: str) -> frozenset[Operation] | None:
    """Parse a comma-separated allowlist preset string into operations.

    Returns ``None`` when the resolved set equals ``ALL_OPERATIONS`` (no guard).
    """
    tokens = [part.strip().lower().replace("_", "-") for part in spec.split(",")]
    tokens = [t for t in tokens if t]
    if not tokens:
        valid = ", ".join(ALLOWLIST_PRESETS)
        raise ValueError(f"Allowlist cannot be empty. Valid presets: {valid}.")
    unknown = [t for t in tokens if t not in ALLOWLIST_PRESETS]
    if unknown:
        valid = ", ".join(ALLOWLIST_PRESETS)
        bad = ", ".join(unknown)
        raise ValueError(f"Unknown allowlist preset(s): {bad}. Valid presets: {valid}.")
    allowed: set[Operation] = set()
    for name in tokens:
        allowed.update(ALLOWLIST_PRESETS[name])
    frozen = frozenset(allowed)
    if frozen == ALL_OPERATIONS:
        return None
    return frozen


def validate_timeout(value: float) -> float:
    """Validate that an HTTP timeout is a finite positive number."""
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(
            f"Timeout must be a finite positive number, got {value!r}."
        )
    return float(value)


def _resolve_path(flag: Path | None, env_name: str, default: Path) -> Path:
    if flag is not None:
        return flag.expanduser()
    env_val = _env_path(env_name)
    return env_val if env_val is not None else default


class CliConfig(BaseModel):
    """Non-secret CLI defaults stored in ``config.json``."""

    model_config = ConfigDict(extra="forbid")

    timeout: float = 30.0
    pretty_json: bool = True
    rich_help: bool = True
    allowlist: str = "all"
    output: OutputFormat = "table"
    csv_delimiter: str = ","
    auto_login: bool = True

    @field_validator("timeout")
    @classmethod
    def _validate_timeout(cls, value: float) -> float:
        return validate_timeout(value)

    @field_validator("allowlist")
    @classmethod
    def _validate_allowlist(cls, value: str) -> str:
        parse_allowlist(value)
        return value

    @field_validator("output", mode="before")
    @classmethod
    def _validate_output(cls, value: Any) -> OutputFormat:
        if isinstance(value, str):
            return parse_output_format(value)
        raise OutputFormatError(f"Invalid output format: {value!r}.")

    @field_validator("csv_delimiter")
    @classmethod
    def _validate_csv_delimiter(cls, value: str) -> str:
        return normalize_csv_delimiter(value)


@dataclass(frozen=True)
class CliContext:
    """Resolved per-invocation runtime configuration."""

    config_dir: Path
    config_file: Path
    credentials_file: Path
    device_file: Path
    session_file: Path
    query_presets_file: Path
    session_id: str | None = None
    session_source: Literal["cli", "env"] | None = None
    int_account: int | None = None
    allowlist: str = "all"
    allowed_operations: frozenset[Operation] | None = None
    out: Path | None = None
    output: OutputFormat = "table"
    output_override: OutputFormat | None = None
    query: str | None = None
    query_preset: str | None = None
    columns: str | None = None
    parsed_columns: tuple[str, ...] | None = None
    csv_delimiter: str = ","
    no_header: bool = False
    pretty_json: bool = True
    rich_help: bool = True
    auto_login: bool = True
    json_payload: str | None = None
    request_timeout: float = 30.0


def default_config_dir() -> Path:
    """Return the XDG config directory for ``degiro-connector``."""
    env_dir = os.environ.get("DEGIRO_CONFIG_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / APP_DIR_NAME


def make_default_context() -> CliContext:
    """Build a default context rooted at ``default_config_dir()``."""
    cfg_dir = default_config_dir()
    return CliContext(
        config_dir=cfg_dir,
        config_file=cfg_dir / CONFIG_FILENAME,
        credentials_file=cfg_dir / CREDENTIALS_FILENAME,
        device_file=cfg_dir / DEVICE_FILENAME,
        session_file=cfg_dir / SESSION_FILENAME,
        query_presets_file=cfg_dir / QUERY_PRESETS_FILENAME,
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


def _env_bool(name: str) -> bool | None:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return None
    low = raw.strip().lower()
    if low in _TRUTHY:
        return True
    if low in _FALSY:
        return False
    raise ValueError(f"Invalid boolean for {name}: {raw!r}")


def _env_int(name: str) -> int | None:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid integer for {name}: {raw!r}") from exc


def _env_float(name: str) -> float | None:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid float for {name}: {raw!r}") from exc


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return None
    return Path(raw).expanduser()


def _ensure_dir(path: Path) -> None:
    existed = path.exists()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not existed and os.name == "posix":
        os.chmod(path, 0o700)


def _write_file(path: Path, text: str, *, mode: int) -> None:
    _ensure_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except Exception:
            os.close(fd)
            raise
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix":
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _delete_file(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def _warn_if_insecure_perms(path: Path) -> None:
    if os.name != "posix" or not path.exists():
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077 != 0:
        sys.stderr.write(
            f"Warning: {path} has overly permissive mode {oct(mode)}; "
            "recommended chmod 600.\n"
        )


def load_cli_config(path: Path) -> CliConfig:
    """Load non-secret CLI defaults from ``config.json`` if it exists."""
    if not path.exists():
        return CliConfig()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}.")
    return CliConfig.model_validate(data)


def save_cli_config(path: Path, config: CliConfig) -> None:
    """Write non-secret CLI defaults to ``config.json`` (mode ``0644``)."""
    _write_file(path, config.model_dump_json(indent=2) + "\n", mode=0o644)


def load_saved_credentials(path: Path) -> Credentials | None:
    """Load ``Credentials`` from ``path`` (ignoring unknown fields)."""
    if not path.exists():
        return None
    _warn_if_insecure_perms(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {path}.")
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
    _write_file(path, json.dumps(payload, indent=2) + "\n", mode=0o600)


def delete_saved_credentials(path: Path) -> bool:
    """Delete ``credentials.json`` if it exists; return True if removed."""
    return _delete_file(path)


def load_saved_device(path: Path) -> RememberedDevice | None:
    """Load ``RememberedDevice`` from ``path`` if it exists."""
    if not path.exists():
        return None
    _warn_if_insecure_perms(path)
    return RememberedDevice.model_validate_json(path.read_text(encoding="utf-8"))


def save_device(path: Path, device: RememberedDevice) -> None:
    """Save ``RememberedDevice`` to ``path`` (mode ``0600``)."""
    _write_file(path, device.model_dump_json(indent=2) + "\n", mode=0o600)


def delete_saved_device(path: Path) -> bool:
    """Delete ``device.json`` if it exists; return True if removed."""
    return _delete_file(path)


def load_saved_session(path: Path) -> TradingSession | None:
    """Load ``TradingSession`` from ``path`` if it exists."""
    if not path.exists():
        return None
    _warn_if_insecure_perms(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(raw, dict)
        or not isinstance(raw.get("session_id"), str)
        or not raw["session_id"]
    ):
        raise ValueError(f"Invalid session file: {path}.")
    int_account = raw.get("int_account")
    if int_account is not None and (
        not isinstance(int_account, int) or isinstance(int_account, bool)
    ):
        raise ValueError(f"Invalid int_account in session file: {path}.")
    return TradingSession(
        session_id=raw["session_id"],
        int_account=int_account,
    )


def save_session(path: Path, session: TradingSession) -> None:
    """Save ``TradingSession`` to ``path`` (mode ``0600``)."""
    payload = {
        "session_id": session.session_id,
        "int_account": session.int_account,
    }
    _write_file(path, json.dumps(payload, indent=2) + "\n", mode=0o600)


def delete_saved_session(path: Path) -> bool:
    """Delete ``session.json`` if it exists; return True if removed."""
    return _delete_file(path)


def build_context(
    *,
    config_dir: Path | None = None,
    config_file: Path | None = None,
    credentials_file: Path | None = None,
    device_file: Path | None = None,
    session_file: Path | None = None,
    query_presets_file: Path | None = None,
    session_id: str | None = None,
    int_account: int | None = None,
    allowlist: str | None = None,
    out: Path | None = None,
    output: str | None = None,
    query: str | None = None,
    query_preset: str | None = None,
    columns: str | None = None,
    csv_delimiter: str | None = None,
    no_header: bool = False,
    pretty_json: bool | None = None,
    rich_help: bool | None = None,
    auto_login: bool | None = None,
    json_payload: str | None = None,
    timeout: float | None = None,
) -> CliContext:
    """Merge CLI flags > ``DEGIRO_*`` env vars > ``config.json`` > defaults."""
    resolved_dir = (
        config_dir.expanduser() if config_dir is not None else default_config_dir()
    )
    resolved_config = _resolve_path(
        config_file, "DEGIRO_CONFIG_FILE", resolved_dir / CONFIG_FILENAME
    )
    resolved_creds = _resolve_path(
        credentials_file,
        "DEGIRO_CREDENTIALS_FILE",
        resolved_dir / CREDENTIALS_FILENAME,
    )
    resolved_device = _resolve_path(
        device_file, "DEGIRO_DEVICE_FILE", resolved_dir / DEVICE_FILENAME
    )
    resolved_session = _resolve_path(
        session_file, "DEGIRO_SESSION_FILE", resolved_dir / SESSION_FILENAME
    )
    resolved_presets = _resolve_path(
        query_presets_file,
        "DEGIRO_QUERY_PRESETS_FILE",
        resolved_dir / QUERY_PRESETS_FILENAME,
    )

    file_cfg = load_cli_config(resolved_config)

    resolved_allowlist = (
        allowlist
        if allowlist is not None
        else (os.environ.get("DEGIRO_ALLOWLIST") or file_cfg.allowlist)
    )
    parsed_allowed = parse_allowlist(resolved_allowlist)

    explicit_output = parse_output_format(output) if output is not None else None
    raw_output = (
        explicit_output
        if explicit_output is not None
        else (os.environ.get("DEGIRO_OUTPUT") or file_cfg.output)
    )
    resolved_output = parse_output_format(raw_output)

    raw_delimiter = (
        csv_delimiter
        if csv_delimiter is not None
        else (os.environ.get("DEGIRO_CSV_DELIMITER") or file_cfg.csv_delimiter)
    )
    resolved_delimiter = normalize_csv_delimiter(raw_delimiter)

    if query is not None and query_preset is not None:
        raise OutputFormatError(
            "Cannot combine --query and --query-preset; use one or the other."
        )
    if query is not None:
        compile_query(query)
    parsed_cols_list = parse_columns_arg(columns)
    parsed_cols = tuple(parsed_cols_list) if parsed_cols_list is not None else None

    resolved_pretty_json = (
        pretty_json
        if pretty_json is not None
        else (
            ev
            if (ev := _env_bool("DEGIRO_PRETTY_JSON")) is not None
            else file_cfg.pretty_json
        )
    )
    resolved_rich_help = (
        rich_help
        if rich_help is not None
        else (
            ev
            if (ev := _env_bool("DEGIRO_RICH_HELP")) is not None
            else file_cfg.rich_help
        )
    )
    resolved_auto_login = (
        auto_login
        if auto_login is not None
        else (
            ev
            if (ev := _env_bool("DEGIRO_AUTO_LOGIN")) is not None
            else file_cfg.auto_login
        )
    )
    resolved_timeout = validate_timeout(
        timeout
        if timeout is not None
        else (
            ev_f
            if (ev_f := _env_float("DEGIRO_TIMEOUT")) is not None
            else file_cfg.timeout
        )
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
        int_account if int_account is not None else _env_int("DEGIRO_INT_ACCOUNT")
    )

    return CliContext(
        config_dir=resolved_dir,
        config_file=resolved_config,
        credentials_file=resolved_creds,
        device_file=resolved_device,
        session_file=resolved_session,
        query_presets_file=resolved_presets,
        session_id=resolved_sid,
        session_source=resolved_session_source,
        int_account=resolved_acct,
        allowlist=resolved_allowlist,
        allowed_operations=parsed_allowed,
        out=out,
        output=resolved_output,
        output_override=explicit_output,
        query=query,
        query_preset=query_preset,
        columns=columns,
        parsed_columns=parsed_cols,
        csv_delimiter=resolved_delimiter,
        no_header=no_header,
        pretty_json=resolved_pretty_json,
        rich_help=resolved_rich_help,
        auto_login=resolved_auto_login,
        json_payload=json_payload,
        request_timeout=resolved_timeout,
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
        int_account=_env_int("DEGIRO_INT_ACCOUNT"),
    )


def resolve_credentials(
    ctx: CliContext,
    *,
    username: str | None = None,
    otp: str | None = None,
    prompt_if_tty: bool = False,
) -> Credentials | None:
    """Resolve credentials: env vars -> credentials.json -> interactive prompt."""
    creds = _credentials_from_env()
    if creds is None:
        creds = load_saved_credentials(ctx.credentials_file)

    if creds is None and prompt_if_tty and sys.stdin.isatty():
        prompted_user = username or input("DEGIRO username: ").strip()
        prompted_pass = getpass.getpass("DEGIRO password: ")
        if prompted_user and prompted_pass:
            creds = Credentials(
                username=prompted_user,
                password=SecretStr(prompted_pass),
                int_account=ctx.int_account,
            )

    if creds is None:
        return None

    updates: dict[str, Any] = {}
    if username is not None:
        updates["username"] = username
    if ctx.int_account is not None:
        updates["int_account"] = ctx.int_account
    if otp is not None:
        stripped_otp = otp.strip()
        if not stripped_otp:
            raise ValueError("OTP code must not be empty.")
        updates["one_time_password"] = stripped_otp
        updates["totp_secret_key"] = None
        updates["in_app_token"] = None
    if updates:
        creds = creds.model_copy(update=updates)
    return creds


def resolve_session_with_source(
    ctx: CliContext,
) -> tuple[SessionSource, TradingSession | None]:
    """Return ``(source, session)`` checking CLI/env flags then ``session.json``."""
    if ctx.session_id:
        source: SessionSource = ctx.session_source or "env"
        return (
            source,
            TradingSession(session_id=ctx.session_id, int_account=ctx.int_account),
        )
    saved = load_saved_session(ctx.session_file)
    if saved is not None:
        if ctx.int_account is not None:
            saved = TradingSession(
                session_id=saved.session_id,
                int_account=ctx.int_account,
            )
        return ("file", saved)
    return ("none", None)


def _acquire_trading_session(ctx: CliContext) -> tuple[TradingSession, bool]:
    """Resolve an active TradingSession, returning ``(session, is_ephemeral)``.

    When no active session exists and ``ctx.auto_login`` is enabled, authenticates
    with available credentials and saves ``session.json`` for reuse. If writing
    ``session.json`` fails (e.g. read-only filesystem), warns to stderr and marks
    the session ephemeral so ``open_trading_client()`` logs out on exit.
    """
    _, existing = resolve_session_with_source(ctx)
    if existing is not None:
        return existing, False

    if not ctx.auto_login:
        raise SessionExpiredError(
            "No active session found and --no-auto-login is set. "
            "Run 'degiro-connector auth login'."
        )

    creds = resolve_credentials(ctx, prompt_if_tty=False)
    if creds is not None:
        device = load_saved_device(ctx.device_file)
        session = authenticate(
            creds,
            device=device,
            request_timeout=ctx.request_timeout,
        )
        try:
            save_session(ctx.session_file, session)
        except OSError as exc:
            sys.stderr.write(
                f"Warning: could not save session to {ctx.session_file} ({exc}); "
                "will log out on exit.\n"
            )
            return session, True
        return session, False

    raise SessionExpiredError(
        "No active session or credentials found. "
        "Run 'degiro-connector auth login' or 'degiro-connector setup'."
    )


def resolve_trading_session(ctx: CliContext) -> TradingSession:
    """Resolve an active TradingSession: env/flags -> session.json -> auto-login."""
    session, _ = _acquire_trading_session(ctx)
    return session


@contextmanager
def open_trading_client(ctx: CliContext) -> Iterator[TradingClient]:
    """Open a TradingClient lazily, logging out only ephemeral auto-login sessions."""
    session, ephemeral = _acquire_trading_session(ctx)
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
            try:
                api_logout(session, request_timeout=ctx.request_timeout)
            except DeGiroError:
                pass
