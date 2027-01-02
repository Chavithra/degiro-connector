"""Quotecast namespace sub-app (``degiro-connector quotecast``)."""

from __future__ import annotations

import getpass
from pathlib import Path
import sys
from typing import Annotated, Any, Literal

import cyclopts
from cyclopts import Parameter
from pydantic import TypeAdapter

from degiro_connector.cli.base import (
    SharedCliConfig,
    get_base_context,
    new_app,
    run_tokens,
    valid_settings,
)
from degiro_connector.cli.json_input import load_json_source, safe_json_schema
from degiro_connector.cli.output import (
    emit_result,
    emit_schema,
    validate_output_options,
)
from degiro_connector.cli.presets import (
    list_presets_for_command,
    load_user_presets,
)
from degiro_connector.cli.quotecast.context import (
    QuotecastContext,
    build_quotecast_context_from_base,
    delete_saved_user_token,
    get_context,
    load_saved_user_token,
    parse_user_token,
    reset_context,
    resolve_user_token_with_source,
    save_user_token,
    set_context,
)
from degiro_connector.cli.quotecast.models import (
    ChartCommandInput,
    QuotecastCommandSpec,
    QuoteCommandInput,
    StreamCommandInput,
    _interval_converter,
    _metric_list_converter,
    _parse_extra_params,
    _parse_subscribe_specs,
    _series_kind_list_converter,
)
from degiro_connector.cli.quotecast.streaming import (
    _execute_chart,
    _execute_quote,
    _execute_stream,
)
from degiro_connector.cli.settings import (
    clear_settings,
    file_kept,
    file_removal,
    file_status,
    note_config_error,
    prompt_shared_settings,
    require_readable_config,
    save_settings,
    shared_status,
    shared_updates,
)
from degiro_connector.quotecast import Interval, MetricType, SeriesKind


