"""Plan, revalidate and verify exact SoundBank inclusion changes."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .builders.common import SemanticPreview
from .builders.identity import ResolvedObject
from .builders.soundbank import SoundBankBuilder
from .media_build_business_contracts import SOUNDBANK_GET_INCLUSIONS_URI
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ReadCall,
    _mapping_sequence,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_field_metadata import _non_empty_string
from .operation_identity import IDENTITY_ARGUMENT_SCHEMA, _require_exact_keys, _resolve_identity
from .operation_readbacks import (
    identity_key as _identity_key,
    reference_identity as _reference_identity,
)


INCLUSION_FILTERS = frozenset({"events", "structures", "media"})


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "soundbank.setInclusions": spec(
            "soundbank.setInclusions",
            "ak.wwise.core.soundbank.setInclusions",
            "soundbank",
            "Add, remove, or replace normalized SoundBank inclusions against a live pre-state snapshot.",
            ("soundbank", "mode", "inclusions"),
            argument_contract=_object_contract(
                ("soundbank", "mode", "inclusions"),
                {
                    "soundbank": IDENTITY_ARGUMENT_SCHEMA,
                    "mode": {"type": "string", "enum": ["add", "remove", "replace"]},
                    "inclusions": {
                        "type": "array",
                        "maxItems": 128,
                        "empty_allowed_when": {"mode": "replace"},
                        "items": _object_contract(
                            ("object", "filters"),
                            {
                                "object": IDENTITY_ARGUMENT_SCHEMA,
                                "filters": {
                                    "type": "array",
                                    "minItems": 1,
                                    "uniqueItems": True,
                                    "items": {"type": "string", "enum": ["events", "structures", "media"]},
                                },
                            },
                        ),
                    },
                },
            ),
            identity_arguments=("soundbank", "inclusions[].object"),
            constraints=(
                "replace is one transaction scoped only to the selected SoundBank: "
                "submit its complete desired post-state; omitted existing rows are "
                "removed without naming them, every other SoundBank is unaffected, "
                "and the list may be empty",
                "add upserts the complete filter row for each requested object while preserving other objects",
                "remove requires an exact live filter-row match and removes the requested object inclusion",
            ),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user directly describes additions, removals, replacement, or clearing of one live SoundBank's inclusion rows.",
                    "The user gives one SoundBank's complete desired final inclusion "
                    "set and asks to remove Debug or any other omitted rows; use one "
                    "replace transaction and never split that final-state request "
                    "into add and remove transactions.",
                ),
                avoid_when=(
                    "The user supplies SoundBank Definition TSV files and asks Wwise to process those files.",
                    "The Agent would need to invent a Definition TSV only to encode direct inclusion parameters.",
                ),
                preferred_over=(
                    (
                        "soundbank.processDefinitionFiles",
                        "the inclusion changes are expressed directly rather than through caller-owned Definition files",
                    ),
                ),
                choose_instead=(
                    (
                        "soundbank.processDefinitionFiles",
                        "existing caller-owned Definition TSV files are the requested source of truth",
                    ),
                ),
            ),
        ),
    }


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    roles: dict[str, ResolvedObject] = {}
    soundbank = _resolve_identity(arguments.get("soundbank"), role="soundbank", read=read)
    if soundbank.row.get("type") != "SoundBank":
        raise OperationContractError(
            "INVALID_TARGET_TYPE",
            "soundbank.setInclusions requires a live SoundBank object.",
            details={"actual_type": soundbank.row.get("type"), "soundbank": soundbank.as_dict()},
        )
    roles["soundbank"] = soundbank
    mode = _non_empty_string(arguments.get("mode"), field="mode")
    if mode not in {"add", "remove", "replace"}:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "soundbank.setInclusions mode must be add, remove, or replace.",
            details={"mode": mode},
        )
    requested_rows = _mapping_sequence(arguments.get("inclusions"), field="inclusions")
    if not requested_rows and mode != "replace":
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "Empty soundbank.setInclusions rows are allowed only with replace, where they clear the captured inclusion state.",
        )
    requested: dict[str, dict[str, Any]] = {}
    builder_rows: list[dict[str, Any]] = []
    for index, row in enumerate(requested_rows):
        _require_exact_keys(row, required=("object", "filters"), context=f"inclusions[{index}]")
        resolved = _resolve_identity(row.get("object"), role=f"inclusions[{index}].object", read=read)
        roles[f"inclusions[{index}].object"] = resolved
        key = _identity_key(resolved.object)
        if key in requested:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "soundbank.setInclusions inclusion objects must be unique.",
                details={"duplicate_object": resolved.object},
            )
        filters = _closed_inclusion_filters(row.get("filters"), field=f"inclusions[{index}].filters")
        requested[key] = {"object": resolved.object, "filters": set(filters)}
        builder_rows.append({"object": resolved.object, "filter": filters})
    before_result = read(SOUNDBANK_GET_INCLUSIONS_URI, {"soundbank": soundbank.object}, {})
    before = _inclusion_map(before_result)
    if mode == "remove":
        missing = sorted(key for key in requested if key not in before)
        mismatched = [
            {
                "object": key,
                "expected_live_filters": sorted(str(item) for item in before[key].get("filters", ())),
                "requested_filters": sorted(str(item) for item in requested[key].get("filters", ())),
            }
            for key in requested
            if key in before and set(before[key].get("filters", ())) != set(requested[key].get("filters", ()))
        ]
        if missing or mismatched:
            raise OperationContractError(
                "REMOVE_PRECONDITION_MISMATCH",
                "soundbank.setInclusions remove requires each requested object and its complete filter row to match live state exactly.",
                details={"missing_objects": missing, "filter_mismatches": mismatched},
            )
    expected = _apply_inclusion_mode(before, requested, mode=mode)
    before_rows = _inclusion_rows(before)
    expected_rows = _inclusion_rows(expected)
    if before_rows == expected_rows:
        raise OperationContractError(
            "NO_OP",
            "soundbank.setInclusions would not change the normalized live inclusion state.",
            details={"mode": mode, "pre_state": before_rows, "requested": _inclusion_rows(requested)},
        )
    preview = SoundBankBuilder(version=request.version).set_inclusions(
        soundbank=soundbank.object,
        operation=mode,
        inclusions=builder_rows,
    )
    verification = {
        "kind": "soundbank-inclusions-exact",
        "soundbank_id": soundbank.object,
        "mode": mode,
        "expected": expected_rows,
    }
    cleanup = {
        "kind": "restore-soundbank-inclusions-from-prestate",
        "description": "Manual cleanup may replace inclusions with the captured normalized pre-state after a new preview; no automatic rollback is attempted.",
        "automatic": False,
        "automatic_retry": False,
        "pre_state": before_rows,
    }
    state = {
        "soundbank_inclusions": {
            "soundbank_id": soundbank.object,
            "mode": mode,
            "before": before_rows,
            "requested": _inclusion_rows(requested),
            "expected": expected_rows,
        }
    }
    return preview, roles, state, verification, cleanup


def guard(*, pre_state, read_call: ReadCall, readbacks, assertions) -> None:
    inclusion_state = pre_state.get("soundbank_inclusions")
    if isinstance(inclusion_state, Mapping):
        soundbank_id = inclusion_state.get("soundbank_id")
        args = {"soundbank": soundbank_id}
        result = read_call(SOUNDBANK_GET_INCLUSIONS_URI, args, {})
        if not isinstance(result, Mapping):
            raise OperationContractError("INVALID_READBACK", "getInclusions execution guard must return an object.")
        actual = _inclusion_rows(_inclusion_map(result))
        expected = inclusion_state.get("before")
        readbacks.append({"role": "soundbank-inclusions", "uri": SOUNDBANK_GET_INCLUSIONS_URI, "args": args, "options": {}, "result": dict(result)})
        assertions.append(
            {
                "name": "soundbank inclusions pre-state unchanged",
                "passed": actual == expected,
                "evidence": {"expected": expected, "actual": actual},
            }
        )


def verify(*, plan: Mapping[str, Any], read_call: ReadCall, readbacks, check) -> None:
    soundbank_id = plan.get("soundbank_id")
    args = {"soundbank": soundbank_id}
    result = read_call(SOUNDBANK_GET_INCLUSIONS_URI, args, {})
    if not isinstance(result, Mapping):
        raise OperationContractError("INVALID_READBACK", "SoundBank inclusion verification must return an object.")
    actual = _inclusion_rows(_inclusion_map(result))
    readbacks.append({"uri": SOUNDBANK_GET_INCLUSIONS_URI, "args": args, "options": {}, "result": dict(result)})
    check(
        "SoundBank inclusions match computed post-state",
        actual == plan.get("expected"),
        {"mode": plan.get("mode"), "expected": plan.get("expected"), "actual": actual},
    )


def _closed_inclusion_filters(value: Any, *, field: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise OperationContractError("INVALID_ARGUMENT", f"{field} must be a non-empty JSON array.")
    if not all(isinstance(item, str) and item in INCLUSION_FILTERS for item in value):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"{field} accepts only events, structures, and media.",
            details={"filters": value, "supported": sorted(INCLUSION_FILTERS)},
        )
    if len(set(value)) != len(value):
        raise OperationContractError("INVALID_ARGUMENT", f"{field} must not contain duplicates.", details={"filters": value})
    return sorted(value)


def _inclusion_map(result: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    values = result.get("inclusions")
    if not isinstance(values, list) or not all(isinstance(item, Mapping) for item in values):
        raise OperationContractError(
            "INVALID_READBACK",
            "getInclusions result must contain an inclusions array of objects.",
            details={"result": dict(result)},
        )
    normalized: dict[str, dict[str, Any]] = {}
    for index, row_value in enumerate(values):
        row = dict(row_value)
        object_id = _reference_identity(row.get("object"))
        key = _identity_key(object_id)
        filters = _closed_inclusion_filters(row.get("filter"), field=f"getInclusions.inclusions[{index}].filter")
        entry = normalized.setdefault(key, {"object": object_id, "filters": set()})
        entry["filters"].update(filters)
    return normalized


def _apply_inclusion_mode(
    before: Mapping[str, Mapping[str, Any]],
    requested: Mapping[str, Mapping[str, Any]],
    *,
    mode: str,
) -> dict[str, dict[str, Any]]:
    if mode == "replace":
        return {
            key: {"object": value.get("object"), "filters": set(value.get("filters", ()))}
            for key, value in requested.items()
        }
    result = {
        key: {"object": value.get("object"), "filters": set(value.get("filters", ()))}
        for key, value in before.items()
    }
    for key, value in requested.items():
        filters = set(value.get("filters", ()))
        if mode == "add":
            result[key] = {"object": value.get("object"), "filters": filters}
        else:
            result.pop(key, None)
    return result


def _inclusion_rows(values: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"object": key, "filters": sorted(str(item) for item in value.get("filters", ()))}
        for key, value in sorted(values.items())
    ]
