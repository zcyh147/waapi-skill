"""Bind transport targets and verify creation, actions and removal by independent observations."""

from __future__ import annotations

from typing import Any, Mapping

from .builders.common import SemanticValidationError
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ROLE_VALIDATION_CONTRACT,
    ReadCall,
)
from .operation_object_reads import _PLUGIN_GUID
from .operation_readbacks import same_identity as _same_identity
from .operation_verification import VerificationResult, _execution_payload
from .runtime_inspection_business_contracts import (
    TRANSPORT_CREATE_URI,
    TRANSPORT_DESTROY_URI,
    TRANSPORT_EXECUTE_ACTION_URI,
    TRANSPORT_GET_STATE_URI,
)
from .transport_action import LIST as TRANSPORT_GET_LIST_URI


TRANSPORT_STATES = frozenset({"playing", "stopped", "paused"})


def _valid_transport_id(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and 0 <= value <= 0xFFFFFFFF


def _transport_list_rows(result: Mapping[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    value = result.get("list")
    if not isinstance(value, list) or not all(isinstance(item, Mapping) for item in value):
        return [], False
    rows = [dict(item) for item in value]
    return rows, all(_valid_transport_id(row.get("transport")) for row in rows)


def action_plan(common, args, strategy) -> dict[str, Any]:
    return {"kind": "transport-action-state", **common,
        "strategy": "operation_specific_readback", "base_result_strategy": strategy,
        "action": args["action"],
        **({"transport_id": args["transport"]} if "transport" in args else {})}


def creation_plan(common, args, strategy) -> dict[str, Any]:
    object_id = args.get("object")
    if not isinstance(object_id, str) or _PLUGIN_GUID.fullmatch(object_id) is None:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "Transport creation verification requires the selected object GUID.",
        )
    game_object_id = args.get("gameObject")
    if "gameObject" in args and (
        type(game_object_id) is not int or not 0 <= game_object_id <= 0xFFFFFFFFFFFFFFFF
    ):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "Transport creation verification requires an explicit uint64 Game Object ID.",
        )
    return {
        "kind": "transport-created",
        **common,
        "strategy": "operation_specific_readback",
        "base_result_strategy": strategy,
        "expected_object_id": object_id,
        **({"expected_game_object_id": game_object_id} if "gameObject" in args else {}),
    }


def removal_plan(common, api, args, strategy) -> dict[str, Any]:
    transport_id = args.get("transport")
    if not _valid_transport_id(transport_id):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "ak.wwise.core.transport.destroy requires a uint32 transport ID.",
            details={"api": api, "transport": transport_id},
        )
    return {
        "kind": "transport-destroyed",
        **common,
        "strategy": "operation_specific_readback",
        "base_result_strategy": strategy,
        "transport_id": transport_id,
    }


def prepare_action(*, metadata, call_args, request: OperationRequest, read: ReadCall, verification) -> None:
    from .transport_action import snapshot as transport_action_snapshot
    try:
        metadata["transport_action_before"] = transport_action_snapshot(call_args, version=request.version, read=read)
    except (ValueError, SemanticValidationError) as exc:
        raise OperationContractError("INVALID_TRANSPORT_OBSERVATION", str(exc)) from exc
    verification["before"] = metadata["transport_action_before"]


def guard_action(*, prepared, call_args, version, operation, read_call: ReadCall, readbacks) -> Mapping[str, Any] | None:
    from .transport_action import snapshot as transport_action_snapshot
    def action_guard_read(uri, args, options):
        result = read_call(uri, args, options)
        readbacks.append({"uri": uri, "args": dict(args), "options": dict(options), "result": result})
        return result
    before = prepared.get("pre_state", {}).get("transport_action_before")
    try:
        current = transport_action_snapshot(call_args, version=version, read=action_guard_read)
    except (ValueError, SemanticValidationError) as exc:
        current = {"error": str(exc)}
    if not isinstance(before, Mapping) or dict(before) != current:
        return {"contract": ROLE_VALIDATION_CONTRACT, "operation": operation, "ok": False,
            "status": "repreview_required", "assertions": [{"name": "Transport targets and toggle prestate remain unchanged",
                "passed": False, "evidence": {"expected": before, "actual": current,
                    "transport_mutation_dispatched": False}}], "readbacks": readbacks}
    return None


