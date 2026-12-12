"""Shared constructor boundaries and ordered graph snapshot checks before dispatch."""

from __future__ import annotations

from typing import Any, Mapping

from .builders.identity import OBJECT_GET_URI
from .operation_conditions import guard_class_defaults
from .operation_contracts import OperationContractError, ReadCall
from .operation_field_values import _native_snapshot_equal
from .operation_object_reads import (
    OBJECT_LIST_SNAPSHOT_FIELDS,
    _read_object_list_rows_with_evidence,
    _valid_object_id,
)
from .operation_readbacks import object_rows as _rows
from .operation_replacement import (
    OBJECT_REPLACE_SNAPSHOT_FIELDS,
    _normalize_object_identity_subtree,
    _normalize_object_list_snapshot,
    _normalize_replace_subtree_snapshot,
)


def prepare_control_surface(*, request, arguments, metadata, roles, read, warnings) -> None:
    from .control_surface_construction import prepare
    control_boundary = prepare(
        metadata.get("object_create_nodes", []) + metadata.get("object_set_nodes", []),
        parent=roles["parent"].row if "parent" in roles else {}, version=request.version, read=read,
        conflict=arguments.get("on_name_conflict", "fail"))
    if control_boundary:
        metadata["control_surface_constructors"] = control_boundary
        warnings.append("Control Surface verification checks stored identity, group role and requested fields. Hardware assignment encoding, hardware operation and reserved-group automatic creation are not verified.")


WORK_UNIT_WARNING = (
    "Creating a Work Unit clears undo/redo history and the clipboard and saves a corresponding "
    "WWU file in the active project. Verification checks object identity and requested fields; "
    "history, clipboard contents and saved WWU bytes remain unobserved."
)


def saved_constructor_boundaries(metadata):
    single = metadata.get("saved_object_constructors")
    return ([single] if single else []) + metadata.get("saved_object_constructor_batches", [])


def apply_saved_boundaries(*, metadata, verification, compound_child, warnings) -> None:
    saved_boundaries = saved_constructor_boundaries(metadata)
    if saved_boundaries:
        from .saved_object_construction import verification_scope
        verification["verification_scope"] = verification_scope(saved_boundaries)
    if compound_child and any(boundary["workunit_effects"] for boundary in saved_boundaries):
        raise OperationContractError("WORKUNIT_UNDO_GROUP_UNSUPPORTED", "Work Unit creation clears history and cannot be composed inside an undo group; use a standalone immutable Preview.")
    if any(boundary["workunit_effects"] for boundary in saved_boundaries):
        warnings.append(WORK_UNIT_WARNING)
    if any(proof["object_type"] == "SearchCriteria" for boundary in saved_boundaries for proof in boundary["sources"]):
        warnings.append("Saved Query criteria use source-owned SearchOperationID names. Verification checks returned GUID/class/parent and requested fields; SearchOperationID and Query matches are not independently observed.")


