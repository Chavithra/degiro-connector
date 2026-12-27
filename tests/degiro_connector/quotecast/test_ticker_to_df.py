from datetime import datetime, timedelta, timezone

import polars as pl
import pytest

from degiro_connector.quotecast.models.metric import Metric, MetricType
from degiro_connector.quotecast.models.ticker import Ticker
from degiro_connector.quotecast.tools.ticker_to_df import TickerToDF

pytestmark = pytest.mark.quotecast


def test_build_df_handles_float_metrics_and_partial_null_last_time():
    metrics = [
        Metric(product_id="P1", metric_type=MetricType.FullName, value="Alpha"),
        Metric(product_id="P1", metric_type=MetricType.LastPrice, value=123.45),
        Metric(product_id="P1", metric_type=MetricType.LastVolume, value=50.0),
        Metric(product_id="P1", metric_type=MetricType.LastDate, value="2026-06-01"),
        Metric(product_id="P1", metric_type=MetricType.LastTime, value="14:30:00"),
        # P2 has LastDate without LastTime -> must default to 00:00:00, not null!
        Metric(product_id="P2", metric_type=MetricType.LastPrice, value=10.5),
        Metric(product_id="P2", metric_type=MetricType.LastDate, value="2026-06-01"),
    ]

    df = TickerToDF.build_df(metrics).sort("product_id")
    assert df.schema["LastPrice"] == pl.Float64
    assert df.schema["LastVolume"] == pl.Int64
    assert df.schema["FullName"] == pl.Utf8
    assert "LastDate" not in df.columns
    assert "LastTime" not in df.columns

    rows = {row["product_id"]: row for row in df.to_dicts()}
    assert rows["P1"]["LastPrice"] == pytest.approx(123.45)
    assert rows["P1"]["LastVolume"] == 50
    assert rows["P1"]["FullName"] == "Alpha"
    # Europe/Paris CEST (UTC+2) -> 12:30:00 UTC
    assert rows["P1"]["LastDatetimeUTC"] == datetime(2026, 6, 1, 12, 30, 0)
    # P2 LastDate=2026-06-01 + default 00:00:00 Paris CEST -> 2026-05-31 22:00:00 UTC
    assert rows["P2"]["LastDatetimeUTC"] == datetime(2026, 5, 31, 22, 0, 0)


def test_build_df_handles_non_existent_dst_time_without_crashing():
    metrics = [
        Metric(product_id="P1", metric_type=MetricType.LastDate, value="2026-03-29"),
        Metric(product_id="P1", metric_type=MetricType.LastTime, value="02:30:00"),
    ]
    df = TickerToDF.build_df(metrics)
    assert df["LastDatetimeUTC"].to_list() == [None]


def test_ticker_to_df_parse_merge_heartbeat_and_reset():
    parser = TickerToDF()
    t1 = Ticker(
        json_text=(
            '[{"m":"a_req","v":["360017018.LastPrice",1]},'
            '{"m":"a_req","v":["360017018.LastVolume",2]},'
            '{"m":"un","v":[1,101.25]},'
            '{"m":"un","v":[2,200]}]'
        ),
        response_datetime=datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        request_duration=timedelta(milliseconds=250),
    )
    df1 = parser.parse(t1)
    assert df1 is not None
    row = df1.to_dicts()[0]
    assert row["product_id"] == "360017018"
    assert row["LastPrice"] == pytest.approx(101.25)
    assert row["LastVolume"] == 200
    assert row["request_duration_s"] == pytest.approx(0.25)
    assert row["response_datetime_utc"] == datetime(2026, 6, 1, 12, 0, 0)

    # Heartbeat returns None and preserves stored metrics
    heartbeat = Ticker(
        json_text='[{"m":"h"}]',
        response_datetime=datetime(2026, 6, 1, 12, 0, 5, tzinfo=timezone.utc),
        request_duration=timedelta(milliseconds=10),
    )
    assert parser.parse(heartbeat) is None
    assert len(parser.stored_metric_list) == 2

    # Subsequent price update merges onto existing LastVolume
    t2 = Ticker(
        json_text='[{"m":"un","v":[1,102.5]}]',
        response_datetime=datetime(2026, 6, 1, 12, 0, 10, tzinfo=timezone.utc),
        request_duration=timedelta(milliseconds=50),
    )
    df2 = parser.parse(t2)
    assert df2 is not None
    row2 = df2.to_dicts()[0]
    assert row2["LastPrice"] == pytest.approx(102.5)
    assert row2["LastVolume"] == 200
    assert row2["request_duration_s"] == pytest.approx(0.05)

    # reset() clears all stored parser and dataframe state
    parser.reset()
    assert parser.last_df is None
    assert parser.last_metric_list == []
    assert parser.stored_metric_list == []