def verify_action(*, plan, assertions, readbacks, check, check_result_schema, verified_readback) -> tuple[str, str, bool]:
    from .transport_action import expected_state, snapshot as transport_action_snapshot
    uri, version, action = plan.get("uri"), plan.get("version"), plan.get("action")
    before = plan.get("before")
    if (uri != TRANSPORT_EXECUTE_ACTION_URI or not isinstance(version, str)
            or action not in {"play", "stop", "pause", "playStop", "playDirectly"}
            or not isinstance(before, Mapping) or not isinstance(before.get("targets"), list)):
        raise OperationContractError("INVALID_PREVIEW", "Transport action lacks its bound URI/version/action/targets.")
    business_state_verified = False
    success_status = "result_schema_checked"
    verification_strength = "bounded_transport_state_observation"
    check_result_schema(uri, version)
    args = {"action": "stop", **({"transport": plan["transport_id"]} if "transport_id" in plan else {})}
    def action_read(uri, args, options):
        return verified_readback(uri, args, version=version)
    try:
        current = transport_action_snapshot(args, version=version, read=action_read)
    except OperationContractError:
        raise
    except (ValueError, SemanticValidationError) as exc:
        check("Transport target associations remain observable", False, {"error": str(exc)})
        current = {"scope": before.get("scope"), "targets": []}
    expected_rows = [{key: row[key] for key in ("transport", "object", "gameObject")} for row in before["targets"]]
    same_targets = expected_rows == current["targets"] and before.get("scope") == current.get("scope")
    check("Transport target associations match the bounded Preview scope", same_targets,
        {"before": expected_rows, "observed": current["targets"]})
    observation = {"kind": "transport-action-observation", "action": action,
        "scope": before.get("scope"), "membership_matches": same_targets, "targets": []}
    if same_targets:
        for target in before["targets"]:
            native_id = target["transport"]
            observed = verified_readback(TRANSPORT_GET_STATE_URI, {"transport": native_id}, version=version)
            state = observed.get("state")
            expected, unresolved = expected_state(action, target)
            valid_state = isinstance(state, str) and state in TRANSPORT_STATES
            check("Selected transport has a valid observed state", valid_state, {"transport": native_id, "state": state})
            outcome = ("malformed" if not valid_state else "semantics_unresolved" if unresolved else
                "matched" if state == expected else "transient_play_unobserved" if expected == "playing" else "different_state")
            if outcome == "different_state":
                check("Selected transport matches the requested state at observation", False,
                    {"transport": native_id, "expected": expected, "observed": state})
            observation["targets"].append({"transport": native_id, "before_state": target.get("state"),
                "expected_state": expected, "observed_state": state, "outcome": outcome,
                **({"unresolved": unresolved} if unresolved else {})})
    readbacks.append(observation)
    business_state_verified = (bool(observation["targets"]) and same_targets
        and all(row["outcome"] == "matched" for row in observation["targets"])
        and all(item["passed"] for item in assertions))
    success_status = "verified" if business_state_verified else "result_schema_checked"
    return success_status, verification_strength, business_state_verified


def verify_creation(*, plan, execution_result, check, check_result_schema, verified_readback) -> None:
    uri = plan.get("uri")
    version = plan.get("version")
    expected_object = plan.get("expected_object_id")
    expected_game_object = plan.get("expected_game_object_id")
    if (
        uri != TRANSPORT_CREATE_URI
        or not isinstance(version, str)
        or not isinstance(expected_object, str)
        or _PLUGIN_GUID.fullmatch(expected_object) is None
        or ("expected_game_object_id" in plan and (
            type(expected_game_object) is not int
            or not 0 <= expected_game_object <= 0xFFFFFFFFFFFFFFFF
        ))
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Transport creation verification lacks its URI, version, selected object GUID, or explicit Game Object ID.",
        )
    check_result_schema(uri, version)
    transport_id = _execution_payload(execution_result).get("transport")
    valid_transport_id = _valid_transport_id(transport_id)
    check(
        "transport.create returned a uint32 transport ID",
        valid_transport_id,
        {"transport": transport_id},
    )
    if valid_transport_id:
        transport_list = verified_readback(TRANSPORT_GET_LIST_URI, {}, version=version)
        rows, list_shape_ok = _transport_list_rows(transport_list)
        check(
            "transport.getList returned transport rows with valid IDs",
            list_shape_ok,
            {"list": transport_list.get("list")},
        )
        matches = [row for row in rows if row.get("transport") == transport_id]
        check(
            "created transport ID appears exactly once in transport.getList",
            list_shape_ok and len(matches) == 1,
            {"transport": transport_id, "matches": matches},
        )
        if list_shape_ok and len(matches) == 1:
            actual_object = matches[0].get("object")
            check(
                "created transport controls the selected object GUID",
                isinstance(actual_object, str)
                and _PLUGIN_GUID.fullmatch(actual_object) is not None
                and _same_identity(actual_object, expected_object),
                {"expected": expected_object, "actual": actual_object},
            )
            if "expected_game_object_id" in plan:
                actual_game_object = matches[0].get("gameObject")
                check(
                    "created transport uses the explicit Game Object ID",
                    type(actual_game_object) is int
                    and actual_game_object == expected_game_object,
                    {"expected": expected_game_object, "actual": actual_game_object},
                )
        transport_state = verified_readback(
            TRANSPORT_GET_STATE_URI,
            {"transport": transport_id},
            version=version,
        )
        state = transport_state.get("state")
        check(
            "created transport ID resolves through transport.getState",
            isinstance(state, str) and state in TRANSPORT_STATES,
            {"transport": transport_id, "state": state},
        )


def verify_removal(*, plan, check, check_result_schema, verified_readback) -> None:
    uri = plan.get("uri")
    version = plan.get("version")
    transport_id = plan.get("transport_id")
    if (
        uri != TRANSPORT_DESTROY_URI
        or not isinstance(version, str)
        or not _valid_transport_id(transport_id)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Transport destruction verification lacks a valid uri/version/transport ID.",
        )
    check_result_schema(uri, version)
    transport_list = verified_readback(TRANSPORT_GET_LIST_URI, {}, version=version)
    rows, list_shape_ok = _transport_list_rows(transport_list)
    check(
        "transport.getList returned transport rows with valid IDs",
        list_shape_ok,
        {"list": transport_list.get("list")},
    )
    matches = [row for row in rows if row.get("transport") == transport_id]
    check(
        "destroyed transport ID is absent from transport.getList",
        list_shape_ok and not matches,
        {"transport": transport_id, "matches": matches},
    )


def action_outcome(outcome) -> VerificationResult:
    message = ("Requested transport states matched one bounded observation. Continuing playback, causality and an atomic all-transport snapshot are unverified."
        if outcome.business_state_verified else
        "The later transport observation did not establish every requested state. Transient playback may have ended before observation. State does not establish acoustic output or restart position. Do not replay the executed action.")
    return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
        outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified,
        {"comparison": "one_state_read_per_preview_target", "continuous_state_verified": False,
            "atomic_scope_verified": False, "causality_verified": False,
            "observation": next((dict(row) for row in outcome.readbacks if row.get("kind") == "transport-action-observation"), {})})
