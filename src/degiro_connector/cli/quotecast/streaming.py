"""Quotecast CLI streaming emitters, deferred file sink, and executors."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time
from types import TracebackType
from typing import Any, Literal, Protocol, TextIO

import requests
from rich.console import Console
from rich.live import Live

from degiro_connector.cli.presets import load_user_presets, resolve_preset
from degiro_connector.cli.quotecast.context import (
    QuotecastContext,
    open_quotecast_client,
)
from degiro_connector.cli.quotecast.models import (
    ChartCommandInput,
    QuoteCommandInput,
    StreamCommandInput,
    _iso_dt,
    serialize_chart,
)
from degiro_connector.cli.query import compile_query, evaluate_compiled_query
from degiro_connector.cli.renderers import (
    build_rich_table,
    render_csv,
    render_table,
)
from degiro_connector.cli.tabular import (
    ColumnSpec,
    TableDataset,
    dataset_to_records,
    infer_alignments,
    match_columns,
    strip_terminal_controls,
    to_table_dataset,
)
from degiro_connector.core.exceptions import DeGiroTransportError
from degiro_connector.quotecast import MetricType, QuoteBatch, QuoteSnapshot
from degiro_connector.quotecast.snapshot import snapshot_columns

_BATCH_COLUMNS: tuple[str, ...] = (
    "event",
    "vwd_id",
    "metric",
    "value",
    "response_datetime_utc",
    "request_duration_s",
)
_LIVE_BATCH_TAIL_SIZE = 25

# ---------------------------------------------------------------------------
# Streaming helpers & renderers
# ---------------------------------------------------------------------------


def _snapshot_columns_for_subscriptions(
    request_map: dict[str, tuple[MetricType, ...]],
) -> list[str]:
    ordered, has_last_date = snapshot_columns(request_map.values())
    cols = ["vwd_id", *(mt.value for mt in ordered)]
    if has_last_date:
        cols.append("LastDatetimeUTC")
    cols.extend(("request_duration_s", "response_datetime_utc"))
    return cols


def _resolve_stream_columns(
    base_columns: Sequence[str],
    selected_columns: Sequence[str] | None,
) -> list[str]:
    if selected_columns is None:
        return list(base_columns)
    return [base_columns[i] for i in match_columns(base_columns, selected_columns)]


def _json_native_rows(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {k: _iso_dt(v) if isinstance(v, datetime) else v for k, v in row.items()}
        for row in rows
    ]


def _batch_to_rows(
    batch: QuoteBatch,
    *,
    include_heartbeats: bool,
) -> list[dict[str, Any]]:
    ts = batch.response_datetime.isoformat()
    dur = batch.request_duration.total_seconds()
    rows: list[dict[str, Any]] = []
    for metric in batch.metrics:
        rows.append(
            {
                "event": "update",
                "vwd_id": metric.vwd_id,
                "metric": metric.metric_type.value,
                "value": metric.value,
                "response_datetime_utc": ts,
                "request_duration_s": dur,
            }
        )
    for key in batch.unregistered:
        rows.append(
            {
                "event": "unregistered",
                "vwd_id": key.vwd_id,
                "metric": key.metric_type.value,
                "value": None,
                "response_datetime_utc": ts,
                "request_duration_s": dur,
            }
        )
    if not rows and batch.is_heartbeat and include_heartbeats:
        rows.append(
            {
                "event": "heartbeat",
                "vwd_id": None,
                "metric": None,
                "value": None,
                "response_datetime_utc": ts,
                "request_duration_s": dur,
            }
        )
    return rows


def _rows_to_dataset(
    rows: Sequence[dict[str, Any]],
    columns: Sequence[str],
) -> TableDataset:
    col_specs = [ColumnSpec(key=col) for col in columns]
    body = [tuple(row.get(col) for col in columns) for row in rows]
    return TableDataset(columns=infer_alignments(col_specs, body), rows=tuple(body))


class _TextSink(Protocol):
    def write(self, text: str, /) -> object: ...

    def flush(self) -> None: ...


class _StreamEmitter:
    """Incrementally writes NDJSON, fixed-header CSV, or table updates."""

    def __init__(
        self,
        *,
        ctx: QuotecastContext,
        sink: _TextSink,
        base_columns: list[str],
        use_live: bool,
        mode: Literal["snapshot", "batch"],
    ) -> None:
        self._ctx = ctx
        self._compiled_query = (
            compile_query(ctx.query) if ctx.query is not None else None
        )
        self._sink = sink
        self._base_columns = base_columns
        self._selected_columns = ctx.columns
        self._effective_columns = (
            base_columns
            if ctx.query is not None
            else _resolve_stream_columns(base_columns, ctx.columns)
        )
        self._use_live = use_live
        self._mode = mode
        self._csv_columns: list[str] | None = None
        self._dropped_columns: set[str] = set()
        self._live_tail: deque[dict[str, Any]] = deque(maxlen=_LIVE_BATCH_TAIL_SIZE)
        self._live: Live | None = None
        self._styled_table = ctx.styled_tables

    def __enter__(self) -> _StreamEmitter:
        if self._use_live:
            self._live = Live(
                build_rich_table(
                    _rows_to_dataset((), self._effective_columns),
                    styled=True,
                    no_header=self._ctx.no_header,
                ),
                console=Console(markup=False, highlight=False),
                refresh_per_second=4,
                transient=False,
            )
            self._live.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._live is not None:
            self._live.__exit__(exc_type, exc_val, exc_tb)
            self._live = None

    def _write_flushed(self, text: str) -> bool:
        """Write *text* at once; return False if there was nothing to write."""
        if not text:
            return False
        self._sink.write(text)
        self._sink.flush()
        return True

    def _write_ndjson(self, items: Sequence[Any]) -> bool:
        return self._write_flushed(
            "".join(
                json.dumps(item, separators=(",", ":"), ensure_ascii=False) + "\n"
                for item in items
            )
        )

    def _emit_ndjson(self, rows: list[dict[str, Any]]) -> bool:
        if self._compiled_query is None:
            columns = self._effective_columns
            return self._write_ndjson(
                [{col: row.get(col) for col in columns} for row in rows]
            )
        projected = evaluate_compiled_query(self._compiled_query, rows)
        if self._selected_columns is not None:
            dataset = to_table_dataset(
                projected, selected_columns=self._selected_columns
            )
            return self._write_ndjson(dataset_to_records(dataset))
        return self._write_ndjson(
            projected if isinstance(projected, list) else [projected]
        )

    def _project_csv_rows(
        self, rows: list[dict[str, Any]]
    ) -> tuple[list[str], list[dict[str, Any]]]:
        if self._compiled_query is None:
            return self._effective_columns, rows
        # Fill missing columns first so the first batch already has all of them.
        filled = [{col: row.get(col) for col in self._base_columns} for row in rows]
        dataset = to_table_dataset(
            evaluate_compiled_query(self._compiled_query, filled),
            selected_columns=self._selected_columns,
        )
        return [c.label for c in dataset.columns], dataset_to_records(dataset)

    def _warn_dropped_columns(self, cols: list[str], header: list[str]) -> None:
        new = [c for c in cols if c not in header and c not in self._dropped_columns]
        if new:
            self._dropped_columns.update(new)
            _warn(f"column(s) not in the CSV header left out: {', '.join(new)}")

    def _emit_csv(self, rows: list[dict[str, Any]]) -> bool:
        cols, records = self._project_csv_rows(rows)
        if not records:
            return False
        is_first = self._csv_columns is None and bool(cols)
        if is_first:
            self._csv_columns = cols
        header = self._csv_columns or []
        self._warn_dropped_columns(cols, header)
        dataset = TableDataset(
            columns=tuple(ColumnSpec(key=col) for col in header),
            rows=tuple(tuple(record.get(col) for col in header) for record in records),
        )
        return self._write_flushed(
            render_csv(
                dataset,
                delimiter=self._ctx.csv_delimiter,
                no_header=self._ctx.no_header or not is_first,
            )
        )

    def _render_dataset_table(self, dataset: TableDataset) -> bool:
        if not dataset.rows:
            return False
        if self._live is not None:
            self._live.update(
                build_rich_table(dataset, styled=True, no_header=self._ctx.no_header)
            )
            return True
        self._write_flushed(
            render_table(
                dataset,
                styled=self._styled_table,
                no_header=self._ctx.no_header,
            )
        )
        return True

    def _table_dataset_for_query(
        self,
        compiled_query: Any,
        rows: list[dict[str, Any]],
    ) -> TableDataset | None:
        projected = evaluate_compiled_query(compiled_query, rows)
        if (
            self._use_live
            and self._mode == "batch"
            and isinstance(projected, list)
            and all(isinstance(r, dict) for r in projected)
        ):
            if not projected:
                return None
            self._live_tail.extend(projected)
            return to_table_dataset(
                list(self._live_tail),
                selected_columns=self._selected_columns,
            )
        return to_table_dataset(projected, selected_columns=self._selected_columns)

    def _emit_table(self, rows: list[dict[str, Any]]) -> bool:
        if self._compiled_query is not None:
            dataset = self._table_dataset_for_query(self._compiled_query, rows)
            if dataset is None:
                return False
        elif self._use_live and self._mode == "batch":
            self._live_tail.extend(rows)
            dataset = _rows_to_dataset(self._live_tail, self._effective_columns)
        else:
            dataset = _rows_to_dataset(rows, self._effective_columns)
        return self._render_dataset_table(dataset)

    def emit(self, rows: list[dict[str, Any]]) -> bool:
        if self._ctx.output == "json":
            return self._emit_ndjson(rows)
        if self._ctx.output == "csv":
            return self._emit_csv(rows)
        return self._emit_table(rows)

    def emit_heartbeat(self, rows: list[dict[str, Any]]) -> bool:
        if not rows:
            return False
        if self._compiled_query is not None or self._selected_columns is not None:
            return self.emit(rows)  # The user chose what a row looks like.
        if self._ctx.output == "json":
            return self._write_ndjson(rows)
        if self._ctx.output == "csv":
            return self._emit_csv(rows)
        return self._render_dataset_table(_rows_to_dataset(rows, list(_BATCH_COLUMNS)))


class _DeferredFile:
    """Replaces ``path`` at the first write, so a failed start keeps the old file."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._handle: TextIO | None = None

    def open(self) -> TextIO:
        if self._handle is None:
            target = Path(os.path.realpath(self._path))
            if not (target.exists() and not target.is_file()):
                target.parent.mkdir(parents=True, exist_ok=True)
            self._handle = target.open("w", encoding="utf-8", newline="")
        return self._handle

    def write(self, text: str, /) -> object:
        return self.open().write(text)

    def flush(self) -> None:
        if self._handle is not None:
            self._handle.flush()

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()


