"""Declare object.create and prepare its graph, preconditions and cleanup."""

from __future__ import annotations

from typing import Any, Callable, Mapping, TypeVar

from . import operation_graph_nodes
from .builders.common import SemanticPreview
from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .builders.metadata import PropertyInfoMetadataRecord
from .object_capabilities import OBJECT_CREATE_SPECIALIZED_CHILD_TYPES_BY_PARENT
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ReadCall,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_field_metadata import PLATFORM_ARGUMENT_SCHEMA, _non_empty_string
from .operation_graph_arguments import (
    _GRAPH_RESULT_BINDINGS_ARGUMENT_SCHEMA,
    _OBJECT_CREATE_TYPE_TOKEN_SCHEMA,
    _OBJECT_LIST_NAME_SCHEMA,
    _OBJECT_PROPERTY_ARGUMENT_SCHEMA,
    _OBJECT_REFERENCE_ARGUMENT_SCHEMA,
    _actor_mixer_metadata_scope,
    _default_container_work_unit_target,
)
from .operation_graph_nodes import (
    _action_collision_preview,
    _capture_planned_rename_collision,
    _child_path,
    _merge_observed_list_guards,
    _object_spec_return_fields,
    _object_spec_row_matches,
    _prepare_action_collision,
    _prepare_object_node_specs,
    _request_node_expected_path,
    _require_object_create_writable_parent,
    _require_object_list_owner,
    _require_specialized_object_tree_relationships,
    _resolve_graph_node_type,
)
from .operation_identity import IDENTITY_ARGUMENT_SCHEMA, IDENTITY_RETURN_FIELDS, _resolve_identity
from .operation_object import (
    ObjectOperationContractError,
    normalize_object_list_name,
    normalize_object_tree,
)
from .operation_object_reads import (
    OBJECT_LIST_SNAPSHOT_FIELDS,
    _absolute_live_object_path,
    _is_strict_descendant_object_path,
    _object_type_matches,
    _read_direct_children,
    _read_object_id_rows,
    _read_object_list,
    _read_object_path_rows,
    _read_object_type_catalog,
    _valid_object_id,
)
from .operation_preview import _closed_operation_preview
from .operation_readbacks import object_rows as _rows, parent_value as _parent_value, same_identity as _same_identity
from .operation_verification import VerificationResult, _execution_result_id, _verification
from .operation_replacement import (
    OBJECT_REPLACE_SNAPSHOT_FIELDS,
    _capture_replace_subtree_snapshot,
    _normalize_object_list_snapshot,
    _reject_protected_replace_boundary,
)


_OBJECT_CREATE_REFERENCE_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    **_OBJECT_REFERENCE_ARGUMENT_SCHEMA,
    "properties": {**_OBJECT_REFERENCE_ARGUMENT_SCHEMA["properties"],
                   "target": {"oneOf": [IDENTITY_ARGUMENT_SCHEMA, {"type": "null"}]}},
}


