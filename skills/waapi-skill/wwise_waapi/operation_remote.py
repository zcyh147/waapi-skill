"""Bind the remote connection prestate and distinguish observed and unresolved target identity."""

from __future__ import annotations

from typing import Any, Mapping

from .builders.common import SemanticValidationError
from .operation_contracts import OperationContractError, OperationRequest, ReadCall
from .operation_verification import VerificationResult
from .remote_transition import STATUS_URI as REMOTE_GET_CONNECTION_STATUS_URI
from .runtime_inspection_business_contracts import REMOTE_CONNECT_URI


REMOTE_DISCONNECT_URI = "ak.wwise.core.remote.disconnect"


def connection_plan(common, api, version, args, strategy) -> dict[str, Any]:
    from .remote_transition import remote_target
    return {
        "kind": "remote-connection-state",
        **common,
        "strategy": "operation_specific_readback",
        "base_result_strategy": strategy,
        "expected_connected": api == REMOTE_CONNECT_URI,
        **({"expected_target": remote_target(version, args)} if api == REMOTE_CONNECT_URI else {}),
    }


def prepare(*, metadata, request: OperationRequest, read: ReadCall) -> None:
    from .remote_transition import remote_connection_snapshot
    try:
        metadata["remote_connection_before"] = remote_connection_snapshot(request.version, read)
    except (ValueError, SemanticValidationError) as exc:
        raise OperationContractError("INVALID_REMOTE_CONNECTION_OBSERVATION", str(exc)) from exc


def guard(*, prepared, version: str, read_call: ReadCall, readbacks) -> None:
    from .remote_transition import remote_connection_snapshot
    before = prepared.get("pre_state", {}).get("remote_connection_before")
    try:
        current = remote_connection_snapshot(version, read_call)
    except (ValueError, SemanticValidationError) as exc:
        raise OperationContractError("INVALID_REMOTE_CONNECTION_OBSERVATION", str(exc)) from exc
    readbacks.append({"uri": REMOTE_GET_CONNECTION_STATUS_URI, "args": {}, "options": {}, "result": current})
    if not isinstance(before, Mapping) or dict(before) != current:
        raise OperationContractError("STALE_REMOTE_CONNECTION", "Remote connection changed after Preview; inspect and preview again.",
            details={"expected": before, "actual": current, "remote_mutation_dispatched": False})


def verify(*, plan, readbacks, check, check_result_schema, verified_readback) -> tuple[str, str, bool]:
    success_status = "verified"
    verification_strength = "operation_specific_readback"
    business_state_verified = True
    uri = plan.get("uri")
    version = plan.get("version")
    expected_connected = plan.get("expected_connected")
    if (
        uri not in {REMOTE_CONNECT_URI, REMOTE_DISCONNECT_URI}
        or not isinstance(version, str)
        or not isinstance(expected_connected, bool)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Remote connection verification lacks a valid uri/version/postcondition.",
        )
    check_result_schema(str(uri), version)
    status = verified_readback(REMOTE_GET_CONNECTION_STATUS_URI, {}, version=version)
    actual_connected = status.get("isConnected")
    check(
        "remote connection state matches the requested postcondition",
        isinstance(actual_connected, bool) and actual_connected is expected_connected,
        {"expected": expected_connected, "actual": actual_connected, "status": status.get("status")},
    )
    if expected_connected:
        from .remote_transition import DISCOVERY_URI, needs_remote_discovery, observe_remote_target
        target = plan.get("expected_target")
        if not isinstance(target, Mapping) or not isinstance(target.get("host"), str):
            raise OperationContractError("INVALID_PREVIEW", "Remote verification lacks the exact requested target.")
        discovery = (verified_readback(DISCOVERY_URI, {}, version=version)
            if actual_connected is True and isinstance(status.get("console"), Mapping) and needs_remote_discovery(target) else None)
        observation = observe_remote_target(target, status, discovery=discovery)
        readbacks.append({"kind": "remote-target-observation", **observation})
        for observed_check in observation["checks"]:
            check(f"remote target {observed_check['field']} matches the requested identity", observed_check["passed"], observed_check)
        if observation["unresolved"]:
            business_state_verified = False
            success_status = "result_schema_checked"
            verification_strength = "partial_remote_target_observation"
    return success_status, verification_strength, business_state_verified


def unverified_outcome(outcome) -> VerificationResult:
    message = ("The requested remote target did not match independent observations; do not replay the executed transition."
        if outcome.status == "verification_failed" else
        "Connection state was observed; the exact requested remote target remains explicitly unresolved. Do not replay the executed transition.")
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
        outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified)
