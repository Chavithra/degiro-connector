from collections.abc import Sequence
from datetime import datetime
import logging
import os
from typing import Any

from degiro_connector.quotecast import (
    ChartRequest,
    ChartSeries,
    Interval,
    ObjectSeries,
    OhlcSeries,
    PriceSeries,
    QuotecastClient,
    SeriesSpec,
    VolumeSeries,
)

logging.basicConfig(level=logging.INFO)


def _format_cell(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    return str(value)


def _is_numeric_col(rows: Sequence[Sequence[Any]], col_idx: int) -> bool:
    seen = [r[col_idx] for r in rows if r[col_idx] is not None]
    return bool(seen) and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in seen
    )


def _format_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    max_rows: int = 10,
) -> str:
    half = max_rows // 2
    if len(rows) > max_rows:
        display: list[list[str]] = [[_format_cell(v) for v in r] for r in rows[:half]]
        display.append(["..."] * len(headers))
        display.extend([_format_cell(v) for v in r] for r in rows[-half:])
    else:
        display = [[_format_cell(v) for v in r] for r in rows]

    widths = [
        max([len(h), *(len(r[i]) for r in display)]) for i, h in enumerate(headers)
    ]
    right_align = [_is_numeric_col(rows, i) for i in range(len(headers))]

    def _border(left: str, mid: str, right: str) -> str:
        return left + mid.join("─" * (w + 2) for w in widths) + right

    def _row_line(cells: Sequence[str], *, align_right: Sequence[bool]) -> str:
        formatted = [
            f" {c.rjust(w) if r else c.ljust(w)} "
            for c, w, r in zip(cells, widths, align_right)
        ]
        return "│" + "│".join(formatted) + "│"

    lines = [
        f"shape: ({len(rows)}, {len(headers)})",
        _border("┌", "┬", "┐"),
        _row_line(headers, align_right=[False] * len(headers)),
        _border("├", "┼", "┤"),
        *(_row_line(r, align_right=right_align) for r in display),
        _border("└", "┴", "┘"),
    ]
    return "\n".join(lines)


def _series_to_table(series: ChartSeries) -> str:
    if isinstance(series, PriceSeries):
        headers: list[str] = ["timestamp", "price"]
        rows: list[tuple[Any, ...]] = [(p.timestamp, p.price) for p in series.points]
    elif isinstance(series, VolumeSeries):
        headers = ["timestamp", "volume"]
        rows = [(p.timestamp, p.volume) for p in series.points]
    elif isinstance(series, OhlcSeries):
        headers = ["timestamp", "open", "high", "low", "close"]
        rows = [(b.timestamp, b.open, b.high, b.low, b.close) for b in series.bars]
    elif isinstance(series, ObjectSeries):
        headers = ["field", "value"]
        rows = list(series.data.items())
    else:
        width = len(series.rows[0]) if series.rows else 1
        headers = ["timestamp", *(f"col_{i}" for i in range(1, width))]
        rows = list(series.rows)
    return f"=== {series.id} ({type(series).__name__}) ===\n" + _format_table(
        headers, rows
    )


user_token = int(os.environ["DEGIRO_USER_TOKEN"])
chart_request = ChartRequest(
    series=[
        SeriesSpec.info("360148977"),
        SeriesSpec.price("360148977"),
        SeriesSpec.ohlc("360148977"),
        SeriesSpec.volume("360148977"),
    ],
    period=Interval.P1D,
    resolution=Interval.PT60M,
    culture="fr-FR",
    tz="Europe/Paris",
)

with QuotecastClient(user_token=user_token) as client:
    chart = client.charts.get(chart_request)

for series in chart.series:
    print(_series_to_table(series))
    print()
