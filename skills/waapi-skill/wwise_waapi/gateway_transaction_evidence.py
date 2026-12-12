"""Exact transaction receipts, cleanup and bounded failure evidence."""

from __future__ import annotations

from typing import Any, Mapping

from .gateway_errors import GatewayInputError, normalize_gateway_exception
from .transaction_cleanup import transaction_cleanup_payload as _transaction_cleanup_payload
from .transactions import TransactionState, TransactionStore


def transaction_agent_result(
    *,
    request: Mapping[str, Any],
    transaction_id: str,
    artifact_hash: str,
    state: str,
    executed: bool,
    verified: bool | None = None,
    authorization: Mapping[str, Any] | None = None,
    cleanup: Mapping[str, Any] | None = None,
    next_command: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Project an immutable transaction artifact into the agent JSON contract.

    The request is the exact object loaded from the immutable preview artifact;
    callers must not reconstruct it from command arguments or verification
    evidence.  Only successful preview and successful terminal verification
    responses expose this projection.
    """

    operation = request.get("operation")
    if not isinstance(operation, str) or not operation:
        raise GatewayInputError("transaction request must contain a non-empty operation")
    result: dict[str, Any] = {
        "operation": operation,
        "transaction_id": transaction_id,
        "artifact_hash": artifact_hash,
        "state": state,
        "executed": executed,
        "request": request,
    }
    if verified is not None:
        result["verified"] = verified
    if authorization is not None:
        result["authorization"] = dict(authorization)
    if cleanup is not None:
        result["cleanup"] = dict(cleanup)
    if next_command is not None:
        # A preview mirrors the exact top-level continuation here so the final
        # machine-readable field also ends on the selected continuation.
        result["next_command"] = next_command
    if request.get("arguments", {}).get("voice_source_staging") is not None:
        from wwise_waapi.voice_source_staging import projection as stage_projection
        result.setdefault("business_result", {})["staged_completion"] = stage_projection(
            request["arguments"]["voice_source_staging"], verified=verified is True and state == "verified")
    return result


def transaction_cleanup_payload(
    prepared: Mapping[str, Any],
    *,
    phase: str,
    execution_result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Preserve the immutable cleanup spec and add an honest phase status."""

    payload = _transaction_cleanup_payload(
        prepared,
        phase=phase,
        execution_result=execution_result,
    )
    guard = prepared.get("pre_state", {}).get("voice_source_staging")
    if guard is not None:
        from wwise_waapi.voice_source_staging import projection as stage_projection
        payload["staged_completion"] = stage_projection(guard["record"])
    return payload


def verification_deferred_payload(
    common: Mapping[str, Any],
    *,
    transaction_id: str,
    state: str,
    exc: Exception,
    cleanup: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    structured = exc.as_dict() if hasattr(exc, "as_dict") and callable(exc.as_dict) else {}
    error_code = structured.get("error_code") if isinstance(structured, Mapping) else None
    details = structured.get("details") if isinstance(structured, Mapping) else None
    payload = {
        "ok": False,
        "status": "verification_deferred",
        **common,
        "transaction_id": transaction_id,
        "state": state,
        "error_code": error_code or type(exc).__name__,
        "message": str(exc),
        "details": details,
        "automatic_retry": False,
        "manual_verification_retry_allowed": True,
    }
    if cleanup is not None:
        payload["cleanup"] = dict(cleanup)
    return payload


def execution_success_persistence_failure_payload(
    common: Mapping[str, Any],
    *,
    store: TransactionStore,
    transaction_id: str,
    artifact_hash: str,
    prepared: Mapping[str, Any],
    dispatch_result: Mapping[str, Any],
    exc: BaseException,
) -> dict[str, Any]:
    """Preserve a completed mutation when its terminal journal write fails.

    Retrying a successful WAAPI mutation merely because the local completion
    record failed can duplicate work.  This response therefore keeps the
    execution and cleanup evidence, reports the best durable state we can read,
    and explicitly forbids automatic replay.
    """

    persistence_error = normalize_gateway_exception(exc)
    observed_state: str | None = None
    observation_error: dict[str, Any] | None = None
    try:
        observed_state = store.load(transaction_id).state.value
    except BaseException as state_exc:  # noqa: BLE001 - report, never mask, the primary write failure
        observation_error = normalize_gateway_exception(state_exc)
    details: dict[str, Any] = {
        "attempted_transition": TransactionState.EXECUTED_UNVERIFIED.value,
        "persistence_error": persistence_error,
        "durable_state_observed": observed_state is not None,
        "retry_warning": "The WAAPI call succeeded; replay could duplicate the mutation.",
    }
    if observed_state is not None:
        details["observed_durable_state"] = observed_state
    if observation_error is not None:
        details["state_observation_error"] = observation_error
    payload: dict[str, Any] = {
        "ok": False,
        "status": "execution_succeeded_persistence_failed",
        **common,
        "transaction_id": transaction_id,
        "artifact_hash": artifact_hash,
        "error_code": "TRANSACTION_PERSISTENCE_FAILED",
        "message": (
            "The WAAPI mutation succeeded, but its durable transaction completion "
            "could not be recorded. Do not retry it automatically."
        ),
        "details": details,
        "dispatch_result": dict(dispatch_result),
        "executed": True,
        "verified": False,
        "cleanup": transaction_cleanup_payload(
            prepared,
            phase="executed",
            execution_result=dispatch_result,
        ),
        "automatic_retry": False,
    }
    if observed_state is not None:
        payload["state"] = observed_state
    return payload