_SHELL_SINGLE_QUOTED_WWISE_PATH_CONTRACT: Mapping[str, Any] = {
    "contract": "waapi-skill.shell-single-quoted-wwise-path/v1",
    "source_value": "decoded_gateway_json_string",
    "shell_quoting": "single_quotes",
    "literal_backslashes_per_path_separator": 1,
    "json_serialized_backslashes_per_path_separator": 2,
    "copy_json_escape_backslashes_as_literal_characters": False,
}
_OBJECT_NODE_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["type", "name"],
    "additionalProperties": False,
    "properties": {
        "type": _OBJECT_CREATE_TYPE_TOKEN_SCHEMA,
        "name": {"type": "string", "minLength": 1},
        "notes": {"type": "string"},
        "properties": {"type": "array", "items": _OBJECT_PROPERTY_ARGUMENT_SCHEMA},
        "references": {"type": "array", "items": _OBJECT_CREATE_REFERENCE_ARGUMENT_SCHEMA},
        "children": {
            "type": "array",
            "description": "Recursive closed object-node DSL; depth 8 and 128 total nodes.",
        },
    },
}


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "object.create": spec(
            "object.create",
            "ak.wwise.core.object.create",
            "object-mutation",
            "Create or merge one bounded recursive object tree under a live-resolved parent, including a new GameParameter with discovered Min, Max and InitialValue fields, or a guarded replace confined to one explicitly authorized root.",
            ("parent", "type", "name"),
            (
                "notes",
                "properties",
                "references",
                "children",
                "platform",
                "list",
                "auto_add_to_source_control",
                "on_name_conflict",
                "replace_owned_root",
                "documented_list_bindings",
                "graph_result_bindings",
            ),
            argument_contract=_object_contract(
                ("parent", "type", "name"),
                {
                    "parent": IDENTITY_ARGUMENT_SCHEMA,
                    "type": _OBJECT_CREATE_TYPE_TOKEN_SCHEMA,
                    "name": {"type": "string", "minLength": 1},
                    "on_name_conflict": {
                        "type": "string",
                        "enum": ["fail", "rename", "merge", "replace"],
                    },
                    "notes": {"type": "string"},
                    "properties": {"type": "array", "items": _OBJECT_PROPERTY_ARGUMENT_SCHEMA},
                    "references": {"type": "array", "items": _OBJECT_CREATE_REFERENCE_ARGUMENT_SCHEMA},
                    "platform": PLATFORM_ARGUMENT_SCHEMA,
                    "list": _OBJECT_LIST_NAME_SCHEMA,
                    "graph_result_bindings": _GRAPH_RESULT_BINDINGS_ARGUMENT_SCHEMA,
                    "documented_list_bindings": {"type": "array", "maxItems": 128, "items": {"type": "object"},
                        "description": "Gateway-owned documented List source/owner proofs; never forwarded."},
                    "auto_add_to_source_control": {"type": "boolean", "default": False},
                    "children": {
                        "type": "array",
                        "items": _OBJECT_NODE_ARGUMENT_SCHEMA,
                        "description": (
                            "Recursive closed node DSL; raw @ keys, lists, plug-ins, and RTPCs are rejected. "
                            "For an existing named request root, keep its existing parent as parent, repeat "
                            "the root type/name, and use on_name_conflict=merge."
                        ),
                    },
                    "replace_owned_root": {
                        **IDENTITY_ARGUMENT_SCHEMA,
                        "description": (
                            "The reviewed non-protected authorization boundary that must be a "
                            "strict ancestor of the exact collision; it is not the object being "
                            "replaced. When creating name X under parent P and replacing P\\X, "
                            "parent and replace_owned_root are normally both P. The name still "
                            "limits deletion to P\\X, so siblings below P are not replaced."
                        ),
                    },
                },
                optional=(
                    "notes",
                    "properties",
                    "references",
                    "children",
                    "platform",
                    "list",
                    "auto_add_to_source_control",
                    "on_name_conflict",
                    "replace_owned_root",
                    "documented_list_bindings",
                    "graph_result_bindings",
                ),
            ),
            identity_arguments=("parent", "replace_owned_root"),
            constraints=(
                "maximum depth 8, 128 nodes, and 32 children per parent",
                "one existing named root that only receives a recursive descendant merge remains an object.create request: identify its existing parent, repeat the root type/name, and use on_name_conflict=merge",
                "when that existing merge root's exact type was not stated or already proven, perform one exact-path query-object returning id, name, type, and path before operation-schema so its sole continuation remains uninterrupted; Wwise 2025.1 PropertyContainer readback maps to the ActorMixer request token",
                "ordinary child creation requires one reviewed writable hierarchy parent; list creation requires a non-protected live owner and a canonical list token",
                "Game Sync hierarchy creation is closed to StateGroup -> State and SwitchGroup -> Switch, whether the live parent is a group or the group appears inside the recursive tree",
                "replace_owned_root is an explicit reviewed authorization boundary, not independently proven ownership; replace requires the collision strictly below that non-protected live root and a complete pre-state snapshot of at most 128 old subtree GUID/path rows",
                "list insertion supports fail, rename, and merge but not replace; raw @ fields, classId, plug-ins, and RTPC rows are not exposed",
                "platform applies to validated properties/references and is verified through the same platform view",
                "auto_add_to_source_control is explicit and defaults to false",
                "the complete returned GUID topology and every requested field are read back after execution",
            ),
            parent_child_contract=OBJECT_CREATE_SPECIALIZED_CHILD_TYPES_BY_PARENT,
            selection_guidance=_selection_guidance(
                use_when=(
                    "The request creates one wholly new recursive root.",
                    "Create a new GameParameter with its range and default in the same declaration: discover class fields Min, Max and InitialValue, then declare their values; setRange only edits an existing parameter range.",
                    "Exactly one same-name existing root remains unchanged while only a descendant tree is merged below it.",
                    "The request replaces one exact same-name subtree through the guarded on_name_conflict=replace contract.",
                ),
                avoid_when=(
                    "The request changes fields or references on an existing root, targets multiple existing roots, or appends children directly to an explicitly existing descendant container below the named request root; the named request root itself is not that descendant insertion target.",
                    "Media import is the primary requested outcome.",
                    "The Agent would otherwise emulate copy, move, or delete-plus-create behavior.",
                ),
                preferred_over=(
                    (
                        "audio.import",
                        "the request is a pure object hierarchy with no media and no import-manifest intent",
                    ),
                    (
                        "object.delete",
                        "the requested outcome is one guarded same-name subtree replacement rather than deletion alone",
                    ),
                ),
                choose_instead=(
                    (
                        "object.set",
                        "an existing root changes fields or references, several existing roots change atomically, or an explicitly existing descendant below the named request root is the direct insertion target",
                    ),
                    (
                        "audio.import",
                        "media import is the primary requested outcome",
                    ),
                    (
                        "object.copy or object.move",
                        "the user explicitly requests copy or move; report their packaged boundary rather than emulate them",
                    ),
                ),
            ),
        ),
    }


def _object_create_same_name_merge_path_contract(
    *,
    version: str | None,
) -> dict[str, Any]:
    return {
        "contract": "waapi-skill.object-create-same-name-merge-path/v1",
        "applies_when": (
            "Exactly one unchanged same-name existing request root below the "
            "current-version default container Work Unit receives only a "
            "recursive descendant merge."
        ),
        "resolved_target": _default_container_work_unit_target(version=version),
        "exact_path": {
            "base_path_source": "resolved_target",
            "separator": "\\",
            "append_user_stated_descendant_segments": True,
            "terminal_segment": "same_name_request_root",
        },
        "identity_query": {
            "route": "query-object",
            "must_follow_operation_schema_directly": True,
            "path_mode": "exact",
            "return_fields": ["id", "name", "type", "path"],
            "path_argument_contract": (
                _SHELL_SINGLE_QUOTED_WWISE_PATH_CONTRACT
            ),
        },
        "forbidden_intermediate_routes": ["project-default-work-units"],
    }


