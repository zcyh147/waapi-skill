"""Copy and move previews, collision checks, Source proofs and destination readbacks."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Mapping, TypeVar

from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .builders.object_mutation import ObjectMutationBuilder
from .identity_limits import MULTI_IDENTITY_READ_MAX_IDS
from .object_lifecycle_graph import (
    capture_lifecycle_graph,
    lifecycle_graph_matches,
    lifecycle_snapshot_equal,
    LifecycleGraphError,
)
from .operation_contracts import (
    object_contract as _object_contract,
    OperationContractError,
    OperationRequest,
    ReadCall,
)
from .operation_delete import _reject_protected_delete
from .operation_field_values import _native_snapshot_equal
from .operation_identity import _resolve_identity, IDENTITY_ARGUMENT_SCHEMA, IDENTITY_RETURN_FIELDS
from .operation_import import (
    AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS,
    ImportContractError,
    normalize_auto_check_out_to_source_control,
)
from .operation_object_reads import (
    _absolute_live_object_path,
    _bounded_multi_identity_read,
    _is_strict_descendant_object_path,
    _object_class_matches,
    _read_object_path_rows,
    _read_object_type_catalog,
    _require_object_class_id,
    _resolve_import_audio_source_class,
)
from .operation_object_text import _reject_non_intrinsic_object_name_operation
from .operation_readbacks import (
    identity_key as _identity_key,
    object_rows as _rows,
    parent_value as _parent_value,
    same_identity as _same_identity,
)
from .operation_replacement import (
    _reject_protected_replace_boundary,
    OBJECT_REPLACE_SNAPSHOT_FIELDS,
)
from .operation_verification import _execution_result_id, _verification, VerificationResult
from .source_copy_observations import capture_source_copy, source_copy_scope, verify_source_copy


_Spec = TypeVar("_Spec")
_OBJECT_MUTATION_AUTO_CHECK_OUT_SCHEMA: Mapping[str, Any] = {
    "type": "boolean",
    "default": False,
    "supported_versions": list(AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS),
    "description": (
        "Ask Wwise to check out affected source-control files before the object "
        "mutation. Omission defaults to false; explicit use is accepted only "
        "in Wwise 2023.1-2025.1."
    ),
}
_COPY_AUTO_ADD_SCHEMA: Mapping[str, Any] = {
    "type": "boolean",
    "default": False,
    "supported_versions": list(AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS),
    "description": (
        "Ask Wwise to add affected work units to source control after copy. "
        "Omission defaults to false; explicit use is accepted only in Wwise "
        "2023.1-2025.1."
    ),
}


def _prepare_source_transfer_parent(source, parent, *, version, read):
    """Certify an existing Source/Sound transfer, without a constructor claim."""
    if parent.row.get("type") != "Sound":
        raise OperationContractError("INVALID_TRANSFER_PARENT_TYPE", "An existing Source requires an exact Sound destination.")
    batch = _bounded_multi_identity_read([source.object, parent.object], fields=(*IDENTITY_RETURN_FIELDS, "classId"),
        read=read, context="Source transfer class identities")
    if not batch["exact"]:
        raise OperationContractError("INVALID_READBACK", "Source transfer class identities must resolve exactly once.")
    resolved = []
    for target in (source, parent):
        row, = batch["rows_by_key"][_identity_key(target.object)]
        if any(not _native_snapshot_equal(row.get(key), target.row.get(key)) for key in IDENTITY_RETURN_FIELDS):
            raise OperationContractError("INVALID_READBACK", "Source transfer identity changed during preparation.")
        _require_object_class_id(row.get("classId"))
        resolved.append(replace(target, row=dict(row)))
    source, parent = resolved
    catalog = _read_object_type_catalog(read)
    selected = []
    for target in resolved:
        matches = [row for row in catalog if row.class_id == target.row["classId"]]
        if len(matches) != 1:
            raise OperationContractError("INVALID_OBJECT_TYPE", "A Source transfer class must have one exact live getTypes row.")
        selected.append(matches[0])
    source_class, parent_class = selected
    if parent_class.name != "Sound" or parent_class.type != "WObject":
        raise OperationContractError("INVALID_TARGET_TYPE", "Source destination type contradicts its live Sound class.")
    if source.row["type"] == "AudioFileSource":
        if source_class != _resolve_import_audio_source_class(version, catalog=catalog):
            raise OperationContractError("INVALID_TARGET_TYPE", "File Source contradicts its version-pinned live class.")
    elif source_class.type != "Source":
        raise OperationContractError("INVALID_TARGET_TYPE", "Source/SourcePlugin requires its exact live Source category class.")
    return source, parent, {"class_metadata": [row.as_dict() for row in selected],
        "objects": [{key: target.row[key] for key in ("id", "type", "classId")} for target in resolved]}


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "object.copy": spec(
            "object.copy",
            "ak.wwise.core.object.copy",
            "object-mutation",
            "Copy one object under one parent.",
            ("object", "parent"),
            ("on_name_conflict", "auto_add_to_source_control", "auto_check_out_to_source_control", "verify_saved_source"),
            argument_contract=_object_contract(
                ("object", "parent"),
                {
                    "object": IDENTITY_ARGUMENT_SCHEMA,
                    "parent": IDENTITY_ARGUMENT_SCHEMA,
                    "on_name_conflict": {"type": "string", "enum": ["fail", "rename", "replace"]},
                    "auto_add_to_source_control": _COPY_AUTO_ADD_SCHEMA,
                    "auto_check_out_to_source_control": _OBJECT_MUTATION_AUTO_CHECK_OUT_SCHEMA,
                    "verify_saved_source": {"type": "boolean"},
                },
                optional=("on_name_conflict", "auto_add_to_source_control", "auto_check_out_to_source_control", "verify_saved_source"),
            ),
            identity_arguments=("object", "parent"),
            constraints=(
                "the returned copy GUID is captured and verified under the requested parent",
                "objects without an intrinsic name fail before preview because they cannot support the closed name-collision proof",
            ),
        ),
        "object.move": spec(
            "object.move",
            "ak.wwise.core.object.move",
            "object-mutation",
            "Move one object under one parent.",
            ("object", "parent"),
            ("on_name_conflict", "auto_check_out_to_source_control"),
            argument_contract=_object_contract(
                ("object", "parent"),
                {
                    "object": IDENTITY_ARGUMENT_SCHEMA,
                    "parent": IDENTITY_ARGUMENT_SCHEMA,
                    "on_name_conflict": {"type": "string", "enum": ["fail", "rename", "replace"]},
                    "auto_check_out_to_source_control": _OBJECT_MUTATION_AUTO_CHECK_OUT_SCHEMA,
                },
                optional=("on_name_conflict", "auto_check_out_to_source_control"),
            ),
            identity_arguments=("object", "parent"),
            constraints=(
                "the source GUID is preserved and its new parent/path are verified",
                "objects without an intrinsic name fail before preview because they cannot support the closed name-collision proof",
            ),
        ),
    }


def prepare(request: OperationRequest, *, arguments: Mapping[str, Any], read: ReadCall, copy_proof_context):
    roles: dict[str, ResolvedObject] = {}
    metadata: dict[str, Any] = {}
    source = _resolve_identity(arguments["object"], role="object", read=read)
    parent = _resolve_identity(arguments["parent"], role="parent", read=read)
    if _same_identity(source.object, parent.object):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "object and parent must identify different live objects.",
        )
    # Matching Console probes accept this move in 2021/22 but reject it
    # natively in 2023–25. Creation ownership does not imply reparenting
    # capability. Keep copy and same-group behavior separate.
    if (
        request.operation == "object.move"
        and request.version in {"2023.1", "2024.1", "2025.1"}
        and source.row.get("type") in {"State", "Switch"}
        and not _same_identity(_parent_value(source.row.get("parent")), parent.object)
    ):
        raise OperationContractError(
            "GAME_SYNC_REPARENT_UNSUPPORTED",
            "This Wwise version does not support moving an existing State or Switch to another group.",
            details={
                "operation": request.operation,
                "version": request.version,
                "object_id": source.object,
                "object_type": source.row.get("type"),
                "source_parent_id": _parent_value(source.row.get("parent")),
                "destination_parent_id": parent.object,
                "destination_parent_type": parent.row.get("type"),
                "repair": "Keep the value in its current group; do not retry this move or replace it with automatic copy/delete/recreation.",
            },
        )
    _reject_protected_delete(source)
    if source.row.get("type") in {"Source", "SourcePlugin", "AudioFileSource"}:
        source, parent, metadata["source_transfer_parent_guard"] = _prepare_source_transfer_parent(
            source, parent, version=request.version, read=read)
    elif arguments.get("verify_saved_source") is True:
        raise OperationContractError(
            "SOURCE_COPY_SAVED_PROOF_UNAVAILABLE",
            "Saved Source preservation proof requires copying a Source object.",
        )
    roles.update({"object": source, "parent": parent})
    conflict = str(arguments.get("on_name_conflict", "fail"))
    source_name = source.row.get("name")
    parent_path = parent.row.get("path")
    _reject_non_intrinsic_object_name_operation(
        source,
        operation=request.operation,
        version=request.version,
    )
    if not isinstance(source_name, str) or not source_name or not isinstance(parent_path, str):
        raise OperationContractError(
            "INVALID_READBACK",
            "copy/move collision review requires live source name and parent path evidence.",
        )
    collision_path = parent_path.rstrip("\\") + "\\" + source_name
    collision_rows = _read_object_path_rows(
        collision_path,
        fields=IDENTITY_RETURN_FIELDS,
        read=read,
    )
    if len(collision_rows) > 1:
        raise OperationContractError(
            "AMBIGUOUS_COLLISION",
            "copy/move destination path must resolve to at most one object.",
            details={"path": collision_path, "rows": collision_rows},
        )
    if conflict == "fail" and collision_rows:
        raise OperationContractError(
            "NAME_COLLISION",
            "copy/move destination already contains the source name; choose rename or another parent.",
            details={"path": collision_path, "rows": collision_rows},
        )
    metadata["copy_move_collision_guard"] = {
        "path": collision_path,
        "rows": collision_rows,
    }
    lifecycle_source: list[dict[str, Any]] = []
    lifecycle_replaced: list[dict[str, Any]] = []
    if conflict == "replace":
        source_path = _absolute_live_object_path(source.row.get("path"), field="object.path")
        if (_same_identity(_parent_value(source.row.get("parent")), parent.object)
                or _is_strict_descendant_object_path(parent_path, source_path)):
            raise OperationContractError("INVALID_REPLACEMENT_TOPOLOGY", "Replacement destination cannot be the source's current parent or lie inside its subtree.")
        try:
            lifecycle_source = capture_lifecycle_graph(source.object, read=read, version=request.version)
            if collision_rows:
                collision_row = collision_rows[0]
                collision = ResolvedObject(identity=ObjectIdentity(path=collision_path), object=collision_row.get("id"),
                                           resolution="live-exact-copy-move-collision", row=collision_row)
                _reject_protected_replace_boundary(collision)
                if (str(collision_row.get("path", "")).casefold() != collision_path.casefold()
                        or not _same_identity(_parent_value(collision_row.get("parent")), parent.object)
                        or _is_strict_descendant_object_path(source_path, collision_path)
                        or _same_identity(source.object, collision.object)):
                    raise OperationContractError("INVALID_REPLACEMENT_TOPOLOGY", "Replacement must target exactly the destination's direct collision without deleting the source.")
                lifecycle_replaced = capture_lifecycle_graph(collision.object, read=read, version=request.version)
                roles["replace_collision"] = collision
        except LifecycleGraphError as exc:
            raise OperationContractError("INVALID_LIFECYCLE_SNAPSHOT", str(exc)) from exc
        metadata["copy_move_collision_guard"].update({
            "source_snapshot": lifecycle_source,
            "replacement_snapshot": lifecycle_replaced,
            "snapshot_version": request.version,
            "field_names_per_node": True,
        })
    try:
        auto_check_out = normalize_auto_check_out_to_source_control(
            arguments.get("auto_check_out_to_source_control"),
            version=request.version,
            supplied="auto_check_out_to_source_control" in arguments,
        )
        auto_add = (
            normalize_auto_check_out_to_source_control(
                arguments.get("auto_add_to_source_control"),
                version=request.version,
                supplied="auto_add_to_source_control" in arguments,
            )
            if request.operation == "object.copy"
            else None
        )
    except ImportContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    builder = ObjectMutationBuilder(version=request.version)
    preview = (
        builder.copy(object=source, parent=parent, on_name_conflict=conflict, auto_add_to_source_control=auto_add, auto_check_out_to_source_control=auto_check_out)
        if request.operation == "object.copy"
        else builder.move(object=source, parent=parent, on_name_conflict=conflict, auto_check_out_to_source_control=auto_check_out)
    )
    if conflict == "replace":
        preview = replace(preview, envelope=replace(preview.envelope, metadata={
            **preview.envelope.metadata,
            "source_subtree": {"root_id": source.object, "node_count": len(lifecycle_source)},
            "replaced_subtree": {"root_id": collision_rows[0]["id"] if collision_rows else None,
                "node_count": len(lifecycle_replaced)},
            "reversal": "not_automatic;_deleted_destination_guids_cannot_be_restored",
        }))
    verification = {
        "kind": "copied-guid-under-parent" if request.operation == "object.copy" else "moved-guid-under-parent",
        "source_id": source.object,
        "source_name": source.row.get("name"),
        "old_path": source.row.get("path"),
        "old_parent": _parent_value(source.row.get("parent")),
        "expected_parent_id": parent.object,
        "expected_parent_path": parent.row.get("path"),
        "on_name_conflict": conflict,
        **({"source_class_id": source.row["classId"], "source_type": source.row["type"]}
           if "source_transfer_parent_guard" in metadata else {}),
        **({"verification_scope": {
                "observed": ["hierarchy", "notes", "discovered_default_view_fields", "replaced_guid_absence", "discovered_project_platform_field_views"],
                "unobserved": ["owned_lists_and_plugin_state"]
                    + (["platform_link_flags"] if any(
                        row.get("platform_observation", {}).get("link_flags_complete") is not True for row in lifecycle_source) else []),
                "complete_business_verification": False,
            }} if conflict == "replace" else {}),
    }
    if request.operation == "object.copy" and "source_transfer_parent_guard" in metadata:
        try:
            snapshot = capture_source_copy(source.object, parent.object, read=read, version=request.version)
        except LifecycleGraphError as exc:
            raise OperationContractError("INVALID_SOURCE_COPY_OBSERVATION", str(exc)) from exc
        metadata["source_copy_observation"] = snapshot
        verification["source_copy_live_fields"] = True
        verification["verification_scope"] = source_copy_scope(snapshot)
        if arguments.get("verify_saved_source") is True and copy_proof_context is not None:
            from .source_copy_proof import KEY, capture_baseline, baseline_summary
            saved = ({'status': 'unavailable', 'reason': 'replace_saved_graph_preservation_unfinished'}
                if conflict == 'replace' else capture_baseline(copy_proof_context, snapshot, read))
            metadata[KEY] = saved
            verification[KEY] = baseline_summary(saved)
    cleanup = {
        "kind": "delete-created-copy" if request.operation == "object.copy" else "move-back-to-original-parent",
        "source_snapshot": dict(source.row),
    }
    return preview, roles, metadata, verification, cleanup


def guard(*, pre_state, read_call, readbacks, assertions, copy_proof_context):
    copy_move_collision_guard = (
        pre_state.get("copy_move_collision_guard")
        if isinstance(pre_state, Mapping)
        else None
    )
    if isinstance(copy_move_collision_guard, Mapping):
        path = copy_move_collision_guard.get("path")
        expected_rows = copy_move_collision_guard.get("rows")
        if not isinstance(path, str) or not isinstance(expected_rows, list):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "copy/move collision guard is malformed.",
            )
        result = read_call(
            OBJECT_GET_URI,
            {"from": {"path": [path]}},
            {"return": list(IDENTITY_RETURN_FIELDS)},
        )
        if not isinstance(result, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                "copy/move collision guard readback must be an object.",
            )
        actual_rows = _rows(result)
        readbacks.append(
            {
                "role": "copy-move-collision",
                "uri": OBJECT_GET_URI,
                "args": {"from": {"path": [path]}},
                "options": {"return": list(IDENTITY_RETURN_FIELDS)},
                "result": dict(result),
            }
        )
        assertions.append(
            {
                "name": "copy/move destination collision state is unchanged",
                "passed": actual_rows == expected_rows,
                "evidence": {"path": path, "expected": expected_rows, "actual": actual_rows},
            }
        )
        for label in ("source_snapshot", "replacement_snapshot"):
            expected = copy_move_collision_guard.get(label)
            if expected is None or expected == []:
                continue
            if not isinstance(expected, list) or not all(isinstance(row, Mapping) for row in expected):
                raise OperationContractError("INVALID_PREVIEW", "Lifecycle graph guard is malformed.")

            def graph_read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
                result = read_call(uri, args, options)
                readbacks.append({"role": "copy-move-" + label, "uri": uri, "args": dict(args),
                                  "options": dict(options), "result": dict(result)})
                return result

            try:
                observed = capture_lifecycle_graph(expected[0]["id"], read=graph_read,
                    version=copy_move_collision_guard.get("snapshot_version"),
                    legacy_field_names=copy_move_collision_guard.get("field_names_per_node") is not True)
            except LifecycleGraphError as exc:
                observed = {"error": str(exc)}
            assertions.append({"name": "copy/move " + label + " is unchanged", "passed": lifecycle_snapshot_equal(observed, expected),
                               "evidence": {"expected": expected, "actual": observed}})

    source_copy_before = pre_state.get("source_copy_observation") if isinstance(pre_state, Mapping) else None
    if isinstance(source_copy_before, Mapping):
        def source_copy_read(uri, args, options):
            result = read_call(uri, args, options)
            readbacks.append({"role": "source-copy-state", "uri": uri, "args": dict(args), "options": dict(options), "result": dict(result)})
            return result
        try:
            observed = capture_source_copy(source_copy_before["source"]["frame"]["id"], source_copy_before["destination"],
                read=source_copy_read, version=source_copy_before["version"])
        except LifecycleGraphError as exc:
            observed = {"error": str(exc)}
        assertions.append({"name": "Source-copy fields and owner frames are unchanged before execution",
            "passed": lifecycle_snapshot_equal(observed, source_copy_before)})

    from .source_copy_proof import KEY, validate_baseline
    saved_baseline = pre_state.get(KEY) if isinstance(pre_state, Mapping) else None
    if isinstance(saved_baseline, Mapping) and saved_baseline.get('status') == 'ready':
        try:
            validate_baseline(saved_baseline, copy_proof_context, read_call)
            passed, message = True, None
        except Exception as exc:
            passed, message = False, str(exc)
        assertions.append({'name': 'Saved-copy baseline authority remains clean and unchanged', 'passed': passed,
            'evidence': {'message': message}})


def verify(*, kind, plan, operation, pre_state, execution_result, check, read_object, read_call, assertions, readbacks):
    verification_strength = "operation_specific_readback"
    is_copy = kind == "copied-guid-under-parent"
    object_id = _execution_result_id(execution_result)
    check(
        "execution returned copied GUID" if is_copy else "moved source GUID is known",
        object_id is not None,
        dict(execution_result),
    )
    if object_id is None:
        return _verification(operation, assertions, readbacks)
    rows = read_object(object_id=object_id, fields=("id", "name", "type", "path", "parent",
        *(("classId",) if "source_class_id" in plan else ())))
    check("result GUID resolves exactly once", len(rows) == 1, rows)
    if len(rows) == 1:
        row = rows[0]
        if "source_class_id" in plan:
            check("transferred Source retains its certified class and type",
                _object_class_matches(row.get("classId"), plan["source_class_id"]) and row.get("type") == plan["source_type"], row)
        check("result GUID is stable", _same_identity(row.get("id"), object_id), row.get("id"))
        if is_copy:
            check("copy GUID differs from source", not _same_identity(object_id, plan.get("source_id")), object_id)
        else:
            check("move preserves source GUID", _same_identity(object_id, plan.get("source_id")), object_id)
        result_name = row.get("name")
        conflict_policy = plan.get("on_name_conflict", "fail")
        name_matches = (
            isinstance(result_name, str) and bool(result_name)
            if conflict_policy == "rename"
            else result_name == plan.get("source_name")
        )
        check("result name satisfies conflict policy", name_matches, result_name)
        parent_matches = _same_identity(
            _parent_value(row.get("parent")), plan.get("expected_parent_id")
        )
        check("result parent matches requested parent", parent_matches, row.get("parent"))
        path = row.get("path")
        expected_parent_path = plan.get("expected_parent_path")
        path_matches = (
            isinstance(path, str)
            and isinstance(expected_parent_path, str)
            and path.startswith(expected_parent_path.rstrip("\\") + "\\")
            and isinstance(result_name, str)
            and path.rstrip("\\").endswith("\\" + result_name)
        )
        check("result path is below requested parent", path_matches, path)
    if not is_copy:
        old_path = plan.get("old_path")
        if isinstance(old_path, str) and old_path:
            old_rows = read_object(path=old_path, fields=("id", "path"))
            check(
                "old path no longer resolves to moved GUID",
                not any(_same_identity(row.get("id"), plan.get("source_id")) for row in old_rows),
                old_rows,
            )
    lifecycle_guard = (pre_state or {}).get("copy_move_collision_guard", {})
    source_snapshot = lifecycle_guard.get("source_snapshot", plan.get("source_subtree_rows"))
    replaced_snapshot = lifecycle_guard.get("replacement_snapshot", plan.get("replaced_subtree_rows"))
    if plan.get("on_name_conflict") == "replace" and (
            not isinstance(source_snapshot, list) or not source_snapshot
            or not isinstance(replaced_snapshot, list)):
        raise OperationContractError("INVALID_PREVIEW", "Lifecycle replacement lacks its complete source and destination snapshots.")

    if is_copy and plan.get("source_copy_live_fields") is True:
        snapshot = pre_state.get("source_copy_observation") if isinstance(pre_state, Mapping) else None
        if not isinstance(snapshot, Mapping):
            raise OperationContractError("INVALID_PREVIEW", "Source-copy live-field verification lacks its sealed observation.")
        def source_copy_read(uri, args, options):
            result = read_call(uri, args, options)
            readbacks.append({"uri": uri, "args": dict(args), "options": dict(options), "result": dict(result)})
            return result
        verification_strength = "source_default_view_fields_and_owner_frames_only"
        try:
            for name, passed in verify_source_copy(snapshot, object_id, read=source_copy_read,
                    replaced_ids=[row["id"] for row in replaced_snapshot or []]):
                check(name, passed, {})
        except LifecycleGraphError as exc:
            check("Source-copy bounded observation completed", False, {"error": str(exc)})
    if plan.get("on_name_conflict") == "replace":
        snapshot_version = lifecycle_guard.get("snapshot_version", plan.get("snapshot_version"))
        legacy_field_names = lifecycle_guard.get("field_names_per_node") is not True

        def graph_read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
            result = read_call(uri, args, options)
            readbacks.append({"uri": uri, "args": dict(args), "options": dict(options), "result": dict(result)})
            return result

        try:
            actual_graph = capture_lifecycle_graph(object_id, read=graph_read, version=snapshot_version,
                legacy_field_names=legacy_field_names)
            graph_matches = lifecycle_graph_matches(source_snapshot, actual_graph, is_copy=is_copy)
        except LifecycleGraphError as exc:
            actual_graph, graph_matches = {"error": str(exc)}, False
        check("lifecycle result preserves the complete relative topology, notes and discovered fields", graph_matches,
              {"source": source_snapshot, "result": actual_graph})
        if is_copy:
            try:
                remaining_source = capture_lifecycle_graph(plan["source_id"], read=graph_read, version=snapshot_version,
                    legacy_field_names=legacy_field_names)
            except LifecycleGraphError as exc:
                remaining_source = {"error": str(exc)}
            check("copy leaves its complete source subtree unchanged", lifecycle_snapshot_equal(remaining_source, source_snapshot),
                  {"expected": source_snapshot, "actual": remaining_source})
        old_ids = [row["id"] for row in replaced_snapshot]
        for offset in range(0, len(old_ids), MULTI_IDENTITY_READ_MAX_IDS):
            old_args = {"from": {"id": old_ids[offset:offset + MULTI_IDENTITY_READ_MAX_IDS]}}
            old_result = graph_read(OBJECT_GET_URI, old_args, {"return": list(OBJECT_REPLACE_SNAPSHOT_FIELDS)})
            old_rows = _rows(old_result)
            check("every reviewed replaced subtree GUID is absent", not old_rows,
                  {"expected_absent": old_args["from"]["id"], "remaining": old_rows})
        if all(assertion.get("passed") is True for assertion in assertions):
            return VerificationResult(
                operation, "indeterminate", tuple(assertions), tuple(readbacks),
                "Observed hierarchy, notes, field views and replaced GUID absence passed. Remaining unobserved state: "
                + ", ".join(plan.get("verification_scope", {}).get("unobserved", ["unlinked_platform_views", "owned_lists_and_plugin_state"]))
                + "; complete copy/move preservation is unverified.",
                "hierarchy_notes_certified_field_views_only", False,
                plan.get("verification_scope") if plan.get("source_copy_live_fields") is True else None,
            )
    return _verification(
        operation,
        assertions,
        readbacks,
        verification_strength=verification_strength,
        verification_scope=plan.get("verification_scope") if plan.get("source_copy_live_fields") is True else None,
    )
