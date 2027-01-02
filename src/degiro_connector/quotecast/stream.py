"""Stateful Quotecast streaming session owning session_id, subscriptions, and refs."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
import json
import math
import time
from typing import Literal, TypeGuard, TypeVar

import requests

from degiro_connector.core.constants.headers import TRADER_BASE_URL
from degiro_connector.core.exceptions import (
    DeGiroError,
    DeGiroHTTPError,
    DeGiroTransportError,
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.core.http import (
    build_validation_error,
    quote_path_segment,
    redact_secret,
    redact_secret_fields,
)
from degiro_connector.quotecast.codec import (
    UNREADABLE_PAYLOAD_ERRORS,
    build_redacted_validation_error,
    check_control_response,
    decode_frames,
    encode_control_data,
    is_strict_int,
    normalize_subscription_map,
    validate_deadline,
    validate_user_token,
)
from degiro_connector.quotecast.models.metric import (
    Metric,
    MetricKey,
    MetricType,
    NumericMetric,
    TextMetric,
    has_space_or_control,
)
from degiro_connector.quotecast.models.stream import (
    NumericFrame,
    QuoteBatch,
    RegistrationFrame,
    RejectionFrame,
    TextFrame,
    UnregistrationFrame,
    WireFrame,
)
from degiro_connector.quotecast.transport import QuotecastResponse, QuotecastTransport
from degiro_connector.quotecast.urls import QUOTECAST, QUOTECAST_VERSION

__all__ = ["QuoteStream"]

_UNAUTHORIZED_MSG = "Quotecast session unauthorized or expired."
_MAX_RECONNECT_DELAY_S = 30
_T = TypeVar("_T")


def _session_endpoint(session_id: str) -> tuple[str, str]:
    encoded = quote_path_segment(session_id, name="session_id")
    return f"{QUOTECAST}/{encoded}", f"{QUOTECAST}/[REDACTED]"


def _build_metric_from_frame(
    key: MetricKey,
    frame: NumericFrame | TextFrame,
) -> Metric:
    if isinstance(frame, NumericFrame):
        return NumericMetric(
            vwd_id=key.vwd_id,
            metric_type=key.metric_type,
            value=frame.value,
        )
    return TextMetric(
        vwd_id=key.vwd_id,
        metric_type=key.metric_type,
        value=frame.value,
    )


def _unregister_frame(
    working_map: dict[int, MetricKey],
    frame: UnregistrationFrame,
) -> MetricKey:
    if frame.reference not in working_map:
        raise KeyError(f"Cannot unregister unknown reference {frame.reference}.")
    existing_key = working_map.pop(frame.reference)
    if existing_key != frame.key:
        raise ValueError(
            f"Unregistration key mismatch for ref {frame.reference}: "
            f"expected {existing_key!r}, got {frame.key!r}."
        )
    return existing_key


def _apply_frames(
    reference_map: dict[int, MetricKey],
    frames: list[WireFrame],
) -> tuple[dict[int, MetricKey], tuple[Metric, ...], tuple[MetricKey, ...]]:
    working_map = dict(reference_map)
    metrics: list[Metric] = []
    unregistered: list[MetricKey] = []

    for frame in frames:
        if isinstance(frame, RegistrationFrame):
            working_map[frame.reference] = frame.key
        elif isinstance(frame, UnregistrationFrame):
            unregistered.append(_unregister_frame(working_map, frame))
        elif isinstance(frame, RejectionFrame):
            continue  # Reported by ``poll()``; it has no reference to track.
        else:
            key = working_map[frame.reference]
            metrics.append(_build_metric_from_frame(key, frame))
    # A key registered again later in the same batch is still active.
    active = set(working_map.values())
    return (
        working_map,
        tuple(metrics),
        tuple(key for key in dict.fromkeys(unregistered) if key not in active),
    )


def _decode_batch(
    reference_map: dict[int, MetricKey],
    raw_text: str,
) -> tuple[
    list[WireFrame],
    dict[int, MetricKey],
    tuple[Metric, ...],
    tuple[MetricKey, ...],
]:
    frames = decode_frames(raw_text)
    try:
        return (frames, *_apply_frames(reference_map, frames))
    except (KeyError, ValueError, TypeError) as exc:
        raise DeGiroValidationError(raw_data=raw_text, cause=exc) from exc


def _reconnect_limit(auto_reconnect: bool, max_reconnects: int | None) -> float:
    if max_reconnects is not None and (
        not is_strict_int(max_reconnects) or max_reconnects < 0
    ):
        raise ValueError("max_reconnects must be a non-negative integer or None.")
    if not auto_reconnect:
        return 0
    return math.inf if max_reconnects is None else max_reconnects


def _reconnect_delay(attempt: int) -> int:
    """Return 0 for the first attempt, then 1, 2, 4... seconds up to the cap."""
    if attempt <= 1:
        return 0
    return min(2 ** min(attempt - 2, 10), _MAX_RECONNECT_DELAY_S)


def _extract_session_id(response: QuotecastResponse, *, secret: str = "") -> str:
    text = response.text
    try:
        payload = json.loads(text)
        sid = payload.get("sessionId") if isinstance(payload, dict) else None
        if not _is_usable_session_id(sid):
            raise ValueError("Quotecast request_session returned no usable sessionId.")
        return sid
    except UNREADABLE_PAYLOAD_ERRORS as exc:
        validation_error = build_validation_error(
            text, exc, lambda raw: redact_secret(redact_secret_fields(raw), secret)
        )
    # Raised outside ``except`` so the raw error is not kept as context.
    raise validation_error


def _is_usable_session_id(sid: object) -> TypeGuard[str]:
    """Return True if *sid* can be used as a URL path segment."""
    return (
        isinstance(sid, str)
        and sid.isprintable()
        and not has_space_or_control(sid)
        and sid not in ("", ".", "..")
    )


def _is_outage(exc: DeGiroError) -> bool:
    """Return True for a failure, as opposed to a poll that ran out of time."""
    if isinstance(exc, DeGiroTransportError):
        return not (exc.cause is None or isinstance(exc.cause, requests.Timeout))
    return isinstance(exc, DeGiroHTTPError)


class QuoteStream:
    """Single owner of Quotecast session ID, subscriptions, and reference map.

    Not thread-safe: do not call its methods from several threads at once.
    """

    def __init__(
        self,
        transport: QuotecastTransport,
        user_token: int,
        *,
        _deadline: float | None = None,
    ) -> None:
        self._transport = transport
        self._deadline = validate_deadline(
            _deadline
        )  # ``time.monotonic()`` value ending iter_batches
        self._user_token = validate_user_token(user_token)
        self._session_id: str | None = None
        self._subscriptions: dict[str, tuple[MetricType, ...]] = {}
        self._reference_map: dict[int, MetricKey] = {}
        self._closed = False

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def subscriptions(self) -> dict[str, tuple[MetricType, ...]]:
        return dict(self._subscriptions)

    @property
    def reference_map(self) -> dict[int, MetricKey]:
        return dict(self._reference_map)

    def _clear_session_state(self) -> None:
        self._session_id = None
        self._reference_map.clear()

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("This QuoteStream is closed; open a new one.")

    def _require_session_id(self) -> str:
        return self.reconnect() if self._session_id is None else self._session_id

    def _call_with_session(self, fn: Callable[[str], _T]) -> _T:
        sid = self._require_session_id()
        try:
            return fn(sid)
        except (SessionExpiredError, DeGiroTransportError):
            self._clear_session_state()
            raise
        except DeGiroHTTPError as exc:
            if exc.status_code >= 500:
                self._clear_session_state()
            raise

    def _send_control(
        self,
        action: Literal["subscribe", "unsubscribe"],
        normalized_map: Mapping[str, Sequence[MetricType]],
    ) -> None:
        payload = encode_control_data(action, normalized_map)

        def _invoke(sid: str) -> None:
            url, display_url = _session_endpoint(sid)
            response = self._transport.request(
                "POST",
                url,
                display_url=display_url,
                secret=sid,
                data=payload,
                unauthorized_message=_UNAUTHORIZED_MSG,
            )
            validation_error: DeGiroValidationError | None = None
            try:
                check_control_response(response.text)
            except DeGiroValidationError as exc:
                validation_error = build_redacted_validation_error(
                    exc.raw_data, exc.cause, sid
                )
            if validation_error is not None:
                raise validation_error

        self._call_with_session(_invoke)

    def connect(self) -> str:
        """Acquire a fresh ``session_id`` and reset protocol reference state."""
        self._require_open()
        try:
            response = self._transport.request(
                "POST",
                f"{QUOTECAST}/request_session",
                display_url=f"{QUOTECAST}/request_session",
                secret=str(self._user_token),
                params={"version": QUOTECAST_VERSION, "userToken": self._user_token},
                data=json.dumps({"referrer": TRADER_BASE_URL}, separators=(",", ":")),
                unauthorized_message=_UNAUTHORIZED_MSG,
            )
        except SessionExpiredError:
            self._clear_session_state()
            raise
        sid = _extract_session_id(response, secret=str(self._user_token))
        self._session_id = sid
        self._reference_map.clear()
        return sid

    def subscribe(self, request_map: Mapping[str, Sequence[MetricType]]) -> None:
        """Subscribe to metrics and remember them for ``reconnect()``."""
        normalized = normalize_subscription_map(request_map)
        self._send_control("subscribe", normalized)
        for vwd_id, metrics in normalized.items():
            existing = self._subscriptions.get(vwd_id, ())
            self._subscriptions[vwd_id] = tuple(dict.fromkeys((*existing, *metrics)))

    def unsubscribe(self, request_map: Mapping[str, Sequence[MetricType]]) -> None:
        """Unsubscribe from metrics; idempotent before ``connect()``."""
        self._require_open()
        normalized = normalize_subscription_map(request_map)
        if self._session_id is not None:
            try:
                self._send_control("unsubscribe", normalized)
            except DeGiroError:
                # Without a session, the next one must not subscribe to them again.
                if self._session_id is None:
                    self._forget(normalized)
                raise
        self._forget(normalized)

    def _forget(self, normalized: Mapping[str, Sequence[MetricType]]) -> None:
        for vwd_id, metrics in normalized.items():
            existing = self._subscriptions.get(vwd_id)
            if existing is None:
                continue
            remaining = tuple(m for m in existing if m not in metrics)
            if remaining:
                self._subscriptions[vwd_id] = remaining
            else:
                del self._subscriptions[vwd_id]

    def _raise_rejected(
        self,
        rejected: tuple[RejectionFrame, ...],
        raw_text: str,
        *,
        secret: str = "",
    ) -> None:
        details = ", ".join(redact_secret(frame.detail, secret) for frame in rejected)
        raise DeGiroValidationError(
            raw_data=redact_secret(raw_text, secret),
            cause=ValueError(
                "Subscription rejected, the `vwd_id` or `metric` might not "
                f"exist. - {details}"
            ),
        )

    def _drop_rejected(
        self,
        rejected: tuple[RejectionFrame, ...],
        raw_text: str,
        *,
        secret: str = "",
    ) -> None:
        """Forget rejected subscriptions; raise if that leaves nothing to stream."""
        if not rejected:
            return
        keys = [frame.key for frame in rejected if frame.key is not None]
        for key in keys:
            self._forget({key.vwd_id: (key.metric_type,)})
        if len(keys) != len(rejected) or not self._subscriptions:
            self._raise_rejected(rejected, raw_text, secret=secret)

    def _decode_reply(
        self, raw_text: str, sid: str
    ) -> tuple[
        list[WireFrame], dict[int, MetricKey], tuple[Metric, ...], tuple[MetricKey, ...]
    ]:
        try:
            return _decode_batch(self._reference_map, raw_text)
        except DeGiroValidationError as exc:
            # Registrations in this batch are lost; only a new session has them.
            self._clear_session_state()
            error = build_redacted_validation_error(exc.raw_data, exc.cause, sid)
        # Raised outside ``except`` so the raw error is not kept as context.
        raise error

    def _poll_session(self, sid: str) -> QuoteBatch:
        url, display_url = _session_endpoint(sid)
        response = self._transport.request(
            "GET",
            url,
            display_url=display_url,
            secret=sid,
            unauthorized_message=_UNAUTHORIZED_MSG,
        )
        frames, updated_map, metrics, unregistered = self._decode_reply(
            response.text, sid
        )
        batch = QuoteBatch(
            metrics=metrics,
            unregistered=unregistered,
            response_datetime=response.response_datetime,
            request_duration=response.request_duration,
            rejected=tuple(
                RejectionFrame(key=f.key, detail=redact_secret(f.detail, sid))
                for f in frames
                if isinstance(f, RejectionFrame)
            ),
        )
        self._reference_map = updated_map
        self._drop_rejected(batch.rejected, response.text, secret=sid)
        return batch

    def poll(self) -> QuoteBatch:
        """Long-poll the stream, decode JSON once, and return a typed ``QuoteBatch``."""
        return self._call_with_session(self._poll_session)

    def _replay_subscriptions(self) -> None:
        if not self._subscriptions:
            return
        try:
            self._send_control("subscribe", self._subscriptions)
        except BaseException:
            # A session without its subscriptions would stay silent; start over.
            self._clear_session_state()
            raise

    def reconnect(self) -> str:
        """Acquire a new ``session_id`` (clearing refs) and replay subscriptions."""
        sid = self.connect()
        self._replay_subscriptions()
        return sid

    def _remaining(self) -> float:
        if self._deadline is None:
            return math.inf
        return max(self._deadline - time.monotonic(), 0.0)

    def _ran_out_of_time(self, exc: DeGiroError) -> bool:
        """Return True when *exc* is only a poll that the deadline cut off."""
        return (
            self._remaining() <= 0
            and isinstance(exc, DeGiroTransportError)
            and not _is_outage(exc)
        )

    def _may_recover(
        self, exc: DeGiroError, connecting: bool, retries_left: float
    ) -> bool:
        """Return True when a new session could get past *exc*."""
        if retries_left <= 0:
            return False
        if isinstance(exc, DeGiroHTTPError):
            return exc.status_code >= 500
        if isinstance(exc, DeGiroTransportError):
            return True
        # Otherwise a failed connection means a refused token, and an error that
        # kept the session means rejected subscriptions. Neither is temporary.
        return (
            isinstance(exc, (SessionExpiredError, DeGiroValidationError))
            and not connecting
            and self._session_id is None
        )

    def _wait_for_reconnect(
        self,
        exc: DeGiroError,
        consecutive_reconnects: int,
        on_reconnect: Callable[[Exception, float], None] | None,
    ) -> bool:
        """Sleep before retrying; return False when the deadline is exhausted."""
        delay = _reconnect_delay(consecutive_reconnects)
        remaining = self._remaining()
        if remaining <= 0 or delay >= remaining:
            return False
        if on_reconnect is not None:
            on_reconnect(exc, delay)
        if delay:
            time.sleep(delay)
        return True

    def iter_batches(
        self,
        *,
        auto_reconnect: bool = False,
        max_reconnects: int | None = None,
        _on_reconnect: Callable[[Exception, float], None] | None = None,
    ) -> Iterator[QuoteBatch]:
        """Yield batches from ``poll()``, optionally reconnecting when it is cut off.

        Session resets, network errors, HTTP 5xx and unreadable batches all count.

        Consecutive reconnects wait longer each time. A refused ``user_token``
        is raised at once because retrying cannot fix it.

        With a deadline, an outage still ongoing when it expires ends the iteration
        if a batch was received, and raises if none was.
        """
        limit = _reconnect_limit(auto_reconnect, max_reconnects)
        consecutive_reconnects = 0
        received = False
        while self._remaining() > 0:
            connecting = self._session_id is None
            try:
                if connecting:
                    self.connect()
                    connecting = False
                    self._replay_subscriptions()
                batch = self.poll()
            except DeGiroError as exc:
                if self._ran_out_of_time(exc):
                    break
                retries_left = limit - consecutive_reconnects
                if not self._may_recover(exc, connecting, retries_left):
                    raise
                # A lost response may have held registrations; start a new session.
                self._clear_session_state()
                consecutive_reconnects += 1
                if self._wait_for_reconnect(exc, consecutive_reconnects, _on_reconnect):
                    continue
                if received or not _is_outage(exc):
                    break
                raise
            consecutive_reconnects = 0
            received = True
            yield batch

    def close(self) -> None:
        """Close the transport and forget the session; the stream is then unusable."""
        self._closed = True
        self._clear_session_state()
        self._transport.close()

    def __enter__(self) -> QuoteStream:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
