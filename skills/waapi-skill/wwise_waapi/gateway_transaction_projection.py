"""Success projections for executed transactions and terminal verification."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from . import gateway_transaction_limits
from .canonical import canonical_sha256
from .gateway_encoding import bounded_gateway_label, gateway_json_document_size
from .gateway_errors import GatewayResultShapeError
from .gateway_response import dispatch_call_summary
from .gateway_transaction_limits import (
    TRANSACTION_VERIFY_SUCCESS_ENVELOPE_RESERVE_BYTES,
    transaction_verify_terminal_budget,
)
from .gateway_transaction_outcomes import (
    history_verification_continuation,
    none_state_actual_continuation,
)
from .gateway_transaction_review import transaction_value_summary
from .runtime_inspection_business_contracts import LOG_ADD_ITEM_URI
from .transactions import TransactionState


# A successful non-terminal execute reply only needs enough information for the
# caller to continue with ``verify``.  The complete dispatcher result and guard
# evidence remain sealed in the transaction journal; stdout gets a bounded,
# digest-bound projection so a large import cannot hide the transaction state
# behind a tool-output truncation.  Reserve space for the session context added
# by ``finish`` after this projection is built.
TRANSACTION_EXECUTE_SUCCESS_STDOUT_BUDGET_BYTES = 24 * 1024
TRANSACTION_EXECUTE_SUCCESS_ENVELOPE_RESERVE_BYTES = 2 * 1024
TRANSACTION_EXECUTE_SUCCESS_SUMMARY_CONTRACT = (
    "waapi-skill.transaction-execute-success-summary/v1"
)
TRANSACTION_ROLE_VALIDATION_SUMMARY_CONTRACT = (
    "waapi-skill.transaction-role-validation-summary/v1"
)


TRANSACTION_VERIFY_SUCCESS_SUMMARY_CONTRACT = (
    "waapi-skill.transaction-verify-success-summary/v1"
)
TRANSACTION_VERIFICATION_RESULT_SUMMARY_CONTRACT = (
    "waapi-skill.transaction-verification-result-summary/v1"
)


def successful_role_validation_summary(value: Mapping[str, Any]) -> dict[str, Any]:
    """Digest one successful role guard without duplicating live readbacks."""

    raw_assertions = value.get("assertions")
    assertions = raw_assertions if isinstance(raw_assertions, list) else []
    raw_readbacks = value.get("readbacks")
    readbacks = raw_readbacks if isinstance(raw_readbacks, list) else []
    return {
        "summary_contract": TRANSACTION_ROLE_VALIDATION_SUMMARY_CONTRACT,
        "contract": value.get("contract"),
        "operation": value.get("operation"),
        "ok": value.get("ok") is True,
        "status": value.get("status"),
        "assertion_count": len(assertions),
        "passed_assertion_count": sum(
            1
            for assertion in assertions
            if isinstance(assertion, Mapping) and assertion.get("passed") is True
        ),
        "assertions_canonical_sha256": canonical_sha256(assertions),
        "readback_count": len(readbacks),
        "readbacks_canonical_sha256": canonical_sha256(readbacks),
        "full_evidence_in_stdout": False,
    }


def successful_dispatch_result_summary(value: Mapping[str, Any]) -> dict[str, Any]:
    """Keep a successful dispatch outcome while digesting its raw result."""

    summary = dispatch_call_summary(value)
    summary["result_summary"] = transaction_value_summary(
        value.get("result"),
        include_keys=True,
    )
    summary["result_included"] = False
    return summary


def successful_execute_component_summary(
    value: Any,
    *,
    preserve: Sequence[str] = (),
) -> dict[str, Any]:
    """Return a closed digest projection for a secondary execute component."""

    summary = transaction_value_summary(value, include_keys=True)
    if isinstance(value, Mapping):
        for key in preserve:
            candidate = value.get(key)
            if isinstance(candidate, (str, int, float, bool)) or candidate is None:
                if key in value:
                    summary[key] = candidate
    return summary


def project_successful_transaction_execute_payload(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Bound stdout for one persisted successful non-terminal execution.

    This function is deliberately never used for drift, failed dispatch,
    persistence failure, cancellation, or indeterminate outcomes.  Those
    states retain their complete failure evidence and cannot be made to look
    successful by projection.
    """

    if payload.get("ok") is not True or payload.get("status") != "executed_unverified":
        raise GatewayResultShapeError(
            "Only a persisted executed_unverified payload can use the success projection",
            details={
                "ok": payload.get("ok"),
                "status": payload.get("status"),
                "required_ok": True,
                "required_status": "executed_unverified",
            },
            error_code="INVALID_EXECUTE_SUCCESS_PROJECTION",
        )

    projected = dict(payload)
    agent_result_sentinel = object()
    agent_result = projected.pop("agent_result", agent_result_sentinel)
    role_validation = projected.get("role_validation")
    if not isinstance(role_validation, Mapping) or role_validation.get("ok") is not True:
        raise GatewayResultShapeError(
            "A successful execute payload lacks a successful role validation",
            details={
                "role_validation_type": type(role_validation).__name__,
                "role_validation_ok": (
                    role_validation.get("ok")
                    if isinstance(role_validation, Mapping)
                    else None
                ),
            },
            error_code="INVALID_EXECUTE_SUCCESS_PROJECTION",
        )
    projected["role_validation"] = successful_role_validation_summary(role_validation)
    project_call = projected.get("project_call")
    if isinstance(project_call, Mapping):
        projected["project_call"] = dispatch_call_summary(project_call)

    projection = {
        "contract": TRANSACTION_EXECUTE_SUCCESS_SUMMARY_CONTRACT,
        "detail_level": "full-dispatch-result",
        "fixed_projection_limit_bytes": (
            TRANSACTION_EXECUTE_SUCCESS_STDOUT_BUDGET_BYTES
            - TRANSACTION_EXECUTE_SUCCESS_ENVELOPE_RESERVE_BYTES
        ),
        "stdout_budget_bytes": TRANSACTION_EXECUTE_SUCCESS_STDOUT_BUDGET_BYTES,
        "session_context_reserve_bytes": (
            TRANSACTION_EXECUTE_SUCCESS_ENVELOPE_RESERVE_BYTES
        ),
        "projected_payload_bytes": 0,
        "full_dispatch_result_in_stdout": True,
        "full_role_validation_in_stdout": False,
        "full_execution_evidence_persisted": True,
        "journal_event": "execution_completed",
        "truncated": False,
    }
    projected["stdout_projection"] = projection
    fixed_limit = int(projection["fixed_projection_limit_bytes"])

    def append_agent_result() -> None:
        projected.pop("agent_result", None)
        if agent_result is not agent_result_sentinel:
            projected["agent_result"] = agent_result

    def stabilize_size() -> int:
        append_agent_result()
        for _ in range(8):
            observed = gateway_json_document_size(projected)
            if projection["projected_payload_bytes"] == observed:
                return observed
            projection["projected_payload_bytes"] = observed
        return gateway_json_document_size(projected)

    if stabilize_size() > fixed_limit:
        dispatch_result = payload.get("dispatch_result")
        if not isinstance(dispatch_result, Mapping) or dispatch_result.get("ok") is not True:
            raise GatewayResultShapeError(
                "A successful execute payload lacks a successful dispatch result",
                details={
                    "dispatch_result_type": type(dispatch_result).__name__,
                    "dispatch_result_ok": (
                        dispatch_result.get("ok")
                        if isinstance(dispatch_result, Mapping)
                        else None
                    ),
                },
                error_code="INVALID_EXECUTE_SUCCESS_PROJECTION",
            )
        projected.pop("agent_result", None)
        projected["dispatch_result"] = successful_dispatch_result_summary(
            dispatch_result
        )
        projection["detail_level"] = "digest-dispatch-result"
        projection["full_dispatch_result_in_stdout"] = False

    if stabilize_size() > fixed_limit:
        projected.pop("agent_result", None)
        for key, preserve in (
            (
                "schema_validation",
                ("contract", "ok", "status", "schema_id"),
            ),
            (
                "guard_validation",
                (
                    "ok",
                    "status",
                    "project_guard_mode",
                    "project_guard_phase",
                    "project_guard_fingerprint",
                    "runtime_guard_fingerprint",
                    "expires_at",
                ),
            ),
            (
                "cleanup",
                (
                    "contract",
                    "status",
                    "phase",
                    "automatic_cleanup",
                    "automatic_retry",
                ),
            ),
            (
                "wire_path_adaptation",
                (
                    "contract",
                    "mode",
                    "applied",
                    "translated_path_count",
                    "project_guard_fingerprint",
                    "current_project_guard_fingerprint",
                ),
            ),
        ):
            if key in projected:
                projected[key] = successful_execute_component_summary(
                    projected[key],
                    preserve=preserve,
                )
        projection["detail_level"] = "minimal-digest"

    if stabilize_size() > fixed_limit:
        projected.pop("agent_result", None)
        keep = (
            "ok",
            "status",
            "contract",
            "command",
            "endpoint",
            "detected_version",
            "is_command_line",
            "transaction_id",
            "state",
            "artifact_hash",
            "dispatch_result",
            "wire_path_adaptation",
            "schema_validation",
            "role_validation",
            "guard_validation",
            "project_call",
            "executed",
            "verified",
            "cleanup",
            "automatic_retry",
            "next_command",
            "stdout_projection",
            "staged_completion",
        )
        projected = {key: projected[key] for key in keep if key in projected}
        projection = projected["stdout_projection"]
        projection["detail_level"] = "minimal-allowlist-digest"

    observed = stabilize_size()
    if observed > fixed_limit:
        raise GatewayResultShapeError(
            "The successful execute projection could not fit its fixed stdout budget",
            error_code="EXECUTE_SUCCESS_SUMMARY_BUDGET_EXCEEDED",
            details={
                "contract": TRANSACTION_EXECUTE_SUCCESS_SUMMARY_CONTRACT,
                "limit_bytes": fixed_limit,
                "observed_bytes": observed,
                "transaction_id": payload.get("transaction_id"),
                "state": payload.get("state"),
                "artifact_hash": payload.get("artifact_hash"),
                "executed": True,
                "automatic_retry": False,
                "truncated": False,
            },
        )
    append_agent_result()
    return projected