def _object_create_default_container_parent_contract(
    *,
    version: str | None,
) -> dict[str, Any]:
    return {
        "contract": "waapi-skill.object-create-default-container-parent/v1",
        "applies_when": (
            "The user anchors a new object.create parent relative to the "
            "current-version default container Work Unit."
        ),
        "resolved_target": _default_container_work_unit_target(version=version),
        "parent_path": {
            "base_path_source": "resolved_target",
            "separator": "\\",
            "append_user_stated_parent_segments": True,
        },
        "dynamic_actor_mixer_metadata_scope": (
            _actor_mixer_metadata_scope(version=version)
        ),
        "required_sequence": [
            "operation-schema object.create",
            "one metadata discover when a dynamic field token is unknown",
            "preview",
        ],
        "forbidden_intermediate_routes": ["project-default-work-units"],
    }


def _omit_new_sound_null_reference_assignments(*, version, conflict, root_path, list_name,
                                                node_specs, native_nodes, path_snapshots):
    """2022 constructor candidate: preserve null intent and rely on a proved null default.

    Existing targets and other native constructors keep their actual assignment.
    The complete metadata and absent-root snapshots remain normal phase guards.
    """
    if version != "2022.1" or conflict != "fail" or list_name is not None:
        return []
    nodes = {node["request_path"]: node for node in node_specs}
    omissions = []
    for node in node_specs:
        if node.get("canonical_type") != "Sound" or node.get("class_id") != 65552:
            continue
        selected = [item for item in node.get("references", [])
                    if item.get("name") == "Attenuation" and "target_id" in item and item["target_id"] is None
                    and not item.get("condition_guard")]
        if not selected:
            continue
        # An absent ordinary root implies all its admitted ordinary descendants
        # are new too. List/owned/plugin/import paths cannot borrow that premise.
        current, visited = node, set()
        new_hierarchy = True
        while current is not None:
            path = current["request_path"]
            if (path in visited or current.get("collection") != "children"
                    or current.get("existing_target") is not False or current.get("preexisting_id") is not None
                    or current.get("requested_language") is not None or current.get("import_requested") is True
                    or "import" in current or "graph_plugin_native" in current):
                new_hierarchy = False
                break
            visited.add(path)
            parent_path = current.get("parent_request_path")
            if parent_path is None:
                new_hierarchy = path == "$"
                break
            current = nodes.get(parent_path)
            if current is None:
                new_hierarchy = False
        absent_root = [snapshot for snapshot in path_snapshots
                       if snapshot.get("path") == root_path and snapshot.get("rows") == []]
        evidence = [item for item in node.get("new_object_default_evidence", [])
                    if item.get("class_scope") == {"classId": 65552}]
        proof = evidence[0] if len(evidence) == 1 else {}
        metadata = proof.get("metadata", {}).get("Attenuation", {})
        reference_kind = (metadata.get("restriction", {}).get("type") == "reference"
                          or str(metadata.get("type", "")).casefold() in {"reference", "objectreference"})
        resolved_conditions = all(item.get("value_resolved") is True for item in proof.get("requirements", []))
        if (len(selected) != 1 or not new_hierarchy or len(absent_root) != 1 or not isinstance(root_path, str)
                or not proof or not reference_kind or proof.get("default_presence", {}).get("Attenuation") is not True
                or "default" not in metadata or metadata["default"] is not None or not resolved_conditions):
            raise OperationContractError(
                "NEW_OBJECT_NULL_DEFAULT_UNPROVEN",
                "The 2022 Sound null Attenuation constructor requires a present null class default, satisfied conditions and a proved new fail-mode hierarchy.",
                details={"request_path": node["request_path"], "field": "Attenuation", "mutation_dispatched": False},
            )
        native = native_nodes.get(node["request_path"])
        if not isinstance(native, dict) or "@Attenuation" not in native or native["@Attenuation"] is not None:
            raise OperationContractError("INVALID_PREVIEW", "Null constructor intent differs from its canonical native assignment.")
        del native["@Attenuation"]
        # Reuse the strict actual-class observer: the null-default certificate
        # belongs to this receiver class, even when native type text is generic.
        node["structural_class_id"] = 65552
        node["native_default_reference_omissions"] = ["Attenuation"]
        omissions.append({"request_path": node["request_path"], "class_id": 65552,
                          "field": "Attenuation", "reason": "present_null_class_default",
                          "verification": "present_actual_null_reference_required"})
    return omissions


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    requested_conflict = arguments.get("on_name_conflict", "fail")
    platform = (
        _non_empty_string(arguments.get("platform"), field="platform")
        if "platform" in arguments
        else None
    )
    list_name = (
        normalize_object_list_name(
            arguments.get("list"),
            request_path="$.arguments.list",
        )
        if "list" in arguments
        else None
    )
    auto_add_to_source_control = arguments.get(
        "auto_add_to_source_control",
        False,
    )
    if not isinstance(auto_add_to_source_control, bool):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "object.create auto_add_to_source_control must be a JSON boolean.",
        )
    replace_owned_root_supplied = "replace_owned_root" in arguments
    if requested_conflict == "replace" and not replace_owned_root_supplied:
        raise OperationContractError(
            "REPLACE_OWNERSHIP_REQUIRED",
            "object.create with on_name_conflict=replace requires replace_owned_root.",
        )
    if requested_conflict != "replace" and replace_owned_root_supplied:
        raise OperationContractError(
            "REPLACE_OWNERSHIP_NOT_ALLOWED",
            "replace_owned_root is accepted only when object.create uses on_name_conflict=replace.",
            details={"on_name_conflict": requested_conflict},
        )
    identity_cache: dict[bytes, ResolvedObject] = {}
    property_info_cache: dict[
        tuple[str, str, str],
        PropertyInfoMetadataRecord,
    ] = {}
    parent = _resolve_identity(
        arguments.get("parent"),
        role="parent",
        read=read,
        identity_cache=identity_cache,
    )
    if list_name is None:
        _require_object_create_writable_parent(
            parent,
            version=request.version,
            child_types=(str(arguments["type"]),),
        )
    else:
        _require_object_list_owner(parent)
        if requested_conflict == "replace":
            raise OperationContractError(
                "LIST_REPLACE_REQUIRES_OBJECT_SET",
                "object.create list insertion does not expose destructive replace; use object.set with list_mode=replaceAll.",
            )
    roles: dict[str, ResolvedObject] = {"parent": parent}
    replace_owned_root: ResolvedObject | None = None
    if requested_conflict == "replace":
        replace_owned_root = _resolve_identity(
            arguments.get("replace_owned_root"),
            role="replace_owned_root",
            read=read,
            identity_cache=identity_cache,
        )
        _reject_protected_replace_boundary(replace_owned_root)
        roles["replace_owned_root"] = replace_owned_root
    node_payload = {
        key: arguments[key]
        for key in ("type", "name", "notes", "properties", "references", "children")
        if key in arguments
    }
    try:
        normalized = normalize_object_tree(
            node_payload,
            on_name_conflict=requested_conflict,
            replace_owned=replace_owned_root_supplied,
        )
    except ObjectOperationContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    _require_specialized_object_tree_relationships(
        normalized.nodes,
        version=request.version,
    )
    type_catalog = _read_object_type_catalog(read)
    render_native_nodes: dict[str, dict[str, Any]] = {}
    root_list_binding = None
    if list_name is not None:
        from .documented_list_fields import resolve_live_list_evidence
        root_list_binding = resolve_live_list_evidence(request.version, parent.object, list_name, read=read)
        selected = arguments.get('documented_list_bindings', [])
        if selected and selected != [root_list_binding]:
            raise OperationContractError('DOCUMENTED_LIST_BINDING_INVALID', 'Selected List proof differs from its exact owner/class/source')
    from .planned_references import prepare_result_context
    result_context = prepare_result_context(arguments.get("graph_result_bindings", []), normalized.nodes,
        {"$": (parent, requested_conflict)}, resolve_type=lambda node: _resolve_graph_node_type(node, catalog=type_catalog, version=request.version, root_list_binding=root_list_binding if node.request_path == "$" else None), read=read, capture_collision=lambda row: _capture_planned_rename_collision(row, read=read))
    canonical_types: dict[str, str] = {}
    resolved_references: dict[str, Any] = {}
    derived_properties: dict[str, dict[str, Any]] = {}
    early_merge_guards = []
    node_specs = _prepare_object_node_specs(
        normalized.nodes,
        root_parent=parent,
        root_collection=list_name or "children",
        playlist_owner=parent if list_name == "Playlist" else None,
        version=request.version,
        type_catalog=type_catalog,
        read=read,
        roles=roles,
        canonical_types=canonical_types,
        resolved_references=resolved_references,
        derived_properties=derived_properties,
        identity_cache=identity_cache,
        property_info_cache=property_info_cache,
        root_list_binding=root_list_binding,
        result_context=result_context,
        merge_existing=requested_conflict == "merge",
        merge_guards=early_merge_guards,
        platform=platform,
    )
    for index, spec in enumerate(node_specs):
        spec["platform"] = platform
        spec["collection"] = (
            list_name if index == 0 and list_name is not None else "children"
        )
    root_path = (
        _child_path(parent.row.get("path"), normalized.root.name, field="parent.path")
        if list_name is None and normalized.root.type != "Action"
        else None
    )
    conflict = normalized.on_name_conflict
    path_snapshots: list[dict[str, Any]] = []
    list_snapshots: list[dict[str, Any]] = []
    merge_field_snapshots: list[dict[str, Any]] = []
    merge_children_snapshots: list[dict[str, Any]] = []
    replace_subtree_snapshots: list[dict[str, Any]] = []
    list_before: list[dict[str, Any]] = []
    documented_guards = list(early_merge_guards)
    if list_name is not None:
        from .documented_list_fields import observe_list_binding
        proof = root_list_binding
        allowed_classes = {element["class_id"] for element in proof["declaration"]["element_classes"]}
        if proof["declaration"]["unresolved_element_types"] or node_specs[0]["class_id"] not in allowed_classes:
            raise OperationContractError("DOCUMENTED_LIST_ELEMENT_CLASS_INVALID", "The requested root class is not proved by this exact List source")
        node_specs[0]["documented_list_element_class"] = node_specs[0]["class_id"]
        if request.version == "2025.1" and list_name == "Playlist":
            from .documented_list_fields import owned_inner_identity
            node_specs[0]["inner_identity"] = owned_inner_identity(proof, node_specs[0]["class_id"])
        _merge_observed_list_guards(documented_guards, [observe_list_binding(proof, read=read)])
        list_before = _normalize_object_list_snapshot(
            _read_object_list(
                parent.object,
                list_name,
                fields=OBJECT_LIST_SNAPSHOT_FIELDS,
                read=read,
                platform=platform,
                version=request.version,
            ),
            owner_id=parent.object,
            list_name=list_name,
        )
        list_snapshots.append(
            {
                "object_id": parent.object,
                "list": list_name,
                "fields": list(OBJECT_LIST_SNAPSHOT_FIELDS),
                "platform": platform,
                "rows": list_before,
            }
        )
        collisions = [
            row
            for row in list_before
            if isinstance(row.get("name"), str)
            and row["name"].casefold() == normalized.root.name.casefold()
        ]
        if len(collisions) > 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "The requested object-list name collides with more than one live member.",
                details={"list": list_name, "name": normalized.root.name, "rows": collisions},
            )
        if conflict == "fail" and collisions:
            raise OperationContractError(
                "TARGET_EXISTS",
                "object.create list insertion with fail requires the requested member name to be absent.",
                details={"list": list_name, "name": normalized.root.name, "rows": collisions},
            )
        if conflict == "merge" and collisions:
            class_rows = _read_object_id_rows(collisions[0]["id"], fields=("id", "classId"), read=read)
            if (len(class_rows) != 1 or not _same_identity(class_rows[0].get("id"), collisions[0]["id"])
                    or not _object_type_matches(collisions[0].get("type"), node_specs[0],
                        actual_class_id=class_rows[0].get("classId"))):
                raise OperationContractError(
                    "INVALID_TARGET_TYPE",
                    "object.create list merge collision has a different live object type.",
                    details={
                        "list": list_name,
                        "expected": node_specs[0]["canonical_type"],
                        "actual": collisions[0].get("type"),
                    },
                )
            node_specs[0]["preexisting_id"] = collisions[0].get("id")
            merge_fields = _object_spec_return_fields(node_specs[0])
            merge_options: dict[str, Any] = {"return": merge_fields}
            if platform is not None:
                merge_options["platform"] = platform
            merge_rows = _rows(
                read(
                    OBJECT_GET_URI,
                    {"from": {"id": [collisions[0].get("id")]}},
                    merge_options,
                )
            )
            if (len(merge_rows) != 1 or not _object_spec_row_matches(merge_rows[0], node_specs[0], collisions[0]["id"])):
                raise OperationContractError(
                    "INVALID_READBACK",
                    "The merged object.create list member must resolve exactly once.",
                )
            merge_field_snapshots.append(
                {
                    "object_id": collisions[0].get("id"),
                    "fields": merge_fields,
                    "platform": platform,
                    "rows": merge_rows,
                }
            )
            node_specs[0]["pre_state"] = merge_rows[0]
            spec_by_path = {str(spec["request_path"]): spec for spec in node_specs}
            for spec in node_specs:
                if spec is not node_specs[0]:
                    parent_spec = spec_by_path[str(spec["parent_request_path"])]
                    candidates = [row for row in parent_spec.get("preexisting_children", [])
                                  if str(row.get("name", "")).casefold() == str(spec["requested_name"]).casefold()]
                    if len(candidates) > 1:
                        raise OperationContractError("AMBIGUOUS_IDENTITY", "A merged list descendant name is not unique.")
                    if candidates:
                        candidate_id = candidates[0]["id"]
                        candidates = _read_object_id_rows(candidate_id, fields=_object_spec_return_fields(spec), read=read)
                        if (len(candidates) != 1 or not _same_identity(candidates[0].get("id"), candidate_id)
                                or not _object_type_matches(candidates[0].get("type"), spec,
                                actual_class_id=candidates[0].get("classId"))):
                            raise OperationContractError("INVALID_TARGET_TYPE", "A merged list descendant has another live type.")
                        spec["preexisting_id"] = candidates[0]["id"]
                        spec["pre_state"] = candidates[0]
                        spec["requested_name"] = candidates[0]["name"]
                if spec.get("preexisting_id") is not None:
                    children_before = _read_direct_children(spec["preexisting_id"], fields=IDENTITY_RETURN_FIELDS, read=read)
                    spec["preexisting_children"] = children_before
                    merge_children_snapshots.append({"object_id": spec["preexisting_id"], "fields": list(IDENTITY_RETURN_FIELDS), "rows": children_before})
                    if spec is not node_specs[0]:
                        fields = _object_spec_return_fields(spec)
                        options = {"return": fields, **({"platform": platform} if platform else {})}
                        observed = _rows(read(OBJECT_GET_URI, {"from": {"id": [spec["preexisting_id"]]}}, options))
                        if len(observed) != 1 or not _object_spec_row_matches(observed[0], spec, spec["preexisting_id"]):
                            raise OperationContractError("INVALID_READBACK", "Merged list descendant lost its exact identity.")
                        spec["pre_state"] = observed[0]
                        merge_field_snapshots.append({"object_id": spec["preexisting_id"], "fields": fields, "platform": platform, "rows": observed})
        if conflict == "rename":
            node_specs[0]["rename_collision_rows"] = collisions
    elif node_specs[0].get('action_constructor'):
        _prepare_action_collision(node_specs[0], conflict, read=read, replacement_snapshots=replace_subtree_snapshots)
        if conflict == 'replace' and any(not _is_strict_descendant_object_path(row['path'], replace_owned_root.row['path'])
                for row in node_specs[0]['action_parent_snapshot']['rows']):
            raise OperationContractError('REPLACE_TARGET_OUTSIDE_OWNED_ROOT', 'The exact Action collision must be below the reviewed replacement owner.')
    elif conflict == "fail":
        assert isinstance(root_path, str)
        rows = _read_object_path_rows(root_path, fields=IDENTITY_RETURN_FIELDS, read=read)
        if rows:
            raise OperationContractError(
                "TARGET_EXISTS",
                "object.create with on_name_conflict=fail requires the exact root path to be absent at preview.",
                details={"path": root_path, "rows": rows},
            )
        path_snapshots.append({"path": root_path, "fields": list(IDENTITY_RETURN_FIELDS), "rows": []})
    elif conflict == "merge":
        assert isinstance(root_path, str)
        for spec in node_specs:
            if spec.get('action_constructor'):
                continue
            expected_path = _request_node_expected_path(parent.row.get("path"), spec, node_specs)
            fields = _object_spec_return_fields(spec)
            rows = _read_object_path_rows(expected_path, fields=fields, read=read)
            if len(rows) > 1:
                raise OperationContractError(
                    "AMBIGUOUS_IDENTITY",
                    "object.create merge path must resolve to at most one object.",
                    details={"path": expected_path, "rows": rows},
                )
            if rows and not _object_type_matches(rows[0].get("type"), spec, actual_class_id=rows[0].get("classId")):
                raise OperationContractError(
                    "INVALID_TARGET_TYPE",
                    "object.create merge collision has a different live object type.",
                    details={"path": expected_path, "expected": spec["canonical_type"], "actual": rows[0].get("type")},
                )
            path_snapshots.append({"path": expected_path, "fields": fields, "rows": rows})
            spec["expected_path"] = expected_path
            if rows:
                spec["preexisting_id"] = rows[0].get("id")
                spec["pre_state"] = rows[0]
                children_before = _read_direct_children(spec["preexisting_id"], fields=IDENTITY_RETURN_FIELDS, read=read)
                spec["preexisting_children"] = children_before
                merge_children_snapshots.append({"object_id": spec["preexisting_id"],
                    "fields": list(IDENTITY_RETURN_FIELDS), "rows": children_before})
    elif conflict == "rename":
        assert isinstance(root_path, str)
        rows = _read_object_path_rows(root_path, fields=IDENTITY_RETURN_FIELDS, read=read)
        if len(rows) > 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "object.create rename collision path must resolve to at most one object.",
                details={"path": root_path, "rows": rows},
            )
        path_snapshots.append({"path": root_path, "fields": list(IDENTITY_RETURN_FIELDS), "rows": rows})
        if not rows:
            node_specs[0]["expected_path"] = root_path
    else:  # replace
        assert isinstance(root_path, str)
        if replace_owned_root is None:  # pragma: no cover - guarded above and by request parsing.
            raise OperationContractError(
                "REPLACE_OWNERSHIP_REQUIRED",
                "object.create replace lacks its live-resolved owned root.",
            )
        owned_root_path = _absolute_live_object_path(
            replace_owned_root.row.get("path"),
            field="replace_owned_root.path",
        )
        if not _is_strict_descendant_object_path(root_path, owned_root_path):
            raise OperationContractError(
                "REPLACE_TARGET_OUTSIDE_OWNED_ROOT",
                "The exact object.create collision must be strictly below replace_owned_root.",
                details={"collision_path": root_path, "replace_owned_root_path": owned_root_path},
            )
        rows = _read_object_path_rows(root_path, fields=IDENTITY_RETURN_FIELDS, read=read)
        if len(rows) != 1:
            raise OperationContractError(
                "REPLACE_TARGET_REQUIRED" if not rows else "AMBIGUOUS_IDENTITY",
                "object.create replace requires the exact root path to resolve to one existing object.",
                details={"path": root_path, "row_count": len(rows), "rows": rows},
            )
        collision_row = rows[0]
        if collision_row.get("path") != root_path:
            raise OperationContractError(
                "IDENTITY_MISMATCH",
                "The live replace collision row does not match the exact requested root path.",
                details={"expected_path": root_path, "row": collision_row},
            )
        collision_id = collision_row.get("id")
        if not _valid_object_id(collision_id):
            raise OperationContractError(
                "INVALID_READBACK",
                "The live replace collision row lacks a canonical GUID.",
                details={"row": collision_row},
            )
        collision = ResolvedObject(
            identity=ObjectIdentity(path=root_path),
            object=collision_id,
            resolution="live-exact-create-root-collision",
            row=collision_row,
        )
        _reject_protected_replace_boundary(collision)
        if _same_identity(collision.object, replace_owned_root.object):
            raise OperationContractError(
                "REPLACE_TARGET_OUTSIDE_OWNED_ROOT",
                "The replace collision cannot be replace_owned_root itself.",
                details={"collision": collision.as_dict(), "replace_owned_root": replace_owned_root.as_dict()},
            )
        roles["replace_collision"] = collision
        subtree_rows = _capture_replace_subtree_snapshot(
            collision,
            read=read,
        )
        path_snapshots.append(
            {"path": root_path, "fields": list(IDENTITY_RETURN_FIELDS), "rows": rows}
        )
        replace_subtree_snapshots.append(
            {
                "root_id": collision.object,
                "root_path": root_path,
                "fields": list(OBJECT_REPLACE_SNAPSHOT_FIELDS),
                "rows": subtree_rows,
            }
        )
        for spec in node_specs:
            spec["expected_path"] = _request_node_expected_path(
                parent.row.get("path"),
                spec,
                node_specs,
            )

    for spec in node_specs[1:]:
        if spec.get('action_constructor'):
            _prepare_action_collision(spec, conflict, read=read,
                replacement_snapshots=replace_subtree_snapshots, specs=node_specs)

    from .saved_object_construction import graph_boundary, SavedConstructorError
    try:
        saved_constructors = graph_boundary(node_specs, parent=parent, version=request.version,
            conflict=requested_conflict, read=read)
    except SavedConstructorError as exc:
        raise OperationContractError(exc.code, str(exc)) from exc
    parent_children = (
        _read_direct_children(
            parent.object,
            fields=IDENTITY_RETURN_FIELDS,
            read=read,
        )
        if list_name is None
        else []
    )
    from .planned_references import apply_result_name_choices
    apply_result_name_choices(node_specs, result_context)
    trusted_root = operation_graph_nodes._materialize_canonical_object_node(
        normalized.root,
        canonical_types=canonical_types,
        resolved_references=resolved_references,
        derived_properties=derived_properties,
        native_nodes=render_native_nodes,
        constructor_names={spec["request_path"]: spec["saved_constructor"]["native_name"] for spec in node_specs
            if spec.get("saved_constructor", {}).get("object_type") == "SearchCriteria"},
        prepared_names=result_context["prepared_names"] if result_context else None,
    )
    if node_specs[0].get("inner_identity", {}).get("collection") == "Playlist":
        trusted_root["name"] = ""
    null_reference_omissions = _omit_new_sound_null_reference_assignments(
        version=request.version, conflict=conflict, root_path=root_path, list_name=list_name,
        node_specs=node_specs, native_nodes=render_native_nodes, path_snapshots=path_snapshots,
    )
    from .effect_render_conditions import prepare_graph, EffectRenderConditionError
    try:
        effect_render_chains = prepare_graph(node_specs, render_native_nodes, version=request.version, read=read,
            root_parent=parent, root_collection=list_name)
    except EffectRenderConditionError as exc:
        raise OperationContractError(exc.code, str(exc), details=exc.details) from exc
    dispatch_args = {
        "parent": parent.object,
        **trusted_root,
        "onNameConflict": conflict,
        "autoAddToSourceControl": auto_add_to_source_control,
    }
    if platform is not None:
        dispatch_args["platform"] = platform
    if list_name is not None:
        dispatch_args["list"] = list_name
    from .owned_result_stages import creation_stage_count
    preview = _closed_operation_preview(
        uri="ak.wwise.core.object.create",
        args=dispatch_args,
        options={},
        version=request.version,
        family="object-mutation",
        metadata={
            "closed_object_tree": True,
            "action_collisions": _action_collision_preview(node_specs, conflict),
            "fresh_action_parents": [node['fresh_action_parent'] for node in node_specs if node.get('fresh_action_parent')],
            "constructor_notes": {"new_objects": "apply_requested_notes", "merged_existing": "preserve_existing_notes", "edit_existing_notes": "configure_exact_existing_GUID"},
            **({"native_default_reference_omissions": null_reference_omissions} if null_reference_omissions else {}),
            "native_name_bindings": result_context["renames"] if result_context else [],
            **({"result_reference_execution": {"mode": "owned_result_stages", "native_selected_names_known": False,
                "dependent_write": "after actual GUID/class/parent/membership binding",
                "stage_count": creation_stage_count(node_specs) + sum(1 for node in node_specs for field in node.get("references", []) if "target_request_path" in field)}}
                if result_context and (result_context['renames'] or result_context.get('duplicate_sibling_groups')) else {}),
            "node_count": len(node_specs),
            "on_name_conflict": conflict,
            "platform": platform,
            "list": list_name,
            "auto_add_to_source_control": auto_add_to_source_control,
            "replaced_subtree_node_count": (
                len(replace_subtree_snapshots[0]["rows"])
                if replace_subtree_snapshots
                else 0
            ),
        },
    )
    for spec in node_specs:
        if spec.get("new_object_default_evidence") and spec.get("preexisting_id"):
            raise OperationContractError(
                "NEW_OBJECT_DEPENDENCY_EXISTING_TARGET",
                "Class defaults cannot authorize fields on an existing object. Bind the existing exact object and select its live Field Handles in a separate Preview.",
            )
    graph_guard = {
        "kind": "object-create-graph",
        "path_snapshots": path_snapshots,
        "children_snapshots": (
            [
                {
                    "object_id": parent.object,
                    "fields": list(IDENTITY_RETURN_FIELDS),
                    "rows": parent_children,
                }
            ]
            if list_name is None
            else []
        ) + merge_children_snapshots,
        "list_snapshots": list_snapshots,
        "field_snapshots": merge_field_snapshots,
        "subtree_snapshots": replace_subtree_snapshots,
    }
    verification = {
        "kind": "object-create-graph",
        "version": request.version,
        "parent_id": parent.object,
        "on_name_conflict": conflict,
        "list": list_name,
        "list_before": list_before,
        "nodes": node_specs,
        "preexisting_root_rows": (
            path_snapshots[0]["rows"]
            if path_snapshots
            else node_specs[0].get("rename_collision_rows", [])
        ),
        "replaced_subtree_rows": (
            replace_subtree_snapshots[0]["rows"]
            if replace_subtree_snapshots
            else []
        ),
    }
    if conflict == "replace":
        cleanup = {
            "kind": "retain-project-and-outputs",
            "description": "Retain the project and replacement; the replaced subtree is not automatically reconstructed.",
            "automatic": False,
            "automatic_retry": False,
            "replace_owned_root_id": replace_owned_root.object if replace_owned_root is not None else None,
            "irreversible_preexisting_changes": True,
        }
    else:
        cleanup = {
            "kind": "retain-project-and-outputs",
            "automatic": False,
            "automatic_retry": False,
            "source": "execution_result.id",
            "irreversible_preexisting_changes": conflict == "merge",
        }
    state = {"object_graph_guard": graph_guard, "object_create_nodes": node_specs, "effect_render_chains": effect_render_chains}
    if saved_constructors:
        state["saved_object_constructors"] = saved_constructors
    from .creation_observations import ordinary_creation_fields, ordinary_creation_graph
    try:
        ordinary_creation_graph(verification, state, parent=parent.row)
    except ValueError:
        history_fields = []
    else:
        history_fields = [field for node in node_specs for field in (ordinary_creation_fields(node) or [])]
    if history_fields:
        from .edit_history_business import capture_field_read_platform
        state["field_read_platform"] = capture_field_read_platform(request.version, platform, read=read)
    condition_guards = [spec["condition_metadata_guard"] for spec in node_specs if "condition_metadata_guard" in spec]
    if condition_guards:
        state["condition_metadata_guards"] = condition_guards
    related = [item for spec in node_specs for item in spec.get("related_conditions", [])]
    if related:
        state["related_conditions"] = related
    if result_context:
        graph_guard["path_snapshots"].extend(result_context["path_snapshots"])
        state["planned_reference_context"] = result_context
        from .owned_result_stages import prepare as prepare_owned_stages
        try:
            stage_plan = prepare_owned_stages(preview.envelope.uri, preview.envelope.args, preview.envelope.options,
                node_specs, result_context, request.version, root_parent=parent.row, parent_children=parent_children)
        except ValueError as exc:
            raise OperationContractError("PLANNED_REFERENCE_STAGING_UNAVAILABLE", str(exc)) from exc
        if stage_plan is not None:
            from .owned_result_stages import FIELDS as stage_fields
            parent_rows = _rows(read(OBJECT_GET_URI, {'from': {'id': [parent.object]}}, {'return': stage_fields}))
            if (len(parent_rows) != 1 or not _same_identity(parent_rows[0].get('id'), parent.object)
                    or any(parent_rows[0].get(key) != parent.row.get(key) for key in ('name', 'type', 'path'))
                    or type(parent_rows[0].get('classId')) is not int or not any(info.class_id == parent_rows[0]['classId']
                        and info.name == parent_rows[0].get('type') for info in type_catalog)):
                raise OperationContractError('INVALID_READBACK', 'Staged creation parent requires its exact live GUID/class identity')
            stage_plan['parent_before'] = parent_rows[0]
            graph_guard['field_snapshots'].append({'object_id': parent.object, 'fields': stage_fields, 'platform': None, 'rows': parent_rows})
            state["owned_result_stages"] = stage_plan
            from .owned_result_stages import preservation_rows
            try:
                preservation_rows({'verification_plan': verification, 'pre_state': state})
            except ValueError as exc:
                raise OperationContractError('PLANNED_REFERENCE_STAGING_UNAVAILABLE', str(exc)) from exc
            from .edit_history_business import capture_field_read_platform
            state["field_read_platform"] = capture_field_read_platform(request.version,
                stage_plan["creation_args"].get("platform"), read=read)
    if documented_guards:
        state["documented_list_guards"] = documented_guards
    from .documented_list_fields import capture_slot_reference_targets
    reference_targets = capture_slot_reference_targets(node_specs, roles)
    if reference_targets:
        state["documented_list_reference_targets"] = reference_targets
    return preview, roles, state, verification, cleanup


