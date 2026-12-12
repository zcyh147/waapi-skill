"""Load execution evidence before verification probes and revalidate the sealed context."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from . import gateway_config
from .execution_contracts import (
    POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY,
    PROJECT_GUARD_INVARIANT,
)
from .gateway_errors import require_mapping
from .gateway_project_guard import transaction_project_guard_spec
from .gateway_reads import current_project
from .gateway_transaction_context import LeasedTransaction
from .gateway_transaction_evidence import transaction_cleanup_payload, verification_deferred_payload
from .gateway_transaction_limits import transaction_verify_terminal_budget
from .gateway_transaction_transition import transaction_post_execution_project_guard_policy
from .transaction_runtime import (
    PROJECT_GUARD_PHASE_POST_VERIFICATION,
    TransactionGuardError,
    build_project_guard,
    validate_transaction_context_runtime_guards,
    validate_transaction_guards,
)
from .transactions import InvalidTransition, TransactionState


@dataclass(frozen=True)
class VerificationInputs:
    """Execution evidence with the project guard required by its sealed request."""

    request_payload: Mapping[str, Any]
    project_guard_mode: str
    execution_result: Mapping[str, Any]
    event_details: Mapping[str, Any] | None
    project: Mapping[str, Any] | None
    current_guard: Mapping[str, Any] | None
    guard_validation: Mapping[str, Any]
    project_call: Mapping[str, Any] | None


def load_verification(tx: LeasedTransaction) -> VerificationInputs | dict[str, Any]:
    if tx.record.state is not TransactionState.EXECUTED_UNVERIFIED:
        raise InvalidTransition(
            f"Transaction {tx.transaction_id!r} must be executed_unverified before verification; "
            f"current state is {tx.record.state.value!r}."
        )
    request_payload = require_mapping(tx.artifact.get("request"), "transaction request")
    transaction_verify_terminal_budget(request_payload)
    project_guard_mode, target_project_path = transaction_project_guard_spec(
        request_payload,
        version=tx.detected_version,
    )
    post_execution_project_guard_policy = transaction_post_execution_project_guard_policy(
        request_payload,
        tx.prepared,
        version=tx.detected_version,
    )
    # Load the immutable execution evidence before any live verification
    # probe.  A guard/readback failure must not discard a result-bound
    # lifecycle identity such as the ID returned by transport.create.
    events = tx.store.read_events(tx.transaction_id)
    execution_events = [event for event in events if event.get("event_type") == "execution_completed"]
    event_details = execution_events[-1].get("details") if execution_events else None
    execution_result = event_details.get("dispatch_result") if isinstance(event_details, Mapping) else None
    if not isinstance(execution_result, Mapping):
        execution_result = {}
    if (
        post_execution_project_guard_policy
        == POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY
        and not execution_events
    ):
        indeterminate = tx.store.record_verification(
            tx.transaction_id,
            TransactionState.INDETERMINATE,
            details={"error_code": "EXECUTION_EVIDENCE_MISSING"},
        )
        return {
            "ok": False,
            "status": "indeterminate",
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": indeterminate.state.value,
            "error_code": "EXECUTION_EVIDENCE_MISSING",
            "project_call": None,
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="indeterminate"),
            "automatic_retry": False,
        }
    project = None
    current_guard = None
    project_call: Mapping[str, Any] | None = None
    try:
        if (
            post_execution_project_guard_policy
            == POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY
        ):
            guard_validation = validate_transaction_context_runtime_guards(
                tx.artifact,
                endpoint=tx.common["endpoint"],
                version=tx.detected_version,
                live_info=tx.live_info,
                skill_root=gateway_config.SKILL_ROOT,
            )
        else:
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
            guard_validation = validate_transaction_guards(
                tx.artifact,
                current_project_guard=current_guard,
                skill_root=gateway_config.SKILL_ROOT,
                check_expiry=False,
                project_phase=PROJECT_GUARD_PHASE_POST_VERIFICATION,
            )
    except TransactionGuardError as exc:
        deferred = {
            "ok": False,
            "status": "verification_deferred",
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": tx.record.state.value,
            "error_code": exc.error_code,
            "message": str(exc),
            "guard_validation": exc.as_dict(),
            "cleanup": transaction_cleanup_payload(
                tx.prepared,
                phase="executed",
                execution_result=execution_result,
            ),
            "automatic_retry": False,
            "manual_verification_retry_allowed": True,
        }
        if (
            post_execution_project_guard_policy
            == POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY
        ):
            deferred["project_call"] = None
        return deferred
    except Exception as exc:  # noqa: BLE001 - read-only verification may be retried manually
        return verification_deferred_payload(
            tx.common,
            transaction_id=tx.transaction_id,
            state=tx.record.state.value,
            exc=exc,
            cleanup=transaction_cleanup_payload(
                tx.prepared,
                phase="executed",
                execution_result=execution_result,
            ),
        )
    if not execution_events:
        indeterminate = tx.store.record_verification(
            tx.transaction_id,
            TransactionState.INDETERMINATE,
            details={"error_code": "EXECUTION_EVIDENCE_MISSING"},
        )
        return {
            "ok": False,
            "status": "indeterminate",
            **tx.common,
            "transaction_id": tx.transaction_id,
            "state": indeterminate.state.value,
            "error_code": "EXECUTION_EVIDENCE_MISSING",
            "cleanup": transaction_cleanup_payload(tx.prepared, phase="indeterminate"),
            "automatic_retry": False,
        }
    return VerificationInputs(
        request_payload=request_payload,
        project_guard_mode=project_guard_mode,
        execution_result=execution_result,
        event_details=event_details,
        project=project,
        current_guard=current_guard,
        guard_validation=guard_validation,
        project_call=project_call,
    )