def transaction_verify_cleanup_projection_safe(value: Any) -> bool:
    """Return whether a cleanup boundary can remain exact in a success summary."""

    if not isinstance(value, Mapping):
        return False
    status = value.get("status")
    if not isinstance(status, str) or status.casefold() in {
        "failed",
        "indeterminate",
        "unknown",
    }:
        return False
    projection = value.get("projection")
    if not isinstance(projection, Mapping):
        return False
    projection_status = projection.get("status")
    if not isinstance(projection_status, str) or projection_status.casefold() in {
        "failed",
        "indeterminate",
        "unknown",
    }:
        return False
    return "error" not in projection


def successful_verification_result_summary(value: Mapping[str, Any]) -> dict[str, Any]:
    """Digest complete successful verification evidence already in the journal."""

    raw_assertions = value.get("assertions")
    assertions = raw_assertions if isinstance(raw_assertions, list) else []
    raw_readbacks = value.get("readbacks")
    readbacks = raw_readbacks if isinstance(raw_readbacks, list) else []
    passed_assertion_count = sum(
        1
        for assertion in assertions
        if isinstance(assertion, Mapping) and assertion.get("passed") is True
    )
    return {
        "summary_contract": TRANSACTION_VERIFICATION_RESULT_SUMMARY_CONTRACT,
        "contract": value.get("contract"),
        "operation": value.get("operation"),
        "status": value.get("status"),
        "ok": value.get("ok") is True,
        "verification_strength": value.get("verification_strength"),
        "business_state_verified": value.get("business_state_verified") is True,
        "assertion_count": len(assertions),
        "passed_assertion_count": passed_assertion_count,
        "failed_assertion_count": len(assertions) - passed_assertion_count,
        "assertions_canonical_sha256": canonical_sha256(assertions),
        "readback_count": len(readbacks),
        "readbacks_canonical_sha256": canonical_sha256(readbacks),
        "canonical_sha256": canonical_sha256(value),
        "full_evidence_in_stdout": False,
        **({"verification_scope": dict(value["verification_scope"])} if isinstance(value.get("verification_scope"), Mapping) else {}),
        **({'optional_none_state_materialization': [dict(row) for row in readbacks
            if isinstance(row, Mapping) and row.get('kind') == 'optional-none-custom-state-materialization']}
            if any(isinstance(row, Mapping) and row.get('kind') == 'optional-none-custom-state-materialization'
                for row in readbacks) else {}),
    }


