"""Observe stored references separately from inherited values and compare typed fields."""

from __future__ import annotations

import math
import re
from typing import Any, Mapping

from .canonical import canonical_json_bytes
from .metadata_restrictions import condition_values_equal
from .operation_contracts import OperationContractError
from .operation_object_reads import _PLUGIN_GUID
from .operation_readbacks import (
    field_value as _field_value,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)


_REFERENCE_ACTIVATION_FIELD_NAME = re.compile(r"^[:_a-zA-Z0-9]+$")


def _stored_reference_clear_observation(field_name: str) -> dict[str, str]:
    return {"contract": "waapi-skill.stored-reference-clear/v1", "value_source": "local_stored",
        "field": field_name, "outcome": "stored reference cleared; an inherited reference may still apply"}


def _require_stored_reference_clear_observation(prepared: Mapping[str, Any]) -> str | None:
    plan = prepared.get("verification_plan", {})
    if not isinstance(plan, Mapping):
        return None
    if prepared.get("operation") != "object.setReference" or plan.get("expected_clear") is not True:
        return None
    field_name = plan.get("field")
    state = prepared.get("pre_state", {})
    before = state.get("field_before", {}) if isinstance(state, Mapping) else {}
    row = before.get("row", {}) if isinstance(before, Mapping) else {}
    if (not isinstance(field_name, str) or _REFERENCE_ACTIVATION_FIELD_NAME.fullmatch(field_name) is None
            or plan.get("reference_observation") != _stored_reference_clear_observation(field_name)
            or not isinstance(before, Mapping) or not isinstance(row, Mapping)
            or before.get("reference_observation") != plan["reference_observation"]
            or before.get("field") != field_name or "value" not in before or "resolved_value" not in before
            or f"@{field_name}" not in row or field_name not in row
            or not _reference_value_is_observed(before.get("value"))
            or not _reference_value_is_observed(before["resolved_value"])
            or not _native_snapshot_equal(before.get("value"), row[f"@{field_name}"])
            or not _native_snapshot_equal(before["resolved_value"], row[field_name])):
        raise OperationContractError("REFERENCE_CLEAR_REPREVIEW_REQUIRED",
            "A clear requires a fresh Preview with its directly stored reference bound; legacy resolved values cannot be reinterpreted as stored values.",
            details={"automatic_retry": False, "stored_reference_observation_required": True})
    return field_name


def _has_field(row: Mapping[str, Any], field_name: str) -> bool:
    return any(key in row for key in (field_name, f"@{field_name}", f"@@{field_name}"))


def _reference_value_is_observed(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, Mapping):
        if "id" not in value:
            return False
        if any(key in value and not isinstance(value[key], str) for key in ("id", "name", "type", "path")):
            return False
        # Pinned objectReturn reference objects permit additional properties.
        # Keep their JSON values intact inside the already bounded native read.
        try:
            canonical_json_bytes(dict(value))
        except (TypeError, ValueError, OverflowError, RecursionError):
            return False
        value = value["id"]
    return isinstance(value, str) and _PLUGIN_GUID.fullmatch(value) is not None


def _reference_value_is_null(value: Any) -> bool:
    if value is None:
        return True
    if not _reference_value_is_observed(value):
        return False
    identity = value["id"] if isinstance(value, Mapping) else value
    return (
        isinstance(identity, str)
        and identity.casefold()
        == "{00000000-0000-0000-0000-000000000000}"
    )


def _reference_requirement_matches(row: Mapping[str, Any], name: str, expected: Any) -> bool:
    if not _has_field(row, name):
        return False
    value = _field_value(row, name)
    if expected is None:
        return _reference_value_is_null(value)
    if isinstance(expected, list):
        return isinstance(value, list) and len(value) == len(expected) and all(
            isinstance(_reference_identity(actual), str) and _same_identity(_reference_identity(actual), identity)
            for actual, identity in zip(value, expected)
        )
    actual = _reference_identity(value)
    return isinstance(actual, str) and _PLUGIN_GUID.fullmatch(actual) is not None and _same_identity(actual, expected)


def _native_snapshot_equal(actual: Any, expected: Any) -> bool:
    """Keep native snapshot values exact while distinguishing Boolean scalars."""
    if isinstance(actual, Mapping) and isinstance(expected, Mapping):
        return actual.keys() == expected.keys() and all(
            _native_snapshot_equal(actual[key], expected[key]) for key in actual
        )
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _native_snapshot_equal(left, right) for left, right in zip(actual, expected)
        )
    return condition_values_equal(actual, expected)


def _typed_value_equal(actual: Any, expected: Any, metadata_type: str) -> bool:
    if metadata_type.lower() in {"bool", "boolean"} or isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is bool and type(expected) is bool and actual is expected
    if metadata_type.lower() in {"real32", "real64", "float", "double"}:
        if isinstance(actual, bool) or isinstance(expected, bool):
            return False
        if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
            return math.isclose(float(actual), float(expected), rel_tol=1e-6, abs_tol=1e-5)
    return actual == expected
