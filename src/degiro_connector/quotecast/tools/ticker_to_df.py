from datetime import datetime, timezone
from typing import Any

import polars as pl

from degiro_connector.quotecast.models.metric import Metric
from degiro_connector.quotecast.models.ticker import Ticker
from degiro_connector.quotecast.tools.ticker_to_metric_list import TickerToMetricList


def _coerce_utc_naive(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _join_metadata_column(
    df: pl.DataFrame,
    values_map: dict[str, Any],
    column_name: str,
) -> pl.DataFrame:
    meta_df = pl.DataFrame(
        {
            "product_id": list(values_map.keys()),
            column_name: list(values_map.values()),
        }
    )
    return df.join(meta_df, on="product_id", how="left")


class TickerToDF:
    @staticmethod
    def merge_metric_list(
        current_data: list[Metric],
        new_data: list[Metric],
    ) -> list[Metric]:
        metric_map = {
            (metric.product_id, metric.metric_type.value): metric
            for metric in current_data
        }
        for new_metric in new_data:
            metric_map[(new_metric.product_id, new_metric.metric_type.value)] = (
                new_metric
            )
        return list(metric_map.values())

    @staticmethod
    def build_df(metric_list: list[Metric]) -> pl.DataFrame:
        rows_by_product: dict[str, dict[str, Any]] = {}
        column_order: list[str] = []
        seen_columns: set[str] = set()

        for metric in metric_list:
            row = rows_by_product.setdefault(
                metric.product_id,
                {"product_id": metric.product_id},
            )
            col_name = metric.metric_type.value
            if col_name not in seen_columns:
                seen_columns.add(col_name)
                column_order.append(col_name)
            row[col_name] = metric.value

        rows = [
            {"product_id": pid, **{col: row.get(col) for col in column_order}}
            for pid, row in rows_by_product.items()
        ]
        df = pl.DataFrame(rows)

        # PRICE & DIFFERENCE
        float_column_list = [
            column
            for column in df.columns
            if column.endswith(("Price", "Difference"))
        ]
        if float_column_list:
            df = df.with_columns(
                pl.col(column).cast(pl.Float64) for column in float_column_list
            )

        # VOLUME & ORDERS
        int_column_list = [
            column
            for column in df.columns
            if column.endswith(("Volume", "Orders"))
        ]
        if int_column_list:
            df = df.with_columns(
                pl.col(column).cast(pl.Float64).cast(pl.Int64)
                for column in int_column_list
            )

        # LASTDATETIMEUTC
        if "LastDate" in df.columns:
            last_time_expr = (
                pl.col("LastTime").cast(pl.Utf8).fill_null("00:00:00")
                if "LastTime" in df.columns
                else pl.lit("00:00:00")
            )
            drop_cols = (
                ["LastDate", "LastTime"] if "LastTime" in df.columns else ["LastDate"]
            )
            df = (
                df.with_columns(
                    (pl.col("LastDate").cast(pl.Utf8) + " " + last_time_expr)
                    .str.strptime(pl.Datetime, format="%Y-%m-%d %H:%M:%S")
                    .dt.replace_time_zone(
                        "Europe/Paris",
                        ambiguous="earliest",
                        non_existent="null",
                    )
                    .dt.convert_time_zone("UTC")
                    .dt.replace_time_zone(None)
                    .alias("LastDatetimeUTC")
                )
                .drop(drop_cols)
            )

        return df

    def __init__(self) -> None:
        self.__last_df: pl.DataFrame | None = None
        self.__last_metric_list: list[Metric] = []
        self.__stored_request_duration_map: dict[str, float] = {}
        self.__stored_response_datetime_map: dict[str, datetime] = {}
        self.__stored_metric_list: list[Metric] = []
        self.__ticker_to_metric_list = TickerToMetricList()

    def reset(self) -> None:
        """Reset all stored parser references and accumulated DataFrame state."""
        self.__last_df = None
        self.__last_metric_list = []
        self.__stored_request_duration_map.clear()
        self.__stored_response_datetime_map.clear()
        self.__stored_metric_list = []
        self.__ticker_to_metric_list = TickerToMetricList()

    @property
    def last_df(self) -> pl.DataFrame | None:
        return self.__last_df

    @property
    def last_metric_list(self) -> list[Metric]:
        return self.__last_metric_list

    @property
    def stored_metric_list(self) -> list[Metric]:
        return self.__stored_metric_list

    @property
    def ticker_to_metric_list(self) -> TickerToMetricList:
        return self.__ticker_to_metric_list

    def add_request_duration_column(
        self,
        df: pl.DataFrame,
        last_metric_list: list[Metric],
        ticker: Ticker,
    ) -> pl.DataFrame:
        updated_map = {
            **self.__stored_request_duration_map,
            **{
                metric.product_id: ticker.request_duration.total_seconds()
                for metric in last_metric_list
            },
        }
        result = _join_metadata_column(df, updated_map, "request_duration_s")
        self.__stored_request_duration_map = updated_map
        return result

    def add_response_datetime_column(
        self,
        df: pl.DataFrame,
        last_metric_list: list[Metric],
        ticker: Ticker,
    ) -> pl.DataFrame:
        utc_naive = _coerce_utc_naive(ticker.response_datetime)
        updated_map = {
            **self.__stored_response_datetime_map,
            **{metric.product_id: utc_naive for metric in last_metric_list},
        }
        result = _join_metadata_column(df, updated_map, "response_datetime_utc")
        self.__stored_response_datetime_map = updated_map
        return result

    def parse(self, ticker: Ticker) -> pl.DataFrame | None:
        last_metric_list = self.__ticker_to_metric_list.parse(ticker=ticker)

        if last_metric_list:
            stored_metric_list = self.merge_metric_list(
                current_data=self.__stored_metric_list,
                new_data=last_metric_list,
            )
            duration_map = {
                **self.__stored_request_duration_map,
                **{
                    metric.product_id: ticker.request_duration.total_seconds()
                    for metric in last_metric_list
                },
            }
            utc_naive = _coerce_utc_naive(ticker.response_datetime)
            datetime_map = {
                **self.__stored_response_datetime_map,
                **{metric.product_id: utc_naive for metric in last_metric_list},
            }
            df = self.build_df(metric_list=stored_metric_list)
            df = _join_metadata_column(df, duration_map, "request_duration_s")
            df = _join_metadata_column(df, datetime_map, "response_datetime_utc")

            # Commit state atomically only after full build succeeds.
            self.__stored_metric_list = stored_metric_list
            self.__stored_request_duration_map = duration_map
            self.__stored_response_datetime_map = datetime_map
        else:
            df = None

        self.__last_df = df
        self.__last_metric_list = last_metric_list
        return df