@contextmanager
def _open_stream_sink(out: Path | None) -> Iterator[_TextSink]:
    if out is None:
        yield sys.stdout
        return
    deferred = _DeferredFile(out)
    try:
        yield deferred
        deferred.open()  # A stream that ended without quotes leaves an empty file.
    finally:
        deferred.close()


# ---------------------------------------------------------------------------
# Core command executors & JSON/schema helpers
# ---------------------------------------------------------------------------


def _execute_chart(req: ChartCommandInput, ctx: QuotecastContext) -> dict[str, Any]:
    chart_request = req.to_chart_request()
    with open_quotecast_client(ctx) as client:
        chart = client.charts.get(chart_request)
    return serialize_chart(chart)


def _warn(text: str) -> None:
    sys.stderr.write(f"Warning: {strip_terminal_controls(text)}\n")


def _warn_rejected(batch: QuoteBatch) -> None:
    for frame in batch.rejected:
        _warn(f"subscription rejected: {frame.detail}")


def _warn_reconnect(exc: Exception, delay: float) -> None:
    when = f"in {delay:.0f} s" if delay else "now"
    _warn(f"stream interrupted ({exc}); reconnecting {when}.")


def _execute_quote(
    req: QuoteCommandInput,
    ctx: QuotecastContext,
) -> list[dict[str, Any]]:
    request_map = req.subscription_map()
    snapshot = QuoteSnapshot()
    with open_quotecast_client(ctx) as client:
        with client.open_stream() as stream:
            stream.subscribe(request_map)
            data_batches = 0
            heartbeats = 0
            while data_batches < req.polls:
                batch = stream.poll()
                _warn_rejected(batch)
                if batch.is_heartbeat:
                    heartbeats += 1
                    if heartbeats > req.max_heartbeats:
                        break
                    continue
                if not batch.metrics and not batch.unregistered:
                    continue
                heartbeats = 0
                snapshot = snapshot.apply(batch)
                data_batches += 1
    return snapshot.to_rows(source_tz=req.source_tz)


