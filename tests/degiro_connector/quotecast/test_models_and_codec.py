from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from types import MappingProxyType

from isodate import Duration
import pytest

from degiro_connector.core.exceptions import (
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.quotecast import codec
from degiro_connector.quotecast.models.chart import (
    Chart,
    ChartRequest,
    Interval,
    ObjectSeries,
    OhlcBar,
    OhlcSeries,
    PricePoint,
    PriceSeries,
    RawSeriesSpec,
    RawTimeSeries,
    SeriesKind,
    SeriesSpec,
    VolumePoint,
    VolumeSeries,
)
from degiro_connector.quotecast.models.metric import (
    MetricKey,
    MetricType,
    NumericMetric,
    TextMetric,
    validate_vwd_id,
)
from degiro_connector.quotecast.models.stream import (
    NumericFrame,
    QuoteBatch,
    RegistrationFrame,
    TextFrame,
    UnregistrationFrame,
)

pytestmark = pytest.mark.quotecast


@pytest.mark.parametrize(
    "bad_id",
    ["", "   ", "A B", "A\tB", "A\u00a0B", "A;B", "A(B)", "A)B"],
)
def test_metric_key_rejects_invalid_vwd_id(bad_id: str) -> None:
    with pytest.raises(ValueError):
        MetricKey(vwd_id=bad_id, metric_type=MetricType.LastPrice)


def test_metric_key_and_metrics_validation() -> None:
    assert validate_vwd_id("AAPL.BATS,E") == "AAPL.BATS,E"
    key = MetricKey(vwd_id="AAPL.BATS,E", metric_type=MetricType.LastPrice)
    assert key.vwd_id == "AAPL.BATS,E"
    assert key.metric_type is MetricType.LastPrice

    with pytest.raises(TypeError):
        MetricKey(vwd_id="123", metric_type="LastPrice")  # type: ignore[arg-type]

    num = NumericMetric("AAPL.BATS,E", MetricType.LastPrice, 150)
    assert isinstance(num.value, float)
    assert num.value == 150.0
    assert num.key == key

    for bad_val in [True, False, math.nan, math.inf, -math.inf]:
        with pytest.raises(ValueError):
            NumericMetric("123", MetricType.LastPrice, bad_val)

    with pytest.raises(TypeError):
        NumericMetric("123", MetricType.LastPrice, "150.0")  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        NumericMetric("123", "LastPrice", 1.0)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        NumericMetric("", MetricType.LastPrice, 1.0)

    txt = TextMetric("AAPL.BATS,E", MetricType.FullName, "Apple Inc.")
    assert txt.value == "Apple Inc."
    assert txt.key == MetricKey("AAPL.BATS,E", MetricType.FullName)

    with pytest.raises(TypeError):
        TextMetric("123", MetricType.FullName, 123)  # type: ignore[arg-type]

    with pytest.raises(TypeError):
        TextMetric("123", "FullName", "Apple")  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        TextMetric("bad id", MetricType.FullName, "Apple")


def test_series_spec_and_chart_request() -> None:
    assert SeriesSpec.info("360148977").to_wire() == "issueid:360148977"
    assert SeriesSpec.price("360148977").to_wire() == "price:issueid:360148977"
    assert SeriesSpec.volume("360148977").to_wire() == "volume:issueid:360148977"
    assert SeriesSpec.ohlc("360148977").to_wire() == "ohlc:issueid:360148977"
    assert SeriesSpec.price("AAPL", prefix="vwdkey").to_wire() == "price:vwdkey:AAPL"
    assert SeriesSpec.info("1").kind is SeriesKind.INFO

    for bad_issue in ["", " ", "12 3", "12:3"]:
        with pytest.raises(ValueError):
            SeriesSpec.price(bad_issue)

    with pytest.raises(ValueError):
        SeriesSpec.price("1", prefix="bad:prefix")

    with pytest.raises(TypeError):
        SeriesSpec(kind="price", issue_id="1")  # type: ignore[arg-type]

    raw = RawSeriesSpec("price:vwdkey:AAPL.BATS,E")
    assert raw.to_wire() == "price:vwdkey:AAPL.BATS,E"
    for bad_raw in ["", "  ", "price:a b"]:
        with pytest.raises(ValueError):
            RawSeriesSpec(bad_raw)

    req = ChartRequest(
        series=[SeriesSpec.price("360148977"), raw],
        period=Interval.P1D,
        resolution=Interval.PT60M,
        extra_params={"lang": "en"},
    )
    assert req.culture == "en-US"
    assert req.tz == "UTC"
    assert len(req.series) == 2
    assert req.extra_params["lang"] == "en"
    with pytest.raises(TypeError):
        req.extra_params["x"] = "y"  # type: ignore[index]

    with pytest.raises(ValueError):
        ChartRequest(series=[], period=Interval.P1D, resolution=Interval.PT1H)
    with pytest.raises(TypeError):
        ChartRequest(
            series=["price:issueid:1"],  # type: ignore[list-item]
            period=Interval.P1D,
            resolution=Interval.PT1H,
        )
    with pytest.raises(TypeError):
        ChartRequest(
            series=[SeriesSpec.price("1")],
            period="P1D",  # type: ignore[arg-type]
            resolution=Interval.PT1H,
        )
    with pytest.raises(TypeError):
        ChartRequest(
            series=[SeriesSpec.price("1")],
            period=Interval.P1D,
            resolution="PT1H",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        ChartRequest(
            series=[SeriesSpec.price("1")],
            period=Interval.P1D,
            resolution=Interval.PT1H,
            culture="   ",
        )
    with pytest.raises(ValueError):
        ChartRequest(
            series=[SeriesSpec.price("1")],
            period=Interval.P1D,
            resolution=Interval.PT1H,
            tz="",
        )
    with pytest.raises(ValueError):
        ChartRequest(
            series=[SeriesSpec.price("1")],
            period=Interval.P1D,
            resolution=Interval.PT1H,
            extra_params={"": "v"},
        )
    with pytest.raises(ValueError):
        ChartRequest(
            series=[SeriesSpec.price("1")],
            period=Interval.P1D,
            resolution=Interval.PT1H,
            extra_params={"callback": "   "},
        )
    with pytest.raises(TypeError):
        ChartRequest(
            series=[SeriesSpec.price("1")],
            period=Interval.P1D,
            resolution=Interval.PT1H,
            extra_params={"k": 1},  # type: ignore[dict-item]
        )


def test_chart_series_models_and_object_deep_freeze() -> None:
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    p = PriceSeries(
        id="price:issueid:1",
        expires=now,
        start=now,
        resolution=timedelta(hours=1),
        points=(PricePoint(timestamp=now, price=10.5),),
    )
    v = VolumeSeries(
        id="volume:issueid:1",
        expires=now,
        start=now,
        resolution=timedelta(hours=1),
        points=(VolumePoint(timestamp=now, volume=100.0),),
    )
    o = OhlcSeries(
        id="ohlc:issueid:1",
        expires=now,
        start=now,
        resolution=Duration(months=1),
        bars=(OhlcBar(timestamp=now, open=1.0, high=2.0, low=0.5, close=1.5),),
    )
    r = RawTimeSeries(
        id="custom:issueid:1",
        expires=now,
        start=now,
        resolution=timedelta(minutes=5),
        rows=((now, 1.0, 2.0),),
    )
    obj = ObjectSeries(
        id="issueid:1",
        expires=now,
        data={"nested": [1, {"x": 2.5}]},
    )
    with pytest.raises(TypeError):
        obj.data["a"] = 1  # type: ignore[index]

    with pytest.raises(ValueError):
        ObjectSeries(id="issueid:1", expires=now, data={"bad": math.nan})
    with pytest.raises(ValueError):
        ObjectSeries(id="issueid:1", expires=now, data={"bad": [math.inf]})

    nested_src = {"nested": [1.0, {"k": 2.0}]}
    frozen_obj = ObjectSeries(id="issueid:2", expires=now, data=nested_src)
    nested_src["nested"].append(math.nan)  # type: ignore[attr-defined]
    nested_src["nested"][1]["k"] = math.inf  # type: ignore[index]
    assert frozen_obj.data["nested"] == (1.0, {"k": 2.0})
    with pytest.raises(TypeError):
        frozen_obj.data["nested"][1]["k"] = 9.0  # type: ignore[index]
    with pytest.raises(ValueError):
        ObjectSeries(id="x", expires=now, data=MappingProxyType({"x": math.nan}))

    chart = Chart(start="s", end="e", resolution="PT1H", series=(p, v, o, r, obj))
    assert len(chart.series) == 5


def test_chart_point_and_bar_validation() -> None:
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    assert PricePoint(now, 10).price == 10.0
    assert VolumePoint(now, 5).volume == 5.0
    assert OhlcBar(now, 1, 2, 0.5, 1.5).open == 1.0
    for bad_num in [True, False, math.nan, math.inf, -math.inf]:
        with pytest.raises(ValueError):
            PricePoint(now, bad_num)
        with pytest.raises(ValueError):
            VolumePoint(now, bad_num)
        with pytest.raises(ValueError):
            OhlcBar(now, bad_num, 2.0, 0.5, 1.5)
    with pytest.raises(TypeError):
        PricePoint(now, "10.0")  # type: ignore[arg-type]


def test_raw_time_series_validation() -> None:
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    assert (
        RawTimeSeries(
            id="r", expires=now, start=now, resolution=timedelta(hours=1), rows=()
        ).rows
        == ()
    )
    with pytest.raises(ValueError):
        RawTimeSeries(
            id="r", expires=now, start=now, resolution=timedelta(hours=1), rows=((),)
        )
    with pytest.raises(ValueError):
        RawTimeSeries(
            id="r",
            expires=now,
            start=now,
            resolution=timedelta(hours=1),
            rows=((now, 1.0), (now, 1.0, 2.0)),
        )
    with pytest.raises(ValueError):
        RawTimeSeries(
            id="r",
            expires=now,
            start=now,
            resolution=timedelta(hours=1),
            rows=((now, math.nan),),
        )


def test_large_int_overflow_raises_value_error_and_times_spec_strips_resolution() -> (
    None
):
    huge = 10**400
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    assert codec.is_finite_number(huge) is False
    with pytest.raises(ValueError):
        codec.validate_timeout(huge)
    with pytest.raises(ValueError):
        NumericMetric("A", MetricType.LastPrice, huge)
    with pytest.raises(ValueError):
        PricePoint(now, huge)
    with pytest.raises(ValueError):
        VolumePoint(now, huge)
    with pytest.raises(ValueError):
        OhlcBar(now, huge, 1.0, 1.0, 1.0)
    with pytest.raises(ValueError):
        codec.resolve_step_timestamp(now, timedelta(hours=1), huge)
    with pytest.raises(DeGiroValidationError):
        codec.decode_frames(f'[{{"m":"un","v":[1,{huge}]}}]')

    start, resolution = codec.parse_times_spec("2026-01-01T00:00:00Z/PT1H ")
    assert start == datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    assert resolution == timedelta(hours=1)


def test_quotecast_domain_invariants_raw_series_ytd_and_pseudo_aware_dt() -> None:
    from datetime import tzinfo

    from degiro_connector.quotecast.models.metric import validate_response_timing

    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    # 1. RawTimeSeries deeply freezes row[1:] and validates row[0]
    nested_src: dict[str, object] = {"k": [1.0, 2.0]}
    rts = RawTimeSeries(
        id="custom:issueid:1",
        expires=now,
        start=now,
        resolution=timedelta(hours=1),
        rows=((now, nested_src), (None, {"k": [3.0]})),
    )
    nested_src["k"] = [999.0]
    assert rts.rows[0][1]["k"] == (1.0, 2.0)
    with pytest.raises(TypeError):
        rts.rows[0][1]["k"] = (5.0,)

    for bad_ts in (math.nan, "not-a-dt"):
        with pytest.raises(TypeError):
            RawTimeSeries(
                id="r",
                expires=now,
                start=now,
                resolution=timedelta(hours=1),
                rows=((bad_ts, 1.0),),
            )

    # 2. ChartRequest rejects Interval.YTD as resolution, allows it as period
    with pytest.raises(ValueError, match="YTD"):
        ChartRequest(
            series=[SeriesSpec.info("1")],
            period=Interval.YTD,
            resolution=Interval.YTD,
        )
    ok_req = ChartRequest(
        series=[SeriesSpec.info("1")],
        period=Interval.YTD,
        resolution=Interval.P1D,
    )
    assert ok_req.period is Interval.YTD

    # 3. validate_response_timing rejects pseudo-aware tzinfo (utcoffset is None)
    class _NullOffsetTZ(tzinfo):
        def utcoffset(self, dt: datetime | None) -> timedelta | None:
            return None

        def dst(self, dt: datetime | None) -> timedelta | None:
            return None

        def tzname(self, dt: datetime | None) -> str | None:
            return None

    pseudo_aware = datetime(2026, 1, 1, 12, 0, tzinfo=_NullOffsetTZ())
    with pytest.raises(ValueError, match="timezone-aware"):
        validate_response_timing(pseudo_aware, timedelta(0))


def test_quote_batch_validation() -> None:
    aware = datetime(2026, 1, 1, 14, 0, tzinfo=timezone(timedelta(hours=2)))
    batch = QuoteBatch(
        metrics=(),
        unregistered=(),
        response_datetime=aware,
        request_duration=timedelta(milliseconds=5),
    )
    assert batch.is_heartbeat is True
    assert batch.response_datetime == datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    assert batch.response_datetime.tzinfo is timezone.utc

    non_empty = QuoteBatch(
        metrics=(NumericMetric("123", MetricType.LastPrice, 1.0),),
        unregistered=(),
        response_datetime=aware,
        request_duration=timedelta(0),
    )
    assert non_empty.is_heartbeat is False

    unreg_only = QuoteBatch(
        metrics=(),
        unregistered=(MetricKey("123", MetricType.LastPrice),),
        response_datetime=aware,
        request_duration=timedelta(0),
    )
    assert unreg_only.is_heartbeat is False

    with pytest.raises(ValueError):
        QuoteBatch(
            metrics=(),
            unregistered=(),
            response_datetime=datetime(2026, 1, 1, 12, 0),
            request_duration=timedelta(0),
        )
    with pytest.raises(ValueError):
        QuoteBatch(
            metrics=(),
            unregistered=(),
            response_datetime=aware,
            request_duration=timedelta(microseconds=-1),
        )


def test_codec_validators_and_subscriptions() -> None:
    assert codec.validate_user_token(42) == 42
    for bad_token in [0, -1, True, False, "42", 1.5]:
        with pytest.raises(ValueError):
            codec.validate_user_token(bad_token)  # type: ignore[arg-type]

    assert codec.validate_timeout(15) == 15.0
    assert codec.validate_timeout(0.5) == 0.5
    assert codec.validate_timeout(2.5) == 2.5
    for bad_timeout in [0, -5, True, False, math.nan, math.inf, "10"]:
        with pytest.raises(ValueError):
            codec.validate_timeout(bad_timeout)  # type: ignore[arg-type]

    assert codec.is_strict_int(1) is True
    assert codec.is_strict_int(True) is False
    assert codec.is_strict_int(1.0) is False

    assert codec.is_finite_number(1) is True
    assert codec.is_finite_number(1.5) is True
    assert codec.is_finite_number(True) is False
    assert codec.is_finite_number(math.nan) is False
    assert codec.is_finite_number(math.inf) is False
    assert codec.is_finite_number("1") is False

    norm = codec.normalize_subscription_map(
        {
            "AAPL.BATS,E": [
                MetricType.LastPrice,
                MetricType.LastVolume,
                MetricType.LastPrice,
            ]
        }
    )
    assert norm == {"AAPL.BATS,E": (MetricType.LastPrice, MetricType.LastVolume)}

    with pytest.raises(ValueError):
        codec.normalize_subscription_map({})
    with pytest.raises(ValueError):
        codec.normalize_subscription_map({"123": []})
    with pytest.raises(ValueError):
        codec.normalize_subscription_map({"bad id": [MetricType.LastPrice]})
    with pytest.raises(TypeError):
        codec.normalize_subscription_map(
            {"123": ["LastPrice"]}  # type: ignore[list-item]
        )

    assert (
        codec.encode_control_data(
            "subscribe",
            {"360017018": [MetricType.LastDate, MetricType.LastPrice]},
        )
        == '{"controlData":"a_req(360017018.LastDate);a_req(360017018.LastPrice);"}'
    )
    assert (
        codec.encode_control_data(
            "unsubscribe",
            {"360017018": [MetricType.LastPrice]},
        )
        == '{"controlData":"a_rel(360017018.LastPrice);"}'
    )


def test_codec_decode_frames_and_control_response() -> None:
    raw = (
        '[{"m":"a_req","v":["AAPL.BATS,E.LastPrice",1]},'
        '{"m":"un","v":[1,123.5]},'
        '{"m":"us","v":[2,"Apple"]},'
        '{"m":"h"},'
        '{"m":"ue"},'
        '{"m":"a_rel","v":["AAPL.BATS,E.LastPrice",1]}]'
    )
    frames = codec.decode_frames(raw)
    assert frames == [
        RegistrationFrame(
            key=MetricKey("AAPL.BATS,E", MetricType.LastPrice),
            reference=1,
        ),
        NumericFrame(reference=1, value=123.5),
        TextFrame(reference=2, value="Apple"),
        UnregistrationFrame(
            key=MetricKey("AAPL.BATS,E", MetricType.LastPrice),
            reference=1,
        ),
    ]

    with pytest.raises(SessionExpiredError):
        codec.decode_frames('[{"m":"h"},{"m":"sr"}]')
    with pytest.raises(SessionExpiredError):
        codec.decode_frames('[{"m":"unknown"},{"m":"sr"}]')
    assert codec.has_session_reset([{"m": "sr"}]) is True
    assert codec.has_session_reset([{"m": "h"}]) is False
    assert codec.has_session_reset({"m": "sr"}) is False

    codec.check_control_response("")
    codec.check_control_response('[{"m":"h"}]')
    with pytest.raises(SessionExpiredError):
        codec.check_control_response('[{"m":"sr"}]')


@pytest.mark.parametrize(
    "bad_payload",
    [
        "not json",
        "{}",
        "[123]",
        '[{"x":1}]',
        '[{"m":1}]',
        '[{"m":"unknown","v":[1,2]}]',
        '[{"m":"un","v":[true,1.0]}]',
        '[{"m":"un","v":[1,true]}]',
        '[{"m":"un","v":[1,"oops"]}]',
        '[{"m":"un","v":[1,null]}]',
        '[{"m":"un","v":[1,NaN]}]',
        '[{"m":"un","v":[1,Infinity]}]',
        '[{"m":"un","v":[1]}]',
        '[{"m":"us","v":[1,123]}]',
        '[{"m":"a_req","v":["360017018.LastPrice",true]}]',
        '[{"m":"a_req","v":["no_dot",1]}]',
        '[{"m":"a_req","v":[".LastPrice",1]}]',
        '[{"m":"a_req","v":["123.NotAMetric",1]}]',
        '[{"m":"a_rel","v":[123,1]}]',
    ],
)
def test_codec_decode_frames_rejects_bad_payload(bad_payload: str) -> None:
    with pytest.raises(DeGiroValidationError):
        codec.decode_frames(bad_payload)


def test_codec_chart_time_and_jsonp() -> None:
    dt_z = codec.parse_iso_datetime("2026-01-31T10:30:00Z")
    assert dt_z == datetime(2026, 1, 31, 10, 30, tzinfo=timezone.utc)

    dt_off = codec.parse_iso_datetime("2026-01-31T10:30:00+02:00")
    assert dt_off.utcoffset() == timedelta(hours=2)

    start, res = codec.parse_times_spec("2026-01-31T00:00:00Z/P1M")
    assert start == datetime(2026, 1, 31, 0, 0, tzinfo=timezone.utc)
    assert isinstance(res, Duration)
    assert codec.resolve_step_timestamp(start, res, 1) == datetime(
        2026, 2, 28, 0, 0, tzinfo=timezone.utc
    )
    assert codec.resolve_step_timestamp(start, res, None) is None

    start_cal, res_cal = codec.parse_times_spec("2025-01-31T00:00:00Z/P1Y2M3DT4H")
    assert codec.resolve_step_timestamp(start_cal, res_cal, 1) == datetime(
        2026, 4, 3, 4, 0, tzinfo=timezone.utc
    )

    start_td, res_td = codec.parse_times_spec("2026-01-01T00:00:00/PT1H")
    assert res_td == timedelta(hours=1)
    assert codec.resolve_step_timestamp(start_td, res_td, 3) == datetime(
        2026, 1, 1, 3, 0
    )
    assert (
        codec.resolve_step_timestamp(start_td, res_td, 9.733)
        == start_td + timedelta(hours=1) * 9.733
    )
    assert codec.resolve_step_timestamp(start, res, 0.5) == datetime(
        2026, 2, 14, 0, 0, tzinfo=timezone.utc
    )

    with pytest.raises(ValueError):
        codec.parse_times_spec("2026-01-01")
    with pytest.raises(ValueError, match="boolean"):
        codec.resolve_step_timestamp(start_td, res_td, True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        codec.resolve_step_timestamp(start_td, res_td, math.nan)

    assert codec.strip_jsonp('cb({"a": 1});', "cb") == {"a": 1}
    assert codec.strip_jsonp('  cb( {"a": 2} )  ', "cb") == {"a": 2}
    with pytest.raises(ValueError):
        codec.strip_jsonp('cb({"a":1})', "  ")


@pytest.mark.parametrize(
    "bad_jsonp",
    [
        'other({"a":1})',
        'xx({"a":1})',
        'cb({"a":1}',
        "cb([1,2])",
        'cb({"a":NaN})',
    ],
)
def test_codec_strip_jsonp_rejects_bad_payload(bad_jsonp: str) -> None:
    with pytest.raises(DeGiroValidationError):
        codec.strip_jsonp(bad_jsonp, "cb")


def test_unit10_codec_hardening() -> None:
    from isodate import Duration

    # Invalid action rejected instead of emitting a_rel
    with pytest.raises(ValueError, match="action"):
        codec.encode_control_data(
            "sub", {"A": [MetricType.LastPrice]}  # type: ignore[arg-type]
        )

    # Python 3.10-safe ISO datetime forms
    assert codec.parse_iso_datetime("2026-01-01T12:00:00z").tzinfo is not None
    assert codec.parse_iso_datetime("2026-01-01T12:00:00+0200").utcoffset() is not None
    assert codec.parse_iso_datetime("2026-01-01T12:00:00.5Z").microsecond == 500000
    with pytest.raises(ValueError):
        codec.parse_iso_datetime("   ")

    # Fractional calendar durations rejected
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="Fractional"):
        codec.resolve_step_timestamp(start, Duration(months=1.5), 1)

    # Whitespace-padded callback matches consistently
    assert codec.strip_jsonp('cb({"ok": true});', " cb ") == {"ok": True}


def test_ohlc_fields_and_step_timestamp_edge_cases() -> None:
    from isodate import Duration

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for bad in (True, math.nan, math.inf):
        with pytest.raises(ValueError):
            OhlcBar(now, 1.0, bad, 1.0, 1.0)
        with pytest.raises(ValueError):
            OhlcBar(now, 1.0, 1.0, bad, 1.0)
        with pytest.raises(ValueError):
            OhlcBar(now, 1.0, 1.0, 1.0, bad)

    with pytest.raises(ValueError, match="Fractional"):
        codec.resolve_step_timestamp(now, Duration(years=1.5), 1)
    leap = datetime(2024, 2, 29, tzinfo=timezone.utc)
    assert codec.resolve_step_timestamp(leap, Duration(years=1), 1) == datetime(
        2025, 2, 28, tzinfo=timezone.utc
    )
    assert codec.resolve_step_timestamp(now, timedelta(hours=1), -1) == datetime(
        2025, 12, 31, 23, 0, tzinfo=timezone.utc
    )
    with pytest.raises(ValueError):
        codec.parse_times_spec("2026-01-01T00:00:00Z/INVALID")
