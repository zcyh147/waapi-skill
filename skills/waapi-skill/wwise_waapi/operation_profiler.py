"""Bind Profiler capture destinations and observe the returned user cursor time."""

from __future__ import annotations

from typing import Any

from .operation_contracts import OperationContractError, OperationRequest
from .operation_soundbank import SoundBankContractError
from .operation_verification import VerificationResult, _execution_payload
from .profiler_capture_artifact import (
    prepare_capture_artifact,
    validate_capture_artifact,
    verify_capture_artifact,
)
from .runtime_inspection_business_contracts import (
    PROFILER_CAPTURE_DATA_VERIFICATION,
    PROFILER_GET_CURSOR_TIME_URI,
    PROFILER_MOVE_CURSOR_URI,
    PROFILER_SET_CURSOR_TIME_URI,
)


def cursor_plan(common, strategy) -> dict[str, Any]:
    return {
        "kind": "profiler-user-cursor",
        **common,
        "strategy": "operation_specific_readback",
        "base_result_strategy": strategy,
    }


def prepare_capture(*, call_args, arguments, execution_contract, request: OperationRequest, warnings) -> dict[str, Any]:
    try:
        verification = prepare_capture_artifact(call_args, arguments["io_root"], execution_contract["io_audit"], request.version)
    except SoundBankContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    warnings.append("Capture save verifies only a nonempty created or content-changed destination and bounded output-directory file preservation. Native capture format and capture-data completeness remain unverified.")
    return verification


def guard_capture(*, prepared, call_args, arguments, execution_contract, version: str) -> None:
    try:
        validate_capture_artifact(prepared.get("verification_plan", {}), call_args,
            arguments["io_root"], execution_contract["io_audit"], version)
    except SoundBankContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc


def verify_capture(*, plan, assertions, readbacks, check, check_result_schema) -> tuple[str, str, bool]:
    success_status = "verified"
    check_result_schema(plan["uri"], plan["version"])
    business_state_verified = False
    verification_strength = "profiler_capture_artifact"
    try:
        observed = verify_capture_artifact(plan)
    except SoundBankContractError as exc:
        check("Exact authorized capture artifact can be observed safely", False, exc.as_dict())
    else:
        readbacks.append(observed)
        check("Exact authorized capture artifact was created or changed and is nonempty",
            observed["changed"] and observed["nonempty"], observed)
        business_state_verified = all(item.get("passed") is True for item in assertions)
    return success_status, verification_strength, business_state_verified


def verify_cursor(
    *,
    plan, execution_result, assertions, readbacks, check, check_result_schema, verified_readback,
) -> tuple[str, str, bool]:
    success_status = "verified"
    uri, version = plan.get("uri"), plan.get("version")
    if uri not in {PROFILER_MOVE_CURSOR_URI, PROFILER_SET_CURSOR_TIME_URI} or version != "2025.1":
        raise OperationContractError("INVALID_PREVIEW", "Profiler cursor verification lacks its matching URI/version.")
    business_state_verified = False
    verification_strength = "independent_profiler_user_cursor_observation"
    check_result_schema(uri, version)
    returned_time = _execution_payload(execution_result).get("return")
    valid_time = type(returned_time) is int and returned_time >= -1
    check("Profiler control returned an available time or the unavailable sentinel", valid_time,
        {"returned_time_ms": returned_time})
    if valid_time and all(item["passed"] for item in assertions):
        # One independent observation only. Native snapping, endpoints and
        # concurrent cursor changes do not imply the requested time survives.
        observed = verified_readback(PROFILER_GET_CURSOR_TIME_URI, {"cursor": "user"}, version=version)
        observed_time = observed.get("return")
        valid_observed_time = type(observed_time) is int and observed_time >= -1
        check("Profiler user-cursor read returned an available time or the unavailable sentinel", valid_observed_time,
            {"observed_time_ms": observed_time})
        observation = {"kind": "profiler-user-cursor-observation", "returned_time_ms": returned_time,
            "observed_time_ms": observed_time, "capture_data_verified": False,
            "outcome": "malformed"}
        if valid_observed_time and all(item["passed"] for item in assertions):
            if returned_time == -1 or observed_time == -1:
                success_status = "result_schema_checked"
                observation["outcome"] = "unavailable"
            else:
                matches = returned_time == observed_time
                observation["outcome"] = "matched" if matches else "changed"
                check("Independent user-cursor time matches the control's returned snapped time", matches,
                    {"returned_time_ms": returned_time, "observed_time_ms": observed_time})
                business_state_verified = matches and all(item["passed"] for item in assertions)
        readbacks.append(observation)
    return success_status, verification_strength, business_state_verified


def data_outcome(outcome) -> VerificationResult:
    message = (
        "Wwise acknowledged the submitted capture-data directives; the native result schema was checked. "
        if outcome.ok else
        "The capture-data control result did not match its native result schema. "
    ) + PROFILER_CAPTURE_DATA_VERIFICATION["boundary"] + " Do not replay the executed control."
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
        outcome.readbacks, message, outcome.verification_strength, False,
        dict(PROFILER_CAPTURE_DATA_VERIFICATION))


def capture_outcome(outcome, plan) -> VerificationResult:
    message = ("The exact authorized capture destination was created or content-changed and is nonempty. "
        if outcome.business_state_verified else
        "The exact authorized capture artifact could not be verified. Do not replay the executed save. ")
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
        message + "Native capture format validity, capture-data completeness, and unrelated file preservation remain unverified.",
        outcome.verification_strength, outcome.business_state_verified, plan["verification_scope"])


def cursor_outcome(outcome) -> VerificationResult:
    message = ("The user cursor matched the control's returned snapped time at one independent observation. "
        "Capture data completeness and a continuing cursor position are unverified."
        if outcome.business_state_verified else
        "The cursor was unavailable; its effect remains unverified. Do not replay the executed control."
        if outcome.status == "result_schema_checked" else
        "The control result or later user-cursor observation did not verify the cursor effect. "
        "A changed observation does not prove the control never took effect. Do not replay the executed control.")
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
        outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified,
        {"comparison": "one_user_cursor_read_against_returned_snapped_time",
            "continuing_cursor_position_verified": False,
            "cursor_observation": next((dict(row) for row in outcome.readbacks
                if row.get("kind") == "profiler-user-cursor-observation"), {"outcome": "malformed_control_result"})})
