"""Bounded Topic waits and exact dispatcher envelope validation."""

from __future__ import annotations

import argparse
import math
from typing import Any, Mapping

from . import gateway_dispatch
from .dispatcher import (
    SUBSCRIPTION_CLEANUP_DETAILS_KEY,
    SUBSCRIPTION_CLEANUP_FAILED,
    SUBSCRIPTION_CLEANUP_UNSUBSCRIBED,
    WwiseDispatcher,
)
from .gateway_contracts import SUBSCRIPTION_CLEANUP_AFTER_RETRY
from .gateway_errors import GatewayResultShapeError
from .gateway_response import dispatch_call_summary
from .gateway_topic_input import PreparedTopic, prepare_topic, reserved_topic_wait_timeout
from .gateway_transport import GatewayConnection


def topic_subscription_cleanup_status(result: Mapping[str, Any]) -> str:
    """Project only an explicit dispatcher cleanup fact; never infer from outcome."""

    details = result.get("details")
    cleanup = (
        details.get(SUBSCRIPTION_CLEANUP_DETAILS_KEY)
        if isinstance(details, Mapping)
        else None
    )
    status = cleanup.get("status") if isinstance(cleanup, Mapping) else None
    if status in {
        SUBSCRIPTION_CLEANUP_UNSUBSCRIBED,
        SUBSCRIPTION_CLEANUP_FAILED,
        SUBSCRIPTION_CLEANUP_AFTER_RETRY,
    }:
        return str(status)
    return "unknown"


def normalize_topic_event_result(
    result: Mapping[str, Any],
    *,
    expected_topic: str,
) -> Any:
    """Unwrap and validate the dispatcher's SubscriptionEvent envelope."""

    wrapper = result.get("result")
    if not isinstance(wrapper, Mapping) or set(wrapper) != {"topic", "payload", "args", "kwargs"}:
        raise GatewayResultShapeError(
            "wait-topic requires the exact dispatcher event envelope.",
            details={
                "expected_fields": ["topic", "payload", "args", "kwargs"],
                "actual_fields": sorted(str(key) for key in wrapper) if isinstance(wrapper, Mapping) else None,
            },
            error_code="INVALID_TOPIC_RESULT",
        )
    if wrapper.get("topic") != expected_topic:
        raise GatewayResultShapeError(
            "wait-topic dispatcher result changed the subscribed topic.",
            details={
                "expected_topic": expected_topic,
                "actual_topic": wrapper.get("topic"),
            },
            error_code="INVALID_TOPIC_RESULT",
        )
    event_args = wrapper.get("args")
    event_kwargs = wrapper.get("kwargs")
    if not isinstance(event_args, (list, tuple)) or not isinstance(event_kwargs, Mapping):
        raise GatewayResultShapeError(
            "wait-topic dispatcher event args/kwargs have invalid shapes.",
            details={
                "args_type": type(event_args).__name__,
                "kwargs_type": type(event_kwargs).__name__,
            },
            error_code="INVALID_TOPIC_RESULT",
        )
    expected_payload: Any
    if len(event_args) == 1:
        expected_payload = event_args[0]
    elif event_args:
        expected_payload = event_args
    else:
        expected_payload = event_kwargs
    payload = wrapper.get("payload")
    if payload != expected_payload:
        raise GatewayResultShapeError(
            "wait-topic dispatcher payload disagrees with its callback args/kwargs.",
            details={"topic": expected_topic},
            error_code="INVALID_TOPIC_RESULT",
        )
    return payload


