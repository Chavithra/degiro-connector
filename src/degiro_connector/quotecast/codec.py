"""Pure sans-I/O protocol encoder/decoder for DEGIRO Quotecast and Chart payloads."""

from __future__ import annotations

import calendar
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
import json
import math
from typing import Any, Literal, NoReturn

from isodate import Duration, ISO8601Error, parse_datetime, parse_duration

from degiro_connector.core.exceptions import (
    DeGiroValidationError,
    SessionExpiredError,
)
from degiro_connector.core.http import (
    redact_cause,
    redact_secret,
    require_positive_int,
)
from degiro_connector.quotecast.models.metric import (
    MetricKey,
    MetricType,
    is_finite_number,
    is_strict_int,
    validate_finite_float,
    validate_vwd_id,
)
from degiro_connector.quotecast.models.stream import (
    NumericFrame,
    RegistrationFrame,
    RejectionFrame,
    TextFrame,
    UnregistrationFrame,
    WireFrame,
)

__all__ = [
    "UNREADABLE_PAYLOAD_ERRORS",
    "build_redacted_validation_error",
    "check_control_response",
    "decode_frames",
    "encode_control_data",
    "has_session_reset",
    "is_finite_number",
    "is_strict_int",
    "normalize_subscription_map",
    "parse_iso_datetime",
    "parse_registration_key",
    "parse_times_spec",
    "resolve_step_timestamp",
    "strip_jsonp",
    "validate_deadline",
    "validate_timeout",
    "validate_user_token",
]


# What parsing a malformed, oversized, or deeply nested payload can raise.
UNREADABLE_PAYLOAD_ERRORS = (ValueError, TypeError, OverflowError, RecursionError)


def build_redacted_validation_error(
    raw_data: str,
    cause: Exception,
    secret: str,
) -> DeGiroValidationError:
    """Rebuild *cause* even when *secret* is not visible in it; see ``redact_cause``."""
    if not secret:
        return DeGiroValidationError(raw_data=raw_data, cause=cause)

    def scrub(text: str) -> str:
        return redact_secret(text, secret)

    return DeGiroValidationError(
        raw_data=scrub(raw_data), cause=redact_cause(cause, scrub)
    )


def validate_user_token(user_token: int) -> int:
    return require_positive_int(user_token, name="user_token")


def validate_timeout(request_timeout: float) -> float:
    if not is_finite_number(request_timeout) or request_timeout <= 0:
        raise ValueError("request_timeout must be a finite positive number.")
    return float(request_timeout)


