from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import math
from typing import Any

import pytest

from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.quotecast import urls
from degiro_connector.quotecast.models.metric import (
    MetricKey,
    MetricType,
    NumericMetric,
    TextMetric,
)
from degiro_connector.quotecast.models.stream import QuoteBatch
from degiro_connector.quotecast.snapshot import InstrumentSnapshot, QuoteSnapshot
from degiro_connector.quotecast.stream import QuoteStream

pytestmark = pytest.mark.quotecast


def test_stream_connect_subscribe_poll_unsubscribe_and_close(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    transport = make_transport(
        [
            make_response('{"sessionId":"sid-1"}'),
            make_response(""),
            make_response(
                '[{"m":"a_req","v":["AAPL.BATS,E.LastPrice",1]},'
                '{"m":"a_req","v":["AAPL.BATS,E.FullName",2]},'
                '{"m":"un","v":[1,185.5]},'
                '{"m":"us","v":[2,"Apple Inc."]}]'
            ),
            make_response('[{"m":"h"}]'),
            make_response(""),
            make_response('[{"m":"a_rel","v":["AAPL.BATS,E.LastPrice",1]}]'),
            make_response(""),
        ]
    )
    with QuoteStream(transport, user_token=777) as stream:
        assert stream.session_id is None
        assert stream.subscriptions == {}
        assert stream.reference_map == {}

        # Unsubscribe before connect is idempotent and does not open a session.
        stream.unsubscribe({"AAPL.BATS,E": [MetricType.LastPrice]})
        assert transport.calls == []

        # Subscribe lazily connects.
        stream.subscribe(
            {
                "AAPL.BATS,E": [
                    MetricType.LastPrice,
                    MetricType.FullName,
                    MetricType.LastPrice,
                ]
            }
        )
        assert stream.session_id == "sid-1"
        assert stream.subscriptions == {
            "AAPL.BATS,E": (MetricType.LastPrice, MetricType.FullName)
        }
        subs = stream.subscriptions
        subs["OTHER"] = (MetricType.BidPrice,)
        assert "OTHER" not in stream.subscriptions

        connect_call = transport.calls[0]
        assert connect_call["method"] == "POST"
        assert connect_call["url"] == f"{urls.QUOTECAST}/request_session"
        assert connect_call["params"] == {
            "version": urls.QUOTECAST_VERSION,
            "userToken": 777,
        }
        assert connect_call["secret"] == "777"

        batch = stream.poll()
        assert batch.is_heartbeat is False
        assert batch.metrics == (
            NumericMetric("AAPL.BATS,E", MetricType.LastPrice, 185.5),
            TextMetric("AAPL.BATS,E", MetricType.FullName, "Apple Inc."),
        )
        assert batch.unregistered == ()
        assert stream.reference_map == {
            1: MetricKey("AAPL.BATS,E", MetricType.LastPrice),
            2: MetricKey("AAPL.BATS,E", MetricType.FullName),
        }
        poll_call = transport.calls[2]
        assert poll_call["display_url"] == f"{urls.QUOTECAST}/[REDACTED]"
        assert poll_call["secret"] == "sid-1"

        assert stream.poll().is_heartbeat is True

        stream.unsubscribe({"AAPL.BATS,E": [MetricType.LastPrice]})
        assert stream.subscriptions == {"AAPL.BATS,E": (MetricType.FullName,)}
        rel_batch = stream.poll()
        assert rel_batch.unregistered == (
            MetricKey("AAPL.BATS,E", MetricType.LastPrice),
        )
        assert 1 not in stream.reference_map

        stream.unsubscribe(
            {
                "AAPL.BATS,E": [MetricType.FullName],
                "UNKNOWN": [MetricType.BidPrice],
            }
        )
        assert stream.subscriptions == {}

    assert transport.closed is True


def test_stream_subscribe_merges_and_poll_auto_connects(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    transport = make_transport(
        [
            make_response('{"sessionId":"sid-a"}'),
            make_response('[{"m":"h"}]'),
            make_response(""),
            make_response(""),
        ]
    )
    stream = QuoteStream(transport, user_token=1)
    assert stream.poll().is_heartbeat is True
    assert stream.session_id == "sid-a"

    stream.subscribe({"123": [MetricType.LastPrice]})
    stream.subscribe({"123": [MetricType.LastPrice, MetricType.LastVolume]})
    assert stream.subscriptions == {
        "123": (MetricType.LastPrice, MetricType.LastVolume)
    }


def test_stream_expiry_resets_reference_map_and_reconnect_replays(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    transport = make_transport(
        [
            make_response('{"sessionId":"sid-1"}'),
            make_response(""),
            make_response('[{"m":"a_req","v":["123.LastPrice",1]}]'),
            make_response('[{"m":"sr"}]'),
            make_response('{"sessionId":"sid-2"}'),
            make_response(""),
            make_response(
                '[{"m":"a_req","v":["123.LastPrice",9]},{"m":"un","v":[9,42]}]'
            ),
        ]
    )
    stream = QuoteStream(transport, user_token=1)
    stream.subscribe({"123": [MetricType.LastPrice]})
    stream.poll()
    assert stream.reference_map == {1: MetricKey("123", MetricType.LastPrice)}

    with pytest.raises(SessionExpiredError):
        stream.poll()
    assert stream.session_id is None
    assert stream.reference_map == {}

    new_sid = stream.reconnect()
    assert new_sid == "sid-2"
    assert transport.calls[5]["data"] == '{"controlData":"a_req(123.LastPrice);"}'

    batch = stream.poll()
    assert batch.metrics == (NumericMetric("123", MetricType.LastPrice, 42.0),)
    assert stream.reference_map == {9: MetricKey("123", MetricType.LastPrice)}


def test_stream_connect_validation_and_401_cleanup(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    with pytest.raises(ValueError):
        QuoteStream(make_transport([]), user_token=False)  # type: ignore[arg-type]

    for bad in [
        "not json",
        '{"no":"sid"}',
        '{"sessionId":""}',
        '{"sessionId":"   "}',
        "[]",
    ]:
        s = QuoteStream(make_transport([make_response(bad)]), user_token=1)
        with pytest.raises(DeGiroValidationError):
            s.connect()

    s_conn_401 = QuoteStream(
        make_transport(
            [
                make_response('{"sessionId":"sid-1"}'),
                make_response('[{"m":"a_req","v":["123.LastPrice",1]}]'),
                SessionExpiredError("expired", status_code=401),
            ]
        ),
        user_token=1,
    )
    s_conn_401.connect()
    s_conn_401.poll()
    assert s_conn_401.reference_map
    with pytest.raises(SessionExpiredError):
        s_conn_401.connect()
    assert s_conn_401.session_id is None
    assert s_conn_401.reference_map == {}


def test_stream_control_and_poll_expiry_clear_state(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    s_ctrl = QuoteStream(
        make_transport(
            [
                make_response('{"sessionId":"sid-1"}'),
                make_response('[{"m":"a_req","v":["123.LastPrice",1]}]'),
                make_response('[{"m":"sr"}]'),
            ]
        ),
        user_token=1,
    )
    s_ctrl.connect()
    s_ctrl.poll()
    assert s_ctrl.reference_map
    with pytest.raises(SessionExpiredError):
        s_ctrl.subscribe({"123": [MetricType.LastPrice]})
    assert s_ctrl.session_id is None
    assert s_ctrl.reference_map == {}

    s_401 = QuoteStream(
        make_transport(
            [
                make_response('{"sessionId":"sid-1"}'),
                make_response('[{"m":"a_req","v":["123.LastPrice",1]}]'),
                SessionExpiredError("expired", status_code=401),
            ]
        ),
        user_token=1,
    )
    s_401.connect()
    s_401.poll()
    with pytest.raises(SessionExpiredError):
        s_401.poll()
    assert s_401.session_id is None
    assert s_401.reference_map == {}


@pytest.mark.parametrize(
    "bad_frame",
    [
        '[{"m":"a_req","v":["123.LastPrice",1]},{"m":"un","v":[99,1.0]}]',
        '[{"m":"a_req","v":["123.LastPrice",1]},{"m":"us","v":[99,"x"]}]',
        '[{"m":"a_rel","v":["123.LastPrice",99]}]',
        '[{"m":"a_req","v":["123.LastPrice",1]},{"m":"a_rel","v":["999.BidPrice",1]}]',
    ],
)
def test_stream_poll_bad_frames_roll_back_atomically(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    bad_frame: str,
) -> None:
    stream = QuoteStream(
        make_transport(
            [make_response('{"sessionId":"sid-1"}'), make_response(bad_frame)]
        ),
        user_token=1,
    )
    stream.connect()
    with pytest.raises(DeGiroValidationError):
        stream.poll()
    assert stream.reference_map == {}


def test_stream_reconnect_empty_and_direct_connect_clears_refs(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    t_empty = make_transport([make_response('{"sessionId":"sid-empty"}')])
    s_empty = QuoteStream(t_empty, user_token=1)
    assert s_empty.reconnect() == "sid-empty"
    assert len(t_empty.calls) == 1

    s_reconn = QuoteStream(
        make_transport(
            [
                make_response('{"sessionId":"sid-1"}'),
                make_response('[{"m":"a_req","v":["123.LastPrice",1]}]'),
                make_response('{"sessionId":"sid-2"}'),
            ]
        ),
        user_token=1,
    )
    s_reconn.connect()
    s_reconn.poll()
    assert s_reconn.reference_map
    assert s_reconn.connect() == "sid-2"
    assert s_reconn.reference_map == {}


def test_stream_iter_batches_reconnect_policy(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    transport = make_transport(
        [
            make_response('{"sessionId":"sid-1"}'),
            make_response(
                '[{"m":"a_req","v":["123.LastPrice",1]},{"m":"un","v":[1,10]}]'
            ),
            make_response('[{"m":"sr"}]'),
            make_response('{"sessionId":"sid-2"}'),
            make_response(
                '[{"m":"a_req","v":["123.LastPrice",2]},{"m":"un","v":[2,20]}]'
            ),
            make_response('[{"m":"sr"}]'),
            make_response('{"sessionId":"sid-3"}'),
            make_response('[{"m":"sr"}]'),
        ]
    )
    stream = QuoteStream(transport, user_token=1)
    it = stream.iter_batches(auto_reconnect=True, max_reconnects=1)
    b1 = next(it)
    assert b1.metrics == (NumericMetric("123", MetricType.LastPrice, 10.0),)
    b2 = next(it)
    assert b2.metrics == (NumericMetric("123", MetricType.LastPrice, 20.0),)
    with pytest.raises(SessionExpiredError):
        next(it)

    t_no = make_transport(
        [make_response('{"sessionId":"sid-1"}'), make_response('[{"m":"sr"}]')]
    )
    s_no = QuoteStream(t_no, user_token=1)
    with pytest.raises(SessionExpiredError):
        next(s_no.iter_batches(auto_reconnect=False))

    for bad_max in [-1, True, "1"]:
        with pytest.raises(ValueError):
            next(s_no.iter_batches(max_reconnects=bad_max))  # type: ignore[arg-type]

    t_zero = make_transport(
        [make_response('{"sessionId":"sid-1"}'), make_response('[{"m":"sr"}]')]
    )
    s_zero = QuoteStream(t_zero, user_token=1)
    with pytest.raises(SessionExpiredError):
        next(s_zero.iter_batches(auto_reconnect=True, max_reconnects=0))

    t_init_sr = make_transport(
        [
            make_response('{"sessionId":"sid-1"}'),
            make_response('[{"m":"sr"}]'),
            make_response('{"sessionId":"sid-2"}'),
            make_response('[{"m":"h"}]'),
        ]
    )
    s_init_sr = QuoteStream(t_init_sr, user_token=1)
    first_batch = next(s_init_sr.iter_batches(auto_reconnect=True, max_reconnects=1))
    assert first_batch.is_heartbeat


def test_quote_snapshot_apply_immutability_and_eviction() -> None:
    t1 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 1, 1, 12, 1, tzinfo=timezone.utc)
    t3 = datetime(2026, 1, 1, 12, 2, tzinfo=timezone.utc)

    snap0 = QuoteSnapshot()
    assert snap0.is_empty is True
    assert len(snap0) == 0
    assert snap0.vwd_ids == ()
    assert snap0.get("AAPL", MetricType.LastPrice) is None
    assert snap0.instrument("AAPL") is None

    batch1 = QuoteBatch(
        metrics=(
            NumericMetric("AAPL", MetricType.LastPrice, 100.0),
            NumericMetric("AAPL", MetricType.LastVolume, 10.0),
            TextMetric("MSFT", MetricType.FullName, "Microsoft"),
        ),
        unregistered=(),
        response_datetime=t1,
        request_duration=timedelta(milliseconds=12),
    )
    snap1 = snap0.apply(batch1)
    assert snap0.is_empty is True
    assert snap1.is_empty is False
    assert len(snap1) == 2
    assert snap1.vwd_ids == ("AAPL", "MSFT")
    assert snap1.get("AAPL", MetricType.LastPrice) == NumericMetric(
        "AAPL", MetricType.LastPrice, 100.0
    )
    inst = snap1.instrument("AAPL")
    assert inst is not None
    assert inst.response_datetime == t1
    with pytest.raises(TypeError):
        inst.metrics[MetricType.BidPrice] = NumericMetric(  # type: ignore[index]
            "AAPL", MetricType.BidPrice, 99.0
        )
    assert snap1.instruments["AAPL"] == inst
    with pytest.raises(TypeError):
        snap1.instruments["X"] = inst  # type: ignore[index]

    batch2 = QuoteBatch(
        metrics=(NumericMetric("AAPL", MetricType.LastPrice, 101.0),),
        unregistered=(
            MetricKey("MSFT", MetricType.FullName),
            MetricKey("UNKNOWN", MetricType.LastPrice),
        ),
        response_datetime=t2,
        request_duration=timedelta(milliseconds=8),
    )
    snap2 = snap1.apply(batch2, evict_on_unsubscribe=True)
    assert snap1.instrument("MSFT") is not None
    assert snap2.instrument("MSFT") is None
    assert snap2.get("AAPL", MetricType.LastPrice) == NumericMetric(
        "AAPL", MetricType.LastPrice, 101.0
    )
    assert snap2.get("AAPL", MetricType.LastVolume) == NumericMetric(
        "AAPL", MetricType.LastVolume, 10.0
    )
    aapl2 = snap2.instrument("AAPL")
    assert aapl2 is not None and aapl2.response_datetime == t2

    batch3 = QuoteBatch(
        metrics=(),
        unregistered=(MetricKey("AAPL", MetricType.LastVolume),),
        response_datetime=t3,
        request_duration=timedelta(milliseconds=5),
    )
    snap3_retained = snap2.apply(batch3, evict_on_unsubscribe=False)
    assert snap3_retained.get("AAPL", MetricType.LastVolume) is not None
    snap3_evicted = snap2.apply(batch3, evict_on_unsubscribe=True)
    assert snap3_evicted.get("AAPL", MetricType.LastVolume) is None
    assert snap3_evicted.get("AAPL", MetricType.LastPrice) is not None


def test_quote_snapshot_equality_and_repr() -> None:
    t1 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    batch1 = QuoteBatch(
        metrics=(NumericMetric("AAPL", MetricType.LastPrice, 100.0),),
        unregistered=(),
        response_datetime=t1,
        request_duration=timedelta(milliseconds=12),
    )
    batch2 = QuoteBatch(
        metrics=(NumericMetric("AAPL", MetricType.LastPrice, 101.0),),
        unregistered=(),
        response_datetime=t1,
        request_duration=timedelta(milliseconds=12),
    )
    snap1 = QuoteSnapshot().apply(batch1)
    snap2 = QuoteSnapshot().apply(batch2)
    assert QuoteSnapshot() == QuoteSnapshot()
    assert snap1 == QuoteSnapshot().apply(batch1)
    assert snap1 != snap2
    assert (snap1 == object()) is False
    assert "QuoteSnapshot(" in repr(snap1)


def test_instrument_snapshot_validation() -> None:
    t1 = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        InstrumentSnapshot(
            vwd_id="bad id",
            metrics={},
            response_datetime=t1,
            request_duration=timedelta(0),
        )
    with pytest.raises(ValueError):
        InstrumentSnapshot(
            vwd_id="AAPL",
            metrics={},
            response_datetime=datetime(2026, 1, 1, 12, 0),
            request_duration=timedelta(0),
        )
    with pytest.raises(ValueError):
        InstrumentSnapshot(
            vwd_id="AAPL",
            metrics={},
            response_datetime=t1,
            request_duration=timedelta(seconds=-1),
        )
    with pytest.raises(TypeError):
        InstrumentSnapshot(
            vwd_id="AAPL",
            metrics={
                "LastPrice": NumericMetric(  # type: ignore[dict-item]
                    "AAPL", MetricType.LastPrice, 1.0
                )
            },
            response_datetime=t1,
            request_duration=timedelta(0),
        )
    with pytest.raises(ValueError):
        InstrumentSnapshot(
            vwd_id="AAPL",
            metrics={
                MetricType.BidPrice: NumericMetric("OTHER", MetricType.LastPrice, 1.0)
            },
            response_datetime=t1,
            request_duration=timedelta(0),
        )
    with pytest.raises(ValueError):
        InstrumentSnapshot(
            vwd_id="AAPL",
            metrics={
                MetricType.LastPrice: NumericMetric("OTHER", MetricType.LastPrice, 1.0)
            },
            response_datetime=t1,
            request_duration=timedelta(0),
        )


def test_quote_snapshot_last_datetime_utc_and_to_rows() -> None:
    t_resp = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)

    assert QuoteSnapshot().to_rows() == []
    with pytest.raises(ValueError):
        QuoteSnapshot().to_rows(source_tz="   ")

    snap = QuoteSnapshot().apply(
        QuoteBatch(
            metrics=(
                TextMetric("AAPL", MetricType.LastDate, "2026-06-01"),
                TextMetric("AAPL", MetricType.LastTime, "12:30:00"),
                NumericMetric("AAPL", MetricType.LastPrice, 150.25),
                TextMetric("MSFT", MetricType.LastDate, "2026-06-01"),
                TextMetric("MSFT", MetricType.LastTime, ""),
                TextMetric("BLANK", MetricType.LastDate, "  "),
                TextMetric("BLANK", MetricType.LastTime, "10:00:00"),
                TextMetric("DST_GAP", MetricType.LastDate, "2026-03-29"),
                TextMetric("DST_GAP", MetricType.LastTime, "02:30:00"),
                NumericMetric("NO_DATE", MetricType.LastPrice, 42.0),
            ),
            unregistered=(),
            response_datetime=t_resp,
            request_duration=timedelta(milliseconds=250),
        )
    )

    aapl = snap.instrument("AAPL")
    assert aapl is not None
    assert aapl.last_datetime_utc(source_tz="Europe/Paris") == datetime(
        2026, 6, 1, 10, 30, tzinfo=timezone.utc
    )
    with pytest.raises(ValueError):
        aapl.last_datetime_utc(source_tz="")

    rows = snap.to_rows(source_tz="Europe/Paris")
    by_id = {row["vwd_id"]: row for row in rows}
    assert by_id["AAPL"]["LastDatetimeUTC"] == datetime(
        2026, 6, 1, 10, 30, tzinfo=timezone.utc
    )
    assert by_id["AAPL"]["LastPrice"] == 150.25
    assert by_id["AAPL"]["request_duration_s"] == 0.25
    assert by_id["AAPL"]["response_datetime_utc"] == t_resp
    assert "LastDate" not in by_id["AAPL"]
    assert "LastTime" not in by_id["AAPL"]

    assert by_id["MSFT"]["LastDatetimeUTC"] is None  # a date without a time
    assert by_id["BLANK"]["LastDatetimeUTC"] is None
    assert by_id["DST_GAP"]["LastDatetimeUTC"] is None
    assert by_id["NO_DATE"]["LastDatetimeUTC"] is None
    assert by_id["NO_DATE"]["LastPrice"] == 42.0

    snap_date_only = QuoteSnapshot().apply(
        QuoteBatch(
            metrics=(TextMetric("XYZ", MetricType.LastDate, "2026-01-15"),),
            unregistered=(),
            response_datetime=t_resp,
            request_duration=timedelta(seconds=1),
        )
    )
    rows_date_only = snap_date_only.to_rows(source_tz="UTC")
    assert rows_date_only[0]["LastDate"] == "2026-01-15"  # kept: nothing pairs it
    assert rows_date_only[0]["LastDatetimeUTC"] is None

    snap_no_date = QuoteSnapshot().apply(
        QuoteBatch(
            metrics=(NumericMetric("XYZ", MetricType.LastPrice, 5.0),),
            unregistered=(),
            response_datetime=t_resp,
            request_duration=timedelta(seconds=1),
        )
    )
    rows_no_date = snap_no_date.to_rows()
    assert "LastDatetimeUTC" not in rows_no_date[0]
    assert rows_no_date[0]["LastPrice"] == 5.0


_REJECTED = '{"m":"d","v":["BAD.LastPrice"]}'
_GOOD_KEY = MetricKey("GOOD", MetricType.LastPrice)


def _open_rejecting_stream(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    *polls: str,
) -> tuple[QuoteStream, Any]:
    transport = make_transport(
        [make_response('{"sessionId":"sid-12345"}'), make_response("")]
        + [make_response(body) for body in polls]
    )
    stream = QuoteStream(transport, user_token=1)
    return stream, transport


def test_rejected_symbol_does_not_break_valid_symbols(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    stream, transport = _open_rejecting_stream(
        make_transport,
        make_response,
        f'[{_REJECTED},{{"m":"a_req","v":["GOOD.LastPrice",1]}},'
        '{"m":"un","v":[1,10]}]',
        '[{"m":"un","v":[1,11]}]',
        '{"sessionId":"s2"}',
        "",
    )
    price = [MetricType.LastPrice]
    stream.subscribe({"GOOD": price, "BAD": price})

    first = stream.poll()
    assert [m.value for m in first.metrics] == [10.0]
    assert [r.key for r in first.rejected] == [MetricKey("BAD", MetricType.LastPrice)]
    assert [m.value for m in stream.poll().metrics] == [11.0]

    stream.reconnect()
    assert "GOOD" in transport.calls[-1]["data"]
    assert "BAD" not in transport.calls[-1]["data"]


@pytest.mark.parametrize(
    ("symbols", "rejection"),
    [
        (["BAD"], _REJECTED),  # nothing valid is left to stream
        (["GOOD", "BAD"], '{"m":"d","v":["unreadable"]}'),
        (["GOOD", "BAD"], '{"m":"d"}'),
    ],
)
def test_rejection_that_cannot_be_isolated_raises_but_stream_recovers(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    symbols: list[str],
    rejection: str,
) -> None:
    stream, _ = _open_rejecting_stream(
        make_transport,
        make_response,
        f'[{{"m":"a_req","v":["GOOD.LastPrice",1]}},{rejection}]',
        '[{"m":"un","v":[1,11]}]',
    )
    stream.subscribe({symbol: [MetricType.LastPrice] for symbol in symbols})

    with pytest.raises(DeGiroValidationError, match="Subscription rejected"):
        stream.poll()

    assert stream.reference_map == {1: _GOOD_KEY}
    assert [m.value for m in stream.poll().metrics] == [11.0]


_LAST = [MetricType.LastPrice]
_SR = '[{"m":"sr"}]'
_HEARTBEAT = '[{"m":"h"}]'


def _control_data(transport: Any) -> list[str]:
    return [c["data"] for c in transport.calls if "controlData" in (c["data"] or "")]


@pytest.mark.parametrize("action", ["poll", "subscribe"])
def test_stream_resubscribes_when_used_after_expiry(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    action: str,
) -> None:
    bodies = ['{"sessionId":"s1"}', "", _SR, '{"sessionId":"s2"}', "", _HEARTBEAT]
    transport = make_transport([make_response(body) for body in bodies])
    stream = QuoteStream(transport, user_token=1)
    stream.subscribe({"A": _LAST})
    with pytest.raises(SessionExpiredError):
        stream.poll()

    if action == "poll":
        stream.poll()
    else:
        stream.subscribe({"B": _LAST})

    assert "a_req(A.LastPrice)" in _control_data(transport)[1]


def test_failed_resubscribe_is_tried_again_on_the_next_poll(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    transport = make_transport(
        [
            *(make_response(b) for b in ['{"sessionId":"s1"}', "", _SR]),
            make_response('{"sessionId":"s2"}'),
            DeGiroTransportError("down"),
            *(make_response(b) for b in ['{"sessionId":"s3"}', "", _HEARTBEAT]),
        ]
    )
    stream = QuoteStream(transport, user_token=1)
    stream.subscribe({"A": _LAST})
    with pytest.raises(SessionExpiredError):
        stream.poll()
    with pytest.raises(DeGiroTransportError):
        stream.poll()

    stream.poll()
    assert len(_control_data(transport)) == 3


def _expiring_stream(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    *bodies: str,
) -> QuoteStream:
    start = ['{"sessionId":"s1"}', ""]
    stream = QuoteStream(
        make_transport([make_response(body) for body in [*start, *bodies]]),
        user_token=1,
    )
    stream.subscribe({"A": _LAST})
    return stream


def test_repeated_reconnects_wait_longer_each_time(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    bodies = [_SR, *(['{"sessionId":"s"}', "", _SR] * 8)]
    stream = _expiring_stream(make_transport, make_response, *bodies)

    with pytest.raises(SessionExpiredError):
        next(stream.iter_batches(auto_reconnect=True, max_reconnects=8))

    assert sleeps == [1, 2, 4, 8, 16, 30, 30]  # the first reconnect is immediate


def test_reset_while_resubscribing_counts_as_a_reconnect(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("time.sleep", lambda _: None)
    session = '{"sessionId":"s"}'
    reset_twice = [_SR, session, _SR, session, _SR]

    recovering = _expiring_stream(
        make_transport, make_response, *reset_twice, session, "", _HEARTBEAT
    )
    batches = recovering.iter_batches(auto_reconnect=True, max_reconnects=3)
    assert next(batches).is_heartbeat

    limited = _expiring_stream(make_transport, make_response, *reset_twice)
    with pytest.raises(SessionExpiredError):
        next(limited.iter_batches(auto_reconnect=True, max_reconnects=2))


def test_refused_token_is_not_retried(
    make_transport: Callable[..., Any],
) -> None:
    transport = make_transport([SessionExpiredError("bad token")])
    stream = QuoteStream(transport, user_token=1)
    with pytest.raises(SessionExpiredError, match="bad token"):
        next(stream.iter_batches(auto_reconnect=True))
    assert len(transport.calls) == 1


def test_symbol_updated_then_unregistered_in_one_batch_leaves_snapshot(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    stream = _expiring_stream(
        make_transport,
        make_response,
        '[{"m":"a_req","v":["A.LastPrice",1]},{"m":"un","v":[1,10]},'
        '{"m":"a_rel","v":["A.LastPrice",1]}]',
    )
    batch = stream.poll()
    assert batch.unregistered == (MetricKey("A", MetricType.LastPrice),)
    assert QuoteSnapshot().apply(batch).is_empty
    assert not QuoteSnapshot().apply(batch, evict_on_unsubscribe=False).is_empty


def test_symbol_registered_again_in_one_batch_stays_in_snapshot(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    stream = _expiring_stream(
        make_transport,
        make_response,
        '[{"m":"a_req","v":["A.LastPrice",1]},{"m":"a_rel","v":["A.LastPrice",1]},'
        '{"m":"a_req","v":["A.LastPrice",2]},{"m":"un","v":[2,11]}]',
    )
    batch = stream.poll()
    assert batch.unregistered == ()
    metric = QuoteSnapshot().apply(batch).get("A", MetricType.LastPrice)
    assert metric is not None and metric.value == 11.0


def test_auto_reconnect_survives_network_errors(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    down = DeGiroTransportError("down")
    quote = '[{"m":"a_req","v":["A.LastPrice",1]},{"m":"un","v":[1,%d]}]'

    def _stream(*items: Any) -> tuple[QuoteStream, Any]:
        start = [make_response('{"sessionId":"s1"}'), make_response("")]
        transport = make_transport([*start, *items])
        stream = QuoteStream(transport, user_token=1)
        stream.subscribe({"A": _LAST})
        return stream, transport

    # The poll fails, then the first connection attempt, then the resubscription.
    session = make_response('{"sessionId":"s2"}')
    recovery = [down, down, session, down, session, make_response("")]
    stream, transport = _stream(
        make_response(quote % 10), *recovery, make_response(quote % 20)
    )
    batches = stream.iter_batches(auto_reconnect=True, max_reconnects=3)
    assert [next(batches).metrics[0].value for _ in range(2)] == [10.0, 20.0]
    assert sleeps == [1, 2]
    assert "a_req(A.LastPrice)" in transport.calls[-2]["data"]

    limited, transport = _stream(down, down, down)
    with pytest.raises(DeGiroTransportError, match="down"):
        next(limited.iter_batches(auto_reconnect=True, max_reconnects=1))
    assert len(transport.calls) == 4

    manual, transport = _stream(down)
    with pytest.raises(DeGiroTransportError, match="down"):
        next(manual.iter_batches())
    assert len(transport.calls) == 3


@pytest.mark.parametrize("bad", ['{"m":"new","v":[1,2]}', '{"m":"un","v":[9,1]}'])
def test_poll_recovers_after_a_batch_it_cannot_read(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    bad: str,
) -> None:
    stream = _expiring_stream(
        make_transport,
        make_response,
        f'[{{"m":"a_req","v":["A.LastPrice",1]}},{bad}]',
        '{"sessionId":"s2"}',
        "",
        '[{"m":"a_req","v":["A.LastPrice",1]},{"m":"un","v":[1,10]}]',
    )
    with pytest.raises(DeGiroValidationError):
        stream.poll()

    assert stream.poll().metrics == (NumericMetric("A", MetricType.LastPrice, 10.0),)
    assert stream.session_id == "s2"


@pytest.mark.parametrize(
    ("last_date", "last_time"),
    [("01-06-2026", "12:30:00"), ("2026-06-01", "soon"), ("0001-01-01", "00:00:00")],
)
def test_unreadable_trade_time_does_not_break_the_other_rows(
    last_date: str, last_time: str
) -> None:
    batch = QuoteBatch(
        metrics=(
            TextMetric("BAD", MetricType.LastDate, last_date),
            TextMetric("BAD", MetricType.LastTime, last_time),
            TextMetric("GOOD", MetricType.LastDate, "2026-06-01"),
            TextMetric("GOOD", MetricType.LastTime, "12:30:00"),
        ),
        unregistered=(),
        response_datetime=datetime(2026, 6, 1, tzinfo=timezone.utc),
        request_duration=timedelta(0),
    )
    bad, good = QuoteSnapshot().apply(batch).to_rows()
    assert bad["LastDatetimeUTC"] is None
    assert good["LastDatetimeUTC"] == datetime(2026, 6, 1, 10, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "failure",
    [DeGiroHTTPError(502, "https://example.test"), "", '[{"m":"new"}]'],
    ids=["http-502", "empty-reply", "unknown-frame"],
)
def test_auto_reconnect_survives_bad_replies(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    failure: Any,
) -> None:
    bad = make_response(failure) if isinstance(failure, str) else failure
    session, control = make_response('{"sessionId":"s"}'), make_response("")
    items = [session, control, bad, session, control, make_response(_HEARTBEAT)]
    transport = make_transport(items)
    stream = QuoteStream(transport, user_token=1)
    stream.subscribe({"A": _LAST})

    assert next(stream.iter_batches(auto_reconnect=True)).is_heartbeat
    assert len(_control_data(transport)) == 2


def test_auto_reconnect_does_not_retry_permanent_errors(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    session, control = make_response('{"sessionId":"s"}'), make_response("")
    rejected = make_response('[{"m":"d","v":["unreadable"]}]')
    for items, error in [
        ([session, control, rejected], DeGiroValidationError),
        ([session, control, DeGiroHTTPError(403, "u")], DeGiroHTTPError),
    ]:
        transport = make_transport(items)
        stream = QuoteStream(transport, user_token=1)
        stream.subscribe({"A": _LAST})
        with pytest.raises(error):
            next(stream.iter_batches(auto_reconnect=True))
        assert len(transport.calls) == 3

    transport = make_transport([make_response("{}")])
    with pytest.raises(DeGiroValidationError):
        next(QuoteStream(transport, user_token=1).iter_batches(auto_reconnect=True))
    assert len(transport.calls) == 1


def test_iter_batches_deadline_stops_cleanly_without_reconnect(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = {"t": 100.0}
    monkeypatch.setattr("time.monotonic", lambda: now["t"])

    session, control = make_response('{"sessionId":"s"}'), make_response("")
    transport = make_transport([session, control])
    stream = QuoteStream(transport, user_token=1, _deadline=101.0)
    stream.subscribe({"A": _LAST})

    # Simulate poll happening right as the deadline expires.
    def _poll_expire() -> Any:
        now["t"] = 102.0
        raise DeGiroTransportError("timed out")

    monkeypatch.setattr(stream, "poll", _poll_expire)
    assert list(stream.iter_batches(auto_reconnect=False)) == []


def test_iter_batches_does_not_sleep_or_warn_when_backoff_exceeds_deadline(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = {"t": 100.0}
    monkeypatch.setattr("time.monotonic", lambda: now["t"])
    sleeps: list[float] = []
    warnings: list[tuple[Exception, float]] = []
    monkeypatch.setattr("time.sleep", sleeps.append)

    session, control = make_response('{"sessionId":"s"}'), make_response("")
    sr = make_response(_SR)
    # First disconnect -> immediate reconnect, second -> delay 1.0 == time left
    transport = make_transport([session, control, sr, session, control, sr])
    stream = QuoteStream(transport, user_token=1, _deadline=101.0)
    stream.subscribe({"A": _LAST})

    assert (
        list(
            stream.iter_batches(
                auto_reconnect=True,
                _on_reconnect=lambda exc, delay: warnings.append((exc, delay)),
            )
        )
        == []
    )
    assert sleeps == []
    assert len(warnings) == 1 and warnings[0][1] == 0.0


def test_unsubscribe_forgets_metrics_on_session_expired(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    session, control = make_response('{"sessionId":"s1"}'), make_response("")
    transport = make_transport(
        [
            session,
            control,
            SessionExpiredError("expired"),
            make_response('{"sessionId":"s2"}'),
            control,
        ]
    )
    stream = QuoteStream(transport, user_token=1)
    stream.subscribe({"A": _LAST, "B": _LAST})
    with pytest.raises(SessionExpiredError):
        stream.unsubscribe({"A": _LAST})

    stream.reconnect()
    replayed = _control_data(transport)[-1]
    assert "B.LastPrice" in replayed
    assert "A.LastPrice" not in replayed


def test_rejection_only_batch_is_not_heartbeat() -> None:
    from degiro_connector.quotecast.models.stream import RejectionFrame

    batch = QuoteBatch(
        metrics=(),
        unregistered=(),
        response_datetime=datetime(2026, 6, 1, tzinfo=timezone.utc),
        request_duration=timedelta(0),
        rejected=(
            RejectionFrame(key=MetricKey("BAD", MetricType.LastPrice), detail="x"),
        ),
    )
    assert batch.is_heartbeat is False


def test_unidentifiable_rejection_keeps_other_subscriptions_and_reference_map(
    make_transport: Callable[..., Any],
    make_response: Callable[..., Any],
) -> None:
    session, control = make_response('{"sessionId":"s1"}'), make_response("")
    mixed = make_response(
        '[{"m":"a_req","v":["A.LastPrice",9]},{"m":"d","v":["BAD.LastPrice"]},'
        '{"m":"d","v":["unreadable"]}]'
    )
    stream = QuoteStream(make_transport([session, control, mixed]), user_token=1)
    stream.subscribe({"A": _LAST, "BAD": _LAST})

    with pytest.raises(DeGiroValidationError):
        stream.poll()
    assert stream.reference_map == {9: MetricKey("A", MetricType.LastPrice)}
    assert stream.subscriptions == {"A": (MetricType.LastPrice,)}


def test_unit10_snapshot_hardening_and_public_export() -> None:
    from degiro_connector.quotecast import RejectionFrame

    assert RejectionFrame is not None
    snap = QuoteSnapshot()
    hb = QuoteBatch(
        metrics=(),
        unregistered=(),
        response_datetime=datetime(2026, 6, 1, tzinfo=timezone.utc),
        request_duration=timedelta(0),
    )
    assert snap.apply(hb) is snap
    with pytest.raises(ValueError, match="Unknown timezone"):
        snap.to_rows(source_tz="Mars/Olympus")
    with pytest.raises(AttributeError):
        snap.extra = 1  # type: ignore[attr-defined]


def test_stream_redacts_secrets_from_validation_errors_and_rejections(
    make_response: Callable[..., Any],
    make_transport: Callable[..., Any],
) -> None:
    import json

    token = "987654321"
    for bad_connect in (f"not-json-{token}", json.dumps({"echo": token})):
        stream = QuoteStream(
            make_transport([make_response(bad_connect)]),
            user_token=int(token),
        )
        with pytest.raises(DeGiroValidationError) as conn_exc:
            stream.connect()
        assert token not in str(conn_exc.value.raw_data)
        assert token not in str(conn_exc.value)
        assert conn_exc.value.__cause__ is None
        assert conn_exc.value.__context__ is None

    sid = "SID-SECRET-42"
    session = make_response(json.dumps({"sessionId": sid}))
    control = make_response("")
    bad_batch = make_response(f'[{{"m":"unknown_{sid}"}}]')
    stream = QuoteStream(make_transport([session, control, bad_batch]), user_token=1)
    stream.subscribe({"A": _LAST})
    with pytest.raises(DeGiroValidationError) as batch_exc:
        stream.poll()
    assert sid not in str(batch_exc.value.raw_data)
    assert sid not in str(batch_exc.value)
    assert sid not in str(batch_exc.value.cause)
    assert batch_exc.value.__cause__ is None
    assert batch_exc.value.__context__ is None

    # Rejection echoing session_id (partial rejection returns RejectionFrame)
    session2 = make_response(json.dumps({"sessionId": sid}))
    control2 = make_response("")
    partial_rej = make_response(f'[{{"m":"d","v":["BAD.LastPrice","ctx {sid}"]}}]')
    stream2 = QuoteStream(
        make_transport([session2, control2, partial_rej]), user_token=1
    )
    stream2.subscribe({"A": _LAST, "BAD": _LAST})
    batch = stream2.poll()
    assert len(batch.rejected) == 1
    assert sid not in batch.rejected[0].detail
    assert "[REDACTED]" in batch.rejected[0].detail

    # Rejection leaving no subscriptions raises redacted DeGiroValidationError
    last_rej = make_response(f'[{{"m":"d","v":["A.LastPrice","ctx {sid}"]}}]')
    stream3 = QuoteStream(make_transport([session2, control2, last_rej]), user_token=1)
    stream3.subscribe({"A": _LAST})
    with pytest.raises(DeGiroValidationError) as rej_exc:
        stream3.poll()
    assert sid not in str(rej_exc.value.raw_data)
    assert sid not in str(rej_exc.value.cause)
    assert rej_exc.value.__cause__ is None
    assert rej_exc.value.__context__ is None


@pytest.mark.parametrize("bad_deadline", [math.nan, math.inf, True])
def test_stream_rejects_invalid_deadline(
    make_transport: Callable[..., Any],
    bad_deadline: object,
) -> None:
    with pytest.raises(ValueError):
        QuoteStream(
            make_transport([]),
            user_token=1,
            _deadline=bad_deadline,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    "error",
    [
        DeGiroTransportError("down"),
        DeGiroHTTPError(500, "https://example.test"),
        DeGiroHTTPError(502, "https://example.test"),
    ],
)
def test_direct_poll_clears_session_state_on_transport_and_5xx_errors(
    make_response: Callable[..., Any],
    make_transport: Callable[..., Any],
    error: Exception,
) -> None:
    session = make_response('{"sessionId":"sid-12345"}')
    control = make_response("")
    reg = make_response('[{"m":"a_req","v":["A.LastPrice",1]}]')
    stream = QuoteStream(
        make_transport([session, control, reg, error]),
        user_token=1,
    )
    stream.subscribe({"A": _LAST})
    stream.poll()
    assert stream.session_id == "sid-12345"
    assert stream.reference_map == {1: MetricKey("A", MetricType.LastPrice)}

    with pytest.raises(type(error)):
        stream.poll()
    assert stream.session_id is None
    assert stream.reference_map == {}


def test_direct_poll_keeps_session_on_403_and_resets_on_huge_int_frame(
    make_response: Callable[..., Any],
    make_transport: Callable[..., Any],
) -> None:
    session = make_response('{"sessionId":"sid-12345"}')
    control = make_response("")
    forbidden = DeGiroHTTPError(403, "https://example.test")
    stream = QuoteStream(
        make_transport([session, control, forbidden]),
        user_token=1,
    )
    stream.subscribe({"A": _LAST})
    with pytest.raises(DeGiroHTTPError):
        stream.poll()
    assert stream.session_id == "sid-12345"

    huge = 10**400
    bad_frame = make_response(f'[{{"m":"un","v":[1,{huge}]}}]')
    recovered = make_response('[{"m":"h"}]')
    stream2 = QuoteStream(
        make_transport(
            [
                session,
                control,
                bad_frame,
                make_response('{"sessionId":"sid-67890"}'),
                control,
                recovered,
            ]
        ),
        user_token=1,
    )
    stream2.subscribe({"A": _LAST})
    with pytest.raises(DeGiroValidationError):
        stream2.poll()
    assert stream2.session_id is None
    assert stream2.reference_map == {}

    stream3 = QuoteStream(
        make_transport(
            [
                session,
                control,
                bad_frame,
                make_response('{"sessionId":"sid-67890"}'),
                control,
                recovered,
            ]
        ),
        user_token=1,
    )
    stream3.subscribe({"A": _LAST})
    assert next(stream3.iter_batches(auto_reconnect=True)).is_heartbeat


def test_snapshot_idempotency_and_utc_normalization() -> None:
    plus_two = timezone(timedelta(hours=2))
    batch = QuoteBatch(
        metrics=(NumericMetric("A", MetricType.LastPrice, 12.5),),
        unregistered=(),
        response_datetime=datetime(2026, 6, 1, 12, 0, tzinfo=plus_two),
        request_duration=timedelta(0),
    )
    snap1 = QuoteSnapshot().apply(batch)
    snap2 = snap1.apply(batch)
    assert snap1.to_rows() == snap2.to_rows()
    assert snap1.instruments["A"].response_datetime == datetime(
        2026, 6, 1, 10, 0, tzinfo=timezone.utc
    )
