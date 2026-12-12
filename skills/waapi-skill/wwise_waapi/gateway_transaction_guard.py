"""Revalidate execution authority, project, roles and dispatch identity before writing."""

from __future__ import annotations

from typing import Any, Mapping

from . import gateway_config
from .draft_authorization import PreviewAuthorization
from .execution_contracts import PROJECT_GUARD_INVARIANT
from .gateway_boundaries import live_capability
from .gateway_config import load_gateway_config, selected_connection_binding
from .gateway_errors import require_mapping
from .gateway_project_guard import gateway_history_resolver, transaction_project_guard_spec
from .gateway_reads import current_project
from .gateway_source_copy_context import source_copy_proof_context
from .gateway_transaction_context import ExecutionPlan, LeasedTransaction
from .gateway_transaction_evidence import transaction_cleanup_payload
from .gateway_transaction_limits import transaction_verify_terminal_budget
from .gateway_transaction_policy import sealed_read_transaction_contract, transaction_authorization
from .operation_registry import OperationContractError, describe_operation, validate_prepared_roles
from .recovery import PREWRITE_GUARD_REJECTION
from .runtime_inspection_business_contracts import runtime_log_observation_support
from .transaction_runtime import (
    TransactionGuardError,
    build_project_guard,
    validate_transaction_guards,
)
from .transactions import InvalidTransition, TransactionState


