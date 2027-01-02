"""Quotecast refuses replies, requests, and states it cannot interpret safely."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import json
from typing import Any
from unittest.mock import Mock

from isodate import Duration
import pytest
import requests

from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.quotecast import (
    Chart,
    ChartRequest,
    ChartService,
    HttpQuotecastTransport,
    InstrumentSnapshot,
    Interval,
    MetricKey,
    MetricType,
    NumericMetric,
    OhlcBar,
    OhlcSeries,
    PricePoint,
    PriceSeries,
    QuoteBatch,
    QuoteSnapshot,
    QuoteStream,
    RawTimeSeries,
    SeriesSpec,
    TextMetric,
    VolumePoint,
    VolumeSeries,
)
from degiro_connector.quotecast.codec import (
    check_control_response,
    decode_frames,
    normalize_subscription_map,
    parse_times_spec,
    strip_jsonp,
)

pytestmark = pytest.mark.quotecast

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
LAST = [MetricType.LastPrice]
NESTED = "[" * 200_000 + "]" * 200_000
SESSION = '{"sessionId":"SID-SECRET"}'
CALLBACK = "vwd.hchart.seriesRequestManager.sync_response"


def _batch(*metrics: Any, **kwargs: Any) -> QuoteBatch:
    fields: dict[str, Any] = {"unregistered": (), **kwargs}
    return QuoteBatch(
        metrics=metrics,
        response_datetime=NOW,
        request_duration=timedelta(0),
        **fields,
    )


# --- transport -------------------------------------------------------------


@pytest.mark.parametrize("status", [101, 302, 304])
def test_only_2xx_is_a_success_and_redirects_are_not_followed(status: int) -> None:
    response = requests.Response()
    response.status_code = status
    response._content = b""
    http_session = Mock(spec=requests.Session, headers={})
    http_session.request.return_value = response
    with pytest.raises(DeGiroHTTPError) as exc_info:
        HttpQuotecastTransport(http_session=http_session).request("POST", "https://x")
    assert exc_info.value.status_code == status
    assert http_session.request.call_args.kwargs["allow_redirects"] is False


# --- stream session --------------------------------------------------------


@pytest.mark.parametrize(
    "sid", [".", "..", "a b", "a\nb", "a\x00b", "a\x7fb", "\ud800"]
)
def test_unusable_session_id_is_refused_when_received(
    sid: str, make_transport: Callable[..., Any]
) -> None:
    body = json.dumps({"sessionId": sid, "other": "SID"})
    stream = QuoteStream(make_transport(body=body), user_token=1)
    with pytest.raises(DeGiroValidationError) as exc_info:
        stream.connect()
    assert stream.session_id is None
    assert json.dumps(sid) not in exc_info.value.raw_data


@pytest.mark.parametrize(
    "error",
    [
        DeGiroTransportError("reset", requests.ConnectionError("reset")),
        DeGiroHTTPError(503, "https://x"),
    ],
)
def test_control_outage_starts_a_new_session(
    error: Exception,
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    transport = make_transport(
        [make_response(SESSION), make_response(""), error]
        + [make_response(SESSION), make_response(""), make_response("[]")]
    )
    stream = QuoteStream(transport, user_token=1)
    stream.subscribe({"A": LAST, "B": LAST})
    with pytest.raises(type(error)):
        stream.unsubscribe({"B": LAST})
    assert stream.session_id is None
    stream.poll()  # must not bring back what the caller unsubscribed
    controls = [
        c["data"] for c in transport.calls if "controlData" in (c["data"] or "")
    ]
    assert controls[-1] == '{"controlData":"a_req(A.LastPrice);"}'


def test_control_4xx_keeps_the_session(
    make_transport: Callable[..., Any], make_response: Callable[..., Any]
) -> None:
    transport = make_transport(
        [make_response(SESSION), DeGiroHTTPError(403, "https://x")]
    )
    stream = QuoteStream(transport, user_token=1)
    with pytest.raises(DeGiroHTTPError):
        stream.subscribe({"A": LAST})
    assert stream.session_id == "SID-SECRET"


@pytest.mark.parametrize(
    "body", ["<html>SID-SECRET</html>", '{"error": 1}', "1", NESTED]
)
def test_unreadable_control_reply_is_an_error(
    body: str,
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    with pytest.raises(DeGiroValidationError):
        check_control_response(body)
    transport = make_transport([make_response(SESSION), make_response(body)])
    stream = QuoteStream(transport, user_token=1)
    with pytest.raises(DeGiroValidationError) as exc_info:
        stream.subscribe({"A": LAST})
    assert "SID-SECRET" not in exc_info.value.raw_data
    assert "SID-SECRET" not in repr(vars(exc_info.value.cause))
    assert exc_info.value.__context__ is None
    assert stream.subscriptions == {}


@pytest.mark.parametrize("body", ["", "  ", "[]", '[{"m":"h"}]'])
def test_empty_or_list_control_reply_is_accepted(body: str) -> None:
    check_control_response(body)


def test_identifiable_rejections_are_forgotten_even_if_another_is_not(
    make_transport: Callable[..., Any], make_response: Callable[..., Any]
) -> None:
    frames = '[{"m":"d","v":["BAD.LastPrice"]},{"m":"d","v":["?"]}]'
    transport = make_transport(
        [make_response(SESSION), make_response(""), make_response(frames)]
    )
    stream = QuoteStream(transport, user_token=1)
    stream.subscribe({"GOOD": LAST, "BAD": LAST})
    with pytest.raises(DeGiroValidationError):
        stream.poll()
    assert stream.subscriptions == {"GOOD": tuple(LAST)}


def test_closed_stream_forgets_its_session_and_cannot_be_reused(
    make_transport: Callable[..., Any], make_response: Callable[..., Any]
) -> None:
    registration = '[{"m":"a_req","v":["A.LastPrice",1]}]'
    transport = make_transport(
        [make_response(SESSION), make_response(""), make_response(registration)]
    )
    stream = QuoteStream(transport, user_token=1)
    stream.subscribe({"A": LAST})
    stream.poll()
    stream.close()
    stream.close()
    assert (stream.session_id, stream.reference_map) == (None, {})
    uses: list[Callable[[], object]] = [
        stream.connect,
        stream.reconnect,
        stream.poll,
        lambda: stream.subscribe({"A": LAST}),
        lambda: stream.unsubscribe({"A": LAST}),
        lambda: next(stream.iter_batches(auto_reconnect=True)),
    ]
    for use in uses:
        with pytest.raises(RuntimeError, match="closed"):
            use()
    assert len(transport.calls) == 3


# --- iter_batches deadline -------------------------------------------------


def _deadline_stream(
    monkeypatch: pytest.MonkeyPatch,
    make_transport: Callable[..., Any],
    outcomes: list[Any],
    *,
    clock_step: float,
) -> QuoteStream:
    now = {"t": 100.0}
    monkeypatch.setattr("time.monotonic", lambda: now["t"])
    monkeypatch.setattr("time.sleep", Mock())
    stream = QuoteStream(make_transport(body=""), user_token=1, _deadline=100.5)
    monkeypatch.setattr(stream, "connect", Mock())

    def _poll() -> QuoteBatch:
        now["t"] += clock_step
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(stream, "poll", _poll)
    return stream


@pytest.mark.parametrize("auto_reconnect", [False, True])
def test_failure_at_the_deadline_is_not_a_clean_end(
    auto_reconnect: bool,
    monkeypatch: pytest.MonkeyPatch,
    make_transport: Callable[..., Any],
) -> None:
    error = DeGiroTransportError("bad cert", requests.exceptions.SSLError("bad cert"))
    stream = _deadline_stream(monkeypatch, make_transport, [error], clock_step=1)
    with pytest.raises(DeGiroTransportError, match="bad cert"):
        list(stream.iter_batches(auto_reconnect=auto_reconnect))


@pytest.mark.parametrize(
    "error",
    [
        DeGiroTransportError("refused", requests.ConnectionError("refused")),
        DeGiroHTTPError(503, "https://x"),
    ],
)
def test_outage_that_outlasts_the_deadline_raises_only_if_nothing_was_received(
    error: Exception,
    monkeypatch: pytest.MonkeyPatch,
    make_transport: Callable[..., Any],
) -> None:
    failures = [error, error]
    stream = _deadline_stream(monkeypatch, make_transport, failures, clock_step=0)
    with pytest.raises(type(error)):
        list(stream.iter_batches(auto_reconnect=True))

    batch = _batch()
    outcomes = [batch, error, error]
    stream = _deadline_stream(monkeypatch, make_transport, outcomes, clock_step=0)
    assert list(stream.iter_batches(auto_reconnect=True)) == [batch]


def test_poll_timeout_at_the_deadline_is_a_clean_end(
    monkeypatch: pytest.MonkeyPatch,
    make_transport: Callable[..., Any],
) -> None:
    error = DeGiroTransportError("slow", requests.ReadTimeout("slow"))
    stream = _deadline_stream(monkeypatch, make_transport, [error], clock_step=1)
    assert list(stream.iter_batches()) == []


# --- models ----------------------------------------------------------------


def test_frozen_models_do_not_keep_the_callers_lists() -> None:
    series: dict[str, Any] = {
        "id": "x",
        "expires": NOW,
        "start": NOW,
        "resolution": HOUR,
    }
    price = PriceSeries(**series, points=[PricePoint(NOW, 1)])  # type: ignore[arg-type]
    volume = VolumeSeries(**series, points=[])  # type: ignore[arg-type]
    ohlc = OhlcSeries(**series, bars=[])  # type: ignore[arg-type]
    raw = RawTimeSeries(**series, rows=[])  # type: ignore[arg-type]
    chart = Chart("s", "e", "PT1H", series=[price])  # type: ignore[arg-type]
    key = MetricKey("A", MetricType.LastPrice)
    batch = QuoteBatch([], [key], NOW, HOUR, [])  # type: ignore[arg-type]
    frozen: list[object] = [price.points, volume.points, ohlc.bars, raw.rows]
    frozen += [chart.series, batch.metrics, batch.unregistered, batch.rejected]
    assert all(isinstance(value, tuple) for value in frozen)


@pytest.mark.parametrize("bad", ["2026-01-01", 5])
def test_chart_models_reject_timestamps_that_are_not_datetimes(bad: Any) -> None:
    builders: list[Callable[[], object]] = [
        lambda: PricePoint(bad, 1),
        lambda: VolumePoint(bad, 1),
        lambda: OhlcBar(bad, 1, 1, 1, 1),
        lambda: PriceSeries("x", bad, NOW, HOUR, ()),
        lambda: VolumeSeries("x", NOW, bad, HOUR, ()),
        lambda: OhlcSeries("x", NOW, bad, HOUR, ()),
        lambda: RawTimeSeries("x", bad, NOW, HOUR, ()),
    ]
    for build in builders:
        with pytest.raises(TypeError, match="datetime"):
            build()


@pytest.mark.parametrize("resolution", ["PT0S", "-PT1H", "P0M", "-P1M", "-P1Y", "P0D"])
def test_times_spec_rejects_non_positive_resolution(resolution: str) -> None:
    with pytest.raises(ValueError, match="positive"):
        parse_times_spec(f"2026-01-01T00:00:00/{resolution}")


def test_times_spec_keeps_the_timezone_as_sent() -> None:
    start, resolution = parse_times_spec("2026-01-01T00:00:00/P1M")
    assert start.tzinfo is None  # expressed in the requested ``tz``
    assert resolution == Duration(months=1)


@pytest.mark.parametrize("bad", ["A\x00B", "A\x1b[31m", "A\x7f"])
def test_vwd_id_rejects_control_characters(bad: str) -> None:
    with pytest.raises(ValueError, match="vwd_id"):
        MetricKey(bad, MetricType.LastPrice)


def test_subscription_metrics_may_be_an_iterator() -> None:
    metrics: Any = iter(
        [MetricType.LastPrice, MetricType.LastPrice, MetricType.LastTime]
    )
    assert normalize_subscription_map({"A": metrics}) == {
        "A": (MetricType.LastPrice, MetricType.LastTime)
    }
    empty: Any = iter([])
    with pytest.raises(ValueError, match="empty"):
        normalize_subscription_map({"A": empty})


def test_symbol_unregistered_twice_in_a_batch_is_reported_once(
    make_transport: Callable[..., Any], make_response: Callable[..., Any]
) -> None:
    frames = ",".join(
        f'{{"m":"{tag}","v":["A.LastPrice",{ref}]}}'
        for ref in (1, 2)
        for tag in ("a_req", "a_rel")
    )
    transport = make_transport([make_response(SESSION), make_response(f"[{frames}]")])
    batch = QuoteStream(transport, user_token=1).poll()
    assert batch.unregistered == (MetricKey("A", MetricType.LastPrice),)


def test_instrument_snapshot_rejects_foreign_metric_objects() -> None:
    lookalike: Any = Mock(vwd_id="A", metric_type=MetricType.LastPrice, value=1)
    with pytest.raises(TypeError, match="NumericMetric"):
        InstrumentSnapshot("A", {MetricType.LastPrice: lookalike}, NOW, HOUR)


# --- chart requests and replies ---------------------------------------------


def _request(**kwargs: Any) -> ChartRequest:
    fields = {"period": Interval.P1D, "resolution": Interval.PT1H, **kwargs}
    return ChartRequest([SeriesSpec.price("1")], **fields)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"tz": "Mars/Olympus"},
        {"tz": "../etc/passwd"},
        {"tz": "Europe"},
        {"tz": "Europe/Paris\n"},
        {"culture": "fr FR"},
        {"culture": "fr\x00"},
        *(
            {"extra_params": {name: "x"}}
            for name in ("series", "period", "resolution", "format", "culture", "tz")
        ),
        {"period": Interval.PT1H, "resolution": Interval.P1D},
        {"period": Interval.P1D, "resolution": Interval.P1W},
    ],
    ids=repr,
)
def test_chart_request_rejects_what_degiro_cannot_answer(
    kwargs: dict[str, Any],
) -> None:
    with pytest.raises(ValueError):
        _request(**kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"tz": "Europe/Paris", "culture": "fr-FR"},
        {"resolution": Interval.P1D},
        {"period": Interval.PT60M, "resolution": Interval.PT1H},
        {"period": Interval.YTD, "resolution": Interval.P1W},
        {"period": Interval.P1M, "resolution": Interval.P1W},
        {"extra_params": {"callback": "cb", "userToken": "1", "requestid": "2"}},
    ],
    ids=repr,
)
def test_chart_request_accepts_valid_combinations(kwargs: dict[str, Any]) -> None:
    _request(**kwargs)


def test_utc_chart_request_needs_no_timezone_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("zoneinfo.TZPATH", ())
    assert _request(tz="UTC").tz == "UTC"


@pytest.mark.parametrize(
    "payload",
    [
        {"start": "s", "end": "e", "resolution": "PT1H"},
        {"start": "s", "end": "e", "resolution": "PT1H", "series": None},
        {"start": "", "end": "e", "resolution": "PT1H", "series": []},
        {"start": "s", "end": " ", "resolution": "PT1H", "series": []},
        {"start": "s", "end": "e", "resolution": "", "series": []},
    ],
)
def test_incomplete_chart_reply_is_an_error(
    payload: dict[str, Any], make_transport: Callable[..., Any]
) -> None:
    transport = make_transport(body=f"{CALLBACK}({json.dumps(payload)})")
    with pytest.raises(DeGiroValidationError):
        ChartService(transport, user_token=1).get(_request())


@pytest.mark.parametrize(
    "parse",
    [
        lambda: decode_frames(NESTED),
        lambda: strip_jsonp(f"cb({NESTED})", "cb"),
        lambda: decode_frames(f'[{{"m":"un","v":{NESTED}}}]'),
    ],
)
def test_deeply_nested_json_is_a_validation_error(parse: Callable[[], object]) -> None:
    with pytest.raises(DeGiroValidationError):
        parse()


def test_deeply_nested_connect_and_chart_replies_are_validation_errors(
    make_transport: Callable[..., Any],
) -> None:
    with pytest.raises(DeGiroValidationError):
        QuoteStream(make_transport(body=NESTED), user_token=1).connect()
    data = "[" * 900 + "]" * 900
    body = (
        f'{CALLBACK}({{"start":"s","end":"e","resolution":"PT1H","series":[{{'
        f'"id":"x","type":"object","expires":"2026-01-01T00:00:00Z",'
        f'"data":{{"deep":{data}}}}}]}})'
    )
    with pytest.raises(DeGiroValidationError):
        ChartService(make_transport(body=body), user_token=1).get(_request())


# --- snapshot rows ---------------------------------------------------------


def test_rows_keep_raw_date_and_time_when_one_instrument_lacks_half() -> None:
    def _text(vwd_id: str, metric_type: MetricType, value: str) -> TextMetric:
        return TextMetric(vwd_id, metric_type, value)

    paired = (
        _text("A", MetricType.LastDate, "2026-06-01"),
        _text("A", MetricType.LastTime, "12:30:00"),
    )
    lone_time = _text("B", MetricType.LastTime, "09:00:00")
    price = NumericMetric("C", MetricType.LastPrice, 1)

    rows = QuoteSnapshot().apply(_batch(*paired, price)).to_rows(source_tz="UTC")
    assert all("LastDate" not in row and "LastTime" not in row for row in rows)
    assert rows[0]["LastDatetimeUTC"] == datetime(
        2026, 6, 1, 12, 30, tzinfo=timezone.utc
    )

    rows = QuoteSnapshot().apply(_batch(*paired, lone_time)).to_rows(source_tz="UTC")
    assert rows[1]["LastTime"] == "09:00:00"
    assert rows[0]["LastDate"] == "2026-06-01"
    assert rows[0]["LastDatetimeUTC"] is not None


def test_session_reset_message_still_wins_over_validation() -> None:
    with pytest.raises(SessionExpiredError):
        check_control_response('[{"m":"sr"}]')
