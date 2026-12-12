"""Count-bounded Topic streams with immediate validated records and terminal evidence."""

from __future__ import annotations

import argparse
import json
import math
import time
from typing import Any, Callable, Mapping

from .dispatcher import (
    SUBSCRIPTION_CLEANUP_FAILED,
    SUBSCRIPTION_CLEANUP_UNSUBSCRIBED,
    WwiseDispatcher,
)
from .gateway_connection import attach_gateway_session_context
from .gateway_contracts import (
    DEFAULT_TIMEOUT,
    GET_INFO_URI,
    MAX_GATEWAY_RESULT_JSON_BYTES,
    TOPIC_STREAM_DEFAULT_IDLE_SECONDS,
    TOPIC_STREAM_RECORD_CONTRACT,
)
from .gateway_encoding import probe_gateway_json_document_size
from .gateway_errors import (
    GatewayInputError,
    GatewayResultShapeError,
    cleanup_failure_evidence,
    normalize_gateway_exception,
    require_mapping,
)
from .gateway_topic_input import (
    PreparedTopic,
    SOUNDBANK_GENERATED_TOPIC_URI,
    prepare_topic,
    reserved_topic_wait_timeout,
)
from .gateway_transport import GatewayConnection
from .subscriptions import DEFAULT_LISTENER_QUEUE_SIZE, SubscriptionManager, payload_matches
from .versions import version_key_from_get_info


TOPIC_STREAM_EVENT_OUTPUT_LIMIT_BYTES = MAX_GATEWAY_RESULT_JSON_BYTES
TOPIC_STREAM_TOTAL_OUTPUT_LIMIT_BYTES = (
    TOPIC_STREAM_EVENT_OUTPUT_LIMIT_BYTES + MAX_GATEWAY_RESULT_JSON_BYTES
)
TOPIC_STREAM_POLL_SECONDS = 0.05
TOPIC_STREAM_HEALTH_INTERVAL_SECONDS = 5.0


class TopicStreamCancelled(KeyboardInterrupt):
    """Cancellation carrying the already-attempted subscription cleanup."""

    def __init__(
        self,
        *,
        event_count: int,
        elapsed_seconds: float,
        cleanup: str,
        cleanup_failure: Mapping[str, Any] | None,
    ) -> None:
        super().__init__("topic stream cancelled")
        self.event_count = event_count
        self.elapsed_seconds = elapsed_seconds
        self.cleanup = cleanup
        self.cleanup_failure = (
            dict(cleanup_failure) if cleanup_failure is not None else None
        )