def build_quotecast_schema_output(
    catalog: dict[tuple[str, ...], QuotecastCommandSpec],
    target: str | None,
    *,
    query_presets_file: Path,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Return Quotecast command index or Pydantic JSON Schema for one command."""
    if target is None:
        return [
            {
                "command": spec.command_id,
                "cli": f"degiro-connector quotecast {spec.name}",
                "summary": spec.summary,
                "requires_auth": True,
            }
            for spec in catalog.values()
        ]
    normalized = target.strip().lower().removeprefix("quotecast.")
    spec = catalog.get((normalized,))
    if spec is None:
        valid = ", ".join(s.name for s in catalog.values())
        raise ValueError(f"Unknown command '{target}'. Valid commands: {valid}.")
    req_schema = safe_json_schema(spec.model_cls)
    req_schema["required"] = True
    user_presets = load_user_presets(query_presets_file)
    query_presets = [
        {
            "name": preset.name,
            "default": preset.default,
            "description": preset.description,
            "query": preset.query,
        }
        for preset in list_presets_for_command(
            spec.command_id, user_presets=user_presets
        )
    ]
    return {
        "command": spec.command_id,
        "cli": f"degiro-connector quotecast {spec.name}",
        "summary": spec.summary,
        "requires_auth": True,
        "parameters": {"request": req_schema},
        "returns": safe_json_schema(spec.return_type),
        "query_presets": query_presets,
    }


def _invoke_with_json(
    spec: QuotecastCommandSpec,
    raw_json: str,
    ctx: QuotecastContext,
) -> None:
    payload = load_json_source(raw_json)
    if isinstance(payload, dict) and set(payload.keys()) == {"request"}:
        payload = payload["request"]
    req = TypeAdapter(spec.model_cls).validate_python(payload)
    validate_output_options(ctx, command_id=spec.command_id)
    result = spec.executor(req, ctx)
    if not spec.handles_output:
        emit_result(result, ctx=ctx, command_id=spec.command_id)


# ---------------------------------------------------------------------------
# Root Cyclopts app builder & CLI runner
# ---------------------------------------------------------------------------


def _prompt_user_token(ctx: QuotecastContext) -> int | None:
    """Ask for the token; return None to keep the saved one."""
    try:
        has_saved = load_saved_user_token(ctx.quotecast_file) is not None
    except ValueError:
        has_saved = False  # A corrupt file is replaced.
    hint = "*** — Enter to keep" if has_saved else "required"
    raw = getpass.getpass(f"Quotecast user_token [{hint}]: ").strip()
    if raw:
        return parse_user_token(raw, label="user_token")
    if has_saved:
        return None
    raise ValueError("user_token must not be empty.")


def _prompt_settings(ctx: QuotecastContext) -> dict[str, Any]:
    """Ask for the shared settings, unless ``config.json`` cannot be read."""
    if ctx.config_load_error is not None:
        return {}
    current = valid_settings(SharedCliConfig, ctx.file_config, ctx.config_problems)
    answers = prompt_shared_settings(current)
    unchanged = not ctx.config_problems and answers == current.model_dump()
    return {} if unchanged else answers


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
    output: Annotated[
        str | None,
        Parameter(help="Default output format in config.json (table, json, csv)."),
    ] = None,
    csv_delimiter: Annotated[
        str | None,
        Parameter(help="Default CSV delimiter in config.json (e.g. ',', ';', 'tab')."),
    ] = None,
) -> None:
    """Save the user_token (quotecast.json) and the defaults shared with trading.

    Without flags, asks for each value. ``--user-token`` saves the token directly.
    """
    ctx = get_context()
    validate_output_options(ctx, command_id="quotecast.config-setup")
    updates = shared_updates(
        timeout=timeout,
        pretty_json=pretty_json,
        rich_help=rich_help,
        output=output,
        csv_delimiter=csv_delimiter,
    )
    token = ctx.user_token
    if updates:
        require_readable_config(ctx)
    elif token is None:
        if not sys.stdin.isatty():
            raise ValueError(
                "Interactive setup requires a TTY; pass --user-token <n> or flags "
                "such as --timeout or --output."
            )
        sys.stderr.write(f"Setup ({ctx.config_dir}) — Enter keeps current:\n")
        token = _prompt_user_token(ctx)
        updates = _prompt_settings(ctx)

    summary: dict[str, object] = {
        "quotecast_file": file_kept(ctx.quotecast_file),
        "config_file": file_kept(ctx.config_file),
    }
    if token is not None:
        save_user_token(ctx.quotecast_file, token)
        summary["quotecast_file"] = {
            "path": str(ctx.quotecast_file),
            "action": "saved",
        }
    if updates:
        summary["config_file"] = save_settings(ctx, SharedCliConfig, updates)
    note_config_error(ctx, fixed=updates)
    emit_result(summary, ctx=ctx, command_id="quotecast.config-setup")


def config_show() -> None:
    """Show each setting, the user_token (masked), and where they come from."""
    ctx = get_context()
    validate_output_options(ctx, command_id="quotecast.config-show")
    source, active = resolve_user_token_with_source(ctx)
    payload = {
        **shared_status(ctx),
        "quotecast_file": {
            **file_status(ctx.quotecast_file),
            "active_source": source,
            "user_token": "***" if active is not None else None,
        },
    }
    emit_result(payload, ctx=ctx, command_id="quotecast.config-show")


def config_clear(
    *,
    everything: Annotated[
        bool,
        Parameter(
            name="--all",
            help="Also delete config.json, whose settings trading uses too.",
            negative="",
        ),
    ] = False,
) -> None:
    """Delete quotecast.json. config.json is kept, unless ``--all`` is given."""
    ctx = get_context()
    validate_output_options(ctx, command_id="quotecast.config-clear")
    removed = delete_saved_user_token(ctx.quotecast_file)
    emit_result(
        {
            "quotecast_file": file_removal(ctx.quotecast_file, removed),
            "config_file": clear_settings(ctx, delete=everything),
        },
        ctx=ctx,
        command_id="quotecast.config-clear",
    )


_CATALOG: dict[tuple[str, ...], QuotecastCommandSpec] = {
    ("chart",): QuotecastCommandSpec(
        name="chart",
        command_id="quotecast.chart",
        summary="Fetch historical VWD chart series.",
        model_cls=ChartCommandInput,
        return_type=dict[str, Any],
        executor=_execute_chart,
    ),
    ("quote",): QuotecastCommandSpec(
        name="quote",
        command_id="quotecast.quote",
        summary="Fetch a one-shot real-time quote snapshot.",
        model_cls=QuoteCommandInput,
        return_type=list[dict[str, Any]],
        executor=_execute_quote,
    ),
    ("stream",): QuotecastCommandSpec(
        name="stream",
        command_id="quotecast.stream",
        summary="Stream real-time quotes as NDJSON, CSV, or live/plain tables.",
        model_cls=StreamCommandInput,
        return_type=None,
        executor=_execute_stream,
        handles_output=True,
    ),
}


_VwdIds = Annotated[
    list[str] | None,
    Parameter(
        consume_multiple=True,
        help="VWD ID (repeatable; never comma-split, e.g. AAPL.BATS,E).",
    ),
]
_Metrics = Annotated[
    list[MetricType] | None,
    Parameter(
        consume_multiple=True,
        converter=_metric_list_converter,
        help="MetricType name for --vwd-id (repeatable, case-insensitive).",
    ),
]
_Subscriptions = Annotated[
    list[str] | None,
    Parameter(
        consume_multiple=True,
        help=("Per-instrument subscription 'VWD_ID=Metric1,Metric2' " "(repeatable)."),
    ),
]


def schema_cmd(target: str | None = None) -> None:
    """Emit Quotecast command index or Pydantic JSON Schema for one command."""
    ctx = get_context()
    emit_schema(
        lambda: build_quotecast_schema_output(
            _CATALOG, target, query_presets_file=ctx.query_presets_file
        ),
        ctx=ctx,
        command_id="quotecast.schema",
        is_index=target is None,
    )


def _validate_subscription_flags(
    vwd_id: list[str] | None,
    metric: list[MetricType] | None,
    subscribe: list[str] | None,
) -> None:
    if not vwd_id and not subscribe:
        raise ValueError(
            "Provide at least one --vwd-id or --subscribe "
            "(or subscriptions in --json)."
        )
    if metric and not vwd_id:
        raise ValueError("--metric requires --vwd-id.")


def chart_cmd(
    *,
    issue_id: Annotated[
        list[str] | None,
        Parameter(
            consume_multiple=True,
            help=(
                "VWD instrument ID(s) (repeatable; never comma-split, "
                "e.g. 360148977 or AAPL.BATS,E)."
            ),
        ),
    ] = None,
    kind: Annotated[
        list[SeriesKind] | None,
        Parameter(
            consume_multiple=True,
            converter=_series_kind_list_converter,
            help=(
                "Series kind(s): info, price, volume, ohlc "
                "(repeatable; default: info, price, ohlc, volume)."
            ),
        ),
    ] = None,
    prefix: Annotated[
        str,
        Parameter(help="VWD identifier prefix (e.g. issueid, vwdkey)."),
    ] = "issueid",
    series: Annotated[
        list[str] | None,
        Parameter(
            consume_multiple=True,
            help=(
                "Raw VWD series selector(s) (repeatable). Known forms: "
                "issueid:ID, price:issueid:ID, ohlc:issueid:ID, "
                "volume:issueid:ID, vwdkey:ID, price:vwdkey:ID, "
                "ohlc:vwdkey:ID, volume:vwdkey:ID "
                "(e.g. 'issueid:360148977', 'price:vwdkey:AAPL.BATS,E')."
            ),
        ),
    ] = None,
    period: Annotated[
        Interval,
        Parameter(
            converter=_interval_converter,
            help="Lookback window (e.g. P1D, P1M, P1Y, YTD).",
        ),
    ] = Interval.P1D,
    resolution: Annotated[
        Interval,
        Parameter(
            converter=_interval_converter,
            help="Sampling resolution (e.g. PT1M, PT60M, P1D).",
        ),
    ] = Interval.PT60M,
    culture: Annotated[
        str,
        Parameter(help="VWD locale string (e.g. fr-FR, en-US)."),
    ] = "fr-FR",
    tz: Annotated[
        str,
        Parameter(help="IANA timezone for chart timestamps (e.g. Europe/Paris)."),
    ] = "Europe/Paris",
    extra_param: Annotated[
        list[str] | None,
        Parameter(
            consume_multiple=True,
            help="Extra VWD query parameter 'key=value' (repeatable).",
        ),
    ] = None,
) -> None:
    """Fetch historical VWD chart series."""
    ctx = get_context()
    validate_output_options(ctx, command_id="quotecast.chart")
    if not issue_id and not series:
        raise ValueError("Provide at least one of --issue-id or --series.")
    if kind and not issue_id:
        raise ValueError("--kind requires --issue-id.")
    req = ChartCommandInput(
        issue_id=issue_id,
        kind=kind,
        prefix=prefix,
        series=series,
        period=period,
        resolution=resolution,
        culture=culture,
        tz=tz,
        extra_params=_parse_extra_params(extra_param),
    )
    result = _execute_chart(req, ctx)
    emit_result(result, ctx=ctx, command_id="quotecast.chart")


def quote_cmd(
    *,
    vwd_id: _VwdIds = None,
    metric: _Metrics = None,
    subscribe: _Subscriptions = None,
    source_tz: Annotated[
        str,
        Parameter(help="IANA timezone for LastDatetimeUTC conversion."),
    ] = "Europe/Paris",
    polls: Annotated[
        int,
        Parameter(help="Non-heartbeat poll batches to fold (>= 1)."),
    ] = 1,
    max_heartbeats: Annotated[
        int,
        Parameter(help="Max consecutive heartbeats to skip (>= 0)."),
    ] = 3,
) -> None:
    """Fetch a one-shot real-time quote snapshot."""
    ctx = get_context()
    validate_output_options(ctx, command_id="quotecast.quote")
    _validate_subscription_flags(vwd_id, metric, subscribe)
    req = QuoteCommandInput(
        vwd_ids=vwd_id,
        metrics=metric,
        subscriptions=_parse_subscribe_specs(subscribe),
        source_tz=source_tz,
        polls=polls,
        max_heartbeats=max_heartbeats,
    )
    result = _execute_quote(req, ctx)
    emit_result(result, ctx=ctx, command_id="quotecast.quote")


def stream_cmd(
    *,
    vwd_id: _VwdIds = None,
    metric: _Metrics = None,
    subscribe: _Subscriptions = None,
    mode: Annotated[
        Literal["snapshot", "batch"],
        Parameter(help="Emit accumulated snapshots or individual batch events."),
    ] = "snapshot",
    source_tz: Annotated[
        str,
        Parameter(help="IANA timezone for LastDatetimeUTC in snapshot mode."),
    ] = "Europe/Paris",
    max_batches: Annotated[
        int | None,
        Parameter(help="Stop after emitting N matching batches (>= 1)."),
    ] = None,
    duration: Annotated[
        float | None,
        Parameter(help="Stop after N seconds (finite positive float)."),
    ] = None,
    auto_reconnect: Annotated[
        bool,
        Parameter(
            help=(
                "Reconnect and replay subscriptions after a session reset, "
                "network error, server error or unreadable reply."
            ),
        ),
    ] = True,
    max_reconnects: Annotated[
        int | None,
        Parameter(help="Max consecutive reconnects (>= 0, default unlimited)."),
    ] = None,
    include_heartbeats: Annotated[
        bool,
        Parameter(help="Also emit empty heartbeat batches."),
    ] = False,
    evict_on_unsubscribe: Annotated[
        bool,
        Parameter(
            help="Remove metrics from snapshot when unregistered (default: True)."
        ),
    ] = True,
    live: Annotated[
        bool | None,
        Parameter(help="Use Rich Live table updates (auto on TTY)."),
    ] = None,
) -> None:
    """Stream real-time quotes as NDJSON, CSV, or live/plain tables."""
    ctx = get_context()
    validate_output_options(ctx, command_id="quotecast.stream")
    _validate_subscription_flags(vwd_id, metric, subscribe)
    req = StreamCommandInput(
        vwd_ids=vwd_id,
        metrics=metric,
        subscriptions=_parse_subscribe_specs(subscribe),
        mode=mode,
        source_tz=source_tz,
        max_batches=max_batches,
        duration=duration,
        auto_reconnect=auto_reconnect,
        max_reconnects=max_reconnects,
        include_heartbeats=include_heartbeats,
        evict_on_unsubscribe=evict_on_unsubscribe,
        live=live,
    )
    _execute_stream(req, ctx)


def _dispatch_quotecast_json(
    sub_tokens: tuple[str, ...], raw_json: str, ctx: QuotecastContext
) -> None:
    spec = _CATALOG.get(sub_tokens)
    if spec is not None:
        _invoke_with_json(spec, raw_json, ctx)
        return
    if sub_tokens[:1] in _CATALOG:
        raise ValueError(
            "--json cannot be combined with extra arguments "
            f"({' '.join(sub_tokens[1:])!r}) for 'quotecast {sub_tokens[0]}'."
        )
    raise ValueError(
        f"--json is not supported for 'quotecast {' '.join(sub_tokens)}'. "
        "Run 'degiro-connector quotecast schema' to list commands."
    )


def build_quotecast_app() -> (
    tuple[cyclopts.App, dict[tuple[str, ...], QuotecastCommandSpec]]
):
    """Construct the ``quotecast`` namespace Cyclopts app and command catalog."""
    app = new_app(
        "quotecast", "Read-only VWD historical charts and real-time quote streaming."
    )
    app.command(config_setup, name="config-setup")
    app.command(config_show, name="config-show")
    app.command(config_clear, name="config-clear")
    app.command(schema_cmd, name="schema")
    app.command(chart_cmd, name="chart")
    app.command(quote_cmd, name="quote")
    app.command(stream_cmd, name="stream")

    @app.meta.default
    def quotecast_meta(
        *tokens: Annotated[str, Parameter(show=False, allow_leading_hyphen=True)],
        quotecast_file: Path | None = None,
        user_token: Annotated[
            int | None,
            Parameter(help="Numeric DEGIRO user_token (overrides env/quotecast.json)."),
        ] = None,
    ) -> None:
        ctx = build_quotecast_context_from_base(
            get_base_context(),
            quotecast_file=quotecast_file,
            user_token=user_token,
        )
        for name in ctx.unknown_settings:
            sys.stderr.write(
                f"Warning: unknown setting {name!r} in {ctx.config_file} is ignored.\n"
            )
        token = set_context(ctx)
        try:
            run_tokens(
                app,
                tokens,
                ctx,
                lambda target, raw: _dispatch_quotecast_json(target, raw, ctx),
            )
        finally:
            reset_context(token)

    return app, _CATALOG