def normalize_topic_events_result(
    result: Mapping[str, Any],
    *,
    expected_topic: str,
    expected_count: int,
) -> list[Any]:
    """Unwrap the dispatcher's exact bounded multi-event envelope."""

    wrapper = result.get("result")
    expected_fields = {"requested_event_count", "events"}
    if not isinstance(wrapper, Mapping) or set(wrapper) != expected_fields:
        raise GatewayResultShapeError(
            "wait-topic multi-event mode requires the exact dispatcher collection envelope.",
            details={
                "expected_fields": sorted(expected_fields),
                "actual_fields": sorted(str(key) for key in wrapper) if isinstance(wrapper, Mapping) else None,
            },
            error_code="INVALID_TOPIC_RESULT",
        )
    if wrapper.get("requested_event_count") != expected_count:
        raise GatewayResultShapeError(
            "wait-topic dispatcher result changed the requested event count.",
            details={
                "expected_count": expected_count,
                "actual_count": wrapper.get("requested_event_count"),
            },
            error_code="INVALID_TOPIC_RESULT",
        )
    event_wrappers = wrapper.get("events")
    if not isinstance(event_wrappers, list) or len(event_wrappers) != expected_count:
        raise GatewayResultShapeError(
            "wait-topic dispatcher result did not contain the requested number of events.",
            details={
                "expected_count": expected_count,
                "actual_count": len(event_wrappers) if isinstance(event_wrappers, list) else None,
            },
            error_code="INVALID_TOPIC_RESULT",
        )
    return [
        normalize_topic_event_result(
            {"result": event_wrapper},
            expected_topic=expected_topic,
        )
        for event_wrapper in event_wrappers
    ]


def dispatch_topic_wait(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Wait for the bounded count and report partial observations and unsubscribe truth."""

    prepared = prepare_topic(
        args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher, common=common,
    )
    if not isinstance(prepared, PreparedTopic):
        return prepared
    match = prepared.match
    result = gateway_dispatch.dispatch(
        dispatcher,
        args.api,
        connection=connection,
        version=detected_version,
        options=prepared.options,
        topic_match=match or None,
        topic_event_count=args.event_count,
        topic_event_validator=lambda event: prepared.validate_event(event).as_dict(),
        operation_timeout=reserved_topic_wait_timeout(connection),
        result_limit_bytes=prepared.result_limit_bytes,
    )
    unbounded_timeout = math.isinf(connection.timeout)
    payload: dict[str, Any] = {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **common,
        "topic": args.api,
        "topic_contract_digest": args.topic_contract_digest,
        "match": match or None,
        "subscription_timeout": {
            "mode": "unbounded" if unbounded_timeout else "finite",
            "seconds": None if unbounded_timeout else connection.timeout,
            "source": (
                "explicit_no_timeout"
                if unbounded_timeout
                else "explicit"
                if args.timeout is not None
                else "default"
            ),
        },
        "call": dispatch_call_summary(result),
    }
    cleanup = topic_subscription_cleanup_status(result)
    payload["monitoring_outcome"] = {
        "subscription_established": True if cleanup != "unknown" else None,
        "requested_event_count": args.event_count,
        "event_count": (
            args.event_count if result.get("ok")
            else (result.get("details") or {}).get("event_count")
        ),
        "target_completed": bool(result.get("ok")),
        "termination": (
            "event_count_reached" if result.get("ok")
            else "timeout" if result.get("error_code") == "TIMEOUT" else "error"
        ),
    }
    validations = result.get("topic_event_validations") if result.get("ok") else None
    if result.get("ok") and (not isinstance(validations, list) or len(validations) != args.event_count):
        raise GatewayResultShapeError("Dispatcher did not return the matched Topic validation reports.",
            details={"topic": args.api, "expected_count": args.event_count,
                "validation_count": len(validations) if isinstance(validations, list) else None,
                "validation_type": type(validations).__name__, "cleanup": cleanup},
            error_code="INVALID_TOPIC_RESULT")
    if args.event_count == 1:
        payload["event"] = normalize_topic_event_result(result, expected_topic=args.api) if result.get("ok") else None
        payload["event_validation"] = validations[0] if validations is not None else None
        payload["cleanup"] = cleanup
        return payload

    events = (
        normalize_topic_events_result(
            result,
            expected_topic=args.api,
            expected_count=args.event_count,
        )
        if result.get("ok")
        else None
    )
    payload["requested_event_count"] = args.event_count
    payload["event_count"] = len(events) if events is not None else None
    payload["events"] = events
    payload["event_validations"] = validations
    payload["cleanup"] = cleanup
    return payload