def dispatch_topic_stream(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    stream_sink: Callable[[Mapping[str, Any]], None] | None,
) -> dict[str, Any]:
    """Keep one reviewed topic subscription open and publish events immediately."""

    prepared = prepare_topic(
        args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher, common=common,
    )
    if not isinstance(prepared, PreparedTopic):
        return prepared
    match = prepared.match
    result_limit_bytes = prepared.result_limit_bytes
    manager = SubscriptionManager(dispatcher.client)  # type: ignore[arg-type]
    event_stream = manager.open_stream(
        args.api,
        options=prepared.options,
        queue_size=DEFAULT_LISTENER_QUEUE_SIZE,
        max_event_bytes=result_limit_bytes,
    )
    stream_started_at = time.monotonic()
    idle_seconds = (
        None if args.no_idle_timeout
        else args.idle_timeout if args.idle_timeout is not None
        else TOPIC_STREAM_DEFAULT_IDLE_SECONDS if args.timeout is None
        else None
    )
    idle_policy = {
        "seconds": idle_seconds,
        "source": (
            "explicit_disabled" if args.no_idle_timeout
            else "explicit" if args.idle_timeout is not None
            else "default_count_monitor" if args.timeout is None
            else "explicit_total_duration"
        ),
    }
    unbounded_timeout = math.isinf(connection.timeout)
    timeout_policy = {
        "mode": "unbounded" if unbounded_timeout else "finite",
        "seconds": None if unbounded_timeout else connection.timeout,
        "source": (
            "default_continuous"
            if args.timeout is None
            else "explicit"
        ),
    }
    stream_common = {
        **dict(common),
        "contract": TOPIC_STREAM_RECORD_CONTRACT,
        "command": "stream-topic",
        "topic": args.api,
        "topic_contract_digest": args.topic_contract_digest,
        "match": match or None,
        "subscription_timeout": timeout_policy,
        "idle_timeout": idle_policy,
    }
    started_record = attach_gateway_session_context(
        {
            **stream_common,
            "record_type": "started",
            "ok": True,
            "status": "streaming",
            "buffer_limit_events": DEFAULT_LISTENER_QUEUE_SIZE,
            "event_count_limit": args.event_count,
            "event_result_limit_bytes": result_limit_bytes,
            "event_records_output_limit_bytes": (
                TOPIC_STREAM_EVENT_OUTPUT_LIMIT_BYTES
            ),
            "total_output_limit_bytes": TOPIC_STREAM_TOTAL_OUTPUT_LIMIT_BYTES,
        },
        args=args,
        env=env,
    )

    event_count = 0
    agent_events: list[dict[str, Any]] = []
    primary_error: Exception | None = None
    cleanup_status = "unknown"
    cleanup_failure: dict[str, Any] | None = None
    streamed_output_bytes = 0
    completion_reason = "duration_elapsed"
    try:
        streamed_output_bytes += emit_topic_stream_record(
            started_record,
            sink=stream_sink,
            limit_bytes=MAX_GATEWAY_RESULT_JSON_BYTES,
            cumulative_bytes=streamed_output_bytes,
            cumulative_limit_bytes=TOPIC_STREAM_EVENT_OUTPUT_LIMIT_BYTES,
        )
        collection_timeout = (
            math.inf
            if unbounded_timeout
            else reserved_topic_wait_timeout(connection)
        )
        collection_expires_at = (
            math.inf
            if math.isinf(collection_timeout)
            else time.monotonic() + collection_timeout
        )
        next_health_at = (
            time.monotonic() + TOPIC_STREAM_HEALTH_INTERVAL_SECONDS
        )
        idle_expires_at = (
            math.inf if idle_seconds is None else time.monotonic() + idle_seconds
        )
        while True:
            now = time.monotonic()
            remaining = collection_expires_at - now
            if remaining <= 0:
                break
            idle_remaining = idle_expires_at - now
            if idle_remaining <= 0:
                completion_reason = "idle_timeout"
                break
            if now >= next_health_at:
                require_topic_stream_health(
                    dispatcher,
                    expected_version=detected_version,
                )
                next_health_at = (
                    time.monotonic() + TOPIC_STREAM_HEALTH_INTERVAL_SECONDS
                )
                continue
            event = event_stream.poll(
                min(
                    TOPIC_STREAM_POLL_SECONDS,
                    max(0.0, next_health_at - now),
                    remaining,
                    idle_remaining,
                )
            )
            if event is None:
                continue
            payload_probe = probe_gateway_json_document_size(
                event.payload,
                result_limit_bytes,
            )
            if payload_probe != "ok":
                raise GatewayResultShapeError(
                    "stream-topic event exceeded its reflected JSON result boundary.",
                    details={
                        "topic": args.api,
                        "limit_bytes": result_limit_bytes,
                        "reason": payload_probe,
                    },
                    error_code=(
                        "RESULT_TOO_LARGE"
                        if payload_probe == "too_large"
                        else "RESULT_NOT_JSON"
                    ),
                )
            validation = prepared.validate_event(event.payload)
            if match and not payload_matches(event.payload, match):
                continue
            if idle_seconds is not None:
                idle_expires_at = time.monotonic() + idle_seconds
            sequence = event_count + 1
            streamed_output_bytes += emit_topic_stream_record(
                {
                    "contract": TOPIC_STREAM_RECORD_CONTRACT,
                    "record_type": "event",
                    "sequence": sequence,
                    "topic": args.api,
                    "event": event.payload,
                    "event_validation": validation.as_dict(),
                },
                sink=stream_sink,
                limit_bytes=result_limit_bytes,
                cumulative_bytes=streamed_output_bytes,
                cumulative_limit_bytes=TOPIC_STREAM_EVENT_OUTPUT_LIMIT_BYTES,
            )
            if (
                args.api == SOUNDBANK_GENERATED_TOPIC_URI
                and args.include_object_identity
            ):
                agent_events.append(dict(event.payload))
            event_count = sequence
            if event_count >= args.event_count:
                completion_reason = "event_count_reached"
                break
    except KeyboardInterrupt as cancellation:
        try:
            cleanup_succeeded = event_stream.close()
        except BaseException as cleanup_exc:  # noqa: BLE001 - cancellation preserves cleanup truth
            cleanup_status = SUBSCRIPTION_CLEANUP_FAILED
            cleanup_failure = cleanup_failure_evidence(cleanup_exc)
        else:
            cleanup_status = (
                SUBSCRIPTION_CLEANUP_UNSUBSCRIBED
                if cleanup_succeeded
                else SUBSCRIPTION_CLEANUP_FAILED
            )
            if not cleanup_succeeded:
                cleanup_failure = {
                    "error_code": "SUBSCRIPTION_CLEANUP_FAILED",
                    "message": "Subscription cleanup returned false and remains active",
                    "details": {"reason": "unsubscribe_returned_false"},
                }
        raise TopicStreamCancelled(
            event_count=event_count,
            elapsed_seconds=max(0.0, time.monotonic() - stream_started_at),
            cleanup=cleanup_status,
            cleanup_failure=cleanup_failure,
        ) from cancellation
    except Exception as exc:  # noqa: BLE001 - terminal record preserves the structured error
        primary_error = exc

    try:
        cleanup_succeeded = event_stream.close()
    except Exception as exc:  # noqa: BLE001 - cleanup is reported separately
        cleanup_status = SUBSCRIPTION_CLEANUP_FAILED
        cleanup_failure = cleanup_failure_evidence(exc)
    else:
        cleanup_status = (
            SUBSCRIPTION_CLEANUP_UNSUBSCRIBED
            if cleanup_succeeded
            else SUBSCRIPTION_CLEANUP_FAILED
        )
        if not cleanup_succeeded:
            cleanup_failure = {
                "error_code": "SUBSCRIPTION_CLEANUP_FAILED",
                "message": "Subscription cleanup returned false and remains active",
                "details": {"reason": "unsubscribe_returned_false"},
            }

    terminal: dict[str, Any] = {
        **stream_common,
        "record_type": "terminal",
        "event_count": event_count,
        "requested_event_count": args.event_count,
        "event_count_reached": event_count >= args.event_count,
        "elapsed_seconds": max(0.0, time.monotonic() - stream_started_at),
        "cleanup": cleanup_status,
        "monitoring_outcome": {
            "subscription_established": True,
            "requested_event_count": args.event_count,
            "event_count": event_count,
            "target_completed": event_count >= args.event_count and primary_error is None and cleanup_failure is None,
            "termination": "error" if primary_error is not None or cleanup_failure is not None else completion_reason,
        },
    }
    if primary_error is not None:
        normalized = normalize_gateway_exception(primary_error)
        terminal.update(
            {
                "ok": False,
                "status": "error",
                "error_code": normalized["error_code"],
                "message": normalized["message"],
                "details": normalized.get("details"),
            }
        )
        if cleanup_failure is not None:
            details = (
                dict(terminal["details"])
                if isinstance(terminal.get("details"), Mapping)
                else {}
            )
            details["cleanup_failure"] = cleanup_failure
            terminal["details"] = details
        return terminal
    if cleanup_failure is not None:
        terminal.update(
            {
                "ok": False,
                "status": "error",
                "error_code": "SUBSCRIPTION_CLEANUP_FAILED",
                "message": "Persistent topic stream ended but cleanup did not explicitly succeed.",
                "details": {"cleanup_failure": cleanup_failure},
            }
        )
        return terminal
    terminal.update(
        {
            "ok": True,
            "status": "completed" if completion_reason == "event_count_reached" else "stopped",
            "completion_reason": completion_reason,
        }
    )
    if args.api == SOUNDBANK_GENERATED_TOPIC_URI and args.include_object_identity:
        terminal["agent_result"] = {
            "contract": "waapi-skill.topic-stream-agent-result/v1",
            "event_count": event_count,
            "events": agent_events,
        }
    return terminal


