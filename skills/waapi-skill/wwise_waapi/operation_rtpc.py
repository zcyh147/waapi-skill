"""RTPC edit declarations, preconditions and curve preservation."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from .builders.common import SemanticPreview
from .builders.identity import ResolvedObject
from .operation_contracts import (
    object_contract as _object_contract,
    OperationContractError,
    OperationRequest,
    ReadCall,
    selection_guidance as _selection_guidance,
)
from .operation_field_metadata import _read_property_info
from .operation_graph_arguments import _GRAPH_RESULT_BINDINGS_ARGUMENT_SCHEMA
from .operation_identity import _resolve_identity, IDENTITY_ARGUMENT_SCHEMA
from .operation_object import (
    materialize_waapi_rtpc,
    normalize_rtpc_descriptors,
    ObjectOperationContractError,
)
from .operation_object_reads import _valid_object_id
from .operation_preview import _closed_operation_preview, OBJECT_SET_URI
from .operation_readbacks import (
    identity_key as _identity_key,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)
from .operation_rtpc_rows import (
    _is_rtpc_control_input,
    _match_rtpc_pair,
    _read_graph_rtpc_rows,
    _read_rtpc_rows_with_evidence,
    _RTPC_CONTROL_INPUT_ARGUMENT_SCHEMA,
    _RTPC_POINT_ARGUMENT_SCHEMA,
    RTPC_MAX_LIST_ROWS,
    RTPC_SNAPSHOT_FIELDS,
)


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "object.setRTPC": spec(
            "object.setRTPC",
            OBJECT_SET_URI,
            "object-mutation",
            "Add or update one RTPC curve through a closed property, ControlInput, and point contract.",
            ("object", "property", "control_input", "points"),
            ("notes", "mode", "graph_result_bindings"),
            argument_contract=_object_contract(
                ("object", "property", "control_input", "points"),
                {
                    "object": IDENTITY_ARGUMENT_SCHEMA,
                    "property": {"type": "string", "minLength": 1},
                    "control_input": _RTPC_CONTROL_INPUT_ARGUMENT_SCHEMA,
                    "graph_result_bindings": _GRAPH_RESULT_BINDINGS_ARGUMENT_SCHEMA,
                    "points": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 256,
                        "items": _RTPC_POINT_ARGUMENT_SCHEMA,
                    },
                    "notes": {"type": "string"},
                    "mode": {
                        "type": "string",
                        "enum": ["add", "add_or_replace"],
                        "default": "add_or_replace",
                        "x-discloseDescription": True,
                        "description": (
                            "Use add_or_replace when the user asks to replace the "
                            "matching RTPC if present and add it if absent; use add "
                            "only when an existing exact property and ControlInput "
                            "match must fail."
                        ),
                    },
                },
                optional=("notes", "mode", "graph_result_bindings"),
            ),
            identity_arguments=("object", "control_input"),
            constraints=(
                "live getPropertyInfo must report RTPC support for the requested property",
                "the ControlInput is exactly one existing GameParameter/MIDI/Modulator identity or a new owned Modulator through selected class Field Handles",
                "a new owned input always adds a fresh pair, preserves other RTPC rows and obeys exclusive property cardinality",
                "new owned Time Curve X values are seconds within the explicit or fresh typed class-default Duration; this interim intent-preservation policy rejects outside points before writes without normalization and does not prove the complete native domain",
                "add appends one typed @RTPC row; add_or_replace updates one exact property/ControlInput match in place",
                "raw @RTPC rows and caller-authored listMode/replaceAll are never accepted",
                "the complete RTPC list is sealed before execution and read back after execution",
            ),
            supported_versions=("2022.1", "2023.1", "2024.1", "2025.1"),
            selection_guidance=_selection_guidance(
                use_when=("The user asks to add or update one RTPC curve.",),
                avoid_when=("The request is only a scalar property value with no ControlInput curve.",),
                preferred_over=(
                    ("object.setProperty", "the requested outcome is an RTPC curve"),
                    ("object.set", "the requested list mutation is an RTPC curve"),
                ),
            ),
        ),
    }


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
    prepare_graph: Callable,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Use the canonical graph preparer for owned inputs and retain the original operation."""
    raw_control = arguments.get("control_input")
    owned = isinstance(raw_control, Mapping) and "new_control_input" in raw_control
    if owned:
        node = {"rtpc": {key: arguments[key] for key in ("property", "control_input", "points", "notes") if key in arguments},
            "rtpc_mode": arguments.get("mode", "add_or_replace")}
        return prepare_graph(request, arguments={"objects": [{"object": arguments["object"],
            "lists": [{"name": "RTPC", "objects": [node]}]}],
            "graph_result_bindings": arguments["graph_result_bindings"]}, read=read)
    target = _resolve_identity(arguments.get("object"), role="object", read=read)
    control = _resolve_identity(raw_control, role="control_input", read=read)
    if not _is_rtpc_control_input(control.row.get("type")):
        raise OperationContractError(
            "INVALID_CONTROL_INPUT_TYPE",
            "RTPC ControlInput must resolve to a GameParameter, MIDI parameter, or Modulator object.",
            details={"control_input": control.as_dict()},
        )
    descriptor_payload = {
        "property": arguments.get("property"),
        "control_input": arguments.get("control_input"),
        "points": arguments.get("points"),
        **({"notes": arguments.get("notes")} if "notes" in arguments else {}),
    }
    try:
        descriptors = normalize_rtpc_descriptors(
            [descriptor_payload],
            request_path="$.arguments.rtpcs",
            max_rtpcs=1,
        )
    except ObjectOperationContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    descriptor = descriptors[0]
    info = _read_property_info(read, object_id=target.object, name=descriptor.property)
    rtpc_support = info.supports.get("rtpc")
    if not isinstance(rtpc_support, str) or rtpc_support.casefold() == "none":
        raise OperationContractError(
            "RTPC_UNSUPPORTED",
            "Live property metadata does not support an RTPC for this field.",
            details={"property": descriptor.property, "supports": dict(info.supports)},
        )
    mode = str(arguments.get("mode", "add_or_replace"))
    if mode not in {"add", "add_or_replace"}:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "object.setRTPC mode must be add or add_or_replace.",
            details={"mode": mode},
        )
    before_rows, rtpc_readbacks = _read_rtpc_rows_with_evidence(
        target.object,
        version=request.version,
        read=read,
    )
    matches = _match_rtpc_pair(before_rows, descriptor.property, control.object, mode=mode, rtpc_support=rtpc_support)

    action = "update" if matches else "add"
    if action == "add":
        if len(before_rows) >= RTPC_MAX_LIST_ROWS:
            raise OperationContractError(
                "RTPC_LIST_LIMIT_EXCEEDED",
                "Adding an RTPC would exceed the reviewed complete-list limit.",
                details={
                    "count": len(before_rows),
                    "limit": RTPC_MAX_LIST_ROWS,
                    "requested_action": action,
                },
            )
        dispatch_row = {
            "object": target.object,
            "@RTPC": [
                materialize_waapi_rtpc(
                    descriptor,
                    resolved_control_input=control.object,
                )
            ],
        }
    else:
        existing_id = matches[0].get("id")
        if not _valid_object_id(existing_id):
            raise OperationContractError(
                "INVALID_READBACK",
                "The matching RTPC row lacks a canonical GUID.",
                details={"row": matches[0]},
            )
        dispatch_row = {
            "object": existing_id,
            "@Curve": {
                "type": "Curve",
                "points": [point.as_dict() for point in descriptor.points],
            },
        }
        if descriptor.notes is not None:
            dispatch_row["notes"] = descriptor.notes

    dispatch_args = {
        "objects": [dispatch_row],
        "onNameConflict": "fail",
        "listMode": "append",
        "autoAddToSourceControl": False,
    }
    preview = _closed_operation_preview(
        uri=OBJECT_SET_URI,
        args=dispatch_args,
        options={"return": ["id", "name", "type", "path", "@RTPC", "@Curve"]},
        version=request.version,
        family="object-mutation",
        metadata={
            "closed_rtpc_operation": True,
            "action": action,
            "mode": mode,
            "property_info": info.as_dict(),
            "rtpc_support": rtpc_support,
            "raw_replace_all_allowed": False,
        },
    )
    rtpc_snapshot = {
        "object_id": target.object,
        "fields": list(RTPC_SNAPSHOT_FIELDS),
        "rows": before_rows,
        "readback_compatibility": [
            dict(item["compatibility_normalization"])
            for item in rtpc_readbacks
            if isinstance(item.get("compatibility_normalization"), Mapping)
        ],
    }
    verification = {
        "kind": "object-rtpc-state",
        "version": request.version,
        "object_id": target.object,
        "action": action,
        "existing_rtpc_id": matches[0].get("id") if matches else None,
        "property": descriptor.property,
        "control_input_id": control.object,
        "points": [point.as_dict() for point in descriptor.points],
        "notes_supplied": descriptor.notes is not None,
        "expected_notes": descriptor.notes,
        "before_rows": before_rows,
    }
    cleanup = {
        "kind": "retain-project-and-outputs",
        "automatic": False,
        "automatic_retry": False,
        "action": action,
        "snapshot": rtpc_snapshot,
    }
    return (
        preview,
        {"object": target, "control_input": control},
        {"rtpc_snapshot": rtpc_snapshot, "condition_metadata": {"object_id": target.object,
            "fields": [info.as_dict()]}},
        verification,
        cleanup,
    )