def _resolve_use_live(req: StreamCommandInput, ctx: QuotecastContext) -> bool:
    if req.live is None:
        return ctx.output == "table" and ctx.styled_tables
    return bool(req.live and ctx.output == "table" and ctx.out is None)


def _deadline_reached(deadline: float | None) -> bool:
    return deadline is not None and time.monotonic() >= deadline


def _batch_rows_for_mode(
    req: StreamCommandInput,
    batch: QuoteBatch,
    snapshot: QuoteSnapshot,
) -> tuple[QuoteSnapshot, list[dict[str, Any]], bool]:
    if req.mode != "snapshot":
        return (
            snapshot,
            _batch_to_rows(batch, include_heartbeats=req.include_heartbeats),
            False,
        )
    if not batch.is_heartbeat:
        snapshot = snapshot.apply(batch, evict_on_unsubscribe=req.evict_on_unsubscribe)
    rows = _json_native_rows(snapshot.to_rows(source_tz=req.source_tz))
    if not rows and req.include_heartbeats:
        return (
            snapshot,
            _batch_to_rows(batch, include_heartbeats=True),
            batch.is_heartbeat,
        )
    return snapshot, rows, False


def _emit_batch(
    req: StreamCommandInput,
    batch: QuoteBatch,
    snapshot: QuoteSnapshot,
    emitter: _StreamEmitter,
) -> tuple[QuoteSnapshot, bool]:
    snapshot, rows, is_bare_heartbeat = _batch_rows_for_mode(req, batch, snapshot)
    emit = emitter.emit_heartbeat if is_bare_heartbeat else emitter.emit
    return snapshot, bool(rows) and emit(rows)


