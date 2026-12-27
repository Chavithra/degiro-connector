from __future__ import annotations

import json
from typing import Any

from degiro_connector.core.exceptions import SessionExpiredError
from degiro_connector.quotecast.models.message import (
    Message,
    MessageNumeric,
    MessageRegistration,
    MessageText,
    MessageUnregistration,
)
from degiro_connector.quotecast.models.metric import Metric, MetricType
from degiro_connector.quotecast.models.ticker import Ticker


def _extract_pair(message_raw: dict[str, Any]) -> tuple[Any, Any]:
    val = message_raw.get("v")
    if not isinstance(val, list) or len(val) != 2:
        raise ValueError(f"Malformed message payload: {message_raw!r}")
    return val[0], val[1]


def _parse_registration_key(metric_name: str) -> tuple[str, MetricType]:
    if "." not in metric_name:
        raise ValueError(
            f"Malformed registration metric_name (expected '<vwd_id>.<MetricType>'): "
            f"{metric_name!r}"
        )
    product_id, raw_metric = metric_name.rsplit(sep=".", maxsplit=1)
    if not product_id:
        raise ValueError(f"Empty product_id in registration: {metric_name!r}")
    return product_id, MetricType(raw_metric)


class TickerToMetricList:
    """Parse raw Quotecast JSON batches into typed ``Metric`` objects.

    Supported VWD Quotecast message types:
    - ``a_req`` / ``a_rel``: register / unregister reference IDs
    - ``un`` / ``us``: numeric / string metric updates
    - ``h`` / ``ue``: heartbeat / end-of-update no-op frames
    - ``sr``: session reset (raises ``SessionExpiredError``)
    - ``d``: rejected subscription (raises ``ValueError``)
    """

    @staticmethod
    def from_ticker_to_message_list(ticker: Ticker) -> list[Message]:
        message_list_raw = json.loads(ticker.json_text)
        if not isinstance(message_list_raw, list):
            raise ValueError(
                f"Expected list of messages, got {type(message_list_raw).__name__}."
            )
        message_list: list[Message] = []

        for message_raw in message_list_raw:
            if not isinstance(message_raw, dict) or "m" not in message_raw:
                raise ValueError(f"Malformed message: {message_raw!r}")
            msg_type = message_raw["m"]
            if msg_type == "sr":
                raise SessionExpiredError('A new Quotecast "session_id" is required.')
            if msg_type == "un":
                ref, val = _extract_pair(message_raw)
                message_list.append(MessageNumeric(reference=ref, value=val))
            elif msg_type == "us":
                ref, val = _extract_pair(message_raw)
                message_list.append(MessageText(reference=ref, value=val))
            elif msg_type == "a_req":
                metric_name, ref = _extract_pair(message_raw)
                if not isinstance(metric_name, str) or not isinstance(ref, int):
                    raise ValueError(f"Malformed registration: {message_raw!r}")
                message_list.append(
                    MessageRegistration(metric_name=metric_name, reference=ref)
                )
            elif msg_type == "a_rel":
                metric_name, ref = _extract_pair(message_raw)
                if not isinstance(metric_name, str) or not isinstance(ref, int):
                    raise ValueError(f"Malformed unregistration: {message_raw!r}")
                message_list.append(
                    MessageUnregistration(metric_name=metric_name, reference=ref)
                )
            elif msg_type in ("h", "ue"):
                pass
            elif msg_type == "d":
                raise ValueError(
                    "Subscription rejected, the `vwd_id` or `metric` might not exist."
                    f" - {message_raw}"
                )
            else:
                raise ValueError(f"Unknown metric message: {message_raw}")

        return message_list

    def __init__(
        self,
        reference_map: dict[int, tuple[str, MetricType]] | None = None,
    ) -> None:
        self._reference_map: dict[int, tuple[str, MetricType]] = (
            {} if reference_map is None else dict(reference_map)
        )

    def from_message_list_to_metric_list(
        self,
        message_list: list[Message],
    ) -> list[Metric]:
        working_map = dict(self._reference_map)
        metric_list: list[Metric] = []

        for message in message_list:
            if isinstance(message, MessageRegistration):
                working_map[message.reference] = _parse_registration_key(
                    message.metric_name
                )
            elif isinstance(message, MessageUnregistration):
                del working_map[message.reference]
            elif isinstance(message, (MessageNumeric, MessageText)):
                product_id, metric_type = working_map[message.reference]
                metric_list.append(
                    Metric(
                        product_id=product_id,
                        metric_type=metric_type,
                        value=message.value,
                    )
                )

        # Commit reference map atomically only after the entire batch validates.
        self._reference_map = working_map
        return metric_list

    def parse(self, ticker: Ticker) -> list[Metric]:
        message_list = self.from_ticker_to_message_list(ticker=ticker)
        return self.from_message_list_to_metric_list(message_list=message_list)