def guard(*, pre_state, prepared, read_call, readbacks, assertions):
    rtpc_snapshots, rtpc_expected = {}, {}
    for spec in pre_state.get("graph_rtpc_guards", []):
        guard = spec["rtpc_property_guard"]
        scope = {key: guard[key] for key in ("object_id", "class_id") if key in guard}
        info = _read_property_info(read_call, **scope, name=guard["property"])
        assertions.append({"name": "RTPC owner property metadata remains unchanged", "passed": info.as_dict() == guard["metadata"],
            "evidence": {"expected": guard["metadata"], "actual": info.as_dict()}})
        if spec.get("rtpc_list_guard"):
            guard = spec["rtpc_list_guard"]
            key = (_identity_key(guard["owner_id"]), guard["version"], guard["class_id"])
            if key in rtpc_expected:
                if rtpc_expected[key] != guard["before"]:
                    raise OperationContractError("INVALID_PREVIEW", "One RTPC owner has conflicting sealed snapshots.")
                continue
            rtpc_expected[key] = guard["before"]
            actual = _read_graph_rtpc_rows(guard["owner_id"], version=guard["version"], class_id=guard["class_id"], read=read_call, snapshot_cache=rtpc_snapshots)
            assertions.append({"name": "graph complete RTPC list pre-state unchanged", "passed": actual == guard["before"],
                "evidence": {"expected": guard["before"], "actual": actual}})

    rtpc_snapshot = pre_state.get("rtpc_snapshot") if isinstance(pre_state, Mapping) else None
    if isinstance(rtpc_snapshot, Mapping):
        request_payload = prepared.get("request")
        version = (
            request_payload.get("version")
            if isinstance(request_payload, Mapping)
            else None
        )
        object_id = rtpc_snapshot.get("object_id")
        fields = rtpc_snapshot.get("fields")
        expected = rtpc_snapshot.get("rows")
        if (
            not isinstance(version, str)
            or not _valid_object_id(object_id)
            or fields != list(RTPC_SNAPSHOT_FIELDS)
            or not isinstance(expected, list)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "RTPC precondition snapshot is malformed.",
            )
        actual, rtpc_readbacks = _read_rtpc_rows_with_evidence(
            object_id,
            version=version,
            read=read_call,
        )
        readbacks.extend(rtpc_readbacks)
        assertions.append(
            {
                "name": "complete RTPC list pre-state unchanged",
                "passed": actual == expected,
                "evidence": {"expected": expected, "actual": actual},
            }
        )


