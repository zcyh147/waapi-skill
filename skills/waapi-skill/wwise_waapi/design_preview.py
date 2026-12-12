"""One bounded, non-authorizing view of a fully prepared proposed change."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .canonical import canonical_json_bytes
from .design_graph import GRAPH_OPERATIONS, MAX_ROWS, MAX_TEXT, graph_effects, scalar, valid_graph
from .draft_authorization import transaction_capability
from .operation_registry import describe_operation


_TARGET = {"id", "name", "type", "path"}
_EXPECTED = {
    "kind", "expected_name", "expected_notes", "expected_value", "expected_parent",
    "field", "platform", "expected_target_id", "expected_clear", "expected_count", "expected_type", "expected_path",
    "expected_reference", "expected_platform", "object_id", "expected_minimum", "expected_maximum",
}
_TRANSFER_FIELDS = {"source_id", "expected_parent_id", "expected_parent_path", "on_name_conflict",
                    "destination_replacement_count"}
_SOURCE_CONTROL = {
    "object.create": ("auto_add_to_source_control",),
    "object.set": ("auto_add_to_source_control",),
    "object.copy": ("auto_add_to_source_control", "auto_check_out_to_source_control"),
    "object.move": ("auto_check_out_to_source_control",),
    "object.delete": ("auto_check_out_to_source_control",),
}
_PLAN_FIELDS = {
    "object-linked-state": {"property", "expected_linked"},
    "copied-guid-under-parent": _TRANSFER_FIELDS,
    "moved-guid-under-parent": _TRANSFER_FIELDS,
    "project-setting-state": {"expected_active_source_id"},
    "remote-connection-state": {"expected_connected"},
    "transport-created": {"expected_object_id"},
    "soundengine-state-effect": {"expected_value_id"},
    "switch-assignment-pair": {"switch_container_id", "child_id", "state_or_switch_id", "should_exist"},
    "object-rtpc-state": {"action", "mode", "property", "control_input_id"},
    "soundbank-inclusions-exact": {"mode", "soundbank_id"},
}
_GRAPH_DETAILS = {"nodes", "node_count", "replaced_object_count", "replaced_list_object_count"}
_MAX_CHILD_BYTES = 32 * 1024


def _expected_keys(operation: str, kind: str) -> set[str]:
    if kind == "object-linked-state" and operation != "object.setLinked":
        return _EXPECTED
    if operation in GRAPH_OPERATIONS and kind == GRAPH_OPERATIONS[operation]:
        return _EXPECTED | {"on_name_conflict", "parent_id", "list"}
    return _EXPECTED.union(_PLAN_FIELDS.get(kind, ()))


def _fields(row: Mapping[str, Any], allowed: set[str]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key in allowed and scalar(value)}


def _effect(operation: str, prepared: Mapping[str, Any], limitations: set[str]) -> dict[str, Any]:
    before = prepared["pre_state"]
    roles = prepared["resolved_roles"]
    targets = []
    partial = len(roles) > MAX_ROWS
    for role in list(roles)[:MAX_ROWS]:
        row = before.get(role)
        if not isinstance(row, Mapping):
            partial = True
            continue
        target = _fields(row, _TARGET)
        if not target or _TARGET.intersection(row).difference(target):
            partial = True
        targets.append(target)
    plan = prepared["verification_plan"]
    allowed = _expected_keys(operation, plan["kind"])
    expected = _fields(plan, allowed)
    # Source control is a requested side effect, not a readback postcondition.
    arguments = prepared.get("request", {}).get("arguments", {})
    for flag in _SOURCE_CONTROL.get(operation, ()):
        if arguments.get(flag) is True:
            expected[flag] = True
    if operation in {"object.copy", "object.move"} and plan.get("on_name_conflict") == "replace":
        snapshot = before["copy_move_collision_guard"]["replacement_snapshot"]
        expected["destination_replacement_count"] = len(snapshot)
        if snapshot:
            limitations.add("Replacing the destination cannot restore the previous object IDs.")
    if operation in GRAPH_OPERATIONS and plan["kind"] == GRAPH_OPERATIONS[operation]:
        expected.update(graph_effects(plan, before, limitations))
    if partial or any(
        (key in allowed or key.startswith("expected_")) and value is not None and key not in expected
        for key, value in plan.items()
    ):
        limitations.add("Only bounded target and effect details are shown.")
    if operation != "waapi.undoGroup" and set(expected) == {"kind"}:
        limitations.add("Only the operation and available targets are shown. Individual changes are omitted.")
    if plan["kind"] == "object-rtpc-state":
        limitations.add("Curve points are omitted.")
    if plan["kind"] == "soundbank-inclusions-exact":
        limitations.add("Individual SoundBank inclusion entries are omitted.")
    if "voice_source_staging" in before:
        limitations.add("Voice and localized Source creation require separate changes.")
    if before.get("source_copy_saved_proof", {}).get("status") == "baseline_save_pending":
        limitations.add(
            "Complete copy preservation requires saving all pending project changes. "
            "No Save was requested or performed."
        )
    return {"operation": operation, "targets": targets, "expected": expected}


def design_preview(operation: str, prepared: Mapping[str, Any]) -> dict[str, Any]:
    """Never serialize native dispatch, caller documents, handles, or proof authority."""
    limitations: set[str] = set()
    review = _effect(operation, prepared, limitations)
    if operation.startswith("ak."):
        schema = transaction_capability(prepared["version"], operation).schema
        effect = schema.get("description")
        if not isinstance(effect, str) or len(effect) > MAX_TEXT:
            effect = operation
    else:
        effect = describe_operation(operation).summary
    children = []
    if operation == "waapi.undoGroup":
        calls = prepared["verification_plan"]["execution_plan"]["calls"]
        remaining = _MAX_CHILD_BYTES - 2  # JSON array brackets
        for call in calls[:MAX_ROWS]:
            child = call.get("prepared_operation")
            if child is None:
                continue
            detail = _effect(child["operation"], child, limitations)
            remaining -= len(canonical_json_bytes(detail)) + int(bool(children))
            if remaining < 0:
                break
            children.append(detail)
        if len(calls) > len(children):
            limitations.add("Additional child effects are outside this summary.")
    return {
        "operation": operation, "effect": effect, "children": children,
        "targets": review["targets"], "expected": review["expected"],
        "limitations": ["Proposed effects only. No execution or verification has occurred.", *sorted(limitations)],
    }


def _valid_effect(row: Mapping[str, Any]) -> bool:
    operation, expected = row["operation"], row["expected"]
    if not isinstance(operation, str) or not isinstance(expected, dict):
        return False
    targets = row.get("targets", [])
    if not (isinstance(targets, list) and len(targets) <= MAX_ROWS
            and all(isinstance(item, dict) and item == _fields(item, _TARGET) for item in targets)):
        return False
    kind = expected.get("kind")
    if not isinstance(kind, str):
        return False
    for flag in _SOURCE_CONTROL.get(operation, ()):
        if flag in expected and expected[flag] is not True:
            return False
    if "destination_replacement_count" in expected:
        count = expected["destination_replacement_count"]
        if type(count) is not int or count < 0 or expected.get("on_name_conflict") != "replace":
            return False
    allowed = _expected_keys(operation, kind)
    if _GRAPH_DETAILS.intersection(expected):
        if operation not in GRAPH_OPERATIONS or kind != GRAPH_OPERATIONS[operation] or not valid_graph(expected):
            return False
        expected = {k: v for k, v in expected.items() if k not in _GRAPH_DETAILS}
    return expected == _fields(expected, allowed.union(_SOURCE_CONTROL.get(operation, ())))


def validate_design_preview(review: Any) -> None:
    # Older checked drafts contain scalar effects only and no child targets.
    if not (
        isinstance(review, dict)
        and set(review) == {"operation", "effect", "targets", "expected", "limitations", "children"}
        and _valid_effect(review)
        and isinstance(review["children"], list)
        and len(review["children"]) <= MAX_ROWS
        and all(
            isinstance(row, dict)
            and set(row) in ({"operation", "expected"}, {"operation", "expected", "targets"})
            and _valid_effect(row)
            for row in review["children"]
        )
        and (not any("targets" in row or "nodes" in row["expected"] for row in review["children"])
             or len(canonical_json_bytes(review["children"])) <= _MAX_CHILD_BYTES)
        and isinstance(review["effect"], str)
        and isinstance(review["limitations"], list)
        and all(isinstance(text, str) for text in review["limitations"])
    ):
        raise ValueError("invalid Design Preview")


def design_start(start: Mapping[str, Any]) -> dict[str, Any]:
    """Bind intent before the Gateway signs or formats a start command."""
    for key in ("gateway_argv", "gateway_argv_after_preconditions"):
        if key in start and start[key][:1] == ["draft-start"]:
            return {**start, key: [*start[key], "--design"]}
    raise ValueError("Design Preview requires a Draft start route.")


def design_receipt(command: str, review: Mapping[str, Any], *, offline: bool = False) -> dict[str, Any]:
    return {
        "contract": "waapi-skill.gateway-result/v1",
        "command": command,
        "ok": True,
        "offline": offline,
        "status": "design_preview",
        "executed": False,
        "change_requested": False,
        "design_preview": dict(review),
        "agent_result": dict(review),
    }