def verify_legacy(*, operation, plan, execution_result, assertions, readbacks, check, read_object) -> VerificationResult | None:
    """Observe an existing historical creation preview without issuing new plans of this kind."""
    created_id = _execution_result_id(execution_result)
    if created_id is None:
        check("execution returned created GUID", False, dict(execution_result))
        return _verification(operation, assertions, readbacks)
    rows = read_object(object_id=created_id, fields=("id", "name", "type", "path", "parent", "notes"))
    check("created GUID resolves exactly once", len(rows) == 1, rows)
    if len(rows) == 1:
        row = rows[0]
        expected = plan.get("expected", {})
        check("created GUID is stable", _same_identity(row.get("id"), created_id), {"actual": row.get("id"), "expected": created_id})
        check("created name matches", row.get("name") == expected.get("name"), {"actual": row.get("name"), "expected": expected.get("name")})
        check(
            "created parent matches",
            _same_identity(_parent_value(row.get("parent")), expected.get("parent_id")),
            {"actual": _parent_value(row.get("parent")), "expected": expected.get("parent_id")},
        )
        path = row.get("path")
        check("created path ends with name", isinstance(path, str) and path.rstrip("\\").endswith("\\" + str(expected.get("name"))), path)
        if expected.get("notes") is not None:
            check("created notes match", row.get("notes") == expected.get("notes"), {"actual": row.get("notes"), "expected": expected.get("notes")})
        assertions.append(
            {
                "name": "created type is captured",
                "passed": True,
                "evidence": {
                    "requested_type": expected.get("requested_type"),
                    "reflected_type": row.get("type"),
                    "boundary": "Wwise reflection may expose a canonical base type such as PropertyContainer.",
                },
            }
        )
    return None
