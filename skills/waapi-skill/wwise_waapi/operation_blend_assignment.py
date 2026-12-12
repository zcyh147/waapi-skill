"""Seal the insertion index and verify ordered Blend Track assignment observations."""

from __future__ import annotations

from typing import Any, Mapping

from .operation_contracts import OperationContractError, OperationRequest, ReadCall
from .operation_verification import VerificationResult


def prepare(*, api, call_args, request: OperationRequest, read: ReadCall, metadata, call_metadata, warnings) -> tuple[Mapping[str, Any], dict[str, Any]]:
    from .blend_assignment import prepare as prepare_blend, notice, materialize_index, BlendAssignmentError
    try:
        blend_plan = prepare_blend(call_args, read=read, version=request.version)
    except BlendAssignmentError as exc:
        raise OperationContractError("INVALID_BLEND_ASSIGNMENT_OBSERVATION", str(exc)) from exc
    metadata["blend_assignment"] = blend_plan
    call_metadata["blend_assignment"] = notice(blend_plan)
    # Keep the raw request while sealing its documented native effect.
    call_args = materialize_index(call_args, len(blend_plan["before"]["assignments"]))
    if blend_plan["verification_scope"]["unobserved"]:
        warnings.append("Blend assignment execution remains effect-unverified for: " + ", ".join(blend_plan["verification_scope"]["unobserved"]))
    return call_args, {"kind": "blend-assignment", "uri": api, "version": request.version, **blend_plan}


def guard(*, prepared, call_args, read_call: ReadCall, version: str) -> Mapping[str, Any]:
    from .blend_assignment import observe as observe_blend, materialize_index, BlendAssignmentError
    plan = prepared.get("pre_state", {}).get("blend_assignment")
    if not isinstance(plan, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Blend assignment lacks its immutable observation")
    try:
        current = observe_blend(call_args["object"], call_args["child"], read=read_call, version=version)
    except BlendAssignmentError as exc:
        raise OperationContractError("STALE_BLEND_ASSIGNMENT", str(exc)) from exc
    if any(current[key] != value for key, value in plan["before"].items() if key != "native_assignments"):
        raise OperationContractError("STALE_BLEND_ASSIGNMENT", "Blend identities, owner membership or assignments changed after Preview")
    return materialize_index(call_args, len(current["assignments"]))


def verify(*, plan, read_call: ReadCall, readbacks, check, check_result_schema) -> tuple[str, str, bool]:
    from .blend_assignment import observe as observe_blend, compare as compare_blend, BlendAssignmentError
    check_result_schema(str(plan["uri"]), str(plan["version"]))
    def blend_read(uri, args, options):
        result = read_call(uri, args, options)
        readbacks.append({"uri": uri, "args": dict(args), "options": dict(options), "result": result})
        return result
    try:
        after = observe_blend(plan["before"]["track"]["id"], plan["before"]["child"]["id"], read=blend_read, version=plan["version"])
    except BlendAssignmentError as exc:
        check("Complete indexed Blend assignment readback is available", False, {"error": str(exc)})
    else:
        for item in compare_blend(plan, after):
            check(item["name"], item["passed"], item.get("evidence", {}))
    business_state_verified = not plan["verification_scope"]["unobserved"]
    success_status = "verified" if business_state_verified else "result_schema_checked"
    verification_strength = "blend_assignment_order_and_observed_preservation" if business_state_verified else "blend_assignment_partial_observation"
    return success_status, verification_strength, business_state_verified


def partial_outcome(outcome, plan) -> VerificationResult:
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
        "Blend assignment result and bounded observations were checked; complete effect remains unverified for the disclosed scope. Do not replay automatically.",
        outcome.verification_strength, False, plan["verification_scope"])