def verify(*, plan, check_result_schema, read_call, readbacks, check):
    version = plan.get("version")
    object_id = plan.get("object_id")
    action = plan.get("action")
    property_name = plan.get("property")
    control_input_id = plan.get("control_input_id")
    expected_points = plan.get("points")
    before_rows = plan.get("before_rows")
    if (
        not isinstance(version, str)
        or not _valid_object_id(object_id)
        or action not in {"add", "update"}
        or not isinstance(property_name, str)
        or not _valid_object_id(control_input_id)
        or not isinstance(expected_points, list)
        or not isinstance(before_rows, list)
        or not all(isinstance(row, Mapping) for row in before_rows)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "RTPC verification plan is malformed.",
        )
    check_result_schema(OBJECT_SET_URI, version)
    actual_rows, rtpc_readbacks = _read_rtpc_rows_with_evidence(
        object_id,
        version=version,
        read=read_call,
    )
    readbacks.extend(rtpc_readbacks)
    before_by_id = {
        _identity_key(row.get("id")): dict(row)
        for row in before_rows
        if _valid_object_id(row.get("id"))
    }
    actual_by_id = {
        _identity_key(row.get("id")): dict(row)
        for row in actual_rows
        if _valid_object_id(row.get("id"))
    }
    check(
        "RTPC readback has unique canonical GUIDs",
        len(actual_by_id) == len(actual_rows),
        actual_rows,
    )
    matches = [
        row
        for row in actual_rows
        if row.get("@PropertyName") == property_name
        and _same_identity(
            _reference_identity(row.get("@ControlInput")),
            control_input_id,
        )
    ]
    check(
        "exactly one RTPC matches the requested property and ControlInput",
        len(matches) == 1,
        matches,
    )
    if action == "add":
        check(
            "RTPC add preserved every prior row and added exactly one GUID",
            len(actual_by_id) == len(before_by_id) + 1
            and all(actual_by_id.get(key) == row for key, row in before_by_id.items()),
            {
                "before_ids": sorted(before_by_id),
                "actual_ids": sorted(actual_by_id),
            },
        )
    else:
        existing_id = plan.get("existing_rtpc_id")
        existing_key = _identity_key(existing_id) if _valid_object_id(existing_id) else None
        check(
            "RTPC update retained the complete GUID set",
            existing_key is not None and set(actual_by_id) == set(before_by_id),
            {
                "before_ids": sorted(before_by_id),
                "actual_ids": sorted(actual_by_id),
                "existing_id": existing_id,
            },
        )
        untouched = {
            key: row
            for key, row in before_by_id.items()
            if key != existing_key
        }
        check(
            "RTPC update left every other list row unchanged",
            all(actual_by_id.get(key) == row for key, row in untouched.items()),
            {
                "untouched_ids": sorted(untouched),
                "changed_ids": sorted(
                    key
                    for key, row in untouched.items()
                    if actual_by_id.get(key) != row
                ),
            },
        )
        if len(matches) == 1:
            check(
                "RTPC update retained the matched RTPC GUID",
                _same_identity(matches[0].get("id"), existing_id),
                {"expected": existing_id, "actual": matches[0].get("id")},
            )
    if len(matches) == 1:
        curve = matches[0].get("@Curve")
        actual_points = curve.get("points") if isinstance(curve, Mapping) else None
        check(
            "RTPC curve points match exactly",
            actual_points == expected_points,
            {"expected": expected_points, "actual": actual_points},
        )
        if plan.get("notes_supplied") is True:
            check(
                "RTPC notes match exactly",
                matches[0].get("notes") == plan.get("expected_notes"),
                {
                    "expected": plan.get("expected_notes"),
                    "actual": matches[0].get("notes"),
                },
            )


