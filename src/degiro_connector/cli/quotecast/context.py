"""Quotecast CLI context and ``quotecast.json`` (0600) storage."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Literal

from degiro_connector.cli.base import (
    BaseCliContext,
    make_default_base_context,
    resolve_path,
)
from degiro_connector.cli.files import (
    delete_file,
    load_json_dict,
    warn_if_insecure_perms,
    write_config_file,
)
from degiro_connector.core.exceptions import DeGiroAuthError
from degiro_connector.quotecast import QuotecastClient
from degiro_connector.quotecast.codec import validate_user_token

QUOTECAST_FILENAME = "quotecast.json"
TokenSource = Literal["cli", "env", "file", "none"]

_MISSING_TOKEN_MESSAGE = (
    "No Quotecast user_token found. Set DEGIRO_USER_TOKEN, run "
    "'degiro-connector quotecast config-setup' (masked prompt), or pass "
    "--user-token for non-interactive scripts. "
    "Retrieve your token with: "
    "degiro-connector trading account get-client-details --output json "
    '--query "data.id"'
)

# ---------------------------------------------------------------------------
# Quotecast context & quotecast.json (0600) storage
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class QuotecastContext(BaseCliContext):
    """Resolved per-invocation configuration for ``degiro-connector quotecast``."""

    quotecast_file: Path
    user_token: int | None = None
    """The ``--user-token`` flag; see ``resolve_user_token_with_source()``."""


def make_default_context() -> QuotecastContext:
    base = make_default_base_context()
    return QuotecastContext(
        **vars(base), quotecast_file=base.config_dir / QUOTECAST_FILENAME
    )


_QC_CONTEXT_VAR: ContextVar[QuotecastContext | None] = ContextVar(
    "degiro_quotecast_cli_context",
    default=None,
)


def get_context() -> QuotecastContext:
    ctx = _QC_CONTEXT_VAR.get()
    return ctx if ctx is not None else make_default_context()


def set_context(ctx: QuotecastContext) -> Token[QuotecastContext | None]:
    return _QC_CONTEXT_VAR.set(ctx)


def reset_context(token: Token[QuotecastContext | None]) -> None:
    _QC_CONTEXT_VAR.reset(token)


def parse_user_token(raw: str, *, label: str) -> int:
    try:
        parsed = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid integer for {label}.") from exc
    return validate_user_token(parsed)


def build_quotecast_context_from_base(
    base: BaseCliContext,
    *,
    quotecast_file: Path | None = None,
    user_token: int | None = None,
) -> QuotecastContext:
    """Extend a shared ``BaseCliContext`` with Quotecast-only flags."""
    resolved_qc_file = resolve_path(
        quotecast_file,
        "DEGIRO_QUOTECAST_FILE",
        base.config_dir / QUOTECAST_FILENAME,
    )
    return QuotecastContext(
        **vars(base),
        quotecast_file=resolved_qc_file,
        user_token=validate_user_token(user_token) if user_token is not None else None,
    )


def load_saved_user_token(path: Path) -> int | None:
    """Load and validate ``user_token`` from ``quotecast.json`` if it exists."""
    if not path.exists():
        return None
    warn_if_insecure_perms(path)
    raw = load_json_dict(path, label="quotecast")
    if "user_token" not in raw:
        raise ValueError(f"Invalid quotecast file: {path}.")
    try:
        return validate_user_token(raw["user_token"])
    except ValueError as exc:
        raise ValueError(f"Invalid quotecast file: {path}.") from exc


def save_user_token(path: Path, user_token: int) -> None:
    """Validate and atomically write ``quotecast.json`` with mode ``0600``."""
    validated = validate_user_token(user_token)
    payload = json.dumps({"user_token": validated}, indent=2) + "\n"
    write_config_file(path, payload)


def delete_saved_user_token(path: Path) -> bool:
    """Delete ``quotecast.json`` if present; return True if removed."""
    return delete_file(path)


def resolve_user_token_with_source(
    ctx: QuotecastContext,
) -> tuple[TokenSource, int | None]:
    """Resolve ``user_token``: flag > ``DEGIRO_USER_TOKEN`` > ``quotecast.json``."""
    if ctx.user_token is not None:
        return ("cli", ctx.user_token)
    env_token = os.environ.get("DEGIRO_USER_TOKEN", "").strip()
    if env_token:
        return ("env", parse_user_token(env_token, label="DEGIRO_USER_TOKEN"))
    saved = load_saved_user_token(ctx.quotecast_file)
    if saved is not None:
        return ("file", saved)
    return ("none", None)


def resolve_user_token(ctx: QuotecastContext) -> int:
    """Return the resolved ``user_token`` or raise ``DeGiroAuthError``."""
    _, resolved = resolve_user_token_with_source(ctx)
    if resolved is None:
        raise DeGiroAuthError(_MISSING_TOKEN_MESSAGE)
    return resolved


@contextmanager
def open_quotecast_client(ctx: QuotecastContext) -> Iterator[QuotecastClient]:
    """Open a ``QuotecastClient`` using the resolved ``user_token``."""
    resolved = resolve_user_token(ctx)
    with QuotecastClient(
        user_token=resolved,
        request_timeout=ctx.request_timeout,
    ) as client:
        yield client
