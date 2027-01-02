"""Root Cyclopts shell wiring neutral formatting flags and sibling namespaces."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import sys
from typing import Annotated, Any

import cyclopts
from cyclopts import Parameter

from degiro_connector.cli.base import (
    build_base_context,
    drop_separator,
    new_app,
    reset_base_context,
    set_base_context,
    with_help_formatter,
)
from degiro_connector.cli.output import emit_error
from degiro_connector.cli.quotecast import build_quotecast_app
from degiro_connector.cli.trading import build_trading_app

_ROOT_META_ONLY_VALUE_FLAGS: frozenset[str] = frozenset(
    {
        "--out",
        "--query",
        "--query-preset",
        "--query-presets-file",
        "--columns",
        "--json",
        "--config-dir",
        "--config",
    }
)
_ROOT_META_ONLY_BOOL_FLAGS: frozenset[str] = frozenset(
    {
        "--no-header",
        "--no-no-header",
    }
)
_ROOT_META_BOOL_FLAGS: frozenset[str] = _ROOT_META_ONLY_BOOL_FLAGS | frozenset(
    {
        "--pretty-json",
        "--no-pretty-json",
        "--rich-help",
        "--no-rich-help",
    }
)
_ROOT_SHARED_VALUE_FLAGS: frozenset[str] = frozenset(
    {
        "--timeout",
        "--output",
        "--csv-delimiter",
    }
)
_ROOT_META_VALUE_FLAGS: frozenset[str] = (
    _ROOT_META_ONLY_VALUE_FLAGS | _ROOT_SHARED_VALUE_FLAGS
)
_TRADING_META_ONLY_VALUE_FLAGS: frozenset[str] = frozenset(
    {
        "--credentials-file",
        "--device-file",
        "--session-file",
    }
)
_TRADING_SETUP_VALUE_FLAGS: frozenset[str] = frozenset(
    {
        "--allowlist",
        "--session-id",
        "--int-account",
        "--username",
        "--import-credentials",
    }
)
_TRADING_META_VALUE_FLAGS: frozenset[str] = _TRADING_META_ONLY_VALUE_FLAGS | (
    _TRADING_SETUP_VALUE_FLAGS - {"--username", "--import-credentials"}
)
_QUOTECAST_META_VALUE_FLAGS: frozenset[str] = frozenset(
    {
        "--quotecast-file",
        "--user-token",
    }
)
_META_STOP_FLAGS: frozenset[str] = frozenset({"--help", "-h", "--version"})


@dataclass(frozen=True)
class _SetupFlags:
    """Flags with a value that a namespace accepts around ``config-setup``."""

    meta: frozenset[str]
    """Before ``config-setup``."""
    meta_only: frozenset[str]
    """After it too, still meant for the namespace: never saved as a setting."""
    setup: frozenset[str] = frozenset()
    """After it, meant for the command itself."""


_SETUP_FLAGS: dict[str, _SetupFlags] = {
    "trading": _SetupFlags(
        meta=_TRADING_META_VALUE_FLAGS,
        meta_only=_TRADING_META_ONLY_VALUE_FLAGS,
        setup=_TRADING_SETUP_VALUE_FLAGS,
    ),
    "quotecast": _SetupFlags(
        meta=_QUOTECAST_META_VALUE_FLAGS,
        meta_only=_QUOTECAST_META_VALUE_FLAGS,
    ),
}


def _consume_opt(
    args: Sequence[str],
    idx: int,
    value_flags: frozenset[str],
) -> tuple[list[str], int]:
    token = args[idx]
    flag = token.split("=", 1)[0]
    if "=" not in token and flag in value_flags and idx + 1 < len(args):
        return [token, args[idx + 1]], idx + 2
    return [token], idx + 1


def _scan_root_prefix(args: Sequence[str]) -> int | None:
    idx = 0
    n = len(args)
    while idx < n:
        token = args[idx]
        if token == "--" or token in _META_STOP_FLAGS:
            return None
        if not token.startswith("-"):
            break
        _, idx = _consume_opt(args, idx, _ROOT_META_VALUE_FLAGS)
    return idx if idx < n and args[idx] in _SETUP_FLAGS else None


def _scan_namespace_prefix(
    args: Sequence[str],
    idx: int,
    flags: _SetupFlags,
    root_meta_args: list[str],
) -> tuple[list[str], int] | None:
    namespace_args: list[str] = []
    n = len(args)
    while idx < n:
        token = args[idx]
        if token == "--" or token in _META_STOP_FLAGS:
            return None
        if not token.startswith("-"):
            break
        flag = token.split("=", 1)[0]
        if flag in _ROOT_META_VALUE_FLAGS:
            chunk, idx = _consume_opt(args, idx, _ROOT_META_VALUE_FLAGS)
            root_meta_args.extend(chunk)
        elif flag in _ROOT_META_BOOL_FLAGS:
            root_meta_args.append(token)
            idx += 1
        else:
            chunk, idx = _consume_opt(args, idx, flags.meta)
            namespace_args.extend(chunk)
    if idx >= n or args[idx] != "config-setup":
        return None
    return namespace_args, idx


def _partition_setup_tail(
    args: Sequence[str],
    idx: int,
    flags: _SetupFlags,
    root_meta_args: list[str],
    namespace_args: list[str],
) -> list[str] | None:
    setup_args = ["config-setup"]
    setup_flags = _ROOT_SHARED_VALUE_FLAGS | flags.setup
    n = len(args)
    while idx < n:
        token = args[idx]
        if token == "--":
            setup_args.extend(args[idx:])
            break
        if token in _META_STOP_FLAGS:
            return None
        flag = token.split("=", 1)[0]
        if flag in _ROOT_META_ONLY_VALUE_FLAGS:
            chunk, idx = _consume_opt(args, idx, _ROOT_META_ONLY_VALUE_FLAGS)
            root_meta_args.extend(chunk)
        elif flag in _ROOT_META_ONLY_BOOL_FLAGS:
            root_meta_args.append(token)
            idx += 1
        elif flag in flags.meta_only:
            chunk, idx = _consume_opt(args, idx, flags.meta_only)
            namespace_args.extend(chunk)
        elif flag in setup_flags:
            chunk, idx = _consume_opt(args, idx, setup_flags)
            setup_args.extend(chunk)
        else:
            setup_args.append(token)
            idx += 1
    return setup_args


def _partition_setup_args(args: Sequence[str]) -> list[str]:
    """Keep ``config-setup`` flags out of the root and namespace ``meta`` apps.

    Partitioning around ``--`` ensures identical flag behavior across
    Cyclopts 4.x (Python 3.10) and Cyclopts 5.x (Python 3.11+).
    """
    namespace_idx = _scan_root_prefix(args)
    if namespace_idx is None:
        return list(args)
    namespace = args[namespace_idx]
    flags = _SETUP_FLAGS[namespace]
    root_meta_args = list(args[:namespace_idx])
    scanned = _scan_namespace_prefix(args, namespace_idx + 1, flags, root_meta_args)
    if scanned is None:
        return list(args)
    namespace_args, setup_idx = scanned
    setup_args = _partition_setup_tail(
        args, setup_idx + 1, flags, root_meta_args, namespace_args
    )
    if setup_args is None:
        return list(args)
    return [*root_meta_args, "--", namespace, *namespace_args, "--", *setup_args]


def build_app() -> tuple[cyclopts.App, dict[tuple[str, ...], Any]]:
    """Construct the root ``degiro-connector`` Cyclopts application."""
    app = new_app(
        "degiro-connector", "Typed CLI for DEGIRO Trading and Quotecast services."
    )

    trading_app, trading_catalog = build_trading_app()
    quotecast_app, quotecast_catalog = build_quotecast_app()
    catalog: dict[tuple[str, ...], Any] = {
        **{("trading", *path): spec for path, spec in trading_catalog.items()},
        **{("quotecast", *path): spec for path, spec in quotecast_catalog.items()},
    }

    app.command(trading_app.meta, name="trading")
    app.command(quotecast_app.meta, name="quotecast")

    @app.meta.default
    def meta(
        *tokens: Annotated[str, Parameter(show=False, allow_leading_hyphen=True)],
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
                    "(e.g. portfolio, summary, price, ohlc)."
                ),
            ),
        ] = None,
        query_presets_file: Annotated[
            Path | None,
            Parameter(help="Path to optional user query_presets.json file."),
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
        json_payload: Annotated[
            str | None,
            Parameter(
                name="--json",
                help="Pass JSON payload directly (inline, @file, or '-').",
                allow_leading_hyphen=True,  # Cyclopts 4 rejects a bare '-'.
            ),
        ] = None,
        config_dir: Path | None = None,
        config: Path | None = None,
        timeout: float | None = None,
    ) -> None:
        base_ctx = build_base_context(
            config_dir=config_dir,
            config_file=config,
            query_presets_file=query_presets_file,
            out=out,
            output=output,
            query=query,
            query_preset=query_preset,
            columns=columns,
            csv_delimiter=csv_delimiter,
            no_header=no_header,
            pretty_json=pretty_json,
            rich_help=rich_help,
            json_payload=json_payload,
            timeout=timeout,
        )
        token = set_base_context(base_ctx)
        sub_tokens = drop_separator(tokens)
        try:
            with with_help_formatter(app, rich_help=base_ctx.rich_help):
                if base_ctx.json_payload is not None:
                    if not sub_tokens:
                        raise ValueError("--json requires a target command.")
                    if sub_tokens[0] not in ("trading", "quotecast"):
                        raise ValueError(
                            f"--json is not supported for '{' '.join(sub_tokens)}'. "
                            "Run 'degiro-connector trading schema' or "
                            "'degiro-connector quotecast schema' to list commands."
                        )
                app(sub_tokens)
        finally:
            reset_base_context(token)

    return app, catalog


def _discard_stdout() -> None:
    """Let the interpreter flush stdout at exit without failing again."""
    try:
        stdout_fd = sys.stdout.fileno()
    except (OSError, ValueError):
        return  # Not a real file, such as a test double.
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, stdout_fd)
    os.close(devnull)


def _flush_stdout(exit_code: int) -> int:
    """Write what is still buffered while an error can still be reported."""
    if sys.stdout is None:
        return exit_code
    try:
        sys.stdout.flush()
    except OSError as exc:
        _discard_stdout()
        if not isinstance(exc, BrokenPipeError):
            return exit_code or emit_error(exc)
    return exit_code


def run_cli(argv: list[str] | None = None) -> int:
    """Execute the CLI and return a POSIX exit code."""
    return _flush_stdout(_run_app(sys.argv[1:] if argv is None else argv))


def _run_app(args: list[str]) -> int:
    app, _ = build_app()
    try:
        app.meta(_partition_setup_args(args))
    except SystemExit as exc:
        # Rich turns a broken pipe into ``SystemExit(1)``.
        if exc.code is None or isinstance(exc.__context__, BrokenPipeError):
            return 0
        if isinstance(exc.code, int):
            return exc.code
        sys.stderr.write(f"{exc.code}\n")
        return 1
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    except cyclopts.CycloptsError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    except Exception as exc:
        return emit_error(exc)
    return 0
