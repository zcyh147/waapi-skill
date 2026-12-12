"""Close a live transport without discarding the primary outcome or cancellation evidence."""

from __future__ import annotations

import argparse
from typing import Any

from .dispatcher import SUBSCRIPTION_CLEANUP_DETAILS_KEY, SUBSCRIPTION_CLEANUP_FAILED
from .gateway_contracts import (
    GATEWAY_DEADLINE_PROVENANCE,
    GATEWAY_RESULT_CONTRACT,
    SUBSCRIPTION_CLEANUP_AFTER_RETRY,
    TOPIC_STREAM_RECORD_CONTRACT,
)
from .gateway_errors import GatewayTimeoutError, cleanup_failure_evidence
from .gateway_topic_input import subscription_timeout
from .gateway_topic_stream import TopicStreamCancelled
from .gateway_transport import GatewayConnection, GatewayTransport


def cancel_live_command(
    args: argparse.Namespace,
    connection: GatewayConnection,
    transport: GatewayTransport,
    cancellation: KeyboardInterrupt,
) -> dict[str, Any]:
    """Keep subscription and transport cleanup evidence separate on cancellation."""

    cancellation_cleanup: dict[str, Any]
    try:
        transport.close()
    except BaseException as cleanup_exc:  # noqa: BLE001 - cancellation must report cleanup truthfully
        cancellation_cleanup = {
            "status": "cleanup_failed",
            "failure": cleanup_failure_evidence(cleanup_exc),
        }
    else:
        cancellation_cleanup = {"status": "transport_closed"}
    cancelled_payload: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "cancelled",
        "command": args.command,
        "error_code": "CANCELLED",
        "message": (
            "Gateway command was cancelled; transport cleanup was attempted."
        ),
        "cleanup": cancellation_cleanup,
    }
    if args.command in {"wait-topic", "stream-topic"}:
        cancelled_payload.update({
            "topic": args.api,
            "subscription_timeout": subscription_timeout(args, connection),
        })
    if isinstance(cancellation, TopicStreamCancelled):
        cancelled_payload.update(
            {
                "contract": TOPIC_STREAM_RECORD_CONTRACT,
                "record_type": "terminal",
                "topic_contract_digest": args.topic_contract_digest,
                "match": dict(args.typed_topic_input.match) or None,
                "event_count": cancellation.event_count,
                "elapsed_seconds": cancellation.elapsed_seconds,
                "cleanup": cancellation.cleanup,
                "transport_cleanup": cancellation_cleanup,
            }
        )
        if cancellation.cleanup_failure is not None:
            cancelled_payload["details"] = {
                "cleanup_failure": cancellation.cleanup_failure,
            }
    return cancelled_payload


def close_after_error(
    transport: GatewayTransport, primary_exc: Exception,
) -> BaseException | None:
    """Report a secondary close failure without masking the primary exception."""

    try:
        transport.close()
        if isinstance(primary_exc, GatewayTimeoutError):
            primary_exc.cleanup_pending = False
    except BaseException as cleanup_exc:  # noqa: BLE001 - cleanup never masks the primary error
        if isinstance(primary_exc, GatewayTimeoutError):
            primary_exc.mark_cleanup_pending(
                abort_requested=isinstance(cleanup_exc, GatewayTimeoutError)
                and cleanup_exc.abort_requested
            )
        return cleanup_exc
    return None


def close_after_result(
    transport: GatewayTransport, payload: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    """Return the original business result and whether transport cleanup failed."""

    try:
        transport.close()
    except BaseException as exc:  # noqa: BLE001 - preserve completed business facts
        return _attach_cleanup_failure(payload, exc), True
    _finalize_timeout_cleanup(payload)
    _finalize_subscription_cleanup_after_close(payload)
    return payload, False


def _attach_cleanup_failure(payload: dict[str, Any], exc: BaseException) -> dict[str, Any]:
    """Preserve one completed business result and append bounded close evidence."""

    result = dict(payload)
    current_details = result.get("details")
    details = current_details.copy() if type(current_details) is dict else {}
    details["cleanup_failure"] = cleanup_failure_evidence(exc)
    result["details"] = details
    return result


def _finalize_timeout_cleanup(value: Any) -> None:
    """Mark copied timeout evidence complete after transport.close succeeds."""

    if isinstance(value, dict):
        details = value.get("details")
        if (
            value.get("error_code") == "TIMEOUT"
            and isinstance(details, dict)
            and details.get("provenance") == GATEWAY_DEADLINE_PROVENANCE
        ):
            details["cleanup_pending"] = False
        for item in value.values():
            _finalize_timeout_cleanup(item)
    elif isinstance(value, list):
        for item in value:
            _finalize_timeout_cleanup(item)


def _finalize_subscription_cleanup_after_close(value: Any) -> None:
    """Record that transport close explicitly cleaned a previously retained token."""

    if isinstance(value, dict):
        if value.get("cleanup") == SUBSCRIPTION_CLEANUP_FAILED:
            value["cleanup"] = SUBSCRIPTION_CLEANUP_AFTER_RETRY
        details = value.get("details")
        cleanup = (
            details.get(SUBSCRIPTION_CLEANUP_DETAILS_KEY)
            if isinstance(details, dict)
            else None
        )
        if (
            isinstance(cleanup, dict)
            and cleanup.get("status") == SUBSCRIPTION_CLEANUP_FAILED
        ):
            cleanup["status"] = SUBSCRIPTION_CLEANUP_AFTER_RETRY
        for item in value.values():
            _finalize_subscription_cleanup_after_close(item)
    elif isinstance(value, list):
        for item in value:
            _finalize_subscription_cleanup_after_close(item)
