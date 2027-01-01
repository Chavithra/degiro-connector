"""Root Cyclopts app wiring setup, config, auth, schema, and reflected services."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

import cyclopts
from cyclopts import Parameter

from degiro_connector.cli.auth import auth_app
from degiro_connector.cli.config import config_app, run_setup
from degiro_connector.cli.output import emit_error, emit_result
from degiro_connector.cli.reflect import (
    CommandSpec,
    build_schema_output,
    build_service_apps,
    invoke_command_with_json,
    resolve_command_spec,
)
from degiro_connector.cli.runtime import (
    build_context,
    get_context,
    reset_context,
    set_context,
)

_META_ONLY_VALUE_FLAGS: frozenset[str] = frozenset(
    {
        "--out",
        "--query",
        "--query-preset",
        "--query-presets-file",
        "--columns",
        "--json",
        "--config-dir",
        "--config",
        "--credentials-file",
        "--device-file",
        "--session-file",
    }
)
_META_ONLY_BOOL_FLAGS: frozenset[str] = frozenset(
    {
        "--no-header",
        "--no-no-header",
    }
)
_SETUP_VALUE_FLAGS: frozenset[str] = frozenset(
    {
        "--timeout",
        "--allowlist",
        "--output",
        "--csv-delimiter",
        "--username",
        "--import-credentials",
        "--session-id",
        "--int-account",
    }
)
_META_VALUE_FLAGS: frozenset[str] = _META_ONLY_VALUE_FLAGS | (
    _SETUP_VALUE_FLAGS - {"--username", "--import-credentials"}
)
_META_STOP_FLAGS: frozenset[str] = frozenset({"--help", "-h", "--version"})


def _partition_setup_args(args: Sequence[str]) -> list[str]:
    """Keep ``setup`` flags out of ``app.meta`` across Cyclopts 4.x and 5.x.

    ``setup`` defines persistent defaults (``--timeout``, ``--output``,
    ``--allowlist``, ``--session-id``, etc.) that intentionally share names
    with global ``app.meta`` flags. Cyclopts 5.x defers overlapping flags to
    the subcommand, whereas Cyclopts 4.x (installed on Python 3.10) consumes
    them in ``app.meta``. Partitioning around ``--`` preserves identical
    behavior on all supported Cyclopts versions.
    """
    idx = 0
    n = len(args)
    while idx < n:
        token = args[idx]
        if token == "--" or token in _META_STOP_FLAGS:
            return list(args)
        if not token.startswith("-"):
            break
        flag = token.split("=", 1)[0]
        idx += 2 if ("=" not in token and flag in _META_VALUE_FLAGS) else 1

    if idx >= n or args[idx] != "setup":
        return list(args)

    meta_args = list(args[:idx])
    setup_args = ["setup"]
    idx += 1
    while idx < n:
        token = args[idx]
        if token == "--":
            setup_args.extend(args[idx:])
            break
        flag = token.split("=", 1)[0]
        has_eq = "=" in token
        if flag in _META_ONLY_VALUE_FLAGS:
            meta_args.append(token)
            if not has_eq and idx + 1 < n:
                meta_args.append(args[idx + 1])
                idx += 2
            else:
                idx += 1
        elif flag in _META_ONLY_BOOL_FLAGS:
            meta_args.append(token)
            idx += 1
        elif flag in _SETUP_VALUE_FLAGS:
            setup_args.append(token)
            if not has_eq and idx + 1 < n:
                setup_args.append(args[idx + 1])
                idx += 2
            else:
                idx += 1
        else:
            setup_args.append(token)
            idx += 1

    return [*meta_args, "--", *setup_args]


def build_app() -> tuple[cyclopts.App, dict[tuple[str, ...], CommandSpec]]:
    """Construct the root ``degiro-connector`` Cyclopts application."""
    help_formatter: Literal["default", "plain"] = (
        "default" if sys.stdout.isatty() else "plain"
    )
    app = cyclopts.App(
        name="degiro-connector",
        help="Typed CLI for DEGIRO Trading services.",
        exit_on_error=False,
        print_error=False,
        result_action="return_value",
        help_formatter=help_formatter,
    )

    service_apps, catalog = build_service_apps()

    app.command(run_setup, name="setup")

    @app.command(name="schema")
    def schema_cmd(target: str | None = None) -> None:
        """Emit command index or Pydantic JSON Schema for one command."""
        ctx = get_context()
        data = build_schema_output(
            catalog,
            target,
            query_presets_file=ctx.query_presets_file,
        )
        emit_result(
            data,
            ctx=ctx,
            command_id="schema",
            default_format="json" if target is not None else None,
        )

    app.command(config_app)
    app.command(auth_app)
    for svc_app in service_apps:
        app.command(svc_app)

    @app.meta.default
    def meta(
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
        out: Annotated[
            Path | None,
            Parameter(help="Write output to file path instead of stdout."),
        ] = None,
        output: Annotated[
            str | None,
            Parameter(help="Output format: table (default), json, or csv."),
        ] = None,
        query: Annotated[
            str | None,
            Parameter(
                help="Custom JMESPath expression applied to the command's JSON output.",
            ),
        ] = None,
        query_preset: Annotated[
            str | None,
            Parameter(
                help=(
                    "Named JMESPath query preset for the command "
                    "(e.g. portfolio, summary, full)."
                ),
            ),
        ] = None,
        query_presets_file: Annotated[
            Path | None,
            Parameter(
                help="Path to optional user query_presets.json file.",
            ),
        ] = None,
        columns: Annotated[
            str | None,
            Parameter(
                help="Comma-separated column names to select/reorder in tabular output.",
            ),
        ] = None,
        csv_delimiter: Annotated[
            str | None,
            Parameter(
                help="CSV delimiter character (default ','; supports ';' or 'tab').",
            ),
        ] = None,
        no_header: Annotated[
            bool,
            Parameter(help="Omit header row in CSV and table output."),
        ] = False,
        pretty_json: Annotated[
            bool | None,
            Parameter(help="Format JSON output with indentation."),
        ] = None,
        rich_help: Annotated[
            bool | None,
            Parameter(help="Use Rich styling for --help in terminals."),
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
        json_payload: Annotated[
            str | None,
            Parameter(
                name="--json",
                help="Pass JSON payload directly (inline, @file, or '-').",
            ),
        ] = None,
        config_dir: Path | None = None,
        config: Path | None = None,
        credentials_file: Path | None = None,
        device_file: Path | None = None,
        session_file: Path | None = None,
        session_id: str | None = None,
        int_account: int | None = None,
        timeout: float | None = None,
    ) -> None:
        ctx = build_context(
            config_dir=config_dir,
            config_file=config,
            credentials_file=credentials_file,
            device_file=device_file,
            session_file=session_file,
            query_presets_file=query_presets_file,
            session_id=session_id,
            int_account=int_account,
            allowlist=allowlist,
            out=out,
            output=output,
            query=query,
            query_preset=query_preset,
            columns=columns,
            csv_delimiter=csv_delimiter,
            no_header=no_header,
            pretty_json=pretty_json,
            rich_help=rich_help,
            auto_login=auto_login,
            json_payload=json_payload,
            timeout=timeout,
        )
        prev_app_formatter = app.help_formatter
        prev_meta_formatter = app.meta.help_formatter
        token = set_context(ctx)
        sub_tokens = tokens[1:] if tokens and tokens[0] == "--" else tokens
        try:
            if not ctx.rich_help or not sys.stdout.isatty():
                app.help_formatter = "plain"
                app.meta.help_formatter = "plain"
            if ctx.json_payload is not None:
                if not sub_tokens:
                    raise ValueError("--json requires a target command.")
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
                            f"({extra!r}) for '{' '.join(prefix)}'."
                        )
                    raise ValueError(
                        f"--json is not supported for '{' '.join(sub_tokens)}'. "
                        "Run 'degiro-connector schema' to list JSON-capable commands."
                    )
                invoke_command_with_json(spec, ctx.json_payload, ctx)
                return
            app(sub_tokens)
        finally:
            app.help_formatter = prev_app_formatter
            app.meta.help_formatter = prev_meta_formatter
            reset_context(token)

    app.meta.exit_on_error = False
    app.meta.print_error = False
    app.meta.result_action = "return_value"
    app.meta.help_formatter = help_formatter

    return app, catalog


def run_cli(argv: list[str] | None = None) -> int:
    """Execute the CLI and return a POSIX exit code."""
    app, _ = build_app()
    args = sys.argv[1:] if argv is None else argv
    try:
        app.meta(_partition_setup_args(args))
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return exc.code
        sys.stderr.write(f"{exc.code}\n")
        return 1
    except cyclopts.CycloptsError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    except Exception as exc:
        return emit_error(exc)
    return 0
