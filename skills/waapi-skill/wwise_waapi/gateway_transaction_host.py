"""Terminal host control with explicit confirmation and non-retry semantics."""

from __future__ import annotations

from typing import Any, Mapping

from . import gateway_dispatch
from .capabilities import CapabilityRecord
from .dispatcher import WwiseDispatcher, _safe_type_name as safe_type_name
from .gateway_encoding import bounded_gateway_label
from .gateway_response import dispatch_call_summary
from .gateway_transaction_evidence import transaction_cleanup_payload
from .gateway_transaction_policy import require_transaction_execution_authorization
from .gateway_transport import GatewayConnection
from .operation_registry import OperationContractError
from .transactions import InvalidTransition, TransactionState, TransactionStore


def dispatch_host_control_transaction(
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    store: TransactionStore,
    transaction_id: str,
    artifact_hash: str,
    prepared: Mapping[str, Any],
    call_uri: str,
    call_args: Mapping[str, Any],
    call_options: Mapping[str, Any],
    capability: CapabilityRecord,
    schema_validation: Mapping[str, Any],
    role_validation: Mapping[str, Any],
    guard_validation: Mapping[str, Any],
    project_call: Mapping[str, Any] | None,
    verification_plan: Mapping[str, Any],
) -> dict[str, Any]:
    """Dispatch one deliberately terminal debug host control exactly once.

    A returned empty result does not prove that a restart, assertion handler,
    or process crash completed.  Conversely, a dropped WAAPI connection cannot
    prove that the request reached Wwise.  Both outcomes therefore terminate
    in a durable indeterminate state with explicit lifecycle evidence and no
    retry/reconnect/verify command.
    """

    expected_disconnect = verification_plan.get("expected_disconnect")
    process_expectation = verification_plan.get("process_expectation")
    if not isinstance(expected_disconnect, bool) or not isinstance(
        process_expectation, str
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Host-control verification lacks its expected disconnect and process lifecycle.",
        )
    authorization_record = store.load(transaction_id)
    if authorization_record.state is not TransactionState.CONFIRMED:
        raise InvalidTransition(
            "Dangerous host-control transactions require durable explicit "
            "confirmation and cannot execute from policy authorization."
        )
    require_transaction_execution_authorization(
        record=authorization_record,
        events=store.read_events(transaction_id),
        env=env,
        read_only_transaction=False,
    )
    store.begin_execution(
        transaction_id,
        expected_authorization=authorization_record.state,
    )
    result: Mapping[str, Any] | None = None
    exception_evidence: Mapping[str, Any] | None = None
    try:
        result = gateway_dispatch.dispatch(
            dispatcher,
            call_uri,
            connection=connection,
            version=detected_version,
            args=call_args,
            options=call_options,
            allow_destructive=True,
            operation_timeout=float(
                capability.execution_contract["timeout_seconds"]
            ),
            result_limit_bytes=int(
                capability.execution_contract["result_limit_bytes"]
            ),
        )
    except Exception as exc:  # noqa: BLE001 - disconnect is part of this contract
        exception_evidence = {
            "error_type": safe_type_name(exc, "Exception"),
            "message": bounded_gateway_label(str(exc), 2048),
        }

    dispatch_accepted = bool(result is not None and result.get("ok") is True)
    ambiguous_dispatch_failure = (
        result is not None and result.get("failure_origin") in {"exception", "missing_response"}
    )
    explicit_dispatch_failure = (
        result is not None
        and not dispatch_accepted
        and not (expected_disconnect and ambiguous_dispatch_failure)
    )
    if dispatch_accepted:
        delivery = "waapi_result_returned"
        disconnect_observation = "not_observed_before_result"
        terminal_classification = "dispatch_accepted_effect_unverified"
    elif result is not None:
        delivery = "indeterminate_after_dispatch_attempt"
        disconnect_observation = (
            "call_failed_or_connection_loss_observed"
            if expected_disconnect
            else "unexpected_call_failure_observed"
        )
        terminal_classification = (
            "dispatch_failed"
            if explicit_dispatch_failure
            else "expected_disconnect_delivery_indeterminate"
        )
    else:
        delivery = "exception_after_dispatch_started"
        disconnect_observation = (
            "exception_compatible_with_expected_disconnect"
            if expected_disconnect
            else "unexpected_exception_observed"
        )
        terminal_classification = (
            "expected_disconnect_delivery_indeterminate"
            if expected_disconnect
            else "dispatch_failed"
        )
    lifecycle = {
        "expected": process_expectation,
        "observed": "not_observed_by_gateway",
        "gateway_process_action": "none",
        "reconnect_attempted": False,
    }
    durable_state = (
        TransactionState.EXECUTION_FAILED
        if explicit_dispatch_failure
        else TransactionState.INDETERMINATE
    )
    durable_details = {
        "host_control": call_uri,
        "expected_disconnect": expected_disconnect,
        "disconnect_observation": disconnect_observation,
        "dispatch_delivery": delivery,
        "dispatch_accepted": dispatch_accepted,
        "process_lifecycle": lifecycle,
        "dispatch_result": dict(result) if result is not None else None,
        "exception": dict(exception_evidence) if exception_evidence else None,
        "automatic_retry": False,
        "terminal_journal": {
            "classification": terminal_classification,
            "effect_verified": False,
            "durable_state": durable_state.value,
            "retry_allowed": False,
        },
    }
    terminal_record = (
        store.mark_execution_failed(transaction_id, details=durable_details)
        if explicit_dispatch_failure
        else store.mark_execution_indeterminate(
            transaction_id,
            details=durable_details,
        )
    )
    return {
        "ok": False,
        "status": (
            "host_control_dispatch_failed"
            if explicit_dispatch_failure
            else "expected_disconnect_indeterminate"
            if expected_disconnect
            else "host_control_effect_indeterminate"
        ),
        **common,
        "transaction_id": transaction_id,
        "state": terminal_record.state.value,
        "artifact_hash": artifact_hash,
        "host_control": call_uri,
        "expected_disconnect": expected_disconnect,
        "disconnect_observation": disconnect_observation,
        "dispatch_delivery": delivery,
        "dispatch_accepted": dispatch_accepted,
        "terminal_journal": durable_details["terminal_journal"],
        "process_lifecycle": lifecycle,
        "call": (
            dispatch_call_summary(result)
            if isinstance(result, Mapping)
            else None
        ),
        "exception": dict(exception_evidence) if exception_evidence else None,
        "schema_validation": schema_validation,
        "role_validation": role_validation,
        "guard_validation": guard_validation,
        "project_call": (
            dispatch_call_summary(project_call)
            if isinstance(project_call, Mapping)
            else None
        ),
        "executed": True if dispatch_accepted else None,
        "verified": False,
        "cleanup": transaction_cleanup_payload(
            prepared,
            phase="indeterminate",
            execution_result=result,
        ),
        "automatic_retry": False,
        "reconnect_attempted": False,
        "generic_verify_allowed": False,
    }
