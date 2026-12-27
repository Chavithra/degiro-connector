from datetime import timezone
import json
import logging
from unittest.mock import Mock

from pydantic import ValidationError
import pytest
import requests

from degiro_connector.core.exceptions import (
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.quotecast import urls as quotecast_urls
from degiro_connector.quotecast.models.chart import ChartRequest, Interval
from degiro_connector.quotecast.models.message import (
    MessageNumeric,
    MessageRegistration,
)
from degiro_connector.quotecast.models.metric import MetricType
from degiro_connector.quotecast.models.ticker import Ticker, TickerRequest
from degiro_connector.quotecast.tools.chart_fetcher import ChartFetcher
from degiro_connector.quotecast.tools.ticker_fetcher import (
    QuotecastSession,
    TickerFetcher,
)
from degiro_connector.quotecast.tools.ticker_to_metric_list import TickerToMetricList

pytestmark = pytest.mark.quotecast


def _resp(status_code: int, text: str) -> requests.Response:
    res = requests.Response()
    res.status_code = status_code
    res._content = text.encode("utf-8")
    return res


def test_quotecast_urls_and_ticker_request_validation():
    assert quotecast_urls.QUOTECAST == "https://degiro.quotecast.vwdservices.com/CORS"
    assert (
        quotecast_urls.CHART
        == "https://charting.vwdservices.com/hchart/v1/deGiro/data.js"
    )
    assert quotecast_urls.QUOTECAST_VERSION

    # Valid string metric names coerce to MetricType
    req = TickerRequest(
        request_type="subscription",
        request_map={"360017018": [MetricType.LastPrice]},
    )
    payload = json.loads(TickerFetcher.build_ticker_request_payload(req))
    assert payload == {"controlData": "a_req(360017018.LastPrice);"}

    # Empty map, empty list, unknown metric, or controlData injection chars rejected
    with pytest.raises(ValidationError):
        TickerRequest(request_type="subscription", request_map={})
    with pytest.raises(ValidationError):
        TickerRequest(request_type="subscription", request_map={"360017018": []})
    with pytest.raises(ValidationError):
        TickerRequest(
            request_type="subscription",
            request_map={"360017018": ["NotARealMetric"]},  # type: ignore[list-item]
        )
    with pytest.raises(ValidationError):
        TickerRequest(
            request_type="subscription",
            request_map={"360017018);a_rel(1": [MetricType.LastPrice]},
        )


def test_ticker_to_metric_list_transactional_and_strict_frames():
    parser = TickerToMetricList()
    ticker = Ticker(
        json_text=(
            '[{"m":"a_req","v":["360017018.LastPrice",1]},'
            '{"m":"un","v":[1,42.5]},'
            '{"m":"a_req","v":["360017018.LastDate",2]},'
            '{"m":"us","v":[2,"2025-01-01"]},'
            '{"m":"h"},{"m":"ue"},{"m":"a_rel","v":["360017018.LastDate",2]}]'
        ),
        response_datetime="2025-01-01T00:00:00+00:00",
        request_duration=0,
    )
    metrics = parser.parse(ticker)
    assert len(metrics) == 2
    assert metrics[0].value == 42.5
    assert metrics[1].value == "2025-01-01"

    # Malformed mid-batch message does not corrupt previously committed state
    bad_batch = Ticker(
        json_text=(
            '[{"m":"a_req","v":["360017018.LastVolume",3]},'
            '{"m":"a_req","v":["bad_no_dot",4]}]'
        ),
        request_duration=0,
    )
    with pytest.raises(ValueError):
        parser.parse(bad_batch)
    # Reference 3 must NOT have been committed because batch failed
    with pytest.raises(KeyError):
        parser.parse(Ticker(json_text='[{"m":"un","v":[3,99]}]', request_duration=0))

    # Session reset inside TickerToMetricList raises SessionExpiredError
    with pytest.raises(SessionExpiredError):
        parser.parse(
            Ticker(json_text='[{"m":"h"},{"m":"sr"}]', request_duration=0)
        )

    # Rejected, malformed, and unknown messages raise ValueError
    with pytest.raises(ValueError, match="Subscription rejected"):
        parser.parse(Ticker(json_text='[{"m":"d","v":["bad"]}]', request_duration=0))
    with pytest.raises(ValueError, match="Unknown metric"):
        parser.parse(Ticker(json_text='[{"m":"zz","v":[]}]', request_duration=0))
    with pytest.raises(ValueError, match="Malformed"):
        parser.parse(Ticker(json_text='[{"m":"un","v":[1]}]', request_duration=0))

    assert MessageRegistration("a.LastPrice", 1) == MessageRegistration(
        "a.LastPrice", 1
    )
    assert "MessageNumeric" in repr(MessageNumeric(1, 42.5))


def test_chart_fetcher_typed_errors_and_redaction():
    req = ChartRequest(
        culture="fr-FR",
        period=Interval.P1D,
        requestid="1",
        resolution=Interval.PT1H,
        series=["issueid:360148977"],
        tz="Europe/Paris",
    )
    params = ChartFetcher.build_params(req, user_token=987654)
    assert params["userToken"] == 987654
    assert req.user_token is None

    payload = {
        "start": "2025-01-01",
        "end": "2025-01-02",
        "requestid": "1",
        "resolution": "PT1H",
        "series": [],
    }
    jsonp = f"{req.callback}({json.dumps(payload)});\n"
    http_session = requests.Session()
    send_mock = Mock(return_value=_resp(200, jsonp))
    http_session.send = send_mock  # type: ignore[method-assign]

    with ChartFetcher(
        user_token=987654, http_session=http_session, request_timeout=14.0
    ) as fetcher:
        chart = fetcher.get_chart(req, raw=False)
        assert chart.requestid == "1"
        assert send_mock.call_args.kwargs["timeout"] == 14.0

        raw_chart = fetcher.get_chart(req, raw=True, request_timeout=5.0)
        assert raw_chart == payload
        assert send_mock.call_args.kwargs["timeout"] == 5.0

        # HTTP 500 raises DeGiroHTTPError without leaking userToken
        send_mock.return_value = _resp(500, "err")
        with pytest.raises(DeGiroHTTPError) as http_exc:
            fetcher.get_chart(req)
        assert http_exc.value.status_code == 500
        assert "987654" not in str(http_exc.value)

        # Network error raises DeGiroTransportError with userToken redacted
        send_mock.side_effect = requests.ConnectionError(
            "Failed https://charting.vwdservices.com/data.js?userToken=987654"
        )
        with pytest.raises(DeGiroTransportError) as net_exc:
            fetcher.get_chart(req)
        assert "987654" not in str(net_exc.value)
        assert "[REDACTED]" in str(net_exc.value)
        send_mock.side_effect = None

        # Malformed JSONP raises DeGiroValidationError
        send_mock.return_value = _resp(200, "not-jsonp")
        with pytest.raises(DeGiroValidationError):
            fetcher.get_chart(req)
    http_session.close()


def test_ticker_fetcher_typed_errors_debug_redaction_and_quotecast_session(caplog):
    treq = TickerRequest(
        request_type="subscription",
        request_map={"360017018": [MetricType.LastPrice]},
    )

    http_session = requests.Session()
    send_mock = Mock()
    http_session.send = send_mock  # type: ignore[method-assign]

    # get_session_id redacts sessionId even at DEBUG level
    send_mock.return_value = _resp(200, '{"sessionId":"SECRET-QC-SID"}')
    logger = logging.getLogger("test.quotecast.redaction")
    with caplog.at_level(logging.DEBUG, logger=logger.name):
        sid = TickerFetcher.get_session_id(
            user_token=123,
            session=http_session,
            logger=logger,
            request_timeout=8.0,
        )
    assert sid == "SECRET-QC-SID"
    assert send_mock.call_args.kwargs["timeout"] == 8.0
    assert "received sessionId=True" in caplog.text
    assert "SECRET-QC-SID" not in caplog.text

    # Batched or spaced session reset raises SessionExpiredError
    send_mock.return_value = _resp(200, '[{"m":"h"}, {"m": "sr"}]')
    with pytest.raises(SessionExpiredError):
        TickerFetcher.fetch_ticker("SID", session=http_session, request_timeout=9.0)
    with pytest.raises(SessionExpiredError):
        TickerFetcher.subscribe(treq, "SID", session=http_session, request_timeout=9.0)

    # HTTP 500 raises DeGiroHTTPError without leaking session_id
    send_mock.return_value = _resp(500, "boom")
    with pytest.raises(DeGiroHTTPError) as http_exc:
        TickerFetcher.fetch_ticker("SECRET-QC-SID", session=http_session)
    assert http_exc.value.status_code == 500
    assert "SECRET-QC-SID" not in str(http_exc.value)

    # Stateful QuotecastSession owns connection, tracks subscriptions, and reconnects
    send_mock.reset_mock()
    send_mock.side_effect = [
        _resp(200, '{"sessionId":"QC-1"}'),  # connect()
        _resp(200, '[{"m":"h"}]'),           # subscribe()
        _resp(200, '[{"m":"h"}]'),           # poll()
        _resp(200, '{"sessionId":"QC-2"}'),  # reconnect() -> get_session_id
        _resp(200, '[{"m":"h"}]'),           # reconnect() -> re-subscribe
    ]
    with QuotecastSession(user_token=123, http_session=http_session) as qc:
        assert qc.connect() == "QC-1"
        qc.subscribe({"360017018": [MetricType.LastPrice]})
        tick = qc.poll()
        assert tick.response_datetime.tzinfo is timezone.utc
        assert qc.reconnect() == "QC-2"
        assert qc.session_id == "QC-2"
    assert send_mock.call_count == 5
    http_session.close()