def validate_deadline(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    if not is_finite_number(deadline):
        raise ValueError("deadline must be a finite number or None.")
    return float(deadline)


def _reject_non_finite(token: str) -> NoReturn:
    raise ValueError(f"Non-finite numeric constant in JSON: {token!r}")


def _is_str(value: object) -> bool:
    return isinstance(value, str)


def normalize_subscription_map(
    request_map: Mapping[str, Sequence[MetricType]],
) -> dict[str, tuple[MetricType, ...]]:
    if not request_map:
        raise ValueError("Subscription map must not be empty.")
    normalized: dict[str, tuple[MetricType, ...]] = {}
    for vwd_id, metrics in request_map.items():
        validate_vwd_id(vwd_id)
        deduped = tuple(dict.fromkeys(metrics))
        if not deduped:
            raise ValueError(f"Metric list for {vwd_id!r} must not be empty.")
        for metric in deduped:
            if not isinstance(metric, MetricType):
                raise TypeError(
                    f"Subscription metrics must be MetricType, "
                    f"got {type(metric).__name__}."
                )
        normalized[vwd_id] = deduped
    return normalized


def encode_control_data(
    action: Literal["subscribe", "unsubscribe"],
    request_map: Mapping[str, Sequence[MetricType]],
) -> str:
    if action == "subscribe":
        command = "a_req"
    elif action == "unsubscribe":
        command = "a_rel"
    else:
        raise ValueError(
            f"action must be 'subscribe' or 'unsubscribe', got {action!r}."
        )
    normalized = normalize_subscription_map(request_map)
    parts = [
        f"{command}({vwd_id}.{metric_type.value});"
        for vwd_id, metrics in normalized.items()
        for metric_type in metrics
    ]
    return json.dumps({"controlData": "".join(parts)}, separators=(",", ":"))


def parse_registration_key(metric_name: str) -> MetricKey:
    if "." not in metric_name:
        raise ValueError(
            "Malformed registration metric_name (expected '<vwd_id>.<MetricType>'): "
            f"{metric_name!r}"
        )
    vwd_id, raw_metric = metric_name.rsplit(sep=".", maxsplit=1)
    return MetricKey(vwd_id=vwd_id, metric_type=MetricType(raw_metric))


def _extract_typed_pair(
    frame_raw: dict[str, Any],
    *,
    label: str,
    first_ok: Callable[[object], bool],
    second_ok: Callable[[object], bool],
) -> tuple[Any, Any]:
    val = frame_raw.get("v")
    if not isinstance(val, list) or len(val) != 2:
        raise ValueError(f"Malformed {label} payload: {frame_raw!r}")
    first, second = val[0], val[1]
    if not first_ok(first) or not second_ok(second):
        raise ValueError(f"Malformed {label}: {frame_raw!r}")
    return first, second


_FrameParser = Callable[[dict[str, Any]], WireFrame | None]


def _make_pair_frame_parser(
    *,
    label: str,
    first_ok: Callable[[object], bool],
    second_ok: Callable[[object], bool],
    build: Callable[[Any, Any], WireFrame],
) -> _FrameParser:
    def _parse(frame_raw: dict[str, Any]) -> WireFrame:
        first, second = _extract_typed_pair(
            frame_raw,
            label=label,
            first_ok=first_ok,
            second_ok=second_ok,
        )
        return build(first, second)

    return _parse


def _ignore_frame(frame_raw: dict[str, Any]) -> None:
    del frame_raw
    return None


def _parse_rejection(frame_raw: dict[str, Any]) -> RejectionFrame:
    val = frame_raw.get("v")
    name = val[0] if isinstance(val, list) and val else val
    key: MetricKey | None = None
    if isinstance(name, str):
        try:
            key = parse_registration_key(name)
        except ValueError:
            pass  # Reported through ``detail``; the payload format is undocumented.
    return RejectionFrame(key=key, detail=str(frame_raw))


_FRAME_PARSERS: dict[str, _FrameParser] = {
    "a_req": _make_pair_frame_parser(
        label="registration",
        first_ok=_is_str,
        second_ok=is_strict_int,
        build=lambda name, ref: RegistrationFrame(
            key=parse_registration_key(name),
            reference=ref,
        ),
    ),
    "a_rel": _make_pair_frame_parser(
        label="unregistration",
        first_ok=_is_str,
        second_ok=is_strict_int,
        build=lambda name, ref: UnregistrationFrame(
            key=parse_registration_key(name),
            reference=ref,
        ),
    ),
    "un": _make_pair_frame_parser(
        label="numeric frame",
        first_ok=is_strict_int,
        second_ok=is_finite_number,
        build=lambda ref, val: NumericFrame(reference=ref, value=float(val)),
    ),
    "us": _make_pair_frame_parser(
        label="text frame",
        first_ok=is_strict_int,
        second_ok=_is_str,
        build=lambda ref, val: TextFrame(reference=ref, value=val),
    ),
    "h": _ignore_frame,
    "ue": _ignore_frame,
    "d": _parse_rejection,
}


def _parse_raw_frame(frame_raw: object) -> WireFrame | None:
    if not isinstance(frame_raw, dict) or "m" not in frame_raw:
        raise ValueError(f"Malformed frame: {frame_raw!r}")
    tag = frame_raw["m"]
    parser = _FRAME_PARSERS.get(tag) if isinstance(tag, str) else None
    if parser is None:
        raise ValueError(f"Unknown Quotecast frame: {frame_raw!r}")
    return parser(frame_raw)


def has_session_reset(payload: object) -> bool:
    return isinstance(payload, list) and any(
        isinstance(item, dict) and item.get("m") == "sr" for item in payload
    )


def decode_frames(raw_text: str) -> list[WireFrame]:
    try:
        payload = json.loads(raw_text, parse_constant=_reject_non_finite)
        if not isinstance(payload, list):
            raise TypeError(f"Expected list of frames, got {type(payload).__name__}.")
        if has_session_reset(payload):
            raise SessionExpiredError('A new Quotecast "session_id" is required.')
        frames: list[WireFrame] = []
        for frame_raw in payload:
            parsed = _parse_raw_frame(frame_raw)
            if parsed is not None:
                frames.append(parsed)
        return frames
    except UNREADABLE_PAYLOAD_ERRORS as exc:
        raise DeGiroValidationError(raw_data=raw_text, cause=exc) from exc


def check_control_response(raw_text: str) -> None:
    """Accept an empty reply or a list of frames; anything else is an error page."""
    if not raw_text.strip():
        return
    try:
        payload = json.loads(raw_text)
        if not isinstance(payload, list):
            raise TypeError(f"Expected list of frames, got {type(payload).__name__}.")
    except UNREADABLE_PAYLOAD_ERRORS as exc:
        raise DeGiroValidationError(raw_data=raw_text, cause=exc) from exc
    if has_session_reset(payload):
        raise SessionExpiredError('A new Quotecast "session_id" is required.')


def parse_iso_datetime(raw: str) -> datetime:
    """Parse *raw*, keeping it naive when DEGIRO sent no UTC offset."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"Invalid ISO datetime string: {raw!r}.")
    normalized = raw.strip()
    if normalized.endswith("z"):
        normalized = f"{normalized[:-1]}Z"
    try:
        parsed: datetime = parse_datetime(normalized)
    except (ISO8601Error, ValueError) as exc:
        raise ValueError(f"Invalid ISO datetime string: {raw!r}.") from exc
    return parsed


def _is_positive_duration(duration: timedelta | Duration) -> bool:
    if isinstance(duration, timedelta):
        return duration > timedelta(0)
    months = duration.years * 12 + duration.months
    return bool(
        months >= 0
        and duration.tdelta >= timedelta(0)
        and (months > 0 or duration.tdelta > timedelta(0))
    )


def parse_times_spec(times: str) -> tuple[datetime, timedelta | Duration]:
    if "/" not in times:
        raise ValueError(
            "Malformed times specification (expected '<start>/<resolution>'): "
            f"{times!r}"
        )
    start_raw, resolution_raw = times.split(sep="/", maxsplit=1)
    resolution = parse_duration(resolution_raw.strip())
    if not _is_positive_duration(resolution):
        raise ValueError(f"Chart resolution must be positive: {times!r}")
    return parse_iso_datetime(start_raw), resolution


def _add_calendar_step(
    start: datetime,
    months: int,
    tdelta: timedelta,
    whole_step: int,
) -> datetime:
    total_months = (start.month - 1) + whole_step * months
    year = start.year + total_months // 12
    month = total_months % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day) + tdelta * whole_step


def resolve_step_timestamp(
    start: datetime,
    resolution: timedelta | Duration,
    step: int | float | None,
) -> datetime | None:
    if step is None:
        return None
    numeric_step = validate_finite_float(step, "step")
    if isinstance(resolution, timedelta):
        return start + resolution * numeric_step
    if resolution.years != int(resolution.years) or resolution.months != int(
        resolution.months
    ):
        raise ValueError(
            f"Fractional calendar durations are not supported: {resolution!r}."
        )
    months = int(resolution.months) + int(resolution.years) * 12
    whole = math.floor(numeric_step)
    frac = numeric_step - whole
    lo = _add_calendar_step(start, months, resolution.tdelta, whole)
    if frac == 0.0:
        return lo
    hi = _add_calendar_step(start, months, resolution.tdelta, whole + 1)
    return lo + (hi - lo) * frac


def strip_jsonp(raw_text: str, callback: str) -> dict[str, Any]:
    cb = callback.strip()
    if not cb:
        raise ValueError("JSONP callback must not be empty.")
    prefix = f"{cb}("
    try:
        stripped = raw_text.strip().rstrip(";").strip()
        if not stripped.startswith(prefix) or not stripped.endswith(")"):
            raise ValueError(f"Unexpected JSONP payload for callback {callback!r}.")
        payload = json.loads(
            stripped[len(prefix) : -1],
            parse_constant=_reject_non_finite,
        )
        if not isinstance(payload, dict):
            raise TypeError(f"Expected JSON object, got {type(payload).__name__}.")
        return payload
    except UNREADABLE_PAYLOAD_ERRORS as exc:
        raise DeGiroValidationError(raw_data=raw_text, cause=exc) from exc
