"""Prepare object.set graphs and bounded per-row diagnostics from one live snapshot."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, TypeVar

from . import operation_graph_nodes, operation_limits
from .builders.common import SemanticPreview
from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .builders.metadata import (
    GET_PROPERTY_AND_REFERENCE_NAMES_URI,
    ObjectTypeMetadataRecord,
    PropertyInfoMetadataRecord,
    parse_property_and_reference_names_result,
)
from .canonical import canonical_json_bytes
from .host_paths import host_path_comparison_key
from .metadata_restrictions import MetadataRestrictionError, condition_values_equal
from .object_capabilities import OBJECT_CREATE_SPECIALIZED_CHILD_TYPES_BY_PARENT
from .object_inline_curve import InlineCurveError, prepare_inline_curve
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ReadCall,
    _mapping_sequence,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_field_dependencies import _apply_reference_activation_dependencies
from .operation_field_metadata import (
    PLATFORM_ARGUMENT_SCHEMA,
    _non_empty_string,
    _read_property_info_cached,
    _require_object_property_value,
    _require_object_reference_metadata,
    _require_platform_field_enabled,
)
from .operation_field_values import _has_field, _native_snapshot_equal, _reference_value_is_null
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
from .operation_import import (
    ImportContractError,
    _AUDIO_FILE_BASE64_VERBATIM_CONTRACT,
    regular_file_proof as import_regular_file_proof,
    language_requires_live_project_validation,
    normalize_inline_audio_file,
    normalize_originals_subfolder,
    validate_import_media_extension,
)
from .operation_import_originals import (
    _import_language_name,
    _import_path_leaf_name,
    _localized_import_read_language,
    _read_import_originals_context,
)
from .operation_languages import (
    GET_PROJECT_INFO_URI,
    _bounded_language_choice_details,
    _read_import_language_inventory,
    _select_construction_language,
)
from .operation_object import (
    DEFAULT_MAX_NODES,
    DEFAULT_MAX_REQUEST_BYTES,
    OBJECT_SET_REFERENCE_ARRAY_VERSIONS,
    ObjectCurveDescriptor,
    ObjectImportDescriptor,
    ObjectOperationContractError,
    normalize_object_forest,
    normalize_object_import,
    normalize_object_lists,
    normalize_property_descriptors,
    normalize_reference_descriptors,
)
from .operation_object_reads import (
    OBJECT_LIST_SNAPSHOT_FIELDS,
    _PLUGIN_GUID,
    _absolute_live_object_path,
    _dedupe_fields,
    _object_type_matches,
    _object_type_token,
    _ordinary_object_type_matches,
    _read_direct_children,
    _read_object_id_rows,
    _read_object_list,
    _read_object_path_rows,
    _read_object_type_catalog,
    _require_object_class_id,
    _resolve_import_audio_source_class,
    _valid_object_id,
)
from .operation_object_text import _reject_non_intrinsic_object_name_operation
from .operation_preview import _closed_operation_preview
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    parent_value as _parent_value,
    reference_identity as _reference_identity,
    object_rows as _rows,
    same_identity as _same_identity,
)
from .operation_reference_targets import _require_reference_target_allowed
from .operation_replacement import (
    OBJECT_REPLACE_MAX_SUBTREE_NODES,
    OBJECT_REPLACE_SNAPSHOT_FIELDS,
    _capture_object_list_replace_subtrees,
    _capture_replace_subtree_snapshot,
    _normalize_object_list_snapshot,
    _reject_protected_replace_boundary,
)
from .operation_rtpc_rows import (
    _OBJECT_SET_RTPC_NODE_ARGUMENT_SCHEMA,
    _RTPC_CONTROL_INPUT_ARGUMENT_SCHEMA,
    _RTPC_POINT_ARGUMENT_SCHEMA,
    _prepare_owned_control_replacement,
    _require_owned_control_input_reference,
    _rtpc_pair_key,
    _validate_graph_rtpc_capacity,
)
from .owned_control_inputs import OwnedControlInputDescriptor


OBJECT_SET_IMPORT_VERSIONS = frozenset(
    {"2023.1", "2024.1", "2025.1"}
)
MAX_OBJECT_SET_BATCH_CHECK_READS = 512
MAX_OBJECT_SET_BATCH_CHECK_MESSAGE_CHARS = 1024

_OBJECT_GRAPH_REFERENCE_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    **_OBJECT_REFERENCE_ARGUMENT_SCHEMA,
    "properties": {**_OBJECT_REFERENCE_ARGUMENT_SCHEMA["properties"],
                   "target": {"oneOf": [*_RTPC_CONTROL_INPUT_ARGUMENT_SCHEMA["oneOf"], {"type": "null"},
                       {"type": "array", "maxItems": 32, "items": IDENTITY_ARGUMENT_SCHEMA,
                        "supported_versions": sorted(OBJECT_SET_REFERENCE_ARRAY_VERSIONS)},
                       {"type": "object", "required": ["curve_points"], "additionalProperties": False,
                        "properties": {"curve_points": {"type": "array", "maxItems": 256,
                                                          "items": _RTPC_POINT_ARGUMENT_SCHEMA}}}]}},
}


_OBJECT_SET_IMPORT_FILE_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": [],
    "optional": [
        "audio_file",
        "audio_file_base64",
        "originals_subfolder",
        "language",
        "object_type",
    ],
    "additionalProperties": False,
    "description": "Exactly one of audio_file or audio_file_base64 is required.",
    "properties": {
        "audio_file": {
            "type": "string",
            "absoluteRegularFile": True,
            "description": "Absolute WAV, AMB, MID, or MIDI source file proved before preview.",
        },
        "audio_file_base64": {
            "type": "string",
            "minLength": 17,
            "maxLength": 256 * 1024,
            "description": (
                "A relative .wav path below Project Originals, a vertical bar, "
                "and bounded canonical RIFF/WAVE base64 data. Treat caller-"
                "provided inline data as opaque: copy the complete value "
                "character-for-character and stop before preview if exact "
                "preservation is uncertain."
            ),
            "verbatim_contract": _AUDIO_FILE_BASE64_VERBATIM_CONTRACT,
        },
        "originals_subfolder": {
            "type": "string",
            "maxLength": 512,
            "description": "Reviewed relative subfolder below Wwise Originals.",
        },
        "language": {
            "type": "string",
            "minLength": 1,
            "maxLength": 128,
            "description": (
                "SFX or an exact existing Project language name for this media file."
            ),
        },
        "object_type": {
            **_OBJECT_CREATE_TYPE_TOKEN_SCHEMA,
            "description": (
                "Exact live metadata token for the object created for this "
                "imported media file."
            ),
        },
    },
}
_OBJECT_SET_IMPORT_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["files"],
    "optional": ["auto_add_to_source_control"],
    "additionalProperties": False,
    "properties": {
        "files": {
            "type": "array",
            "minItems": 1,
            "maxItems": 16,
            "items": _OBJECT_SET_IMPORT_FILE_ARGUMENT_SCHEMA,
        },
        "auto_add_to_source_control": {"type": "boolean"},
    },
}
_OBJECT_SET_NODE_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["type", "name"],
    "additionalProperties": False,
    "properties": {
        "type": _OBJECT_CREATE_TYPE_TOKEN_SCHEMA,
        "name": {"type": "string", "minLength": 1},
        "notes": {"type": "string"},
        "platform": {
            **PLATFORM_ARGUMENT_SCHEMA,
            "description": (
                "Per-node platform override available in Wwise 2022.1-2025.1."
            ),
        },
        "language": {
            "type": "string",
            "minLength": 1,
            "maxLength": 128,
            "description": (
                "Exact existing Project language name for a newly created Sound Voice; "
                "available in Wwise 2022.1 and newer."
            ),
        },
        "import": {
            **_OBJECT_SET_IMPORT_ARGUMENT_SCHEMA,
            "supported_versions": ["2023.1", "2024.1", "2025.1"],
        },
        "properties": {"type": "array", "items": _OBJECT_PROPERTY_ARGUMENT_SCHEMA},
        "references": {"type": "array", "items": _OBJECT_GRAPH_REFERENCE_ARGUMENT_SCHEMA},
        "children": {
            "type": "array",
            "description": (
                "Recursive closed object.set node DSL with the same fields; "
                "depth 8 and 128 total nodes."
            ),
        },
        "lists": {
            "type": "array", "maxItems": 32,
            "description": "Recursive owned lists of the same closed node DSL; list mode inherits from the existing target row.",
        },
    },
}
_OBJECT_LIST_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["name", "objects"],
    "additionalProperties": False,
    "properties": {
        "name": {**_OBJECT_LIST_NAME_SCHEMA, "description": (
            "Canonical Wwise object-list name without the native @ prefix. "
            "Unnamed RTPC members use their closed object.set pair/curve variant; plug-in construction remains dedicated.")},
        "objects": {
            "type": "array",
            "maxItems": 32,
            "items": {"oneOf": [_OBJECT_SET_NODE_ARGUMENT_SCHEMA, _OBJECT_SET_RTPC_NODE_ARGUMENT_SCHEMA]},
            "description": (
                "Closed recursive object-node DSL. An empty array is meaningful "
                "only with list_mode=replaceAll, where it clears the reviewed list."
            ),
        },
    },
}


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "object.set": spec(
            "object.set",
            "ak.wwise.core.object.set",
            "object-mutation",
            "Batch fields, renames, recursive children, and closed object-list creation against live-resolved targets.",
            ("objects",),
            (
                "platform",
                "list_mode",
                "on_name_conflict",
                "auto_add_to_source_control",
                "documented_list_bindings",
                "graph_result_bindings",
                "voice_source_staging",
            ),
            argument_contract={
                **_object_contract(
                    ("objects",),
                    {
                        "objects": {
                            "type": "array",
                            "minItems": 1,
                            "description": (
                                "Each existing object that receives fields or new direct children is its own "
                                "target row, including an existing nested container."
                            ),
                            "items": _object_contract(
                                ("object",),
                                {
                                    "object": IDENTITY_ARGUMENT_SCHEMA,
                                    "name": {"type": "string", "minLength": 1,
                                        "description": "Exact new name of this existing GUID; child creation conflict policy does not choose a different name."},
                                    "notes": {"type": "string"},
                                    "platform": PLATFORM_ARGUMENT_SCHEMA,
                                    "list_mode": {
                                        "type": "string",
                                        "enum": ["append", "replaceAll"],
                                    },
                                    "on_name_conflict": {
                                        "type": "string",
                                        "enum": ["fail", "rename", "merge", "replace"],
                                        "description": "Collision policy for new child/list-member creation; existing GUID name edits remain exact.",
                                    },
                                    "properties": {"type": "array", "items": _OBJECT_PROPERTY_ARGUMENT_SCHEMA},
                                    "references": {"type": "array", "items": _OBJECT_GRAPH_REFERENCE_ARGUMENT_SCHEMA},
                                    "import": {
                                        **_OBJECT_SET_IMPORT_ARGUMENT_SCHEMA,
                                        "supported_versions": ["2023.1", "2024.1", "2025.1"],
                                        "description": (
                                            "Import media into the existing live-resolved target. "
                                            "Only reviewed importable object types are accepted."
                                        ),
                                    },
                                    "children": {
                                        "type": "array",
                                        "items": _OBJECT_SET_NODE_ARGUMENT_SCHEMA,
                                        "description": (
                                            "Only genuinely new direct children belong here. Never redeclare an "
                                            "existing nested container as a child; give it a separate objects[] "
                                            "row and put only its new descendants there."
                                        ),
                                    },
                                    "lists": {
                                        "type": "array",
                                        "maxItems": 32,
                                        "items": _OBJECT_LIST_ARGUMENT_SCHEMA,
                                        "description": (
                                            "Closed native object-list assignments. Plug-in and RTPC "
                                            "lists remain routed through object.createPlugin and object.setRTPC."
                                        ),
                                    },
                                },
                                optional=(
                                    "name",
                                    "notes",
                                    "platform",
                                    "list_mode",
                                    "on_name_conflict",
                                    "properties",
                                    "references",
                                    "import",
                                    "children",
                                    "lists",
                                ),
                            ),
                        },
                        "platform": PLATFORM_ARGUMENT_SCHEMA,
                        "list_mode": {
                            "type": "string",
                            "enum": ["append", "replaceAll"],
                            "default": "append",
                        },
                        "on_name_conflict": {
                            "type": "string",
                            "enum": ["fail", "rename", "merge", "replace"],
                            "default": "fail",
                            "description": (
                                "Applies only to genuinely new children, never to existing objects[] "
                                "targets. Omission defaults to fail. Use fail for children requested "
                                "as new or absent; use merge only when the user explicitly requests "
                                "collision merging for a new child name."
                            ),
                        },
                        "auto_add_to_source_control": {"type": "boolean", "default": False},
                        "graph_result_bindings": _GRAPH_RESULT_BINDINGS_ARGUMENT_SCHEMA,
                        "voice_source_staging": {"type": "object", "description": "Gateway-generated exact staged declaration/provenance; strictly reparsed, never caller-authored."},
                        "documented_list_bindings": {"type": "array", "maxItems": 128,
                            "items": {"type": "object"}, "description": "Gateway-owned documented List source/owner proofs; never forwarded."},
                    },
                    optional=(
                        "platform",
                        "list_mode",
                        "on_name_conflict",
                        "auto_add_to_source_control",
                        "documented_list_bindings",
                        "graph_result_bindings",
                        "voice_source_staging",
                    ),
                ),
                "maximumCanonicalRequestBytes": DEFAULT_MAX_REQUEST_BYTES,
            },
            identity_arguments=("objects[].object",),
            constraints=(
                "seal every target and field pre-state before one non-retryable batch dispatch",
                "nested containers receiving descendants are separate objects[] targets; children are new direct descendants",
                "existing objects[] targets do not imply merge; on_name_conflict applies only to new child/list-member names",
                "top-level platform, list_mode, and on_name_conflict may be overridden by one closed target row",
                "a requested name keeps the same GUID and parent; fail/rename collisions are sealed before dispatch",
                "each target row may set properties/references for one effective platform; link state remains the dedicated object.setLinked operation",
                "closed object lists are emitted only from [{name, objects}] descriptors; plug-ins and RTPCs remain dedicated operations",
                "replaceAll seals every current direct list member and every descendant GUID, rechecks the complete snapshot before execution, and verifies exact replacement afterward",
                "canonical request limit: 262144 bytes including inline Base64 audio",
                "auto_add_to_source_control is explicit and defaults to false",
                "partial results or per-target readback mismatches fail verification",
                "targets without a mutable intrinsic name, including derived, embedded-value, and owned-collection objects, may receive supported fields, references, or notes but cannot supply name",
            ),
            supported_versions=("2022.1", "2023.1", "2024.1", "2025.1"),
            parent_child_contract=OBJECT_CREATE_SPECIALIZED_CHILD_TYPES_BY_PARENT,
            selection_guidance=_selection_guidance(
                use_when=(
                    "One atomic request changes fields, references, or lists on existing targets.",
                    "Multiple existing targets.",
                    "Children are appended directly to an explicitly existing descendant container below the named request root; the named request root itself is not that descendant insertion target.",
                    "2023.1+: subordinate media import in an existing-target mutation.",
                ),
                avoid_when=(
                    "One isolated rename, notes, property, or reference edit.",
                    "A new recursive root or only descendant merge below an unchanged same-name root.",
                    "Primary media import.",
                    "Plug-in creation, RTPC edits, or platform linking.",
                ),
                preferred_over=(
                    ("object.setName", "rename within atomic batch"),
                    ("object.setNotes", "notes within atomic batch"),
                    ("object.setProperty", "properties within atomic batch"),
                    ("object.setReference", "references within atomic batch"),
                    ("audio.import", "2023.1+: subordinate import in existing-target mutation"),
                ),
                choose_instead=(
                    (
                        "object.create",
                        "new root or only merges descendants below one unchanged same-name existing request root",
                    ),
                    ("audio.import", "primary media import"),
                    ("object.createPlugin", "Source or Effect creation"),
                    ("object.setRTPC", "RTPC curve edit"),
                    ("object.setLinked", "platform link state"),
                ),
            ),
        ),
    }


def _object_set_default_container_target_contract(
    *,
    version: str | None,
) -> dict[str, Any]:
    return {
        "contract": "waapi-skill.object-set-default-container-target/v1",
        "applies_when": (
            "The user names one or more existing targets relative to the "
            "current-version default container Work Unit."
        ),
        "resolved_target": _default_container_work_unit_target(version=version),
        "exact_path": {
            "base_path_source": "resolved_target",
            "separator": "\\",
            "append_user_stated_descendant_segments": True,
        },
        "dynamic_actor_mixer_metadata_scope": (
            _actor_mixer_metadata_scope(version=version)
        ),
        "required_sequence": [
            "operation-schema object.set",
            "one metadata discover when a dynamic field token is unknown",
            "preview",
        ],
        "forbidden_intermediate_routes": ["project-default-work-units"],
    }


def prepare_batch_check(
    request: OperationRequest,
    *,
    read_call: ReadCall,
    prepare_operation: Callable[..., Any],
) -> ReadCall:
    """Check every object.set row and return the same bounded read snapshot."""

    if request.operation != "object.set":
        raise OperationContractError(
            "INVALID_REQUEST",
            "The multi-row batch check is available only for object.set.",
        )
    raw_objects = _mapping_sequence(request.arguments.get("objects"), field="objects")
    cache: dict[bytes, Mapping[str, Any]] = {}

    def cached_read(
        uri: str,
        args: Mapping[str, Any],
        options: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        key = canonical_json_bytes(
            {"uri": uri, "args": dict(args), "options": dict(options)}
        )
        existing = cache.get(key)
        if existing is not None:
            return dict(existing)
        if len(cache) >= MAX_OBJECT_SET_BATCH_CHECK_READS:
            raise OperationContractError(
                "OPERATION_DRAFT_CHECK_LIMIT_EXCEEDED",
                "Operation Draft live check exceeded its fixed read ceiling.",
                details={"limit": MAX_OBJECT_SET_BATCH_CHECK_READS},
            )
        result = read_call(uri, args, options)
        if not isinstance(result, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                f"Readback for {uri} must be a JSON object.",
                details={"uri": uri, "actual_type": type(result).__name__},
            )
        normalized = dict(result)
        cache[key] = normalized
        return dict(normalized)

    if (request.arguments.get("graph_result_bindings") or any(
            "planned_owner" in binding for binding in request.arguments.get("documented_list_bindings", []))):
        # Cross-row result references have one graph scope. Slicing a row would
        # detach its target and alter the normalized occurrence paths.
        prepare_operation(request, read_call=cached_read)
        return cached_read

    common_arguments = {
        key: value
        for key, value in request.arguments.items()
        if key != "objects"
    }
    issues: list[dict[str, Any]] = []
    repair_bytes_remaining = operation_limits.MAX_OBJECT_SET_BATCH_CHECK_REPAIR_BYTES
    for row_index, row in enumerate(raw_objects):
        row_request = OperationRequest(
            contract=request.contract,
            version=request.version,
            operation=request.operation,
            arguments={**common_arguments, "objects": [dict(row)]},
        )
        try:
            prepare_operation(row_request, read_call=cached_read)
        except OperationContractError as exc:
            issue = {
                "row_index": row_index,
                "error_code": exc.error_code,
                "message": str(exc)[:MAX_OBJECT_SET_BATCH_CHECK_MESSAGE_CHARS],
            }
            if exc.error_code == "UNKNOWN_PROJECT_LANGUAGE" and "available" in exc.details:
                choices = _bounded_language_choice_details(exc.details, byte_budget=repair_bytes_remaining)
                if choices is not None:
                    issue["details"] = choices
                    repair_bytes_remaining -= len(canonical_json_bytes(choices))
                else:
                    issue["details"] = {"field": "language", "available": [],
                        "available_total": exc.details["available_total"], "available_returned": 0,
                        "available_truncated": True,
                        "language_discovery": {"available": True, "source": "metadata_types_exact_Language", "membership_bound": 1000, "follow": "query_command_then_result_detail_next_command"},
                        "repair_details": "aggregate_repair_budget_exhausted", "mutation_dispatched": False}
            if exc.error_code == "REFERENCE_ACTIVATION_REQUIRED":
                # Preserve the exact owner and staged repair at this public
                # batch-check boundary, under one aggregate output budget.
                repair_size = len(canonical_json_bytes(exc.details))
                if repair_size <= repair_bytes_remaining:
                    issue["details"] = exc.details
                    repair_bytes_remaining -= repair_size
                else:
                    issue["details"] = {
                        "mutation_dispatched": False,
                        "repair_details": "exceeds_batch_check_budget_use_separate_exact_field_preview",
                        "limit_bytes": operation_limits.MAX_OBJECT_SET_BATCH_CHECK_REPAIR_BYTES,
                        **{key: exc.details[key] for key in ("object_id", "owner_id")
                           if isinstance(exc.details.get(key), str) and _PLUGIN_GUID.fullmatch(exc.details[key])},
                    }
            issues.append(issue)
    if issues:
        raise OperationContractError(
            "OPERATION_DRAFT_CHECK_FAILED",
            "Operation Draft live check found invalid object.set rows.",
            details={"issues": issues},
        )
    return cached_read


def prepare(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
    stage_new_graphs: bool = False,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    all_documented_bindings = list(arguments.get("documented_list_bindings", []))
    planned_bindings = [binding for binding in all_documented_bindings if "planned_owner" in binding]
    documented_bindings = [binding for binding in all_documented_bindings if "planned_owner" not in binding]
    music_playlists = []
    music_transitions = []
    planned_guards = []
    saved_constructor_batches = []
    early_merge_guards = []
    rtpc_snapshots = {}
    raw_objects = _mapping_sequence(arguments.get("objects"), field="objects")
    playlist_constructor = len(raw_objects) == 1 and "music_playlist" in raw_objects[0]
    transition_constructor = len(raw_objects) == 1 and "music_transitions" in raw_objects[0]
    conflict = "rename" if transition_constructor else "merge" if playlist_constructor else str(arguments.get("on_name_conflict", "fail"))
    global_platform = (
        _non_empty_string(arguments.get("platform"), field="platform")
        if "platform" in arguments
        else None
    )
    transition_replacement = transition_constructor and raw_objects[0]["music_transitions"]["mode"] == "replace-entire-root"
    global_list_mode = "replaceAll" if playlist_constructor or transition_replacement else str(arguments.get("list_mode", "append"))
    auto_add_to_source_control = arguments.get(
        "auto_add_to_source_control",
        False,
    )
    if not isinstance(auto_add_to_source_control, bool):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "object.set auto_add_to_source_control must be a JSON boolean.",
        )
    type_catalog = _read_object_type_catalog(read)
    render_native_nodes: dict[str, dict[str, Any]] = {}
    roles: dict[str, ResolvedObject] = {}
    dispatch_objects: list[dict[str, Any]] = []
    node_specs: list[dict[str, Any]] = []
    field_snapshots: list[dict[str, Any]] = []
    from .edit_history_business import cache_field_project_info
    from .existing_field_observations import capture_before
    existing_field_history: list[dict[str, Any]] = []
    existing_field_read = cache_field_project_info(read)
    condition_metadata_guards: list[dict[str, Any]] = []
    related_conditions: list[dict[str, Any]] = []
    reference_target_conditions: list[dict[str, Any]] = []
    children_snapshots: list[dict[str, Any]] = []
    list_snapshots: list[dict[str, Any]] = []
    list_subtree_snapshots: list[dict[str, Any]] = []
    replace_subtree_snapshots: list[dict[str, Any]] = []
    path_snapshots: list[dict[str, Any]] = []
    object_set_file_proofs: list[dict[str, Any]] = []
    requested_languages: set[str] = set()
    materialized_imports: dict[str, dict[str, Any]] = {}
    project_info_cache: dict[str, Mapping[str, Any]] = {}
    identity_cache: dict[bytes, ResolvedObject] = {}
    property_info_cache: dict[
        tuple[str, str, str],
        PropertyInfoMetadataRecord,
    ] = {}

    def seal_replace_collision(row: Mapping[str, Any]) -> None:
        collision = ResolvedObject(
            identity=ObjectIdentity(id=row.get("id")),
            object=row.get("id"),
            resolution="live-exact-set-collision",
            row=dict(row),
        )
        _reject_protected_replace_boundary(collision)
        rows = _capture_replace_subtree_snapshot(collision, read=read)
        replace_subtree_snapshots.append({
            "root_id": collision.object,
            "root_path": collision.row.get("path"),
            "fields": list(OBJECT_REPLACE_SNAPSHOT_FIELDS),
            "rows": rows,
        })

    def import_context_read(
        uri: str,
        args: Mapping[str, Any],
        options: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if uri == GET_PROJECT_INFO_URI and not args and not options:
            cached = project_info_cache.get(uri)
            if cached is not None:
                return cached
            result = read(uri, args, options)
            project_info_cache[uri] = result
            return result
        return read(uri, args, options)

    result_context = None
    result_list_bindings, result_list_proofs = {}, {}
    if arguments.get("graph_result_bindings"):
        from .planned_references import prepare_result_context
        result_nodes, result_roots, result_references = [], {}, []
        for result_index, result_item in enumerate(raw_objects):
            prefix = f"$.objects[{result_index}]"
            result_roots[prefix] = (_resolve_identity(result_item["object"], role=f"objects[{result_index}].object",
                read=read, identity_cache=identity_cache), str(result_item.get("on_name_conflict", conflict)), result_item.get("name"))
            references = normalize_reference_descriptors(result_item.get("references", []),
                request_path=prefix + ".references", allow_unions=True)
            result_references.extend(references)
            for reference in references:
                if isinstance(reference.target, OwnedControlInputDescriptor):
                    from dataclasses import replace
                    normalized = normalize_object_forest([reference.target.as_dict()["new_control_input"]], allow_platform=True).roots[0]
                    result_nodes.append(replace(normalized, request_path=prefix + ".owned_control_input",
                        parent_request_path=None, collection="ControlInput"))
            result_nodes.extend(normalize_object_forest(result_item.get("children", []), base_path=prefix + ".children",
                on_name_conflict=result_item.get("on_name_conflict", conflict),
                replace_owned=result_item.get("on_name_conflict", conflict) == "replace", allow_platform=True, allow_language=True, allow_import=request.version in OBJECT_SET_IMPORT_VERSIONS).nodes)
            for descriptor in normalize_object_lists(result_item.get("lists", []),
                    request_path=prefix + ".lists", allow_platform=True, allow_language=True,
                    allow_import=request.version in OBJECT_SET_IMPORT_VERSIONS):
                from .documented_list_fields import resolve_live_list_evidence
                owner = result_roots[prefix][0]
                proof = resolve_live_list_evidence(request.version, owner.object, descriptor.name, read=read)
                result_list_proofs[owner.object, descriptor.name] = proof
                for root in descriptor.objects:
                    result_list_bindings[root.request_path] = proof
                result_nodes.extend(descriptor.nodes)
        result_context = prepare_result_context(arguments["graph_result_bindings"], result_nodes, result_roots,
            resolve_type=lambda node: _resolve_graph_node_type(node, catalog=type_catalog, version=request.version,
                root_list_binding=result_list_bindings.get(node.request_path)), read=read, references=result_references, capture_collision=lambda row: _capture_planned_rename_collision(row, read=read))
    resolved_target_ids: dict[str, int] = {}
    for index, item in enumerate(raw_objects):
        merge_child_snapshots: list[dict[str, Any]] = []
        target = _resolve_identity(
            item.get("object"),
            role=f"objects[{index}].object",
            read=read,
            identity_cache=identity_cache,
        )
        # Legacy Playlist holds hierarchy references, not deletable owned slots.
        # Resolve the source at Preview even when clear used a lexical alias.
        if request.version in {"2023.1", "2024.1"} and any(
                descriptor.get("name") == "Playlist" and descriptor.get("objects") == []
                for descriptor in item.get("lists", [])):
            from .documented_list_fields import resolve_live_list_evidence, legacy_playlist_authority
            proof = resolve_live_list_evidence(request.version, target.object, "Playlist", read=read)
            if legacy_playlist_authority(proof) is not None:
                if any(reference.get("name") == "Playlist" for reference in item.get("references", [])):
                    raise OperationContractError("DUPLICATE_FIELD", "Choose one Playlist assignment or clear outcome")
                item = {**item, "lists": [descriptor for descriptor in item["lists"] if descriptor["name"] != "Playlist"],
                    "references": [*item.get("references", []), {"name": "Playlist", "target": []}]}
                documented_bindings = [binding for binding in documented_bindings
                    if not (binding.get("scope", {}).get("scope_value") == target.object
                        and binding.get("declaration", {}).get("name") == "Playlist")]
                documented_bindings.append({**proof, "reference_targets": []})
        platform = (
            _non_empty_string(item.get("platform"), field=f"objects[{index}].platform")
            if "platform" in item
            else global_platform
        )
        row_conflict = str(item.get("on_name_conflict", conflict))
        row_list_mode = str(item.get("list_mode", global_list_mode))
        target_key = _identity_key(target.object)
        previous_index = resolved_target_ids.get(target_key)
        if previous_index is not None:
            raise OperationContractError(
                "DUPLICATE_TARGET",
                "object.set identities must resolve to distinct live object GUIDs.",
                details={
                    "index": index,
                    "previous_index": previous_index,
                    "object_id": target.object,
                },
            )
        resolved_target_ids[target_key] = index
        roles[f"objects[{index}].object"] = target
        properties = normalize_property_descriptors(
            item.get("properties", []),
            request_path=f"$.objects[{index}].properties",
        )
        references = normalize_reference_descriptors(
            item.get("references", []),
            request_path=f"$.objects[{index}].references",
            allow_unions=True,
        )
        children = normalize_object_forest(
            item.get("children", []),
            on_name_conflict=row_conflict,
            replace_owned=row_conflict == "replace",
            base_path=f"$.objects[{index}].children",
            allow_platform=True,
            allow_language=True,
            allow_import=request.version in OBJECT_SET_IMPORT_VERSIONS,
        )
        lists = normalize_object_lists(
            item.get("lists", []),
            request_path=f"$.objects[{index}].lists",
            allow_platform=True,
            allow_language=True,
            allow_import=request.version in OBJECT_SET_IMPORT_VERSIONS,
        )
        live_source_parent = (target.row.get("type") == "Sound" and bool(children.roots)
            and all(root.plugin is not None and root.plugin.kind == "source" for root in children.roots))
        if children.roots:
            if not live_source_parent:
                _require_object_create_writable_parent(
                    target,
                    version=request.version,
                    child_types=tuple(root.type for root in children.roots),
                )
            _require_specialized_object_tree_relationships(
                children.nodes,
                version=request.version,
            )
        if lists:
            _require_object_list_owner(target)
        class_rows = _read_object_id_rows(target.object, fields=(*IDENTITY_RETURN_FIELDS, "classId"), read=read)
        if (len(class_rows) != 1 or not _same_identity(class_rows[0].get("id"), target.object)
                or any(not _native_snapshot_equal(class_rows[0].get(key), target.row.get(key))
                       for key in ("id", "name", "type", "path"))):
            raise OperationContractError("INVALID_READBACK", "Existing graph target class requires its exact bound identity.")
        target_class = class_rows[0].get("classId")
        _require_object_class_id(target_class)
        class_types = [row for row in type_catalog if row.class_id == target_class]
        if len(class_types) != 1:
            raise OperationContractError("INVALID_OBJECT_TYPE", "Existing graph target class must resolve to one live getTypes row.")
        def type_matches(row):
            return _ordinary_object_type_matches(target.row.get("type"),
                {"requested_type": row.type, "canonical_type": row.name})
        if any(type_matches(row) for row in type_catalog) and not type_matches(class_types[0]):
            raise OperationContractError("INVALID_TARGET_TYPE", "Existing ordinary native type contradicts its live class metadata.")
        if (request.version == "2025.1" and target.row.get("type") == "PluginInnerObject"
                and target_class in {5636096, 5570560} and "name" in item):
            raise OperationContractError(
                "INNER_GRAPH_RENAME_REQUIRES_SCOPED_OPERATION",
                "Remove new_name from this object.set declaration and use object.setName as a separately previewed and authorized operation, retaining exact owner, ordered List, peers and references. Other non-name fields retain their existing contracts. This graph boundary does not establish native absence.",
                details={"field": "new_name", "object_id": target.object, "class_id": target_class,
                    "required_operation": "object.setName"},
            )
        if (request.version == "2025.1" and target.row.get("type") == "PluginInnerObject"
                and target_class == 5636096):
            raise OperationContractError(
                "PLAYLIST_SLOT_OBJECT_SET_UNPROVEN",
                "Direct object.set on an existing PlaylistSlot is not admitted: Console 2025.1.7.9143 rejected the reference-and-notes request with objectType 50. Other direct shapes remain unproven. Use the closed object.setReference route for the reference outcome. For notes and reference together, use closed object.setNotes then a fresh object.setReference as two separately previewed and authorized transactions; atomic object.set support is not established.",
                details={"tracking_issues": [177, 180], "object_id": target.object,
                    "observed_host": "WwiseConsole", "observed_build": "2025.1.7.9143",
                    "observed_error": {"uri": "ak.wwise.unexpected_error", "objectType": 50,
                        "message": "Can't process object type."},
                    "observed_request": "direct_existing_slot_reference_and_notes",
                    "other_direct_shapes": "unproven", "reference_operation": "object.setReference",
                    "separate_preview_operations": ["object.setNotes", "object.setReference"],
                    "atomic_object_set": "not_established"},
            )
        target_spec: dict[str, Any] = {
            "class_id": target_class,
            "class_metadata": class_types[0].as_dict(),
            "request_path": f"$.objects[{index}]",
            "parent_request_path": None,
            "existing_target": True,
            "target_id": target.object,
            "requested_name": item.get("name", target.row.get("name")),
            "original_name": target.row.get("name"),
            "requested_type": target.row.get("type"),
            "canonical_type": target.row.get("type"),
            "collection": None,
            "on_name_conflict": row_conflict,
            "list_mode": row_list_mode,
            "notes_supplied": "notes" in item,
            "requested_notes": item.get("notes"),
            "platform": platform,
            "properties": [],
            "references": [],
        }
        if live_source_parent:
            info = _read_property_info_cached(read, cache=property_info_cache, object_id=target.object, name="IsVoice")
            if (info.type or "").casefold() not in {"bool", "boolean"}:
                raise OperationContractError("INVALID_METADATA", "A Source owner requires Boolean IsVoice metadata.")
            owner_rows = _read_object_id_rows(target.object, fields=["id", "classId", "IsVoice"], read=read, platform=platform)
            if (len(owner_rows) != 1 or not _same_identity(owner_rows[0].get("id"), target.object)
                    or owner_rows[0].get("classId") != target_class
                    or type(_field_value(owner_rows[0], "IsVoice")) is not bool):
                raise OperationContractError("INVALID_READBACK", "A Source owner requires its exact class and actual Boolean IsVoice.")
            is_voice = _field_value(owner_rows[0], "IsVoice")
            if any(root.plugin.language is not None for root in children.roots) and not is_voice:
                raise OperationContractError("PLUGIN_LANGUAGE_UNAVAILABLE", "A localized Source requires an existing Boolean Voice owner.")
            if any(prop.name.casefold() == "isvoice" and prop.value is not is_voice for prop in properties):
                raise OperationContractError("SOURCE_OWNER_CHANGE_UNRESOLVED", "Change the owner's Voice flag in a separately verified Preview before adding a Source.")
            target_spec["source_owner"] = {"is_voice": is_voice, "metadata": info.as_dict()}
        trusted: dict[str, Any] = {"object": target.object}
        render_native_nodes[target_spec["request_path"]] = trusted
        if "import" in item:
            if request.version not in OBJECT_SET_IMPORT_VERSIONS:
                raise OperationContractError(
                    "VERSION_BEHAVIOR_BOUNDARY",
                    "object.set import is available only in Wwise 2023.1-2025.1.",
                    details={"version": request.version},
                )
            try:
                row_import = normalize_object_import(
                    item.get("import"),
                    request_path=f"$.objects[{index}].import",
                )
            except ObjectOperationContractError as exc:
                raise OperationContractError(
                    exc.error_code,
                    str(exc),
                    details=exc.details,
                ) from exc
            trusted_import, import_spec = _prepare_object_set_import(
                row_import,
                version=request.version,
                canonical_type=target.row.get("type"),
                type_catalog=type_catalog,
                file_proofs=object_set_file_proofs,
                default_auto_add_to_source_control=auto_add_to_source_control,
            )
            trusted["import"] = trusted_import
            target_spec["import"] = import_spec
        if "music_transitions" in item:
            from .music_transitions import prepare as prepare_music_transitions
            def resolve_transition_target(identity, role):
                resolved = _resolve_identity(identity, role=role, read=read, identity_cache=identity_cache)
                roles[role] = resolved
                return resolved
            native_transitions, transition_proof = prepare_music_transitions(item["music_transitions"], version=request.version,
                owner=target, catalog=type_catalog, read=read, resolve_target=resolve_transition_target,
                validate_scalar=_require_object_property_value, validate_reference=_require_reference_target_allowed)
            if transition_proof["mode"] == "append-rules":
                trusted["object"] = transition_proof["old_tree"]["row"]["id"]
                trusted["children"] = native_transitions["children"]
            else:
                trusted["@TransitionRoot"] = native_transitions
                trusted["listMode"] = "replaceAll"
            # Matching SDK rename semantics guarantee new children on name
            # collisions; never merge an additive rule into an existing GUID.
            trusted["onNameConflict"] = "rename"
            music_transitions.append(transition_proof)
        if "music_playlist" in item:
            from .music_playlist import prepare as prepare_music_playlist
            def resolve_playlist_segment(identity, role):
                resolved = _resolve_identity(identity, role=role, read=read, identity_cache=identity_cache)
                roles[role] = resolved
                return resolved
            native_playlist, playlist_proof = prepare_music_playlist(item["music_playlist"], version=request.version,
                owner=target, catalog=type_catalog, read=read, resolve_segment=resolve_playlist_segment,
                validate_scalar=_require_object_property_value)
            trusted["@PlaylistRoot"] = native_playlist
            trusted["listMode"] = "replaceAll"
            music_playlists.append(playlist_proof)
        if "platform" in item:
            trusted["platform"] = platform
        if "on_name_conflict" in item:
            trusted["onNameConflict"] = row_conflict
        if "list_mode" in item:
            trusted["listMode"] = row_list_mode
        property_info_by_name: dict[str, PropertyInfoMetadataRecord] = {}
        derived_target_properties: dict[str, Any] = {}
        if "notes" in item:
            notes = item.get("notes")
            if not isinstance(notes, str):
                raise OperationContractError("INVALID_ARGUMENT", f"object.set objects[{index}].notes must be a string.")
            trusted["notes"] = notes
        if "name" in item:
            _reject_non_intrinsic_object_name_operation(
                target,
                operation="object.set objects[].name",
                version=request.version,
            )
            requested_name = item.get("name")
            if not isinstance(requested_name, str) or not requested_name.strip():
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    f"object.set objects[{index}].name must be a non-empty string.",
                )
            if requested_name == target.row.get("name"):
                raise OperationContractError(
                    "NO_OP",
                    f"object.set objects[{index}].name already matches the live target.",
                )
            trusted["name"] = requested_name
        for descriptor in properties:
            info = _read_property_info_cached(
                read,
                cache=property_info_cache,
                object_id=target.object,
                name=descriptor.name,
            )
            _require_object_property_value(info, descriptor.value)
            if platform is not None:
                _require_platform_field_enabled(
                    read,
                    object_id=target.object,
                    field_name=descriptor.name,
                    platform=platform,
                )
            property_info_by_name[descriptor.name.casefold()] = info
            trusted[f"@{descriptor.name}"] = descriptor.value
            target_spec["properties"].append(
                {"name": descriptor.name, "value": descriptor.value, "metadata_type": info.type}
            )
        reference_targets = []
        for descriptor in references:
            documented = [binding for binding in documented_bindings
                if binding.get("scope", {}).get("scope_kind") == "object"
                and binding["scope"]["scope_value"] == target.object
                and binding.get("declaration", {}).get("name") == descriptor.name
                and "reference_targets" in binding]
            if documented:
                if (len(documented) != 1 or request.version not in OBJECT_SET_REFERENCE_ARRAY_VERSIONS
                        or not isinstance(descriptor.target, tuple)):
                    raise OperationContractError("INVALID_DOCUMENTED_LIST_ARRAY", "This exact List declaration requires its supported bounded reference-array shape")
                identities = []
                for offset, target_descriptor in enumerate(descriptor.targets):
                    role = f"{descriptor.request_path}[{offset}]"
                    resolved = _resolve_identity(target_descriptor.as_dict(), role=role, read=read, identity_cache=identity_cache)
                    roles[role] = resolved
                    identities.append(resolved.object)
                if identities != documented[0]["reference_targets"]:
                    raise OperationContractError("INVALID_DOCUMENTED_LIST_ARRAY", "The List proof does not match the exact requested ordered target identities")
                trusted[f"@{descriptor.name}"] = identities
                target_spec["references"].append({"name": descriptor.name, "target_id": identities,
                    "metadata_evidence": "documented-list"})
                continue
            info = _read_property_info_cached(
                read,
                cache=property_info_cache,
                object_id=target.object,
                name=descriptor.name,
            )
            _require_object_reference_metadata(info, allow_hierarchy=True)
            property_info_by_name[descriptor.name.casefold()] = info
            if isinstance(descriptor.target, OwnedControlInputDescriptor):
                if (target_class != 1441808 or target.row.get("type") != "RTPC" or descriptor.name != "ControlInput"
                        or row_conflict != "fail" or row_list_mode != "append"):
                    raise OperationContractError("OWNED_CONTROL_INPUT_REPLACEMENT_UNPROVEN", "Only an exact existing RTPC ControlInput replacement with fail/append is admitted; other variants remain under issue #180.", details={"tracking_issue": 180})
                _require_owned_control_input_reference(info, descriptor.target.type)
                proof, owned_spec, snapshots = _prepare_owned_control_replacement(target, descriptor,
                    target_spec=target_spec, version=request.version, read=read)
                if result_context is None or owned_spec["request_path"] not in result_context["facts"]:
                    raise OperationContractError("PLANNED_REFERENCE_BINDING_INVALID", "Replacement requires its exact nonshareable owned outcome binding.")
                owned_spec["result_handle"] = result_context["facts"][owned_spec["request_path"]]["result_handle"]
                trusted["@ControlInput"] = proof["native"]
                target_spec["owned_control_input_replacement"] = proof
                target_spec["references"].append({"name": "ControlInput", "target_request_path": owned_spec["request_path"],
                    "target_result_handle": owned_spec["result_handle"]})
                node_specs.append(owned_spec)
                field_snapshots.extend(snapshots)
                condition_metadata_guards.append({"object_id": target.object, "platform": platform, "fields": [info.as_dict()]})
                continue
            from .reference_applicability import needs_structural_proof
            if platform is not None and not needs_structural_proof(info):
                _require_platform_field_enabled(
                    read,
                    object_id=target.object,
                    field_name=descriptor.name,
                    platform=platform,
                )
            if (result_context and getattr(descriptor.target, "kind", None) == "id"
                    and descriptor.target.value in result_context["handles"]):
                from .planned_references import PlannedReferenceTarget
                target_path = result_context["handles"][descriptor.target.value]
                fact = result_context["facts"][target_path]
                _require_reference_target_allowed(info, PlannedReferenceTarget(fact))
                trusted[f"@{descriptor.name}"] = fact["path"]
                target_spec["references"].append({"name": descriptor.name, "target_request_path": target_path,
                    "target_result_handle": fact["result_handle"], "planned_native_path": fact["path"]})
                result_context["metadata"].append({"object_id": target.object, "name": descriptor.name, "metadata": info.as_dict()})
                continue
            if isinstance(descriptor.target, ObjectCurveDescriptor):
                try:
                    value, proof = prepare_inline_curve(descriptor.target, token=descriptor.name, metadata=info,
                                                        scope={"object": target.object}, types=type_catalog)
                except (InlineCurveError, MetadataRestrictionError) as exc:
                    raise OperationContractError(exc.error_code, str(exc)) from exc
                trusted[f"@{descriptor.name}"] = value
                target_spec["references"].append({"name": descriptor.name, "curve": value, "curve_proof": proof})
                continue
            identities = []
            for offset, target_descriptor in enumerate(descriptor.targets):
                role = descriptor.request_path + (f"[{offset}]" if isinstance(descriptor.target, tuple) else "")
                resolved = _resolve_identity(target_descriptor.as_dict(), role=role, read=read, identity_cache=identity_cache)
                reference_targets.append((info, resolved))
                roles[role] = resolved
                identities.append(resolved.object)
            value = None if descriptor.target is None else identities if isinstance(descriptor.target, tuple) else identities[0]
            trusted[f"@{descriptor.name}"] = value
            target_spec["references"].append({"name": descriptor.name, "target_id": value})
        desired_references = {row["name"].casefold(): row.get("planned_native_path", row.get("target_id", row.get("curve"))) for row in target_spec["references"]}
        for info, resolved in reference_targets:
            _require_reference_target_allowed(info, resolved, source_id=target.object, read=read,
                platform=platform, desired_references=desired_references,
                conditions=reference_target_conditions, property_info_cache=property_info_cache,
                wwise_version=request.version)
        reference_requirements: dict[str, Any] = {}
        override_applicability = {}
        structural_applicability = {}
        for descriptor in (*properties, *references):
            if descriptor.name.casefold() not in property_info_by_name:
                continue  # Exact documented-list evidence is re-read independently; no property-info receipt is invented.
            activation_properties = _apply_reference_activation_dependencies(
                property_info_by_name[descriptor.name.casefold()],
                read=read, object_id=target.object,
                property_specs=target_spec["properties"],
                property_info_by_name=property_info_by_name,
                derived_properties=derived_target_properties,
                request_path=descriptor.request_path,
                property_info_cache=property_info_cache,
                wwise_version=request.version, override_applicability=override_applicability,
                structural_applicability=structural_applicability,
                _condition_sources=tuple(property_info_by_name.values()),
                reference_requirements=reference_requirements,
                desired_references=desired_references,
                related_conditions=related_conditions,
                platform=platform,
            )
            if activation_properties:
                for row in target_spec["references"]:
                    if row["name"] == descriptor.name:
                        row["activation_properties"] = list(activation_properties)
        for name, identity in reference_requirements.items():
            if name.casefold() not in desired_references:
                target_spec["references"].append({"name": name, "target_id": identity, "condition_guard": True})
        if property_info_by_name:
            condition_metadata_guards.append({
                "object_id": target.object,
                "platform": platform,
                "fields": [info.as_dict() for info in property_info_by_name.values()],
                "override_applicability": [proof for proof in override_applicability.values() if proof is not None],
                "structural_applicability": list(structural_applicability.values()),
            })
        for property_name, value in derived_target_properties.items():
            trusted[f"@{property_name}"] = value

        canonical_types: dict[str, str] = {}
        resolved_references: dict[str, Any] = {}
        derived_child_properties: dict[str, dict[str, Any]] = {}
        child_specs = _prepare_object_node_specs(
            children.nodes,
            root_parent=target,
            version=request.version,
            type_catalog=type_catalog,
            read=read,
            roles=roles,
            canonical_types=canonical_types,
            resolved_references=resolved_references,
            derived_properties=derived_child_properties,
            identity_cache=identity_cache,
            property_info_cache=property_info_cache,
            list_bindings=planned_bindings,
            result_context=result_context,
            merge_existing=row_conflict == "merge",
            allow_list_merge=row_list_mode == "append",
            rtpc_replace_all=row_list_mode == "replaceAll",
            rtpc_snapshots=rtpc_snapshots,
            merge_guards=early_merge_guards,
            platform=platform,
            live_source_parent=live_source_parent,
            playlist_mode=row_list_mode,
        )
        child_spec_by_path = {
            str(spec["request_path"]): spec for spec in child_specs
        }
        for node in children.nodes:
            if node.language is not None and node.import_arg is not None:
                requested_languages.add(node.language)
            if node.import_arg is not None:
                trusted_import, import_spec = _prepare_object_set_import(
                    node.import_arg,
                    version=request.version,
                    canonical_type=canonical_types[node.request_path],
                    type_catalog=type_catalog,
                    file_proofs=object_set_file_proofs,
                    default_auto_add_to_source_control=auto_add_to_source_control,
                )
                materialized_imports[node.request_path] = trusted_import
                child_spec_by_path[node.request_path]["import"] = import_spec
        for child_spec in child_specs:
            child_spec.setdefault("platform", platform)
            child_spec.setdefault("collection", "children")
            child_spec["on_name_conflict"] = row_conflict
        if children.roots:
            trusted["children"] = [
                operation_graph_nodes._materialize_canonical_object_node(
                    root,
                    canonical_types=canonical_types,
                    resolved_references=resolved_references,
                    derived_properties=derived_child_properties,
                    native_nodes=render_native_nodes,
                    materialized_imports=materialized_imports,
                    constructor_names={spec["request_path"]: spec["saved_constructor"]["native_name"] for spec in child_specs
                        if spec.get("saved_constructor", {}).get("object_type") == "SearchCriteria"},
                    prepared_names=result_context["prepared_names"] if result_context else None,
                    rtpc_updates={spec["request_path"]: spec for spec in child_specs if spec.get("rtpc_update")},
                    plugin_materializations={spec["request_path"]: spec["graph_plugin_native"] for spec in child_specs if "graph_plugin_native" in spec},
                    rtpc_update_rows=dispatch_objects,
                )
                for root in children.roots
            ]
        if (request.version == "2025.1" and target_class == 5373968
                and target.row.get("type") == "Marker" and target.row.get("name") == ""
                and target.row.get("path") == "[Marker]" and "name" not in item
                and not children.nodes and not lists and "import" not in item):
            from .documented_list_fields import capture_owned_empty_identity
            from .business_declarations import normalize_live_object_identity
            try:
                owned = capture_owned_empty_identity(request.version, class_rows[0], read=read)
                target_path = normalize_live_object_identity(class_rows[0], owned_identity=owned).path
            except (ValueError, KeyError, TypeError) as exc:
                raise OperationContractError("INVALID_READBACK", "A relative Marker display requires its exact owned identity proof.") from exc
            target_spec["owned_identity"] = owned
            target_spec["expected_path"] = target_path
        else:
            target_path = _absolute_live_object_path(
                target.row.get("path"),
                field=f"objects[{index}].path",
            )
        target_spec["old_path"] = target_path
        future_target_path = target_path
        if "name" in item:
            parent_path = target_path.rsplit("\\", 1)[0]
            future_target_path = _child_path(
                parent_path,
                trusted.get("name", item.get("name")),
                field=f"objects[{index}].parent_path",
            )
            rename_rows = _read_object_path_rows(
                future_target_path,
                fields=IDENTITY_RETURN_FIELDS,
                read=read,
            )
            rename_rows = [
                row
                for row in rename_rows
                if not _same_identity(row.get("id"), target.object)
            ]
            if len(rename_rows) > 1:
                raise OperationContractError(
                    "AMBIGUOUS_IDENTITY",
                    "object.set rename collision path resolved more than once.",
                    details={"path": future_target_path, "rows": rename_rows},
                )
            if rename_rows:
                raise OperationContractError(
                    "TARGET_EXISTS",
                    "Existing-object rename requires the exact requested name; child creation policy cannot resolve its collision.",
                    details={"path": future_target_path, "rows": rename_rows,
                        "name_conflict_scope": "new_children_and_list_members"},
                )
            path_snapshots.append(
                {
                    "path": future_target_path,
                    "fields": list(IDENTITY_RETURN_FIELDS),
                    "rows": rename_rows,
                }
            )
            target_spec["rename_collision_rows"] = rename_rows
            target_spec["expected_path"] = future_target_path
        for child_spec in child_specs:
            child_spec["target_index"] = index
            child_spec["parent_request_path"] = (
                target_spec["request_path"]
                if child_spec["parent_request_path"] is None
                else child_spec["parent_request_path"]
            )
            if child_spec.get('action_constructor'):
                _prepare_action_collision(child_spec, row_conflict, read=read, replacement_snapshots=replace_subtree_snapshots, specs=child_specs)
                continue
            if child_spec.get("collection") != "children":
                continue
            parent_spec = child_spec_by_path.get(str(child_spec.get("parent_request_path")))
            list_ancestor = False
            while parent_spec is not None:
                if parent_spec.get("collection") != "children":
                    list_ancestor = True
                    break
                parent_spec = child_spec_by_path.get(str(parent_spec.get("parent_request_path")))
            if list_ancestor:
                continue
            expected_path = (
                _request_node_expected_path(
                    future_target_path,
                    child_spec,
                    child_specs,
                    root_request_path=target_spec["request_path"],
                )
                if row_conflict in {"fail", "merge", "replace"}
                else None
            )
            if row_conflict == "merge":
                assert isinstance(expected_path, str)
                fields = _object_spec_return_fields(child_spec)
                snapshot_platform = child_spec.get("platform")
                snapshot_language = (None if "construction_language" in child_spec else
                    _localized_import_read_language(child_spec.get("requested_language")))
                rows = _read_object_path_rows(
                    expected_path,
                    fields=fields,
                    read=read,
                    platform=snapshot_platform,
                    language=snapshot_language,
                )
                if len(rows) > 1:
                    raise OperationContractError(
                        "AMBIGUOUS_IDENTITY",
                        "object.set merge path must resolve to at most one object.",
                        details={"path": expected_path, "rows": rows},
                    )
                if rows and not _object_type_matches(rows[0].get("type"), child_spec, actual_class_id=rows[0].get("classId")):
                    raise OperationContractError(
                        "INVALID_TARGET_TYPE",
                        "object.set merge collision has a different live object type.",
                        details={"path": expected_path, "expected": child_spec["canonical_type"], "actual": rows[0].get("type")},
                    )
                path_snapshots.append(
                    {
                        "path": expected_path,
                        "fields": fields,
                        "platform": snapshot_platform,
                        "language": snapshot_language,
                        "rows": rows,
                    }
                )
                child_spec["expected_path"] = expected_path
                if rows:
                    child_spec["preexisting_id"] = rows[0].get("id")
                    child_spec["existing_path"] = rows[0].get("path")
                    child_spec["pre_state"] = rows[0]
                    preexisting_children = _read_direct_children(
                        rows[0].get("id"),
                        fields=IDENTITY_RETURN_FIELDS,
                        read=read,
                    )
                    child_spec["preexisting_children"] = preexisting_children
                    merge_child_snapshots.append(
                        {
                            "object_id": rows[0].get("id"),
                            "fields": list(IDENTITY_RETURN_FIELDS),
                            "rows": preexisting_children,
                        }
                    )
            elif (
                row_conflict in {"fail", "replace"}
                and child_spec["parent_request_path"] == target_spec["request_path"]
            ):
                assert isinstance(expected_path, str)
                fields = _object_spec_return_fields(child_spec)
                snapshot_platform = child_spec.get("platform")
                snapshot_language = (None if "construction_language" in child_spec else
                    _localized_import_read_language(child_spec.get("requested_language")))
                collision_path = (
                    _request_node_expected_path(target_path, child_spec, child_specs,
                                                root_request_path=target_spec["request_path"])
                    if row_conflict == "replace" else expected_path
                )
                rows = _read_object_path_rows(
                    collision_path,
                    fields=fields,
                    read=read,
                    platform=snapshot_platform,
                    language=snapshot_language,
                )
                if rows and row_conflict == "fail":
                    raise OperationContractError(
                        "TARGET_EXISTS",
                        "object.set append-only child creation with fail requires each root child path to be absent.",
                        details={"path": expected_path, "rows": rows},
                    )
                path_snapshots.append(
                    {
                        "path": collision_path,
                        "fields": fields,
                        "platform": snapshot_platform,
                        "language": snapshot_language,
                        "rows": rows,
                    }
                )
                if len(rows) > 1:
                    raise OperationContractError("AMBIGUOUS_IDENTITY", "A replace child collision must resolve at most once.")
                if rows and row_conflict == "replace":
                    if child_spec.get('source_plugin'):
                        child_spec['source_collision_id'] = rows[0]['id']
                    seal_replace_collision(rows[0])
                child_spec["expected_path"] = expected_path
            elif row_conflict == "replace":
                child_spec["expected_path"] = expected_path

        list_specs: list[dict[str, Any]] = []
        target_list_snapshots: list[dict[str, Any]] = []
        for list_index, descriptor in enumerate(lists):
            from .documented_list_fields import resolve_live_list_evidence
            proof = result_list_proofs.get((target.object, descriptor.name))
            if proof is None:
                proof = resolve_live_list_evidence(request.version, target.object, descriptor.name, read=read)
            selected = [binding for binding in documented_bindings
                if binding.get("scope", {}).get("scope_value") == target.object
                and binding.get("declaration", {}).get("name") == descriptor.name]
            if selected and selected != [proof]:
                raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", "Selected List proof differs from its exact owner/class/source")
            if not selected:
                documented_bindings.append(proof)
            before_rows = _normalize_object_list_snapshot(
                _read_object_list(
                    target.object,
                    descriptor.name,
                    fields=OBJECT_LIST_SNAPSHOT_FIELDS,
                    read=read,
                    platform=platform,
                    version=request.version,
                ),
                owner_id=target.object,
                list_name=descriptor.name,
            )
            if (any(member.anonymous for member in descriptor.objects)
                    and len(descriptor.objects) + (len(before_rows) if row_list_mode == "append" else 0) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES):
                raise OperationContractError("LIST_SNAPSHOT_LIMIT_EXCEEDED", "Anonymous construction exceeds the Gateway complete ordered membership bound before dispatch")
            list_snapshot = {
                "object_id": target.object,
                "list": descriptor.name,
                "fields": list(OBJECT_LIST_SNAPSHOT_FIELDS),
                "platform": platform,
                "rows": before_rows,
            }
            list_snapshots.append(list_snapshot)
            target_list_snapshots.append(list_snapshot)
            if any(member.anonymous for member in descriptor.objects):
                field_snapshots.extend(_capture_anonymous_member_state(before_rows, read=read, platform=platform,
                    preserve=row_list_mode == "append"))
            if row_list_mode == "replaceAll":
                replacement_subtrees = _capture_object_list_replace_subtrees(
                    before_rows,
                    read=read,
                )
                for subtree in replacement_subtrees:
                    subtree["object_id"] = target.object
                    subtree["list"] = descriptor.name
                list_subtree_snapshots.extend(replacement_subtrees)

            prepared_specs = _prepare_object_node_specs(
                descriptor.nodes,
                root_parent=target,
                version=request.version,
                type_catalog=type_catalog,
                read=read,
                roles=roles,
                canonical_types=canonical_types,
                resolved_references=resolved_references,
                derived_properties=derived_child_properties,
                identity_cache=identity_cache,
                property_info_cache=property_info_cache,
                list_bindings=planned_bindings,
                result_context=result_context,
                root_collection=descriptor.name,
                root_list_binding=proof,
                playlist_owner=target if descriptor.name == "Playlist" else None,
                playlist_mode=row_list_mode,
                rtpc_replace_all=row_list_mode == "replaceAll",
                rtpc_snapshots=rtpc_snapshots,
                merge_existing=row_conflict == "merge" and row_list_mode == "append",
                merge_guards=early_merge_guards,
                platform=platform,
            )
            prepared_spec_by_path = {
                str(spec["request_path"]): spec for spec in prepared_specs
            }
            for node in descriptor.nodes:
                if node.language is not None and node.import_arg is not None:
                    requested_languages.add(node.language)
                if node.import_arg is not None:
                    trusted_import, import_spec = _prepare_object_set_import(
                        node.import_arg,
                        version=request.version,
                        canonical_type=canonical_types[node.request_path],
                        type_catalog=type_catalog,
                        file_proofs=object_set_file_proofs,
                        default_auto_add_to_source_control=auto_add_to_source_control,
                    )
                    materialized_imports[node.request_path] = trusted_import
                    prepared_spec_by_path[node.request_path]["import"] = (
                        import_spec
                    )
            root_paths = {root.request_path for root in descriptor.objects}
            root_specs = [
                spec
                for spec in prepared_specs
                if spec.get("request_path") in root_paths
            ]
            allowed_classes = {element["class_id"] for element in proof["declaration"]["element_classes"]}
            if proof["declaration"]["unresolved_element_types"] or any(
                    spec["class_id"] not in allowed_classes for spec in root_specs):
                raise OperationContractError("DOCUMENTED_LIST_ELEMENT_CLASS_INVALID",
                    "Every requested List root class must be proved by this exact versioned owner declaration.",
                    details={"list": descriptor.name, "allowed_element_classes": proof["declaration"]["element_classes"]})
            if len(root_specs) != len(descriptor.objects):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Closed object-list roots could not be bound to their normalized descriptors.",
                )
            for list_spec in prepared_specs:
                is_root = list_spec.get("request_path") in root_paths
                if is_root:
                    from .documented_list_fields import certify_anonymous_marker
                    certify_anonymous_marker(list_spec, proof)
                    from .media_pool_database import certify as certify_directory
                    certify_directory(list_spec, proof)
                    list_spec["documented_list_element_class"] = list_spec["class_id"]
                list_spec["target_index"] = index
                list_spec.setdefault("platform", platform)
                list_spec["collection"] = descriptor.name if is_root else list_spec.get("collection", "children")
                list_spec["list_owner_id"] = target.object
                list_spec["list_name"] = descriptor.name
                list_spec["list_mode"] = row_list_mode
                list_spec["on_name_conflict"] = row_conflict
                if is_root:
                    list_spec["parent_request_path"] = target_spec["request_path"]
            rtpc_pairs = [_rtpc_pair_key(spec) for spec in root_specs if spec.get("rtpc_binding")]
            if len(rtpc_pairs) != len(set(rtpc_pairs)):
                raise OperationContractError("DUPLICATE_RTPC_PAIR", "An owner may request each exact RTPC pair once.")
            collisions_by_name: dict[str, list[dict[str, Any]]] = {}
            for root_spec in root_specs:
                if root_spec.get("anonymous_list_member"):
                    from .anonymous_list_construction import certify
                    if row_conflict != "fail" and not certify(root_spec, collection=descriptor.name, list_mode=row_list_mode, version=request.version):
                        raise OperationContractError("ANONYMOUS_LIST_CONFLICT_UNRESOLVED", "Anonymous nondefault name conflict semantics remain pending exact source/native proof")
                    continue
                if root_spec.get("rtpc_binding"):
                    continue
                requested_name = root_spec.get("requested_name")
                collisions = [
                    row
                    for row in before_rows
                    if isinstance(row.get("name"), str)
                    and isinstance(requested_name, str)
                    and row["name"].casefold() == requested_name.casefold()
                ]
                collisions_by_name[str(requested_name)] = collisions
                if len(collisions) > 1:
                    raise OperationContractError(
                        "AMBIGUOUS_IDENTITY",
                        "A requested object-list member name resolves more than once.",
                        details={
                            "list": descriptor.name,
                            "name": requested_name,
                            "rows": collisions,
                        },
                    )
                if row_list_mode == "append" and row_conflict == "fail" and collisions:
                    raise OperationContractError(
                        "TARGET_EXISTS",
                        "Appending an object-list member with fail requires its name to be absent.",
                        details={
                            "list": descriptor.name,
                            "name": requested_name,
                            "rows": collisions,
                        },
                    )
                if row_list_mode == "append" and row_conflict == "replace" and collisions:
                    replacement_subtrees = _capture_object_list_replace_subtrees(collisions, read=read)
                    for subtree in replacement_subtrees:
                        subtree.update({"object_id": target.object, "list": descriptor.name})
                    list_subtree_snapshots.extend(replacement_subtrees)
                if row_list_mode == "append" and row_conflict == "merge" and collisions:
                    # The ordinary List snapshot does not request classId. Never
                    # accept an incidental extra field as semantic class proof.
                    class_rows = _read_object_id_rows(collisions[0]["id"], fields=("id", "classId"), read=read)
                    if (len(class_rows) != 1 or not _same_identity(class_rows[0].get("id"), collisions[0]["id"])
                            or not _object_type_matches(collisions[0].get("type"), root_spec,
                                actual_class_id=class_rows[0].get("classId"))):
                        raise OperationContractError(
                            "INVALID_TARGET_TYPE",
                            "An object-list merge collision has a different live type.",
                            details={
                                "list": descriptor.name,
                                "name": requested_name,
                                "expected": root_spec.get("canonical_type"),
                                "actual": collisions[0].get("type"),
                            },
                        )
                    root_spec["preexisting_id"] = collisions[0].get("id")
                    root_spec["existing_path"] = collisions[0].get("path")
                    root_spec["preexisting_children"] = _read_direct_children(collisions[0]["id"], fields=IDENTITY_RETURN_FIELDS, read=read)
                    children_snapshots.append({"object_id": collisions[0]["id"], "fields": list(IDENTITY_RETURN_FIELDS), "rows": root_spec["preexisting_children"]})
                    existing_fields = _object_spec_return_fields(root_spec)
                    snapshot_platform = root_spec.get("platform")
                    snapshot_language = _localized_import_read_language(
                        root_spec.get("requested_language")
                    )
                    existing_options: dict[str, Any] = {
                        "return": existing_fields,
                    }
                    if snapshot_platform is not None:
                        existing_options["platform"] = snapshot_platform
                    if snapshot_language is not None:
                        existing_options["language"] = snapshot_language
                    existing_rows = _rows(
                        read(
                            OBJECT_GET_URI,
                            {"from": {"id": [collisions[0].get("id")]}},
                            existing_options,
                        )
                    )
                    if len(existing_rows) != 1 or not _object_spec_row_matches(existing_rows[0], root_spec, collisions[0]["id"]):
                        raise OperationContractError(
                            "INVALID_READBACK",
                            "A merged object-list member must resolve exactly once.",
                        )
                    field_snapshots.append(
                        {
                            "object_id": collisions[0].get("id"),
                            "fields": existing_fields,
                            "platform": snapshot_platform,
                            "language": snapshot_language,
                            "rows": existing_rows,
                        }
                    )
                    root_spec["pre_state"] = existing_rows[0]
            trusted[f"@{descriptor.name}"] = [
                operation_graph_nodes._materialize_canonical_object_node(
                    root,
                    canonical_types=canonical_types,
                    resolved_references=resolved_references,
                    derived_properties=derived_child_properties,
                    native_nodes=render_native_nodes,
                    materialized_imports=materialized_imports,
                    prepared_names=result_context["prepared_names"] if result_context else None,
                    rtpc_updates={spec["request_path"]: spec for spec in prepared_specs if spec.get("rtpc_update")},
                    rtpc_update_rows=dispatch_objects,
                    plugin_materializations={spec["request_path"]: spec["graph_plugin_native"] for spec in prepared_specs if "graph_plugin_native" in spec},
                )
                for root in descriptor.objects
            ]
            if descriptor.name == "RTPC":
                trusted["@RTPC"] = [payload for spec, payload in zip(root_specs, trusted["@RTPC"])
                    if not spec.get("rtpc_update")]
                if not trusted["@RTPC"] and row_list_mode == "append":
                    del trusted["@RTPC"]
            list_specs.extend(prepared_specs)

        nested_nodes = [*children.nodes, *(node for descriptor in lists for node in descriptor.nodes)]
        nested_specs = {str(spec["request_path"]): spec for spec in [*child_specs, *list_specs]}
        for node in nested_nodes:
            owner_spec = nested_specs[node.request_path]
            parent_spec = nested_specs.get(str(owner_spec.get("parent_request_path")))
            if (node.collection == "children" and parent_spec is not None and not owner_spec.get('action_constructor')
                    and "expected_path" not in owner_spec and parent_spec.get("existing_path")
                    and row_conflict in {"fail", "merge"}):
                expected_path = _child_path(parent_spec["existing_path"], node.name, field="nested-parent.path")
                fields = _object_spec_return_fields(owner_spec)
                existing_rows = _read_object_path_rows(expected_path, fields=fields, read=read, platform=owner_spec.get("platform"))
                if len(existing_rows) > 1:
                    raise OperationContractError("AMBIGUOUS_IDENTITY", "A nested descendant resolves more than once.")
                if existing_rows and row_conflict == "fail":
                    raise OperationContractError("TARGET_EXISTS", "The requested nested descendant already exists.")
                path_snapshots.append({"path": expected_path, "fields": fields, "platform": owner_spec.get("platform"), "rows": existing_rows})
                owner_spec["expected_path"] = expected_path
                if existing_rows:
                    if not _object_type_matches(existing_rows[0].get("type"), owner_spec, actual_class_id=existing_rows[0].get("classId")):
                        raise OperationContractError("INVALID_TARGET_TYPE", "The merged nested descendant has another type.")
                    owner_spec["preexisting_id"] = existing_rows[0]["id"]
                    owner_spec["existing_path"] = existing_rows[0]["path"]
                    owner_spec["pre_state"] = existing_rows[0]
                    owner_spec["preexisting_children"] = _read_direct_children(existing_rows[0]["id"], fields=IDENTITY_RETURN_FIELDS, read=read)
                    children_snapshots.append({"object_id": existing_rows[0]["id"], "fields": list(IDENTITY_RETURN_FIELDS), "rows": owner_spec["preexisting_children"]})
            for descriptor in node.lists:
                from .documented_list_fields import validate_planned_list_source, observe_planned_list
                matches = [binding for binding in planned_bindings
                    if binding.get("planned_owner", {}).get("request_path") == node.request_path
                    and binding.get("declaration", {}).get("name") == descriptor.name]
                if len(matches) != 1:
                    raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", "Every planned List must bind one exact declaration result and source")
                binding = matches[0]
                if (binding.get("version") != request.version or binding["scope"].get("class_id") != owner_spec["class_id"]
                        or not isinstance(binding["planned_owner"].get("result_handle"), str)):
                    raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", "Planned owner occurrence/class/version differs from its List proof")
                validate_planned_list_source(binding, read=read)
                allowed_classes = {element["class_id"] for element in binding["declaration"]["element_classes"]}
                if binding["declaration"]["unresolved_element_types"] or any(
                        nested_specs[member.request_path]["class_id"] not in allowed_classes for member in descriptor.objects):
                    raise OperationContractError("DOCUMENTED_LIST_ELEMENT_CLASS_INVALID", "Requested nested List member class is not proved by its owner declaration")
                for member in descriptor.objects:
                    from .documented_list_fields import certify_anonymous_marker
                    certify_anonymous_marker(nested_specs[member.request_path], binding)
                    from .media_pool_database import certify as certify_directory
                    certify_directory(nested_specs[member.request_path], binding)
                    nested_specs[member.request_path]["documented_list_element_class"] = nested_specs[member.request_path]["class_id"]
                before_proof = observe_planned_list(binding, owner_spec["preexisting_id"], read=read) if owner_spec.get("preexisting_id") else None
                planned_guards.append({"binding": binding, "before": before_proof})
                if not descriptor.objects and row_list_mode != "replaceAll":
                    raise OperationContractError("NO_OP", "An empty nested object list requires replace-all.")
                before_rows: list[dict[str, Any]] = []
                owner_id = owner_spec.get("preexisting_id")
                if owner_id is not None:
                    before_rows = _normalize_object_list_snapshot(
                        _read_object_list(owner_id, descriptor.name, fields=OBJECT_LIST_SNAPSHOT_FIELDS, read=read,
                                          platform=owner_spec.get("platform"), version=request.version), owner_id=owner_id, list_name=descriptor.name,
                    )
                if (any(member.anonymous for member in descriptor.objects)
                        and len(descriptor.objects) + (len(before_rows) if row_list_mode == "append" else 0) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES):
                    raise OperationContractError("LIST_SNAPSHOT_LIMIT_EXCEEDED", "Anonymous construction exceeds the Gateway complete ordered membership bound before dispatch")
                snapshot = {"object_id": owner_id, "list": descriptor.name, "fields": list(OBJECT_LIST_SNAPSHOT_FIELDS),
                            "platform": owner_spec.get("platform"), "rows": before_rows}
                owner_spec.setdefault("list_snapshots", []).append(snapshot)
                owner_spec["list_mode"] = row_list_mode
                if owner_id is not None:
                    list_snapshots.append(snapshot)
                    if any(member.anonymous for member in descriptor.objects):
                        field_snapshots.extend(_capture_anonymous_member_state(before_rows, read=read,
                            platform=owner_spec.get("platform"), preserve=row_list_mode == "append"))
                    if row_list_mode == "replaceAll":
                        removed = _capture_object_list_replace_subtrees(before_rows, read=read)
                        for subtree in removed:
                            subtree.update({"object_id": owner_id, "list": descriptor.name})
                        list_subtree_snapshots.extend(removed)
                for member in descriptor.objects:
                    spec = nested_specs[member.request_path]
                    spec.update({"collection": descriptor.name, "list_name": descriptor.name,
                                 "list_mode": row_list_mode, "on_name_conflict": row_conflict})
                    if spec.get("rtpc_binding"):
                        # Unnamed RTPCs are selected by their property/input
                        # pair, never by their shared empty display name. The
                        # RTPC preparation already bound or admitted this row.
                        continue
                    if member.anonymous:
                        from .anonymous_list_construction import certify
                        if row_conflict != "fail" and not certify(spec, collection=descriptor.name, list_mode=row_list_mode, version=request.version):
                            raise OperationContractError("ANONYMOUS_LIST_CONFLICT_UNRESOLVED", "Anonymous nondefault name conflict semantics remain pending exact source/native proof")
                        continue
                    collisions = [row for row in before_rows if str(row.get("name", "")).casefold() == member.name.casefold()]
                    if len(collisions) > 1:
                        raise OperationContractError("AMBIGUOUS_IDENTITY", "A nested list member name resolves more than once.")
                    if collisions and row_list_mode == "append":
                        if row_conflict == "fail":
                            raise OperationContractError("TARGET_EXISTS", "The nested list member already exists.")
                        if row_conflict == "replace":
                            replacement_subtrees = _capture_object_list_replace_subtrees(collisions, read=read)
                            for subtree in replacement_subtrees:
                                subtree.update({"object_id": owner_id, "list": descriptor.name})
                            list_subtree_snapshots.extend(replacement_subtrees)
                        if row_conflict == "merge":
                            class_rows = _rows(read(OBJECT_GET_URI, {"from": {"id": [collisions[0]["id"]]}}, {"return": ["id", "classId"]}))
                            if (len(class_rows) != 1 or not _same_identity(class_rows[0].get("id"), collisions[0]["id"])
                                    or not _object_type_matches(collisions[0].get("type"), spec, actual_class_id=class_rows[0].get("classId"))):
                                raise OperationContractError("INVALID_TARGET_TYPE", "The merged nested list member has another type/class.")
                            spec["preexisting_id"] = collisions[0]["id"]
                            spec["existing_path"] = collisions[0].get("path")
                            fields = _object_spec_return_fields(spec)
                            options = {"return": fields, **({"platform": spec["platform"]} if spec.get("platform") else {})}
                            observed = _rows(read(OBJECT_GET_URI, {"from": {"id": [collisions[0]["id"]]}}, options))
                            if len(observed) != 1 or not _object_spec_row_matches(observed[0], spec, collisions[0]["id"]):
                                raise OperationContractError("INVALID_READBACK", "Merged nested member lost its exact identity.")
                            field_snapshots.append({"object_id": collisions[0]["id"], "fields": fields, "platform": spec.get("platform"), "rows": observed})
                            spec["pre_state"] = observed[0]
                            spec["preexisting_children"] = _read_direct_children(collisions[0]["id"], fields=IDENTITY_RETURN_FIELDS, read=read)
                            children_snapshots.append({"object_id": collisions[0]["id"], "fields": list(IDENTITY_RETURN_FIELDS), "rows": spec["preexisting_children"]})

        existing_field_history.append(capture_before(target_spec, property_info_by_name,
            version=request.version, catalog=type_catalog, read=existing_field_read))
        snapshot_fields = _dedupe_fields(
            [
                *IDENTITY_RETURN_FIELDS,
                "classId",
                *(["IsVoice"] if "source_owner" in target_spec else []),
                *(row["name"] for row in target_spec["properties"]),
                *(row["name"] for row in target_spec["references"]),
            ]
        )
        snapshot_args = {"from": {"id": [target.object]}}
        snapshot_options: dict[str, Any] = {"return": list(snapshot_fields)}
        if platform is not None:
            snapshot_options["platform"] = platform
        snapshot_result = read(OBJECT_GET_URI, snapshot_args, snapshot_options)
        snapshot_rows = _rows(snapshot_result)
        if len(snapshot_rows) != 1 or not _object_spec_row_matches(snapshot_rows[0], target_spec, target.object):
            raise OperationContractError("INVALID_READBACK", "object.set pre-state target must resolve once with its exact identity and class.")
        field_snapshots.append(
            {
                "object_id": target.object,
                "fields": snapshot_fields,
                "platform": platform,
                "rows": snapshot_rows,
            }
        )
        for property_spec in target_spec["properties"]:
            if not property_spec.get("derived"):
                continue
            current_value = _field_value(snapshot_rows[0], property_spec["name"])
            restriction = property_spec.get("condition_restriction")
            if isinstance(restriction, Mapping):
                from .metadata_restrictions import condition_matches
                satisfied = _has_field(snapshot_rows[0], property_spec["name"]) and condition_matches(restriction, current_value)
                if not satisfied and len(restriction.get("values", [])) != 1:
                    raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED", "The final Preview state requires an explicit satisfying prerequisite choice.", details={
                        "object_id": target.object, "property": property_spec["name"], "current_value": current_value,
                        "restriction": restriction, "mutation_dispatched": False,
                    })
            else:
                satisfied = _has_field(snapshot_rows[0], property_spec["name"]) and condition_values_equal(current_value, property_spec["value"])
            if satisfied:
                trusted.pop(f"@{property_spec['name']}", None)
                property_spec["value"] = current_value
                property_spec["already_satisfied"] = True
        target_spec["pre_state"] = snapshot_rows[0]
        target_spec["expected_parent_id"] = _parent_value(
            snapshot_rows[0].get("parent")
        )
        child_rows = _read_direct_children(target.object, fields=IDENTITY_RETURN_FIELDS, read=read)
        if live_source_parent:
            source_snapshots = _capture_retained_source_state(child_rows, owner=target, catalog=type_catalog, read=read, platform=platform, version=request.version)
            retired = {_identity_key(row['id']) for subtree in replace_subtree_snapshots for row in subtree['rows']}
            for snapshot in source_snapshots:
                if _identity_key(snapshot['object_id']) in retired:
                    # Keep the complete prewrite drift frame; replacement's
                    # existing exact subtree verifier owns postwrite absence.
                    snapshot['preserve_after_write'] = False
            field_snapshots.extend(source_snapshots)
        children_snapshots.append(
            {"object_id": target.object, "fields": list(IDENTITY_RETURN_FIELDS), "rows": child_rows}
        )
        children_snapshots.extend(merge_child_snapshots)
        target_spec["preexisting_children"] = child_rows
        target_spec["children_request_paths"] = [row["request_path"] for row in child_specs]
        target_spec["list_snapshots"] = target_list_snapshots
        target_spec["list_request_paths"] = [
            row["request_path"] for row in list_specs
        ]
        from .saved_object_construction import graph_boundary, SavedConstructorError
        try:
            saved_boundary = graph_boundary([target_spec, *child_specs], parent=target, version=request.version, conflict=row_conflict, read=read)
        except SavedConstructorError as exc:
            raise OperationContractError(exc.code, str(exc)) from exc
        if saved_boundary:
            saved_constructor_batches.append(saved_boundary)
        node_specs.append(target_spec)
        node_specs.extend(child_specs)
        node_specs.extend(list_specs)
        if len(node_specs) > DEFAULT_MAX_NODES:
            raise OperationContractError(
                "NODE_LIMIT_EXCEEDED",
                "object.set target and child nodes exceed the single bounded result budget.",
                details={"count": len(node_specs), "limit": DEFAULT_MAX_NODES},
            )
        if set(trusted) != {"object"}:
            dispatch_objects.append(trusted)

    unique_snapshots = []
    for snapshot in field_snapshots:
        if snapshot not in unique_snapshots:
            unique_snapshots.append(snapshot)
    field_snapshots = unique_snapshots
    for spec in node_specs:
        for snapshot in spec.pop("anonymous_target_snapshots", []):
            matching = [row for row in field_snapshots if row.get("object_id") == snapshot["object_id"] and row.get("fields") == snapshot["fields"]]
            if matching and matching != [snapshot]:
                raise OperationContractError("INVALID_READBACK", "One selected ShareSet requires one unchanged preparation snapshot")
            if not matching:
                field_snapshots.append(snapshot)
    from .effect_render_conditions import prepare_graph, EffectRenderConditionError
    try:
        effect_render_chains = prepare_graph(node_specs, render_native_nodes, version=request.version, read=read)
    except EffectRenderConditionError as exc:
        raise OperationContractError(exc.code, str(exc), details=exc.details) from exc
    _validate_graph_rtpc_capacity(node_specs, version=request.version)
    from .object_graph_paths import prepare_ancestor_path_guards, FIELDS as ANCESTOR_PATH_FIELDS
    try:
        added_ancestors = prepare_ancestor_path_guards(node_specs, read=read)
    except (ValueError, KeyError, TypeError) as exc:
        raise OperationContractError("ANCESTOR_RENAME_PATH_UNPROVED", str(exc)) from exc
    for row in added_ancestors:
        field_snapshots.append({"object_id": row["id"], "fields": list(ANCESTOR_PATH_FIELDS), "rows": [row], "platform": None})
    from .saved_object_construction import reject_batch_owner_renames, SavedConstructorError
    try:
        reject_batch_owner_renames(saved_constructor_batches, node_specs, read=read)
    except SavedConstructorError as exc:
        raise OperationContractError(exc.code, str(exc)) from exc

    replaced_ids = {
        _identity_key(row["id"])
        for snapshot in [*replace_subtree_snapshots, *list_subtree_snapshots]
        for row in snapshot["rows"]
    }
    if len(replaced_ids) > OBJECT_REPLACE_MAX_SUBTREE_NODES:
        raise OperationContractError(
            "REPLACE_SNAPSHOT_LIMIT_EXCEEDED",
            "The batch replacement exceeds the complete old-GUID snapshot budget.",
            details={"count": len(replaced_ids), "limit": OBJECT_REPLACE_MAX_SUBTREE_NODES},
        )
    for role, resolved in roles.items():
        if _identity_key(resolved.object) in replaced_ids:
            raise OperationContractError(
                "REPLACE_DEPENDENCY_CONFLICT",
                "A replacement would delete a target or reference required by this same Preview.",
                details={"role": role, "object_id": resolved.object},
            )

    has_imports = any(
        isinstance(spec.get("import"), Mapping) for spec in node_specs
    )
    for spec in node_specs:
        import_spec = spec.get("import")
        if not isinstance(import_spec, Mapping):
            continue
        for source in import_spec.get("sources", []):
            if not isinstance(source, Mapping):
                continue
            language = source.get("requested_language")
            if language_requires_live_project_validation(language):
                requested_languages.add(str(language))

    specs_by_path = {spec["request_path"]: spec for spec in node_specs}
    for spec in node_specs:
        if "source_plugin" not in spec:
            continue
        parent_spec = specs_by_path[spec["parent_request_path"]]
        if parent_spec.get("preexisting_id") is not None and "preexisting_children" not in parent_spec:
            rows = _read_direct_children(parent_spec["preexisting_id"], fields=IDENTITY_RETURN_FIELDS, read=read)
            parent_spec["preexisting_children"] = rows
            children_snapshots.append({"object_id": parent_spec["preexisting_id"], "fields": list(IDENTITY_RETURN_FIELDS), "rows": rows})
        ids = [row.get("id") for row in parent_spec.get("preexisting_children", [])]
        if any(not _valid_object_id(value) for value in ids) or len({_identity_key(value) for value in ids}) != len(ids):
            raise OperationContractError("INVALID_READBACK", "Source construction requires the complete unique pre-existing parent child GUID set.")
        collision_id = spec.get('source_collision_id', spec.get('preexisting_id'))
        if collision_id is not None:
            candidates = [row for row in parent_spec.get('preexisting_children', [])
                if str(row.get('name', '')).casefold() == spec['requested_name'].casefold()]
            if len(candidates) != 1 or not _same_identity(candidates[0]['id'], collision_id):
                raise OperationContractError('AMBIGUOUS_SOURCE_COLLISION',
                    'The complete Voice child roster must identify one same-name collision across languages. Configure an exact existing Source GUID, or use rename for fresh construction.')
        spec["source_plugin"]["preexisting_plugin_ids"] = ids
        owner_id = parent_spec.get('target_id', parent_spec.get('preexisting_id'))
        if owner_id is not None and not any(_same_identity(snapshot.get('source_owner_id'), owner_id) for snapshot in field_snapshots):
            owner = ResolvedObject(identity=ObjectIdentity(id=owner_id), object=owner_id,
                resolution='live-exact-Source-owner', row=parent_spec['pre_state'])
            snapshots = _capture_retained_source_state(parent_spec.get('preexisting_children', []), owner=owner,
                catalog=type_catalog, read=read, platform=parent_spec.get('platform'), version=request.version)
            retired = {_identity_key(row['id']) for subtree in replace_subtree_snapshots for row in subtree['rows']}
            for snapshot in snapshots:
                if _identity_key(snapshot['object_id']) in retired:
                    snapshot['preserve_after_write'] = False
            field_snapshots.extend(snapshots)
    language_contexts = [spec[key] for spec in node_specs for key in ("construction_language", "source_language") if key in spec]
    construction_inventory = (_read_import_language_inventory(request.version, read=import_context_read)
                              if language_contexts else None)
    for context in language_contexts:
        context["selected"] = _select_construction_language(construction_inventory, context["requested"])
        context["project"] = construction_inventory["project"]
    for spec in node_specs:
        source_collision = spec.get('source_collision_id', spec.get('preexisting_id'))
        if spec.get('source_plugin') and source_collision is not None and 'source_language' in spec:
            rows = _read_object_id_rows(source_collision, fields=['id', 'audioSource:language'], read=read)
            selected = spec['source_language']['selected']
            if len(rows) != 1 or not _same_identity(rows[0].get('id'), source_collision):
                raise OperationContractError('INVALID_READBACK', 'The sealed named Source collision must resolve exactly once.')
            actual_language = rows[0].get('audioSource:language')
            spec['source_collision_language'] = actual_language
            if (spec.get('preexisting_id') is not None
                    and (_import_language_name(actual_language) != selected['name']
                        or isinstance(actual_language, Mapping) and 'id' in actual_language and not _same_identity(actual_language['id'], selected['id']))):
                raise OperationContractError('SOURCE_LANGUAGE_COLLISION_MISMATCH',
                    'Source merge preserves the existing language. Select that exact existing Source GUID to configure it in its actual language, or choose rename/replace to create a Source in the selected language.')
        if "construction_language" in spec:
            spec["construction_language"]["expected_sources"] = [child["request_path"] for child in node_specs
                if "source_plugin" in child and child["parent_request_path"] == spec["request_path"]]
    language_inventory: Mapping[str, Any] | None = None
    if requested_languages:
        language_inventory = (construction_inventory if construction_inventory is not None else
            _read_import_language_inventory(request.version, read=import_context_read))
        available_languages = {
            str(row["name"])
            for row in language_inventory.get("languages", [])
            if isinstance(row, Mapping) and isinstance(row.get("name"), str)
        }
        unavailable = sorted(requested_languages - available_languages)
        if unavailable:
            raise OperationContractError(
                "UNKNOWN_PROJECT_LANGUAGE",
                "Every object.set Sound Voice language must exactly match the live Project language inventory.",
                details={
                    "requested": sorted(requested_languages),
                    "unavailable": unavailable,
                    "available": sorted(available_languages),
                },
            )
    originals_context: Mapping[str, Any] | None = None
    if has_imports:
        originals_context = _read_import_originals_context(
            request.version,
            read=import_context_read,
        )

    dispatch_args = {
        "objects": dispatch_objects,
        "onNameConflict": conflict,
        "listMode": global_list_mode,
        "autoAddToSourceControl": auto_add_to_source_control,
    }
    if global_platform is not None:
        dispatch_args["platform"] = global_platform
    from .owned_result_stages import certify_inner_occurrences
    try:
        stage_new_graphs = certify_inner_occurrences(node_specs, request.version) or stage_new_graphs
    except ValueError as exc:
        raise OperationContractError("PLANNED_REFERENCE_STAGING_UNAVAILABLE", str(exc)) from exc
    from .owned_result_stages import native_node
    for spec in node_specs:
        if spec.get("inner_identity", {}).get("collection") == "Playlist":
            native_node(dispatch_args, spec["request_path"], node_specs)["name"] = ""
    from .planned_references import apply_result_name_choices
    apply_result_name_choices(node_specs, result_context)
    deferred_reference_stage = any('target_request_path' in field for node in node_specs for field in node.get('references', []))
    from .owned_result_stages import creation_stage_count
    preview = _closed_operation_preview(
        uri="ak.wwise.core.object.set",
        args=dispatch_args,
        options={"return": [*IDENTITY_RETURN_FIELDS, "owner"]},
        version=request.version,
        family="object-mutation",
        metadata={
            "closed_object_batch": True,
            **({"media_pool_directories": [{"owner_request_path": spec["parent_request_path"],
                "directory": next(field["value"] for field in spec["properties"] if field["name"] == "Path"),
                "outcome": "stored_audio_directory_configuration",
                "verification_scope": spec["media_pool_database"]["verification"]}
                for spec in node_specs if spec.get("media_pool_database")]}
                if any(spec.get("media_pool_database") for spec in node_specs) else {}),
            **({"music_transition_replacements": music_transitions} if music_transitions else {}),
            **({"music_playlist_replacements": [{"owner_id": proof["owner_id"],
                "owner_name": proof["owner_snapshot"]["name"], "owner_path": proof["owner_snapshot"]["path"],
                "intent": proof["replacement_intent"], "old_tree": proof["old_tree"],
                "requested_tree": proof["requested_tree"], "ordered_getter_evidence": proof["ordered_getter_evidence"],
                "verification_scope": proof["verification_scope"]} for proof in music_playlists]} if music_playlists else {}),
            "action_collisions": _action_collision_preview(node_specs, conflict),
            "fresh_action_parents": [node['fresh_action_parent'] for node in node_specs if node.get('fresh_action_parent')],
            "constructor_notes": {"new_objects": "apply_requested_notes", "merged_existing": "preserve_existing_notes", "edit_existing_notes": "configure_exact_existing_GUID"},
            "source_language_collisions": [{'source_id': spec.get('source_collision_id', spec.get('preexisting_id')),
                'existing_language': spec['source_collision_language'], 'selected_language': spec['source_language']['selected'],
                'effect': 'preserve_existing_language' if spec.get('preexisting_id') else 'retire_collision_and_create_selected_language'}
                for spec in node_specs if 'source_collision_language' in spec],
            "native_name_bindings": result_context["renames"] if result_context else [],
            **({"result_reference_execution": {"mode": "owned_result_stages", "native_selected_names_known": False,
                "dependent_write": "after actual GUID/class/parent/membership binding" if deferred_reference_stage else "none",
                "stage_count": creation_stage_count(node_specs) + bool(deferred_reference_stage)}}
                if (result_context and (result_context['renames'] or result_context.get('duplicate_sibling_groups'))) or (stage_new_graphs and any(not node.get('existing_target') for node in node_specs)) else {}),
            "target_count": len(raw_objects),
            "node_count": len(node_specs),
            "platform": global_platform,
            "list_mode": global_list_mode,
            "auto_add_to_source_control": auto_add_to_source_control,
            "partial_success_is_failure": True,
            **({"owned_control_input_replacements": [{"rtpc_id": spec["target_id"],
                "old_input_id": spec["owned_control_input_replacement"]["old_control_input"],
                "intent": spec["owned_control_input_replacement"]["old_input_disposition"],
                "postcondition": "new_owned_input_and_preserved_RTPC_Curve_owner_list;_old_custom_absent_or_old_shared_preserved"}
                for spec in node_specs if spec.get("owned_control_input_replacement")]}
                if any(spec.get("owned_control_input_replacement") for spec in node_specs) else {}),
        },
    )
    for spec in node_specs:
        if spec.get("new_object_default_evidence") and spec.get("preexisting_id"):
            raise OperationContractError(
                "NEW_OBJECT_DEPENDENCY_EXISTING_TARGET",
                "Class defaults cannot authorize fields on an existing object. Bind the existing exact object and select its live Field Handles in a separate Preview.",
            )
    graph_guard = {
        "kind": "object-set-batch",
        "path_snapshots": path_snapshots,
        "children_snapshots": children_snapshots,
        "list_snapshots": list_snapshots,
        "list_subtree_snapshots": list_subtree_snapshots,
        "subtree_snapshots": replace_subtree_snapshots,
        "field_snapshots": field_snapshots,
    }
    import_guard = {
        "file_proofs": object_set_file_proofs,
        "originals_context": (
            dict(originals_context)
            if isinstance(originals_context, Mapping)
            else None
        ),
        "language_inventory": (
            dict(language_inventory)
            if isinstance(language_inventory, Mapping)
            else None
        ),
    }
    verification = {
        "kind": "object-set-batch",
        "version": request.version,
        "on_name_conflict": conflict,
        "list_names": sorted(
            {
                str(row.get("list_name"))
                for row in node_specs
                if isinstance(row.get("list_name"), str)
            }
            | {snapshot["list"] for row in node_specs for snapshot in row.get("list_snapshots", [])}
            | {row["collection"] for row in node_specs if row.get("owned_reference")}
        ),
        "replaced_subtree_rows": [dict(row) for snapshot in replace_subtree_snapshots for row in snapshot["rows"]],
        "replaced_list_subtree_rows": [
            dict(row)
            for snapshot in list_subtree_snapshots
            for row in snapshot.get("rows", [])
            if isinstance(row, Mapping)
        ],
        "nodes": node_specs,
    }
    cleanup = {
        "kind": "retain-project-and-outputs",
        "automatic": False,
        "automatic_retry": False,
        "partial_success_possible": len(raw_objects) > 1,
    }
    state: dict[str, Any] = {
        "object_graph_guard": graph_guard,
        "object_set_nodes": node_specs,
        **({"music_playlists": music_playlists} if music_playlists else {}),
        **({"music_transitions": music_transitions} if music_transitions else {}),
        **({"saved_object_constructor_batches": saved_constructor_batches} if saved_constructor_batches else {}),
        "existing_field_observations": existing_field_history,
        "effect_render_chains": effect_render_chains,
        "graph_rtpc_guards": [spec for spec in node_specs if spec.get("rtpc_binding")],
    }
    if result_context:
        graph_guard["path_snapshots"].extend(result_context["path_snapshots"])
        state["planned_reference_context"] = result_context
    if documented_bindings:
        if any(binding.get("version") != request.version for binding in documented_bindings):
            raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", "List source evidence must belong to this exact Wwise version")
        from .documented_list_fields import observe_list_binding
        try:
            state["documented_list_guards"] = [observe_list_binding(evidence, read=read)
                for evidence in documented_bindings]
        except (ValueError, KeyError, TypeError) as exc:
            raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", str(exc)) from exc
    for spec in node_specs:
        if not spec.get("existing_target"):
            continue
        for reference in spec.get("references", []):
            if reference.get("metadata_evidence") != "documented-list":
                continue
            guards = [guard for guard in state.get("documented_list_guards", [])
                if guard["evidence"]["scope"]["scope_value"] == spec.get("target_id")
                and guard["evidence"]["declaration"]["name"] == reference["name"]
                and "reference_targets" in guard["evidence"]]
            if len(guards) != 1:
                raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", "Reference List requires one complete sealed pre-write roster")
            reference["expected_roster"] = [
                *([row["id"] for row in guards[0]["members"]] if spec["list_mode"] == "append" else []),
                *reference["target_id"]]
            if len(reference["expected_roster"]) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
                raise OperationContractError("LIST_SNAPSHOT_LIMIT_EXCEEDED", "The complete reference List result exceeds the Gateway roster bound before dispatch")
    if result_context or stage_new_graphs:
        from .owned_result_stages import prepare as prepare_owned_stages
        try:
            stage_plan = prepare_owned_stages(preview.envelope.uri, preview.envelope.args, preview.envelope.options,
                node_specs, result_context, request.version, force=stage_new_graphs,
                list_guards=[*planned_guards, *state.get('documented_list_guards', []), *early_merge_guards])
        except ValueError as exc:
            raise OperationContractError("PLANNED_REFERENCE_STAGING_UNAVAILABLE", str(exc)) from exc
        if stage_plan is not None:
            from .owned_result_stages import native_node
            captured = {row['id'].upper() for rename in (result_context or {}).get('renames', [])
                for snapshot in rename['collision_state'] for row in snapshot['rows']}
            collision_state = []
            for parent_spec in (node for node in node_specs if node.get('existing_target')):
                native_parent = native_node(stage_plan['creation_args'], parent_spec['request_path'])
                if native_parent.get('onNameConflict', conflict) != 'rename':
                    continue
                names = {node['requested_name'].casefold() for node in node_specs
                    if node.get('parent_request_path') == parent_spec['request_path']}
                for collision in parent_spec.get('preexisting_children', []):
                    if collision['name'].casefold() not in names or collision['id'].upper() in captured:
                        continue
                    snapshot = _capture_planned_rename_collision(collision, read=read)
                    collision_state.append(snapshot)
                    captured.update(row['id'].upper() for row in snapshot['rows'])
                    for row in snapshot['rows']:
                        graph_guard['field_snapshots'].append({'object_id': row['id'], 'fields': snapshot['fields'], 'platform': None, 'rows': [row]})
                        graph_guard['children_snapshots'].append({'object_id': row['id'], 'fields': ['id'],
                            'rows': [{'id': child['id']} for child in snapshot['rows'] if _same_identity(_parent_value(child.get('parent')), row['id'])]})
            if collision_state:
                stage_plan['collision_state'] = collision_state
            merged_owners = [node for node in node_specs if node.get('preexisting_id')
                and node['request_path'] in {profile['owner'] for profile in stage_plan.get('lists', [])}]
            if merged_owners:
                stage_plan['merge_state'] = []
                for owner in merged_owners:
                    snapshot = _capture_planned_rename_collision(owner['pre_state'], read=read)
                    rows_by_id = {row['id']: row for row in snapshot['rows']}
                    old = rows_by_id.get(owner['preexisting_id'], {})
                    if (old.get('classId') != owner['class_id'] or any(old.get(key) != value
                            for key, value in owner['pre_state'].items() if key in snapshot['fields'])
                            or any(any(rows_by_id.get(child['id'], {}).get(key) != value
                                for key, value in child.items() if key in snapshot['fields'])
                                for child in owner.get('preexisting_children', []))):
                        raise OperationContractError('INVALID_READBACK', 'Merged owner preservation changed during preparation')
                    stage_plan['merge_state'].append(snapshot)
                    for row in snapshot['rows']:
                        graph_guard['field_snapshots'].append({'object_id': row['id'], 'fields': snapshot['fields'],
                            'platform': None, 'rows': [row]})
            if stage_plan.get('lists') and replace_subtree_snapshots:
                from .owned_result_stages import replacement_scopes
                try:
                    stage_plan['replacements'] = replacement_scopes(node_specs, replace_subtree_snapshots, path_snapshots)
                except ValueError as exc:
                    raise OperationContractError('PLANNED_REFERENCE_STAGING_UNAVAILABLE', str(exc)) from exc
            state["owned_result_stages"] = stage_plan
            from .owned_result_stages import preservation_rows
            try:
                preservation_rows({'verification_plan': verification, 'pre_state': state})
            except ValueError as exc:
                raise OperationContractError('PLANNED_REFERENCE_STAGING_UNAVAILABLE', str(exc)) from exc
            from .edit_history_business import capture_field_read_platform
            state["field_read_platform"] = capture_field_read_platform(request.version,
                stage_plan["creation_args"].get("platform"), read=read)
    reference_guards = [guard for spec in node_specs for guard in spec.get("documented_reference_lists", [])]
    changed_ids = {spec.get("target_id") or spec.get("preexisting_id") for spec in node_specs}
    for guard in reference_guards:
        guard["changed_target_ids"] = [row["id"] for row in guard["targets"] if row["id"] in changed_ids]
    if reference_guards:
        state["documented_planned_reference_guards"] = reference_guards
    if len(planned_guards) + len(reference_guards) != len(planned_bindings):
        raise OperationContractError("DOCUMENTED_LIST_BINDING_INVALID", "Every planned List source must belong to one reachable owner occurrence")
    if planned_guards:
        state["documented_planned_list_guards"] = planned_guards
    from .documented_list_fields import capture_slot_reference_targets
    reference_targets = capture_slot_reference_targets(node_specs, roles)
    if reference_targets:
        state["documented_list_reference_targets"] = reference_targets
    curve_guards = [field["curve_proof"] for spec in node_specs for field in spec.get("references", []) if "curve_proof" in field]
    if curve_guards:
        if len(node_specs) + len(curve_guards) > DEFAULT_MAX_NODES:
            raise OperationContractError("NODE_LIMIT_EXCEEDED", "Inline curves and their owners exceed the single bounded node budget.")
        state["inline_curve_guards"] = list({canonical_json_bytes(proof): proof for proof in curve_guards}.values())
    _merge_observed_list_guards(state.setdefault("documented_list_guards", []), early_merge_guards, planned=planned_guards)
    condition_metadata_guards.extend(spec["condition_metadata_guard"] for spec in node_specs if "condition_metadata_guard" in spec)
    related_conditions.extend(item for spec in node_specs for item in spec.get("related_conditions", []))
    if condition_metadata_guards:
        state["condition_metadata_guards"] = condition_metadata_guards
    if related_conditions:
        state["related_conditions"] = related_conditions
    if reference_target_conditions:
        state["reference_target_conditions"] = reference_target_conditions
    if has_imports or requested_languages:
        state["import_guard"] = import_guard
    return preview, roles, state, verification, cleanup


def _resolve_object_set_import_type(
    requested: str,
    *,
    catalog: Sequence[ObjectTypeMetadataRecord],
) -> ObjectTypeMetadataRecord:
    """Resolve one native import ``objectType`` without opening raw type input."""

    token = _object_type_token(requested)
    matches = [
        row
        for row in catalog
        if token == _object_type_token(row.name)
    ]
    if len(matches) != 1:
        raise OperationContractError(
            "INVALID_IMPORT_OBJECT_TYPE",
            "object.set import object_type must resolve to exactly one live metadata name.",
            details={
                "requested": requested,
                "matches": [row.as_dict() for row in matches],
            },
        )
    row = matches[0]
    _require_object_class_id(row.class_id)
    return row


def _capture_retained_source_state(children, *, owner, catalog, read, platform, version):
    """Seal every observed Source field through bounded projection pages."""
    from .builders.query import MAX_STRUCTURED_RETURN_FIELDS
    snapshots = []
    for child in children:
        file_source = child.get("type") == "AudioFileSource"
        if child.get("type") not in {"Source", "SourcePlugin"} and not file_source:
            continue
        file_class = _resolve_import_audio_source_class(version, catalog=catalog) if file_source else None
        names = parse_property_and_reference_names_result(read(GET_PROPERTY_AND_REFERENCE_NAMES_URI,
            {"object": child["id"]}, {}))
        base_fields = [*IDENTITY_RETURN_FIELDS, "classId", "audioSource:language", *(["originalFilePath"] if file_source else [])]
        page_size = MAX_STRUCTURED_RETURN_FIELDS - len(base_fields)
        if page_size < 1:
            raise OperationContractError("LIMIT_EXCEEDED", "The Gateway projection budget cannot hold the Source identity frame.")
        observed_fields = _dedupe_fields(["@" + row.name for row in names])
        pages = [observed_fields[offset:offset + page_size] for offset in range(0, len(observed_fields), page_size)] or [[]]
        identity_frame = None
        for page in pages:
            fields = [*base_fields, *page]
            rows = _read_object_id_rows(child["id"], fields=fields, read=read, platform=platform)
            if (len(rows) != 1 or any(not _native_snapshot_equal(rows[0].get(key), child.get(key)) for key in IDENTITY_RETURN_FIELDS)
                    or not _same_identity(_parent_value(rows[0].get("parent")), owner.object)):
                raise OperationContractError("INVALID_READBACK", "Retained Source identity and parent must remain exact during preparation.")
            class_id = rows[0].get("classId")
            if (type(class_id) is not int or (class_id != file_class.class_id if file_source else
                    len([row for row in catalog if row.class_id == class_id and row.type.casefold() == "source"]) != 1)):
                raise OperationContractError("PLUGIN_TYPE_UNAVAILABLE", "Retained Source class must match its exact live versioned type.")
            current_frame = {key: rows[0][key] for key in base_fields if key in rows[0]}
            if identity_frame is not None and not _native_snapshot_equal(current_frame, identity_frame):
                raise OperationContractError("INVALID_READBACK", "Retained Source identity frame changed between projection pages.")
            identity_frame = current_frame
            snapshots.append({"object_id": child["id"], "fields": fields, "platform": platform,
                "rows": rows, "preserve_after_write": True, "source_owner_id": owner.object})
    return snapshots


def _capture_anonymous_member_state(members, *, read, platform, preserve):
    snapshots, targets = [], set()
    for member in members:
        fields = [*OBJECT_LIST_SNAPSHOT_FIELDS, "classId", "@Effect", "@Bypass", "@Render"]
        rows = _read_object_id_rows(member["id"], fields=fields, read=read, platform=platform)
        if len(rows) != 1 or not _same_identity(rows[0].get("id"), member["id"]):
            raise OperationContractError("INVALID_READBACK", "Anonymous preservation needs one exact existing member")
        snapshots.append({"object_id": member["id"], "fields": fields, "platform": platform,
            "rows": rows, "preserve_after_write": preserve, "reference_fields": ["Effect"]})
        if not preserve or not _has_field(rows[0], "Effect"):
            continue
        value = _field_value(rows[0], "Effect")
        if _reference_value_is_null(value):
            continue
        target_id = _reference_identity(value)
        if not _valid_object_id(target_id):
            raise OperationContractError("INVALID_READBACK", "Preserved Effect reference needs its exact GUID or explicit native null")
        if _identity_key(target_id) in targets:
            continue
        targets.add(_identity_key(target_id))
        fields = [*OBJECT_LIST_SNAPSHOT_FIELDS, "classId"]
        actual = _read_object_id_rows(target_id, fields=fields, read=read, platform=platform)
        if len(actual) != 1 or not _same_identity(actual[0].get("id"), target_id):
            raise OperationContractError("INVALID_READBACK", "Preserved Effect target must independently resolve once")
        snapshots.append({"object_id": target_id, "fields": fields, "platform": platform, "rows": actual, "preserve_after_write": True})
    return snapshots


def _prepare_object_set_import(
    descriptor: ObjectImportDescriptor,
    *,
    version: str,
    canonical_type: Any,
    type_catalog: Sequence[ObjectTypeMetadataRecord],
    file_proofs: list[dict[str, Any]],
    default_auto_add_to_source_control: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind one reviewed native ``importArg`` to immutable source proofs."""

    if not isinstance(canonical_type, str) or not canonical_type:
        raise OperationContractError(
            "UNSUPPORTED_IMPORT_TARGET",
            "object.set import target type must come from the live-resolved object or node.",
            details={
                "request_path": descriptor.request_path,
                "canonical_type": canonical_type,
            },
        )
    source_type = _resolve_import_audio_source_class(version, catalog=type_catalog)
    class_metadata = [source_type.as_dict()]
    dispatch_files: list[dict[str, Any]] = []
    source_specs: list[dict[str, Any]] = []
    source_keys: set[tuple[tuple[str, ...], str, str, str]] = set()
    for index, item in enumerate(descriptor.files):
        field = item.request_path
        dispatch_row: dict[str, Any] = {}
        if item.audio_file is not None:
            try:
                proof = import_regular_file_proof(
                    item.audio_file,
                    field=f"{field}.audio_file",
                )
                validate_import_media_extension(
                    str(proof["path"]),
                    field=f"{field}.audio_file",
                )
            except ImportContractError as exc:
                raise OperationContractError(
                    exc.error_code,
                    str(exc),
                    details=exc.details,
                ) from exc
            source_identity = (
                "file",
                *host_path_comparison_key(proof["path"]),
            )
            dispatch_row["audioFile"] = proof["path"]
            source = {
                "index": index,
                "kind": "regular_file",
                **proof,
            }
            expected_filename = _import_path_leaf_name(proof["path"])
            file_proofs.append(
                {
                    "field": f"{field}.audio_file",
                    "proof": dict(proof),
                }
            )
        else:
            try:
                encoded, inline_proof = normalize_inline_audio_file(
                    item.audio_file_base64,
                    field=f"{field}.audio_file_base64",
                )
            except ImportContractError as exc:
                raise OperationContractError(
                    exc.error_code,
                    str(exc),
                    details=exc.details,
                ) from exc
            source_identity = (
                "inline",
                str(inline_proof["relative_path"]).casefold(),
                str(inline_proof["sha256"]),
            )
            dispatch_row["audioFileBase64"] = encoded
            source = {
                "index": index,
                **inline_proof,
            }
            expected_filename = _import_path_leaf_name(
                inline_proof["relative_path"]
            )
        if not expected_filename:
            raise OperationContractError(
                "INVALID_IMPORT_SOURCE",
                "object.set import source must have a sealed file name.",
                details={"request_path": field},
            )
        source["expected_original_filename"] = expected_filename
        source["expected_object_name"] = Path(expected_filename).stem
        if item.originals_subfolder is not None:
            try:
                subfolder = normalize_originals_subfolder(
                    item.originals_subfolder,
                    field=f"{field}.originals_subfolder",
                )
            except ImportContractError as exc:
                raise OperationContractError(
                    exc.error_code,
                    str(exc),
                    details=exc.details,
                ) from exc
            dispatch_row["originalsSubFolder"] = subfolder
            source["requested_originals_subfolder"] = subfolder
        if item.language is not None:
            dispatch_row["language"] = item.language
            source["requested_language"] = item.language
        if item.object_type is not None:
            type_info = _resolve_object_set_import_type(
                item.object_type,
                catalog=type_catalog,
            )
            dispatch_row["objectType"] = type_info.name
            source["requested_object_type"] = type_info.name
            source["requested_object_type_class_id"] = type_info.class_id
            class_metadata.append(type_info.as_dict())
        source_key = (
            source_identity,
            str(dispatch_row.get("language", "")).casefold(),
            str(dispatch_row.get("objectType", "")).casefold(),
            str(dispatch_row.get("originalsSubFolder", "")).casefold(),
        )
        if source_key in source_keys:
            raise OperationContractError(
                "DUPLICATE_IMPORT_SOURCE",
                "One object.set import must not repeat the same media source and destination semantics.",
                details={"request_path": descriptor.request_path, "index": index},
            )
        source_keys.add(source_key)
        dispatch_files.append(dispatch_row)
        source_specs.append(source)

    effective_auto_add = (
        descriptor.auto_add_to_source_control
        if descriptor.auto_add_to_source_control is not None
        else default_auto_add_to_source_control
    )
    dispatch: dict[str, Any] = {
        "files": dispatch_files,
        "autoAddToSourceControl": effective_auto_add,
    }
    return dispatch, {
        "sources": source_specs,
        "class_metadata": class_metadata,
        "audio_source_class_id": source_type.class_id,
        "canonical_type": canonical_type,
        "readback_contract": (
            "copied Originals paths are located from the imported target and "
            "its descendants, then each copied file is hashed against its "
            "immutable source proof"
        ),
    }