def validate_successful_transaction_verify_projection(
    payload: Mapping[str, Any],
) -> tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]]:
    """Reject internally inconsistent terminal success before it is compacted."""

    verification = payload.get("verification")
    agent_result = payload.get("agent_result")
    cleanup = payload.get("cleanup")
    invalid_reasons: list[str] = []
    status = payload.get("status")
    projectable_statuses = (
        TransactionState.VERIFIED.value,
        TransactionState.RESULT_SCHEMA_CHECKED.value,
    )
    strong_success = status == TransactionState.VERIFIED.value
    expected_state = status if status in projectable_statuses else None
    expected_verified = strong_success
    expected_result_schema_checked = (
        status == TransactionState.RESULT_SCHEMA_CHECKED.value
    )

    if payload.get("ok") is not True:
        invalid_reasons.append("top-level ok is not true")
    if status not in projectable_statuses:
        invalid_reasons.append("top-level status is not a projectable success")
    if payload.get("state") != expected_state:
        invalid_reasons.append("transaction state does not match success status")
    if payload.get("executed") is not True:
        invalid_reasons.append("top-level executed is not true")
    if payload.get("verified") is not expected_verified:
        invalid_reasons.append("top-level verified does not match success status")
    if payload.get("result_schema_checked") is not expected_result_schema_checked:
        invalid_reasons.append(
            "result_schema_checked does not match success status"
        )
    if payload.get("automatic_retry") is not False:
        invalid_reasons.append("automatic_retry is not false")

    if not isinstance(verification, Mapping):
        invalid_reasons.append("verification is not an object")
        verification = {}
    else:
        if verification.get("ok") is not True:
            invalid_reasons.append("verification ok is not true")
        if verification.get("status") != expected_state:
            invalid_reasons.append(
                "verification status does not match top-level success status"
            )
        if verification.get("business_state_verified") is not expected_verified:
            invalid_reasons.append(
                "business verification strength does not match success status"
            )
        if payload.get("verification_strength") != verification.get(
            "verification_strength"
        ):
            invalid_reasons.append("verification strength does not match")
        assertions = verification.get("assertions")
        if not isinstance(assertions, list):
            invalid_reasons.append("verification assertions are not an array")
        elif any(
            not isinstance(assertion, Mapping)
            or assertion.get("passed") is not True
            for assertion in assertions
        ):
            invalid_reasons.append("verified assertions are not all passed")
        readbacks = verification.get("readbacks")
        if not isinstance(readbacks, list):
            invalid_reasons.append("verification readbacks are not an array")

    if not isinstance(agent_result, Mapping):
        invalid_reasons.append("agent_result is not an object")
        agent_result = {}
    else:
        for key in (
            "transaction_id",
            "artifact_hash",
            "state",
            "executed",
            "verified",
        ):
            if agent_result.get(key) != payload.get(key):
                invalid_reasons.append(f"agent_result {key} does not match")
        request = agent_result.get("request")
        operation = agent_result.get("operation")
        if not isinstance(request, Mapping):
            invalid_reasons.append("agent_result request is not an object")
        elif request.get("operation") != operation:
            invalid_reasons.append("agent_result request operation does not match")
        if operation != verification.get("operation"):
            invalid_reasons.append("verification operation does not match agent_result")

    if not isinstance(cleanup, Mapping):
        invalid_reasons.append("cleanup is not an object")
        cleanup = {}
    elif canonical_sha256(agent_result.get("cleanup")) != canonical_sha256(cleanup):
        invalid_reasons.append("agent_result cleanup does not match")

    if invalid_reasons:
        raise GatewayResultShapeError(
            "A terminal verify success payload is internally inconsistent",
            error_code="INVALID_VERIFY_SUCCESS_PROJECTION",
            details={
                "contract": TRANSACTION_VERIFY_SUCCESS_SUMMARY_CONTRACT,
                "reasons": invalid_reasons,
                "transaction_id": bounded_gateway_label(
                    payload.get("transaction_id"),
                    128,
                ),
                "state": bounded_gateway_label(payload.get("state"), 80),
                "artifact_hash": bounded_gateway_label(
                    payload.get("artifact_hash"),
                    128,
                ),
            },
        )
    return verification, agent_result, cleanup