def require_topic_stream_health(
    dispatcher: WwiseDispatcher,
    *,
    expected_version: str,
) -> None:
    """Boundedly detect a lost or replaced WAAPI connection during a long stream."""

    call_with_timeout = getattr(dispatcher.client, "call_with_timeout", None)
    if not callable(call_with_timeout):
        raise GatewayInputError(
            "stream-topic transport does not expose the required bounded health check."
        )
    response = call_with_timeout(
        GET_INFO_URI,
        timeout=DEFAULT_TIMEOUT,
        phase="stream-topic health check",
    )
    actual_version = version_key_from_get_info(
        require_mapping(response, "stream-topic health getInfo response")
    )
    if actual_version != expected_version:
        raise GatewayInputError(
            "The WAAPI host version changed during stream-topic: "
            f"expected {expected_version}, got {actual_version}."
        )


def topic_stream_stdout_json_encoder() -> json.JSONEncoder:
    """Build the compact strict encoder used for each flushed stream record."""

    return json.JSONEncoder(
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=False,
        allow_nan=False,
        check_circular=True,
    )


def emit_topic_stream_record(
    record: Mapping[str, Any],
    *,
    sink: Callable[[Mapping[str, Any]], None] | None,
    limit_bytes: int,
    cumulative_bytes: int = 0,
    cumulative_limit_bytes: int | None = None,
) -> int:
    """Validate one compact stream record's size before exposing it."""

    encoder = topic_stream_stdout_json_encoder()
    observed = 1  # stdout adds one newline
    try:
        for chunk in encoder.iterencode(record):
            observed += len(chunk.encode("utf-8"))
            if observed > limit_bytes:
                raise GatewayResultShapeError(
                    "stream-topic record exceeded its JSON output boundary.",
                    details={
                        "limit_bytes": limit_bytes,
                        "observed_at_least_bytes": limit_bytes + 1,
                    },
                    error_code="RESULT_TOO_LARGE",
                )
            if (
                cumulative_limit_bytes is not None
                and cumulative_bytes + observed > cumulative_limit_bytes
            ):
                raise GatewayResultShapeError(
                    "stream-topic cumulative event output exceeded its JSON boundary.",
                    details={
                        "limit_bytes": cumulative_limit_bytes,
                        "observed_at_least_bytes": cumulative_limit_bytes + 1,
                    },
                    error_code="RESULT_TOO_LARGE",
                )
    except GatewayResultShapeError:
        raise
    except (RecursionError, TypeError, UnicodeEncodeError, ValueError) as exc:
        raise GatewayResultShapeError(
            "stream-topic record is not a strict JSON document.",
            details={"record_type": record.get("record_type")},
            error_code="RESULT_NOT_JSON",
        ) from exc
    if sink is not None:
        sink(record)
    return observed


def mark_stream_terminal(enriched: dict[str, Any]) -> None:
    """Tag every stream result, including failures before subscription."""

    gateway_contract = enriched.get("contract")
    enriched["contract"] = TOPIC_STREAM_RECORD_CONTRACT
    enriched["record_type"] = "terminal"
    if (
        isinstance(gateway_contract, str)
        and gateway_contract != TOPIC_STREAM_RECORD_CONTRACT
    ):
        enriched["gateway_result_contract"] = gateway_contract


def require_stream_sink(stream_sink: Callable[[Mapping[str, Any]], None] | None) -> None:
    if stream_sink is None:
        raise GatewayInputError(
            "stream-topic requires a live record sink; use the gateway CLI "
            "entry point so every streamed record remains observable."
        )
