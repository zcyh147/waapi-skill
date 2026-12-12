"""Bind the latest project history expectation and distinguish scoped effects from acknowledgement."""

from __future__ import annotations

from typing import Any

from .builders.common import SemanticEnvelope, SemanticPreview
from .operation_contracts import OperationContractError, OperationRequest, ReadCall
from .operation_verification import VerificationResult


def prepare(
    *, api, request: OperationRequest, arguments, history_resolver, read: ReadCall,
    metadata, preview, call_args, call_options,
) -> tuple[SemanticPreview, dict[str, Any]]:
    from .edit_history_business import observe_history_state, history_summary, REFERENCE_CONTRACT
    observed = None
    try:
        history = arguments["history_binding"]
        if history.get("contract") == REFERENCE_CONTRACT:
            if history_resolver is None:
                raise ValueError("History reference requires its owning Gateway resolver")
            history = history_resolver(api, request.version, history)
        if history["source_receipt"] is not None:
            observed = observe_history_state(history, after_action=False, read=read)
            if not observed["matches"]:
                raise ValueError("Current scoped state differs from the owned history expectation")
    except ValueError as exc:
        raise OperationContractError("HISTORY_EXPECTATION_CHANGED", str(exc), details={
            "readbacks": getattr(exc, "readbacks", []),
            **({"history_observation": observed} if observed is not None else {}),
        }) from exc
    metadata["history_binding"] = dict(history)
    metadata["history_expectation"] = history_summary(history)
    preview = SemanticPreview(envelope=SemanticEnvelope(uri=api, args=call_args, options=call_options,
        metadata={**dict(preview.envelope.metadata), "history_expectation": metadata["history_expectation"]}),
        source_note_family="latest-project-history", version=request.version,
        requires_destructive_gate=True, raw_dispatch_allowed=False)
    verification = {"kind": "history-scoped-effect" if history["source_receipt"] is not None else "history-result-schema-only", "uri": api, "version": request.version,
        "history_binding": dict(history)}
    return preview, verification


def guard(*, prepared, history_resolver, read_call: ReadCall, readbacks, assertions) -> bool:
    from .edit_history_business import observe_history_state, resolved_prepared_history
    try:
        history_binding = resolved_prepared_history(prepared, history_resolver)
        history_observation = (observe_history_state(history_binding, after_action=False, read=read_call)
            if history_binding["source_receipt"] is not None else {"matches": True, "readbacks": [], "effect_expectation": "none"})
    except ValueError as exc:
        history_observation = {"matches": False, "error": str(exc), "readbacks": getattr(exc, "readbacks", [])}
    unchanged = history_observation["matches"]
    readbacks.extend(history_observation["readbacks"])
    assertions.append({"name": "owned history expectation scoped prestate unchanged", "passed": unchanged,
        "evidence": history_observation})
    return unchanged


def verify_result(*, plan, prepared, history_resolver, check, check_result_schema) -> tuple[str, str, bool]:
    from .edit_history_business import resolved_prepared_history
    try:
        resolved_prepared_history(prepared, history_resolver)
    except ValueError as exc:
        check("latest-history reference retains its owning context", False, {"error": str(exc)})
    check_result_schema(str(plan["uri"]), str(plan["version"]))
    success_status = "result_schema_checked"
    verification_strength = "result_schema_only"
    business_state_verified = False
    return success_status, verification_strength, business_state_verified


def verify_scope(*, plan, prepared, history_resolver, read_call: ReadCall, readbacks, check, check_result_schema) -> str:
    check_result_schema(str(plan["uri"]), str(plan["version"]))
    from .edit_history_business import observe_history_state, resolved_prepared_history
    try:
        history_binding = resolved_prepared_history(prepared, history_resolver)
        history_observation = observe_history_state(history_binding, after_action=True, read=read_call)
        readbacks.extend(history_observation["readbacks"])
        check("latest project history action matches the owned scoped state expectation", history_observation["matches"], history_observation)
    except ValueError as exc:
        readbacks.extend(getattr(exc, "readbacks", []))
        check("latest project history action has complete scoped readback", False,
              {"error": str(exc), "stack_head_observed": False})
    return "scoped_history_effect_readback"


def history_outcome(outcome, kind) -> VerificationResult:
    message = ("Only the native result schema was checked. No effect expectation was selected; native history-entry identity, effects and preservation remain unobserved."
               if kind == "history-result-schema-only" and outcome.ok else
               "The owned receipt's scoped expected state matches. Native history-entry identity and effects outside this scope remain unobserved."
               if outcome.ok else "The history result or scoped expected state could not be verified. Do not replay or compensate automatically.")
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
        outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified)