def check_execution(tx: LeasedTransaction) -> ExecutionPlan | dict[str, Any]:
    if tx.record.state not in {
        TransactionState.CONFIRMED,
        TransactionState.POLICY_AUTHORIZED,
    }:
        raise InvalidTransition(
            f"Transaction {tx.transaction_id!r} must be explicitly confirmed or "
            "policy-authorized before execution; "
            f"current state is {tx.record.state.value!r}."
        )
    PreviewAuthorization.for_artifact(
        tx.artifact, policy_authorized=tx.record.state is TransactionState.POLICY_AUTHORIZED,
    )
    authorization_events = tx.store.read_events(tx.transaction_id)
    authorization = transaction_authorization(
        record=tx.record,
        events=authorization_events,
    )
    current_policy = load_gateway_config(tx.env).config.project_modification_policy
    if (
        tx.record.state is TransactionState.POLICY_AUTHORIZED
        and current_policy != "allow_changes"
    ):
        repreview = tx.store.require_repreview(
            tx.transaction_id,
            expected_authorization=tx.record.state,
            details={
                "error_code": "PROJECT_MODIFICATION_POLICY_CHANGED",
                "authorized_policy": "allow_changes",
                "current_policy": current_policy,
                "executed": False,
            },
        )
        return {
            "ok": False,
            "status": "repreview_required",
            "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": repreview.state.value,
            "error_code": "PROJECT_MODIFICATION_POLICY_CHANGED",
            "message": (
                "The transaction was authorized by allow_changes, but the "
                f"current policy is {current_policy}; create a new preview."
            ),
            "authorization": {
                **authorization,
                "current_policy": current_policy,
            },
            "executed": False,
            "verified": False,
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="preview"),
        }
    request_payload = require_mapping(tx.artifact.get("request"), "transaction request")
    transaction_verify_terminal_budget(request_payload)
    project_guard_mode, target_project_path = transaction_project_guard_spec(
        request_payload,
        version=tx.detected_version,
    )
    project, project_call = current_project(
        tx.dispatcher,
        connection=tx.connection,
        version=tx.detected_version,
        allow_none=project_guard_mode != PROJECT_GUARD_INVARIANT,
        no_project_operation=request_payload.get("arguments", {}).get("api") if request_payload.get("operation") == "waapi.call" else None,
        live_info=tx.live_info,
    )
    current_guard = build_project_guard(
        endpoint=tx.common["endpoint"],
        version=tx.detected_version,
        live_info=tx.live_info,
        project=project,
        project_guard_mode=project_guard_mode,
        target_project_path=target_project_path,
    )
    try:
        guard_validation = validate_transaction_guards(
            tx.artifact,
            current_project_guard=current_guard,
            skill_root=gateway_config.SKILL_ROOT,
        )
    except TransactionGuardError as exc:
        repreview = tx.store.require_repreview(
            tx.transaction_id,
            expected_authorization=tx.record.state,
            details=exc.as_dict(),
        )
        return {
            "ok": False,
            "status": "repreview_required",
            "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": repreview.state.value,
            "error_code": exc.error_code,
            "message": str(exc),
            "details": exc.details,
            "guard_validation": exc.as_dict(),
            "executed": False,
            "verified": False,
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="preview"),
        }
    log_plan = tx.prepared.get('verification_plan', {})
    if (log_plan.get('kind') == 'log-channel-effect'
            and log_plan.get('native_observation_support') != runtime_log_observation_support(tx.live_info)):
        role_validation = {'ok': False, 'status': 'repreview_required',
            'error_code': 'LOG_OBSERVATION_HOST_DRIFT',
            'message': 'Log observation host/build differs from the immutable Preview.'}
    else:
        from wwise_waapi.source_copy_proof import KEY, ORIGIN
        pre_state = tx.prepared.get("pre_state", {})
        saved_baseline = pre_state.get(KEY)
        needs_copy_proof = pre_state.get(ORIGIN) is not None or (
            isinstance(saved_baseline, Mapping) and saved_baseline.get("status") == "ready")
        role_validation = validate_prepared_roles(tx.prepared, read_call=tx.read_call,
            history_resolver=gateway_history_resolver(tx.store, tx.artifact["project_guard"]),
            copy_proof_context=source_copy_proof_context(
                configuration=selected_connection_binding(tx.env),
                project_guard=current_guard, state_dir=tx.store.state_dir) if needs_copy_proof else None)
    if role_validation.get("ok") is not True:
        repreview = tx.store.require_repreview(
            tx.transaction_id,
            expected_authorization=tx.record.state,
            details={"error_code": "ROLE_GUARD_MISMATCH", "role_validation": role_validation},
        )
        return {
            "ok": False,
            "status": "repreview_required",
            "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": repreview.state.value,
            "error_code": "ROLE_GUARD_MISMATCH",
            "role_validation": role_validation,
            "executed": False,
            "verified": False,
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="preview"),
        }
    dispatch_payload = require_mapping(tx.prepared.get("dispatch"), "prepared dispatch")
    operation = str(request_payload.get("operation"))
    spec = describe_operation(operation)
    call_uri = dispatch_payload.get("uri")
    if not isinstance(call_uri, str):
        raise OperationContractError(
            "PREVIEW_DISPATCH_MISMATCH",
            "Immutable prepared dispatch lacks a WAAPI URI.",
        )
    if operation != "waapi.call" and call_uri != spec.uri:
        raise OperationContractError(
            "PREVIEW_DISPATCH_MISMATCH",
            "Immutable prepared dispatch URI does not match its closed operation registry entry.",
            details={"operation": operation, "expected": spec.uri, "actual": dispatch_payload.get("uri")},
        )
    capability = live_capability(
        tx.detected_version,
        call_uri,
        live_info=tx.live_info,
    )
    read_transaction_contract = sealed_read_transaction_contract(tx.artifact)
    if (
        capability.execution_contract.get("effect") == "read"
        and read_transaction_contract is None
    ):
        raise OperationContractError(
            "PREVIEW_DISPATCH_MISMATCH",
            "Immutable read transaction no longer matches its sealed and "
            "current packaged execution contract.",
            details={
                "operation": operation,
                "uri": call_uri,
            },
        )
    if operation == "waapi.call" and capability.preferred_route != "transaction_operation":
        raise OperationContractError(
            "PREVIEW_DISPATCH_MISMATCH",
            "waapi.call preview no longer resolves to a reviewed transaction route.",
            details={"operation": operation, "uri": call_uri, "route": capability.preferred_route},
        )
    return ExecutionPlan(
        authorization_events=authorization_events,
        request_payload=request_payload,
        operation=operation,
        project=project,
        project_call=project_call,
        current_guard=current_guard,
        guard_validation=guard_validation,
        role_validation=role_validation,
        dispatch_payload=dispatch_payload,
        call_uri=call_uri,
        capability=capability,
        read_transaction_contract=read_transaction_contract,
    )