def guard(*, pre_state, prepared, read_call: ReadCall, readbacks, assertions) -> None:
    from .music_transitions import guard_assertions as music_transition_guard_assertions
    for proof in pre_state.get("music_transitions", []):
        assertions.extend(music_transition_guard_assertions(proof, read=read_call))
    from .music_playlist import guard_assertions as music_playlist_guard_assertions
    for proof in pre_state.get("music_playlists", []):
        assertions.extend(music_playlist_guard_assertions(proof, read=read_call))

    guard_class_defaults(
        pre_state=pre_state, read_call=read_call, readbacks=readbacks, assertions=assertions,
    )
    graph_guard = pre_state.get("object_graph_guard") if isinstance(pre_state, Mapping) else None
    if isinstance(graph_guard, Mapping):
        for index, snapshot in enumerate(graph_guard.get("field_snapshots", [])):
            if not isinstance(snapshot, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Object graph field snapshot is malformed.")
            object_id = snapshot.get("object_id")
            fields = snapshot.get("fields")
            expected = snapshot.get("rows")
            if not isinstance(fields, list) or not isinstance(expected, list):
                raise OperationContractError("INVALID_PREVIEW", "Object graph field snapshot lacks fields/rows.")
            args = {"from": {"id": [object_id]}}
            options = {"return": fields}
            platform = snapshot.get("platform")
            if platform is not None:
                if not isinstance(platform, str) or not platform:
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Object graph field snapshot platform is malformed.",
                    )
                options["platform"] = platform
            language = snapshot.get("language")
            if language is not None:
                if not isinstance(language, str) or not language:
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Object graph field snapshot language is malformed.",
                    )
                options["language"] = language
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "Object graph field guard must return an object.")
            actual = _rows(result)
            readbacks.append({"role": f"object-graph-field[{index}]", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
            assertions.append(
                {
                    "name": f"object graph field snapshot {index} unchanged",
                    "passed": _native_snapshot_equal(actual, expected),
                    "evidence": {"expected": expected, "actual": actual},
                }
            )
        for index, snapshot in enumerate(graph_guard.get("children_snapshots", [])):
            if not isinstance(snapshot, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Object graph children snapshot is malformed.")
            object_id = snapshot.get("object_id")
            fields = snapshot.get("fields")
            expected = snapshot.get("rows")
            if not isinstance(fields, list) or not isinstance(expected, list):
                raise OperationContractError("INVALID_PREVIEW", "Object graph children snapshot lacks fields/rows.")
            args = {"from": {"id": [object_id]}, "transform": [{"select": ["children"]}]}
            options = {"return": fields}
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "Object graph children guard must return an object.")
            actual = _rows(result)
            readbacks.append({"role": f"object-graph-children[{index}]", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
            assertions.append(
                {
                    "name": f"object graph child snapshot {index} unchanged",
                    "passed": actual == expected,
                    "evidence": {"expected": expected, "actual": actual},
                }
            )
        for index, snapshot in enumerate(graph_guard.get("list_snapshots", [])):
            if not isinstance(snapshot, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Object graph list snapshot is malformed.",
                )
            object_id = snapshot.get("object_id")
            list_name = snapshot.get("list")
            fields = snapshot.get("fields")
            expected = snapshot.get("rows")
            if (
                not _valid_object_id(object_id)
                or not isinstance(list_name, str)
                or fields != list(OBJECT_LIST_SNAPSHOT_FIELDS)
                or not isinstance(expected, list)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Object graph list snapshot lacks its owner, list, fields, or rows.",
                )
            platform = snapshot.get("platform")
            if platform is not None:
                if not isinstance(platform, str) or not platform:
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Object graph list snapshot platform is malformed.",
                    )
            list_rows, list_readbacks = _read_object_list_rows_with_evidence(
                object_id,
                list_name,
                fields=OBJECT_LIST_SNAPSHOT_FIELDS,
                read=read_call,
                platform=platform,
                context=f"object-graph-list[{index}]",
                version=prepared.get("version"),
            )
            actual = _normalize_object_list_snapshot(
                list_rows,
                owner_id=object_id,
                list_name=list_name,
            )
            readbacks.extend(list_readbacks)
            assertions.append(
                {
                    "name": f"object graph list snapshot {index} unchanged",
                    "passed": actual == expected,
                    "evidence": {"expected": expected, "actual": actual},
                }
            )
        for index, snapshot in enumerate(
            graph_guard.get("list_subtree_snapshots", [])
        ):
            if not isinstance(snapshot, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Object graph list subtree snapshot is malformed.",
                )
            root_id = snapshot.get("root_id")
            fields = snapshot.get("fields")
            expected = snapshot.get("rows")
            if (
                not _valid_object_id(root_id)
                or fields != list(OBJECT_LIST_SNAPSHOT_FIELDS)
                or not isinstance(expected, list)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Object graph list subtree snapshot lacks its root, fields, or rows.",
                )
            root_args = {"from": {"id": [root_id]}}
            descendants_args = {
                "from": {"id": [root_id]},
                "transform": [{"select": ["descendants"]}],
            }
            options = {"return": list(OBJECT_LIST_SNAPSHOT_FIELDS)}
            root_result = read_call(OBJECT_GET_URI, root_args, options)
            descendants_result = read_call(
                OBJECT_GET_URI,
                descendants_args,
                options,
            )
            if not isinstance(root_result, Mapping) or not isinstance(
                descendants_result,
                Mapping,
            ):
                raise OperationContractError(
                    "INVALID_READBACK",
                    "Object graph list subtree guard reads must return objects.",
                )
            actual = _normalize_object_identity_subtree(
                _rows(root_result),
                _rows(descendants_result),
                expected_root_id=root_id,
            )
            readbacks.extend(
                [
                    {
                        "role": f"object-graph-list-subtree-root[{index}]",
                        "uri": OBJECT_GET_URI,
                        "args": root_args,
                        "options": options,
                        "result": dict(root_result),
                    },
                    {
                        "role": f"object-graph-list-subtree-descendants[{index}]",
                        "uri": OBJECT_GET_URI,
                        "args": descendants_args,
                        "options": options,
                        "result": dict(descendants_result),
                    },
                ]
            )
            assertions.append(
                {
                    "name": f"object graph list subtree snapshot {index} unchanged",
                    "passed": actual == expected,
                    "evidence": {"expected": expected, "actual": actual},
                }
            )
        for index, snapshot in enumerate(graph_guard.get("path_snapshots", [])):
            if not isinstance(snapshot, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Object graph path snapshot is malformed.")
            path = snapshot.get("path")
            fields = snapshot.get("fields")
            expected = snapshot.get("rows")
            if not isinstance(path, str) or not isinstance(fields, list) or not isinstance(expected, list):
                raise OperationContractError("INVALID_PREVIEW", "Object graph path snapshot lacks path/fields/rows.")
            args = {"from": {"path": [path]}}
            options = {"return": fields}
            platform = snapshot.get("platform")
            if platform is not None:
                if not isinstance(platform, str) or not platform:
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Object graph path snapshot platform is malformed.",
                    )
                options["platform"] = platform
            language = snapshot.get("language")
            if language is not None:
                if not isinstance(language, str) or not language:
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Object graph path snapshot language is malformed.",
                    )
                options["language"] = language
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "Object graph path guard must return an object.")
            actual = _rows(result)
            readbacks.append({"role": f"object-graph-path[{index}]", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
            assertions.append(
                {
                    "name": f"object graph path snapshot {index} unchanged",
                    "passed": actual == expected,
                    "evidence": {"path": path, "expected": expected, "actual": actual},
                }
            )
        for index, snapshot in enumerate(graph_guard.get("subtree_snapshots", [])):
            if not isinstance(snapshot, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Object graph subtree snapshot is malformed.")
            root_id = snapshot.get("root_id")
            root_path = snapshot.get("root_path")
            fields = snapshot.get("fields")
            expected = snapshot.get("rows")
            if (
                not _valid_object_id(root_id)
                or not isinstance(root_path, str)
                or fields != list(OBJECT_REPLACE_SNAPSHOT_FIELDS)
                or not isinstance(expected, list)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Object graph subtree snapshot lacks its closed root, fields, or rows.",
                )
            root_args = {"from": {"id": [root_id]}}
            root_options = {"return": list(OBJECT_REPLACE_SNAPSHOT_FIELDS)}
            root_result = read_call(OBJECT_GET_URI, root_args, root_options)
            descendants_args = {
                "from": {"id": [root_id]},
                "transform": [{"select": ["descendants"]}],
            }
            descendants_options = {"return": list(OBJECT_REPLACE_SNAPSHOT_FIELDS)}
            descendants_result = read_call(OBJECT_GET_URI, descendants_args, descendants_options)
            if not isinstance(root_result, Mapping) or not isinstance(descendants_result, Mapping):
                raise OperationContractError(
                    "INVALID_READBACK",
                    "Object graph subtree guard reads must return objects.",
                )
            root_rows = _rows(root_result)
            descendant_rows = _rows(descendants_result)
            readbacks.extend(
                [
                    {
                        "role": f"object-graph-subtree-root[{index}]",
                        "uri": OBJECT_GET_URI,
                        "args": root_args,
                        "options": root_options,
                        "result": dict(root_result),
                    },
                    {
                        "role": f"object-graph-subtree-descendants[{index}]",
                        "uri": OBJECT_GET_URI,
                        "args": descendants_args,
                        "options": descendants_options,
                        "result": dict(descendants_result),
                    },
                ]
            )
            try:
                actual = _normalize_replace_subtree_snapshot(
                    root_rows,
                    descendant_rows,
                    expected_root_id=root_id,
                    expected_root_path=root_path,
                )
            except OperationContractError as exc:
                actual = []
                evidence: Any = {"expected": expected, "error": exc.as_dict()}
                passed = False
            else:
                evidence = {"expected": expected, "actual": actual}
                passed = actual == expected
            assertions.append(
                {
                    "name": f"object replace subtree GUID/path snapshot {index} unchanged",
                    "passed": passed,
                    "evidence": evidence,
                }
            )
