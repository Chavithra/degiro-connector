"""Polars-based formatting helpers for Quotecast chart ``Series`` objects."""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta

from isodate import Duration, parse_duration
import polars as pl

from degiro_connector.quotecast.models.chart import Series


class SeriesFormatter:
    @staticmethod
    def is_timeseries(series: Series) -> bool:
        return series.type in ("time", "ohlc")

    @staticmethod
    def parse_date_and_resolution(
        times: str,
    ) -> tuple[datetime, timedelta | Duration]:
        """Extract ``(start_datetime, resolution_interval)`` from ``times``.

        Examples:
            ``"2021-10-28/P6M"``
            ``"2021-11-03T00:00:00/PT1H"``
        """
        start, resolution = times.split(sep="/", maxsplit=1)
        if start.endswith("Z"):
            start = f"{start[:-1]}+00:00"
        start_datetime = datetime.fromisoformat(start)
        resolution_interval = parse_duration(resolution)
        return start_datetime, resolution_interval

    @staticmethod
    def format_timestamp(
        df: pl.DataFrame,
        column: str,
        start: datetime,
        resolution: timedelta | Duration,
    ) -> pl.DataFrame:
        if isinstance(resolution, timedelta):
            return df.with_columns(
                (pl.col(column) * resolution).cast(pl.Duration) + start
            )
        # Calendar duration (months/years) from isodate.Duration
        months = int(resolution.months) + int(resolution.years) * 12
        extra_td = resolution.tdelta
        steps = df[column].to_list()
        timestamps = [
            (
                None
                if step is None
                else _add_calendar_steps(start, int(step), months, extra_td)
            )
            for step in steps
        ]
        return df.with_columns(pl.Series(name=column, values=timestamps))

    @classmethod
    def format(
        cls,
        series: Series,
        columns: list[str] | None = None,
    ) -> pl.DataFrame:
        if not cls.is_timeseries(series=series):
            raise TypeError(f"Only timeseries can be formatted, type={series.type}")

        if series.times is None:
            raise AttributeError("The attribute `times` is empty.")

        if not isinstance(series.data, list):
            raise TypeError(
                f"Expected list data for timeseries, got {type(series.data).__name__}."
            )

        if columns is None:
            if series.id.startswith("price"):
                columns = ["timestamp", "price"]
            elif series.id.startswith("volume"):
                columns = ["timestamp", "volume"]
            elif series.id.startswith("ohlc"):
                columns = ["timestamp", "open", "high", "low", "close"]

        if not series.data:
            return pl.DataFrame(schema=columns or {})

        df = pl.DataFrame(
            data=series.data,
            orient="row",
            schema=columns,
        )
        start, resolution = cls.parse_date_and_resolution(times=series.times)
        column = df.columns[0]
        return cls.format_timestamp(
            df=df,
            column=column,
            start=start,
            resolution=resolution,
        )

    @classmethod
    def format_series(
        cls,
        series: Series,
        columns: list[str] | None = None,
    ) -> pl.DataFrame:
        if cls.is_timeseries(series=series):
            return cls.format(series=series, columns=columns)
        return pl.DataFrame(series.data)


def _add_calendar_steps(
    start: datetime,
    step: int,
    months_per_step: int,
    tdelta_per_step: timedelta,
) -> datetime:
    total_months = (start.month - 1) + step * months_per_step
    year = start.year + total_months // 12
    month = total_months % 12 + 1
    # Clamp day to last valid day of target month
    day = min(start.day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day) + tdelta_per_step * step
