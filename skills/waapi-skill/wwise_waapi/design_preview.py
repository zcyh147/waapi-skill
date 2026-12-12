"""One bounded, non-authorizing view of a fully prepared proposed change."""

from __future__ import annotations

from collections.abc import Mapping
from math import isfinite
from typing import Any

from .draft_authorization import transaction_capability
from .operation_registry import describe_operation


_TARGET = {"id", "name", "type", "path"}
_EXPECTED = {
    "kind", "expected_name", "expected_notes", "expected_value", "expected_parent",
    "field", "platform", "expected_target_id", "expected_clear", "expected_count", "expected_type", "expected_path",
    "expected_reference", "expected_platform", "object_id", "expected_minimum", "expected_maximum",
}
_LINK_EXPECTED = _EXPECTED | {"property", "expected_linked"}
_MAX_TARGETS = 8
_MAX_TEXT = 512


def _expected_keys(operation: str) -> set[str]:
    return _LINK_EXPECTED if operation == "object.setLinked" else _EXPECTED


def _fields(row: Mapping[str, Any], allowed: set[str]) -> dict[str, Any]:
    return {
        key: value for key, value in row.items()
        if key in allowed and (
            type(value) in (bool, int)
            or type(value) is float and isfinite(value)
            or isinstance(value, str) and len(value) <= _MAX_TEXT
        )
    }


def design_preview(operation: str, prepared: Mapping[str, Any]) -> dict[str, Any]:
    """Never serialize native dispatch, caller documents, handles, or proof authority."""
    before = prepared["pre_state"]
    roles = prepared["resolved_roles"]
    targets = [
        _fields(before[role], _TARGET)
        for role in list(roles)[:_MAX_TARGETS] if isinstance(before.get(role), Mapping)
    ]
    plan = prepared["verification_plan"]
    allowed = _expected_keys(operation)
    expected = _fields(plan, allowed)
    limitations = ["Proposed effects only. No execution or verification has occurred."]
    if len(roles) > len(targets) or any(
        key in allowed and key not in expected for key in plan
    ):
        limitations.append("Only bounded target and effect details are shown.")
    if "voice_source_staging" in before:
        limitations.append("Voice and localized Source creation require separate changes.")
    if before.get("source_copy_saved_proof", {}).get("status") == "baseline_save_pending":
        limitations.append(
            "Complete copy preservation requires saving all pending project changes. "
            "No Save was requested or performed."
        )
    if operation.startswith("ak."):
        schema = transaction_capability(prepared["version"], operation).schema
        effect = schema.get("description")
        if not isinstance(effect, str) or len(effect) > _MAX_TEXT:
            effect = operation
    else:
        effect = describe_operation(operation).summary
    children = []
    if operation == "waapi.undoGroup":
        calls = plan["execution_plan"]["calls"]
        for call in calls[:_MAX_TARGETS]:
            child = call.get("prepared_operation")
            if child is not None:
                children.append({
                    "operation": child["operation"],
                    "expected": _fields(child["verification_plan"], _expected_keys(child["operation"])),
                })
        if len(calls) > len(children):
            limitations.append("Additional child effects are outside this summary.")
    return {
        "operation": operation,
        "effect": effect,
        "children": children,
        "targets": targets,
        "expected": expected,
        "limitations": limitations,
    }


def validate_design_preview(review: Any) -> None:
    if not (
        isinstance(review, dict)
        and set(review) == {"operation", "effect", "targets", "expected", "limitations", "children"}
        and isinstance(review["children"], list)
        and len(review["children"]) <= _MAX_TARGETS
        and all(
            isinstance(row, dict) and set(row) == {"operation", "expected"}
            and isinstance(row["operation"], str)
            and isinstance(row["expected"], dict)
            and row["expected"] == _fields(row["expected"], _expected_keys(row["operation"]))
            for row in review["children"]
        )
        and isinstance(review["operation"], str)
        and isinstance(review["effect"], str)
        and isinstance(review["targets"], list)
        and len(review["targets"]) <= _MAX_TARGETS
        and all(isinstance(row, dict) and row == _fields(row, _TARGET) for row in review["targets"])
        and isinstance(review["expected"], dict)
        and review["expected"] == _fields(review["expected"], _expected_keys(review["operation"]))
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