def verify_graph(*, specs, read_call, read_renamed_owner, check):
    rtpc_guards = [spec for spec in specs if spec.get("rtpc_binding")]
    rtpc_snapshots, rtpc_verified = {}, set()
    for spec in rtpc_guards:
        guard = spec["rtpc_property_guard"]
        scope = {key: guard[key] for key in ("object_id", "class_id") if key in guard}
        current = _read_property_info(read_call, **scope, name=guard["property"])
        check("RTPC owner property support remains unchanged", current.as_dict() == guard["metadata"], current.as_dict())
        guard = spec.get("rtpc_list_guard")
        if not guard or spec.get("list_mode") == "replaceAll":
            continue
        key = (_identity_key(guard["owner_id"]), guard["version"], guard["class_id"])
        if key in rtpc_verified:
            continue
        rtpc_verified.add(key)
        actual = _read_graph_rtpc_rows(guard["owner_id"], version=guard["version"], class_id=guard["class_id"], read=read_call, snapshot_cache=rtpc_snapshots)
        requested = {row.get("preexisting_id") for row in rtpc_guards if row.get("rtpc_list_guard")
            and (_identity_key(row["rtpc_list_guard"]["owner_id"]), row["rtpc_list_guard"]["version"],
                row["rtpc_list_guard"]["class_id"]) == key}
        for before in guard["before"]:
            if before["id"] in requested:
                continue
            matches = [row for row in actual if _same_identity(row["id"], before["id"])]
            from .object_graph_paths import expected_snapshot
            try:
                expected = expected_snapshot(dict(before), edits=specs, read_row=read_renamed_owner)
            except (ValueError, KeyError, TypeError) as exc:
                check("unrequested RTPC path intent is bound", False, {"error": str(exc)})
                continue
            check("unrequested RTPC complete state and curve remain unchanged", matches == [expected],
                {"before": before, "expected": expected, "after": matches})
