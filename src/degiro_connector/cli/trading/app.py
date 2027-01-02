"""Trading namespace sub-app (``degiro-connector trading``)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import cyclopts
from cyclopts import Parameter

from degiro_connector.cli.trading.auth import auth_app
from degiro_connector.cli.base import (
    get_base_context,
    new_app,
    run_tokens,
)
from degiro_connector.cli.trading.config import config_clear, config_setup, config_show
from degiro_connector.cli.output import emit_schema
from degiro_connector.cli.trading.reflect import (
    CommandSpec,
    build_schema_output,
    build_service_apps,
    invoke_command_with_json,
    resolve_command_spec,
)
from degiro_connector.cli.trading.runtime import (
    CliContext,
    build_trading_context_from_base,
    get_context,
    reset_context,
    set_context,
)


def _dispatch_trading_json(
    catalog: dict[tuple[str, ...], CommandSpec],
    sub_tokens: tuple[str, ...],
    ctx: CliContext,
    raw_json: str,
) -> None:
    spec = resolve_command_spec(catalog, sub_tokens)
    if spec is None:
        prefix = next(
            (sub_tokens[:n] for n in (3, 2) if sub_tokens[:n] in catalog),
            None,
        )
        if prefix is not None:
            extra = " ".join(sub_tokens[len(prefix) :])
            raise ValueError(
                f"--json cannot be combined with extra arguments "
                f"({extra!r}) for 'trading {' '.join(prefix)}'."
            )
        raise ValueError(
            f"--json is not supported for 'trading {' '.join(sub_tokens)}'. "
            "Run 'degiro-connector trading schema' to list commands."
        )
    invoke_command_with_json(spec, raw_json, ctx)


def build_trading_app() -> tuple[cyclopts.App, dict[tuple[str, ...], CommandSpec]]:
    """Construct the ``trading`` namespace Cyclopts app and command catalog."""
    trading_app = new_app(
        "trading", "DEGIRO Trading services, authentication, and configuration."
    )

    service_apps, catalog = build_service_apps()
    trading_app.command(config_setup, name="config-setup")
    trading_app.command(config_show, name="config-show")
    trading_app.command(config_clear, name="config-clear")

    @trading_app.command(name="schema")
    def schema_cmd(target: str | None = None) -> None:
        """Emit Trading command index or Pydantic JSON Schema for one command."""
        ctx = get_context()
        normalized = (
            target.strip().lower().removeprefix("trading.")
            if target is not None
            else None
        )
        emit_schema(
            lambda: build_schema_output(
                catalog,
                normalized,
                query_presets_file=ctx.query_presets_file,
                cli_prefix="degiro-connector trading",
            ),
            ctx=ctx,
            command_id="trading.schema",
            is_index=target is None,
        )

    trading_app.command(auth_app)
    for svc_app in service_apps:
        trading_app.command(svc_app)

    @trading_app.meta.default
    def trading_meta(
        *tokens: Annotated[str, Parameter(show=False, allow_leading_hyphen=True)],
        allowlist: Annotated[
            str | None,
            Parameter(
                help=(
                    "Operation allowlist preset(s), comma-separated (default: all). "
                    "Choices: all, read-only, read, order-check, workspace-write, "
                    "trade, no-trades."
                ),
            ),
        ] = None,
        auto_login: Annotated[
            bool | None,
            Parameter(
                help=(
                    "Automatically log in and save session.json when no active "
                    "session exists (use --no-auto-login to require an existing "
                    "session)."
                ),
            ),
        ] = None,
        credentials_file: Path | None = None,
        device_file: Path | None = None,
        session_file: Path | None = None,
        session_id: str | None = None,
        int_account: int | None = None,
    ) -> None:
        ctx = build_trading_context_from_base(
            get_base_context(),
            credentials_file=credentials_file,
            device_file=device_file,
            session_file=session_file,
            session_id=session_id,
            int_account=int_account,
            allowlist=allowlist,
            auto_login=auto_login,
        )
        token = set_context(ctx)
        try:
            run_tokens(
                trading_app,
                tokens,
                ctx,
                lambda target, raw: _dispatch_trading_json(catalog, target, ctx, raw),
            )
        finally:
            reset_context(token)

    return trading_app, catalog
