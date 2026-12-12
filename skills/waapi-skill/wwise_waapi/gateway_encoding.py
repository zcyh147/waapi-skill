"""Measure live results with the same strict, insertion-ordered JSON encoder used on stdout."""

from __future__ import annotations

import json
from typing import Any, Mapping

from .gateway_contracts import (
    GATEWAY_RESULT_CEILING_PROVENANCE,
    GATEWAY_RESULT_CONTRACT,
    MAX_GATEWAY_RESULT_JSON_BYTES,
)
from .recovery import PREWRITE_GUARD_REJECTION


def _failure_indicators(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Retain only fixed facts from the failed envelope, never exception text."""
    facts: dict[str, Any] = {}
    for row in (payload, payload.get("call"), payload.get("dispatch_result")):
        if not isinstance(row, Mapping):
            continue
        if row.get("error_code") == "TIMEOUT":
            facts["original_error_code"] = "TIMEOUT"
        details = row.get("details")
        if isinstance(details, Mapping):
            if details.get("cleanup_failure") is not None:
                facts["cleanup_failure"] = True
            if details.get("cleanup_pending") is True:
                facts["cleanup_pending"] = True
        for key in ("cleanup", "transport_cleanup"):
            cleanup = row.get(key)
            status = cleanup.get("status") if isinstance(cleanup, Mapping) else cleanup
            if status in ("cleanup_failed", "failed", "unsubscribe_failed"):
                facts["cleanup_failure"] = True
            if status in ("pending", "cleanup_unproven", "unknown"):
                facts["cleanup_pending"] = True
    recovery = payload.get("recovery")
    if isinstance(recovery, Mapping) and recovery.get("stage") == "unknown_write_outcome":
        facts["project_write_outcome"] = "unknown"
    return facts


def constrain_live_gateway_result(
    exit_code: int,
    payload: dict[str, Any],
    *,
    limit_bytes: int = MAX_GATEWAY_RESULT_JSON_BYTES,
) -> tuple[int, dict[str, Any]]:
    """Bound the complete live gateway document, including its outer envelope."""

    probe = probe_gateway_json_document_size(payload, limit_bytes)
    if probe == "ok":
        return exit_code, payload
    error_code = "RESULT_TOO_LARGE" if probe == "too_large" else "RESULT_NOT_JSON"
    reason = (
        "The final live gateway result exceeded the public JSON size limit"
        if probe == "too_large"
        else "The final live gateway result is not a strict JSON document"
    )
    details: dict[str, Any] = {
        "provenance": GATEWAY_RESULT_CEILING_PROVENANCE,
        "original_ok": payload.get("ok") is True,
        "original_status": bounded_gateway_label(payload.get("status"), 80),
        **_failure_indicators(payload),
    }
    if probe == "too_large":
        details.update(
            {
                "limit_bytes": limit_bytes,
                "observed_at_least_bytes": limit_bytes + 1,
            }
        )
    result: dict[str, Any] = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": False,
        "status": "error",
        "command": bounded_gateway_label(payload.get("command"), 80),
        "error_code": error_code,
        "message": reason,
        "details": details,
    }
    session_context = payload.get("session_context")
    if isinstance(session_context, Mapping):
        result["session_context"] = dict(session_context)
    for key, maximum in (
        ("detected_version", 32),
        ("transaction_id", 128),
        ("state", 80),
        ("artifact_hash", 128),
    ):
        value = bounded_gateway_label(payload.get(key), maximum)
        if value is not None:
            result[key] = value
    for key in ("executed", "verified", "automatic_retry"):
        if isinstance(payload.get(key), bool):
            result[key] = payload[key]
    recovery = payload.get("recovery")
    if (payload.get("write_dispatch") == PREWRITE_GUARD_REJECTION
            and isinstance(recovery, Mapping)
            and recovery.get("stage") == "pre_dispatch_rejection"
            and gateway_json_document_size(recovery) <= 4096):
        # Keep bounded proof that this rejection preceded any write, even when
        # bulky guard diagnostics must be replaced by a result-ceiling error.
        result["write_dispatch"] = dict(PREWRITE_GUARD_REJECTION)
        result["recovery"] = dict(recovery)
    return 2, result


def probe_gateway_json_document_size(value: Any, limit_bytes: int) -> str:
    """Return ok/too_large/not_json for the exact terminal stdout document."""

    try:
        observed = gateway_json_document_size(value, stop_after_bytes=limit_bytes)
    except (RecursionError, TypeError, UnicodeEncodeError, ValueError):
        return "not_json"
    return "too_large" if observed > limit_bytes else "ok"


def gateway_json_document_size(
    value: Any,
    *,
    stop_after_bytes: int | None = None,
) -> int:
    """Return the exact UTF-8 byte size printed by :func:`main`.

    The optional early ceiling keeps hostile or malformed nested values from
    forcing an unbounded sizing pass.  Returning ``ceiling + 1`` is sufficient
    for every caller that supplied a ceiling.
    """

    encoder = gateway_stdout_json_encoder(value)
    observed = 0
    for chunk in encoder.iterencode(value):
        observed += len(chunk.encode("utf-8"))
        if stop_after_bytes is not None and observed > stop_after_bytes:
            return stop_after_bytes + 1
    return observed + 1  # print() appends one newline


def gateway_stdout_json_encoder(value: Any | None = None) -> json.JSONEncoder:
    """Build the strict, insertion-ordered encoder used for gateway stdout.

    Schema-discovery payloads use compact JSON to reduce output size. Other
    gateway documents retain the existing pretty representation.
    """

    options: dict[str, Any] = {
        "ensure_ascii": False,
        "sort_keys": False,
        "allow_nan": False,
        "check_circular": True,
    }
    if (
        isinstance(value, Mapping)
        and value.get("command")
        in {
            "operations",
            "operation-schema",
            "query-schema",
            "topic-schema",
            "request-map-container",
            "request-array-item",
        }
    ):
        options["separators"] = (",", ":")
    else:
        options["indent"] = 2
    return json.JSONEncoder(**options)


def bounded_gateway_label(value: Any, maximum_bytes: int) -> str | None:
    if not isinstance(value, str) or len(value) > maximum_bytes:
        return None
    try:
        return value if len(value.encode("utf-8")) <= maximum_bytes else None
    except UnicodeEncodeError:
        return None