def project_successful_transaction_verify_payload(
    payload: Mapping[str, Any], *, state_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Bound one terminal verify success without altering agent_result.

    Complete assertions and readbacks were durably written to the
    ``verification_recorded`` journal event before this function can run.
    Both strong ``verified`` and explicit weak ``result_schema_checked``
    outcomes enter this projection.  Failure, indeterminate, and cleanup-error
    boundaries never do.
    """

    verification, agent_result, _cleanup = (
        validate_successful_transaction_verify_projection(payload)
    )
    verification_summary = successful_verification_result_summary(verification)
    history_arguments = agent_result.get('request', {}).get('arguments', {})
    if (verification.get('verification_strength') == 'scoped_history_effect_readback'
            or history_arguments.get('api') in {'ak.wwise.core.undo.undo', 'ak.wwise.core.undo.redo'}
            and history_arguments.get('history_binding') is not None):
        verification_summary['history_detail'] = history_verification_continuation(payload, verification, state_dir=state_dir)
    materializations = verification_summary.get('optional_none_state_materialization')
    if materializations is not None and gateway_json_document_size(materializations) > 4096:
        verification_summary['optional_none_state_materialization'] = {
            'actual_addition_count': sum(len(row['actual_additions']) for row in materializations),
            'actual_additions_complete': False, 'canonical_sha256': canonical_sha256(materializations),
            'remaining_model_preserved': all(row.get('remaining_model_preserved') is True for row in materializations),
            'exact_additions_path': 'events[event_type=verification_recorded].details.verification.readbacks[kind=optional-none-custom-state-materialization].actual_additions',
            'detail': none_state_actual_continuation(payload, verification, state_dir=state_dir),
        }
    stdout_budget = transaction_verify_terminal_budget(agent_result.get("request"))
    projected = dict(payload)
    projected.pop("agent_result", None)
    projection = {
        "contract": TRANSACTION_VERIFY_SUCCESS_SUMMARY_CONTRACT,
        "detail_level": "full-verification-evidence",
        "fixed_projection_limit_bytes": (
            stdout_budget - TRANSACTION_VERIFY_SUCCESS_ENVELOPE_RESERVE_BYTES
        ),
        "stdout_budget_bytes": stdout_budget,
        "session_context_reserve_bytes": (
            TRANSACTION_VERIFY_SUCCESS_ENVELOPE_RESERVE_BYTES
        ),
        "projected_payload_bytes": 0,
        "verification_canonical_sha256": verification_summary["canonical_sha256"],
        "assertion_count": verification_summary["assertion_count"],
        "passed_assertion_count": verification_summary["passed_assertion_count"],
        "readback_count": verification_summary["readback_count"],
        "full_verification_evidence_in_stdout": True,
        "full_verification_evidence_persisted": True,
        "journal_event": "verification_recorded",
        "agent_result_exact": True,
        "cleanup_exact": True,
        "truncated": False,
    }
    projected["stdout_projection"] = projection
    fixed_limit = int(projection["fixed_projection_limit_bytes"])

    def append_agent_result() -> None:
        projected.pop("agent_result", None)
        projected["agent_result"] = agent_result

    def stabilize_size() -> int:
        append_agent_result()
        for _ in range(8):
            observed = gateway_json_document_size(projected)
            if projection["projected_payload_bytes"] == observed:
                return observed
            projection["projected_payload_bytes"] = observed
        return gateway_json_document_size(projected)

    if stabilize_size() > gateway_transaction_limits.TRANSACTION_VERIFY_AGENT_VIEW_TARGET_BYTES:
        projected.pop("agent_result", None)
        projected["verification"] = verification_summary
        project_call = projected.get("project_call")
        if isinstance(project_call, Mapping):
            projected["project_call"] = dispatch_call_summary(project_call)
        projection["detail_level"] = "digest-verification-evidence"
        projection["full_verification_evidence_in_stdout"] = False

    if stabilize_size() > fixed_limit:
        projected.pop("agent_result", None)
        guard_validation = projected.get("guard_validation")
        if isinstance(guard_validation, Mapping):
            projected["guard_validation"] = successful_execute_component_summary(
                guard_validation,
                preserve=(
                    "ok",
                    "status",
                    "project_guard_mode",
                    "project_guard_phase",
                    "project_guard_fingerprint",
                    "runtime_guard_fingerprint",
                ),
            )
        project_call = projected.get("project_call")
        if isinstance(project_call, Mapping):
            projected["project_call"] = successful_execute_component_summary(
                project_call,
                preserve=("api", "ok", "status", "version", "risk_level"),
            )
        projection["detail_level"] = "minimal-digest"

    if stabilize_size() > fixed_limit:
        projected.pop("agent_result", None)
        keep = (
            "ok",
            "status",
            "contract",
            "command",
            "endpoint",
            "detected_version",
            "is_command_line",
            "transaction_id",
            "state",
            "artifact_hash",
            "verification",
            "guard_validation",
            "project_call",
            "executed",
            "verified",
            "result_schema_checked",
            "verification_strength",
            "cleanup",
            "automatic_retry",
            "stdout_projection",
        )
        projected = {key: projected[key] for key in keep if key in projected}
        projection = projected["stdout_projection"]
        projection["detail_level"] = "minimal-allowlist-digest"

    observed = stabilize_size()
    if (observed > fixed_limit
            and agent_result.get("request", {}).get("arguments", {}).get("api") == LOG_ADD_ITEM_URI
            and isinstance(projected.get("verification", {}).get("verification_scope"), Mapping)):
        # Large exact messages are already retained in agent_result.request.
        # The complete duplicate observation remains in verification_recorded.
        compact_verification = dict(projected["verification"])
        compact_verification.pop("verification_scope")
        projected["verification"] = compact_verification
        # Existing full-verification and component digests still seal every
        # omitted value; retain guard outcomes/fingerprints, not key rosters.
        for name in ("guard_validation", "project_call"):
            component = projected.get(name)
            if isinstance(component, Mapping) and component.get("key_names_included") is True:
                projected[name] = {key: value for key, value in component.items() if key != "keys"}
                projected[name]["key_names_included"] = False
        projection["detail_level"] = "minimal-log-scope-digest"
        observed = stabilize_size()
    if observed > fixed_limit:
        raise GatewayResultShapeError(
            "The successful verify projection could not fit its fixed stdout budget",
            error_code="VERIFY_SUCCESS_SUMMARY_BUDGET_EXCEEDED",
            details={
                "contract": TRANSACTION_VERIFY_SUCCESS_SUMMARY_CONTRACT,
                "limit_bytes": fixed_limit,
                "observed_bytes": observed,
                "transaction_id": bounded_gateway_label(
                    payload.get("transaction_id"),
                    128,
                ),
                "state": bounded_gateway_label(payload.get("state"), 80),
                "artifact_hash": bounded_gateway_label(
                    payload.get("artifact_hash"),
                    128,
                ),
                "executed": True,
                "verified": payload.get("verified") is True,
                "result_schema_checked": (
                    payload.get("result_schema_checked") is True
                ),
                "automatic_retry": False,
                "agent_result_exact": True,
                "truncated": False,
            },
        )
    append_agent_result()
    return projected