def _pump_stream_batches(
    req: StreamCommandInput,
    ctx: QuotecastContext,
    request_map: dict[str, tuple[MetricType, ...]],
    emitter: _StreamEmitter,
    deadline: float | None,
) -> None:
    snapshot = QuoteSnapshot()
    emitted_batches = 0
    with (
        open_quotecast_client(ctx) as client,
        client.open_stream(
            request_timeout=ctx.request_timeout,
            _deadline=deadline,
        ) as stream,
    ):
        stream.subscribe(request_map)
        for batch in stream.iter_batches(
            auto_reconnect=req.auto_reconnect,
            max_reconnects=req.max_reconnects,
            _on_reconnect=_warn_reconnect,
        ):
            _warn_rejected(batch)
            if req.include_heartbeats or not batch.is_heartbeat:
                snapshot, emitted = _emit_batch(req, batch, snapshot, emitter)
                emitted_batches += emitted
            if emitted_batches == req.max_batches or _deadline_reached(deadline):
                break


@contextmanager
def _sigterm_as_keyboard_interrupt() -> Iterator[None]:
    """Translate SIGTERM into KeyboardInterrupt so stream cleanup always runs."""
    if (
        not hasattr(signal, "SIGTERM")
        or threading.current_thread() is not threading.main_thread()
    ):
        yield
        return

    def _raise_interrupt(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, _raise_interrupt)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _with_query_preset(ctx: QuotecastContext) -> QuotecastContext:
    """Turn the selected or default preset into ``--query`` and ``--columns``."""
    if ctx.query is not None:
        return ctx
    preset = resolve_preset(
        "quotecast.stream",
        preset_name=ctx.query_preset,
        data=None,
        use_default=ctx.output != "json",
        user_presets=load_user_presets(ctx.query_presets_file),
    )
    if preset is None:
        return ctx
    columns = ctx.columns
    if columns is None and preset.columns is not None:
        columns = tuple(preset.columns)
    return replace(ctx, query=preset.query, columns=columns)


@contextmanager
def _ending_cleanly(deadline: float | None) -> Iterator[None]:
    """Let Ctrl-C, SIGTERM, or a poll cut off by *deadline* end without an error."""
    try:
        with _sigterm_as_keyboard_interrupt():
            yield
    except KeyboardInterrupt:
        return
    except DeGiroTransportError as exc:
        timed_out = isinstance(exc.cause, requests.Timeout)
        if not (timed_out and _deadline_reached(deadline)):
            raise


def _execute_stream(req: StreamCommandInput, ctx: QuotecastContext) -> None:
    ctx = _with_query_preset(ctx)
    request_map = req.subscription_map()
    base_columns = (
        _snapshot_columns_for_subscriptions(request_map)
        if req.mode == "snapshot"
        else list(_BATCH_COLUMNS)
    )
    if ctx.query is None:
        _resolve_stream_columns(base_columns, ctx.columns)  # fail before connecting
    deadline = time.monotonic() + req.duration if req.duration is not None else None
    with (
        _open_stream_sink(ctx.out) as sink,
        _StreamEmitter(
            ctx=ctx,
            sink=sink,
            base_columns=base_columns,
            use_live=_resolve_use_live(req, ctx),
            mode=req.mode,
        ) as emitter,
        _ending_cleanly(deadline),
    ):
        _pump_stream_batches(req, ctx, request_map, emitter, deadline)
