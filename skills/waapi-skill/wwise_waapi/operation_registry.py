"""Closed JSON operations backed by semantic builders and live readbacks.

This module is the bridge between a model-facing JSON request and the existing
Python semantic builders.  It deliberately exposes no arbitrary URI, args,
options, Python kwargs, identity rows, or property metadata.  Every object role
is resolved live to exactly one canonical GUID before a mutating preview is
built, and every implemented operation has an operation-specific verifier.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import time
import stat
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from typing import Any, Mapping, Sequence

from .layout_blueprint import declared_layout_matches, declared_layout_mismatches
from .authoring_model_business import MODEL_OPERATIONS, MODEL_READ_URI, validate_model_call, state_query_from_assignments, canonical_state_result, model_file_audit
from .authoring_wafm import select_registered_template
from .authoring_layout import LAYOUT_READ_URIS, validate_layout_read_result
from .authoring_layout_business import LAYOUT_MUTATION_URIS, LAYOUT_SET_URI, LAYOUT_REMOVE_URI, LAYOUT_GET_OR_CREATE_URI, LAYOUT_CLOSE_URI, LAYOUT_UNDOCK_URI, LAYOUT_DOCK_URI, LAYOUT_SPLITTER_URI, LAYOUT_RESET_URI, reset_selection_observation, blueprint_view_catalog, layout_view_identities, splitter_state_observation, splitter_element_context, docking_topology_proof, layout_subtree_ids, dock_state_observation, layout_element_observation, require_layout_rectangle, docking_side_matches, validate_layout_view_binding, validate_layout_call, layout_live_binding_validator, require_layout_absence, require_temporary_layout, view_creation_observation, canonical_view_instances

from .console_project_operations import CLI_PROJECT_FILE_URIS, PROJECT_FILE_URIS, observe_cli_project_outcome, CONSOLE_CREATE_URI, AUTHORING_CREATE_URI, PROJECT_CREATE_URIS, prepare_console_project_creation, validate_console_project_creation, inspect_created_project, prepare_cli_project_effect, validate_cli_project_effect, inspect_cli_project_effect, prepare_console_project_open, validate_console_project_open
from .canonical import canonical_json_bytes, canonical_sha256
from .runtime_inspection_business_contracts import (
    LOG_ADD_ITEM_URI, LOG_CLEAR_URI, LOG_GET_URI, runtime_log_observation_support,
    PROFILER_ENABLE_DATA_URI,
    PROFILER_CAPTURE_DATA_VERIFICATION,
    PROFILER_GET_CURSOR_TIME_URI,
    PROFILER_MOVE_CURSOR_URI,
    PROFILER_SET_CURSOR_TIME_URI,
)
from .object_inline_curve import InlineCurveError, prepare_inline_curve, observe_inline_curve_proof
from .object_lifecycle_graph import lifecycle_snapshot_equal
from .business_adapters import business_adapter
from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .builders.metadata import (
    GET_PROPERTY_AND_REFERENCE_NAMES_URI,
    GET_PROPERTY_INFO_URI,
    ObjectTypeMetadataRecord,
    PropertyInfoMetadataRecord,
    parse_property_and_reference_names_result,
)
from .builders.common import SemanticEnvelope, SemanticPreview, SemanticValidationError
from .builders.debug_lua import (
    CLI_LUA_RESERVED_FIELDS,
    CORE_LUA_RESERVED_FIELDS,
    DebugLuaContractError,
    LUA_SOURCE_AUTHORITY,
    MAX_LUA_SOURCE_BYTES,
    MAX_LUA_WA_ARGS_BYTES,
    MAX_LUA_WA_ARGS_KEYS,
    normalize_lua_wa_args,
    seal_inline_lua_source,
    seal_isolated_lua_file,
)
from .builders.schema import validate_semantic_payload, validate_semantic_result, validate_resolved_semantic_payload
from .builders.soundbank import SoundBankBuilder
from .builders.switchcontainer import GET_ASSIGNMENTS_URI as SWITCHCONTAINER_GET_ASSIGNMENTS_URI
from . import (
    operation_delete,
    operation_object_fields,
    operation_object_text,
    operation_platform_link,
    operation_plugin_creation,
    operation_rtpc,
    operation_transfer,
)
from . import (
    operation_graph_guard,
    operation_graph_nodes,
    operation_graph_verification,
    operation_object_create,
)
from .operation_graph_arguments import (
    _OBJECT_CREATE_TYPE_TOKEN_SCHEMA,
    _OBJECT_LIST_NAME_SCHEMA,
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
from .operation_import_originals import (
    _import_file_path_key,
    _import_language_name,
    _import_originals_root_from_context,
    _import_originals_subfolder_matches,
    _import_path_leaf_name,
    _import_relative_original_path,
    _localized_import_read_language,
    _path_is_within,
    _read_import_originals_context,
)
from .operation_replacement import (
    _capture_object_list_replace_subtrees,
    _normalize_object_list_snapshot,
)
from .operation_conditions import (
    _condition_metadata_assertions,
    _related_condition_assertions,
)
from .operation_effect_placement import (
    _effect_shareset_placement_assertions,
)
from .operation_field_dependencies import _apply_reference_activation_dependencies
from .operation_field_metadata import (
    _compound_platform_guid,
    _metadata_is_reference,
    _non_empty_string,
    _read_property_info,
    _read_property_info_cached,
    _require_object_property_value,
    _require_object_reference_metadata,
    _require_platform_field_enabled,
    OBJECT_IS_PROPERTY_ENABLED_URI,
    PLATFORM_ARGUMENT_SCHEMA,
)
from .operation_field_values import (
    _has_field,
    _native_snapshot_equal,
    _reference_value_is_null,
    _reference_value_is_observed,
    _require_stored_reference_clear_observation,
    _stored_reference_clear_observation as _stored_reference_clear_observation,
    _typed_value_equal,
)
from .operation_graph_arguments import (
    _GRAPH_RESULT_BINDINGS_ARGUMENT_SCHEMA,
    _OBJECT_PROPERTY_ARGUMENT_SCHEMA,
)
from .operation_identity import (
    _require_exact_keys,
    _resolve_identity,
    _validate_identity_payload_shape,
    IDENTITY_ARGUMENT_SCHEMA,
    IDENTITY_RETURN_FIELDS,
)
from .operation_import_paths import _secure_import_filesystem_path
from .operation_languages import (
    _bounded_language_choice_details,
    _localize_waapi_file_path,
    _read_import_language_inventory,
    _select_construction_language,
    GET_PROJECT_INFO_URI,
)
from . import operation_limits
from .operation_object_reads import (
    _absolute_live_object_path,
    _bounded_multi_identity_read,
    _dedupe_fields,
    _import_object_get_options,
    _object_class_matches,
    _object_type_matches,
    _object_type_token,
    _ordinary_object_type_matches,
    _PLUGIN_GUID,
    _read_direct_children,
    _read_object_id_rows,
    _read_object_list,
    _read_object_path_rows,
    _read_object_type_catalog,
    _require_object_class_id,
    _resolve_import_audio_source_class,
    _resolve_object_type,
    _valid_object_id,
    OBJECT_GET_TYPES_URI,
    OBJECT_LIST_SNAPSHOT_FIELDS,
)
from .operation_object_text import _reject_non_intrinsic_object_name_operation
from .operation_platform_link import OBJECT_IS_LINKED_URI
from .operation_plugin_creation import _raise_plugin_operation_error
from .operation_preview import _closed_operation_preview
from .operation_reference_targets import _require_reference_target_allowed
from .operation_replacement import (
    _capture_replace_subtree_snapshot,
    _reject_protected_replace_boundary,
    OBJECT_REPLACE_MAX_SUBTREE_NODES,
    OBJECT_REPLACE_SNAPSHOT_FIELDS,
)
from .operation_rtpc_rows import (
    _OBJECT_SET_RTPC_NODE_ARGUMENT_SCHEMA,
    _prepare_owned_control_replacement,
    _require_owned_control_input_reference,
    _RTPC_CONTROL_INPUT_ARGUMENT_SCHEMA,
    _rtpc_pair_key,
    _RTPC_POINT_ARGUMENT_SCHEMA,
    _validate_graph_rtpc_capacity,
)
from .operation_verification import (
    _execution_payload,
    _execution_result_id,
    _verification,
    VERIFICATION_RESULT_CONTRACT,
    VerificationResult,
)
from . import operation_switch_assignment as switch_assignment
from .operation_switch_assignment import SWITCH_GROUP_REFERENCE
from .switch_assignment_business_contracts import SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ReadCall,
    json_mapping as _json_mapping,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    object_rows as _rows,
    parent_value as _parent_value,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)
from .execution_contracts import ExecutionContractError, ExecutionContractRegistry
from .host_paths import (
    HostPathError,
    host_path_comparison_key,
    parse_absolute_host_path,
    parse_relative_host_path,
)
from .io_policy import IOPolicyError, validate_isolated_io
from .profiler_capture_artifact import SAVE_CAPTURE_URI, prepare_capture_artifact, validate_capture_artifact, verify_capture_artifact
from .identity_limits import MULTI_IDENTITY_READ_MAX_IDS
from .metadata_restrictions import (
    MetadataRestrictionError,
    condition_values_equal,
)
from .operation_import import (
    AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS,
    ImportContractError,
    MAX_AUDIO_IMPORT_BASE64_ENCODED_CHARS,
    MAX_IMPORT_ITEMS,
    MAX_NATIVE_AUDIO_IMPORT_ROWS,
    allowed_import_hierarchy_roots,
    build_audio_import_plan,
    expected_audio_file_source_result_path,
    language_requires_live_project_validation,
    normalize_auto_check_out_to_source_control,
    normalize_inline_audio_file,
    normalize_originals_subfolder,
    parse_tab_delimited_import_file,
    regular_file_proof as import_regular_file_proof,
    validate_import_media_extension,
    verify_regular_file_proof as verify_import_file_proof,
)
from .operation_object import (
    ObjectCurveDescriptor,
    OBJECT_SET_REFERENCE_ARRAY_VERSIONS,
    DEFAULT_MAX_NODES,
    DEFAULT_MAX_REQUEST_BYTES,
    ObjectImportDescriptor,
    ObjectOperationContractError,
    normalize_object_forest,
    normalize_object_import,
    normalize_object_list_name,
    normalize_object_lists,
    normalize_property_descriptors,
    normalize_reference_descriptors,
    normalize_rtpc_descriptors,
    normalize_object_tree,
)
from .operation_plugin import (
    PluginOperationContractError,
    normalize_plugin_creation,
)
from .operation_ui_commands import (
    EXECUTE_URI as UI_COMMAND_EXECUTE_URI,
    GET_COMMANDS_URI as UI_COMMAND_GET_COMMANDS_URI,
    LUA_COMMAND_VERSIONS as UI_COMMAND_LUA_VERSIONS,
    MAX_ARGUMENT_TOKEN_CHARS as UI_COMMAND_MAX_ARGUMENT_TOKEN_CHARS,
    MAX_ARGUMENT_TOKENS as UI_COMMAND_MAX_ARGUMENT_TOKENS,
    MAX_COMMAND_ID_CHARS as UI_COMMAND_MAX_ID_CHARS,
    MAX_COMMANDS_PER_PLAN as UI_COMMAND_MAX_COMMANDS,
    MAX_DEFAULT_SHORTCUT_CHARS as UI_COMMAND_MAX_DEFAULT_SHORTCUT_CHARS,
    MAX_DISPLAY_NAME_CHARS as UI_COMMAND_MAX_DISPLAY_NAME_CHARS,
    MAX_LUA_MODULE_DIRECTORIES as UI_COMMAND_MAX_LUA_MODULE_DIRECTORIES,
    MAX_LUA_SELECTED_RETURN_CHARS as UI_COMMAND_MAX_LUA_RETURN_CHARS,
    MAX_LUA_SELECTED_RETURN_FIELDS as UI_COMMAND_MAX_LUA_RETURN_FIELDS,
    MAX_MENU_SEGMENT_CHARS as UI_COMMAND_MAX_MENU_SEGMENT_CHARS,
    MAX_MENU_SEGMENTS as UI_COMMAND_MAX_MENU_SEGMENTS,
    MAX_OBJECT_TYPE_CHARS as UI_COMMAND_MAX_OBJECT_TYPE_CHARS,
    MAX_OBJECT_TYPES as UI_COMMAND_MAX_OBJECT_TYPES,
    MAX_PATH_CHARS as UI_COMMAND_MAX_PATH_CHARS,
    REGISTER_URI as UI_COMMAND_REGISTER_URI,
    START_MODES as UI_COMMAND_START_MODES,
    UNREGISTER_EXISTING_ACKNOWLEDGEMENT,
    UNREGISTER_URI as UI_COMMAND_UNREGISTER_URI,
    USER_SUPPLIED_SOURCE_AUTHORITY as UI_COMMAND_SOURCE_AUTHORITY,
    UiCommandContractError,
    build_ui_command_execute_plan,
    build_ui_commands_register_plan,
    build_ui_commands_unregister_descriptors_plan,
    build_ui_commands_unregister_existing_plan,
    validate_empty_ui_command_result,
    validate_ui_command_plan,
    validate_ui_command_runtime_preconditions,
    verify_ui_command_inventory_postcondition,
)
from .operation_tone import TONE_URI, prepare_tone_verification, validate_tone_binding, verify_tone_output_file
from .operation_soundbank import (
    SoundBankContractError,
    build_external_sources_operation_plan,
    build_generate_operation_plan,
    build_process_definition_operation_plan,
    capture_artifact_tree,
    compare_artifact_trees,
    parse_wwise_2021_project_file,
    verify_file_proof as verify_soundbank_file_proof,
)
from .object_capabilities import (
    OBJECT_CREATE_SPECIALIZED_CHILD_TYPES_BY_PARENT,
)
from .platform_paths import WWISE_WIRE_PATH_INPUT_AUDIT_CONTRACT
from .transaction_cleanup import build_transaction_cleanup_spec, persistent_project_cleanup
from .versions import SUPPORTED_WWISE_VERSION_KEYS
from .owned_control_inputs import OwnedControlInputDescriptor


OPERATION_REQUEST_CONTRACT = "waapi-skill.operation-request/v1"
PREPARED_OPERATION_CONTRACT = "waapi-skill.prepared-operation/v1"
ROLE_VALIDATION_CONTRACT = "waapi-skill.role-validation/v1"
INTERNAL_CANONICAL_INPUT_MODE = "internal_canonical"
COMPOSER_INPUT_MODE = "composer"
BUSINESS_DECLARATION_INPUT_MODE = "business_declaration"
INLINE_TYPED_INPUT_MODE = "inline_typed"
SUPPORTED_OPERATION_INPUT_MODES = frozenset(
    {
        INTERNAL_CANONICAL_INPUT_MODE,
        COMPOSER_INPUT_MODE,
        BUSINESS_DECLARATION_INPUT_MODE,
        INLINE_TYPED_INPUT_MODE,
    }
)
SOUNDBANK_GET_INCLUSIONS_URI = "ak.wwise.core.soundbank.getInclusions"
REMOTE_GET_CONNECTION_STATUS_URI = "ak.wwise.core.remote.getConnectionStatus"
REMOTE_GET_AVAILABLE_CONSOLES_URI = "ak.wwise.core.remote.getAvailableConsoles"
REMOTE_CONNECT_URI = "ak.wwise.core.remote.connect"
OBJECT_SET_IMPORT_VERSIONS = frozenset(
    {"2023.1", "2024.1", "2025.1"}
)
REMOTE_DISCONNECT_URI = "ak.wwise.core.remote.disconnect"
TRANSPORT_CREATE_URI = "ak.wwise.core.transport.create"
TRANSPORT_DESTROY_URI = "ak.wwise.core.transport.destroy"
TRANSPORT_GET_LIST_URI = "ak.wwise.core.transport.getList"
TRANSPORT_GET_STATE_URI = "ak.wwise.core.transport.getState"
TRANSPORT_EXECUTE_ACTION_URI = "ak.wwise.core.transport.executeAction"
CLI_CONVERT_EXTERNAL_SOURCE_URI = "ak.wwise.cli.convertExternalSource"
AUTHORING_AUDIO_CONVERT_URI = "ak.wwise.core.audio.convert"
CLI_EXECUTE_LUA_URI = "ak.wwise.cli.executeLuaScript"
CORE_EXECUTE_LUA_URI = "ak.wwise.core.executeLuaScript"
DEBUG_ENABLE_ASSERTS_URI = "ak.wwise.debug.enableAsserts"
DEBUG_ENABLE_AUTOMATION_MODE_URI = "ak.wwise.debug.enableAutomationMode"
DEBUG_RESTART_WAAPI_SERVERS_URI = "ak.wwise.debug.restartWaapiServers"
DEBUG_TEST_ASSERT_URI = "ak.wwise.debug.testAssert"
DEBUG_TEST_CRASH_URI = "ak.wwise.debug.testCrash"
GET_INFO_URI = "ak.wwise.core.getInfo"
UI_COMMAND_OPERATIONS = frozenset(
    {
        "ui.commands.execute",
        "ui.commands.register",
        "ui.commands.unregister",
    }
)
REPLAY_GUARD_OPERATIONS = frozenset(
    {
        "lua.executeCliFile",
        "lua.executeCoreFile",
        "lua.executeCoreInline",
        "debug.setAsserts",
        "debug.setAutomationMode",
        "debug.restartWaapiServers",
        "debug.testAssert",
        "debug.testCrash",
        "ui.captureScreen",
    }
)
PACKAGED_TRANSACTION_READBACK_URIS = frozenset({MODEL_READ_URI}) | (LAYOUT_READ_URIS - {'ak.wwise.ui.layout.getViewHandle'}) | frozenset(
    {
        OBJECT_GET_URI,
        OBJECT_GET_TYPES_URI,
        OBJECT_IS_LINKED_URI,
        OBJECT_IS_PROPERTY_ENABLED_URI,
        GET_INFO_URI,
        GET_PROJECT_INFO_URI,
        GET_PROPERTY_AND_REFERENCE_NAMES_URI,
        GET_PROPERTY_INFO_URI,
        SOUNDBANK_GET_INCLUSIONS_URI,
        SWITCHCONTAINER_GET_ASSIGNMENTS_URI,
        "ak.wwise.core.blendContainer.getAssignments",
        REMOTE_GET_CONNECTION_STATUS_URI,
        REMOTE_GET_AVAILABLE_CONSOLES_URI,
        TRANSPORT_GET_LIST_URI,
        TRANSPORT_GET_STATE_URI,
        PROFILER_GET_CURSOR_TIME_URI,
        LOG_GET_URI,
        "ak.soundengine.getState",
        "ak.soundengine.getSwitch",
        UI_COMMAND_GET_COMMANDS_URI,
    }
)
TRANSPORT_STATES = frozenset({"playing", "stopped", "paused"})
UNDO_BEGIN_GROUP_URI = "ak.wwise.core.undo.beginGroup"
UNDO_END_GROUP_URI = "ak.wwise.core.undo.endGroup"
UNDO_CANCEL_GROUP_URI = "ak.wwise.core.undo.cancelGroup"
UNDO_GROUP_MAX_CALLS = 32
UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH = 256
UNDO_GROUP_MAX_REQUEST_BYTES = 128 * 1024
UNDO_GROUP_MAX_PLAN_BYTES = 256 * 1024
_UNDO_GROUP_2021_INNER_URIS = frozenset(
    {
        "ak.wwise.core.object.create",
        "ak.wwise.core.object.setAttenuationCurve",
        "ak.wwise.core.object.setName",
        "ak.wwise.core.object.setNotes",
        "ak.wwise.core.object.setProperty",
        "ak.wwise.core.object.setRandomizer",
        "ak.wwise.core.object.setReference",
        "ak.wwise.core.soundbank.setInclusions",
        "ak.wwise.core.switchContainer.addAssignment",
        "ak.wwise.core.switchContainer.removeAssignment",
    }
)
_UNDO_GROUP_2022_INNER_URIS = _UNDO_GROUP_2021_INNER_URIS | {
    "ak.wwise.core.object.set",
    "ak.wwise.core.object.pasteProperties",
    "ak.wwise.core.sound.setActiveSource",
}
_UNDO_GROUP_2023_INNER_URIS = _UNDO_GROUP_2022_INNER_URIS | {
    "ak.wwise.core.object.setLinked",
    "ak.wwise.core.object.setStateGroups",
    "ak.wwise.core.object.setStateProperties",
}
_UNDO_GROUP_2024_INNER_URIS = _UNDO_GROUP_2023_INNER_URIS | {
    "ak.wwise.core.audio.setConversionPlugin",
    "ak.wwise.core.blendContainer.addAssignment",
    "ak.wwise.core.blendContainer.addTrack",
    "ak.wwise.core.blendContainer.removeAssignment",
    "ak.wwise.core.gameParameter.setRange",
}
UNDO_GROUP_INNER_URIS_BY_VERSION: Mapping[str, frozenset[str]] = {
    "2021.1": _UNDO_GROUP_2021_INNER_URIS,
    "2022.1": frozenset(_UNDO_GROUP_2022_INNER_URIS),
    "2023.1": frozenset(_UNDO_GROUP_2023_INNER_URIS),
    "2024.1": frozenset(_UNDO_GROUP_2024_INNER_URIS),
    "2025.1": frozenset(_UNDO_GROUP_2024_INNER_URIS),
}
OBJECT_DEDICATED_LIST_NAMES = frozenset({"effects", "rtpc"})
INCLUSION_FILTERS = frozenset({"events", "structures", "media"})
IMPORT_WRITABLE_PARENT_TYPES = frozenset(
    {
        "WorkUnit",
        "Folder",
        "ActorMixer",
        "RandomSequenceContainer",
        "SwitchContainer",
        "BlendContainer",
        "MusicSwitchContainer",
        "MusicPlaylistContainer",
        "MusicSegment",
    }
)
IMPORT_REFLECTED_WRITABLE_PARENT_TYPES_BY_VERSION: Mapping[
    str,
    frozenset[str],
] = {
    "2025.1": frozenset({"PropertyContainer"}),
}
IMPORT_ITEM_REQUIRED_FIELDS: tuple[str, ...] = ()
IMPORT_ITEM_OPTIONAL_FIELDS = (
    "object_path",
    "object_type",
    "audio_file",
    "audio_file_base64",
    "import_language",
    "import_location",
    "originals_subfolder",
    "notes",
    "audio_source_notes",
    "event",
    "dialogue_event",
    "switch_assignment",
    "properties",
    "references",
)
# ``audio.import`` exposes an Event string, but the useful postcondition is the
# Action object created below that Event.  Keep both the reflected return fields
# and enum values pinned by Wwise lane even though the reviewed five versions
# currently share the same Action object contract.
_IMPORT_EVENT_ACTION_FIELDS_BY_VERSION: Mapping[str, tuple[str, ...]] = {
    version: (*IDENTITY_RETURN_FIELDS, "ActionType", "Target")
    for version in SUPPORTED_WWISE_VERSION_KEYS
}
_IMPORT_EVENT_ACTION_TYPES_BY_VERSION: Mapping[str, Mapping[str, int]] = {
    version: {
        "Play": 1,
        "Stop": 2,
        "Pause": 7,
        "Resume": 9,
        "Break": 34,
        "Seek": 36,
    }
    for version in SUPPORTED_WWISE_VERSION_KEYS
}
_TYPED_PATH_SEGMENT = re.compile(r"^<[^<>]+>(.+)$")

FORBIDDEN_MODEL_AUTHORED_COMMAND_FIELDS: Mapping[str, frozenset[str]] = {
    "ak.wwise.cli.generateSoundbank": frozenset(
        {
            "custom-global-closing-cmd",
            "custom-global-opening-cmd",
            "custom-post-gen-cmd",
            "custom-pre-gen-cmd",
        }
    ),
    "ak.wwise.cli.tabDelimitedImport": frozenset(
        {
            "custom-global-closing-cmd",
            "custom-global-opening-cmd",
        }
    ),
}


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


_AUDIO_FILE_BASE64_VERBATIM_CONTRACT: Mapping[str, Any] = {
    "contract": "waapi-skill.audio-file-base64-verbatim/v1",
    "opaque_segment": "characters_after_first_vertical_bar",
    "caller_provided_complete_value": "copy_character_for_character",
    "forbidden_transformations": [
        "reconstruct",
        "re-encode",
        "repair",
        "truncate",
        "splice",
    ],
    "on_unreliable_preservation": "stop_before_preview",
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

_IMPORT_EVENT_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["path"],
    "optional": ["action"],
    "additionalProperties": False,
    "properties": {
        "path": {"type": "string", "pattern": r"^\\Events\\"},
        "action": {
            "type": "string",
            "enum": ["Play", "Stop", "Pause", "Resume", "Break", "Seek"],
        },
    },
}
_AUDIO_IMPORT_OBJECT_TYPE_TOKEN_DESCRIPTION = (
    "Exact Wwise audio.import objectType wire token. Natural mappings: "
    "Sound SFX / SFX 声音 -> Sound SFX (do not shorten an explicitly requested "
    "Sound SFX to Sound); Random Container / 随机容器 -> "
    "RandomSequenceContainer (never RandomContainer). These spellings are "
    "request-shape guidance; RandomContainer and SequenceContainer remain "
    "distinct and are not semantic aliases."
)
_AUDIO_IMPORT_OBJECT_TYPE_TOKEN_SCHEMA: Mapping[str, Any] = {
    "type": "string",
    "minLength": 1,
    "maxLength": 128,
    "description": _AUDIO_IMPORT_OBJECT_TYPE_TOKEN_DESCRIPTION,
}
_AUDIO_IMPORT_SWITCH_ASSIGNMENT_DESCRIPTION = (
    "One exact Switch/State value name under the actual container group, or "
    "a closed bound group identity with an optional exact value name. Group-only "
    "associates that existing group with the imported SwitchContainer; earlier "
    "typed container declarations supply the group for their direct children. "
    "Gateway owns directive construction, metadata, group and full pair readback. Supports "
    "create/reuse/replace and localized owner/media reuse with groups below "
    "Default Work Unit, including VirtualFolders. Replacement removes old-owner "
    "pairs and verifies the requested new-owner pairs; an explicit whole-container "
    "replacement may replace its occupied group. Native directive grammar, "
    "object paths and GUIDs are not caller inputs."
)
_AUDIO_IMPORT_SWITCH_ASSIGNMENT_SCHEMA: Mapping[str, Any] = {
    "oneOf": [
        {"type": "string", "minLength": 1, "maxLength": 16 * 1024},
        {"type": "object", "additionalProperties": False, "required": ["group"],
         "properties": {"group": IDENTITY_ARGUMENT_SCHEMA, "value": {"type": "string", "minLength": 1, "maxLength": 255}}},
    ],
    "description": _AUDIO_IMPORT_SWITCH_ASSIGNMENT_DESCRIPTION,
}
_IMPORT_COMMON_ARGUMENT_PROPERTIES: Mapping[str, Any] = {
    "object_path": {"type": "string", "minLength": 1},
    "object_type": _AUDIO_IMPORT_OBJECT_TYPE_TOKEN_SCHEMA,
    "audio_file": {"type": "string", "absoluteRegularFile": True},
    "audio_file_base64": {
        "type": "string",
        "minLength": 17,
        "maxLength": 256 * 1024,
        "description": (
            "A relative .wav path below Project Originals, a vertical bar, and "
            "canonical RIFF/WAVE base64 data. Treat caller-provided inline data "
            "as opaque: copy the complete value character-for-character and "
            "stop before preview if exact preservation is uncertain."
        ),
        "verbatim_contract": _AUDIO_FILE_BASE64_VERBATIM_CONTRACT,
    },
    "import_language": {"type": "string", "minLength": 1},
    "import_location": IDENTITY_ARGUMENT_SCHEMA,
    "originals_subfolder": {
        "type": "string",
        "description": (
            "Optional relative Originals destination supplied explicitly by "
            "the user. Copy an exact requested value; otherwise omit this "
            "field. Never infer it from the source directory, media category, "
            "object path, or examples."
        ),
    },
    "notes": {"type": "string"},
    "audio_source_notes": {"type": "string"},
    "event": _IMPORT_EVENT_ARGUMENT_SCHEMA,
    "dialogue_event": {
        "type": "object", "additionalProperties": False, "required": ["path"],
        "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 4096},
            "existing_id": {"type":"string", "description":"Gateway-bound exact existing DialogueEvent GUID; omitted for new Event creation."},
            "conditions": {"type":"array", "minItems":1, "maxItems":32, "items":{
                "type":"object", "additionalProperties":False, "required":["group","value"],
                "properties":{"group":IDENTITY_ARGUMENT_SCHEMA, "value":{"oneOf":[IDENTITY_ARGUMENT_SCHEMA, {"const":"*"}]}}}},
            "probability":{"type":"number","minimum":0,"maximum":100},
            "weight":{"type":"number","minimum":0,"maximum":100}},
        "description": "Gateway-derived DialogueEvent path from either a bound existing Event handle or a Dynamic Dialogue parent and exact new name; name/path alone requests Event creation or identity reuse, not a decision-path association. Optional ordered bound group/value or wildcard conditions request an association; Probability/Weight require that path. Entry owner/AudioNode and supplied numeric values are checked; exact decision-path sequence is not read back. Existing Events require useExisting; replace the Sound first without that directive, then bind the resulting Sound for a separately previewed existing-Event update.",
    },
    "switch_assignment": _AUDIO_IMPORT_SWITCH_ASSIGNMENT_SCHEMA,
    "properties": {
        "type": "array",
        "maxItems": 64,
        "items": _OBJECT_PROPERTY_ARGUMENT_SCHEMA,
    },
    "references": {
        "type": "array",
        "maxItems": 64,
        "items": _OBJECT_REFERENCE_ARGUMENT_SCHEMA,
    },
}
_IMPORT_DEFAULT_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": [],
    "optional": list(_IMPORT_COMMON_ARGUMENT_PROPERTIES),
    "additionalProperties": False,
    "properties": dict(_IMPORT_COMMON_ARGUMENT_PROPERTIES),
    "description": (
        "For a multi-row batch, put each supported fixed field and each property/"
        "reference here once when the user explicitly states it as the batch/default/"
        "common baseline (including natural wording such as 默认/统一/共同), with "
        "exceptional rows carrying exact overrides, or when the same effective value "
        "applies to every row. A value merely repeated by a subset without baseline "
        "intent stays in those rows; keep imports[] to row-specific fields and exact "
        "overrides so the request stays compact."
    ),
}
_IMPORT_OPERATION_DESCRIPTION = (
    "Batch mode at $.arguments.import_operation. Map meaning rather than "
    "requiring literal tokens: createNew creates objects; useExisting must "
    "preserve the existing object's identity while updating its media and may "
    "also create missing rows. Use replaceExisting only when the user authorizes "
    "replacing the object, not merely its media. When mode is unstated, omission "
    "means createNew. Never place it inside an imports[] row or TSV."
)
_IMPORT_OPERATION_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "string",
    "enum": ["createNew", "useExisting", "replaceExisting"],
    "default": "createNew",
    "description": _IMPORT_OPERATION_DESCRIPTION,
}
_IMPORT_OPERATION_INTENT_CONTRACT: Mapping[str, Any] = {
    "contract": "waapi-skill.import-operation-intent/v1",
    "path": "$.arguments.import_operation",
    "matching": "semantic_user_intent_not_literal_token",
    "required_when_user_intent_is_explicit": True,
    "omission_value_when_user_intent_is_unstated": "createNew",
    "explicit_intent_values": [
        {
            "intent": "create_or_new",
            "semantic_examples": [
                "create",
                "new",
                "createNew",
                "新建",
                "创建",
            ],
            "value": "createNew",
        },
        {
            "intent": "reuse_existing",
            "semantic_examples": [
                "reuse",
                "use existing",
                "useExisting",
                "使用现有",
                "复用",
            ],
            "value": "useExisting",
        },
        {
            "intent": "replace_existing",
            "semantic_examples": [
                "replace",
                "replace existing",
                "replaceExisting",
                "替换",
                "覆盖现有",
            ],
            "value": "replaceExisting",
        },
    ],
}
_LIVE_METADATA_DEPENDENCY_CLOSURE_CONTRACT: Mapping[str, Any] = {
    "contract": "waapi-skill.live-metadata-dependency-closure/v1",
    "selection": {
        "source": "current_operation_request",
        "kinds": ["property", "reference"],
        "selected_fields_only": True,
    },
    "metadata_source": {
        "command": "metadata discover",
        "authority": "live-waapi",
        "same_result_required": True,
        "candidate_collections": [
            "$.agent_result.candidates",
            "$.agent_result.dependency_candidates",
        ],
        "requirements_field": "dependency_requirements",
        "unresolved_dependencies_path": (
            "$.agent_result.unresolved_dependencies"
        ),
    },
    "traversal": {
        "recursive": True,
        "dependency_identity": "exact_returned_property_name",
    },
    "materialization": {
        "ordinary_dependencies": {
            "owner": "request",
            "required_values_count": 1,
            "kind": "property",
            "copy_name_from": "dependency_requirements[].property",
            "copy_value_from": (
                "dependency_requirements[].required_values[0]"
            ),
            "scope": {
                "inherit_selected_owner_scope": True,
                "defaults": "$.arguments.defaults.properties",
                "row": (
                    "$.arguments.imports[owner_row_index].properties"
                ),
            },
        },
        "supported_reference_activation": {
            "owner": "gateway",
            "supported_shape": {
                "dependency_type": "override",
                "action": "Enable",
                "context": "Self",
                "property_type": ["bool", "boolean"],
                "required_value": True,
            },
            "request_forms": {
                "omitted": "accepted_and_derived_before_dispatch",
                "explicit_required_value": "accepted_and_deduplicated",
                "explicit_conflict": "rejected",
            },
            "conditional_property_shape": {
                "dependency_type": "property", "action": "Enable", "context": "Self",
                "conditions": "one restriction enum containing one exact Boolean value",
                "unknown_or_ambiguous_conditions": "rejected",
            },
            "closure": {"maximum_depth": 8, "maximum_fields": 16,
                        "duplicates": "deduplicated", "cycles_or_conflicts": "rejected"},
            "scope": "same_object_as_reference",
        },
    },
    "failure_policy": {
        "phase": "before_preview",
        "action": "stop",
        "conditions": [
            "required_values_missing",
            "required_values_multiple",
            "dependency_candidate_missing",
            "dependency_unresolved",
        ],
        "guessing_allowed": False,
    },
}
_AUDIO_IMPORT_REQUEST_COMPOSITION_CONTRACT: Mapping[str, Any] = {
    "contract": "waapi-skill.audio-import-request-composition/v1",
    "shared_values": {
        "placement": "$.arguments.defaults",
        "occurrences": "once",
        "promotion_conditions": [
            {
                "kind": "explicit_batch_baseline",
                "source": "explicit_user_semantics",
                "matching": "semantic_intent_not_literal_token",
                "semantic_examples": [
                    "default",
                    "common",
                    "默认",
                    "统一",
                    "共同",
                ],
                "row_overrides": {
                    "allowed": True,
                    "fixed_fields_match": "field_name",
                    "properties_references_match": "exact_name",
                },
            },
            {
                "kind": "identical_effective_value",
                "coverage": "all_import_rows",
                "applies_identically_to_every_import_row": True,
                "row_overrides": {"allowed": False},
            },
        ],
        "subset_shared_without_explicit_baseline": (
            "keep_in_each_applicable_import_row"
        ),
        "defaults_scope": {
            "applies_to": "every_imports_row",
            "object_type_filtering": False,
            "mixed_structure_and_sound_rows": {
                "sound_only_fields": [
                    "import_language",
                    "properties",
                    "references",
                    "event",
                ],
                "placement": "keep_on_each_applicable_sound_row",
                "defaults_placement": "forbidden",
            },
            "rule": (
                "defaults has no object-type filter and affects every imports "
                "row; when structure-only and Sound rows are mixed, keep "
                "import_language, properties, references, and event on each "
                "applicable Sound row instead of defaults"
            ),
        },
        "fixed_fields": [
            name
            for name in _IMPORT_COMMON_ARGUMENT_PROPERTIES
            if name not in {"properties", "references"}
        ],
        "named_fields": ["properties", "references"],
        "imports_row_policy": "row_specific_fields_and_exact_overrides_only",
        "named_override_key": "name",
    },
    "metadata_dependency_closure": (
        _LIVE_METADATA_DEPENDENCY_CLOSURE_CONTRACT
    ),
    "import_operation": _IMPORT_OPERATION_INTENT_CONTRACT,
}

_SOUNDBANK_GENERATE_ITEM_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["name", "artifact_expectation"],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "temporary": {"type": "boolean"},
        "artifact_expectation": {
            "type": "string",
            "enum": ["nonlocalized", "localized", "mixed"],
            "description": (
                "Expected artifact layout for this SoundBank. nonlocalized means "
                "only the root non-localized/SFX Bank artifact; localized means "
                "per-language artifacts; mixed means both root and per-language "
                "artifacts. Language selection is a batch-level explicit or native-default choice."
            ),
        },
        "events": {"type": "array", "minItems": 0, "maxItems": 256, "items": IDENTITY_ARGUMENT_SCHEMA},
        "aux_busses": {"type": "array", "minItems": 0, "maxItems": 256, "items": IDENTITY_ARGUMENT_SCHEMA},
        "inclusions": {
            "type": "array",
            "minItems": 0,
            "maxItems": 3,
            "uniqueItems": True,
            "items": {"type": "string", "enum": ["event", "structure", "media"]},
        },
        "rebuild": {
            "type": "boolean",
            "default": False,
            "description": (
                "Per-SoundBank rebuild control. Preserve an explicitly supplied "
                "value on each row; rebuild_soundbanks is a separate batch-level "
                "control and never replaces this field."
            ),
        },
    },
}

_IMPORT_AUTO_CHECK_OUT_SCHEMA: Mapping[str, Any] = {
    "type": "boolean",
    "default": False,
    "supported_versions": list(AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS),
    "description": (
        "Ask Wwise to check out affected source-control files before import. "
        "Omission defaults to false; explicit use is accepted only in Wwise 2023.1-2025.1."
    ),
}


_LUA_SOURCE_AUTHORITY_SCHEMA: Mapping[str, Any] = {
    "const": LUA_SOURCE_AUTHORITY,
    "description": (
        "Caller assertion that the current user message supplied the exact file "
        "path or complete inline Lua verbatim; the runtime cannot independently "
        "prove provenance. Agents must not synthesize, repair, or wrap Lua and "
        "must not use this lane as a fallback."
    ),
}
_LUA_WA_ARGS_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "maxProperties": MAX_LUA_WA_ARGS_KEYS,
    "maximumBytes": MAX_LUA_WA_ARGS_BYTES,
    "x-keyMaximumBytes": 128,
    "description": (
        f"Strict JSON data passed to wa_args, capped at {MAX_LUA_WA_ARGS_BYTES} "
        "bytes. Packaged Lua source/loader fields are reserved."
    ),
}
_LUA_FILE_SCHEMA: Mapping[str, Any] = {
    "type": "string",
    "absoluteRegularFile": True,
    "pattern": r"(?i)\.lua$",
    "maximumBytes": MAX_LUA_SOURCE_BYTES,
}


def _ui_command_descriptor_contract() -> Mapping[str, Any]:
    """Return the closed item shape shared by register and unregister."""

    start_mode = {
        "type": "string",
        "enum": sorted(UI_COMMAND_START_MODES),
    }
    token_array = {
        "type": "array",
        "maxItems": UI_COMMAND_MAX_ARGUMENT_TOKENS,
        "items": {
            "type": "string",
            "maxLength": UI_COMMAND_MAX_ARGUMENT_TOKEN_CHARS,
        },
    }
    menu_path = {
        "type": "array",
        "minItems": 1,
        "maxItems": UI_COMMAND_MAX_MENU_SEGMENTS,
        "items": {
            "type": "string",
            "minLength": 1,
            "maxLength": UI_COMMAND_MAX_MENU_SEGMENT_CHARS,
            "pattern": r"^[^/\\]+$",
        },
    }
    object_types = {
        "type": "array",
        "maxItems": UI_COMMAND_MAX_OBJECT_TYPES,
        "uniqueItems": True,
        "caseInsensitiveUniqueItems": True,
        "items": {
            "type": "string",
            "minLength": 1,
            "maxLength": UI_COMMAND_MAX_OBJECT_TYPE_CHARS,
            "pattern": r"^[^,]+$",
        },
    }
    handler = {
        "type": "object",
        "discriminator": {"propertyName": "kind"},
        "oneOf": [
            _object_contract(
                ("kind",),
                {"kind": {"const": "notification"}},
            ),
            _object_contract(
                ("kind", "program_path"),
                {
                    "kind": {"const": "program"},
                    "program_path": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                        "absoluteRegularFile": True,
                        "executable": True,
                    },
                    "argument_tokens": {
                        **token_array,
                        "maxItems": 0,
                    },
                    "redirect_outputs": {"type": "boolean"},
                    "start_mode": start_mode,
                    "working_directory": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                        "absoluteDirectory": True,
                    },
                },
                optional=(
                    "argument_tokens",
                    "redirect_outputs",
                    "start_mode",
                    "working_directory",
                ),
            ),
            {
                **_object_contract(
                    ("kind", "lua_script_path"),
                    {
                        "kind": {"const": "lua_script"},
                        "lua_script_path": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                            "absoluteRegularFile": True,
                        },
                        "argument_tokens": token_array,
                        "lua_module_directories": {
                            "type": "array",
                            "maxItems": UI_COMMAND_MAX_LUA_MODULE_DIRECTORIES,
                            "uniqueItems": True,
                            "caseInsensitiveUniqueItems": True,
                            "items": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                                "absoluteDirectory": True,
                            },
                        },
                        "lua_selected_return": {
                            "type": "array",
                            "maxItems": UI_COMMAND_MAX_LUA_RETURN_FIELDS,
                            "uniqueItems": True,
                            "caseInsensitiveUniqueItems": True,
                            "items": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": UI_COMMAND_MAX_LUA_RETURN_CHARS,
                            },
                        },
                        "start_mode": start_mode,
                        "working_directory": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": UI_COMMAND_MAX_PATH_CHARS,
                            "absoluteDirectory": True,
                        },
                    },
                    optional=(
                        "argument_tokens",
                        "lua_module_directories",
                        "lua_selected_return",
                        "start_mode",
                        "working_directory",
                    ),
                ),
                "supported_versions": sorted(UI_COMMAND_LUA_VERSIONS),
            },
        ],
    }
    return _object_contract(
        ("id", "display_name", "handler"),
        {
            "id": {
                "type": "string",
                "minLength": 1,
                "maxLength": UI_COMMAND_MAX_ID_CHARS,
            },
            "display_name": {
                "type": "string",
                "minLength": 1,
                "maxLength": UI_COMMAND_MAX_DISPLAY_NAME_CHARS,
            },
            "handler": handler,
            "context_menu": _object_contract(
                (),
                {
                    "base_path": {**menu_path, "minItems": 0},
                    "enabled_for": object_types,
                    "visible_for": object_types,
                },
                optional=("base_path", "enabled_for", "visible_for"),
            ),
            "default_shortcut": {
                "type": "string",
                "maxLength": UI_COMMAND_MAX_DEFAULT_SHORTCUT_CHARS,
            },
            "main_menu": _object_contract(
                ("base_path",),
                {"base_path": menu_path},
            ),
        },
        optional=("context_menu", "default_shortcut", "main_menu"),
    )


def _ui_command_source_authority_condition() -> Mapping[str, Any]:
    """Require the fixed assertion when any descriptor names a local path."""

    return {
        "if": {
            "properties": {
                "commands": {
                    "contains": {
                        "properties": {
                            "handler": {
                                "properties": {
                                    "kind": {
                                        "enum": ["program", "lua_script"]
                                    }
                                },
                                "required": ["kind"],
                            }
                        },
                        "required": ["handler"],
                    }
                }
            },
            "required": ["commands"],
        },
        "then": {"required": ["source_authority"]},
    }


@dataclass(frozen=True, slots=True)
class OperationInputModeLane:
    """One explicit normal model-input choice for an operation/version lane.

    Lanes intentionally remain a sequence until validation.  A mapping would
    silently discard duplicate operation/version declarations before the
    Registry could reject them.
    """

    operation: str
    version: str
    input_mode: str


@dataclass(frozen=True, slots=True)
class OperationSpec:
    name: str
    uri: str
    family: str
    summary: str
    required_arguments: tuple[str, ...]
    optional_arguments: tuple[str, ...] = ()
    argument_contract: Mapping[str, Any] = field(default_factory=dict)
    identity_arguments: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    implemented: bool = True
    boundary: str | None = None
    supported_versions: tuple[str, ...] = SUPPORTED_WWISE_VERSION_KEYS
    selection_guidance: Mapping[str, Any] = field(default_factory=dict)
    parent_child_contract: Mapping[str, frozenset[str]] = field(
        default_factory=dict
    )
    file_read_policy: str | None = None
    next_step: str | None = None
    preview_owns: tuple[str, ...] = ()

    def as_compact_dict(self) -> dict[str, Any]:
        """Return the stable public inventory row without nested schemas."""

        return {
            "name": self.name,
            "uri": self.uri,
            "family": self.family,
            "summary": self.summary,
            "implemented": self.implemented,
            "boundary": self.boundary,
            "supported_versions": list(self.supported_versions),
            "required_arguments": list(self.required_arguments),
            "optional_arguments": list(self.optional_arguments),
        }

    def as_dict(self, *, version: str | None = None) -> dict[str, Any]:
        result = {
            "name": self.name,
            "uri": self.uri,
            "family": self.family,
            "summary": self.summary,
            "request_contract": OPERATION_REQUEST_CONTRACT,
            "required_arguments": list(self.required_arguments),
            "optional_arguments": list(self.optional_arguments),
            "additional_properties": False,
            "implemented": self.implemented,
            "boundary": self.boundary,
            "supported_versions": list(self.supported_versions),
            "argument_contract": _operation_argument_contract(
                self.name,
                self.argument_contract,
                version=version,
            ),
            "constraints": list(self.constraints),
        }
        if version is not None and version in self.supported_versions:
            result["input_mode"] = operation_input_mode(self.name, version)
        elif version is None:
            result["input_modes_by_version"] = operation_input_modes_by_version(
                self.name
            )
        if self.file_read_policy is not None:
            result["file_read_policy"] = self.file_read_policy
        if self.next_step is not None:
            result["next_step"] = self.next_step
        if self.preview_owns:
            result["preview_owns"] = list(self.preview_owns)
        if self.selection_guidance:
            result["selection_guidance"] = _json_mapping(self.selection_guidance)
        if self.parent_child_contract:
            result["parent_child_contract"] = {
                parent_type: sorted(child_types)
                for parent_type, child_types in sorted(
                    self.parent_child_contract.items()
                )
            }
        if self.identity_arguments:
            result["identity_contract"] = {
                "one_of": [
                    "id",
                    "path",
                    "exact-type-name",
                    "direct-child",
                    "scoped-name",
                ],
                "argument_fields": list(self.identity_arguments),
                "runtime_live_resolution_required": True,
                "exact_selector_goes_directly_to_preview": True,
                "separate_query_object_required": False,
                "separate_query_object_rule": (
                    "Do not query merely to translate an already exact id, "
                    "complete path, exact-type-name, direct-child, or "
                    "scoped-name selector; preview performs live resolution, "
                    "uniqueness, type, and parent checks. Query first only "
                    "when the user's target cannot yet be expressed by one "
                    "closed selector."
                ),
                "caller_rows_allowed": False,
            }
        return result


@dataclass(frozen=True, slots=True)
class PreparedOperation:
    request: OperationRequest
    semantic_preview: SemanticPreview
    resolved_roles: Mapping[str, Any]
    preflight_reads: tuple[Mapping[str, Any], ...]
    pre_state: Mapping[str, Any]
    verification_plan: Mapping[str, Any]
    cleanup: Mapping[str, Any]
    warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract": PREPARED_OPERATION_CONTRACT,
            "request": self.request.as_dict(),
            "operation": self.request.operation,
            "version": self.request.version,
            "dispatch": self.semantic_preview.dispatch_payload(),
            "semantic_preview": self.semantic_preview.as_dict(),
            "resolved_roles": {key: _json_mapping(value) for key, value in self.resolved_roles.items()},
            "preflight_reads": [_json_mapping(item) for item in self.preflight_reads],
            "pre_state": _json_mapping(self.pre_state),
            "verification_plan": _json_mapping(self.verification_plan),
            "cleanup": _json_mapping(self.cleanup),
            "warnings": list(self.warnings),
            "raw_dispatch_allowed": False,
        }


MAX_OBJECT_SET_BATCH_CHECK_READS = 512
MAX_OBJECT_SET_BATCH_CHECK_MESSAGE_CHARS = 1024

# Positive contract for dedicated operations whose adapters bind paths on the
# gateway machine. Generic ``waapi.call`` locality is derived separately from
# its versioned ``isolated_transaction`` execution route. Conditional UI
# descriptor paths and ``object.set`` import branches remain request-shaped and
# are classified by the locality module.
LOCAL_FILESYSTEM_OPERATION_ROLES: Mapping[str, tuple[str, ...]] = {
    "audio.import": (
        "arguments.imports[].audio_file",
        "live_project_files",
    ),
    "audio.importTabDelimited": (
        "arguments.import_file",
        "tab_file_audio_sources",
        "live_project_files",
    ),
    "lua.executeCliFile": (
        "arguments.io_root",
        "arguments.script_file",
    ),
    "lua.executeCoreFile": (
        "arguments.io_root",
        "arguments.script_file",
    ),
    "lua.executeCoreInline": ("arguments.io_root",),
    "soundbank.convertExternalSources": (
        "arguments.io_root",
        "arguments.sources[].input",
        "arguments.sources[].output",
    ),
    "soundbank.generate": (
        "arguments.io_root",
        "generated_artifacts",
        "live_project_path",
    ),
    "soundbank.processDefinitionFiles": (
        "arguments.files[]",
        "arguments.io_root",
        "live_project_path",
    ),
}
CONDITIONAL_LOCAL_FILESYSTEM_OPERATIONS = frozenset(
    {
        "object.set",
        "ui.commands.execute",
        "ui.commands.register",
        "ui.commands.unregister",
    }
)
DYNAMIC_LOCAL_FILESYSTEM_OPERATIONS = frozenset({"waapi.call"})
NO_LOCAL_FILESYSTEM_OPERATIONS = frozenset(
    {
        "debug.restartWaapiServers",
        "debug.setAsserts",
        "debug.setAutomationMode",
        "debug.testAssert",
        "debug.testCrash",
        "object.copy",
        "object.create",
        "object.createPlugin",
        "object.delete",
        "object.move",
        "object.setLinked",
        "object.setName",
        "object.setNotes",
        "object.setProperty",
        "object.setRTPC",
        "object.setReference",
        "soundbank.setInclusions",
        "switchContainer.addAssignment",
        "switchContainer.removeAssignment",
        "ui.captureScreen",
        "waapi.undoGroup",
    }
)


OPERATION_SPECS: Mapping[str, OperationSpec] = {
    "waapi.undoGroup": OperationSpec(
        "waapi.undoGroup",
        UNDO_BEGIN_GROUP_URI,
        "same-connection-compound",
        "Execute 1-32 reviewed project mutations inside one same-session Wwise Undo Group.",
        ("display_name", "calls"),
        ("failure_cancellation",),
        argument_contract=_object_contract(
            ("display_name", "calls"),
            {
                "display_name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH,
                },
                "failure_cancellation": {"type": "string", "enum": ["undo-changes", "preserve-changes", "native-default"]},
                "calls": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": UNDO_GROUP_MAX_CALLS,
                    "items": _object_contract(
                        ("schema_digest", "request"),
                        {
                            "schema_digest": {"type": "string", "pattern": r"^[0-9a-f]{64}$"},
                            "request": {"type": "object"},
                        },
                    ),
                },
            },
            optional=("failure_cancellation",),
        ),
        constraints=(
            "beginGroup, every inner mutation, and endGroup execute on one existing WAAPI client",
            "inner calls are selected from an immutable version-specific project-mutation allowlist",
            "inner failure triggers same-connection cancelGroup; cancellation is not rollback verification",
            "begin/end/cancel uncertainty is terminal and never retried automatically",
        ),
        selection_guidance=_selection_guidance(
            use_when=(
                "The user explicitly wants several heterogeneous allowlisted mutations to appear as one Wwise Undo step.",
            ),
            avoid_when=(
                "One dedicated semantic operation already covers the complete batch and provides stronger operation-specific verification.",
                "The Agent is grouping unrelated changes without an explicit one-Undo-step intent.",
            ),
            choose_instead=(
                (
                    "the matching dedicated batch operation",
                    "one operation owns the complete requested outcome",
                ),
                (
                    "separate ordered transactions",
                    "the user requests several outcomes but not one Wwise Undo step",
                ),
            ),
        ),
    ),
    "waapi.call": OperationSpec(
        "waapi.call",
        "manifest://waapi.call",
        "public-execution-contract",
        "Execute one manifest-registered guarded function without model-authored code.",
        ("api",),
        ("args", "options", "io_root", "result_projection", "layout_binding", "model_binding", "source_control_binding", "provider_profile_binding", "history_binding"),
        argument_contract=_object_contract(
            ("api",),
            {
                "api": {
                    "type": "string",
                    "pattern": r"^ak\.",
                    "description": (
                        "Reflected WAAPI URI at $.arguments.api; sibling of args, "
                        "options, and io_root."
                    ),
                },
                "args": {
                    "type": "object",
                    "description": (
                        "Only the reflected API arguments at $.arguments.args; "
                        "never place io_root or operation-envelope fields here."
                    ),
                },
                "options": {
                    "type": "object",
                    "description": (
                        "Reflected API options at $.arguments.options; use an empty "
                        "object when the request needs no options."
                    ),
                },
                "io_root": {
                    "type": "string",
                    "minLength": 1,
                    "description": (
                        "Absolute isolated I/O root at $.arguments.io_root; it is a "
                        "sibling of api, args, and options and must never be nested "
                        "inside args."
                    ),
                },
                "source_control_binding": {"type": "object", "description": "Gateway-owned exact object-to-file scope proof; never forwarded."},
                "history_binding": {"type": "object", "description": "Gateway-owned latest-history scoped expectation proof; never forwarded."},
                "provider_profile_binding": {"type": "object", "description": "Gateway-owned protected provider profile recipe; native values resolve only during dispatch."},
                "model_binding": {"type": "object", "description": "Gateway-owned Authoring resource and declaration proof."},
                "layout_binding": {"type": "object", "description": "Gateway-owned scoped Authoring layout identity proof; never forwarded."},
                "result_projection": {
                    "type": "object",
                    "description": (
                        "Gateway-owned bounded result projection for the exact "
                        "closed business route; never forwarded to WAAPI."
                    ),
                },
            },
            optional=("args", "options", "io_root", "result_projection", "layout_binding", "model_binding", "source_control_binding", "provider_profile_binding", "history_binding"),
        ),
        constraints=(
            "api must be reflected by the requested Wwise version",
            "api must resolve to transaction, managed_transaction, or isolated_transaction",
            "args/options must pass the packaged reflected schema",
            "isolated transactions audit absolute paths and confine explicit writes under io_root",
            "execution is bound to immutable preview authorization",
        ),
    ),
    "audio.import": OperationSpec(
        "audio.import",
        "ak.wwise.core.audio.import",
        "import",
        "Import media or object structure with validated properties/references and a closed createNew/useExisting/replaceExisting policy.",
        ("imports",),
        (
            "defaults",
            "import_operation",
            "auto_add_to_source_control",
            "auto_check_out_to_source_control",
        ),
        argument_contract={
            **_object_contract(
                ("imports",),
                {
                    "imports": {
                        "type": "array",
                        "minItems": 1,
                        "items": _object_contract(
                            IMPORT_ITEM_REQUIRED_FIELDS,
                            {
                                **_IMPORT_COMMON_ARGUMENT_PROPERTIES,
                            },
                            optional=IMPORT_ITEM_OPTIONAL_FIELDS,
                        ),
                    },
                    "defaults": _IMPORT_DEFAULT_ARGUMENT_SCHEMA,
                    "import_operation": _IMPORT_OPERATION_ARGUMENT_SCHEMA,
                    "auto_add_to_source_control": {"type": "boolean", "default": False},
                    "auto_check_out_to_source_control": _IMPORT_AUTO_CHECK_OUT_SCHEMA,
                },
                optional=(
                    "defaults",
                    "import_operation",
                    "auto_add_to_source_control",
                    "auto_check_out_to_source_control",
                ),
            ),
            "maximumEffectiveAudioFileBase64EncodedCharacters": (
                MAX_AUDIO_IMPORT_BASE64_ENCODED_CHARS
            ),
            "request_composition_contract": (
                _AUDIO_IMPORT_REQUEST_COMPOSITION_CONTRACT
            ),
        },
        constraints=(
            "all source files and targets are preflighted before the single dispatch",
            "defaults are expanded into sealed per-row values; row properties/references override defaults by exact token",
            "after defaults expansion, the sum of canonical audio_file_base64 strings is limited to 262144 encoded characters",
            "dynamic @ fields are produced only after live object-type and getPropertyInfo validation",
            "each row accepts one regular audio_file, one bounded RIFF/WAVE audio_file_base64, or a typed structure-only import",
            "useExisting preserves an existing target GUID; replaceExisting requires the old GUID to disappear",
            "ordinary localized useExisting preserves the exact Voice and language-scoped Source identities; Gateway-owned typed owner/Source paths and the 2025.1 exact existing Source GUID binding support metadata-proven owner properties/references and regular or bounded inline WAV media, including an absent language Source; AudioSourceNotes uses an explicit Source row, while Notes, Originals placement and new Events retain independent verification; localized Dialogue/Switch directives and explicit row import_location remain outside the closed preparation path",
            "replaceExisting is irreversible; replaced objects and media have no automatic restoration",
            "auto_add_to_source_control is explicit and defaults to false",
            "auto_check_out_to_source_control defaults to false and is accepted only in Wwise 2023.1-2025.1; explicit use on 2021.1/2022.1 fails before connection",
        ),
        selection_guidance=_selection_guidance(
            use_when=(
                "The user describes media, object paths, properties, references, Events, or import defaults directly, for one row or a batch.",
                "Media import is the primary business outcome, including create, reuse, or replace of target objects.",
                "Structure-only rows are part of the same explicit import manifest.",
                "Event or Switch Assignation creation is an explicit side effect of those same imported rows.",
            ),
            avoid_when=(
                "The user already supplied a tab-delimited file or explicitly requested that existing table workflow.",
                "The request is only a new object hierarchy with no media or import-manifest intent.",
                "In Wwise 2023.1 or later, media import is only one subordinate part of a broader atomic mutation of existing objects.",
            ),
            preferred_over=(
                (
                    "audio.importTabDelimited",
                    "the Agent would otherwise have to invent an intermediate TSV, or batch size is the only reason to choose a table",
                ),
                (
                    "object.create",
                    "media import is the primary requested outcome",
                ),
                (
                    "object.set",
                    "the request is only an import rather than a broader existing-object mutation",
                ),
                (
                    "switchContainer.addAssignment",
                    "the Switch Assignation is part of the same media import rather than an independent edit to existing objects",
                ),
            ),
            choose_instead=(
                (
                    "audio.importTabDelimited",
                    "the caller owns an existing TSV or explicitly requests that file-based workflow",
                ),
                (
                    "object.create",
                    "the request is a pure new object tree with no media",
                ),
                (
                    "object.set",
                    "Wwise is 2023.1 or later and the import belongs inside a broader atomic mutation of existing targets",
                ),
            ),
        ),
    ),
    "audio.importTabDelimited": OperationSpec(
        "audio.importTabDelimited",
        "ak.wwise.core.audio.importTabDelimited",
        "import",
        "Import a bounded strict-UTF-8 tab-delimited file with native property/reference, base64, Event, Dialogue Event, and Switch Assignation columns.",
        ("import_file", "import_location", "import_language"),
        (
            "import_operation",
            "auto_add_to_source_control",
            "auto_check_out_to_source_control",
        ),
        argument_contract={
            **_object_contract(
                ("import_file", "import_location", "import_language"),
                {
                    "import_file": {
                        "type": "string",
                        "absoluteRegularFile": True,
                    },
                    "import_location": IDENTITY_ARGUMENT_SCHEMA,
                    "import_language": {"type": "string", "minLength": 1},
                    "import_operation": _IMPORT_OPERATION_ARGUMENT_SCHEMA,
                    "auto_add_to_source_control": {
                        "type": "boolean",
                        "default": False,
                    },
                    "auto_check_out_to_source_control": (
                        _IMPORT_AUTO_CHECK_OUT_SCHEMA
                    ),
                },
                optional=(
                    "import_operation",
                    "auto_add_to_source_control",
                    "auto_check_out_to_source_control",
                ),
            ),
            "import_operation_contract": _IMPORT_OPERATION_INTENT_CONTRACT,
        },
        identity_arguments=("import_location",),
        constraints=(
            "OriginalsSubFolder is a TSV column from Wwise 2023.1 (WG-60834); ordinary audio.import Originals placement remains separate",
            "Switch Assignation binds an exact existing group and optional exact values; group-only descriptors associate a typed SwitchContainer without creating a group or adding a child pair; explicitly typed new direct containers use the same single-import path and full group/pair readback",
            "Existing Dialogue Event paths require useExisting; preserve create/replace intent by first importing the owner without that existing-Event directive, then bind the resulting owner and Event for a separately previewed audio.import useExisting update",
            "TSV Notes verifies target-object notes independently from Audio Source Notes; the exact user table is never rewritten",
            "explicit Sound-owned AudioFileSource media rows support createNew/useExisting/replaceExisting with exact absent-or-selected Source paths across languages; a missing Sound kind is bound by its typed parent or same-table typed owner row; unchanged owners and unplanned Source identities/files are preserved, while an explicitly declared Sound replacement retires the complete sealed child set and rebinds requested Sources; regular or bounded inline WAV media and live metadata-proven Source fields retain independent verification; table bytes are never rewritten",
            "Audio File cells retain their native spelling and bind a hashed local file; relative paths resolve from the table directory, including parent navigation; proven Wine hosts require Windows absolute or table-relative media cells",
            "canonical GUID Object Path cells resolve exact existing identities under the shared typed-TSV target class and root policy before preview; supplied GUID spelling and table bytes remain unchanged, with the same class, parent, language, drift and media verification boundaries",
            "fixed and dynamic native headers are parsed under bounded grammar; importLanguage remains a call argument",
            "the parser hashes the TSV, regular media, and decoded inline base64 before preview",
            "a missing or invalid row rejects the whole request before dispatch",
            "auto_add_to_source_control is explicit and defaults to false",
            "auto_check_out_to_source_control defaults to false and is accepted only in Wwise 2023.1-2025.1; explicit use on 2021.1/2022.1 fails before connection",
        ),
        selection_guidance=_selection_guidance(
            use_when=(
                "The user supplies an existing absolute TSV and asks Wwise Authoring to process it.",
                "The user explicitly requests the native tab-delimited import workflow, replay, or externally maintained import manifest.",
            ),
            avoid_when=(
                "The Agent would need to create a TSV solely to translate natural-language parameters.",
                "The only reason for choosing this operation is that the import contains many rows.",
            ),
            choose_instead=(
                (
                    "audio.import",
                    "the import rows are expressed directly by the user or can be represented directly in the closed request",
                ),
                (
                    "waapi.call",
                    "the user explicitly requests WwiseConsole or CLI tab-delimited import rather than the connected Authoring project",
                ),
            ),
        ),
        file_read_policy="pass_path_without_reading",
        next_step="preview",
        preview_owns=(
            "tsv_parsing",
            "tsv_hash_validation",
            "inline_base64_validation",
            "media_validation",
            "exact_path_conflict_validation",
        ),
    ),
    **operation_object_create.operation_specs(OperationSpec),
    **operation_delete.operation_specs(OperationSpec),
    **operation_object_text.operation_specs(OperationSpec),
    **operation_object_fields.operation_specs(OperationSpec),
    **operation_platform_link.operation_specs(OperationSpec),
    **operation_plugin_creation.operation_specs(OperationSpec),
    **operation_rtpc.operation_specs(OperationSpec),
    "object.set": OperationSpec(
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
    "lua.executeCliFile": OperationSpec(
        "lua.executeCliFile",
        CLI_EXECUTE_LUA_URI,
        "explicit-user-code",
        "Execute one existing user-supplied Lua file through the Wwise CLI endpoint.",
        ("script_file", "io_root", "source_authority"),
        ("wa_args", "watchdog_seconds"),
        argument_contract=_object_contract(
            ("script_file", "io_root", "source_authority"),
            {
                "script_file": _LUA_FILE_SCHEMA,
                "io_root": {
                    "type": "string",
                    "absoluteExistingDirectory": True,
                },
                "source_authority": _LUA_SOURCE_AUTHORITY_SCHEMA,
                "wa_args": _LUA_WA_ARGS_SCHEMA,
                "watchdog_seconds": {
                    "type": "integer",
                    "minimum": 0,
                    "supported_versions": ["2024.1", "2025.1"],
                },
            },
            optional=("wa_args", "watchdog_seconds"),
        ),
        constraints=(
            "script_file must be an existing non-symlink .lua file canonically contained by io_root",
            "the complete file size and SHA-256 are sealed at preview and rechecked before execution",
            "source_authority is a caller assertion, not runtime provenance proof, and may be set only for a path supplied verbatim in the current user message",
            "do-file, lua-path, require, migration, project, and arbitrary loader switches are not exposed",
            "watchdog_seconds is accepted only in Wwise 2024.1-2025.1",
            "Lua side effects are not inferred, confined, rolled back, or retried",
        ),
        supported_versions=("2023.1", "2024.1", "2025.1"),
        selection_guidance=_selection_guidance(
            use_when=(
                "The user explicitly asks for WwiseConsole or CLI execution of an existing Lua file and supplies its exact path.",
            ),
            avoid_when=(
                "The request is for the already connected Authoring project.",
                "The Agent would have to author, repair, wrap, or synthesize Lua.",
            ),
            choose_instead=(
                ("lua.executeCoreFile", "the user wants the existing file executed in connected Authoring"),
                ("lua.executeCoreInline", "Wwise is 2025.1 and the user supplied exact inline Lua rather than a file"),
            ),
        ),
    ),
    "lua.executeCoreFile": OperationSpec(
        "lua.executeCoreFile",
        CORE_EXECUTE_LUA_URI,
        "explicit-user-code",
        "Execute one existing user-supplied Lua file in connected Wwise Authoring.",
        ("script_file", "io_root", "source_authority"),
        ("wa_args",),
        argument_contract=_object_contract(
            ("script_file", "io_root", "source_authority"),
            {
                "script_file": _LUA_FILE_SCHEMA,
                "io_root": {
                    "type": "string",
                    "absoluteExistingDirectory": True,
                },
                "source_authority": _LUA_SOURCE_AUTHORITY_SCHEMA,
                "wa_args": _LUA_WA_ARGS_SCHEMA,
            },
            optional=("wa_args",),
        ),
        constraints=(
            "script_file must be an existing non-symlink .lua file canonically contained by io_root",
            "the complete file size and SHA-256 are sealed at preview and rechecked before execution",
            "source_authority is a caller assertion, not runtime provenance proof, and may be set only for a path supplied verbatim in the current user message",
            "doFiles, luaPaths, requires, and hidden helper source are not exposed",
            "Lua side effects are not inferred, confined, rolled back, or retried",
        ),
        supported_versions=("2023.1", "2024.1", "2025.1"),
        selection_guidance=_selection_guidance(
            use_when=(
                "The user supplies an existing Lua file and wants it executed in the connected Authoring process.",
            ),
            avoid_when=(
                "The user explicitly asks for WwiseConsole or CLI execution.",
                "The Agent would have to author, repair, wrap, or synthesize Lua.",
            ),
            choose_instead=(
                ("lua.executeCliFile", "the user explicitly requests the CLI host"),
                ("lua.executeCoreInline", "Wwise is 2025.1 and the user supplied exact inline Lua rather than a file"),
            ),
        ),
    ),
    "lua.executeCoreInline": OperationSpec(
        "lua.executeCoreInline",
        CORE_EXECUTE_LUA_URI,
        "explicit-user-code",
        "Execute one exact user-supplied inline Lua string in Wwise 2025.1.",
        ("lua_code", "io_root", "source_authority"),
        ("wa_args",),
        argument_contract=_object_contract(
            ("lua_code", "io_root", "source_authority"),
            {
                "lua_code": {
                    "type": "string",
                    "minLength": 1,
                    "maximumBytes": MAX_LUA_SOURCE_BYTES,
                },
                "io_root": {
                    "type": "string",
                    "absoluteExistingDirectory": True,
                },
                "source_authority": _LUA_SOURCE_AUTHORITY_SCHEMA,
                "wa_args": _LUA_WA_ARGS_SCHEMA,
            },
            optional=("wa_args",),
        ),
        constraints=(
            "source_authority is a caller assertion, not runtime provenance proof; lua_code must be copied byte-for-byte from the current user message and is sealed by size and SHA-256",
            "io_root is an explicit isolated transaction context; Lua's implicit side effects are still not claimed confined",
            "the Skill never generates, repairs, wraps, or augments the Lua string",
            "luaScript, doFiles, luaPaths, requires, and hidden helper source are not exposed",
            "Lua side effects are not inferred, confined, rolled back, or retried",
        ),
        supported_versions=("2025.1",),
        selection_guidance=_selection_guidance(
            use_when=(
                "Wwise is 2025.1 and the current user message supplies the exact inline Lua to execute in connected Authoring.",
            ),
            avoid_when=(
                "The user supplied a Lua file path rather than complete inline source.",
                "The Agent would have to author, repair, wrap, or augment the Lua.",
            ),
            choose_instead=(
                ("lua.executeCoreFile", "the user supplied an existing file for connected Authoring"),
                ("lua.executeCliFile", "the user explicitly requests CLI execution of an existing file"),
            ),
        ),
    ),
    "debug.setAsserts": OperationSpec(
        "debug.setAsserts",
        DEBUG_ENABLE_ASSERTS_URI,
        "debug-runtime",
        "Apply one policy-gated process-wide debug-assert ref-count change.",
        ("enable",),
        argument_contract=_object_contract(
            ("enable",),
            {"enable": {"type": "boolean"}},
        ),
        constraints=(
            "the endpoint has no state getter; verification proves only the reflected result schema",
            "Wwise implements a process-wide ref-count, so this operation is never retried or described as idempotent",
        ),
    ),
    "debug.setAutomationMode": OperationSpec(
        "debug.setAutomationMode",
        DEBUG_ENABLE_AUTOMATION_MODE_URI,
        "debug-runtime",
        "Enable or disable Wwise automation mode through an immutable policy-gated preview.",
        ("enable",),
        argument_contract=_object_contract(
            ("enable",),
            {"enable": {"type": "boolean"}},
        ),
        constraints=(
            "automation mode affects process-wide dialog and popup handling",
            "the endpoint has no state getter; verification proves only the reflected result schema",
            "the operation is never retried automatically",
        ),
    ),
    "debug.restartWaapiServers": OperationSpec(
        "debug.restartWaapiServers",
        DEBUG_RESTART_WAAPI_SERVERS_URI,
        "dangerous-host-control",
        "Request a WAAPI server restart and terminate the transaction without reconnecting.",
        (),
        argument_contract=_object_contract((), {}),
        constraints=(
            "the Gateway-owned business route distinguishes this from an ordinary WAAPI call",
            "disconnect is expected; delivery and server restart completion may remain indeterminate",
            "the Wwise process is expected to remain running, but this gateway does not claim lifecycle observation",
            "there is no automatic retry, reconnect, or generic verify phase",
        ),
        supported_versions=("2023.1", "2024.1", "2025.1"),
    ),
    "debug.testAssert": OperationSpec(
        "debug.testAssert",
        DEBUG_TEST_ASSERT_URI,
        "dangerous-host-control",
        "Deliberately trigger Wwise's private test assertion after explicit confirmation.",
        (),
        argument_contract=_object_contract((), {}),
        constraints=(
            "the Gateway-owned business route distinguishes this deliberate failure from an ordinary call",
            "an assertion dialog, assertFailed event, disconnect, or continued process are host-build dependent",
            "there is no automatic retry, cleanup promise, or business-state verification",
        ),
    ),
    "debug.testCrash": OperationSpec(
        "debug.testCrash",
        DEBUG_TEST_CRASH_URI,
        "dangerous-host-control",
        "Deliberately request Wwise process termination after explicit confirmation.",
        (),
        argument_contract=_object_contract((), {}),
        constraints=(
            "the Gateway-owned business route distinguishes this deliberate crash from an ordinary call",
            "disconnect and process termination are expected, but delivery and lifecycle completion may remain indeterminate",
            "there is no automatic retry, reconnect, cleanup promise, or generic verify phase",
        ),
    ),
    "ui.commands.execute": OperationSpec(
        "ui.commands.execute",
        UI_COMMAND_EXECUTE_URI,
        "authoring-ui-command",
        (
            "Execute one explicitly named installed Wwise Authoring UI command ID "
            "such as SaveProject without translating it into a similarly named "
            "native API; Gateway checks fresh inventory."
        ),
        ("command",),
        ("objects", "platforms", "value", "files"),
        argument_contract=_object_contract(
            ("command",),
            {
                "command": {"type": "string", "minLength": 1, "maxLength": 512},
                "objects": {
                    "type": "array",
                    "maxItems": 64,
                    "items": {"type": "string", "maxLength": 1024},
                },
                "platforms": {
                    "type": "array",
                    "maxItems": 16,
                    "items": {"type": "string", "maxLength": 256},
                },
                "value": {
                    "description": "Optional finite JSON scalar forwarded as the command value.",
                },
                "files": {
                    "type": "array",
                    "maxItems": 64,
                    "items": {"type": "string", "absoluteRegularFile": True},
                    "supported_versions": ["2025.1"],
                },
            },
            optional=("objects", "platforms", "value", "files"),
        ),
        constraints=(
            "available only when live getInfo.isCommandLine is false",
            "the command ID must be present in a fresh getCommands result immediately before dispatch",
            "files is available only in Wwise 2025.1 and every file identity/content proof is replayed before dispatch",
            "generic command effects have no business-state readback and are never retried automatically",
        ),
        selection_guidance=_selection_guidance(
            use_when=(
                "The user explicitly asks to execute an installed Wwise UI command or perform GUI command automation.",
                "The user names an installed command ID such as SaveProject, even when a similarly named native WAAPI function exists.",
                "No dedicated semantic operation owns the requested business outcome.",
            ),
            avoid_when=(
                "A dedicated operation can express and verify the requested project change.",
                "The command is being chosen only as a shortcut around a closed semantic boundary.",
            ),
            choose_instead=(
                (
                    "the matching dedicated operation",
                    "the request names a supported import, object, SoundBank, Switch Container, debug, Lua, or capture outcome",
                ),
            ),
            preferred_over=(
                (
                    "request-schema for a similarly named native URI",
                    "the user supplied an installed Wwise UI command ID",
                ),
            ),
        ),
    ),
    "ui.commands.register": OperationSpec(
        "ui.commands.register",
        UI_COMMAND_REGISTER_URI,
        "authoring-ui-command",
        "Register bounded Wwise Authoring UI commands from closed descriptors and verify their IDs appear.",
        ("commands",),
        ("source_authority",),
        argument_contract={
            **_object_contract(
                ("commands",),
                {
                    "commands": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": UI_COMMAND_MAX_COMMANDS,
                        "caseInsensitiveUniqueBy": "$.id",
                        "items": _ui_command_descriptor_contract(),
                    },
                    "source_authority": {
                        "const": UI_COMMAND_SOURCE_AUTHORITY,
                        "description": (
                            "Required only for exact existing program or Lua paths supplied "
                            "verbatim by the user."
                        ),
                    },
                },
                optional=("source_authority",),
            ),
            "allOf": [_ui_command_source_authority_condition()],
        },
        constraints=(
            "available only when live getInfo.isCommandLine is false",
            "host platform is derived only from live getInfo.platform; callers cannot supply it",
            "x64 and win32 map to Windows, macosx maps to macOS, and every other platform fails closed",
            "all command IDs must be absent immediately before dispatch and present after dispatch",
            "external program/Lua paths are immutable proven local paths; the Skill never authors source code",
            "generic Program descriptors name one final proved executable and require empty argument_tokens",
        ),
    ),
    "ui.commands.unregister": OperationSpec(
        "ui.commands.unregister",
        UI_COMMAND_UNREGISTER_URI,
        "authoring-ui-command",
        "Unregister command IDs from closed descriptor evidence or an explicitly acknowledged ID list; both standalone forms have unknown ownership and no inferred inverse.",
        (),
        ("commands", "source_authority", "command_ids", "acknowledgement"),
        argument_contract={
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "commands": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": UI_COMMAND_MAX_COMMANDS,
                    "caseInsensitiveUniqueBy": "$.id",
                    "items": _ui_command_descriptor_contract(),
                },
                "source_authority": {"const": UI_COMMAND_SOURCE_AUTHORITY},
                "command_ids": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": UI_COMMAND_MAX_COMMANDS,
                    "uniqueItems": True,
                    "caseInsensitiveUniqueItems": True,
                    "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": UI_COMMAND_MAX_ID_CHARS,
                    },
                },
                "acknowledgement": {
                    "const": UNREGISTER_EXISTING_ACKNOWLEDGEMENT,
                },
            },
            "oneOf": [
                {
                    "required": ["commands"],
                    "forbidden": ["command_ids", "acknowledgement"],
                },
                {
                    "required": ["command_ids", "acknowledgement"],
                    "forbidden": ["commands", "source_authority"],
                },
            ],
            "allOf": [_ui_command_source_authority_condition()],
        },
        constraints=(
            "available only when live getInfo.isCommandLine is false",
            "descriptor-backed mode uses a live-derived host platform and sealed definitions only to derive the requested IDs; it proves neither ownership nor a matching live definition",
            "existing-ID mode requires an exact irreversibility acknowledgement because getCommands exposes no definitions or ownership",
            "all command IDs must be present immediately before dispatch and absent after dispatch",
            "neither standalone mode carries inverse registration cleanup; reversible cleanup is bound to a previously successful register transaction",
        ),
    ),
    "ui.captureScreen": OperationSpec(
        "ui.captureScreen",
        "ak.wwise.ui.captureScreen",
        "ui",
        "Capture the whole Wwise UI or one named view through a stable five-version request.",
        (),
        ("view_name", "view_channel", "rect"),
        argument_contract=_object_contract(
            (),
            {
                "view_name": {"type": "string", "minLength": 1},
                "view_channel": {"type": "integer", "minimum": 1, "maximum": 4},
                "rect": _object_contract(
                    ("x", "y", "width", "height"),
                    {
                        "x": {"type": "integer", "minimum": 0},
                        "y": {"type": "integer", "minimum": 0},
                        "width": {"type": "integer", "minimum": 1},
                        "height": {"type": "integer", "minimum": 1},
                    },
                ),
            },
            optional=("view_name", "view_channel", "rect"),
        ),
        constraints=(
            "view_channel maps to viewSyncGroup in 2021.1 and viewSelectionChannel in 2022.1-2025.1",
            "rect is always a complete x/y/width/height object even though 2021.1 reflection did not mark its members required",
            "the returned image must have a declared image content type and valid bounded base64",
        ),
        selection_guidance=_selection_guidance(
            use_when=("The requested outcome is a Wwise UI or named-view image.",),
            avoid_when=("A generic UI command is being used to approximate the same screenshot outcome.",),
            preferred_over=(
                ("ui.commands.execute", "the requested business result is a screenshot"),
            ),
        ),
    ),
    **operation_transfer.operation_specs(OperationSpec),
    "soundbank.setInclusions": OperationSpec(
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
    "soundbank.generate": OperationSpec(
        "soundbank.generate",
        "ak.wwise.core.soundbank.generate",
        "soundbank",
        "Generate selected, temporary, or all user SoundBanks inside an owned I/O root; verify files independently or disclose the in-memory result-only boundary.",
        ("soundbanks", "io_root"),
        (
            "platforms",
            "all_platforms",
            "all_user_soundbanks",
            "all_user_bank_expectations",
            "skip_languages",
            "write_to_disk",
            "languages",
            "rebuild_soundbanks",
            "clear_audio_file_cache",
            "rebuild_init_bank",
        ),
        argument_contract={**_object_contract(
            ("soundbanks", "io_root"),
            {
                "soundbanks": {"type": "array", "minItems": 0, "maxItems": 64, "items": _SOUNDBANK_GENERATE_ITEM_SCHEMA},
                "all_platforms": {"const": True},
                "platforms": {"type": "array", "minItems": 1, "maxItems": 16, "items": {"type": "string", "minLength": 1}},
                "languages": {
                    "type": "array",
                    "minItems": 0,
                    "maxItems": 64,
                    "items": {"type": "string", "minLength": 1},
                    "description": "Explicit project language selection; empty or omitted means all project languages. Omission is preserved in native dispatch; SFX is not a localized language.",
                },
                "skip_languages": {
                    "type": "boolean",
                    "description": "Explicit suppression of localized banks; omitted native control retains its native default. The public business declaration discloses its compatible artifact-derived default separately.",
                },
                "write_to_disk": {"type": "boolean", "description": "Omitted means the native false default: in-memory generation with result-only verification; no bank data is returned by this call."},
                "all_user_soundbanks": {"type": "string", "enum": ["nonlocalized", "localized", "mixed"]},
                "all_user_bank_expectations": {"type": "array", "maxItems": 64, "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["soundbank", "artifact_expectation"], "properties": {
                        "soundbank": IDENTITY_ARGUMENT_SCHEMA,
                        "artifact_expectation": {"type": "string", "enum": ["nonlocalized", "localized", "mixed"]}}}},
                "rebuild_soundbanks": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Batch-level native rebuildSoundBanks control. It is "
                        "independent from soundbanks[].rebuild and never "
                        "substitutes for an explicitly supplied per-Bank value."
                    ),
                },
                "clear_audio_file_cache": {
                    "type": "boolean",
                    "default": False,
                },
                "rebuild_init_bank": {
                    "type": "boolean",
                    "default": False,
                },
                "io_root": {"type": "string", "minLength": 1},
            },
            optional=(
                "platforms",
                "all_platforms",
                "all_user_soundbanks",
                "all_user_bank_expectations",
                "skip_languages",
                "write_to_disk",
                "languages",
                "rebuild_soundbanks",
                "clear_audio_file_cache",
                "rebuild_init_bank",
            ),
        ), "oneOf": [{"required": ["platforms"], "not": {"required": ["all_platforms"]}},
                      {"required": ["all_platforms"], "not": {"required": ["platforms"]}}]},
        identity_arguments=("soundbanks[].events[]", "soundbanks[].aux_busses[]", "all_user_bank_expectations[].soundbank"),
        constraints=(
            "SoundBank scope is selected or explicitly all-user; platform scope is one explicit list or all_platforms=true with bounded live enumeration; missing/contradictory selection fails; omitted languages mean all live project languages; Init is an automatic by-product",
            "language selection is batch-wide; explicit skip_languages=true conflicts with localized artifact expectations; preserve native omission and explicit options",
            "batch-level rebuild_soundbanks and per-Bank soundbanks[].rebuild are independent; preserve every explicitly supplied value at its original level",
            "Event and AuxBus descriptors resolve live to one GUID before preview",
            "Wwise 2021.1 derives project paths from the live Project filePath plus a hashed strict WPROJ parse; later versions use live core.getProjectInfo",
            "execution replays project/file/artifact and selection guards; file output requires every requested artifact to be created or changed and non-empty; memory output proves only result schema and diagnostics, not bank delivery",
        ),
        selection_guidance=_selection_guidance(
            use_when=(
                "The user wants to generate SoundBanks in the already connected Authoring project.",
                "Event or AuxBus descriptors are generation-only inputs for the requested artifact run.",
            ),
            avoid_when=(
                "The user explicitly requests WwiseConsole, CLI, or command-line generation.",
                "The user only asks to wait for or stream SoundBank generation notifications.",
                "The user asks to persistently change the SoundBank's saved inclusion rows.",
            ),
            choose_instead=(
                ("request-schema ak.wwise.cli.generateSoundbank", "explicit CLI generation intent selects the exact reflected CLI route"),
                ("wait-topic or stream-topic", "the request is observation-only"),
                ("soundbank.setInclusions", "the requested outcome is a persistent inclusion edit"),
            ),
        ),
    ),
    "soundbank.convertExternalSources": OperationSpec(
        "soundbank.convertExternalSources",
        "ak.wwise.core.soundbank.convertExternalSources",
        "soundbank",
        "Convert strict proven .wsources inputs into exact non-empty WEM artifacts under isolated per-platform output roots.",
        ("sources", "io_root"),
        argument_contract=_object_contract(
            ("sources", "io_root"),
            {
                "sources": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 32,
                    "items": _object_contract(
                        ("input", "platform"),
                        {
                            "input": {"type": "string", "absoluteRegularFile": True},
                            "platform": {"type": "string", "minLength": 1},
                            "output": {"type": "string", "minLength": 1},
                        },
                        optional=("output",),
                    ),
                },
                "io_root": {"type": "string", "minLength": 1},
            },
        ),
        constraints=(
            "every .wsources document and WAV source is parsed and hashed before preview",
            "different platforms cannot share an output root and every derived .wem remains inside io_root",
            "execution rejects input, project, or output-tree drift; verification requires every exact WEM output and rejects partial success",
        ),
        supported_versions=("2022.1", "2023.1", "2024.1", "2025.1"),
        selection_guidance=_selection_guidance(
            use_when=(
                "The user wants the connected Authoring project to convert existing .wsources manifests.",
            ),
            avoid_when=("The user explicitly requests WwiseConsole or CLI conversion.",),
            choose_instead=(
                ("waapi.call", "explicit CLI intent selects the versioned ak.wwise.cli.convertExternalSource route"),
            ),
        ),
    ),
    "soundbank.processDefinitionFiles": OperationSpec(
        "soundbank.processDefinitionFiles",
        "ak.wwise.core.soundbank.processDefinitionFiles",
        "soundbank",
        "Process proven ordered SoundBank Definition TSV files with resolved identities and an explicit outcome-verification scope.",
        ("files", "io_root"),
        argument_contract=_object_contract(
            ("files", "io_root"),
            {
                "files": {"type": "array", "minItems": 1, "maxItems": 32, "items": {"type": "string", "absoluteRegularFile": True}},
                "io_root": {"type": "string", "minLength": 1},
            },
        ),
        constraints=(
            "SoundBank names and ordered inclusion/exclusion rows are derived only from hashed UTF-8 tab-delimited files within the declared owned I/O root",
            "Wwise 2022.1 Definition inclusion identities are limited to GUIDs and "
            "supported uint32 Short IDs because quoted names can complete without "
            "applying inclusions; GameSync exclusion names remain available; "
            "2023.1 and later retain the official quoted inclusion-name form",
            "documented State/Switch group-and-value or Trigger name exclusions and ordered repeated bank/object rows are accepted; unknown directives, unknown objects, and ambiguous identities fail before dispatch",
            "Event, DialogueEvent, AuxBus and Effect uint32 Short IDs resolve through a version-pinned bounded typed read; exact numeric Short ID, canonical GUID and directive type are checked independently",
            "execution replays file/project and SoundBank inclusion snapshots; only single-file empty-prestate unique-inclusion banks have exact target inclusion verification; repeated bank/object rows, nonempty prestate and GameSync exclusions disclose result-only verification before authorization, without inferring union/removal/exclusion effects",
        ),
        supported_versions=("2022.1", "2023.1", "2024.1", "2025.1"),
        selection_guidance=_selection_guidance(
            use_when=(
                "The user supplies existing SoundBank Definition TSV files and asks connected Authoring to process them.",
            ),
            avoid_when=(
                "The user directly describes inclusion rows and the Agent would need to invent a TSV.",
            ),
            choose_instead=(
                ("soundbank.setInclusions", "the requested inclusion changes are expressed directly"),
                ("waapi.call", "explicit WwiseConsole or CLI Definition-file processing intent selects the versioned CLI route"),
            ),
        ),
    ),
    **switch_assignment.operation_specs(OperationSpec, IDENTITY_ARGUMENT_SCHEMA),
}


_OPERATION_INPUT_MODE_DECLARATIONS: tuple[
    tuple[str, tuple[str, ...], str], ...
] = (
    ("audio.import", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("audio.importTabDelimited", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.restartWaapiServers", ("2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.setAsserts", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.setAutomationMode", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.testAssert", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("debug.testCrash", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("lua.executeCliFile", ("2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("lua.executeCoreFile", ("2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("lua.executeCoreInline", ("2025.1",), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.copy", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.create", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.createPlugin", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.delete", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.move", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.set", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setLinked", ("2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setName", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setNotes", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setProperty", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setRTPC", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("object.setReference", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("soundbank.convertExternalSources", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("soundbank.generate", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("soundbank.processDefinitionFiles", ("2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("soundbank.setInclusions", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("switchContainer.addAssignment", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("switchContainer.removeAssignment", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("ui.captureScreen", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("ui.commands.execute", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("ui.commands.register", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("ui.commands.unregister", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
    ("waapi.call", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), INTERNAL_CANONICAL_INPUT_MODE),
    ("waapi.undoGroup", ("2021.1", "2022.1", "2023.1", "2024.1", "2025.1"), BUSINESS_DECLARATION_INPUT_MODE),
)

OPERATION_INPUT_MODE_LANES: tuple[OperationInputModeLane, ...] = tuple(
    OperationInputModeLane(
        operation=operation,
        version=version,
        input_mode=input_mode,
    )
    for operation, versions, input_mode in _OPERATION_INPUT_MODE_DECLARATIONS
    for version in versions
)


def validate_operation_input_mode_lanes(
    lanes: Sequence[OperationInputModeLane],
) -> None:
    """Require exactly one reviewed normal input mode for every Registry lane."""

    expected = {
        (spec.name, version)
        for spec in OPERATION_SPECS.values()
        for version in spec.supported_versions
    }
    observed: set[tuple[str, str]] = set()
    for lane in lanes:
        if not isinstance(lane, OperationInputModeLane):
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                "operation input mode lanes must use OperationInputModeLane records.",
            )
        spec = OPERATION_SPECS.get(lane.operation)
        if spec is None:
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                f"operation input mode lane names unknown operation {lane.operation!r}.",
            )
        if lane.version not in spec.supported_versions:
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                "operation input mode registry contains an unsupported version lane: "
                f"{lane.operation!r} {lane.version!r}.",
            )
        if lane.input_mode not in SUPPORTED_OPERATION_INPUT_MODES:
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                f"operation input mode registry contains unknown input mode {lane.input_mode!r}.",
            )
        key = (lane.operation, lane.version)
        if key in observed:
            raise OperationContractError(
                "INVALID_INPUT_MODE_REGISTRY",
                "operation input mode registry contains a duplicate lane: "
                f"{lane.operation!r} {lane.version!r}.",
            )
        observed.add(key)
    missing = sorted(expected - observed)
    if missing:
        raise OperationContractError(
            "INVALID_INPUT_MODE_REGISTRY",
            "operation input mode registry has missing supported lanes.",
            details={"missing": [list(item) for item in missing]},
        )


def _operation_input_mode_index(
    lanes: Sequence[OperationInputModeLane],
) -> dict[tuple[str, str], str]:
    validate_operation_input_mode_lanes(lanes)
    return {
        (lane.operation, lane.version): lane.input_mode
        for lane in lanes
    }


def operation_input_mode(name: str, version: str) -> str:
    """Return the sole normal input mode for one exact operation/version key."""

    spec = OPERATION_SPECS.get(name)
    if spec is None:
        try:
            business_adapter(name).contract(version)
        except (KeyError, ValueError) as exc:
            raise OperationContractError(
                "UNKNOWN_OPERATION",
                f"Unknown closed operation {name!r}.",
                details={"operation": name, "supported": sorted(OPERATION_SPECS)},
            ) from exc
        return BUSINESS_DECLARATION_INPUT_MODE
    if version not in spec.supported_versions:
        raise OperationContractError(
            "UNAVAILABLE_IN_VERSION",
            f"{name} is not reflected for Wwise {version}.",
            details={
                "operation": name,
                "version": version,
                "supported_versions": list(spec.supported_versions),
            },
        )
    return _operation_input_mode_index(OPERATION_INPUT_MODE_LANES)[(name, version)]


def operation_uses_business_declaration(name: str, version: str) -> bool:
    """Return whether one named or reviewed native lane has a deep Adapter."""

    spec = OPERATION_SPECS.get(name)
    if spec is None:
        try:
            business_adapter(name).contract(version)
        except (KeyError, ValueError):
            return False
        return True
    if version not in spec.supported_versions:
        return False
    uses_business_declaration = (
        operation_input_mode(name, version) == BUSINESS_DECLARATION_INPUT_MODE
    )
    if uses_business_declaration:
        try:
            business_adapter(name)
        except KeyError as exc:  # pragma: no cover - Registry validation invariant
            raise OperationContractError(
                "BUSINESS_ADAPTER_UNAVAILABLE",
                f"{name} has no reviewed Business Declaration Adapter.",
            ) from exc
    return uses_business_declaration


def audio_import_business_contract(version: str) -> dict[str, Any]:
    """Publish Registry-owned audio.import business shape and safety metadata."""

    if operation_input_mode("audio.import", version) != BUSINESS_DECLARATION_INPUT_MODE:
        raise OperationContractError(
            "OPERATION_INPUT_MODE_INVALID",
            "audio.import does not expose the business declaration input mode.",
        )
    return business_adapter("audio.import").contract(version)


def operation_business_contract(name: str, version: str) -> dict[str, Any]:
    """Publish the Adapter-owned business contract for one exact lane."""

    if name not in OPERATION_SPECS:
        try:
            return business_adapter(name).contract(version)
        except (KeyError, ValueError) as exc:
            raise OperationContractError(
                "BUSINESS_ADAPTER_UNAVAILABLE",
                f"{name} has no reviewed Business Declaration Adapter.",
            ) from exc
    if operation_input_mode(name, version) != BUSINESS_DECLARATION_INPUT_MODE:
        raise OperationContractError(
            "OPERATION_INPUT_MODE_INVALID",
            f"{name} does not expose the business declaration input mode.",
        )
    try:
        return business_adapter(name).contract(version)
    except KeyError as exc:  # pragma: no cover - input-mode Registry invariant
        raise OperationContractError(
            "BUSINESS_ADAPTER_UNAVAILABLE",
            f"{name} has no reviewed Business Declaration Adapter.",
        ) from exc


def operation_input_modes_by_version(name: str) -> dict[str, str]:
    """Project one operation's unique normal lane for every supported version."""

    spec = describe_operation(name)
    index = _operation_input_mode_index(OPERATION_INPUT_MODE_LANES)
    return {
        version: index[(name, version)]
        for version in spec.supported_versions
    }


validate_operation_input_mode_lanes(OPERATION_INPUT_MODE_LANES)


def list_operation_specs() -> tuple[OperationSpec, ...]:
    return tuple(OPERATION_SPECS[name] for name in sorted(OPERATION_SPECS))


def describe_operation(name: str) -> OperationSpec:
    try:
        return OPERATION_SPECS[name]
    except KeyError as exc:
        raise OperationContractError(
            "UNKNOWN_OPERATION",
            f"Unknown closed operation {name!r}.",
            details={"operation": name, "supported": sorted(OPERATION_SPECS)},
        ) from exc


def existing_reference_source_business_kind(
    operation: str, version: str, live_type: str,
) -> str | None:
    """Comparison noun for the named reference operation's existing source.

    The five pinned object-type indexes reflect MusicStinger (class 2490384).
    It is a native embedded-object class, not a creatable
    SemanticKind. This fact classifies an already singleton-bound source;
    it grants neither reference availability nor metadata/value authority.
    """
    if (operation == "object.setReference"
            and version in {"2021.1", "2022.1", "2023.1", "2024.1", "2025.1"}
            and version in OPERATION_SPECS[operation].supported_versions
            and live_type == "MusicStinger"):
        return "music-stinger"
    return None


def operation_request_machine_contract(name: str, version: str) -> dict[str, Any]:
    """Return the versioned machine contract that governs request validity.

    Human summaries and routing guidance are deliberately excluded: editing
    prose must not invalidate an otherwise unchanged Operation Draft.  Fields
    that affect accepted request values, identities, file policy, or Preview
    ownership remain bound into the contract.
    """

    spec = describe_operation(name)
    if version not in SUPPORTED_WWISE_VERSION_KEYS:
        raise OperationContractError(
            "UNSUPPORTED_VERSION",
            f"Unsupported Wwise version {version!r}.",
            details={"supported_versions": list(SUPPORTED_WWISE_VERSION_KEYS)},
        )
    if version not in spec.supported_versions:
        raise OperationContractError(
            "UNAVAILABLE_IN_VERSION",
            f"{name} is not reflected for Wwise {version}.",
            details={
                "operation": name,
                "version": version,
                "supported_versions": list(spec.supported_versions),
            },
        )
    if not spec.implemented:
        raise OperationContractError(
            "OPERATION_BOUNDARY",
            f"{name} does not yet have a closed executable verifier.",
            details={"operation": name, "boundary": spec.boundary},
        )
    constraints = list(spec.constraints)
    if name == "audio.importTabDelimited" and version == "2025.1":
        constraints.append("WwiseConsole 2025.1.7 build 9143 blocks GUID Object Path TSV cells before preview and execution: retained native evidence interpreted them as literal object names and created unintended objects; other host/version GUID semantics remain unproven pending scope decision")
        constraints.append("WwiseConsole 2025.1.7 build 9143 blocks combined localized existing-owner fields/media rows reusing an existing language Source: both shared and distinct Source-path native configurations added an extra Source despite correct fields and copied bytes; preparation and prewrite checks enforce this observed host boundary, not an API-absence claim or proven cause; owner-only, pure-media and other-host forms retain their existing boundaries")
    if name == "audio.importTabDelimited":
        constraints.append("localized typed Sound Voice owner-only rows support createNew/useExisting/replaceExisting with live metadata-proven fields; create/replace require explicit prerequisite columns and replacement retires the complete old GUID subtree, while existing useExisting may retain satisfied prerequisites and preserves Source identities and files; localized existing-owner regular or bounded inline WAV media binds the exact selected-language Source and preserves other Source files; combined owner-field/media rows retain the exact observed-host guard and table bytes are never rewritten")
    return {
        "additional_properties": False,
        "argument_contract": _operation_argument_contract(
            spec.name,
            spec.argument_contract,
            version=version,
        ),
        "constraints": constraints,
        "contract": "waapi-skill.operation-request-schema/v1",
        "file_read_policy": spec.file_read_policy,
        "identity_arguments": list(spec.identity_arguments),
        "operation": spec.name,
        "optional_arguments": list(spec.optional_arguments),
        "parent_child_contract": {
            parent_type: sorted(child_types)
            for parent_type, child_types in sorted(spec.parent_child_contract.items())
        },
        "preview_owns": list(spec.preview_owns),
        "request_contract": OPERATION_REQUEST_CONTRACT,
        "required_arguments": list(spec.required_arguments),
        "version": version,
    }


def operation_request_schema_digest(name: str, version: str) -> str:
    """Bind one Draft to the exact Registry-owned request machine contract."""

    return canonical_sha256(operation_request_machine_contract(name, version))


def validate_operation_identity_fragment(
    operation: str,
    version: str,
    *,
    role: str,
    payload: Any,
) -> dict[str, Any]:
    """Validate one typed identity through an exact Registry operation lane."""

    machine = operation_request_machine_contract(operation, version)
    if role not in machine["identity_arguments"]:
        raise OperationContractError(
            "INVALID_IDENTITY",
            f"{role!r} is not an identity argument for {operation!r}.",
        )
    try:
        descriptors = normalize_reference_descriptors(
            [{"name": role, "target": payload}],
            request_path=f"$.arguments.{role}",
        )
    except ObjectOperationContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    if len(descriptors) != 1:  # pragma: no cover - normalizer invariant
        raise RuntimeError("one operation identity fragment did not normalize once")
    return descriptors[0].target.as_dict()


def parse_operation_request(payload: Mapping[str, Any], *, expected_version: str | None = None) -> OperationRequest:
    if not isinstance(payload, Mapping):
        raise OperationContractError("INVALID_REQUEST", "Operation request must be a JSON object.")
    _require_exact_keys(payload, required=("contract", "version", "operation", "arguments"), context="request")
    if payload.get("contract") != OPERATION_REQUEST_CONTRACT:
        raise OperationContractError(
            "INVALID_CONTRACT",
            f"contract must be {OPERATION_REQUEST_CONTRACT!r}.",
            details={"actual": payload.get("contract")},
        )
    version = payload.get("version")
    if version not in SUPPORTED_WWISE_VERSION_KEYS:
        raise OperationContractError(
            "UNSUPPORTED_VERSION",
            f"Unsupported Wwise version {version!r}.",
            details={"supported_versions": list(SUPPORTED_WWISE_VERSION_KEYS)},
        )
    if expected_version is not None and version != expected_version:
        raise OperationContractError(
            "VERSION_MISMATCH",
            f"Operation request is for {version}, but live Wwise is {expected_version}.",
            details={"request_version": version, "live_version": expected_version},
        )
    operation = payload.get("operation")
    if not isinstance(operation, str):
        raise OperationContractError("INVALID_REQUEST", "operation must be a string.")
    spec = describe_operation(operation)
    if version not in spec.supported_versions:
        raise OperationContractError(
            "UNAVAILABLE_IN_VERSION",
            f"{operation} is not reflected for Wwise {version}.",
            details={"operation": operation, "version": version, "supported_versions": list(spec.supported_versions)},
        )
    if not spec.implemented:
        raise OperationContractError(
            "OPERATION_BOUNDARY",
            f"{operation} does not yet have a closed executable verifier.",
            details={"operation": operation, "boundary": spec.boundary},
        )
    arguments = payload.get("arguments")
    if not isinstance(arguments, Mapping):
        raise OperationContractError("INVALID_REQUEST", "arguments must be a JSON object.")
    _require_exact_keys(arguments, required=spec.required_arguments, optional=spec.optional_arguments, context=operation)
    if "voice_source_staging" in arguments:
        from .voice_source_staging import validate_request
        validate_request(operation, str(version), arguments)
    _validate_nested_request_shape(operation, arguments, version=str(version))
    if operation == "waapi.call":
        _public_call_arguments(str(version), arguments)
    elif operation == "waapi.undoGroup":
        build_undo_group_execution_plan(str(version), arguments)
    return OperationRequest(OPERATION_REQUEST_CONTRACT, str(version), operation, dict(arguments))


def build_undo_group_execution_plan(
    version: str,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the exact immutable same-connection Undo Group call plan."""

    display_name = arguments.get("display_name")
    try:
        request_size = len(canonical_json_bytes(dict(arguments)))
    except (TypeError, ValueError) as exc:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "waapi.undoGroup arguments must be a strict JSON document.",
        ) from exc
    if request_size > UNDO_GROUP_MAX_REQUEST_BYTES:
        raise OperationContractError(
            "UNDO_GROUP_REQUEST_TOO_LARGE",
            "waapi.undoGroup arguments exceed the packaged compound-request byte limit.",
            details={"size_bytes": request_size, "limit_bytes": UNDO_GROUP_MAX_REQUEST_BYTES},
        )
    if not isinstance(display_name, str) or not display_name.strip():
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "waapi.undoGroup display_name must be a non-empty string.",
        )
    if len(display_name) > UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"waapi.undoGroup display_name must be at most {UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH} characters.",
            details={"length": len(display_name)},
        )
    raw_calls = arguments.get("calls")
    if not isinstance(raw_calls, list) or not 1 <= len(raw_calls) <= UNDO_GROUP_MAX_CALLS:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"waapi.undoGroup calls must contain between 1 and {UNDO_GROUP_MAX_CALLS} items.",
            details={"count": len(raw_calls) if isinstance(raw_calls, list) else None},
        )
    allowed = UNDO_GROUP_INNER_URIS_BY_VERSION.get(version)
    if allowed is None:
        raise OperationContractError(
            "UNSUPPORTED_VERSION",
            f"Unsupported Wwise version {version!r}.",
        )
    registry = ExecutionContractRegistry()
    calls: list[dict[str, Any]] = []
    for index, raw_child_binding in enumerate(raw_calls):
        if not isinstance(raw_child_binding, Mapping):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                f"waapi.undoGroup calls[{index}] must be a JSON object.",
            )
        _require_exact_keys(
            raw_child_binding,
            required=("schema_digest", "request"),
            context=f"waapi.undoGroup calls[{index}]",
        )
        child_payload = raw_child_binding.get("request")
        if not isinstance(child_payload, Mapping):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                f"waapi.undoGroup calls[{index}].request must be an object.",
            )
        child = parse_operation_request(child_payload, expected_version=version)
        if child.operation == "waapi.undoGroup":
            raise OperationContractError(
                "UNDO_GROUP_INNER_NOT_ALLOWED",
                "Nested Undo Group child calls are not allowed.",
                details={"index": index},
            )
        if child.operation == "waapi.call":
            api_value = child.arguments.get("api")
            if not isinstance(api_value, str):
                raise OperationContractError(
                    "INVALID_ARGUMENT", "Undo Group waapi.call child lacks its API."
                )
            from .typed_requests import request_contract

            expected_child_schema_digest = request_contract(
                version, api_value
            ).schema_digest
            api, args, options, _execution_contract = _public_call_arguments(
                version, child.arguments
            )
            validation = validate_semantic_payload(
                api, args, options, version=version
            )
        else:
            child_spec = describe_operation(child.operation)
            api = child_spec.uri
            from .typed_operations import compound_child_request_contract

            expected_child_schema_digest = compound_child_request_contract(
                child.operation, version
            ).schema_digest
            # Dedicated children retain their closed semantic arguments here;
            # live preparation below resolves them to the exact native call.
            args = {}
            options = {}
        if raw_child_binding.get("schema_digest") != expected_child_schema_digest:
            raise OperationContractError(
                "UNDO_GROUP_CHILD_SCHEMA_MISMATCH",
                "Undo Group child schema digest is stale or belongs to another contract.",
                details={"index": index, "operation": child.operation},
            )
        if not isinstance(api, str) or api not in allowed:
            raise OperationContractError(
                "UNDO_GROUP_INNER_NOT_ALLOWED",
                f"{api!r} is not an allowed waapi.undoGroup inner mutation for Wwise {version}.",
                details={
                    "index": index,
                    "api": api,
                    "version": version,
                    "allowed": sorted(allowed),
                },
            )
        contract = registry.describe(version, api)
        if contract.route != "transaction" or contract.effect != "project_mutation":
            raise OperationContractError(
                "UNDO_GROUP_INNER_ROUTE_MISMATCH",
                "Undo Group inner calls must remain ordinary packaged project-mutation transactions.",
                details={
                    "index": index,
                    "api": api,
                    "route": contract.route,
                    "effect": contract.effect,
                },
            )
        calls.append(
            {
                "child_operation": child.operation,
                "child_request": child.as_dict(),
                "child_schema_digest": expected_child_schema_digest,
                "api": api,
                "args": dict(args),
                "options": dict(options),
                "timeout_seconds": contract.timeout_seconds,
                "result_limit_bytes": contract.result_limit_bytes,
                **(
                    {
                        "request_validation": validation.as_dict(),
                        "request_validation_strength": (
                            "partial_reflected_schema"
                            if validation.unresolved_refs
                            else "complete_reflected_schema"
                        ),
                    }
                    if child.operation == "waapi.call"
                    else {"request_validation_strength": "dedicated_operation_preparation"}
                ),
            }
        )
    cancellation = arguments.get("failure_cancellation",
                                 "native-default" if version in {"2021.1", "2022.1"} else "undo-changes")
    if not isinstance(cancellation, str) or cancellation not in {"undo-changes", "preserve-changes", "native-default"}:
        raise OperationContractError("INVALID_ARGUMENT", "Unknown failure_cancellation choice.")
    if version in {"2021.1", "2022.1"} and cancellation != "native-default":
        raise OperationContractError("UNSUPPORTED_CANCELLATION_OPTION",
                                     "This pinned cancelGroup schema has no undo option; use native-default.")
    cancel_args = {} if cancellation == "native-default" else {"undo": cancellation == "undo-changes"}
    def phase(uri: str, args: Mapping[str, Any]) -> dict[str, Any]:
        phase_contract = registry.describe(version, uri)
        return {
            "uri": uri,
            "args": dict(args),
            "options": {},
            "timeout_seconds": phase_contract.timeout_seconds,
            "result_limit_bytes": phase_contract.result_limit_bytes,
        }

    plan = {
        "kind": "same_connection_undo_group",
        "version": version,
        "begin": phase(UNDO_BEGIN_GROUP_URI, {}),
        "calls": calls,
        "end": phase(UNDO_END_GROUP_URI, {"displayName": display_name}),
        "cancel": phase(UNDO_CANCEL_GROUP_URI, cancel_args),
        "same_connection_required": True,
        "automatic_retry": False,
    }
    plan_size = len(canonical_json_bytes(plan))
    if plan_size > UNDO_GROUP_MAX_PLAN_BYTES:
        raise OperationContractError(
            "UNDO_GROUP_PLAN_TOO_LARGE",
            "waapi.undoGroup immutable execution plan exceeds the packaged byte limit.",
            details={"size_bytes": plan_size, "limit_bytes": UNDO_GROUP_MAX_PLAN_BYTES},
        )
    return plan


def _public_call_arguments(
    version: str,
    arguments: Mapping[str, Any],
) -> tuple[str, Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]]:
    api = arguments.get("api")
    if not isinstance(api, str) or not api.startswith("ak."):
        raise OperationContractError("INVALID_ARGUMENT", "waapi.call api must be a reflected ak.* URI.")
    raw_args = arguments.get("args", {})
    raw_options = arguments.get("options", {})
    if not isinstance(raw_args, Mapping) or not isinstance(raw_options, Mapping):
        raise OperationContractError("INVALID_ARGUMENT", "waapi.call args and options must be JSON objects.")
    try:
        from .authoring_core_manifest import requires_core_supplement

        registry = ExecutionContractRegistry()
        contract = (registry.authoring_ui_describe(version, api)
                    if requires_core_supplement(version, api) or api in LAYOUT_MUTATION_URIS | MODEL_OPERATIONS else registry.describe(version, api))
    except ExecutionContractError as exc:
        raise OperationContractError(
            "UNAVAILABLE_IN_VERSION",
            str(exc),
            details={"api": api, "version": version},
        ) from exc
    if contract.route == "compound_transaction_member":
        raise OperationContractError(
            "UNDO_GROUP_COMPOSITE_REQUIRED",
            f"{api!r} is session-scoped and cannot execute as an independent waapi.call transaction; use waapi.undoGroup.",
            details={
                "api": api,
                "version": version,
                "required_operation": "waapi.undoGroup",
                "route": contract.route,
            },
        )
    dedicated_operations = sorted(
        spec.name
        for spec in OPERATION_SPECS.values()
        if spec.name not in {"waapi.call", "waapi.undoGroup"}
        and spec.implemented
        and spec.uri == api
        and version in spec.supported_versions
    )
    if dedicated_operations:
        raise OperationContractError(
            "DEDICATED_OPERATION_REQUIRED",
            f"{api!r} has a packaged dedicated operation and cannot be called through waapi.call.",
            details={
                "api": api,
                "version": version,
                "required_operations": dedicated_operations,
            },
        )
    allowed_routes = {"transaction", "managed_transaction", "isolated_transaction"}
    if contract.route not in allowed_routes:
        raise OperationContractError(
            "PUBLIC_ROUTE_MISMATCH",
            f"waapi.call transaction cannot execute {api!r} through route {contract.route!r}.",
            details={
                "api": api,
                "version": version,
                "route": contract.route,
                "gateway_commands": list(contract.gateway_commands),
            },
        )
    forbidden_fields = FORBIDDEN_MODEL_AUTHORED_COMMAND_FIELDS.get(api, frozenset())
    supplied_forbidden = tuple(sorted(field for field in forbidden_fields if field in raw_args))
    if supplied_forbidden:
        raise OperationContractError(
            "MODEL_AUTHORED_COMMAND_BLOCKED",
            "Packaged waapi.call does not accept custom command-line hooks.",
            details={"api": api, "fields": list(supplied_forbidden)},
        )
    if api in MODEL_OPERATIONS:
        try:
            validate_model_call(version, api, raw_args, raw_options, arguments.get("model_binding"))
        except ValueError as exc:
            raise OperationContractError("INVALID_AUTHORING_RESOURCE_BINDING", str(exc)) from exc
    elif "model_binding" in arguments:
        raise OperationContractError("INVALID_ARGUMENT", "Authoring resource binding belongs only to its closed operations")
    if api in LAYOUT_MUTATION_URIS:
        try:
            validate_layout_call(version, api, raw_args, raw_options, arguments.get('layout_binding'))
        except ValueError as exc:
            raise OperationContractError('INVALID_LAYOUT_BUSINESS_BINDING', str(exc)) from exc
    elif 'layout_binding' in arguments:
        raise OperationContractError('INVALID_ARGUMENT', 'Layout binding is reserved for closed Authoring layout operations')
    validation = validate_semantic_payload(api, raw_args, raw_options, version=version,
        authoring_ui_profile=api in LAYOUT_MUTATION_URIS | MODEL_OPERATIONS)
    if api in PROJECT_FILE_URIS:
        validation = validate_resolved_semantic_payload(api, raw_args, raw_options, version=version)
    from .edit_history_contracts import HISTORY_VERSIONS
    if api in HISTORY_VERSIONS:
        from .edit_history_business import validate_history_binding, validate_history_reference, REFERENCE_CONTRACT
        try:
            binding = arguments.get("history_binding")
            if isinstance(binding, Mapping) and binding.get("contract") == REFERENCE_CONTRACT:
                validate_history_reference(api, version, binding)
            else:
                validate_history_binding(api, version, binding)
            if raw_args != {} or raw_options != {}:
                raise ValueError("Latest-history actions accept only the sealed empty native request")
        except ValueError as exc:
            raise OperationContractError("HISTORY_EXPECTATION_REQUIRED", str(exc)) from exc
    elif "history_binding" in arguments:
        raise OperationContractError("INVALID_ARGUMENT", "History expectation belongs only to standalone undo/redo")
    provider_binding = arguments.get("provider_profile_binding")
    if api == "ak.wwise.core.sourceControl.setProvider":
        from .source_control_profiles import validate_binding
        try:
            bound = validate_binding(provider_binding)
            if raw_args != {"provider": bound["provider"]} or raw_options != {}:
                raise ValueError("Protected provider call accepts only its sealed public provider intent")
        except ValueError as exc:
            raise OperationContractError("SOURCE_CONTROL_PROFILE_PROOF_REQUIRED", str(exc)) from exc
    elif provider_binding is not None:
        raise OperationContractError("INVALID_ARGUMENT", "Provider profile proof belongs only to setProvider")
    source_control_binding = arguments.get("source_control_binding")
    if source_control_binding is not None:
        from .source_control_object_files import validate_object_file_binding
        try:
            bound_files = validate_object_file_binding(api, source_control_binding)
            native_files = raw_args.get("files", [])
            if "moves" in source_control_binding:
                from .source_control_object_moves import validate_move_binding
                pairs = validate_move_binding(source_control_binding, bound_files)
                native_pairs = list(zip(native_files, raw_args.get("newFiles", [])))
                if any(pair not in native_pairs for pair in pairs):
                    raise ValueError("A bound move row is not present in the sealed native source/destination pairs")
            else:
                for row in bound_files:
                    path = str(Path(_localize_waapi_file_path(row["file_path"], field="source-control bound file path")).resolve(strict=False))
                    if path not in native_files:
                        raise ValueError("A bound object file is not present in the sealed native file scope")
        except ValueError as exc:
            raise OperationContractError("SOURCE_CONTROL_OBJECT_FILE_BINDING_INVALID", str(exc)) from exc
    result_projection = arguments.get("result_projection")
    if result_projection is not None:
        if api != "ak.wwise.core.sourceControl.getSourceFiles":
            raise OperationContractError(
                "RESULT_PROJECTION_NOT_APPLICABLE",
                "waapi.call result_projection is owned only by the closed source-file listing route.",
                details={"api": api},
            )
        if (
            not isinstance(result_projection, Mapping)
            or set(result_projection) != {"kind", "max_results"}
            or result_projection.get("kind") != "source-control-files"
            or isinstance(result_projection.get("max_results"), bool)
            or not isinstance(result_projection.get("max_results"), int)
            or not 1 <= int(result_projection["max_results"]) <= 1_000
        ):
            raise OperationContractError(
                "INVALID_RESULT_PROJECTION",
                "source-control file projection requires kind and max_results from 1 to 1000.",
                details={"api": api},
            )
    _enforce_versioned_public_call_boundaries(
        version=version,
        api=api,
        args=raw_args,
    )
    if api == TRANSPORT_DESTROY_URI and not _valid_transport_id(raw_args.get("transport")):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "ak.wwise.core.transport.destroy requires a uint32 transport ID.",
            details={"api": api, "transport": raw_args.get("transport")},
        )
    io_root = arguments.get("io_root")
    if io_root is not None and not isinstance(io_root, str):
        raise OperationContractError("INVALID_ARGUMENT", "waapi.call io_root must be an absolute path string.")
    io_audit: Mapping[str, Any] | None = None
    if contract.route == "isolated_transaction":
        try:
            io_audit = validate_isolated_io(
                version=version,
                uri=api,
                args=raw_args,
                options=raw_options,
                io_root=io_root,
            ).as_dict()
        except IOPolicyError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details={"io_policy": exc.as_dict()},
            ) from exc
    elif io_root is not None:
        raise OperationContractError(
            "IO_ROOT_NOT_APPLICABLE",
            "waapi.call io_root is accepted only for isolated_transaction routes.",
            details={"api": api, "version": version, "route": contract.route},
        )
    if api == 'ak.wwise.ui.model.registerWafm' and isinstance(raw_args.get('wafm'), str):
        io_audit = model_file_audit(arguments['model_binding'])
    return api, dict(raw_args), dict(raw_options), {
        **contract.as_dict(),
        "request_validation": validation.as_dict(),
        "request_validation_strength": (
            "partial_reflected_schema"
            if validation.unresolved_refs
            else "complete_reflected_schema"
        ),
        "io_audit": dict(io_audit) if io_audit is not None else None,
    }


def _enforce_versioned_public_call_boundaries(
    *,
    version: str,
    api: str,
    args: Mapping[str, Any],
) -> None:
    """Reject reflected request shapes that are partial in a proven Wwise lane."""

    if version in {"2024.1", "2025.1"} and api == AUTHORING_AUDIO_CONVERT_URI:
        required_shape = "non-empty ordered array of non-empty strings"
        for field in ("objects", "platforms", "languages"):
            value = args.get(field)
            if not isinstance(value, list) or not value:
                raise OperationContractError(
                    "VERSION_BEHAVIOR_BOUNDARY",
                    f"Wwise {version} audio.convert {field} must be a {required_shape}.",
                    details={
                        "api": api,
                        "version": version,
                        "field": field,
                        "required_shape": required_shape,
                        "received_type": type(value).__name__,
                    },
                )
            invalid_index = next(
                (
                    index
                    for index, item in enumerate(value)
                    if not isinstance(item, str) or not item.strip()
                ),
                None,
            )
            if invalid_index is not None:
                raise OperationContractError(
                    "VERSION_BEHAVIOR_BOUNDARY",
                    f"Wwise {version} audio.convert {field} must be a {required_shape}.",
                    details={
                        "api": api,
                        "version": version,
                        "field": field,
                        "required_shape": required_shape,
                        "invalid_index": invalid_index,
                        "received_type": type(value[invalid_index]).__name__,
                    },
                )
        return

    if version != "2022.1" or api != CLI_CONVERT_EXTERNAL_SOURCE_URI:
        return

    source_files = args.get("source-file")
    if isinstance(source_files, list) and len(source_files) > 1:
        raise OperationContractError(
            "VERSION_BEHAVIOR_BOUNDARY",
            "Wwise 2022.1 convertExternalSource processes only the first "
            "source-file when several .wsources files are supplied; the "
            "packaged interface rejects that partial-success shape.",
            details={
                "api": api,
                "version": version,
                "field": "source-file",
                "supplied_count": len(source_files),
                "supported_shape": "one .wsources file per platform per transaction",
                "next_step": (
                    "Supply one caller-prepared union .wsources file or use "
                    "separately previewed transactions."
                ),
            },
        )

    source_by_platform = args.get("source-by-platform")
    if not isinstance(source_by_platform, list):
        return
    if len(source_by_platform) == 2 and all(
        isinstance(item, str) for item in source_by_platform
    ):
        pairs = (source_by_platform,)
    else:
        pairs = tuple(
            row
            for row in source_by_platform
            if isinstance(row, list)
            and len(row) == 2
            and all(isinstance(item, str) for item in row)
        )
    platforms = [str(row[0]).casefold() for row in pairs]
    duplicates = sorted(
        {
            platform
            for platform in platforms
            if platforms.count(platform) > 1
        }
    )
    if duplicates:
        raise OperationContractError(
            "VERSION_BEHAVIOR_BOUNDARY",
            "Wwise 2022.1 convertExternalSource processes only the last "
            "source-by-platform entry for a repeated platform; the packaged "
            "interface rejects that partial-success shape.",
            details={
                "api": api,
                "version": version,
                "field": "source-by-platform",
                "duplicate_platforms": duplicates,
                "supported_shape": "one .wsources file per platform per transaction",
                "next_step": (
                    "Supply one caller-prepared union .wsources file per "
                    "platform or use separately previewed transactions."
                ),
            },
        )


def _observe_active_source_plugin_binding(sound_id, source_id, *, read, rows=None, platform=None, include_active=False):
    """Bind a Source plugin's actual class and direct parent, without caller tokens."""
    if rows is None:
        fields = ["id", "name", "type", "path", "classId", "parent", *(["activeSource"] if include_active else [])]
        batch = _bounded_multi_identity_read([sound_id, source_id], fields=fields, read=read,
            context="Active Source plugin identity binding", **({"platform": platform} if platform is not None else {}))
        if not batch["exact"]:
            raise OperationContractError("INVALID_READBACK", "Sound and source must resolve as one exact identity batch.")
        rows = batch["result"]["return"]
    by_id = {_identity_key(row["id"]): row for row in rows}
    sound, source = by_id[_identity_key(sound_id)], by_id[_identity_key(source_id)]
    if sound.get("type") != "Sound" or source.get("type") not in {"AudioFileSource", "Source", "SourcePlugin"}:
        raise OperationContractError("INVALID_SOURCE_TARGET", "Active source selection requires a Sound and a file or Source-plugin child.")
    if source["type"] == "AudioFileSource":
        return None, rows  # Preserve the existing file-source contract and verifier.
    from .business_declarations import normalize_live_object_identity
    try:
        normalize_live_object_identity(sound)
        normalize_live_object_identity(source)
    except ValueError as exc:
        raise OperationContractError("INVALID_READBACK", "Sound and Source plugin require complete live identities.") from exc
    if not _same_identity(_parent_value(source.get("parent")), sound_id):
        raise OperationContractError("INVALID_SOURCE_TARGET", "The Source plugin must remain a direct child of the selected Sound.")
    if source.get("path", "").rsplit("\\", 1)[0].casefold() != sound.get("path", "").casefold():
        raise OperationContractError("INVALID_SOURCE_TARGET", "The Source plugin hierarchy must match its actual Sound parent.")
    catalog = _read_object_type_catalog(read)
    sound_type = _resolve_object_type("Sound", catalog=catalog)
    if type(sound.get("classId")) is not int or sound["classId"] != sound_type.class_id:
        raise OperationContractError("INVALID_OBJECT_TYPE", "The Sound class must match its exact live semantic type.")
    source_class = source.get("classId")
    matches = [row for row in catalog if row.class_id == source_class]
    if type(source_class) is not int or not 0 < source_class <= 0xFFFFFFFF or len(matches) != 1 or matches[0].type.casefold() != "source":
        raise OperationContractError("PLUGIN_TYPE_UNAVAILABLE", "The actual Source plugin class requires one live Source-category row.")
    return {"sound": {key: sound[key] for key in ("id", "name", "type", "path", "classId")},
        "source": {**{key: source[key] for key in ("id", "name", "type", "path", "classId")}, "parent": sound_id},
        "source_type": matches[0].as_dict(), "sound_type": sound_type.as_dict()}, rows


def _public_call_verification_plan(
    *,
    api: str,
    version: str,
    args: Mapping[str, Any],
    strategy: str,
    result_projection: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    common = {"uri": api, "version": version}
    if api in CLI_PROJECT_FILE_URIS:
        return {"kind": "console-project-process", **common, "base_result_strategy": strategy}
    if api == "ak.wwise.core.sound.setActiveSource":
        sound_id = args.get("sound")
        source_id = args.get("source")
        if not _valid_object_id(sound_id) or not _valid_object_id(source_id):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "The closed active-source route requires exact Sound and source GUIDs.",
            )
        platform = args.get("platform")
        if platform is not None and (
            not isinstance(platform, str) or not platform.strip()
        ):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "The closed active-source route requires one exact platform name.",
            )
        return {
            "kind": "project-setting-state",
            **common,
            "strategy": "operation_specific_readback",
            "base_result_strategy": strategy,
            "object_id": sound_id,
            "expected_active_source_id": source_id,
            **({"platform": platform} if platform is not None else {}),
        }
    if api == "ak.wwise.core.gameParameter.setRange":
        object_id = args.get("object")
        minimum = args.get("min")
        maximum = args.get("max")
        if (
            not _valid_object_id(object_id)
            or isinstance(minimum, bool)
            or not isinstance(minimum, (int, float))
            or isinstance(maximum, bool)
            or not isinstance(maximum, (int, float))
        ):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "The closed Game Parameter range route requires one exact GUID and numeric bounds.",
            )
        return {
            "kind": "project-setting-state",
            **common,
            "strategy": "operation_specific_readback",
            "base_result_strategy": strategy,
            "object_id": object_id,
            "expected_minimum": float(minimum),
            "expected_maximum": float(maximum),
        }
    if api in {REMOTE_CONNECT_URI, REMOTE_DISCONNECT_URI}:
        from .remote_transition import remote_target
        return {
            "kind": "remote-connection-state",
            **common,
            "strategy": "operation_specific_readback",
            "base_result_strategy": strategy,
            "expected_connected": api == REMOTE_CONNECT_URI,
            **({"expected_target": remote_target(version, args)} if api == REMOTE_CONNECT_URI else {}),
        }
    if api in {PROFILER_MOVE_CURSOR_URI, PROFILER_SET_CURSOR_TIME_URI} and version == "2025.1":
        return {
            "kind": "profiler-user-cursor",
            **common,
            "strategy": "operation_specific_readback",
            "base_result_strategy": strategy,
        }
    if api == TRANSPORT_EXECUTE_ACTION_URI:
        return {"kind": "transport-action-state", **common,
            "strategy": "operation_specific_readback", "base_result_strategy": strategy,
            "action": args["action"],
            **({"transport_id": args["transport"]} if "transport" in args else {})}
    if api in {LOG_ADD_ITEM_URI, LOG_CLEAR_URI} and version in {"2023.1", "2024.1", "2025.1"}:
        return {"kind": "log-channel-effect", **common, "strategy": "operation_specific_readback",
            "base_result_strategy": strategy, "channel": args.get("channel", "general"),
            **({"message": args["message"], "severity": args.get("severity", "Message")} if api == LOG_ADD_ITEM_URI else {})}
    if api == TRANSPORT_CREATE_URI:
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
    if api == TRANSPORT_DESTROY_URI:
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
    return {
        "kind": "result-schema",
        **common,
        "strategy": strategy,
        **(
            {"result_projection": dict(result_projection)}
            if result_projection is not None
            else {}
        ),
    }


def _prepare_object_set(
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


def _compound_business_outcome_key(plan: Mapping[str, Any]) -> str:
    """Name one final business outcome that a child verifier owns."""

    kind = plan.get("kind")
    if kind == "same-guid-renamed":
        identity = {"object_id": plan.get("object_id"), "field": "name"}
    elif kind == "same-guid-notes":
        identity = {"object_id": plan.get("object_id"), "field": "notes"}
    elif kind in {"same-guid-property", "same-guid-reference"}:
        identity = {
            "object_id": plan.get("object_id"),
            "field_kind": kind,
            "field": plan.get("field"),
            "platform": plan.get("platform"),
        }
    elif kind == "object-linked-state":
        identity = {
            "object_id": plan.get("object_id"),
            "field_kind": kind,
            "field": plan.get("property"),
            "platform": plan.get("platform"),
        }
    elif kind == "soundbank-inclusions-exact":
        identity = {
            "soundbank_id": plan.get("soundbank_id"),
            "field": "inclusions",
        }
    elif kind == "switch-assignment-pair":
        identity = {
            "switch_container_id": plan.get("switch_container_id"),
            "child_id": plan.get("child_id"),
            "field": "assignment",
        }
    else:
        raise OperationContractError(
            "UNDO_GROUP_CHILD_VERIFIER_REQUIRED",
            "Compound Undo accepts only child operations with a supported "
            "final business-outcome verifier.",
            details={"verification_kind": kind},
        )
    # Preserve legal current-platform omission as a stable key value; do not
    # invent a platform token. Other outcome identity components must exist.
    if any(value is None for key, value in identity.items() if key != "platform"):
        raise OperationContractError(
            "UNDO_GROUP_CHILD_VERIFIER_REQUIRED",
            "Compound Undo child verification lacks its complete outcome identity.",
            details={"verification_kind": kind},
        )
    return canonical_sha256(identity)


def _require_compound_ordinary_creation(prepared: PreparedOperation) -> None:
    from .creation_observations import ordinary_creation_graph
    from .edit_history_business import MAX_OBSERVATIONS
    try:
        if prepared.request.operation != "object.create":
            raise ValueError("Creation history requires object.create")
        ordinary_creation_graph(prepared.verification_plan, prepared.pre_state,
            parent=prepared.resolved_roles.get("parent", {}).get("row"), max_observations=MAX_OBSERVATIONS)
    except ValueError as exc:
        raise OperationContractError("UNDO_GROUP_CHILD_OBSERVATION_REQUIRED", str(exc)) from exc


def _compound_project_platform(context: Any, platform: Any) -> bool:
    """Require one actual non-null project platform, not just GUID syntax."""
    if (not isinstance(context, Mapping) or not _compound_platform_guid(platform)
            or platform.lower() == "{00000000-0000-0000-0000-000000000000}"):
        return False
    rows = context.get("platforms")
    matches = [row for row in rows if isinstance(row, Mapping)
               and _compound_platform_guid(row.get("id")) and _same_identity(row["id"], platform)] if isinstance(rows, list) else []
    return len(matches) == 1


def _compound_field_outcome_scope(
    prepared: PreparedOperation, *, version: str, read: ReadCall, evidence: dict[str, Any],
) -> Mapping[str, Any] | None:
    """Bind field scope without equating selector spelling with independence."""
    plan = prepared.verification_plan
    kind = plan.get("kind")
    if kind not in {"same-guid-property", "same-guid-reference", "object-linked-state"}:
        return None
    evidence["compound_platform_scope_version"] = 1
    object_id = plan.get("object_id")
    field = plan.get("field", plan.get("property"))
    platform = plan.get("platform")
    scope: dict[str, Any] = {"object_id": object_id, "field": field, "platform": platform, "kind": "unknown"}
    if kind == "object-linked-state":
        return {**scope, "kind": "all"}
    needs_current = kind == "same-guid-property" and platform is None
    needs_alias = isinstance(platform, str) and not _compound_platform_guid(platform)
    if needs_current or needs_alias:
        if version == "2021.1":
            raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN",
                "The compound field needs a live effective-platform binding that this pinned lane does not yet provide.",
                details={"field": field, "implementation_obligation": "current_platform_or_global_linkage_observer"})
        context = read(GET_PROJECT_INFO_URI, {}, {})
        if needs_current:
            platform = context.get("currentPlatformId")
            if not _compound_project_platform(context, platform):
                raise OperationContractError("INVALID_READBACK", "Compound current-platform binding requires one non-null currentPlatformId matching exactly one project platform.")
            expected = evidence.setdefault("compound_current_platform", platform)
            if not _same_identity(expected, platform):
                raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN", "Current platform changed during compound preparation.")
        else:
            rows = context.get("platforms")
            matches = [row for row in rows if isinstance(row, Mapping) and row.get("name") == platform] if isinstance(rows, list) else []
            if len(matches) != 1 or not _compound_project_platform(context, matches[0].get("id")):
                raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN", "The explicit platform name did not resolve exactly in live project platforms.", details={"platform": platform})
            previous = evidence.setdefault("compound_platform_aliases", {}).setdefault(str(platform), matches[0]["id"])
            if not _same_identity(previous, matches[0]["id"]):
                raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN", "A platform name changed identity during compound preparation.")
            platform = matches[0]["id"]
    scope["platform"] = platform
    # setReference's platform links the reference; its omission is not documented
    # as setProperty's current-platform shorthand. Do not share that inference.
    if kind == "same-guid-property" and version in {"2023.1", "2024.1", "2025.1"}:
        info = prepared.pre_state.get("field_info", {})
        if isinstance(info, Mapping) and info.get("supports", {}).get("unlink") is True and _compound_platform_guid(platform):
            args = {"object": object_id, "property": field, "platform": platform}
            result = read(OBJECT_IS_LINKED_URI, args, {})
            linked = result.get("linked")
            if type(linked) is not bool:
                raise OperationContractError("INVALID_READBACK", "Compound linkage observation requires an explicit linked boolean.")
            evidence.setdefault("compound_linkage_guards", []).append({"args": args, "linked": linked})
            scope["kind"] = "all" if linked else "platform"
    return scope


def _compound_outcome_scopes(prepared: PreparedOperation, *, version: str, read: ReadCall, evidence: dict[str, Any]):
    """Own each materialized field, including Render-induced writes, separately."""
    plan, state = prepared.verification_plan, prepared.pre_state
    kind = plan.get("kind")
    scopes = []
    if kind == 'object-create-graph' and plan.get('list') is not None:
        from .creation_observations import compound_root_list_creation_scope
        try:
            guard = compound_root_list_creation_scope(plan, state)
        except ValueError as exc:
            raise OperationContractError('UNDO_GROUP_CHILD_OBSERVATION_REQUIRED', str(exc)) from exc
        return [{'object_id': plan['parent_id'], 'field': plan['list'], 'kind': 'all', 'platform': None},
            {'object_id': plan['parent_id'], 'field': 'notes', 'kind': 'all', 'platform': None},
            *({'object_id': row['id'], 'field': field, 'kind': 'all', 'platform': None}
                for row in guard['members'] for field in ('name', 'notes'))]
    if kind in {"object-create-graph", "object-set-batch"} and state.get("owned_result_stages"):
        from .creation_observations import compound_source_creation_graphs
        try:
            groups = compound_source_creation_graphs(plan, state)
        except ValueError as exc:
            raise OperationContractError("UNDO_GROUP_CHILD_OBSERVATION_REQUIRED", str(exc)) from exc
        paths = state['owned_result_stages']['prospective_paths']
        from .owned_result_stages import preservation_rows
        def source_key(node):
            path = paths[node['request_path']]
            if path is not None:
                return 'path:' + path.casefold()
            owner_path = paths[node['parent_request_path']]
            if not isinstance(owner_path, str) or node.get('collection') in {None, 'children'}:
                raise OperationContractError('UNDO_GROUP_CHILD_OBSERVATION_REQUIRED', 'Owned List requires its exact ordinary source owner scope.')
            return 'owned-list:' + owner_path.casefold() + ':' + node['collection']
        # The complete fresh tree belongs to its ordinary root (or retained
        # owner's List). Nested opaque members need no invented path scopes.
        scopes = [{"object_id": source_key(node),
            "field": "presence", "kind": "all", "platform": None} for group in groups
            for node in group['nodes'] if node['request_path'] == group['root']] + [
            {'object_id': row['id'], 'field': 'notes', 'kind': 'all', 'platform': None}
            for row, _ in preservation_rows({'verification_plan': plan, 'pre_state': state})]
        for node in plan['nodes']:
            if node.get('existing_target') or node.get('preexisting_id'):
                for kind, fields in (('same-guid-reference', node.get('references', [])),
                        ('same-guid-property', node.get('properties', []))):
                    for field in fields:
                        child = replace(prepared, verification_plan={'kind': kind,
                            'object_id': node.get('preexisting_id') or node['target_id'],
                            'field': field['name'], 'platform': node.get('platform')})
                        scopes.append(_compound_field_outcome_scope(child, version=version, read=read, evidence=evidence))
        by_path = {node['request_path']: node for node in plan['nodes']}
        for profile in state['owned_result_stages'].get('lists', []):
            owner = by_path[profile['owner']]
            if owner.get('existing_target') or owner.get('preexisting_id'):
                scopes.append({'object_id': owner.get('preexisting_id') or owner['target_id'],
                    'field': profile['name'], 'kind': 'all', 'platform': None})
            # Append preserves these exact rows; replacement requires their
            # absence. Neither may compose with a child changing those objects.
            scopes.extend({'object_id': row['id'], 'field': field, 'kind': 'all', 'platform': None}
                for row in profile['before'] for field in ('name', 'notes'))
        from .creation_observations import compound_source_removed_ids
        scopes.extend({'object_id': object_id, 'field': '*', 'kind': 'all', 'platform': None}
            for object_id in sorted(compound_source_removed_ids(plan, state)))
        return scopes
    if kind == "object-create-graph":
        _require_compound_ordinary_creation(prepared)
        from .creation_observations import ordinary_creation_graph
        _, paths = ordinary_creation_graph(plan, state, parent=prepared.resolved_roles.get("parent", {}).get("row"))
        return [{"object_id": "path:" + path.casefold(), "field": "presence", "kind": "all", "platform": None}
            for path in paths.values()]
    elif kind == "object-set-batch":
        nodes = plan.get("nodes", [])
        if (prepared.request.operation != "object.set" or not nodes
                or any(node.get("existing_target") is not True or node.get("preexisting_id") is not None
                    or node.get("import") or node.get("children_request_paths") or node.get("list_request_paths")
                    or node.get("list_snapshots") or node.get("requested_language") for node in nodes)
                or plan.get("replaced_subtree_rows") or plan.get("replaced_list_subtree_rows")):
            raise OperationContractError("UNDO_GROUP_CHILD_OBSERVATION_REQUIRED",
                "Compound object.set currently needs existing-only ordinary fields; graph/List/restoration remain implementation obligations.")
        proofs = state.get("existing_field_observations", [])
        for node in nodes:
            if node.get("requested_name") != node.get("original_name"):
                scopes.append({"object_id": node["target_id"], "field": "name", "platform": None, "kind": "all"})
            if node.get("notes_supplied"):
                scopes.append({"object_id": node["target_id"], "field": "notes", "platform": None, "kind": "all"})
            for field_kind, key in (("same-guid-property", "properties"), ("same-guid-reference", "references")):
                for field in node.get(key, []):
                    if (field_kind == "same-guid-property" and ("value" not in field or not isinstance(field["value"], (str, bool, int, float)))
                            or field_kind == "same-guid-reference" and ("target_id" not in field or not (field["target_id"] is None or isinstance(field["target_id"], str)))):
                        raise OperationContractError("UNDO_GROUP_CHILD_OBSERVATION_REQUIRED", "Compound field union needs its complete observation.")
                    matching = [item for proof in proofs if proof.get("request_path") == node["request_path"]
                        for item in proof.get("fields", []) if item.get("field") == field["name"]]
                    info = matching[0].get("field_info", {}) if len(matching) == 1 else {}
                    child = replace(prepared, verification_plan={"kind": field_kind, "object_id": node["target_id"],
                        "field": field["name"], "platform": node.get("platform")}, pre_state={"field_info": info})
                    scopes.append(_compound_field_outcome_scope(child, version=version, read=read, evidence=evidence))
    elif kind in {"same-guid-property", "same-guid-reference", "object-linked-state"}:
        scopes.append(_compound_field_outcome_scope(prepared, version=version, read=read, evidence=evidence))
    elif kind in {"same-guid-notes", "same-guid-renamed"}:
        scopes.append({"object_id": plan["object_id"], "field": "notes" if kind.endswith("notes") else "name",
            "platform": None, "kind": "all"})
    else:
        scopes.append({"object_id": "business:" + _compound_business_outcome_key(plan), "field": "outcome",
            "platform": None, "kind": "all"})
    # A selected later Render can also write earlier slots. They participate in
    # the same collision algebra as explicit property/object.set declarations.
    for chain in state.get("effect_render_chains", []):
        for item in chain.get("snapshots", []):
            for field in item.get("after_changes", {}):
                matches = [info for info in chain["metadata"]
                    if str(info["scope"].get("object_id")).upper() == str(item["object_id"]).upper() and info["field"] == field]
                info = matches[0]["normalized"] if matches else {}
                child = replace(prepared, verification_plan={"kind": "same-guid-property", "object_id": item["object_id"],
                    "field": field, "platform": chain.get("platform")}, pre_state={"field_info": info})
                scopes.append(_compound_field_outcome_scope(child, version=version, read=read, evidence=evidence))
    return scopes


def prepare_operation(request: OperationRequest, *, read_call: ReadCall, history_resolver=None, copy_proof_context=None, compound_child=False) -> PreparedOperation:
    """Resolve live identities/metadata and build one immutable semantic preview."""

    spec = describe_operation(request.operation)
    reads: list[Mapping[str, Any]] = []

    def read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
        result = read_call(uri, args, options)
        if uri == MODEL_READ_URI and isinstance(result, list):
            reads.append({"uri": uri, "args": dict(args), "options": dict(options), "result": [_json_mapping(row) for row in result]})
            return result
        if not isinstance(result, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                f"Readback for {uri} must be a JSON object.",
                details={"uri": uri, "actual_type": type(result).__name__},
            )
        normalized = dict(result)
        reads.append({"uri": uri, "args": dict(args), "options": dict(options), "result": normalized})
        return normalized

    arguments = dict(request.arguments)
    roles: dict[str, ResolvedObject] = {}
    metadata: dict[str, Any] = {}
    warnings: list[str] = []

    if request.operation == "waapi.undoGroup":
        execution_plan = build_undo_group_execution_plan(request.version, arguments)
        prepared_children: list[Mapping[str, Any]] = []
        platform_outcomes: dict[tuple[str, str], list[tuple[int, Mapping[str, Any]]]] = {}
        for index, child_plan in enumerate(execution_plan["calls"]):
            child_request = parse_operation_request(
                child_plan["child_request"],
                expected_version=request.version,
            )
            if child_request.operation == "waapi.call":
                prepared_children.append(dict(child_plan))
                continue
            child_prepared = prepare_operation(child_request, read_call=read, compound_child=True)
            child_scopes = _compound_outcome_scopes(child_prepared, version=request.version, read=read, evidence=metadata)
            child_scopes.extend({'object_id': object_id, 'field': 'presence', 'kind': 'identity-read', 'platform': None}
                for object_id in sorted({role['row']['id'] for role in child_prepared.resolved_roles.values()}))
            for scope in child_scopes:
                field_key = (_identity_key(scope["object_id"]), str(scope["field"]))
                previous_scopes = platform_outcomes.setdefault(field_key, [])
                matching_scopes = [row for key, rows in platform_outcomes.items()
                    if key[0] == field_key[0] and (key[1] == field_key[1] or '*' in {key[1], field_key[1]})
                    for row in rows]
                for previous_index, previous_scope in matching_scopes:
                    if previous_index == index:
                        continue  # Explicit and induced writes within one sealed child are one outcome.
                    if ('identity-read' in {scope['kind'], previous_scope['kind']}
                            and '*' not in {scope['field'], previous_scope['field']}):
                        continue  # Shared exact identities conflict only with their removal.
                    same_platform = (_same_identity(scope["platform"], previous_scope["platform"])
                        if _compound_platform_guid(scope["platform"]) and _compound_platform_guid(previous_scope["platform"])
                        else scope["platform"] == previous_scope["platform"])
                    if scope["kind"] == "all" or previous_scope["kind"] == "all" or same_platform:
                        raise OperationContractError("UNDO_GROUP_OVERLAPPING_OUTCOME",
                            "Compound children affect the same final field and effective platform scope.",
                            details={"first_index": previous_index, "second_index": index, "field": scope["field"]})
                    if scope["kind"] != "platform" or previous_scope["kind"] != "platform":
                        raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN",
                            "Distinct platform selectors need live unlinked scope evidence before their outcomes can be composed.",
                            details={"first_index": previous_index, "second_index": index,
                                "field": scope["field"], "implementation_obligation": "effective_platform_and_linkage_scope"})
                previous_scopes.append((index, scope))
            child_dispatch = child_prepared.semantic_preview.dispatch_payload()
            if child_dispatch.get("uri") != child_plan["api"]:
                raise OperationContractError(
                    "UNDO_GROUP_INNER_ROUTE_MISMATCH",
                    "Dedicated Undo child preparation changed its exact native URI.",
                    details={"index": index, "operation": child_request.operation},
                )
            prepared_children.append(
                {
                    **dict(child_plan),
                    "args": dict(child_dispatch.get("args", {})),
                    "options": dict(child_dispatch.get("options", {})),
                    "prepared_operation": child_prepared.as_dict(),
                    "request_validation_strength": "dedicated_operation_preparation",
                }
            )
        from .creation_observations import require_compound_creation_scope
        require_compound_creation_scope(prepared_children)
        if any(stage.get('lists') or any('targets' in field for field in stage.get('deferred', []))
                or (child.get('prepared_operation', {}).get('verification_plan', {}).get('kind') == 'object-create-graph'
                    and child['prepared_operation']['verification_plan'].get('list') is not None)
                for child in prepared_children
                for stage in [child.get('prepared_operation', {}).get('pre_state', {}).get('owned_result_stages', {})]):
            warnings.append("This group's verification checks its requested child changes. Undo/redo restoration for created List members remains unobserved; "
                'this source does not provide a supported history expectation receipt. Cancellation is not proof of rollback.')
        from .object_graph_paths import prepare_compound_path_context
        try:
            compound_path_context = prepare_compound_path_context(prepared_children, read=read)
        except ValueError as exc:
            raise OperationContractError('UNDO_GROUP_GRAPH_PATH_DEPENDENCY_UNPROVEN', str(exc)) from exc
        if compound_path_context is not None:
            from .object_graph_paths import compound_phase_arguments
            for index, child in enumerate(prepared_children):
                child['args'] = compound_phase_arguments(prepared_children, index, compound_path_context)
        execution_plan = {
            **execution_plan,
            "calls": prepared_children,
            **({'path_context': compound_path_context} if compound_path_context is not None else {}),
        }
        prepared_plan_size = len(canonical_json_bytes(execution_plan))
        if prepared_plan_size > UNDO_GROUP_MAX_PLAN_BYTES:
            raise OperationContractError(
                "UNDO_GROUP_PLAN_TOO_LARGE",
                "waapi.undoGroup prepared execution plan exceeds the packaged byte limit.",
                details={
                    "size_bytes": prepared_plan_size,
                    "limit_bytes": UNDO_GROUP_MAX_PLAN_BYTES,
                },
            )
        begin = execution_plan["begin"]
        preview = SemanticPreview(
            envelope=SemanticEnvelope(
                uri=str(begin["uri"]),
                args=dict(begin["args"]),
                options=dict(begin["options"]),
                metadata={
                    "compound_operation": "waapi.undoGroup",
                    "execution_plan": execution_plan,
                    "model_authored_code": False,
                },
            ),
            source_note_family="same-connection-undo-group",
            version=request.version,
            requires_destructive_gate=True,
            raw_dispatch_allowed=False,
        )
        verification = {
            "kind": "undo-group-result-schemas",
            "version": request.version,
            "execution_plan": execution_plan,
            "business_state_verified": False,
        }
        cleanup = {
            "kind": "same_connection_cancel_on_inner_failure",
            "cancel": dict(execution_plan["cancel"]),
            "automatic_cleanup": "only_while_group_is_open_after_an_inner_failure",
            "automatic_retry": False,
            "rollback_verified": False,
        }
        metadata["execution_plan"] = execution_plan
    elif request.operation == "waapi.call":
        api, call_args, call_options, execution_contract = _public_call_arguments(
            request.version,
            arguments,
        )
        call_metadata = {"execution_contract": execution_contract, "model_authored_code": False}
        if api == "ak.wwise.core.audio.setConversionPlugin":
            from .conversion_plugin import prepare as prepare_conversion, notice as conversion_notice, ConversionPluginError
            try:
                conversion_plan = prepare_conversion(call_args, read=read, version=request.version)
            except ConversionPluginError as exc:
                raise OperationContractError("INVALID_CONVERSION_PLUGIN_OBSERVATION", str(exc)) from exc
            metadata["conversion_plugin"] = conversion_plan
            call_metadata["conversion_plugin"] = conversion_notice(conversion_plan)
            warnings.append(
                "Conversion setter verification is result_schema_checked with business_state_verified=false. "
                "Actual replacement, platform-to-codec GUID association and other-platform preservation "
                "remain unverified; prior codec properties may reset. No codec GUID or automatic configuration follows.")
        if api == "ak.wwise.core.sound.setActiveSource":
            from .project_setting_business_contracts import active_source_linkage_disclosure
            call_metadata["source_linkage"] = active_source_linkage_disclosure()
            warnings.append("Active-source selection uses existing source linkage and may affect other linked platforms; this operation does not unlink or establish platform isolation.")
        if api == "ak.wwise.core.object.pasteProperties" and "inclusion" in call_args and "exclusion" in call_args:
            call_metadata["paste_selection"] = {
                "verification_strength": "result_schema_only", "business_state_verified": False,
                "boundary": "Combined inclusion/exclusion effect remains unverified; no selection precedence or copied-field effect is promised.",
            }
            warnings.append(
                "Paste submits both documented selection lists; the combined inclusion/exclusion effect remains unverified. "
                "Verification checks the native result schema only, not selection precedence or copied field effects.")
        blend_plan = None
        if api == "ak.wwise.core.blendContainer.addAssignment":
            from .blend_assignment import prepare as prepare_blend, notice, materialize_index, BlendAssignmentError
            try:
                blend_plan = prepare_blend(call_args, read=read, version=request.version)
            except BlendAssignmentError as exc:
                raise OperationContractError("INVALID_BLEND_ASSIGNMENT_OBSERVATION", str(exc)) from exc
            metadata["blend_assignment"] = blend_plan
            call_metadata["blend_assignment"] = notice(blend_plan)
            # Keep the raw request while sealing its documented native effect.
            call_args = materialize_index(call_args, len(blend_plan["before"]["assignments"]))
            if blend_plan["verification_scope"]["unobserved"]:
                warnings.append("Blend assignment execution remains effect-unverified for: " + ", ".join(blend_plan["verification_scope"]["unobserved"]))
        preview = SemanticPreview(
            envelope=SemanticEnvelope(
                uri=api,
                args=call_args,
                options=call_options,
                metadata=call_metadata,
            ),
            source_note_family="public-execution-contract",
            version=request.version,
            requires_destructive_gate=True,
            raw_dispatch_allowed=False,
        )
        verification = _public_call_verification_plan(
            api=api,
            version=request.version,
            args=call_args,
            strategy=str(execution_contract["verification_strategy"]),
            result_projection=(
                arguments.get("result_projection")
                if isinstance(arguments.get("result_projection"), Mapping)
                else None
            ),
        )
        if api == TRANSPORT_EXECUTE_ACTION_URI:
            from .transport_action import snapshot as transport_action_snapshot
            try:
                metadata["transport_action_before"] = transport_action_snapshot(call_args, version=request.version, read=read)
            except (ValueError, SemanticValidationError) as exc:
                raise OperationContractError("INVALID_TRANSPORT_OBSERVATION", str(exc)) from exc
            verification["before"] = metadata["transport_action_before"]
        if api in {LOG_ADD_ITEM_URI, LOG_CLEAR_URI}:
            from .runtime_log_effects import channel_snapshot
            host = read(GET_INFO_URI, {}, {})
            if type(host.get("isCommandLine")) is not bool:
                raise OperationContractError("INVALID_LOG_OBSERVATION", "Log verification requires the actual host kind.")
            try:
                before = channel_snapshot(read_call(LOG_GET_URI, {"channel": verification["channel"]}, {}), version=request.version)
            except OperationContractError:
                raise
            except (ValueError, SemanticValidationError) as exc:
                raise OperationContractError("INVALID_LOG_OBSERVATION", "Log prestate did not match its pinned native schema.") from exc
            if before["outcome"] != "complete":
                raise OperationContractError("LOG_OBSERVATION_TOO_LARGE", "Log prestate exceeds the bounded complete-channel observation policy.", details=before)
            verification["console"] = host["isCommandLine"]
            verification['native_observation_support'] = runtime_log_observation_support(host)
            if host['isCommandLine'] and verification['native_observation_support']['state'] == 'supported' and api == LOG_ADD_ITEM_URI:
                from .runtime_inspection_business_contracts import CONSOLE_LOG_ADD_OBSERVER
                verification['console_add_observer'] = dict(CONSOLE_LOG_ADD_OBSERVER)
                warnings.append('Console add subscribes before one execution, waits at most 5 seconds for an exact matching addition event (64 events, 64 KiB per event), then unsubscribes. No exclusive writer or continuing contents proof.')
            elif host['isCommandLine'] and verification['native_observation_support']['state'] != 'supported':
                warnings.append('This Console build has no established log observation support; native acknowledgment does not prove an addition or removal (WG-80630, available from2025.1.4).')
            metadata["log_channel_before"] = before
            warnings.append("Log verification compares one bounded channel observation; concurrent identical messages cannot be attributed, and continuing channel state is unverified.")
        if blend_plan is not None:
            verification = {"kind": "blend-assignment", "uri": api, "version": request.version, **blend_plan}
        if api == SAVE_CAPTURE_URI:
            try:
                verification = prepare_capture_artifact(call_args, arguments["io_root"], execution_contract["io_audit"], request.version)
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
            warnings.append("Capture save verifies only a nonempty created or content-changed destination and bounded output-directory file preservation. Native capture format and capture-data completeness remain unverified.")
        if api == "ak.wwise.core.sound.setActiveSource":
            source_guard, source_rows = _observe_active_source_plugin_binding(call_args["sound"], call_args["source"], read=read)
            if source_guard is not None:
                from .project_setting_business_contracts import active_source_native_limitations
                for limitation in active_source_native_limitations(request.version):
                    if (source_guard["source"]["classId"] == limitation["source_class_id"]
                            and ("platform" not in call_args or request.version == "2022.1")):
                        host = read(GET_INFO_URI, {}, {})
                        native_version = host.get("version")
                        build = (".".join(str(native_version.get(key)) for key in ("year", "major", "minor", "build"))
                                 if isinstance(native_version, Mapping) else None)
                        if host.get("isCommandLine") is True and build == limitation["observed_native_build"]:
                            if "platform" in call_args:
                                context = read(GET_PROJECT_INFO_URI, {}, {})
                                current = context.get("currentPlatformId")
                                if not _compound_project_platform(context, current):
                                    raise OperationContractError("INVALID_READBACK",
                                        "Current project platform requires one exact catalog identity.")
                                platform = next(row for row in context["platforms"]
                                    if isinstance(row, Mapping) and _same_identity(row.get("id"), current))
                                name = platform.get("name")
                                if not isinstance(name, str) or not name.strip():
                                    raise OperationContractError("INVALID_READBACK",
                                        "Current project platform requires its observed name.")
                                if call_args["platform"] != name:
                                    continue
                            raise OperationContractError(
                                "VERSION_BEHAVIOR_BOUNDARY",
                                "This Console build rejected Tone source selection in its current "
                                "platform view. This request made no change.",
                                details={"api": api, "version": request.version, **limitation},
                            )
                metadata["active_source_plugin_binding"] = source_guard
                roles.update({role: ResolvedObject(identity=ObjectIdentity(id=source_guard[role]["id"]),
                    object=source_guard[role]["id"], resolution="live-exact-id", row=source_guard[role]) for role in ("sound", "source")})
        if api in {REMOTE_CONNECT_URI, REMOTE_DISCONNECT_URI}:
            from .remote_transition import remote_connection_snapshot
            try:
                metadata["remote_connection_before"] = remote_connection_snapshot(request.version, read)
            except (ValueError, SemanticValidationError) as exc:
                raise OperationContractError("INVALID_REMOTE_CONNECTION_OBSERVATION", str(exc)) from exc


        if arguments.get("history_binding") is not None:
            from .edit_history_business import observe_history_state, history_summary, REFERENCE_CONTRACT
            observed = None
            try:
                history = arguments["history_binding"]
                if history.get("contract") == REFERENCE_CONTRACT:
                    if history_resolver is None:
                        raise ValueError("History reference requires its owning Gateway resolver")
                    history = history_resolver(api, request.version, history)
                if history["source_receipt"] is not None:
                    observed = observe_history_state(history, after_action=False, read=read)
                    if not observed["matches"]:
                        raise ValueError("Current scoped state differs from the owned history expectation")
            except ValueError as exc:
                raise OperationContractError("HISTORY_EXPECTATION_CHANGED", str(exc), details={
                    "readbacks": getattr(exc, "readbacks", []),
                    **({"history_observation": observed} if observed is not None else {}),
                }) from exc
            metadata["history_binding"] = dict(history)
            metadata["history_expectation"] = history_summary(history)
            preview = SemanticPreview(envelope=SemanticEnvelope(uri=api, args=call_args, options=call_options,
                metadata={**dict(preview.envelope.metadata), "history_expectation": metadata["history_expectation"]}),
                source_note_family="latest-project-history", version=request.version,
                requires_destructive_gate=True, raw_dispatch_allowed=False)
            verification = {"kind": "history-scoped-effect" if history["source_receipt"] is not None else "history-result-schema-only", "uri": api, "version": request.version,
                "history_binding": dict(history)}
        if arguments.get("provider_profile_binding") is not None:
            from .source_control_profiles import check_profile
            try:
                check_profile(arguments["provider_profile_binding"])
            except ValueError as exc:
                raise OperationContractError("SOURCE_CONTROL_PROFILE_PROOF_REQUIRED", str(exc)) from exc
            metadata["provider_profile_binding"] = dict(arguments["provider_profile_binding"])
            verification = {"kind": "source-control-provider-protected", "uri": api, "version": request.version}
        if arguments.get("source_control_binding") is not None:
            from .source_control_object_files import observe_object_file_binding
            try:
                observed = observe_object_file_binding(api, arguments["source_control_binding"], read=read)
                if observed != arguments["source_control_binding"]:
                    raise ValueError("The selected object identity or file accessor changed before Preview")
            except ValueError as exc:
                raise OperationContractError("SOURCE_CONTROL_OBJECT_FILE_BINDING_CHANGED", str(exc)) from exc
            metadata["source_control_binding"] = observed
            from .source_control_object_files import observe_bound_file_state
            try:
                metadata["source_control_file_state"] = observe_bound_file_state(api, observed)
            except ValueError as exc:
                raise OperationContractError("SOURCE_CONTROL_OBJECT_FILE_BINDING_CHANGED", str(exc)) from exc
        if api in CLI_PROJECT_FILE_URIS:
            try:
                effect = prepare_cli_project_effect(api, call_args, execution_contract['io_audit'], request.version)
                if effect is not None:
                    metadata['cli_project_effect'] = effect
                    optional_none = effect.get('model_before', {}).get('optional_none_state_materialization')
                    if optional_none is not None:
                        from .console_media_ids import none_state_notice
                        preview = replace(preview, envelope=replace(preview.envelope, metadata={
                            **dict(preview.envelope.metadata), 'optional_none_state_materialization': none_state_notice(optional_none)}))
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if api in PROJECT_CREATE_URIS:
            try:
                verification = prepare_console_project_creation(call_args, execution_contract['io_audit'], request.version, uri=api)
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if api == 'ak.wwise.console.project.open':
            try:
                verification = prepare_console_project_open(call_args, execution_contract['io_audit'], request.version)
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if api == TONE_URI:
            try:
                verification = prepare_tone_verification(call_args, execution_contract['io_audit'], request.version)
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if api in MODEL_OPERATIONS:
            verification = {"kind": "authoring-model-state", "uri": api, "version": request.version,
                "binding": dict(arguments["model_binding"]), "native_args": dict(call_args)}
            if api == 'ak.wwise.ui.model.setState':
                query = state_query_from_assignments(call_args)
                try:
                    metadata['model_state_before'] = canonical_state_result(read(MODEL_READ_URI, query, {}), query)
                except ValueError as exc:
                    raise OperationContractError('INVALID_MODEL_STATE_OBSERVATION', str(exc)) from exc
        if api in LAYOUT_MUTATION_URIS:
            try:
                validate_layout = layout_live_binding_validator(read=read)
                validate_layout(arguments['layout_binding'])
            except ValueError as exc:
                raise OperationContractError('STALE_LAYOUT_IDENTITY', str(exc)) from exc
            current = read('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
            if not isinstance(current.get('name'), str):
                raise OperationContractError('INVALID_READBACK', 'Current layout name was omitted; cannot prepare layout switching')
            metadata['layout_original_current'] = dict(current)
            verification = {'kind': 'authoring-layout-state', 'uri': api, 'version': request.version,
                'expected_name': call_args.get('name', arguments['layout_binding']['layout_name'])}
            if api == LAYOUT_RESET_URI:
                try:
                    metadata['layout_reset_catalog'] = reset_selection_observation(
                        arguments['layout_binding'], read=read, validate=validate_layout)
                except ValueError as exc:
                    raise OperationContractError('STALE_LAYOUT_RESET_SELECTION', str(exc)) from exc
                verification.update(kind='authoring-layout-reset-observation',
                    selected_names=list(dict.fromkeys(call_args.get('layouts', []))),
                    reset_scope=arguments['layout_binding']['reset_request']['scope'],
                    effect_boundary='Native defaults and omission/empty selection scope are not certified; #188 remains open')
                preview = SemanticPreview(envelope=SemanticEnvelope(uri=api, args=call_args, options=call_options,
                    metadata={**dict(preview.envelope.metadata), 'reset_selection_scope': verification['reset_scope'],
                        'effect_boundary': verification['effect_boundary']}), source_note_family='authoring-layout-reset',
                    version=request.version, requires_destructive_gate=True, raw_dispatch_allowed=False)
            elif api == LAYOUT_SET_URI:
                try:
                    metadata['layout_target_absence'] = require_layout_absence(call_args['name'], read=read)
                except ValueError as exc:
                    raise OperationContractError('LAYOUT_REGISTRATION_COLLISION', str(exc)) from exc
                try:
                    metadata['layout_blueprint_view_catalog'] = blueprint_view_catalog(arguments['layout_binding'], read=read)
                except ValueError as exc:
                    raise OperationContractError('INVALID_LAYOUT_BLUEPRINT_VIEW_TYPE', str(exc)) from exc
                verification['expected_layout'] = dict(call_args['layout'])
            elif api == LAYOUT_REMOVE_URI:
                try:
                    metadata['layout_factory_names'] = dict(require_temporary_layout(call_args['name'], read=read))
                except ValueError as exc:
                    raise OperationContractError('FACTORY_LAYOUT_REMOVAL_FORBIDDEN', str(exc)) from exc
            elif api == LAYOUT_GET_OR_CREATE_URI:
                binding = arguments['layout_binding']
                try:
                    if current['name'] != binding['layout_name']:
                        raise ValueError('View creation requires its discovered layout to be current; switch and inspect again')
                    observed = view_creation_observation(binding, read=read)
                except ValueError as exc:
                    raise OperationContractError('INVALID_LAYOUT_VIEW_SCOPE', str(exc)) from exc
                metadata['layout_view_prestate'] = observed
                verification.update(expected_name=binding['layout_name'], view_type=call_args['name'],
                    coordinates={field: call_args[field] for field in ('posX', 'posY') if field in call_args},
                    existing_view_ids=[row['viewID'] for row in observed['instances'] if row['viewName'] == call_args['name']])
            elif api == LAYOUT_SPLITTER_URI:
                binding = arguments['layout_binding']
                try:
                    if current['name'] != binding['layout_name']:
                        raise ValueError('Splitter movement requires its discovered layout to be current')
                    observed = splitter_state_observation(binding, read=read)
                except ValueError as exc:
                    raise OperationContractError('INVALID_LAYOUT_SPLITTER_SCOPE', str(exc)) from exc
                metadata['layout_splitter_prestate'] = observed
                verification.update(splitter_id=call_args['id'], axis=observed['axis'], parent_id=observed['parent_id'],
                    rectangle_before=observed['rectangle'], pixel_delta=call_args['delta'],
                    preserved_view_identities=layout_view_identities(observed['instances']))
            elif api in {LAYOUT_CLOSE_URI, LAYOUT_UNDOCK_URI, LAYOUT_DOCK_URI}:
                binding = arguments['layout_binding']
                if current['name'] != binding['layout_name']:
                    raise OperationContractError('INVALID_LAYOUT_VIEW_SCOPE', 'Changing a view requires its discovered layout to be current')
                try:
                    observed_view = validate_layout_view_binding(binding, read=read)
                except ValueError as exc:
                    raise OperationContractError('STALE_LAYOUT_IDENTITY', str(exc)) from exc
                verification.update(expected_name=binding['layout_name'], view_id=call_args['viewID'])
                if api == LAYOUT_DOCK_URI:
                    try:
                        dock_state = dock_state_observation(binding, read=read)
                    except ValueError as exc:
                        raise OperationContractError('INVALID_LAYOUT_DOCK_TARGET', str(exc)) from exc
                    metadata['layout_dock_prestate'] = dock_state
                    verification.update(view_type=observed_view['viewName'], target_id=call_args['targetID'],
                        target_kind=dock_state['target']['kind'], dock_side=call_args['side'],
                        target_previous_ids=layout_subtree_ids(dock_state['target']['observation']),
                        preserved_view_identities=layout_view_identities(dock_state['instances']))
                if api == LAYOUT_UNDOCK_URI:
                    verification.update(view_type=observed_view['viewName'],
                        coordinates={field: call_args[field] for field in ('posX', 'posY') if field in call_args})
        cleanup = build_transaction_cleanup_spec(
            api,
            call_args,
            execution_contract,
        )
        soundengine_role_specs = {
            "ak.soundengine.postEvent": (("event", "event", "Event"),),
            "ak.soundengine.executeActionOnEvent": (
                ("event", "event", "Event"),
            ),
            "ak.soundengine.seekOnEvent": (("event", "event", "Event"),),
            "ak.soundengine.setState": (
                ("stateGroup", "state_group", "StateGroup"),
                ("state", "state", "State"),
            ),
            "ak.soundengine.setSwitch": (
                ("switchGroup", "switch_group", "SwitchGroup"),
                ("switchState", "switch", "Switch"),
            ),
            "ak.soundengine.postTrigger": (
                ("trigger", "trigger", "Trigger"),
            ),
            "ak.soundengine.setRTPCValue": (
                ("rtpc", "game_parameter", "GameParameter"),
            ),
            "ak.soundengine.resetRTPCValue": (
                ("rtpc", "game_parameter", "GameParameter"),
            ),
            "ak.soundengine.loadBank": (
                ("soundBank", "sound_bank", "SoundBank"),
            ),
            "ak.soundengine.unloadBank": (
                ("soundBank", "sound_bank", "SoundBank"),
            ),
        }
        for argument_name, role_name, expected_type in soundengine_role_specs.get(
            api, ()
        ):
            resolved = _resolve_identity(
                {"kind": "id", "value": call_args.get(argument_name)},
                role=role_name,
                read=read,
            )
            if resolved.row.get("type") != expected_type:
                raise OperationContractError(
                    "INVALID_IDENTITY",
                    f"SoundEngine {role_name} target must remain {expected_type}.",
                    details={
                        "id": resolved.object,
                        "actual_type": resolved.row.get("type"),
                    },
                )
            roles[role_name] = resolved
        if api == "ak.soundengine.setGameObjectAuxSendValues":
            aux_rows = call_args.get("auxSendValues")
            if not isinstance(aux_rows, list):
                raise OperationContractError(
                    "INVALID_IDENTITY",
                    "SoundEngine auxiliary sends must remain one bounded row list.",
                )
            for index, row in enumerate(aux_rows, start=1):
                aux_bus_id = row.get("auxBus") if isinstance(row, Mapping) else None
                role_name = f"aux_bus_{index}"
                resolved = _resolve_identity(
                    {"kind": "id", "value": aux_bus_id},
                    role=role_name,
                    read=read,
                )
                if resolved.row.get("type") != "AuxBus":
                    raise OperationContractError(
                        "INVALID_IDENTITY",
                        "SoundEngine auxiliary send target must remain an AuxBus.",
                        details={
                            "id": resolved.object,
                            "actual_type": resolved.row.get("type"),
                        },
                    )
                roles[role_name] = resolved
        for group_role, value_role in (
            ("state_group", "state"),
            ("switch_group", "switch"),
        ):
            if group_role not in roles or value_role not in roles:
                continue
            group_path = roles[group_role].row.get("path")
            value_path = roles[value_role].row.get("path")
            if (
                not isinstance(group_path, str)
                or not isinstance(value_path, str)
                or value_path.rsplit("\\", 1)[0] != group_path
            ):
                raise OperationContractError(
                    "INVALID_IDENTITY",
                    f"SoundEngine {value_role} must remain a direct child of {group_role}.",
                    details={
                        "group_id": roles[group_role].object,
                        "value_id": roles[value_role].object,
                    },
                )
        if api in {"ak.soundengine.setState", "ak.soundengine.setSwitch"}:
            is_state = api.endswith("setState")
            if request.version != "2021.1" and (is_state or "gameObject" in call_args):
                group_field = "stateGroup" if is_state else "switchGroup"
                verification = {
                    "kind": "soundengine-state-effect", "uri": api, "version": request.version,
                    "getter_uri": "ak.soundengine.getState" if is_state else "ak.soundengine.getSwitch",
                    "getter_args": {group_field: call_args[group_field],
                        **({"gameObject": call_args["gameObject"]} if not is_state else {})},
                    "getter_options": {"return": ["id"]},
                    "expected_value_id": call_args["state" if is_state else "switchState"],
                    "observation_delay_seconds": 0.01,
                }
            else:
                verification["business_observation_boundary"] = (
                    "Matching 2021.1 WAAPI state/switch observer remains unresolved; SDK Query APIs exist but are not a Gateway route."
                    if request.version == "2021.1" else
                    "The setter's omitted transport-game-object scope is not proven equal to the getter's omitted scope."
                )
                warnings.append(verification["business_observation_boundary"])
        metadata["execution_contract"] = execution_contract
    elif request.operation in {
        "lua.executeCliFile",
        "lua.executeCoreFile",
        "lua.executeCoreInline",
    }:
        preview, workflow_state, verification, cleanup = _prepare_lua_execution(
            request,
            arguments=arguments,
        )
        metadata.update(workflow_state)
    elif request.operation in {"debug.setAsserts", "debug.setAutomationMode"}:
        preview, workflow_state, verification, cleanup = _prepare_debug_mode_change(
            request,
            arguments=arguments,
        )
        metadata.update(workflow_state)
    elif request.operation in {
        "debug.restartWaapiServers",
        "debug.testAssert",
        "debug.testCrash",
    }:
        preview, workflow_state, verification, cleanup = _prepare_debug_host_control(
            request,
            arguments=arguments,
        )
        metadata.update(workflow_state)
    elif request.operation == "object.create":
        preview, workflow_roles, workflow_state, verification, cleanup = operation_object_create.prepare(
            request,
            arguments=arguments,
            read=read,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    elif request.operation == "object.createPlugin":
        (
            preview,
            workflow_roles,
            workflow_state,
            verification,
            cleanup,
        ) = operation_plugin_creation.prepare(
            request,
            arguments=arguments,
            read=read,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    elif request.operation == "object.set":
        preview, workflow_roles, workflow_state, verification, cleanup = _prepare_object_set(
            request,
            arguments=arguments,
            read=read,
            stage_new_graphs=compound_child,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    elif request.operation == "object.setLinked":
        preview, workflow_roles, workflow_state, verification, cleanup = operation_platform_link.prepare(
            request,
            arguments=arguments,
            read=read,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    elif request.operation == "object.setRTPC":
        preview, workflow_roles, workflow_state, verification, cleanup = operation_rtpc.prepare(
            request,
            arguments=arguments,
            read=read,
            prepare_graph=_prepare_object_set,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    elif request.operation in UI_COMMAND_OPERATIONS:
        preview, workflow_state, verification, cleanup = (
            _prepare_ui_command_operation(
                request,
                arguments=arguments,
                read=read,
            )
        )
        metadata.update(workflow_state)
    elif request.operation == "ui.captureScreen":
        preview, verification, cleanup = _prepare_ui_capture_screen(
            request,
            arguments=arguments,
        )
    elif request.operation == "object.delete":
        preview, roles, metadata, verification, cleanup = operation_delete.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation in {"object.copy", "object.move"}:
        preview, roles, metadata, verification, cleanup = operation_transfer.prepare(
            request, arguments=arguments, read=read, copy_proof_context=copy_proof_context,
        )
    elif request.operation in {"object.setName", "object.setNotes"}:
        preview, roles, metadata, verification, cleanup = operation_object_text.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation in {"object.setProperty", "object.setReference"}:
        preview, roles, metadata, verification, cleanup = operation_object_fields.prepare(
            request, arguments=arguments, read=read,
        )
    elif request.operation == "audio.import":
        preview, workflow_roles, workflow_state, verification, cleanup = _prepare_audio_import(
            request,
            arguments=arguments,
            read=read,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    elif request.operation == "audio.importTabDelimited":
        preview, workflow_roles, workflow_state, verification, cleanup = _prepare_audio_import_tab_delimited(
            request,
            arguments=arguments,
            read=read,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    elif request.operation in {
        "soundbank.generate",
        "soundbank.convertExternalSources",
        "soundbank.processDefinitionFiles",
    }:
        preview, workflow_roles, workflow_state, verification, cleanup = _prepare_closed_soundbank_operation(
            request,
            arguments=arguments,
            read=read,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    elif request.operation == "soundbank.setInclusions":
        preview, workflow_roles, workflow_state, verification, cleanup = _prepare_soundbank_inclusions(
            request,
            arguments=arguments,
            read=read,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    elif request.operation in SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS:
        preview, workflow_roles, workflow_state, verification, cleanup = switch_assignment.prepare(
            request,
            arguments=arguments,
            read=read,
            resolve_identity=_resolve_identity,
        )
        roles.update(workflow_roles)
        metadata.update(workflow_state)
    else:  # pragma: no cover - parse_operation_request closes this branch.
        raise OperationContractError("OPERATION_BOUNDARY", f"No preparer exists for {request.operation}.")

    if request.operation in {"object.create", "object.set"}:
        operation_graph_guard.prepare_control_surface(
            request=request, arguments=arguments, metadata=metadata, roles=roles,
            read=read, warnings=warnings,
        )

    if "voice_source_staging" in arguments:
        from .voice_source_staging import prepare as prepare_staging, projection as staging_projection
        metadata["voice_source_staging"] = prepare_staging(arguments["voice_source_staging"], read)
        preview = replace(preview, evidence_plan=(*preview.evidence_plan,
            {"staged_completion": staging_projection(arguments["voice_source_staging"])}))
    if isinstance(copy_proof_context, Mapping) and copy_proof_context.get('save_origin') is not None:
        from .source_copy_proof import ORIGIN, SAVE, revalidate_origin
        origin = copy_proof_context['save_origin']
        if request.operation != 'waapi.call' or request.arguments != {'api': SAVE, 'args': {}, 'options': {}}:
            raise OperationContractError('INVALID_SOURCE_COPY_SAVE', 'Generated Save cannot alter the fixed versioned request')
        revalidate_origin(origin, copy_proof_context, read=read, verify_copy=verify_prepared_operation)
        metadata[ORIGIN] = origin
    operation_graph_guard.apply_saved_boundaries(
        metadata=metadata, verification=verification, compound_child=compound_child, warnings=warnings,
    )
    return PreparedOperation(
        request=request,
        semantic_preview=preview,
        resolved_roles={name: value.as_dict() for name, value in roles.items()},
        preflight_reads=tuple(reads),
        pre_state={name: dict(value.row) for name, value in roles.items()} | metadata,
        verification_plan=verification,
        cleanup=persistent_project_cleanup(cleanup),
        warnings=tuple(warnings),
    )


def prepare_object_set_batch_check(
    request: OperationRequest,
    *,
    read_call: ReadCall,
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
        if uri == MODEL_READ_URI and isinstance(result, list):
            reads.append({"uri": uri, "args": dict(args), "options": dict(options), "result": [_json_mapping(row) for row in result]})
            return result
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


def _prepare_ui_command_operation(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any], dict[str, Any]]:
    host_platform: str | None = None
    live_host_info: dict[str, Any] | None = None
    if request.operation == "ui.commands.register" or (
        request.operation == "ui.commands.unregister"
        and "commands" in arguments
    ):
        live_host_info = dict(read(GET_INFO_URI, {}, {}))
        host_platform = _ui_command_host_platform(live_host_info)
    plan = _build_ui_command_operation_plan(
        request,
        arguments=arguments,
        host_platform=host_platform,
    )
    dispatch = plan["dispatch"]
    preview = SemanticPreview(
        envelope=SemanticEnvelope(
            uri=str(dispatch["uri"]),
            args=dict(dispatch["arguments"]),
            options=dict(dispatch["options"]),
            metadata={
                "authoring_host_required": True,
                "host_platform_source": (
                    "live ak.wwise.core.getInfo.platform"
                    if host_platform is not None
                    else None
                ),
                "model_authored_code": False,
                "ui_command_plan_sha256": plan["plan_sha256"],
            },
        ),
        source_note_family="authoring-ui-command",
        version=request.version,
        requires_destructive_gate=True,
        raw_dispatch_allowed=False,
    )
    state: dict[str, Any] = {"ui_command_plan": plan}
    if live_host_info is not None:
        state["ui_command_live_host"] = {
            "isCommandLine": live_host_info.get("isCommandLine"),
            "platform": live_host_info.get("platform"),
            "mapped_host_platform": host_platform,
        }
    verification = {
        "kind": "ui-command-plan",
        "plan": plan,
        "version": request.version,
        "business_state_verified": request.operation
        in {"ui.commands.register", "ui.commands.unregister"},
    }
    return preview, state, verification, dict(plan["cleanup"])


def _build_ui_command_operation_plan(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    host_platform: str | None = None,
) -> dict[str, Any]:
    try:
        if request.operation == "ui.commands.execute":
            optional: dict[str, Any] = {}
            for field_name in ("objects", "platforms", "value", "files"):
                if field_name in arguments:
                    optional[field_name] = arguments[field_name]
            plan = build_ui_command_execute_plan(
                version=request.version,
                command=arguments.get("command"),
                **optional,
            )
        elif request.operation == "ui.commands.register":
            if host_platform is None:
                raise OperationContractError(
                    "HOST_PLATFORM_UNAVAILABLE",
                    "ui.commands.register requires a platform derived from live getInfo.",
                )
            plan = build_ui_commands_register_plan(
                version=request.version,
                host_platform=host_platform,
                commands=arguments.get("commands"),
                source_authority=arguments.get("source_authority"),
            )
        elif request.operation == "ui.commands.unregister":
            if "commands" in arguments:
                if host_platform is None:
                    raise OperationContractError(
                        "HOST_PLATFORM_UNAVAILABLE",
                        "Descriptor-backed ui.commands.unregister requires a platform derived from live getInfo.",
                    )
                plan = build_ui_commands_unregister_descriptors_plan(
                    version=request.version,
                    host_platform=host_platform,
                    commands=arguments.get("commands"),
                    source_authority=arguments.get("source_authority"),
                )
            else:
                plan = build_ui_commands_unregister_existing_plan(
                    version=request.version,
                    command_ids=arguments.get("command_ids"),
                    acknowledgement=arguments.get("acknowledgement"),
                )
        else:  # pragma: no cover - the public operation registry is closed.
            raise OperationContractError(
                "UNKNOWN_OPERATION",
                f"Unknown UI-command operation {request.operation!r}.",
            )
    except UiCommandContractError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details=exc.details,
        ) from exc
    return validate_ui_command_plan(plan)


def _ui_command_host_platform(live_info: Mapping[str, Any]) -> str:
    if live_info.get("isCommandLine") is not False:
        raise OperationContractError(
            "AUTHORING_HOST_REQUIRED",
            "Wwise Authoring UI commands require a live Authoring host, not WwiseConsole.",
            details={
                "is_command_line": live_info.get("isCommandLine"),
                "required_host": "wwise-authoring",
            },
        )
    platform = live_info.get("platform")
    if not isinstance(platform, str):
        raise OperationContractError(
            "HOST_PLATFORM_UNAVAILABLE",
            "Wwise Authoring getInfo did not return a usable platform.",
            details={"platform": platform, "supported": ["x64", "win32", "macosx"]},
        )
    normalized = platform.strip().casefold()
    mapped = {
        "x64": "windows",
        "win32": "windows",
        "macosx": "macos",
    }.get(normalized)
    if mapped is None:
        raise OperationContractError(
            "HOST_PLATFORM_UNAVAILABLE",
            "Wwise Authoring reported a platform that the closed command-registration adapter does not support.",
            details={
                "platform": platform,
                "supported": ["x64", "win32", "macosx"],
            },
        )
    return mapped


def _prepare_lua_execution(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any], dict[str, Any]]:
    try:
        if request.operation in {"lua.executeCliFile", "lua.executeCoreFile"}:
            source_proof = seal_isolated_lua_file(
                arguments.get("script_file"),
                io_root=arguments.get("io_root"),
                source_authority=arguments.get("source_authority"),
            )
            reserved = (
                CLI_LUA_RESERVED_FIELDS
                if request.operation == "lua.executeCliFile"
                else CORE_LUA_RESERVED_FIELDS
            )
            wa_args = normalize_lua_wa_args(
                arguments.get("wa_args"),
                reserved_fields=reserved,
            )
            dispatch_args: dict[str, Any] = dict(wa_args)
            dispatch_args[
                "lua-script"
                if request.operation == "lua.executeCliFile"
                else "luaScript"
            ] = source_proof["file"]["path"]
            if "watchdog_seconds" in arguments:
                watchdog = arguments.get("watchdog_seconds")
                if (
                    request.operation != "lua.executeCliFile"
                    or request.version not in {"2024.1", "2025.1"}
                    or isinstance(watchdog, bool)
                    or not isinstance(watchdog, int)
                    or watchdog < 0
                ):
                    raise DebugLuaContractError(
                        "UNAVAILABLE_IN_VERSION",
                        "watchdog_seconds is accepted only as a non-negative integer in Wwise 2024.1-2025.1.",
                        details={"version": request.version},
                    )
                dispatch_args["watchdog-timeout"] = watchdog
        else:
            source_proof = seal_inline_lua_source(
                arguments.get("lua_code"),
                io_root=arguments.get("io_root"),
                source_authority=arguments.get("source_authority"),
            )
            wa_args = normalize_lua_wa_args(
                arguments.get("wa_args"),
                reserved_fields=CORE_LUA_RESERVED_FIELDS,
            )
            dispatch_args = {**wa_args, "luaString": arguments["lua_code"]}
    except DebugLuaContractError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details=exc.details,
        ) from exc

    uri = (
        CLI_EXECUTE_LUA_URI
        if request.operation == "lua.executeCliFile"
        else CORE_EXECUTE_LUA_URI
    )
    try:
        io_audit = validate_isolated_io(
            version=request.version,
            uri=uri,
            args=dispatch_args,
            options={},
            io_root=source_proof["io_root"],
        ).as_dict()
    except IOPolicyError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details={"io_policy": exc.as_dict()},
        ) from exc
    preview = _closed_operation_preview(
        uri=uri,
        args=dispatch_args,
        options={},
        version=request.version,
        family="explicit-user-code",
        metadata={
            "explicit_user_lua": True,
            "source_authority": LUA_SOURCE_AUTHORITY,
            "source_kind": source_proof["kind"],
            "source_sha256": (
                source_proof["file"]["sha256"]
                if source_proof["kind"] == "file"
                else source_proof["sha256"]
            ),
            "io_audit": io_audit,
            "automatic_retry": False,
        },
    )
    state = {
        "lua_source_proof": source_proof,
        "lua_wa_args": wa_args,
        "lua_io_audit": io_audit,
        "implicit_side_effect_confinement": "not_proven",
    }
    verification = {
        "kind": "result-schema",
        "uri": uri,
        "version": request.version,
        "strategy": "explicit-user-lua-result-schema",
        "business_state_verified": False,
    }
    cleanup = {
        "kind": "none",
        "automatic": False,
        "automatic_retry": False,
        "side_effects_reversible": False,
        "note": (
            "Lua may mutate project, runtime, UI, or filesystem state. The "
            "gateway seals source provenance but cannot infer or roll back its effects."
        ),
    }
    return preview, state, verification, cleanup


def _prepare_debug_mode_change(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any], dict[str, Any]]:
    enable = arguments.get("enable")
    if not isinstance(enable, bool):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"{request.operation} enable must be a JSON boolean.",
        )
    uri = (
        DEBUG_ENABLE_ASSERTS_URI
        if request.operation == "debug.setAsserts"
        else DEBUG_ENABLE_AUTOMATION_MODE_URI
    )
    preview = _closed_operation_preview(
        uri=uri,
        args={"enable": enable},
        options={},
        version=request.version,
        family="debug-runtime",
        metadata={
            "process_wide_mode_change": True,
            "state_readback_available": False,
            "automatic_retry": False,
        },
    )
    state = {
        "debug_mode_request": {
            "uri": uri,
            "enable": enable,
            "pre_state": "unavailable",
        }
    }
    verification = {
        "kind": "result-schema",
        "uri": uri,
        "version": request.version,
        "strategy": "debug-mode-result-schema-only",
        "business_state_verified": False,
    }
    cleanup = {
        "kind": "manual-only",
        "automatic": False,
        "automatic_retry": False,
        "inverse_call_promised": False,
        "note": (
            "The endpoint exposes no state getter. enableAsserts is ref-counted, "
            "so an inverse call is not treated as verified rollback."
        ),
    }
    return preview, state, verification, cleanup


def _prepare_debug_host_control(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any], dict[str, Any]]:
    contract = {
        "debug.restartWaapiServers": {
            "uri": DEBUG_RESTART_WAAPI_SERVERS_URI,
            "acknowledge": "restart_waapi_servers",
            "expected_disconnect": True,
            "process_expectation": "wwise_process_remains_running_waapi_servers_restart",
        },
        "debug.testAssert": {
            "uri": DEBUG_TEST_ASSERT_URI,
            "acknowledge": "trigger_debug_assert",
            "expected_disconnect": False,
            "process_expectation": "assert_handler_or_dialog_is_host_build_dependent",
        },
        "debug.testCrash": {
            "uri": DEBUG_TEST_CRASH_URI,
            "acknowledge": "crash_wwise_process",
            "expected_disconnect": True,
            "process_expectation": "wwise_process_termination",
        },
    }[request.operation]
    if arguments:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"{request.operation} accepts no caller-authored native fields.",
        )
    preview = _closed_operation_preview(
        uri=str(contract["uri"]),
        args={},
        options={},
        version=request.version,
        family="dangerous-host-control",
        metadata={
            "dangerous_host_control": True,
            "acknowledgement": contract["acknowledge"],
            "expected_disconnect": contract["expected_disconnect"],
            "process_expectation": contract["process_expectation"],
            "automatic_retry": False,
        },
    )
    state = {
        "host_control": {
            "operation": request.operation,
            **contract,
            "process_observation": "not_performed_by_gateway",
        }
    }
    verification = {
        "kind": "host-control-terminal",
        "uri": contract["uri"],
        "version": request.version,
        "expected_disconnect": contract["expected_disconnect"],
        "process_expectation": contract["process_expectation"],
        "generic_verify_allowed": False,
        "business_state_verified": False,
    }
    cleanup = {
        "kind": "none",
        "automatic": False,
        "automatic_retry": False,
        "reconnect": False,
        "process_cleanup": False,
    }
    return preview, state, verification, cleanup


def _prepare_ui_capture_screen(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any]]:
    dispatch_args: dict[str, Any] = {}
    if "view_name" in arguments:
        dispatch_args["viewName"] = _non_empty_string(
            arguments.get("view_name"),
            field="view_name",
        )
    if "view_channel" in arguments:
        channel = arguments.get("view_channel")
        if isinstance(channel, bool) or not isinstance(channel, int) or not 1 <= channel <= 4:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "ui.captureScreen view_channel must be an integer from 1 through 4.",
            )
        dispatch_args[
            "viewSyncGroup"
            if request.version == "2021.1"
            else "viewSelectionChannel"
        ] = channel
    if "rect" in arguments:
        rect = arguments.get("rect")
        if not isinstance(rect, Mapping):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "ui.captureScreen rect must be a JSON object.",
            )
        dispatch_args["rect"] = dict(rect)
    preview = _closed_operation_preview(
        uri="ak.wwise.ui.captureScreen",
        args=dispatch_args,
        options={},
        version=request.version,
        family="ui",
        metadata={
            "stable_request_adapter": True,
            "view_channel_wire_field": (
                "viewSyncGroup"
                if request.version == "2021.1"
                else "viewSelectionChannel"
            ),
        },
    )
    verification = {
        "kind": "ui-capture-screen-result",
        "version": request.version,
        "max_base64_chars": 1024 * 1024,
    }
    cleanup = {
        "kind": "none",
        "automatic": False,
        "automatic_retry": False,
    }
    return preview, verification, cleanup


def _prepare_audio_import(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    raw_imports = _mapping_sequence(arguments.get("imports"), field="imports")
    raw_defaults = arguments.get("defaults")
    if raw_defaults is not None and not isinstance(raw_defaults, Mapping):
        raise OperationContractError("INVALID_ARGUMENT", "defaults must be a JSON object.")
    resolved_imports = [dict(row) for row in raw_imports]
    resolved_defaults = dict(raw_defaults) if isinstance(raw_defaults, Mapping) else None
    location_roles: dict[str, ResolvedObject] = {}

    def resolve_location(scope: dict[str, Any], *, role: str) -> None:
        if "import_location" not in scope:
            return
        resolved = _resolve_identity(
            scope.get("import_location"),
            role=role,
            read=read,
        )
        _require_import_parent(
            resolved,
            index=0,
            version=request.version,
        )
        path = resolved.row.get("path")
        if not isinstance(path, str) or not path.startswith("\\"):
            raise OperationContractError(
                "INVALID_READBACK",
                f"{role} must expose an absolute Wwise path.",
            )
        scope["import_location"] = path
        location_roles[role] = resolved

    if resolved_defaults is not None:
        resolve_location(resolved_defaults, role="defaults.import_location")
    for index, row in enumerate(resolved_imports):
        resolve_location(row, role=f"imports[{index}].import_location")

    operation = arguments.get("import_operation", "createNew")
    try:
        plan = build_audio_import_plan(
            resolved_imports,
            version=request.version,
            import_operation=str(operation),
            defaults=resolved_defaults,
            auto_add_to_source_control=arguments.get(
                "auto_add_to_source_control",
                False,
            ),
            auto_check_out_to_source_control=arguments.get(
                "auto_check_out_to_source_control"
            ),
        )
    except ImportContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    preview, roles, state, verification, cleanup = _prepare_closed_import_plan(
        request,
        source_operation="audio.import",
        plan=plan,
        read=read,
    )
    return (
        preview,
        {**location_roles, **roles},
        state,
        verification,
        cleanup,
    )


def _prepare_audio_import_tab_delimited(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    location = _resolve_identity(arguments.get("import_location"), role="import_location", read=read)
    _require_import_parent(
        location,
        index=0,
        version=request.version,
    )
    location_path = location.row.get("path")
    if not isinstance(location_path, str):
        raise OperationContractError("INVALID_READBACK", "import_location must expose an absolute path.")
    guid_roles: dict[str, ResolvedObject] = {}

    def resolve_guid_target(guid: str) -> Mapping[str, Any]:
        role = f"tab_guid_targets[{len(guid_roles)}]"
        resolved = _resolve_identity({"kind": "id", "value": guid}, role=role, read=read)
        if not isinstance(resolved.row.get("path"), str):
            raise OperationContractError("INVALID_READBACK", "A GUID TSV target must expose an absolute canonical path.")
        guid_roles[role] = resolved
        return resolved.row

    try:
        plan = parse_tab_delimited_import_file(
            arguments.get("import_file"),
            version=request.version,
            import_location=location_path,
            resolve_guid_target=resolve_guid_target,
            import_language=str(arguments.get("import_language")),
            import_operation=str(arguments.get("import_operation", "createNew")),
            auto_add_to_source_control=arguments.get(
                "auto_add_to_source_control",
                False,
            ),
            auto_check_out_to_source_control=arguments.get(
                "auto_check_out_to_source_control"
            ),
        )
    except ImportContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    dispatch_args = dict(plan["dispatch_args"])
    dispatch_args["importLocation"] = location.object
    plan = {**plan, "dispatch_args": dispatch_args}
    prepared = _prepare_closed_import_plan(
        request,
        source_operation="audio.importTabDelimited",
        plan=plan,
        read=read,
    )
    preview, roles, state, verification, cleanup = prepared
    roles = {"import_location": location, **guid_roles, **roles}
    return preview, roles, state, verification, cleanup


def _prepare_import_dynamic_fields(
    request: OperationRequest,
    *,
    source_operation: str,
    raw_targets: Sequence[Mapping[str, Any]],
    dispatch_args: Mapping[str, Any],
    read: ReadCall,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, ResolvedObject]]:
    """Validate and materialize native ``@Property`` import fields.

    The public request never contains a raw ``@`` key.  Property/reference
    tokens are checked against live class-scoped metadata, references are
    resolved to canonical IDs, and only then are the trusted WAAPI keys added
    to ``audio.import`` rows.  Tab-delimited files already contain their wire
    columns, so this path validates and seals their typed readback oracle
    without rewriting the proven input file.
    """

    if source_operation not in {"audio.import", "audio.importTabDelimited"}:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Unknown closed import operation for dynamic-field validation.",
        )
    targets = [dict(row) for row in raw_targets]
    # The packaged catalog is discovery evidence, not mutation authority.
    # Resolve the class id from the connected Wwise instance.  The gateway
    # wraps this exact read with the session-bound metadata cache, so repeated
    # previews avoid another WAAPI round trip without accepting stale
    # cross-build or plug-in-specific type metadata.
    type_catalog = _read_object_type_catalog(read)
    property_info_cache: dict[
        tuple[str, str, str],
        PropertyInfoMetadataRecord,
    ] = {}
    identity_cache: dict[bytes, ResolvedObject] = {}
    roles: dict[str, ResolvedObject] = {}

    raw_dispatch_rows = dispatch_args.get("imports")
    if source_operation == "audio.import":
        if (
            not isinstance(raw_dispatch_rows, list)
            or len(raw_dispatch_rows) != len(targets)
            or not all(isinstance(row, Mapping) for row in raw_dispatch_rows)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "audio.import dynamic fields require one dispatch row per target.",
            )
        dispatch_rows = [dict(row) for row in raw_dispatch_rows]
    else:
        dispatch_rows = []

    def property_info(class_id: int, name: str) -> PropertyInfoMetadataRecord:
        return _read_property_info_cached(
            read,
            cache=property_info_cache,
            class_id=class_id,
            name=name,
        )

    def resolve_reference(identity: Mapping[str, Any], *, role: str) -> ResolvedObject:
        try:
            cache_key = canonical_json_bytes(dict(identity))
        except (TypeError, ValueError) as exc:
            raise OperationContractError(
                "INVALID_IDENTITY",
                f"{role} identity is not canonical JSON.",
            ) from exc
        cached = identity_cache.get(cache_key)
        if cached is None:
            cached = _resolve_identity(
                identity,
                role=role,
                read=read,
                identity_cache=identity_cache,
            )
            identity_cache[cache_key] = cached
        roles[role] = cached
        return cached

    for index, target in enumerate(targets):
        requested_type = target.get("requested_object_type", "Sound")
        if not isinstance(requested_type, str):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "An import target has a malformed requested object type.",
                details={"index": index, "requested_type": requested_type},
            )
        metadata_type = _import_metadata_object_type(
            requested_type,
            version=request.version,
        )
        type_info = _resolve_object_type(metadata_type, catalog=type_catalog)
        if (
            request.version == "2025.1"
            and _object_type_token(requested_type) == "actormixer"
            and _object_type_token(type_info.name) != "propertycontainer"
        ):
            raise OperationContractError(
                "INVALID_OBJECT_TYPE",
                "Wwise 2025.1 ActorMixer imports must resolve through the live PropertyContainer metadata row.",
                details={
                    "requested": requested_type,
                    "resolved": type_info.as_dict(),
                },
            )
        target["metadata_object_type"] = type_info.name
        target["metadata_class_id"] = type_info.class_id
        target["class_metadata"] = [type_info.as_dict()]
        if _is_explicit_import_source_target(target, source_operation):
            owner_type = _resolve_object_type("Sound", catalog=type_catalog)
            target["source_owner_class_id"] = owner_type.class_id
            target["class_metadata"].append(owner_type.as_dict())
        if target.get("media_expected") is True or target.get("localized_owner_only") is True:
            source_type = _resolve_import_audio_source_class(request.version, catalog=type_catalog)
            target["audio_source_class_id"] = source_type.class_id
            target["class_metadata"].append(source_type.as_dict())

        raw_properties = target.get("requested_properties", [])
        raw_references = target.get("requested_references", [])
        raw_dynamic = target.get("requested_dynamic_fields", [])
        if not isinstance(raw_properties, list) or not all(
            isinstance(item, Mapping) for item in raw_properties
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Import property descriptors are malformed.",
                details={"index": index},
            )
        if not isinstance(raw_references, list) or not all(
            isinstance(item, Mapping) for item in raw_references
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Import reference descriptors are malformed.",
                details={"index": index},
            )
        if not isinstance(raw_dynamic, list) or not all(
            isinstance(item, Mapping) for item in raw_dynamic
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Tab-delimited dynamic-field descriptors are malformed.",
                details={"index": index},
            )

        property_requests: list[dict[str, Any]] = [
            {"name": item.get("name"), "value": item.get("value"), "source": "request"}
            for item in raw_properties
        ]
        reference_requests: list[dict[str, Any]] = [
            {"name": item.get("name"), "target": item.get("target"), "source": "request"}
            for item in raw_references
        ]
        for dynamic_index, item in enumerate(raw_dynamic):
            name = item.get("name")
            kind = item.get("kind")
            value = item.get("value")
            if (
                not isinstance(name, str)
                or kind not in {"property", "reference", "auto"}
                or not isinstance(value, str)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A tab-delimited dynamic field lacks a closed name, kind, or value.",
                    details={"index": index, "dynamic_index": dynamic_index},
                )
            info = property_info(type_info.class_id, name)
            is_reference = _metadata_is_reference(info)
            if kind == "property" and is_reference:
                raise OperationContractError(
                    "INVALID_PROPERTY",
                    "A Property[...] column resolves to live reference metadata.",
                    details={"index": index, "name": name},
                )
            if kind == "reference" and not is_reference:
                raise OperationContractError(
                    "INVALID_REFERENCE",
                    "A Reference[...] column resolves to live property metadata.",
                    details={"index": index, "name": name},
                )
            if is_reference:
                reference_requests.append(
                    {
                        "name": name,
                        "target": _tab_import_reference_identity(
                            value,
                            field=f"targets[{index}].dynamic[{dynamic_index}]",
                        ),
                        "source": "tab",
                    }
                )
            else:
                _require_tab_import_property_admission(
                    version=request.version,
                    metadata_type=type_info.name,
                    metadata_class_id=type_info.class_id,
                    info=info,
                    row_number=target.get("row_number"),
                    header=item.get("header"),
                )
                property_requests.append(
                    {
                        "name": name,
                        "value": _coerce_tab_import_property_value(
                            info,
                            value,
                            field=f"targets[{index}].dynamic[{dynamic_index}]",
                        ),
                        "source": "tab",
                    }
                )

        property_specs: list[dict[str, Any]] = []
        property_info_by_name: dict[str, PropertyInfoMetadataRecord] = {}
        seen_fields: set[str] = set()
        for property_index, descriptor in enumerate(property_requests):
            name = descriptor.get("name")
            if not isinstance(name, str) or not name:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "An import property descriptor lacks a name.",
                    details={"index": index, "property_index": property_index},
                )
            key = name.casefold()
            if key in seen_fields:
                raise OperationContractError(
                    "DUPLICATE_FIELD",
                    "An import target assigns one property/reference more than once.",
                    details={"index": index, "name": name},
                )
            seen_fields.add(key)
            info = property_info(type_info.class_id, name)
            _require_object_property_value(info, descriptor.get("value"))
            property_info_by_name[key] = info
            property_specs.append(
                {
                    "name": info.name,
                    "value": descriptor.get("value"),
                    "metadata_type": info.type,
                    "source": descriptor.get("source"),
                }
            )

        from .effect_render_conditions import legacy_import_owner
        legacy_render = legacy_import_owner(version=request.version, class_id=type_info.class_id, properties=property_specs)
        if legacy_render:
            target["legacy_effect_render"] = True
        reference_specs: list[dict[str, Any]] = []
        derived_properties: dict[str, Any] = {}
        for reference_index, descriptor in enumerate(reference_requests):
            name = descriptor.get("name")
            identity = descriptor.get("target")
            if not isinstance(name, str) or not name or not isinstance(identity, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "An import reference descriptor lacks a name or closed identity.",
                    details={"index": index, "reference_index": reference_index},
                )
            key = name.casefold()
            if key in seen_fields:
                raise OperationContractError(
                    "DUPLICATE_FIELD",
                    "An import target assigns one property/reference more than once.",
                    details={"index": index, "name": name},
                )
            seen_fields.add(key)
            info = property_info(type_info.class_id, name)
            _require_object_reference_metadata(info)
            activation_properties = () if legacy_render else _apply_reference_activation_dependencies(
                info,
                read=read,
                class_id=type_info.class_id,
                property_specs=property_specs,
                property_info_by_name=property_info_by_name,
                derived_properties=derived_properties,
                request_path=f"targets[{index}].references[{reference_index}]",
                property_info_cache=property_info_cache,
            )
            resolved = resolve_reference(
                identity,
                role=f"targets[{index}].references[{reference_index}].target",
            )
            _require_reference_target_allowed(info, resolved)
            reference_spec: dict[str, Any] = {
                "name": info.name,
                "target_id": resolved.object,
                "source": descriptor.get("source"),
            }
            if activation_properties:
                reference_spec["activation_properties"] = list(
                    activation_properties
                )
            reference_specs.append(reference_spec)

        if source_operation == "audio.importTabDelimited":
            explicitly_supplied = {
                str(item.get("name")).casefold()
                for item in property_requests
                if isinstance(item.get("name"), str)
            }
            missing_activation_columns = sorted(
                name
                for name in derived_properties
                if name.casefold() not in explicitly_supplied
            )
            if (missing_activation_columns and target.get("localized_owner_only") is True
                    and dispatch_args.get("importOperation") == "useExisting"):
                # The exact existing owner is resolved below. An unchanged TSV
                # may omit activators only when its live state already satisfies
                # them; validated_properties retains their prewrite/verify guard.
                target["required_existing_activation"] = missing_activation_columns
            elif missing_activation_columns:
                raise OperationContractError(
                    "TAB_REFERENCE_DEPENDENCY_REQUIRES_COLUMN",
                    "A tab-delimited reference requires explicit Boolean activation property columns.",
                    details={
                        "index": index,
                        "missing_properties": missing_activation_columns,
                    },
                )

        if ((source_operation == "audio.import" or target.get("localized_owner_fields") is True)
                and _localized_import_read_language(target.get("requested_language")) is not None
                and (property_specs or reference_specs)):
            target["localized_owner_field_metadata"] = [
                property_info(type_info.class_id, name).as_dict()
                for name in sorted({spec["name"] for spec in [*property_specs, *reference_specs]})
            ]
        if property_specs:
            target["validated_properties"] = property_specs
        if reference_specs:
            target["validated_references"] = reference_specs
        targets[index] = target

    trusted_dispatch = dict(dispatch_args)
    if source_operation == "audio.import":
        trusted_dispatch["imports"] = dispatch_rows
    return targets, trusted_dispatch, roles


def _localized_source_snapshot(owner_id: str, *, read: ReadCall,
                               preserve_media_version: str | None = None) -> dict[str, Any]:
    """Bound language-specific source identity without language-ambiguous paths."""
    if not isinstance(owner_id, str) or not _PLUGIN_GUID.fullmatch(owner_id):
        raise OperationContractError("INVALID_READBACK", "Voice source owner must be a canonical GUID.")
    fields = ["id", "name", "type", "classId", "path", "parent", "audioSource:language"]
    if preserve_media_version is not None:
        if preserve_media_version not in SUPPORTED_WWISE_VERSION_KEYS:
            raise OperationContractError("INVALID_PREVIEW", "Owner-only TSV Source media preservation requires a supported version.")
        fields.extend(["notes", "originalWavFilePath" if preserve_media_version == "2021.1" else "originalFilePath"])
    rows = _rows(read(
        OBJECT_GET_URI,
        {"waql": f'from object "{owner_id}" select children take {operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES + 1}'},
        {"return": fields},
    ))
    if len(rows) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
        raise OperationContractError("LOCALIZED_SOURCE_LIMIT_EXCEEDED", "Voice source discovery exceeded its bounded child limit.")
    seen: set[str] = set()
    for row in rows:
        object_id = row.get("id")
        if (
            not isinstance(object_id, str)
            or not _PLUGIN_GUID.fullmatch(object_id)
            or str(object_id).casefold() in seen
            or not _same_identity(_reference_identity(row.get("parent")), owner_id)
            or not isinstance(row.get("path"), str)
            or not isinstance(row.get("name"), str)
            or not isinstance(row.get("type"), str)
            or not row["type"]
        ):
            raise OperationContractError("INVALID_READBACK", "Voice source discovery returned malformed or unrelated children.")
        if _object_type_token(row.get("type")) == "audiofilesource":
            language = row.get("audioSource:language")
            if not isinstance(language, Mapping) or not isinstance(language.get("name"), str) or not language["name"]:
                raise OperationContractError("INVALID_READBACK", "An AudioFileSource must disclose its exact language.")
        seen.add(str(object_id).casefold())
    snapshot = {"owner_id": owner_id, "rows": sorted(rows, key=lambda row: row["id"].casefold())}
    if preserve_media_version is not None:
        media_proofs = []
        for source in snapshot["rows"]:
            if _object_type_token(source.get("type")) != "audiofilesource":
                continue
            if not isinstance(source.get("notes"), str):
                raise OperationContractError("INVALID_READBACK", "Owner-only TSV Source preservation requires exact Notes.")
            try:
                file_field = "originalWavFilePath" if preserve_media_version == "2021.1" else "originalFilePath"
                proof = import_regular_file_proof(_localize_waapi_file_path(source.get(file_field)),
                    field=f"existing localized Source {file_field}")
            except ImportContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
            media_proofs.append({"source_id": source["id"], **proof})
        snapshot.update({"preserve_media_version": preserve_media_version, "media_proofs": media_proofs})
    return snapshot


def _localized_import_source_preservation(before: Mapping[str, Any], after: Mapping[str, Any],
                                          targets: Sequence[Mapping[str, Any]]) -> tuple[bool, dict[str, Any]]:
    """Preserve the complete owner collection around exact table-owned writes.

    Media/hash and requested Source Notes/placement outcomes are independently
    checked by each media target's verifier. All other Source fields and files
    retain their sealed prestate, including when another row owns that write.
    """
    owner_id = before["owner_id"]
    before_rows = {row["id"].casefold(): row for row in before["rows"]}
    after_rows = {row["id"].casefold(): row for row in after["rows"]}
    planned: dict[str, set[str]] = {}
    retired_ids: set[str] = set()
    planned_after_ids: set[str] = set()
    replaced_owner_paths = {target["explicit_source_owner_path"] for target in targets
        if _same_identity(target.get("replaced_source_owner_id"), owner_id)}
    if replaced_owner_paths:
        retired_ids.update(before_rows)
    for target in targets:
        if target.get("media_expected") is not True:
            continue
        snapshot = target.get("localized_source_snapshot", {})
        if (not _same_identity(snapshot.get("owner_id"), owner_id)
                and str(target.get("expected_audio_file_source_result_path", "")).rpartition("\\")[0] not in replaced_owner_paths):
            continue
        if target.get("ordinary_source_replaces_existing") is True or target.get("table_source_replaces_existing") is True:
            retired_ids.add(str(target["preexisting_id"]).casefold())
        source_id = target.get("localized_audio_file_source_id")
        for key, row in {**before_rows, **after_rows}.items():
            if source_id is not None:
                matches = _same_identity(row["id"], source_id)
            else:
                matches = (row.get("path") == target.get("expected_audio_file_source_result_path")
                    and _import_language_name(row.get("audioSource:language")) == target.get("requested_language"))
            if not matches:
                continue
            fields = planned.setdefault(key, set())
            if key in after_rows:
                planned_after_ids.add(key)
            fields.update(("originalFilePath", "originalWavFilePath"))
            if ("requested_audio_source_notes" in target
                    or target.get("requested_notes_destination") == "audio_file_source" and "requested_notes" in target
                    or "explicit_source_owner" in target and "requested_notes" in target):
                fields.add("notes")
    rows_ok = set(after_rows) == ((set(before_rows) - retired_ids) | planned_after_ids)
    for key, row in before_rows.items():
        if key in retired_ids:
            continue
        ignored = planned.get(key, set())
        expected = {field: value for field, value in row.items() if field not in ignored}
        actual = {field: value for field, value in after_rows.get(key, {}).items() if field not in ignored}
        rows_ok = rows_ok and actual == expected
    before_proofs = {row["source_id"].casefold(): row for row in before.get("media_proofs", [])
        if row["source_id"].casefold() not in planned and row["source_id"].casefold() not in retired_ids}
    after_proofs = {row["source_id"].casefold(): row for row in after.get("media_proofs", []) if row["source_id"].casefold() not in planned}
    return rows_ok and before_proofs == after_proofs, {"planned_source_ids": sorted(planned),
        "before": before, "after": after}


def _seal_tab_owner_field_metadata(target: dict[str, Any], *, read: ReadCall) -> None:
    metadata_fields = []
    for expected in target.get("localized_owner_field_metadata", []):
        observed = _read_property_info(read, object_id=target["preexisting_id"], name=expected["name"]).as_dict()
        if not _native_snapshot_equal(observed, expected):
            raise OperationContractError("INVALID_METADATA", "Localized owner field metadata differs from its validated class metadata.",
                details={"field": expected["name"], "expected": expected, "actual": observed})
        metadata_fields.append(observed)
    if metadata_fields:
        target["condition_metadata_guard"] = {"object_id": target["preexisting_id"], "fields": metadata_fields}


def _localized_generated_source_path(target: Mapping[str, Any], filename_path: str | None) -> str | None:
    """Disambiguate only a Gateway-owned ordinary explicit Source child name.

    Native explicit objectPath lookup is not scoped by importLanguage. Reuse
    an existing deterministic language child first, even if an earlier filename
    collision has disappeared. Otherwise keep the filename child when free or
    already selected-language, or use the safe deterministic language suffix.
    The new exact path is still required absent (or bound to its existing
    selected-language GUID) by the normal snapshot and drift guards.
    """
    snapshot = target.get("localized_source_snapshot")
    language = _localized_import_read_language(target.get("requested_language"))
    if not isinstance(filename_path, str) or language is None or not isinstance(snapshot, Mapping):
        return filename_path
    rows = snapshot.get("rows", [])
    generated_path = filename_path + "__" + hashlib.sha256(language.encode("utf-8")).hexdigest()[:12]
    existing = [row for row in rows if row.get("path") == generated_path
        and _object_type_token(row.get("type")) == "audiofilesource"
        and _import_language_name(row.get("audioSource:language")) == language]
    if len(existing) > 1:
        raise OperationContractError("AMBIGUOUS_LOCALIZED_SOURCE", "The generated language Source binding is ambiguous.",
            details={"path": generated_path, "language": language, "candidate_count": len(existing)})
    if existing:
        source = existing[0]
        if (not _same_identity(_reference_identity(source.get("parent")), target.get("preexisting_id"))
                or not _object_class_matches(source.get("classId"), target.get("audio_source_class_id"))
                or source.get("name") != generated_path.rpartition("\\")[2]):
            raise OperationContractError("INVALID_READBACK", "The generated language Source must retain its exact owner, class, path and name.")
        return generated_path
    collisions = [row for row in rows if str(row.get("path", "")).casefold() == filename_path.casefold()]
    if not collisions or any(_object_type_token(row.get("type")) == "audiofilesource"
            and _import_language_name(row.get("audioSource:language")) == language for row in collisions):
        return filename_path
    return generated_path


def _bind_localized_import_source(target: dict[str, Any], *, read: ReadCall, derive_source_name: bool = False, preserve_media_version: str | None = None) -> str | None:
    """Bind exact language/filename identity independently of native import form."""
    language = target.get("requested_language")
    snapshot = _localized_source_snapshot(str(target["preexisting_id"]), read=read, preserve_media_version=preserve_media_version)
    target["localized_source_snapshot"] = snapshot
    if derive_source_name:
        target["expected_audio_file_source_result_path"] = _localized_generated_source_path(
            target, target.get("expected_audio_file_source_result_path"))
    matching_sources = [source for source in snapshot["rows"]
                        if source.get("path") == target.get("expected_audio_file_source_result_path")
                        and _object_type_token(source.get("type")) == "audiofilesource"
                        and source["audioSource:language"]["name"] == language]
    if len(matching_sources) > 1:
        raise OperationContractError(
            "AMBIGUOUS_LOCALIZED_SOURCE", "More than one AudioFileSource matches this Voice filename and language.",
            details={"object_id": target["preexisting_id"], "language": language,
                     "source_path": target.get("expected_audio_file_source_result_path"),
                     "candidate_count": len(matching_sources)},
        )
    localized_active_source = matching_sources[0]["id"] if matching_sources else None
    if any(_object_type_token(source.get("type")) == "audiofilesource"
            and not _object_class_matches(source.get("classId"), target.get("audio_source_class_id"))
            for source in snapshot["rows"]):
        raise OperationContractError("INVALID_READBACK", "Existing localized source class differs from live semantic metadata.")
    target["localized_source_snapshot"] = snapshot
    target["localized_audio_file_source_id"] = localized_active_source
    return localized_active_source


def _existing_sfx_source_snapshot(owner_id: str, *, version: str, read: ReadCall) -> dict[str, Any]:
    """Seal bounded Sound children with version-pinned source placement accessors."""
    if not isinstance(owner_id, str) or not _PLUGIN_GUID.fullmatch(owner_id) or version not in SUPPORTED_WWISE_VERSION_KEYS:
        raise OperationContractError("INVALID_PREVIEW", "Existing SFX source snapshot lacks a canonical owner and supported version.")
    rows = _rows(read(
        OBJECT_GET_URI,
        {"waql": f'from object "{owner_id}" select children take {operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES + 1}'},
        {"return": ["id", "name", "type", "classId", "path", "parent",
                    "originalWavFilePath" if version == "2021.1" else "originalFilePath", "audioSource:language"]},
    ))
    if len(rows) > operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES:
        raise OperationContractError("SFX_SOURCE_LIMIT_EXCEEDED", "SFX source discovery exceeded its bounded child limit.")
    seen: set[str] = set()
    for row in rows:
        object_id = row.get("id")
        if (not isinstance(object_id, str) or not _PLUGIN_GUID.fullmatch(object_id) or str(object_id).casefold() in seen
                or not _same_identity(_reference_identity(row.get("parent")), owner_id)
                or not isinstance(row.get("path"), str)
                or not isinstance(row.get("name"), str)
                or not isinstance(row.get("type"), str) or not row["type"]):
            raise OperationContractError("INVALID_READBACK", "SFX source discovery returned malformed or unrelated children.")
        seen.add(str(object_id).casefold())
    return {"owner_id": owner_id, "version": version, "rows": sorted(rows, key=lambda row: row["id"].casefold())}


def _legacy_sfx_active_source(
    sound: Mapping[str, Any], snapshot: Mapping[str, Any], *, source_class: Any,
) -> str:
    """Join the current SFX read view by complete native file paths, never filename."""
    field = "sound:originalWavFilePath"
    if field not in sound:
        raise OperationContractError("INVALID_READBACK", "The SFX Sound omitted its current original-file path.")
    if sound[field] is None:
        raise OperationContractError("AMBIGUOUS_SFX_SOURCE", "The SFX Sound has no observable active original-file path.")
    try:
        selected = parse_absolute_host_path(sound[field]).comparison_key()
        matches = []
        for source in snapshot["rows"]:
            if _object_type_token(source.get("type")) != "audiofilesource":
                continue
            language = source.get("audioSource:language")
            if (not _object_class_matches(source.get("classId"), source_class)
                    or not isinstance(language, Mapping) or language.get("name") != "SFX"):
                raise OperationContractError("INVALID_READBACK", "The SFX source collection has an invalid file-source class or language.")
            key = parse_absolute_host_path(source.get("originalWavFilePath")).comparison_key()
            if key == selected:
                matches.append(source["id"])
    except HostPathError as exc:
        raise OperationContractError("INVALID_PROJECT_CONTEXT", "The current SFX file-path join requires complete canonical absolute paths.") from exc
    if len(matches) != 1:
        raise OperationContractError("AMBIGUOUS_SFX_SOURCE", "The current SFX original-file path must identify exactly one direct AudioFileSource.",
                                     details={"matching_source_count": len(matches)})
    return matches[0]


def _normalize_existing_sfx_imports(
    targets: list[dict[str, Any]], dispatch_args: Mapping[str, Any],
    originals_context: Mapping[str, Any], *, version: str, read: ReadCall,
) -> dict[str, Any]:
    rows = [dict(row) for row in dispatch_args["imports"]]
    originals = Path(_import_originals_root_from_context(originals_context, version=version))
    for target, row in zip(targets, rows, strict=True):
        before = target.get("pre_state_rows", [])
        if (target.get("requested_language") != "SFX" or not target.get("media_expected")
                or len(before) != 1 or _object_type_token(before[0].get("type")) != "sound"):
            continue
        active = before[0].get("activeSource")
        snapshot = None
        if version == "2021.1":
            snapshot = _existing_sfx_source_snapshot(target["preexisting_id"], version=version, read=read)
        if active is None and not before[0].get("sound:originalWavFilePath") and not (snapshot and snapshot["rows"]):
            if snapshot is not None:
                target["empty_sfx_source_snapshot"] = snapshot
            continue  # An existing empty Sound has no source placement to preserve.
        source_id = _reference_identity(active)
        if version != "2021.1" and (not isinstance(source_id, str) or not _PLUGIN_GUID.fullmatch(source_id)):
            raise OperationContractError("INVALID_READBACK", "An existing SFX Sound has a malformed active Source identity.")
        if snapshot is None:
            snapshot = _existing_sfx_source_snapshot(target["preexisting_id"], version=version, read=read)
        matching = [source for source in snapshot["rows"]
                    if source.get("path") == target.get("expected_audio_file_source_result_path")
                    and _object_type_token(source.get("type")) == "audiofilesource"]
        if len(matching) != 1 or (source_id is not None and not _same_identity(matching[0].get("id"), source_id)):
            raise OperationContractError("AMBIGUOUS_SFX_SOURCE", "Existing SFX media must resolve to its one exact active AudioFileSource.")
        source = matching[0]
        if not _object_class_matches(source.get("classId"), target.get("audio_source_class_id")):
            raise OperationContractError("INVALID_READBACK", "Existing SFX source class differs from its sealed live semantic class.")
        source_id = source["id"]
        language = source.get("audioSource:language")
        if not isinstance(language, Mapping) or language.get("name") != "SFX":
            raise OperationContractError("INVALID_READBACK", "The existing AudioFileSource must belong to SFX.")
        original = _secure_import_filesystem_path(
            Path(_localize_waapi_file_path(source.get("originalWavFilePath" if version == "2021.1" else "originalFilePath"))),
            field="existing SFX originalFilePath", require_directory=False,
        )
        try:
            relative = original.relative_to(originals / "SFX")
        except ValueError as exc:
            raise OperationContractError("UNSAFE_ORIGINALS_PATH", "Existing SFX media must remain inside the live Originals/SFX root.") from exc
        source_proof = target["source_file"]
        requested_filename = (PureWindowsPath(source_proof.get("relative_path", "")).name
            if source_proof.get("kind") == "inline_base64" else Path(source_proof.get("path", "")).name)
        if original.name != requested_filename:
            raise OperationContractError("SFX_SOURCE_FILENAME_MISMATCH", "Existing SFX replacement must retain its attested source filename.")
        if version == "2021.1":
            active_id = _legacy_sfx_active_source(before[0], snapshot, source_class=target.get("audio_source_class_id"))
            if not _same_identity(source_id, active_id):
                raise OperationContractError("AMBIGUOUS_SFX_SOURCE", "Existing SFX media must resolve to its one exact active AudioFileSource.")
        subfolder = "\\".join(relative.parent.parts)
        if subfolder:
            subfolder = normalize_originals_subfolder(subfolder, field="existing SFX Originals subfolder")
        supplied = row.get("originalsSubFolder")
        if supplied is not None and supplied != subfolder:
            raise OperationContractError("SFX_SOURCE_PLACEMENT_CONFLICT", "Existing SFX replacement cannot change its attested Originals subfolder.")
        if subfolder:
            row["originalsSubFolder"] = subfolder
            target["requested_originals_subfolder"] = subfolder
        target["existing_sfx_source_id"] = source_id
        target["existing_sfx_source_snapshot"] = snapshot
        if version == "2021.1":
            try:
                target["existing_sfx_source_file_proof"] = import_regular_file_proof(str(original), field="existing SFX active original")
            except ImportContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    return {**dict(dispatch_args), "imports": rows}


def _import_requires_explicit_source(target: Mapping[str, Any]) -> bool:
    if _object_type_token(target.get("requested_object_type")) == "audiofilesource":
        return False  # The terminal native target already is the exact Source.
    return target.get("media_expected") is True and (
        bool(target.get("validated_properties") or target.get("validated_references"))
        or isinstance(target.get("switch_assignment_binding"), Mapping)
        or isinstance(target.get("dialogue_association_binding"), Mapping)
        or (bool(target.get("pre_state_rows"))
            and _localized_import_read_language(target.get("requested_language")) is not None
            and "requested_audio_source_notes" in target)
        or (
            _object_type_token(target.get("metadata_object_type")) == "musictrack"
            and isinstance(target.get("expected_audio_file_source_result_path"), str)
        )
    )


def _materialize_audio_import_dynamic_rows(
    *,
    dispatch_args: Mapping[str, Any],
    targets: Sequence[Mapping[str, Any]],
    version: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Materialize Sound/MusicTrack fields onto their native owner.

    A native import row whose final object is an implicitly created
    ``AudioFileSource`` applies ``@Property`` and ``@Reference`` fields to that
    source, not to the requested Sound/Track. The public contract remains one
    logical row per target. Internally, a media row with dynamic object fields
    is therefore expanded into an ordered structure row followed by an
    explicit ``AudioFileSource`` media row, while the WAAPI call count remains
    exactly one. MusicTrack media always uses an explicit source: importing
    onto an already-created Track path alone can silently create no media.
    Bound Switch and Dialogue associations also belong on that owner row, including when
    reuse targets a Source GUID and no property/reference/Event was requested.
    Events on an exact existing source binding likewise require a separate
    owner row: an AudioFileSource cannot be the Event Action's Sound target.
    Localized Audio Source notes also use the explicit Source row so their
    native notes field is bound to the requested Source rather than its owner.
    """

    raw_rows = dispatch_args.get("imports")
    if (
        not isinstance(raw_rows, list)
        or len(raw_rows) != len(targets)
        or not all(isinstance(row, Mapping) for row in raw_rows)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed audio.import rows must remain bound one-to-one to logical targets before native materialization.",
        )

    target_paths = {
        str(target.get("canonical_target_path")).casefold()
        for target in targets
        if isinstance(target.get("canonical_target_path"), str)
    }
    claimed_source_paths: set[str] = set()
    native_rows: list[dict[str, Any]] = []
    mapping: list[dict[str, Any]] = []

    for index, (raw_row, raw_target) in enumerate(
        zip(raw_rows, targets, strict=True)
    ):
        row = dict(raw_row)
        target = dict(raw_target)
        properties = target.get("validated_properties", [])
        references = target.get("validated_references", [])
        if not isinstance(properties, list) or not all(
            isinstance(item, Mapping) for item in properties
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Validated audio.import properties are malformed.",
                details={"index": index},
            )
        if not isinstance(references, list) or not all(
            isinstance(item, Mapping) for item in references
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Validated audio.import references are malformed.",
                details={"index": index},
            )

        dynamic_fields: dict[str, Any] = {}
        for spec in properties:
            name = spec.get("name")
            if not isinstance(name, str) or not name:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A validated audio.import property lacks its canonical name.",
                    details={"index": index, "property": dict(spec)},
                )
            dynamic_fields[f"@{name}"] = spec.get("value")
        for spec in references:
            if spec.get("condition_guard"):
                continue
            name = spec.get("name")
            target_id = spec.get("target_id")
            if (
                not isinstance(name, str)
                or not name
                or not _valid_object_id(target_id)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A validated audio.import reference lacks its canonical name or target GUID.",
                    details={"index": index, "reference": dict(spec)},
                )
            dynamic_fields[f"@{name}"] = target_id

        media_expected = target.get("media_expected")
        if type(media_expected) is not bool:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "An audio.import target lacks its explicit media expectation.",
                details={"index": index},
            )
        bound_source_id = target.get("localized_audio_file_source_id")
        if not (_valid_object_id(bound_source_id) and row.get("importLocation") == bound_source_id):
            bound_source_id = target.get("existing_sfx_source_id") if version == "2025.1" else None
        source_targeted_owner_fields = bool(
            media_expected and (row.get("event") or _import_requires_explicit_source(target)) and _valid_object_id(bound_source_id)
        )
        if not _import_requires_explicit_source(target) and not source_targeted_owner_fields:
            row.update(dynamic_fields)
            native_index = len(native_rows)
            native_rows.append(row)
            mapping.append(
                {
                    "logical_index": index,
                    "native_rows": [
                        {
                            "native_index": native_index,
                            "kind": "single",
                            "object_path": row.get("objectPath"),
                        }
                    ],
                }
            )
            continue

        metadata_type = target.get("metadata_object_type")
        expected_source_path = target.get(
            "expected_audio_file_source_result_path"
        )
        if _object_type_token(metadata_type) not in {"sound", "musictrack"}:
            raise OperationContractError(
                "IMPORT_DYNAMIC_MEDIA_TOPOLOGY_UNSUPPORTED",
                "Media fields require a live-validated Sound or MusicTrack target.",
                details={
                    "index": index,
                    "metadata_object_type": metadata_type,
                },
            )
        if not isinstance(expected_source_path, str):
            raise OperationContractError(
                "IMPORT_DYNAMIC_MEDIA_TOPOLOGY_UNSUPPORTED",
                "This media type has no sealed AudioFileSource topology for object fields.",
                details={"index": index, "target": target.get("canonical_target_path")},
            )
        source_key = expected_source_path.casefold()
        if source_key in target_paths or source_key in claimed_source_paths:
            raise OperationContractError(
                "DUPLICATE_TARGET",
                "An expanded AudioFileSource path collides with another logical import target.",
                details={"index": index, "source_path": expected_source_path},
            )
        claimed_source_paths.add(source_key)

        object_path = target.get("canonical_target_path") if source_targeted_owner_fields else row.get("objectPath")
        source_name = expected_source_path.rpartition("\\")[2]
        if (
            not isinstance(object_path, str)
            or not object_path
            or object_path.endswith("\\")
            or not source_name
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "The logical import row cannot derive one explicit AudioFileSource wire path.",
                details={
                    "index": index,
                    "object_path": object_path,
                    "expected_source_path": expected_source_path,
                },
            )

        supported_fields = {
            "objectPath",
            "importLocation",
            "objectType",
            "audioFile",
            "audioFileBase64",
            "importLanguage",
            "originalsSubFolder",
            "notes",
            "audioSourceNotes",
            "event",
            "dialogueEvent",
            "switchAssignation",
        }
        unexpected_fields = sorted(str(key) for key in set(row) - supported_fields)
        if unexpected_fields:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "The logical audio.import row contains fields without a reviewed native owner.",
                details={"index": index, "fields": unexpected_fields},
            )

        structure_row: dict[str, Any] = {
            key: row[key]
            for key in (
                "objectPath",
                "importLocation",
                "objectType",
                "event",
                "dialogueEvent",
                "switchAssignation",
            )
            if key in row
        }
        if source_targeted_owner_fields:
            structure_row["objectPath"] = object_path
            structure_row.pop("importLocation", None)
        if target.get("requested_notes_destination") == "target_object" and "notes" in row:
            structure_row["notes"] = row["notes"]
        structure_row.update(dynamic_fields)

        media_row: dict[str, Any] = {
            "objectPath": f"{object_path}\\<AudioFileSource>{source_name}",
        }
        for key in (
            "importLocation",
            "audioFile",
            "audioFileBase64",
            "importLanguage",
            "originalsSubFolder",
        ):
            if key in row:
                media_row[key] = row[key]
        if source_targeted_owner_fields:
            media_row["objectPath"] = ""
            media_row["importLocation"] = bound_source_id
        if "audioSourceNotes" in row:
            media_row["notes"] = row["audioSourceNotes"]
        elif (
            target.get("requested_notes_destination") == "audio_file_source"
            and "notes" in row
        ):
            media_row["notes"] = row["notes"]
        if ("audioFile" in media_row) == ("audioFileBase64" in media_row):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "An expanded AudioFileSource row requires exactly one sealed media input.",
                details={"index": index, "fields": sorted(media_row)},
            )

        structure_index = len(native_rows)
        native_rows.append(structure_row)
        media_index = len(native_rows)
        native_rows.append(media_row)
        mapping.append(
            {
                "logical_index": index,
                "native_rows": [
                    {
                        "native_index": structure_index,
                        "kind": (
                            "music_track_structure"
                            if _object_type_token(metadata_type) == "musictrack"
                            else "sound_structure"
                        ),
                        "object_path": structure_row["objectPath"],
                    },
                    {
                        "native_index": media_index,
                        "kind": "audio_file_source_media",
                        "object_path": media_row["objectPath"],
                        "canonical_result_path": expected_source_path,
                    },
                ],
            }
        )

    if len(native_rows) > MAX_NATIVE_AUDIO_IMPORT_ROWS:
        raise OperationContractError(
            "LIMIT_EXCEEDED",
            "audio.import native row expansion exceeds the closed internal limit.",
            details={
                "logical_rows": len(targets),
                "native_rows": len(native_rows),
                "limit": MAX_NATIVE_AUDIO_IMPORT_ROWS,
            },
        )
    return {**dict(dispatch_args), "imports": native_rows}, mapping


def _import_metadata_object_type(value: str, *, version: str) -> str:
    token = _object_type_token(value)
    if token == "audiofilesource" and version == "2021.1":
        return "AudioSource"
    if token in {"actormixer", "propertycontainer"}:
        # Wwise 2025.1 reflects Actor Mixers as PropertyContainer metadata,
        # while audio.import still accepts the stable native ActorMixer token.
        return "PropertyContainer" if version == "2025.1" else "ActorMixer"
    aliases = {
        "soundsfx": "Sound",
        "soundvoice": "Sound",
        "randomcontainer": "RandomSequenceContainer",
        "sequencecontainer": "RandomSequenceContainer",
        "randomsequencecontainer": "RandomSequenceContainer",
        "actormixer": "ActorMixer",
        "blendcontainer": "BlendContainer",
        "switchcontainer": "SwitchContainer",
        "musicplaylistcontainer": "MusicPlaylistContainer",
        "musicranseqcntr": "MusicPlaylistContainer",
        "musicswitchcontainer": "MusicSwitchContainer",
        "musicsegment": "MusicSegment",
        "musictrack": "MusicTrack",
        "virtualfolder": "Folder",
    }
    return aliases.get(token, value)


def _require_tab_import_property_admission(
    *,
    version: str,
    metadata_type: str,
    metadata_class_id: int,
    info: PropertyInfoMetadataRecord,
    row_number: Any,
    header: Any,
) -> None:
    # The matching 2022.1.19.8584 importTabDelimited refusal establishes this
    # route-specific rule. getPropertyInfo and IsVisible do not certify general
    # writability; this must not restrict ordinary Sound kind construction or
    # claim the same TSV restriction in the other four version lanes.
    if version == "2022.1" and metadata_type == "Sound" and info.name == "IsVoice":
        raise OperationContractError(
            "TAB_PROPERTY_NOT_MODIFIABLE",
            "Wwise 2022.1 does not allow TSV assignment to Sound.IsVoice. "
            "Supply a corrected table using <Sound SFX> with Object Type=Sound SFX "
            "or <Sound Voice> with Object Type=Sound Voice, without the IsVoice assignment.",
            details={
                "version": version,
                "row": row_number,
                "header": header,
                "property": info.name,
                "metadata_object_type": metadata_type,
                "metadata_class_id": metadata_class_id,
                "source_operation": "audio.importTabDelimited",
            },
        )


def _tab_import_reference_identity(value: str, *, field: str) -> Mapping[str, Any]:
    if value.startswith("\\"):
        return {"kind": "path", "value": value}
    if re.fullmatch(r"\{[0-9A-Fa-f-]{36}\}", value):
        return {"kind": "id", "value": value}
    raise OperationContractError(
        "INVALID_IDENTITY",
        f"{field} reference values must be an absolute Wwise path or canonical GUID.",
        details={"value": value},
    )


def _coerce_tab_import_property_value(
    info: PropertyInfoMetadataRecord,
    value: str,
    *,
    field: str,
) -> Any:
    property_type = info.type.casefold()
    try:
        if property_type in {"bool", "boolean"}:
            normalized = value.casefold()
            if normalized not in {"true", "false"}:
                raise ValueError
            result: Any = normalized == "true"
        elif property_type in {
            "int8",
            "int16",
            "int32",
            "int64",
            "uint8",
            "uint16",
            "uint32",
            "uint64",
            "integer",
        }:
            if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", value) is None:
                raise ValueError
            result = int(value, 10)
        elif property_type in {"real32", "real64", "float", "double"}:
            result = float(value)
        elif property_type in {"string", "cstring"}:
            result = value
        else:
            raise ValueError
    except (OverflowError, ValueError) as exc:
        raise OperationContractError(
            "INVALID_PROPERTY_VALUE",
            f"{field} cannot be converted using live property metadata.",
            details={
                "property": info.name,
                "metadata_type": info.type,
                "value": value,
            },
        ) from exc
    _require_object_property_value(info, result)
    return result


def _is_tab_audio_file_source_target(target: Mapping[str, Any], source_operation: Any) -> bool:
    return (source_operation == "audio.importTabDelimited"
            and target.get("media_expected") is True
            and _object_type_token(target.get("requested_object_type")) == "audiofilesource")


def _is_ordinary_audio_file_source_target(target: Mapping[str, Any], source_operation: Any) -> bool:
    return (source_operation == "audio.import" and target.get("media_expected") is True
            and _object_type_token(target.get("requested_object_type")) == "audiofilesource")


def _is_explicit_import_source_target(target: Mapping[str, Any], source_operation: Any) -> bool:
    return (_is_tab_audio_file_source_target(target, source_operation)
            or _is_ordinary_audio_file_source_target(target, source_operation))


def _prepare_sound_import_source(target: dict[str, Any], *, index: int, version: str,
                                    source_operation: str,
                                    replace_owner: bool = False,
                                    roles: dict[str, ResolvedObject], path_snapshots: list[dict[str, Any]],
                                    read: ReadCall) -> None:
    """Bind the exact named Source and its Sound without replacing the owner."""
    owner_path = target["canonical_parent_path"]
    fields = [*IDENTITY_RETURN_FIELDS, "classId", "@IsVoice"]
    owners = _read_object_path_rows(owner_path, fields=fields, read=read)
    if len(owners) > 1:
        raise OperationContractError("AMBIGUOUS_IDENTITY", "A named Source requires one exact Sound owner.")
    owner_type = _object_type_token(target.get("requested_source_owner_type", "Sound"))
    if owner_type not in {"sound", "soundsfx", "soundvoice"}:
        raise OperationContractError("INVALID_TARGET_TYPE", "Explicit media Sources require a Sound SFX or Sound Voice owner.")
    expected_voice = target.get("requested_language") != "SFX"
    if owner_type == "soundvoice" and not expected_voice or owner_type == "soundsfx" and expected_voice:
        raise OperationContractError("INVALID_TARGET_TYPE", "The named Source language must match its typed Sound owner.")
    target["explicit_source_owner_path"] = owner_path
    if source_operation == "audio.import":
        target["ordinary_source_owner_path"] = owner_path
        target["ordinary_source_replaces_existing"] = False
    else:
        target["table_source_binding"] = True
    if not owners:
        if target["pre_state_rows"] or owner_type == "sound":
            raise OperationContractError("INVALID_TARGET_TYPE", "A missing Source owner requires its explicit typed Sound kind.")
        # Its exact absence was already sealed by anchor discovery.
        return
    owner = owners[0]
    if (not _valid_object_id(owner.get("id")) or owner.get("path") != owner_path
            or owner.get("name") != owner_path.rpartition("\\")[2]
            or _object_type_token(owner.get("type")) != "sound"
            or not _object_class_matches(owner.get("classId"), target.get("source_owner_class_id"))
            or (not replace_owner and _field_value(owner, "@IsVoice") is not expected_voice)
            or type(_field_value(owner, "@IsVoice")) is not bool
            or owner_type == "soundvoice" and not expected_voice
            or owner_type == "soundsfx" and expected_voice):
        raise OperationContractError("INVALID_TARGET_TYPE", "The named Source requires its exact Sound parent and matching Voice kind.")
    snapshot = _localized_source_snapshot(owner["id"], read=read, preserve_media_version=version)
    candidates = [row for row in snapshot["rows"]
        if str(row.get("path", "")).casefold() == target["canonical_target_path"].casefold()]
    if source_operation == "audio.importTabDelimited" and target.get("requested_target_id") is not None:
        candidates = [row for row in candidates if _same_identity(row.get("id"), target["requested_target_id"])]
    before = target["pre_state_rows"]
    if before and (not _same_identity(_reference_identity(before[0].get("parent")), owner["id"])
            or before[0].get("name") != target["canonical_target_path"].rpartition("\\")[2]):
        raise OperationContractError("INVALID_TARGET_TYPE", "The selected Source must retain its exact name and Sound parent.")
    if not replace_owner and (len(candidates) != len(before) or any(
            not _same_identity(row.get("id"), before[0].get("id"))
            or not _object_class_matches(row.get("classId"), target.get("audio_source_class_id"))
            or _import_language_name(row.get("audioSource:language")) != target.get("requested_language")
            for row in candidates)):
        raise OperationContractError("AMBIGUOUS_SOURCE_WIRE_PATH", "The named Source path must be absent or identify its exact GUID, class, owner and language across all languages.")
    target["explicit_source_owner"] = owner
    target["localized_source_snapshot"] = snapshot
    if replace_owner:
        target["replaced_source_owner_id"] = owner["id"]
        collision = ResolvedObject(identity=ObjectIdentity(path=owner_path), object=owner["id"], resolution="live-path", row=owner)
        _reject_protected_replace_boundary(collision)
        target["source_owner_replace_subtree"] = _capture_replace_subtree_snapshot(collision, read=read)
    roles[f"targets[{index}].source_owner"] = ResolvedObject(
        identity=ObjectIdentity(path=owner_path), object=owner["id"], resolution="live-path", row=owner)
    path_snapshots.append({"path": owner_path, "fields": fields, "rows": owners})


def _require_unique_import_source_wire_path(target: Mapping[str, Any], snapshot: Mapping[str, Any]) -> None:
    """An unchanged path-spelled TSV must select its exact Source globally.

    Import language scopes the observation, not the native objectPath lookup.
    Reuse the complete owned child snapshot without filtering its languages.
    """
    path = target.get("canonical_target_path")
    candidates = [row for row in snapshot["rows"]
        if isinstance(path, str) and str(row.get("path", "")).casefold() == path.casefold()]
    if not target.get("pre_state_rows"):
        if candidates:
            raise OperationContractError("AMBIGUOUS_SOURCE_WIRE_PATH", "A new exact-table Source wire path must remain absent across all languages.",
                details={"path": path, "candidate_ids": [row.get("id") for row in candidates]})
        return
    if len(candidates) != 1:
        raise OperationContractError("AMBIGUOUS_SOURCE_WIRE_PATH", "The unchanged TSV Source path must identify one child across all languages.",
            details={"path": path, "candidate_count": len(candidates), "candidate_ids": [row.get("id") for row in candidates]})
    source = candidates[0]
    if (not _same_identity(source.get("id"), target.get("preexisting_id"))
            or _object_type_token(source.get("type")) != "audiofilesource"
            or not _object_class_matches(source.get("classId"), target.get("audio_source_class_id"))
            or not _same_identity(_reference_identity(source.get("parent")), snapshot.get("owner_id"))):
        raise OperationContractError("SOURCE_WIRE_IDENTITY_MISMATCH", "The unique TSV Source path must match its exact selected GUID, class and parent.",
            details={"path": path, "selected_id": target.get("preexisting_id"), "actual": source})


def _reconcile_import_media_ownership(targets: Sequence[Mapping[str, Any]]) -> None:
    """One logical row owns each actual language-scoped media Source."""
    claims: dict[tuple[str, ...], tuple[int, Mapping[str, Any]]] = {}
    for index, target in enumerate(targets):
        source_path = target.get("expected_audio_file_source_result_path")
        if target.get("media_expected") is not True or not isinstance(source_path, str):
            continue
        language = target.get("requested_language")
        if not isinstance(language, str):
            raise OperationContractError("INVALID_PREVIEW", "A media Source ownership claim lacks its requested language.")
        source_id = target.get("localized_audio_file_source_id") or target.get("existing_sfx_source_id")
        explicit_rows = target.get("explicit_audio_file_source_pre_state_rows")
        if source_id is None and isinstance(explicit_rows, list) and len(explicit_rows) == 1:
            source_id = explicit_rows[0].get("id")
        keys = [("path", source_path.casefold(), language.casefold())]
        if _valid_object_id(source_id):
            keys.append(("id", source_id.casefold()))
        for key in keys:
            prior = claims.get(key)
            if prior is not None:
                prior_index, prior_target = prior
                raise OperationContractError(
                    "DUPLICATE_TARGET",
                    "Only one import row may own media for each language-scoped AudioFileSource.",
                    details={
                        "source_path": source_path,
                        "source_id": source_id,
                        "language": language,
                        "rows": [prior_target.get("row_number", prior_index), target.get("row_number", index)],
                        "target_paths": [prior_target.get("canonical_target_path"), target.get("canonical_target_path")],
                    },
                )
        for key in keys:
            claims[key] = (index, target)


def _read_import_dialogue_referrers(owner_id: Any, *, read: ReadCall) -> list[dict[str, Any]]:
    if not _valid_object_id(owner_id):
        raise OperationContractError("INVALID_READBACK", "Dialogue association membership requires an exact imported owner GUID.")
    rows = _rows(read(OBJECT_GET_URI, {"waql": f'from object "{owner_id}" select referencesTo take 129'},
        {"return": [*IDENTITY_RETURN_FIELDS, "classId", "owner", "AudioNode"]}))
    if len(rows) > 128 or any(not _valid_object_id(row.get("id")) for row in rows):
        raise OperationContractError("INVALID_READBACK", "Dialogue association referrers exceed the complete bound or lack canonical GUIDs.")
    if len({_identity_key(row["id"]) for row in rows}) != len(rows):
        raise OperationContractError("INVALID_READBACK", "Dialogue association referrers contain duplicate GUIDs.")
    return sorted(rows, key=lambda row: _identity_key(row["id"]))


def _require_import_dialogue_existing_event_mode(import_operation: Any, *, event_path: str, event_exists: bool) -> None:
    if not event_exists or import_operation == "useExisting":
        return
    mode = "replace" if import_operation == "replaceExisting" else "create"
    raise OperationContractError(
        "IMPORT_DIALOGUE_EXISTING_EVENT_MODE_UNSAFE",
        "A bound existing Event cannot be reused inside a global createNew/replaceExisting import. "
        f"First {mode} the Sound without the existing Event directive. Then bind the resulting Sound "
        "and the existing DialogueEvent in a new audio.import Draft and separately Preview, confirm, execute and verify its useExisting update.",
        details={"import_operation":import_operation,"event_path":event_path,
            "boundary":"global_import_mode_does_not_guarantee_existing_DialogueEvent_reuse",
            "safe_workflow":[
                {"operation":"audio.import","mode":mode,"action":f"{mode} the Sound without an existing DialogueEvent directive; Preview, authorize, execute and verify"},
                {"operation":"audio.import","mode":"reimport","action":"bind the resulting Sound and existing DialogueEvent; declare the existing Sound with that Event handle and requested conditions; separately Preview, authorize, execute and verify"}],
            "no_extra_write_in_this_transaction":True})


def _prepare_import_dialogue_association(target: dict[str, Any], *, index: int,
        roles: dict[str, ResolvedObject], path_snapshots: list[dict[str, Any]], read: ReadCall, version: str) -> None:
    declaration = target["requested_dialogue_event"]
    event_path = declaration["path"]
    parent = _resolve_identity({"kind": "path", "value": event_path.rpartition("\\")[0]},
        role=f"import_dialogue[{index}].parent", read=read)
    if parent.row.get("type") not in {"WorkUnit", "Folder"}:
        raise OperationContractError("INVALID_TARGET_TYPE", "The new DialogueEvent requires an exact existing Dynamic Dialogue folder or Work Unit parent.")
    fields = [*IDENTITY_RETURN_FIELDS, "classId", "parent"]
    existing = _read_object_path_rows(event_path, fields=fields, read=read)
    event_id = declaration.get("existing_id")
    if existing:
        if event_id is None and target.get("dialogue_from_table") is not True:
            raise OperationContractError("DIALOGUE_EVENT_TARGET_EXISTS", "Use an exact existing Dialogue Event handle to update an existing Event.")
        event = _resolve_identity({"kind":"id", "value":event_id} if event_id else {"kind":"path", "value":event_path},
            role=f"import_dialogue[{index}].event", read=read)
        if (len(existing) != 1 or event.row.get("type") != "DialogueEvent" or event.row.get("path") != event_path
                or not _same_identity(existing[0].get("id"), event.object)
                or not _same_identity(_parent_value(existing[0].get("parent")), parent.object)):
            raise OperationContractError("INVALID_TARGET_TYPE", "Existing Dialogue Event must retain its exact GUID, class, path and parent.")
        event_id = event.object
        roles[f"import_dialogue[{index}].event"] = event
    elif event_id is not None:
        raise OperationContractError("IDENTITY_MISMATCH", "The bound existing Dialogue Event path no longer resolves to that Event.")
    catalog = _read_object_type_catalog(read)
    event_class = _resolve_object_type("DialogueEvent", catalog=catalog)
    if existing and not _object_class_matches(existing[0].get("classId"), event_class.class_id):
        raise OperationContractError("INVALID_TARGET_TYPE", "Existing Dialogue Event class differs from live class metadata.")
    # Sound name-only creation retains its proven no-Entry prerequisite. New
    # owner forms require live AudioNode admission, even without a decision path.
    entry_classes = [row for row in catalog if row.name == "MultiSwitchEntry"]
    conditions = declaration.get("conditions", [])
    directive = event_path
    seen_groups = set()
    for position, condition in enumerate(conditions):
        group = _resolve_identity(condition["group"], role=f"import_dialogue[{index}].group[{position}]", read=read)
        group_type = group.row.get("type")
        root = "Switches" if group_type == "SwitchGroup" else "States" if group_type == "StateGroup" else None
        prefix = f"\\{root}\\Default Work Unit\\"
        group_path = group.row.get("path", "")
        if root is None or not group_path.startswith(prefix) or group.object.casefold() in seen_groups:
            raise OperationContractError("INVALID_DIALOGUE_CONDITION", "Dialogue conditions require distinct exact existing Switch/State groups below their Default Work Unit.")
        relative = group_path[len(prefix):]
        if not relative or any(c in relative for c in "<>:@|.\r\n\t"):
            raise OperationContractError("INVALID_DIALOGUE_CONDITION", "The exact group cannot be expressed in documented Dialogue path syntax.")
        seen_groups.add(group.object.casefold())
        value_name = "*"
        if condition["value"] != "*":
            value = _resolve_identity(condition["value"], role=f"import_dialogue[{index}].value[{position}]", read=read)
            switch_assignment.require_value_group(value, group)
            if value.row.get("type") != ("Switch" if root == "Switches" else "State"):
                raise OperationContractError("INVALID_TARGET_TYPE", "Dialogue value class must match its group.")
            value_name = value.row.get("name", "")
            if not value_name or any(c in value_name for c in "\\/<>:@|.*\r\n\t"):
                raise OperationContractError("INVALID_DIALOGUE_CONDITION", "Dialogue value must have an exact representable name.")
            roles[f"import_dialogue[{index}].value[{position}]"] = value
        roles[f"import_dialogue[{index}].group[{position}]"] = group
        directive += ("@Path:" if position == 0 else ".") + f"<{ 'Switch Group' if root == 'Switches' else 'State Group'}:{relative}>" + value_name
    entry_field_metadata = []
    validate_owner = bool(conditions) or _object_type_token(target.get("metadata_object_type")) != "sound"
    if validate_owner and len(entry_classes) != 1:
        raise OperationContractError("INVALID_METADATA", "Dialogue owner admission requires the live MultiSwitchEntry class.")
    if validate_owner:
        info = _read_property_info(read, name="AudioNode", class_id=entry_classes[0].class_id)
        _require_object_reference_metadata(info)
        planned_owner = ResolvedObject(identity=ObjectIdentity(path=target["canonical_target_path"]),
            object=target["canonical_target_path"], resolution="planned-import-owner",
            row={"type":target["metadata_object_type"]})
        try:
            _require_reference_target_allowed(info, planned_owner)
        except OperationContractError as exc:
            container_spelling = (exc.error_code == "INVALID_REFERENCE_TARGET"
                and info.name == "AudioNode" and "Container" in exc.details.get("allowed_types", [])
                and target["metadata_object_type"] == "RandomSequenceContainer"
                and target["metadata_class_id"] == 589840)
            if not container_spelling:
                raise
            if version in {"2021.1", "2022.1"}:
                raise OperationContractError("IMPORT_DIALOGUE_OWNER_ALIAS_UNRESOLVED",
                    "This version's AudioNode metadata spells a target Container; its canonical "
                    "RandomSequenceContainer mapping is not yet established by reviewed source evidence. "
                    "No import was dispatched; this is a wrapper metadata-spelling boundary.",
                    details={"version":version, "entry_class_id":entry_classes[0].class_id,
                        "target_type":target["metadata_object_type"], "metadata_spelling":"Container",
                        "boundary":"unresolved_AudioNode_target_spelling", "mutation_dispatched":False}) from exc
            if version not in {"2023.1", "2024.1", "2025.1"} or entry_classes[0].class_id != 5439504:
                raise
            # Matching SDK MultiSwitchEntry.AudioNode possible-types tables
            # identify RandomSequenceContainer (589840). Live metadata uses
            # Container for that field; this is not a global reference alias.
            reflected_owner = ResolvedObject(identity=planned_owner.identity,
                object=planned_owner.object, resolution=planned_owner.resolution, row={"type":"Container"})
            _require_reference_target_allowed(info, reflected_owner)
        entry_field_metadata.append(info.as_dict())
    for key, native in (("probability", "Probability"), ("weight", "Weight")):
        if key in declaration:
            info = _read_property_info(read, name=native, class_id=entry_classes[0].class_id)
            _require_object_property_value(info, declaration[key])
            entry_field_metadata.append(info.as_dict())
            number = declaration[key]
            spelling = str(int(number)) if number == int(number) else repr(number)
            directive += f"|{native}:{spelling}"
    before = target.get("pre_state_rows", [])
    owner_id = before[0]["id"] if before else None
    before_referrers = _read_import_dialogue_referrers(owner_id, read=read) if owner_id else []
    target["dialogue_association_binding"] = {"path": event_path, "parent_id": parent.object,
        "event_class_id": event_class.class_id, "event_id":event_id,
        "event_before":existing[0] if existing else None,
        "entry_class_id": entry_classes[0].class_id if len(entry_classes) == 1 else None,
        "requested_effect": "associate_explicit_path" if conditions else "reuse_event" if event_id else "create_event", "owner_id": owner_id,
        "numeric_properties": {native:declaration[key] for key,native in (("probability","Probability"),("weight","Weight")) if key in declaration},
        "entry_field_metadata": entry_field_metadata, "directive": directive, "before": before_referrers}
    target["class_metadata"].append(event_class.as_dict())
    if validate_owner: target["class_metadata"].append(entry_classes[0].as_dict())
    roles[f"import_dialogue[{index}].parent"] = parent
    path_snapshots.append({"path": event_path, "fields": fields, "rows": existing})


def _prepare_import_switch_assignment(target: dict[str, Any], *, index: int,
                                      roles: dict[str, ResolvedObject], read: ReadCall,
                                      directives: Sequence[str] | None = None,
                                      planned_parent_type: str | None = None,
                                      planned_group_identity: Mapping[str, Any] | None = None,
                                      replace_existing: bool = False) -> None:
    parsed = []
    declaration = target.get("requested_switch_assignment")
    group_identity = declaration.get("group") if isinstance(declaration, Mapping) else planned_group_identity
    closed_group_input = group_identity is not None
    group_only = (isinstance(declaration, Mapping) and "value" not in declaration)
    if directives is not None:
        for directive in directives:
            match = re.fullmatch(r"(<(Switch Group|State Group):([^<>]+)>)([^<>]*)", directive)
            if match is None:
                raise OperationContractError("INVALID_SWITCH_VALUE", "Each TSV Switch Assignation requires one documented group descriptor and an optional exact existing value.")
            parsed.append(match)
    group_only = group_only or (bool(parsed) and all(not match[4] for match in parsed))
    group_only_container = (group_only
                            and _object_type_token(target.get("metadata_object_type")) == "switchcontainer")
    container_path = (target["canonical_target_path"] if group_only_container
                      else target["canonical_target_path"].rpartition("\\")[0])
    planned_container = ((group_only_container and not target.get("pre_state_rows"))
                         or container_path in target.get("missing_ancestor_paths", []))
    container_type = target.get("metadata_object_type") if group_only_container else planned_parent_type
    if planned_container and (not (parsed or group_identity) or _object_type_token(container_type) != "switchcontainer"):
        raise OperationContractError("IMPORT_SWITCH_CONTAINER_BINDING_REQUIRED",
            "A planned assignment container requires an explicitly typed SwitchContainer and one exact existing group descriptor in the immutable table.")
    container = (None if planned_container else _resolve_identity({"kind": "path", "value": container_path},
                 role=f"import_switch[{index}].container", read=read))
    if container is not None and container.row.get("type") != "SwitchContainer":
        raise OperationContractError("INVALID_TARGET_TYPE", "A Switch import assignment requires its exact direct SwitchContainer, or the typed container itself for a group-only descriptor.")
    before_owner = target.get("pre_state_rows", [])
    if before_owner and not group_only_container and (container is None or not _same_identity(_parent_value(before_owner[0].get("parent")), container.object)):
        raise OperationContractError("INVALID_RELATIONSHIP", "The existing imported owner must be a direct child of the SwitchContainer.")
    assignments = (
        switch_assignment.assignment_snapshot(read(SWITCHCONTAINER_GET_ASSIGNMENTS_URI, {"id": container.object}, {}))
        if container is not None else []
    )
    if group_identity is not None or group_only or planned_container:
        if group_identity is None:
            group_type = "SwitchGroup" if parsed[0][2] == "Switch Group" else "StateGroup"
            hierarchy = "Switches" if group_type == "SwitchGroup" else "States"
            relative = parsed[0][3]
            if any(not part or part in {".", ".."} or part != part.strip()
                   or any(c in part for c in "/<>:|\r\n\t") for part in relative.split("\\")):
                raise OperationContractError("INVALID_SWITCH_VALUE", "The group descriptor requires a bounded Default-Work-Unit-relative group path.")
            group_identity = {"kind": "path", "value": f"\\{hierarchy}\\Default Work Unit\\{relative}"}
        else:
            group_type = None
        group = _resolve_identity(group_identity, role=f"import_switch[{index}].group", read=read)
        if group.row.get("type") not in {"SwitchGroup", "StateGroup"} or group_type is not None and group.row.get("type") != group_type:
            raise OperationContractError("INVALID_TARGET_TYPE", "The exact existing group must match its descriptor type.")
        group_rows = (_rows(read(OBJECT_GET_URI, {"from": {"id": [container.object]}},
                                {"return": ["id", SWITCH_GROUP_REFERENCE]}))
                      if container is not None else [])
        if container is not None and (len(group_rows) != 1 or not _same_identity(group_rows[0].get("id"), container.object)
                or not any(key in group_rows[0] for key in (SWITCH_GROUP_REFERENCE, "@" + SWITCH_GROUP_REFERENCE))
                or not _reference_value_is_observed(_field_value(group_rows[0], SWITCH_GROUP_REFERENCE))):
            raise OperationContractError("INVALID_READBACK", "The existing container must expose its complete group reference before import.")
        before_group_id = switch_assignment.group_reference(group_rows)
        replacing_container = replace_existing and group_only_container and bool(before_owner)
        if assignments and not _same_identity(before_group_id, group.object) and not replacing_container:
            raise OperationContractError("IMPORT_SWITCH_GROUP_CHANGE_WITH_ASSIGNMENTS_UNSUPPORTED",
                "Changing an occupied container group without whole-container replacement requires an explicit pair-removal contract; no existing pair is silently discarded.")
    else:
        group = switch_assignment.resolve_group(container, read=read, resolve_identity=_resolve_identity)
        before_group_id = group.object
    value_type = "Switch" if group.row["type"] == "SwitchGroup" else "State"
    hierarchy = "Switches" if value_type == "Switch" else "States"
    prefix = f"\\{hierarchy}\\Default Work Unit\\"
    group_path = group.row.get("path")
    if not isinstance(group_path, str) or not group_path.startswith(prefix):
        raise OperationContractError("IMPORT_SWITCH_GROUP_PLACEMENT_UNSUPPORTED", "The reviewed group descriptor binds groups below Default Work Unit; other Work Unit spellings remain unresolved, not established native limitations.")
    relative_group = group_path[len(prefix):]
    if not relative_group or any(c in relative_group for c in "<>:|\r\n\t"):
        raise OperationContractError("INVALID_SWITCH_VALUE", "The resolved group cannot be represented by the documented import directive.")
    descriptor = f"<{ 'Switch Group' if value_type == 'Switch' else 'State Group'}:{relative_group}>"
    value_names = ([] if group_only else [declaration.get("value") if isinstance(declaration, Mapping) else declaration]) if directives is None else []
    if directives is not None:
        for match in parsed:
            if match[1] != descriptor:
                raise OperationContractError("IMPORT_SWITCH_GROUP_MISMATCH", "Each TSV Switch Assignation must match the direct SwitchContainer's exact existing group and type.")
            if match[4]:
                value_names.append(match[4])
    states: list[ResolvedObject] = []
    for value_index, value_name in enumerate(value_names):
        if (not isinstance(value_name, str) or not value_name or value_name != value_name.strip()
                or len(value_name) > 255 or any(c in value_name for c in "\\/<>:\r\n\t|")):
            raise OperationContractError("INVALID_SWITCH_VALUE", "An import Switch value must be one exact Switch/State name.")
        value_role = f"import_switch[{index}].value" + (f"[{value_index}]" if directives is not None else "")
        state = _resolve_identity({"kind": "scoped-name", "parent": {"kind": "id", "value": group.object},
                                   "type": value_type, "name": value_name}, role=value_role, read=read)
        if state.row.get("type") != value_type or state.row.get("name") != value_name:
            raise OperationContractError("INVALID_TARGET_TYPE", "The exact import Switch value must match its group's value type and requested name.")
        switch_assignment.require_value_group(state, group)
        roles[value_role] = state
        states.append(state)
    if container is not None:
        roles[f"import_switch[{index}].container"] = container
    container_class = _resolve_object_type("SwitchContainer", catalog=_read_object_type_catalog(read))
    target["class_metadata"].append(container_class.as_dict())
    group_metadata = None
    if closed_group_input:
        info = _read_property_info(read, name=SWITCH_GROUP_REFERENCE, class_id=container_class.class_id)
        _require_object_reference_metadata(info)
        _require_reference_target_allowed(info, group)
        group_metadata = info.as_dict()
    roles[f"import_switch[{index}].group"] = group
    target["switch_assignment_binding"] = {"container_id": container.object if container is not None else None,
        "container_path": container_path, "container_class_id": container_class.class_id, "group_id": group.object,
        "before_group_id": before_group_id,
        "value_id": states[0].object if states else None, "before": assignments,
        "directive": descriptor + (states[0].row["name"] if states else "")}
    if group_metadata is not None:
        target["switch_assignment_binding"]["group_metadata"] = group_metadata
    if directives is not None or group_only:
        target["switch_assignment_binding"]["value_ids"] = [state.object for state in states]


def _prepare_closed_import_plan(
    request: OperationRequest,
    *,
    source_operation: str,
    plan: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    oracle = plan.get("oracle")
    policy = plan.get("operation_policy")
    dispatch_args = plan.get("dispatch_args")
    if not isinstance(oracle, Mapping) or not isinstance(policy, Mapping) or not isinstance(dispatch_args, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Closed import plan is malformed.")
    auto_check_out_supported = (
        request.version in AUTO_CHECK_OUT_TO_SOURCE_CONTROL_VERSIONS
    )
    auto_check_out_dispatched = "autoCheckOutToSourceControl" in dispatch_args
    if auto_check_out_dispatched != auto_check_out_supported:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed import auto-check-out dispatch does not match the Wwise version boundary.",
            details={
                "version": request.version,
                "field_dispatched": auto_check_out_dispatched,
                "supported": auto_check_out_supported,
            },
        )
    if auto_check_out_dispatched and type(
        dispatch_args.get("autoCheckOutToSourceControl")
    ) is not bool:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed import autoCheckOutToSourceControl must be a JSON boolean.",
        )
    source_control_policy = {
        "auto_add_to_source_control": dispatch_args.get(
            "autoAddToSourceControl",
            False,
        ),
        "auto_check_out_to_source_control": dispatch_args.get(
            "autoCheckOutToSourceControl",
            False,
        ),
        "auto_check_out_to_source_control_supported": auto_check_out_supported,
        "auto_check_out_to_source_control_dispatched": auto_check_out_dispatched,
    }
    raw_targets = oracle.get("targets")
    if not isinstance(raw_targets, list) or not all(isinstance(row, Mapping) for row in raw_targets):
        raise OperationContractError("INVALID_PREVIEW", "Closed import target oracle is malformed.")
    if type(dispatch_args.get("autoAddToSourceControl")) is not bool:
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed import autoAddToSourceControl must be a JSON boolean.",
        )
    import_operation = policy.get("import_operation")
    roles: dict[str, ResolvedObject] = {}
    targets, dispatch_args, dynamic_roles = _prepare_import_dynamic_fields(
        request,
        source_operation=source_operation,
        raw_targets=raw_targets,
        dispatch_args=dispatch_args,
        read=read,
    )
    roles.update(dynamic_roles)
    path_snapshots: list[dict[str, Any]] = []
    event_paths: set[str] = set()
    allowed_result_paths: set[str] = set()
    for index, raw_target in enumerate(targets):
        target = dict(raw_target)
        target_path = target.get("canonical_target_path")
        if not isinstance(target_path, str):
            raise OperationContractError("INVALID_PREVIEW", "Import target lacks a canonical path.")
        anchor, empty_ancestor_snapshots = _resolve_import_anchor(
            target_path,
            role=f"targets[{index}].anchor",
            read=read,
            version=request.version,
            audio_file_source_parent=_is_explicit_import_source_target(target, source_operation),
        )
        roles[f"targets[{index}].anchor"] = anchor
        fields = _import_target_return_fields(target, version=request.version)
        localized_tab = (source_operation == "audio.importTabDelimited"
                         and _localized_import_read_language(target.get("requested_language")) is not None)
        if localized_tab and not _is_tab_audio_file_source_target(target, source_operation):
            fields = _dedupe_fields([*fields, "@IsVoice"])
        read_language = _localized_import_read_language(
            target.get("requested_language")
        )
        read_options = _import_object_get_options(
            fields,
            language=read_language,
        )
        rows = _read_object_path_rows(
            target_path,
            fields=fields,
            read=read,
            language=read_language,
        )
        if len(rows) > 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "Import target path must resolve to at most one object.",
                details={"path": target_path, "rows": rows},
            )
        requested_target_id = target.get("requested_target_id")
        if requested_target_id is not None and (
            len(rows) != 1 or not _same_identity(rows[0].get("id"), requested_target_id)
        ):
            raise OperationContractError("IDENTITY_MISMATCH", "The GUID TSV target must still match its exact canonical path and selected language.",
                details={"id": requested_target_id, "path": target_path, "rows": rows})
        if import_operation == "createNew" and rows:
            raise OperationContractError(
                "TARGET_EXISTS",
                "The closed createNew import requires every exact target path to be absent.",
                details={"path": target_path, "rows": rows},
            )
        missing_activation = [name for name in target.get("required_existing_activation", [])
            if not rows or not any(spec["name"] == name and _typed_value_equal(_field_value(rows[0], "@" + name),
                spec["value"], spec["metadata_type"]) for spec in target.get("validated_properties", []))]
        if missing_activation:
            raise OperationContractError("TAB_REFERENCE_DEPENDENCY_REQUIRES_COLUMN",
                "An unsatisfied existing reference prerequisite requires an explicit activation property column.",
                details={"index": index, "missing_properties": missing_activation})
        target["pre_state_rows"] = rows
        target["anchor_id"] = anchor.object
        anchor_path = anchor.row.get("path")
        if not isinstance(anchor_path, str):
            raise OperationContractError("INVALID_READBACK", "Import anchor must expose an absolute path.")
        derived_paths = _import_result_paths_from_anchor(anchor_path, target_path)
        missing_ancestor_paths = derived_paths[:-1]
        ordered_empty_ancestor_snapshots = list(reversed(empty_ancestor_snapshots))
        if [snapshot["path"] for snapshot in ordered_empty_ancestor_snapshots] != missing_ancestor_paths:
            raise OperationContractError(
                "INVALID_READBACK",
                "Import anchor discovery did not prove every derived missing ancestor absent.",
                details={
                    "target_path": target_path,
                    "derived_missing_ancestors": missing_ancestor_paths,
                    "empty_query_paths": [
                        snapshot["path"] for snapshot in ordered_empty_ancestor_snapshots
                    ],
                },
            )
        target["missing_ancestor_paths"] = missing_ancestor_paths
        path_snapshots.extend(ordered_empty_ancestor_snapshots)
        allowed_result_paths.update(path.casefold() for path in derived_paths)
        expected_source_path = target.get(
            "expected_audio_file_source_result_path"
        )
        source_file = target.get("source_file")
        media_expected = target.get("media_expected")
        if not isinstance(media_expected, bool):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "The closed import target lacks an explicit media expectation.",
                details={"target_path": target_path},
            )
        if media_expected:
            if not isinstance(source_file, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A media import target lacks a sealed source proof.",
                    details={"target_path": target_path},
                )
            source_kind = source_file.get("kind")
            source_name_path = (
                source_file.get("path")
                if source_kind == "regular_file"
                else source_file.get("relative_path")
                if source_kind == "inline_base64"
                else None
            )
            if (
                not isinstance(source_name_path, str)
                or not isinstance(source_file.get("sha256"), str)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "The closed import source proof has an unsupported kind or filename.",
                    details={"target_path": target_path, "source_file": source_file},
                )
            try:
                derived_source_path = expected_audio_file_source_result_path(
                    target_path,
                    source_name_path,
                    target_is_audio_file_source=_is_explicit_import_source_target(target, source_operation),
                )
            except ImportContractError as exc:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "The closed import AudioFileSource result path cannot be derived safely.",
                    details=exc.as_dict(),
                ) from exc
        else:
            if source_file is not None or expected_source_path is not None:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A structure-only import target must not claim media proof or an AudioFileSource.",
                    details={"target_path": target_path},
                )
            derived_source_path = None
        if expected_source_path != derived_source_path:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "The closed import AudioFileSource result path is not bound to the proven source filename.",
                details={
                    "target_path": target_path,
                    "expected": derived_source_path,
                    "actual": expected_source_path,
                },
            )
        if isinstance(expected_source_path, str):
            allowed_result_paths.add(expected_source_path.casefold())
        if rows:
            existing_id = rows[0].get("id")
            if not _valid_object_id(existing_id):
                raise OperationContractError("INVALID_READBACK", "Existing import target lacks a canonical GUID.")
            requested_type = target.get("requested_object_type")
            if (not _object_class_matches(rows[0].get("classId"), target.get("metadata_class_id"))
                    or isinstance(requested_type, str) and not _import_object_type_matches(
                        rows[0].get("type"), requested_type)):
                raise OperationContractError(
                    "INVALID_TARGET_TYPE",
                    "An existing import target does not match the requested object type.",
                    details={
                        "path": target_path,
                        "requested_type": requested_type,
                        "actual_type": rows[0].get("type"),
                    },
                )
            target["preexisting_id"] = existing_id
            if localized_tab and not _is_tab_audio_file_source_target(target, source_operation) and import_operation == "useExisting":
                if (_object_type_token(rows[0].get("type")) != "sound"
                        or _field_value(rows[0], "@IsVoice") is not True
                        or isinstance(requested_type, str)
                        and _object_type_token(requested_type) not in {"sound", "soundvoice"}):
                    raise OperationContractError(
                        "INVALID_TARGET_TYPE",
                        "A localized TSV reimport requires the existing Sound Voice type; it cannot change the owner type.",
                        details={"path": target_path, "requested_type": requested_type,
                                 "actual_type": rows[0].get("type"), "is_voice": _field_value(rows[0], "@IsVoice")},
                    )
                if target.get("localized_owner_only") is True:
                    snapshot = _localized_source_snapshot(existing_id, read=read, preserve_media_version=request.version)
                    if any(_object_type_token(source.get("type")) == "audiofilesource"
                            and not _object_class_matches(source.get("classId"), target.get("audio_source_class_id"))
                            for source in snapshot["rows"]):
                        raise OperationContractError("INVALID_READBACK", "Preserved localized Source class differs from live metadata.")
                    target["localized_source_snapshot"] = snapshot
                    _seal_tab_owner_field_metadata(target, read=read)
                else:
                    _bind_localized_import_source(target, read=read,
                        preserve_media_version=request.version if (target.get("localized_owner_fields")
                            or target.get("requested_switch_assignments") or target.get("requested_dialogue_events")
                            or target.get("source_file", {}).get("kind") == "inline_base64") else None)
                    if target.get("localized_owner_fields"):
                        _seal_tab_owner_field_metadata(target, read=read)
            elif (source_operation == "audio.import" and import_operation == "useExisting"
                  and _localized_import_read_language(target.get("requested_language")) is not None
                  and _import_requires_explicit_source(target)):
                _bind_localized_import_source(target, read=read, derive_source_name=True,
                    preserve_media_version=request.version if target.get("requested_dialogue_event") else None)
                if target["expected_audio_file_source_result_path"] != expected_source_path:
                    allowed_result_paths.discard(str(expected_source_path).casefold())
                    allowed_result_paths.add(target["expected_audio_file_source_result_path"].casefold())
            if target.get("localized_owner_only") is True and import_operation == "replaceExisting":
                collision = ResolvedObject(identity=ObjectIdentity(path=target_path), object=existing_id,
                    resolution="live-path", row=rows[0])
                _reject_protected_replace_boundary(collision)
                target["owner_only_replace_subtree"] = _capture_object_list_replace_subtrees([rows[0]], read=read)[0]
            roles[f"targets[{index}].existing"] = ResolvedObject(
                identity=ObjectIdentity(path=target_path),
                object=existing_id,
                resolution="live-path",
                row=rows[0],
            )
        if target.get("localized_owner_only") is True and (import_operation != "useExisting" or not rows):
            target["planned_owner_field_metadata"] = {"class_id": target["metadata_class_id"],
                "fields": target.get("localized_owner_field_metadata", [])}
        if _is_explicit_import_source_target(target, source_operation):
            declared_owners = ([row for row in targets if row["canonical_target_path"] == target["canonical_parent_path"]]
                              if source_operation == "audio.importTabDelimited" else [])
            if len(declared_owners) == 1:
                owner_type = declared_owners[0].get("requested_object_type")
                explicit_owner = target.get("requested_source_owner_type")
                if explicit_owner is not None and owner_type is not None and _object_type_token(explicit_owner) != _object_type_token(owner_type):
                    raise OperationContractError("INVALID_TARGET_TYPE", "The explicit Source parent kind must match its declared Sound owner row.")
                if owner_type is not None:
                    target["requested_source_owner_type"] = owner_type
            _prepare_sound_import_source(target, index=index, version=request.version,
                source_operation=source_operation, replace_owner=bool(declared_owners) and import_operation == "replaceExisting",
                roles=roles, path_snapshots=path_snapshots, read=read)
            replacement_field = ("ordinary_source_replaces_existing" if source_operation == "audio.import"
                                 else "table_source_replaces_existing")
            target[replacement_field] = import_operation == "replaceExisting" and bool(rows)
            if source_operation == "audio.importTabDelimited" and import_operation == "useExisting" and rows:
                target["localized_audio_file_source_id"] = rows[0]["id"]
            allowed_result_paths.add(target["explicit_source_owner_path"].casefold())
        notes_destination = (
            "audio_file_source"
            if source_operation == "audio.import" and import_operation == "useExisting" and bool(rows)
            and not _is_ordinary_audio_file_source_target(target, source_operation)
            else "target_object"
        )
        if (
            notes_destination == "audio_file_source"
            and "requested_notes" in target
            and "requested_audio_source_notes" in target
        ):
            raise OperationContractError(
                "AMBIGUOUS_EXISTING_AUDIO_SOURCE_NOTES",
                "An existing useExisting target cannot seal both Notes and Audio Source Notes "
                "onto the same newly imported AudioFileSource.",
                details={
                    "index": index,
                    "target_path": target_path,
                    "requested_fields": ["notes", "audio_source_notes"],
                },
            )
        target["requested_notes_destination"] = notes_destination
        target_snapshot: dict[str, Any] = {
            "path": target_path,
            "fields": fields,
            "rows": rows,
        }
        if read_language is not None:
            # Confirmation must replay the exact language-scoped accessor read
            # that established this localized row's immutable pre-state.
            target_snapshot["options"] = read_options
        path_snapshots.append(target_snapshot)
        raw_events = target.get("requested_events")
        events = (
            [dict(event) for event in raw_events if isinstance(event, Mapping)]
            if isinstance(raw_events, list)
            else (
                [dict(target["requested_event"])]
                if isinstance(target.get("requested_event"), Mapping)
                else []
            )
        )
        event_pre_state: list[dict[str, Any]] = []
        for event_index, event in enumerate(events):
            _require_exact_keys(
                event,
                required=("path", "action"),
                context=f"targets[{index}].events[{event_index}]",
            )
            event_path = event.get("path")
            event_action = event.get("action")
            action_types = _IMPORT_EVENT_ACTION_TYPES_BY_VERSION.get(request.version)
            if (
                not isinstance(event_path, str)
                or not event_path.startswith("\\")
                or not isinstance(event_action, str)
                or not isinstance(action_types, Mapping)
                or event_action not in action_types
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Requested Event path or action is outside the closed versioned import contract.",
                    details={"version": request.version, "event": dict(event)},
                )
            event_key = event_path.casefold()
            if event_key in event_paths:
                raise OperationContractError(
                    "AMBIGUOUS_EVENT_MAPPING",
                    "Each closed import row must own a distinct new Event path.",
                    details={"event_path": event_path},
                )
            event_paths.add(event_key)
            event_rows = _read_object_path_rows(event_path, fields=IDENTITY_RETURN_FIELDS, read=read)
            if len(event_rows) > 1:
                raise OperationContractError("AMBIGUOUS_IDENTITY", "Requested Event path is ambiguous.")
            if event_rows:
                raise OperationContractError(
                    "EVENT_TARGET_EXISTS",
                    "The closed import Event field only supports a new, case-owned Event path.",
                    details={"event_path": event_path, "rows": event_rows},
                )
            event_pre_state.append({"path": event_path, "rows": event_rows})
            path_snapshots.append({"path": event_path, "fields": list(IDENTITY_RETURN_FIELDS), "rows": event_rows})
        if events:
            target["validated_events"] = events
            target["event_pre_state"] = event_pre_state
            if len(events) == 1:
                target["event_pre_state_rows"] = event_pre_state[0]["rows"]
        targets[index] = target

    from .operation_import import parse_dialogue_import_directive
    dialogue_rows = [dict(row) for row in dispatch_args["imports"]] if source_operation == "audio.import" else None
    dialogue_path_owners = {}
    for index, target in enumerate(targets):
        declarations = ([target["requested_dialogue_event"]] if "requested_dialogue_event" in target
            else [parse_dialogue_import_directive(value) for value in target.get("requested_dialogue_events", [])])
        if not declarations:
            continue
        bindings = []
        for position, declaration in enumerate(declarations):
            event_path = declaration["path"]
            temporary = {**target, "requested_dialogue_event":declaration, "dialogue_from_table":source_operation == "audio.importTabDelimited"}
            _prepare_import_dialogue_association(temporary, index=f"{index}.{position}", roles=roles,
                path_snapshots=path_snapshots, read=read, version=request.version)
            binding = temporary["dialogue_association_binding"]
            _require_import_dialogue_existing_event_mode(import_operation, event_path=event_path,
                event_exists=binding.get("event_id") is not None or bool(binding.get("event_before")))
            if binding["requested_effect"] == "associate_explicit_path":
                decision_path = binding["directive"].split("|", 1)[0].casefold()
                owner_path = target["canonical_target_path"].casefold()
                previous_owner = dialogue_path_owners.setdefault(decision_path, owner_path)
                if previous_owner != owner_path:
                    raise OperationContractError("AMBIGUOUS_EVENT_MAPPING", "One exact Dialogue decision path cannot target two imported owners in the same file or batch.")
            event_paths.add(event_path.casefold())
            bindings.append(temporary["dialogue_association_binding"])
            allowed_result_paths.add(event_path.casefold())
        target["dialogue_association_bindings"] = bindings
        target["dialogue_association_binding"] = bindings[0]
        if dialogue_rows is not None:
            dialogue_rows[index]["dialogueEvent"] = bindings[0]["directive"]
    if dialogue_rows is not None:
        dispatch_args = {**dict(dispatch_args), "imports":dialogue_rows}

    rows_with_directives = ([dict(row) for row in dispatch_args["imports"]]
                            if source_operation == "audio.import" else None)
    switch_groups_by_container: dict[str, str] = {}
    declared_container_groups: dict[str, str] = {}
    for index, target in enumerate(targets):
        tab_directives = target.get("requested_switch_assignments")
        if "requested_switch_assignment" not in target and not tab_directives:
            continue
        tab_rows = plan.get("rows", [])
        raw_path = (tab_rows[index].get("object_path", "") if source_operation == "audio.importTabDelimited" and index < len(tab_rows)
                    else dispatch_args["imports"][index].get("objectPath", "") if source_operation == "audio.import" else "")
        raw_parent = raw_path.rpartition("\\")[0].rpartition("\\")[2]
        typed_parent = re.fullmatch(r"<([^<>]+)>[^<>]+", raw_parent)
        parent_key = target["canonical_parent_path"].casefold()
        planned_group = declared_container_groups.get(parent_key) if source_operation == "audio.import" else None
        _prepare_import_switch_assignment(target, index=index, roles=roles, read=read,
                                          directives=tab_directives,
                                          planned_parent_type=typed_parent[1] if typed_parent else None,
                                          planned_group_identity={"kind": "id", "value": planned_group} if planned_group else None,
                                          replace_existing=import_operation == "replaceExisting")
        binding = target["switch_assignment_binding"]
        key = binding["container_path"].casefold()
        previous_group = switch_groups_by_container.setdefault(key, binding["group_id"])
        if not _same_identity(previous_group, binding["group_id"]):
            raise OperationContractError("IMPORT_SWITCH_GROUP_MISMATCH", "Every row for one SwitchContainer must bind the same exact existing group.")
        if target["canonical_target_path"] == binding["container_path"] and not binding.get("value_ids"):
            declared_container_groups[key] = binding["group_id"]
        if rows_with_directives is not None:
            rows_with_directives[index]["switchAssignation"] = target["switch_assignment_binding"]["directive"]
    if rows_with_directives is not None:
        dispatch_args = {**dict(dispatch_args), "imports": rows_with_directives}

    for target in targets:
        dialogue = target.get("dialogue_association_binding")
        if not isinstance(dialogue, Mapping):
            continue
        planned_count = len(target.get("dialogue_association_bindings", [dialogue])) + len(target.get("validated_events", []))
        switch = target.get("switch_assignment_binding")
        if isinstance(switch, Mapping) and not any(_same_identity(row["id"], switch["container_id"]) for row in dialogue["before"]):
            planned_count += 1
        if len(dialogue["before"]) + planned_count > 128:
            raise OperationContractError("DIALOGUE_ASSOCIATION_LIMIT_EXCEEDED", "The complete referrer readback must retain capacity for the planned Dialogue, Event Actions and bound SwitchContainer before import.")

    if import_operation == "useExisting":
        unsupported_existing_rows: list[dict[str, Any]] = []
        for index, target in enumerate(targets):
            if not target.get("pre_state_rows"):
                continue
            language = target.get("requested_language")
            localized_existing = (
                isinstance(language, str) and language.casefold() != "sfx"
            )
            if not localized_existing:
                continue
            additional_unsupported = [
                field_name
                for field_name, present in (
                    ("import_location", "requested_import_location" in target),
                    ("properties", source_operation != "audio.import" and not _is_tab_audio_file_source_target(target, source_operation) and target.get("localized_owner_fields") is not True and bool(target.get("validated_properties"))),
                    ("references", source_operation != "audio.import" and not _is_tab_audio_file_source_target(target, source_operation) and target.get("localized_owner_fields") is not True and bool(target.get("validated_references"))),
                    ("dynamic_fields", not _is_tab_audio_file_source_target(target, source_operation) and target.get("localized_owner_fields") is not True and bool(target.get("requested_dynamic_fields"))),
                )
                if present
            ]
            unsupported = tuple(additional_unsupported)
            if unsupported:
                unsupported_existing_rows.append(
                    {
                        "index": index,
                        "target_path": target.get("canonical_target_path"),
                        "import_language": target.get("requested_language"),
                        "unsupported_fields": list(unsupported),
                    }
                )
        if unsupported_existing_rows:
            raise OperationContractError(
                "LOCALIZED_EXISTING_IMPORT_FIELDS",
                "The requested localized useExisting fields are outside this "
                "operation's current closed preparation and verification path. "
                "The unsupported fields are listed per row; no native limitation "
                "is established by this implementation boundary.",
                details={
                    "import_operation": import_operation,
                    "call_wide_rejection": True,
                    "rows": unsupported_existing_rows,
                },
            )

    if source_operation == "audio.import":
        logical_target_paths = {
            str(target.get("canonical_target_path")).casefold()
            for target in targets
            if isinstance(target.get("canonical_target_path"), str)
        }
        seen_explicit_source_paths: set[str] = set()
        for index, raw_target in enumerate(targets):
            target = dict(raw_target)
            if not _import_requires_explicit_source(target):
                continue
            metadata_type = target.get("metadata_object_type")
            expected_source_path = target.get(
                "expected_audio_file_source_result_path"
            )
            if _object_type_token(metadata_type) not in {"sound", "musictrack"}:
                raise OperationContractError(
                    "IMPORT_DYNAMIC_MEDIA_TOPOLOGY_UNSUPPORTED",
                    "Media fields require a live-validated Sound or MusicTrack target.",
                    details={
                        "index": index,
                        "metadata_object_type": metadata_type,
                    },
                )
            if not isinstance(expected_source_path, str):
                raise OperationContractError(
                    "IMPORT_DYNAMIC_MEDIA_TOPOLOGY_UNSUPPORTED",
                    "This media type has no sealed AudioFileSource topology for object fields.",
                    details={
                        "index": index,
                        "target_path": target.get("canonical_target_path"),
                    },
                )
            source_key = expected_source_path.casefold()
            if (
                source_key in logical_target_paths
                or source_key in seen_explicit_source_paths
            ):
                raise OperationContractError(
                    "DUPLICATE_TARGET",
                    "An explicit AudioFileSource path collides with another logical import target.",
                    details={
                        "index": index,
                        "source_path": expected_source_path,
                    },
                )
            seen_explicit_source_paths.add(source_key)
            read_language = _localized_import_read_language(
                target.get("requested_language")
            )
            source_fields = _import_audio_source_return_fields(
                version=request.version
            )
            source_file = target["source_file"]
            filename_path = expected_audio_file_source_result_path(target["canonical_target_path"],
                source_file.get("path", source_file.get("relative_path")))
            if expected_source_path != filename_path:
                # A generated collision-avoidance path must be absent across
                # all languages, or identify the already bound exact Source.
                read_language = None
            source_rows = _read_object_path_rows(
                expected_source_path,
                fields=source_fields,
                read=read,
                language=read_language,
            )
            if len(source_rows) > 1:
                raise OperationContractError(
                    "AMBIGUOUS_IDENTITY",
                    "The explicit AudioFileSource path is ambiguous.",
                    details={
                        "index": index,
                        "path": expected_source_path,
                        "rows": source_rows,
                    },
                )
            if source_rows:
                source_row = source_rows[0]
                if (
                    not _valid_object_id(source_row.get("id"))
                    or source_row.get("path") != expected_source_path
                    or _object_type_token(source_row.get("type"))
                    != "audiofilesource"
                    or not _object_class_matches(source_row.get("classId"), target.get("audio_source_class_id"))
                ):
                    raise OperationContractError(
                        "INVALID_READBACK",
                        "The sealed media path did not return one exact canonical AudioFileSource identity.",
                        details={
                            "index": index,
                            "path": expected_source_path,
                            "row": source_row,
                        },
                    )
            if expected_source_path != filename_path and source_rows and (
                not _valid_object_id(target.get("localized_audio_file_source_id"))
                or not _same_identity(source_rows[0].get("id"), target["localized_audio_file_source_id"])
            ):
                raise OperationContractError("TARGET_EXISTS", "The generated localized Source child path is already occupied outside the selected language binding.",
                    details={"path": expected_source_path, "rows": source_rows})
            target["explicit_audio_file_source_pre_state_rows"] = source_rows
            source_snapshot: dict[str, Any] = {
                "path": expected_source_path,
                "fields": source_fields,
                "rows": source_rows,
            }
            if read_language is not None:
                source_snapshot["options"] = _import_object_get_options(
                    source_fields,
                    language=read_language,
                )
            path_snapshots.append(source_snapshot)
            targets[index] = target

    preflight_consumed_fields: list[dict[str, Any]] = []
    localized_existing_wire_normalizations: list[dict[str, Any]] = []
    if source_operation == "audio.import" and import_operation == "useExisting":
        raw_dispatch_rows = dispatch_args.get("imports")
        if (
            not isinstance(raw_dispatch_rows, list)
            or len(raw_dispatch_rows) != len(targets)
            or not all(isinstance(row, Mapping) for row in raw_dispatch_rows)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio.import dispatch rows are not bound one-to-one to targets.",
            )
        trusted_dispatch_rows: list[dict[str, Any]] = []
        for index, (raw_row, target) in enumerate(
            zip(raw_dispatch_rows, targets, strict=True)
        ):
            row = dict(raw_row)
            language = target.get("requested_language")
            localized_existing = (
                bool(target.get("pre_state_rows"))
                and isinstance(language, str)
                and language.casefold() != "sfx"
            )
            if localized_existing:
                target_path = target.get("canonical_target_path")
                canonical_parent = target.get("canonical_parent_path")
                pre_state_rows = target.get("pre_state_rows")
                requested_type = target.get("requested_object_type")
                if (
                    not isinstance(target_path, str)
                    or not isinstance(canonical_parent, str)
                    or not isinstance(pre_state_rows, list)
                    or len(pre_state_rows) != 1
                    or not isinstance(pre_state_rows[0], Mapping)
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A localized existing audio.import target lacks its exact canonical live pre-state.",
                        details={"index": index, "target": target},
                    )
                parent, separator, leaf = target_path.rpartition("\\")
                if (
                    not separator
                    or not parent
                    or not leaf
                    or canonical_parent != parent
                    or "<" in target_path
                    or ">" in target_path
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A localized existing audio.import target has a malformed canonical logical path.",
                        details={
                            "index": index,
                            "target_path": target_path,
                            "canonical_parent_path": canonical_parent,
                        },
                    )
                live_type = pre_state_rows[0].get("type")
                if not _import_object_type_matches(live_type, "Sound Voice"):
                    raise OperationContractError(
                        "INVALID_TARGET_TYPE",
                        "A localized existing audio.import target must resolve to a Sound Voice-compatible object.",
                        details={
                            "index": index,
                            "target_path": target_path,
                            "required_type": "Sound Voice",
                            "actual_type": live_type,
                        },
                    )
                if (
                    isinstance(requested_type, str)
                    and _object_type_token(requested_type) not in {"sound", "soundvoice"}
                ):
                    raise OperationContractError(
                        "INVALID_TARGET_TYPE",
                        "An explicit object_type conflicts with the localized Sound Voice wire target.",
                        details={
                            "index": index,
                            "target_path": target_path,
                            "requested_type": requested_type,
                            "required_type": "Sound Voice",
                        },
                    )
                input_object_path = row.get("objectPath")
                if not isinstance(input_object_path, str):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A localized existing audio.import row lacks its requested objectPath.",
                        details={"index": index, "objectPath": input_object_path},
                    )
                localized_active_source = (target.get("localized_audio_file_source_id")
                    if "localized_source_snapshot" in target else _bind_localized_import_source(target, read=read,
                        preserve_media_version=request.version if target.get("dialogue_association_binding") else None))
                source_kind = target.get("source_file", {}).get("kind")
                metadata_fields = []
                for expected in target.get("localized_owner_field_metadata", []):
                    observed = _read_property_info(read, object_id=target["preexisting_id"], name=expected["name"]).as_dict()
                    if not _native_snapshot_equal(observed, expected):
                        raise OperationContractError(
                            "INVALID_METADATA", "Localized owner field metadata differs from its validated class metadata.",
                            details={"index": index, "field": expected["name"], "expected": expected, "actual": observed},
                        )
                    metadata_fields.append(observed)
                if metadata_fields:
                    target["condition_metadata_guard"] = {"object_id": target["preexisting_id"], "fields": metadata_fields}
                # Console 2021/2022 reuse the language source through the typed
                # Sound Voice path; source-GUID importLocation silently imports
                # nothing there. Console 2025 instead needs that exact source
                # location to avoid creating a duplicate same-language source.
                # Keep the older wire shape outside the established 2025 lane.
                localized_guid_location = (
                    _valid_object_id(localized_active_source) and request.version == "2025.1"
                )
                wire_object_path = (
                    "" if localized_guid_location
                    else f"{canonical_parent}\\<Sound Voice>{leaf}"
                )
                row["objectPath"] = wire_object_path
                if localized_guid_location:
                    row["importLocation"] = localized_active_source
                consumed: list[str] = []
                if "objectType" in row:
                    row.pop("objectType")
                    consumed.append("object_type")
                expected_wire_fields = {
                    "audioFileBase64" if source_kind == "inline_base64" else "audioFile", "objectPath", "importLanguage",
                }
                # Preserve ordinary import fields through the localized source
                # binding. Their existing oracles verify placement, source notes,
                # and the new Event/Action independently after dispatch.
                for requested, native in (
                    ("requested_originals_subfolder", "originalsSubFolder"),
                    ("requested_notes", "notes"),
                    ("requested_audio_source_notes", "audioSourceNotes"),
                    ("validated_events", "event"),
                    ("switch_assignment_binding", "switchAssignation"),
                    ("dialogue_association_binding", "dialogueEvent"),
                ):
                    if requested in target:
                        expected_wire_fields.add(native)
                if localized_guid_location:
                    expected_wire_fields.add("importLocation")
                if set(row) != expected_wire_fields:
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A localized existing audio.import row did not reduce to the "
                        "closed versioned localized-source wire contract.",
                        details={
                            "index": index,
                            "target_path": target.get("canonical_target_path"),
                            "actual_fields": sorted(str(key) for key in row),
                            "expected_fields": sorted(expected_wire_fields),
                        },
                    )
                localized_existing_wire_normalizations.append(
                    {
                        "index": index,
                        "input_object_path": input_object_path,
                        "logical_target_path": target_path,
                        "wire_object_path": wire_object_path,
                        "wire_object_type": "Sound Voice",
                        "basis": {
                            "import_operation": "useExisting",
                            "preexisting_id": target.get("preexisting_id"),
                            "reflected_type": live_type,
                            "requested_language": language,
                            "localized_source_id": localized_active_source,
                        },
                    }
                )
                if consumed:
                    preflight_consumed_fields.append(
                        {
                            "index": index,
                            "target_path": target.get("canonical_target_path"),
                            "fields": consumed,
                            "proof": "live target type matched before dispatch",
                        }
                    )
            trusted_dispatch_rows.append(row)
        dispatch_args = {**dict(dispatch_args), "imports": trusted_dispatch_rows}
        plan = {**dict(plan), "dispatch_args": dispatch_args}

    requested_languages = sorted(
        {
            str(target["requested_language"])
            for target in targets
            if language_requires_live_project_validation(
                target.get("requested_language")
            )
        }
    )
    language_validation_flag = oracle.get(
        "language_requires_live_project_validation"
    )
    if (
        not isinstance(language_validation_flag, bool)
        or language_validation_flag != bool(requested_languages)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Closed import language-validation policy is malformed.",
            details={
                "declared": language_validation_flag,
                "localized_languages": requested_languages,
            },
        )
    # Every copied-media hash proof is bound to the live Project Originals
    # root.  This also gives Wine ``Y:\``/``Z:\`` result paths one sealed,
    # exact wire-to-host mapping and prevents verification against an
    # unrelated host file with matching bytes.
    media_present = any(target.get("media_expected") is True for target in targets)
    originals_context: Mapping[str, Any] | None = (
        _read_import_originals_context(
            request.version,
            read=read,
        )
        if media_present
        else None
    )
    if source_operation == "audio.import" and import_operation == "useExisting" and originals_context is not None:
        dispatch_args = _normalize_existing_sfx_imports(
            targets, dispatch_args, originals_context, version=request.version, read=read,
        )
        plan = {**dict(plan), "dispatch_args": dispatch_args}
    _reconcile_import_media_ownership(targets)

    from .effect_render_conditions import prepare_import, EffectRenderConditionError
    try:
        render_state = prepare_import(targets, version=request.version, operation=source_operation,
            import_operation=import_operation, read=read)
    except EffectRenderConditionError as exc:
        raise OperationContractError(exc.code, str(exc), details=exc.details) from exc
    native_row_mapping: list[dict[str, Any]] = []
    if source_operation == "audio.import":
        dispatch_args, native_row_mapping = _materialize_audio_import_dynamic_rows(
            dispatch_args=dispatch_args,
            targets=targets,
            version=request.version,
        )
        if request.version == "2025.1":
            # This lane has proven source-GUID importLocation support. Bind only
            # media rows; expanded Sound property rows retain their own target.
            for mapping in native_row_mapping:
                target = targets[mapping["logical_index"]]
                source_id = target.get("existing_sfx_source_id")
                if source_id is None:
                    continue
                for native in mapping["native_rows"]:
                    row = dispatch_args["imports"][native["native_index"]]
                    if "audioFile" not in row and "audioFileBase64" not in row:
                        continue
                    row["objectPath"] = ""
                    row["importLocation"] = source_id
                    row.pop("objectType", None)
                    # Source identity and copied-media destination are separate
                    # native inputs. Retain the live-attested Originals folder:
                    # dropping it flattens same-basename SFX rows onto one file.
                    native["object_path"] = ""
                    native["canonical_result_path"] = target["expected_audio_file_source_result_path"]
        plan = {**dict(plan), "dispatch_args": dispatch_args}

    language_inventory: Mapping[str, Any] | None = None
    if requested_languages:
        language_inventory = _read_import_language_inventory(request.version, read=read)
        available_names = {
            str(row["name"])
            for row in language_inventory.get("languages", [])
            if isinstance(row, Mapping) and isinstance(row.get("name"), str)
        }
        unavailable = [name for name in requested_languages if name not in available_names]
        if unavailable:
            raise OperationContractError(
                "IMPORT_LANGUAGE_UNAVAILABLE",
                "Every import language must exactly match the live Project language inventory.",
                details={
                    "requested": requested_languages,
                    "unavailable": unavailable,
                    "available": sorted(available_names),
                },
            )

    uri = (
        "ak.wwise.core.audio.import"
        if source_operation == "audio.import"
        else "ak.wwise.core.audio.importTabDelimited"
    )
    preview = _closed_operation_preview(
        uri=uri,
        args=dispatch_args,
        options={
            "return": _dedupe_fields(
                field
                for target in targets
                for field in _import_target_return_fields(
                    target,
                    version=request.version,
                )
            )
        },
        version=request.version,
        family="import",
        metadata={
            "closed_import_plan": plan.get("contract"),
            "import_operation": import_operation,
            "target_count": len(targets),
            "native_row_count": (
                len(dispatch_args.get("imports", []))
                if source_operation == "audio.import"
                and isinstance(dispatch_args.get("imports"), list)
                else 1
            ),
            "caller_expected_rows_accepted": False,
            "source_control_policy": source_control_policy,
            "preflight_consumed_fields": preflight_consumed_fields,
            **({"effect_render_read_view": render_state["field_read_platform"]} if render_state else {}),
            **(
                {"native_row_mapping": native_row_mapping}
                if native_row_mapping
                else {}
            ),
            **(
                {
                    "localized_existing_wire_normalizations": localized_existing_wire_normalizations,
                }
                if localized_existing_wire_normalizations
                else {}
            ),
        },
    )
    file_proofs: list[dict[str, Any]] = []
    if isinstance(plan.get("import_file_proof"), Mapping):
        file_proofs.append({"field": "import_file", "proof": dict(plan["import_file_proof"])})
    for proof_key in ("file_proofs", "source_file_proofs"):
        raw_proofs = plan.get(proof_key)
        if isinstance(raw_proofs, list):
            for proof in raw_proofs:
                if isinstance(proof, Mapping):
                    label = f"{proof_key}[{len(file_proofs)}]"
                    file_proofs.append({"field": label, "proof": dict(proof)})
    for index, target in enumerate(targets):
        if isinstance(target.get("existing_sfx_source_file_proof"), Mapping):
            file_proofs.append({"field": f"existing_sfx_active_original[{index}]", "proof": dict(target["existing_sfx_source_file_proof"])})
    for index, target in enumerate(targets):
        snapshot = target.get("localized_source_snapshot", {})
        for proof in snapshot.get("media_proofs", []):
            file_proofs.append({"field": f"owner_only_sources[{index}].{proof['source_id']}", "proof": dict(proof)})
    wire_path_input_audit: dict[str, Any] | None = None
    if source_operation == "audio.importTabDelimited":
        import_file_proof = plan.get("import_file_proof")
        import_file_path = dispatch_args.get("importFile")
        proven_path = (
            import_file_proof.get("path")
            if isinstance(import_file_proof, Mapping)
            else None
        )
        if (
            not isinstance(import_file_path, str)
            or not isinstance(proven_path, str)
            or not Path(proven_path).is_absolute()
            or import_file_path != proven_path
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Tab-delimited import wire-path input is not bound to its canonical file proof.",
            )
        wire_path_input_audit = {
            "contract": WWISE_WIRE_PATH_INPUT_AUDIT_CONTRACT,
            "uri": uri,
            "scope": "transient_dispatch_read_paths_only",
            "paths": [
                {
                    "section": "args",
                    "json_path": "$.args.importFile",
                    "field": "importFile",
                    "role": "read",
                    "raw_path": import_file_path,
                    "resolved_path": proven_path,
                }
            ],
        }
    guard = {
        "source_operation": source_operation,
        "class_metadata": [row for target in targets for row in target.get("class_metadata", [])],
        "file_proofs": file_proofs,
        "path_snapshots": path_snapshots,
        "dialogue_associations": [binding for target in targets for binding in target.get("dialogue_association_bindings", [])],
        "switch_assignments": [target["switch_assignment_binding"] for target in targets if "switch_assignment_binding" in target],
        "existing_sfx_source_snapshots": [target["existing_sfx_source_snapshot"] for target in targets
                                          if "existing_sfx_source_snapshot" in target],
        "empty_sfx_source_snapshots": [target["empty_sfx_source_snapshot"] for target in targets
                                       if "empty_sfx_source_snapshot" in target],
        "localized_source_snapshots": [target["localized_source_snapshot"] for target in targets
                                       if "localized_source_snapshot" in target],
        "source_owner_replace_subtrees": [{"owner": target["explicit_source_owner"], "rows": target["source_owner_replace_subtree"]}
            for target in targets if "source_owner_replace_subtree" in target],
        "owner_only_replace_subtrees": [target["owner_only_replace_subtree"] for target in targets
            if "owner_only_replace_subtree" in target],
        "planned_owner_field_metadata": [target["planned_owner_field_metadata"] for target in targets
            if "planned_owner_field_metadata" in target],
        "language_inventory": _json_mapping(language_inventory) if language_inventory is not None else None,
    }
    if wire_path_input_audit is not None:
        guard["wire_path_input_audit"] = wire_path_input_audit
    guard["originals_context"] = (
        _json_mapping(originals_context)
        if originals_context is not None
        else None
    )
    verification = {
        "kind": "closed-audio-import",
        "source_operation": source_operation,
        "uri": uri,
        "version": request.version,
        "import_operation": import_operation,
        "targets": targets,
        **({"owner_only_language_inventory": _json_mapping(language_inventory)}
           if any(target.get("localized_owner_fields") is True for target in targets) else {}),
        "allowed_result_paths": sorted(allowed_result_paths),
        "result_contract": oracle.get("result_contract"),
        "error_log_is_failure": True,
        "native_directive_boundaries": sorted(
            {
                boundary
                for target in targets
                for boundary, present in (
                    ("decision_path_sequence_not_read_back", any(binding.get("requested_effect") == "associate_explicit_path" for binding in target.get("dialogue_association_bindings", []))),
                    (
                        "dialogue_event_result_and_target_verified_side_effect_not_fully_reconstructed",
                        "dialogue_association_binding" not in target and ("requested_dialogue_event" in target
                        or bool(target.get("requested_dialogue_events"))),
                    ),
                    (
                        "switch_assignment_result_and_target_verified_side_effect_not_fully_reconstructed",
                        "switch_assignment_binding" not in target and ("requested_switch_assignment" in target
                        or bool(target.get("requested_switch_assignments"))),
                    ),
                )
                if present
            }
        ),
    }
    verification["originals_context"] = (
        _json_mapping(originals_context)
        if originals_context is not None
        else None
    )
    cleanup = {
        "kind": "retain-project-and-outputs",
        "automatic": False,
        "automatic_retry": False,
        "irreversible": import_operation == "replaceExisting",
        "created_guid_source": "execution_result.result.objects",
    }
    state = {"closed_import_plan": _json_mapping(plan), "import_guard": guard, **render_state}
    localized_metadata_guards = [target["condition_metadata_guard"] for target in targets if "condition_metadata_guard" in target]
    if localized_metadata_guards:
        state["condition_metadata_guards"] = [*state.get("condition_metadata_guards", []), *localized_metadata_guards]
    return preview, roles, state, verification, cleanup


def _resolve_import_anchor(
    target_path: str,
    *,
    role: str,
    read: ReadCall,
    version: str,
    audio_file_source_parent: bool = False,
) -> tuple[ResolvedObject, list[dict[str, Any]]]:
    segments = target_path[1:].split("\\") if target_path.startswith("\\") else []
    if len(segments) < 3:
        raise OperationContractError("INVALID_TARGET", "Import target path is too shallow.")
    empty_snapshots: list[dict[str, Any]] = []
    for end in range(len(segments) - 1, 1, -1):
        candidate = "\\" + "\\".join(segments[:end])
        rows = _read_object_path_rows(candidate, fields=IDENTITY_RETURN_FIELDS, read=read)
        if not rows:
            empty_snapshots.append(
                {
                    "path": candidate,
                    "fields": list(IDENTITY_RETURN_FIELDS),
                    "rows": [],
                }
            )
            continue
        if len(rows) != 1:
            raise OperationContractError("AMBIGUOUS_IDENTITY", "Import anchor path is ambiguous.", details={"path": candidate})
        row = rows[0]
        if row.get("path") != candidate:
            raise OperationContractError(
                "IDENTITY_MISMATCH",
                "Import anchor query returned an object at a different path.",
                details={"requested_path": candidate, "actual_row": row},
            )
        object_id = row.get("id")
        if not _valid_object_id(object_id):
            raise OperationContractError("INVALID_READBACK", "Import anchor lacks a canonical GUID.")
        resolved = ResolvedObject(
            identity=ObjectIdentity(path=candidate),
            object=object_id,
            resolution="live-path",
            row=row,
        )
        if not (audio_file_source_parent and end == len(segments) - 1
                and _object_type_token(row.get("type")) == "sound"):
            _require_import_parent(resolved, index=0, version=version)
        return resolved, empty_snapshots
    raise OperationContractError(
        "IMPORT_ANCHOR_NOT_FOUND",
        "No writable existing ancestor was found for the import target.",
        details={"target_path": target_path, "role": role},
    )


def _import_result_paths_from_anchor(anchor_path: str, target_path: str) -> list[str]:
    """Return the only result paths one import row may legitimately create.

    The anchor is the deepest live ancestor found during preflight, so every
    intermediate path below it was absent before dispatch.  This derives a
    closed allowlist without accepting arbitrary extra result objects.
    """

    if not anchor_path.startswith("\\") or not target_path.startswith("\\"):
        raise OperationContractError(
            "INVALID_READBACK",
            "Import anchor and target paths must be absolute Wwise paths.",
        )
    anchor = anchor_path.rstrip("\\")
    if not target_path.casefold().startswith((anchor + "\\").casefold()):
        raise OperationContractError(
            "IDENTITY_MISMATCH",
            "Import target is not a strict descendant of its live anchor.",
            details={"anchor_path": anchor_path, "target_path": target_path},
        )
    suffix = target_path[len(anchor) + 1 :]
    segments = suffix.split("\\")
    if not segments or any(not segment for segment in segments):
        raise OperationContractError(
            "INVALID_TARGET",
            "Import target contains an invalid path segment below its anchor.",
            details={"anchor_path": anchor_path, "target_path": target_path},
        )
    paths: list[str] = []
    current = anchor
    for segment in segments:
        current += "\\" + segment
        paths.append(current)
    return paths


def _import_target_return_fields(
    target: Mapping[str, Any],
    *,
    version: str,
) -> list[str]:
    fields = [*IDENTITY_RETURN_FIELDS, "classId"]
    if _object_type_token(target.get("requested_object_type")) == "audiofilesource":
        fields.extend(["audioSource:language", "originalWavFilePath" if version == "2021.1" else "originalFilePath"])
    # Wwise 2021.1 rejects the otherwise useful ``activeSource`` and
    # ``originalFilePath`` accessors on the imported Sound object.  Its import
    # result still returns the created AudioFileSource, so the verifier binds
    # that child directly and uses the older Sound accessors for language/path.
    if _object_type_token(target.get("requested_object_type")) != "audiofilesource":
        fields.extend(
            ("sound:originalWavFilePath", "audioSource:language")
            if version == "2021.1"
            else ("activeSource", "originalFilePath", "sound:originalWavFilePath", "audioSource:language")
        )
    if (
        _object_type_token(target.get("requested_object_type")) == "musictrack"
        and target.get("media_expected") is True
    ):
        fields.append("@Sequences")
    for key in ("validated_properties", "validated_references"):
        descriptors = target.get(key)
        if not isinstance(descriptors, list):
            continue
        for descriptor in descriptors:
            name = descriptor.get("name") if isinstance(descriptor, Mapping) else None
            if isinstance(name, str) and name:
                fields.append(f"@{name}")
    # Wwise 2022.1 rejects ``originalRelativeFilePath``, and the manifests do
    # not establish dynamic object.get accessor support in the other lanes.
    # Every lane therefore derives the relative path from an authoritative
    # Project Originals root plus the absolute copied-file accessor.
    return _dedupe_fields(fields)


def _import_audio_source_return_fields(*, version: str) -> list[str]:
    fields = [
        "id",
        "classId",
        "name",
        "type",
        "path",
        "notes",
        "audioSource:language",
    ]
    if version != "2021.1":
        fields.insert(-1, "originalFilePath")
    return fields


def _normalize_import_event_action_type(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _import_event_action_target_matches(
    value: Any,
    *,
    expected_id: Any,
    expected_path: str,
) -> bool:
    if not _valid_object_id(expected_id) or not expected_path.startswith("\\"):
        return False
    if isinstance(value, Mapping):
        compared = False
        if "id" in value:
            compared = True
            if not _same_identity(value.get("id"), expected_id):
                return False
        if "path" in value:
            compared = True
            if not _same_identity(value.get("path"), expected_path):
                return False
        if "object" in value:
            compared = True
            if not _import_event_action_target_matches(
                value.get("object"),
                expected_id=expected_id,
                expected_path=expected_path,
            ):
                return False
        return compared
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return _same_identity(value, expected_id) or _same_identity(value, expected_path)
    return False


def _prepare_closed_soundbank_operation(
    request: OperationRequest,
    *,
    arguments: Mapping[str, Any],
    read: ReadCall,
) -> tuple[SemanticPreview, dict[str, ResolvedObject], dict[str, Any], dict[str, Any], dict[str, Any]]:
    roles: dict[str, ResolvedObject] = {}
    io_root = _non_empty_string(arguments.get("io_root"), field="io_root")
    project_info, project_authority, project_validation = _soundbank_project_info(
        request.version,
        io_root=io_root,
        roles=roles,
        read=read,
    )
    if request.operation == "soundbank.generate":
        plan_arguments = _normalize_generate_arguments(arguments, roles=roles, read=read)
        plan = _build_soundbank_plan(
            request.operation,
            plan_arguments,
            version=request.version,
            project_info=project_info,
            io_root=io_root,
            project_context_authority=project_authority,
        )
    elif request.operation == "soundbank.convertExternalSources":
        plan_arguments = {"sources": [dict(row) for row in _mapping_sequence(arguments.get("sources"), field="sources")]}
        plan = _build_soundbank_plan(
            request.operation,
            plan_arguments,
            version=request.version,
            project_info=project_info,
            io_root=io_root,
            project_context_authority=project_authority,
            read=read,
        )
        _resolve_external_source_conversions(plan, roles=roles, read=read)
    else:
        files = arguments.get("files")
        if not isinstance(files, list):  # parse_operation_request closes this branch.
            raise OperationContractError("INVALID_ARGUMENT", "files must be an array.")
        plan_arguments = {"files": list(files)}
        plan = _build_soundbank_plan(
            request.operation,
            plan_arguments,
            version=request.version,
            project_info=project_info,
            io_root=io_root,
            project_context_authority=project_authority,
        )

    snapshots = _capture_soundbank_artifact_snapshots(plan, io_root=io_root)
    definition_oracle: Mapping[str, Any] | None = None
    if request.operation == "soundbank.processDefinitionFiles":
        definition_oracle = _prepare_definition_oracle(plan, version=request.version, roles=roles, read=read)

    uri = describe_operation(request.operation).uri
    dispatch_args = plan.get("dispatch_args")
    if not isinstance(dispatch_args, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Closed SoundBank plan lacks dispatch_args.")
    wire_path_io_audit: Mapping[str, Any] | None = None
    if request.operation in {
        "soundbank.convertExternalSources",
        "soundbank.processDefinitionFiles",
    }:
        try:
            wire_path_io_audit = validate_isolated_io(
                version=request.version,
                uri=uri,
                args=dispatch_args,
                options={},
                io_root=io_root,
            ).as_dict()
        except IOPolicyError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details={"io_policy": exc.as_dict()},
            ) from exc
    preview = _closed_operation_preview(
        uri=uri,
        args=dispatch_args,
        options={},
        version=request.version,
        family="closed-soundbank",
        metadata={
            "closed_soundbank_plan": plan.get("contract"),
            "plan_sha256": plan.get("plan_sha256"),
            "project_context_authority": project_authority,
            "project_info_validation": project_validation,
            "artifact_snapshot_count": len(snapshots),
            "caller_expected_rows_accepted": False,
        },
    )
    guard: dict[str, Any] = {
        "kind": request.operation,
        "version": request.version,
        "plan_arguments": _json_mapping(plan_arguments),
        "io_root": io_root,
        "project_context_authority": project_authority,
        "plan_sha256": plan.get("plan_sha256"),
        "artifact_snapshots": snapshots,
    }
    if request.operation == "soundbank.generate":
        selection_reads = []
        if "all_user_soundbanks" in arguments:
            selection_reads.append({"query": "from type SoundBank take 65",
                "rows": plan_arguments["allUserSoundBanks"]["inventory"]})
        for bank in arguments["soundbanks"]:
            if bank.get("temporary"):
                query, rows = _read_named_type_rows("SoundBank", bank["name"], read=read, take=2)
                if rows:
                    raise OperationContractError("NAME_COLLISION", "A temporary SoundBank name already exists.",
                        details={"name": bank["name"], "rows": rows})
                selection_reads.append({"query": query, "rows": []})
        guard["generation_selection_reads"] = selection_reads
    if wire_path_io_audit is not None:
        guard["io_audit"] = _json_mapping(wire_path_io_audit)
    if definition_oracle is not None:
        guard["definition_oracle"] = _json_mapping(definition_oracle)
    verification: dict[str, Any] = {
        "kind": (
            "soundbank-definition-exact"
            if request.operation == "soundbank.processDefinitionFiles"
            else "soundbank-artifact-exact"
        ),
        "source_operation": request.operation,
        "uri": uri,
        "version": request.version,
        "plan": _json_mapping(plan),
        "artifact_snapshots": snapshots,
    }
    if request.operation == "soundbank.generate":
        # The ordinary compact transaction projection preserves this field.
        # Keep the weaker memory boundary visible before authorization.
        files_requested = plan["artifact_plan"]["bank_files_requested"]
        verification["verification_scope"] = {
            "output": "files" if files_requested else "memory",
            "business_state_requires_artifacts": plan["oracle"]["business_state_requires_artifacts"],
            "boundary": plan["oracle"]["verification_boundary"],
            "transaction_captures_topic_data": False,
            "memory_data_topic": "ak.wwise.core.soundbank.generated",
            "memory_data_subscription_required_before_generation": not files_requested,
        }
        if plan["scope"]["all_platforms"]:
            # This exact scope is required notice, including in compact/digest
            # transaction projections. The existing output ceiling fails closed
            # rather than hiding configured destinations before authorization.
            verification["verification_scope"]["all_configured_platforms"] = [
                {"id": row["id"], "name": row["name"], "base_name": row["baseName"],
                 "bank_output_root": row["soundBankPath"], "copied_media_output_root": row["copiedMediaPath"]}
                for row in plan["artifact_plan"]["platforms"]
            ]
            verification["verification_scope"]["platform_scope_strategy"] = "bounded_live_enumeration"
    if definition_oracle is not None:
        verification["definition_oracle"] = _json_mapping(definition_oracle)
        weak_banks = [bank for bank in definition_oracle["banks"] if bank["expected_inclusions"] is None]
        verification["verification_scope"] = {
            "mode": "result_schema_only" if weak_banks else "exact_inclusion_readback",
            "business_state_verification_available": not bool(weak_banks),
            "unverified_banks": [{"name": bank["name"], "reasons": bank["verification_boundary_reasons"]} for bank in weak_banks],
            "boundary": "Repeated-file merge, repeated-object filter precedence, preexisting inclusion preservation/removal and GameSync exclusion effects are not independently verified; a successful empty result does not establish those effects.",
        }
    cleanup = {
        "kind": "retain-project-and-outputs",
        "automatic": False,
        "automatic_retry": False,
        "failure_policy": "retain_project_and_outputs_for_diagnosis",
        "success_policy": "retain_project_and_outputs",
        "io_root": io_root,
    }
    return preview, roles, {"soundbank_guard": guard}, verification, cleanup


def _soundbank_project_info(
    version: str,
    *,
    io_root: str,
    roles: dict[str, ResolvedObject],
    read: ReadCall,
) -> tuple[dict[str, Any], str, Mapping[str, Any]]:
    if version == "2021.1":
        query = "from type Project take 2"
        options = {
            "return": [
                "id",
                "name",
                "type",
                "path",
                "filePath",
                "workunitIsDirty",
            ]
        }
        result = read(OBJECT_GET_URI, {"waql": query}, options)
        rows = _rows(result)
        if len(rows) != 1:
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "Wwise 2021.1 must expose exactly one live Project row with file evidence.",
                details={"query": query, "rows": rows},
            )
        row = rows[0]
        if row.get("type") != "Project" or row.get("path") != "\\":
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "The Wwise 2021.1 Project query must return the unique Project root at path \\.",
                details={"row": row},
            )
        project_file = _localize_waapi_file_path(row.get("filePath"))
        try:
            project_info = parse_wwise_2021_project_file(
                project_file,
                io_root=io_root,
                live_project_id=row.get("id"),
                live_project_name=row.get("name"),
                workunit_is_dirty=row.get("workunitIsDirty"),
            )
        except SoundBankContractError as exc:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        roles["active_project"] = _resolved_waql_row(query, row)
        source = project_info.get("wwiseProjectFile")
        return project_info, "waapi_object_get_filePath_plus_hashed_wproj", {
            "strategy": "live_object_get_filePath_plus_hashed_strict_wproj",
            "query": query,
            "options": options,
            "active_project_id": row.get("id"),
            "file_proof_sha256": (
                source.get("file_proof", {}).get("proof_sha256")
                if isinstance(source, Mapping)
                and isinstance(source.get("file_proof"), Mapping)
                else None
            ),
        }

    result = read(GET_PROJECT_INFO_URI, {}, {})
    try:
        validation = validate_semantic_result(GET_PROJECT_INFO_URI, result, version=version)
    except SemanticValidationError as exc:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "core.getProjectInfo did not match the packaged versioned result schema.",
            details=exc.as_dict(),
        ) from exc
    localized = _localize_soundbank_project_info(result, io_root=io_root)
    return localized, "waapi_getProjectInfo", validation.as_dict()


def _localize_soundbank_project_info(
    value: Mapping[str, Any],
    *,
    io_root: str,
) -> dict[str, Any]:
    """Bind live ``getProjectInfo`` paths to the selected project.

    Wwise running through Wine reports absolute host paths with ``Y:``/``Z:``
    spellings.  Some builds also report project-setting directories relative to
    the project root.  Neither form may be interpreted relative to this
    process' current working directory: the live project file is the authority
    for the relative base, and every localized path must remain under the
    already explicit transaction ``io_root``.
    """

    normalized = dict(value)
    project_file = Path(
        _localize_waapi_file_path(
            value.get("path"),
            field="project_info.path",
        )
    )
    io_path = Path(
        _localize_waapi_file_path(
            io_root,
            field="io_root",
        )
    )
    project_file_resolved = project_file.resolve(strict=False)
    io_resolved = io_path.resolve(strict=False)
    if not _path_is_within(project_file_resolved, io_resolved):
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "The active project file is outside the explicit SoundBank I/O root.",
            details={
                "project_info.path": str(project_file),
                "localized_project_path": str(project_file_resolved),
                "io_root": str(io_resolved),
            },
        )
    project_root = project_file.parent

    raw_directories = value.get("directories")
    if not isinstance(raw_directories, Mapping):
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "project_info.directories must be a JSON object.",
        )
    directories = dict(raw_directories)
    localized_root = _localize_soundbank_project_directory(
        raw_directories.get("root"),
        field="project_info.directories.root",
        project_root=project_root,
        io_root=io_path,
        allow_parent_segments=False,
    )
    if localized_root.resolve(strict=False) != project_root.resolve(strict=False):
        raise OperationContractError(
            "PROJECT_PATH_MISMATCH",
            "project_info.directories.root does not identify the directory containing the active project file.",
            details={
                "project_info.path": str(project_file),
                "reported_root": raw_directories.get("root"),
                "localized_root": str(localized_root),
                "expected_root": str(project_root),
            },
        )
    directories["root"] = str(localized_root)
    for field_name in (
        "cache",
        "originals",
        "soundBankOutputRoot",
        "commands",
        "properties",
    ):
        if field_name not in raw_directories:
            continue
        directories[field_name] = str(
            _localize_soundbank_project_directory(
                raw_directories[field_name],
                field=f"project_info.directories.{field_name}",
                project_root=localized_root,
                io_root=io_path,
            )
        )

    raw_platforms = value.get("platforms")
    if not isinstance(raw_platforms, list):
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            "project_info.platforms must be a JSON array.",
        )
    platforms: list[dict[str, Any]] = []
    for index, raw_platform in enumerate(raw_platforms):
        if not isinstance(raw_platform, Mapping):
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                "project_info.platforms entries must be JSON objects.",
                details={"index": index},
            )
        platform = dict(raw_platform)
        for field_name in ("soundBankPath", "copiedMediaPath"):
            if field_name not in raw_platform:
                continue
            platform[field_name] = str(
                _localize_soundbank_project_directory(
                    raw_platform[field_name],
                    field=f"project_info.platforms[{index}].{field_name}",
                    project_root=localized_root,
                    io_root=io_path,
                )
            )
        platforms.append(platform)

    normalized["path"] = str(project_file)
    normalized["directories"] = directories
    normalized["platforms"] = platforms
    return normalized


def _localize_soundbank_project_directory(
    value: Any,
    *,
    field: str,
    project_root: Path,
    io_root: Path,
    allow_parent_segments: bool = True,
) -> Path:
    if not isinstance(value, str) or not value or value != value.strip() or "\x00" in value:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            f"{field} must be a non-empty path string.",
            details={field: value},
        )
    try:
        parse_absolute_host_path(value, allow_trailing_separator=True)
    except HostPathError:
        try:
            relative = parse_relative_host_path(
                value,
                allow_current_directory=True,
                allow_parent_segments=allow_parent_segments,
            )
        except HostPathError as exc:
            raise OperationContractError(
                "INVALID_PROJECT_CONTEXT",
                f"{field} contains an unsafe relative path.",
                details={field: value, "path_error": str(exc)},
            ) from exc
        candidate = project_root.joinpath(*relative.components)
    else:
        candidate = Path(_localize_waapi_file_path(value, field=field))
    try:
        resolved = candidate.resolve(strict=False)
        io_resolved = io_root.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            f"{field} could not be resolved safely.",
            details={field: value, "localized": str(candidate), "error": str(exc)},
        ) from exc
    if not _path_is_within(resolved, io_resolved):
        raise OperationContractError(
            "INVALID_PROJECT_CONTEXT",
            f"{field} resolves outside the explicit SoundBank I/O root.",
            details={
                field: value,
                "localized": str(candidate),
                "resolved": str(resolved),
                "io_root": str(io_resolved),
            },
        )
    return resolved


def _normalize_generate_arguments(
    arguments: Mapping[str, Any],
    *,
    roles: dict[str, ResolvedObject],
    read: ReadCall,
) -> dict[str, Any]:
    normalized_banks: list[dict[str, Any]] = []
    for bank_index, bank in enumerate(_mapping_sequence(arguments.get("soundbanks"), field="soundbanks")):
        normalized: dict[str, Any] = {
            "name": bank.get("name"),
            "artifactExpectation": bank.get("artifact_expectation"),
        }
        for public_name, plan_name, expected_type in (
            ("events", "events", "Event"),
            ("aux_busses", "auxBusses", "AuxBus"),
        ):
            if public_name not in bank:
                continue
            values = bank.get(public_name)
            if not isinstance(values, list):
                raise OperationContractError("INVALID_ARGUMENT", f"soundbanks[{bank_index}].{public_name} must be an array.")
            ids: list[Any] = []
            for value_index, value in enumerate(values):
                role = f"soundbanks[{bank_index}].{public_name}[{value_index}]"
                resolved = _resolve_identity(value, role=role, read=read)
                if resolved.row.get("type") != expected_type:
                    raise OperationContractError(
                        "INVALID_TARGET_TYPE",
                        f"{role} must resolve to {expected_type}.",
                        details={"actual_type": resolved.row.get("type"), "row": dict(resolved.row)},
                    )
                roles[role] = resolved
                ids.append(resolved.object)
            normalized[plan_name] = ids
        for name in ("inclusions", "rebuild"):
            if name in bank:
                normalized[name] = bank[name]
        normalized_banks.append(normalized)
    result: dict[str, Any] = {"soundbanks": normalized_banks}
    if "all_platforms" in arguments:
        if arguments["all_platforms"] is not True or "platforms" in arguments:
            raise OperationContractError("INVALID_SCOPE", "Choose all configured platforms or an explicit platform list.")
        result["allPlatforms"] = True
    elif "platforms" in arguments:
        result["platforms"] = list(arguments["platforms"])
    else:
        raise OperationContractError("INVALID_SCOPE", "Platform selection must be explicit; missing does not imply all.")
    if "all_user_soundbanks" in arguments:
        query = "from type SoundBank take 65"
        rows = _rows(read(OBJECT_GET_URI, {"waql": query}, {"return": list(IDENTITY_RETURN_FIELDS)}))
        if len(rows) > 64:
            raise OperationContractError("RESULT_LIMIT_EXCEEDED", "All-user SoundBank scope exceeds the 64-bank preview bound.")
        seen_ids, seen_names = set(), set()
        for row in rows:
            if (not _valid_object_id(row.get("id")) or row.get("type") != "SoundBank"
                or not isinstance(row.get("name"), str) or not row["name"]
                or not isinstance(row.get("path"), str) or not row["path"]
                or row["id"].casefold() in seen_ids or row["name"].casefold() in seen_names):
                raise OperationContractError("INVALID_READBACK", "All-user SoundBank inventory is malformed or ambiguous.")
            seen_ids.add(row["id"].casefold())
            seen_names.add(row["name"].casefold())
        overrides = {}
        inventory = {row["id"].casefold(): row for row in rows}
        for index, override in enumerate(arguments.get("all_user_bank_expectations", [])):
            role = f"all_user_bank_expectations[{index}].soundbank"
            resolved = _resolve_identity(override["soundbank"], role=role, read=read)
            key = str(resolved.object).casefold()
            captured = inventory.get(key)
            if captured is None or any(resolved.row.get(field) != captured.get(field) for field in ("name", "type", "path")):
                raise OperationContractError("INVALID_SCOPE", "Every artifact expectation override must match a SoundBank in the captured all-user inventory.",
                    details={"role": role, "object": resolved.object})
            if key in overrides:
                raise OperationContractError("DUPLICATE_TARGET", "One all-user SoundBank artifact expectation was supplied twice.")
            overrides[key] = override["artifact_expectation"]
            roles[role] = resolved
        result["soundbanks"] = [{"name": row["name"],
            "artifactExpectation": overrides.get(row["id"].casefold(), arguments["all_user_soundbanks"])} for row in rows]
        result["allUserSoundBanks"] = {"inventory": rows}
    optional_map = {
        "skip_languages": "skipLanguages",
        "write_to_disk": "writeToDisk",
        "languages": "languages",
        "rebuild_soundbanks": "rebuildSoundBanks",
        "clear_audio_file_cache": "clearAudioFileCache",
        "rebuild_init_bank": "rebuildInitBank",
    }
    for public_name, plan_name in optional_map.items():
        if public_name in arguments:
            result[plan_name] = arguments[public_name]
    return result


def _external_source_output_settings(project_info: Mapping[str, Any], arguments: Mapping[str, Any], *,
        io_root: str, read: ReadCall) -> dict[str, Any]:
    """Bind the Project's platform-specific live property, including omission."""
    settings = {}
    for raw in arguments["sources"]:
        if "output" in raw:
            continue
        matches = [row for row in project_info["platforms"]
            if any(row.get(alias) == raw["platform"] for alias in ("id", "name", "baseName"))]
        if len(matches) != 1:
            continue  # The planner retains its exact platform-uniqueness error.
        platform = matches[0]
        if platform["id"] in settings:
            continue
        rows = _read_object_id_rows(project_info["id"],
            fields=["id", "@ExternalSourcesOutputPath"], platform=platform["id"], read=read)
        if (len(rows) != 1 or not _same_identity(rows[0].get("id"), project_info["id"])
                or not isinstance(rows[0].get("@ExternalSourcesOutputPath"), str)):
            raise OperationContractError("INVALID_READBACK", "Project ExternalSourcesOutputPath requires one exact platform-specific string readback.")
        value = rows[0]["@ExternalSourcesOutputPath"]
        if value:
            if any(token in value for token in ("$", "%")) or value.startswith("~"):
                raise OperationContractError("INVALID_PROJECT_CONTEXT", "External Sources output requires a literal owned project path.")
            effective = _localize_soundbank_project_directory(value,
                field="Project.ExternalSourcesOutputPath", project_root=Path(project_info["directories"]["root"]),
                io_root=Path(io_root))
            source = "live_Project_ExternalSourcesOutputPath"
        else:
            # The Core conversion definition documents this literal fallback;
            # it is independent of the configurable converted-media cache.
            name = platform["name"]
            try:
                segment = parse_relative_host_path(name)
            except HostPathError as exc:
                raise OperationContractError("INVALID_PROJECT_CONTEXT", "Default External Sources output needs one safe platform name.") from exc
            if len(segment.components) != 1 or name in {".", ".."}:
                raise OperationContractError("INVALID_PROJECT_CONTEXT", "Default External Sources output needs one safe platform name.")
            effective = Path(project_info["directories"]["root"]) / ".cache" / "ExternalSources" / name
            source = "documented_Core_project_cache_default"
        settings[platform["id"]] = {"raw_value": value, "effective_path": str(effective),
            "platform_id": platform["id"], "source": source}
    return {**project_info, "externalSourcesOutputPaths": settings}


def _build_soundbank_plan(
    operation: str,
    arguments: Mapping[str, Any],
    *,
    version: str,
    project_info: Mapping[str, Any],
    io_root: str,
    project_context_authority: str,
    read: ReadCall | None = None,
) -> dict[str, Any]:
    try:
        if operation == "soundbank.generate":
            return build_generate_operation_plan(
                arguments,
                version=version,
                project_info=project_info,
                io_root=io_root,
                project_context_authority=project_context_authority,
            )
        if operation == "soundbank.convertExternalSources":
            if any("output" not in row for row in arguments["sources"]):
                if read is None:
                    raise OperationContractError("INVALID_PREVIEW", "Omitted External Sources output requires its live Project property binding.")
                project_info = _external_source_output_settings(project_info, arguments, io_root=io_root, read=read)
            return build_external_sources_operation_plan(
                arguments,
                version=version,
                project_info=project_info,
                io_root=io_root,
                project_context_authority=project_context_authority,
            )
        if operation == "soundbank.processDefinitionFiles":
            return build_process_definition_operation_plan(
                arguments,
                version=version,
                project_info=project_info,
                io_root=io_root,
                project_context_authority=project_context_authority,
            )
    except SoundBankContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    raise OperationContractError("INVALID_PREVIEW", f"Unsupported closed SoundBank operation {operation!r}.")


def _capture_soundbank_artifact_snapshots(
    plan: Mapping[str, Any],
    *,
    io_root: str,
) -> list[dict[str, Any]]:
    artifact_plan = plan.get("artifact_plan")
    if not isinstance(artifact_plan, Mapping):
        return []
    roots = artifact_plan.get("snapshot_roots")
    if not isinstance(roots, list):
        return []
    snapshots: list[dict[str, Any]] = []
    try:
        for root in roots:
            if not isinstance(root, str):
                raise SoundBankContractError("INVALID_EVIDENCE", "SoundBank snapshot root must be a string.")
            snapshots.append(capture_artifact_tree(root, io_root=io_root))
    except SoundBankContractError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    return snapshots


def _resolve_external_source_conversions(
    plan: Mapping[str, Any],
    *,
    roles: dict[str, ResolvedObject],
    read: ReadCall,
) -> None:
    oracle = plan.get("oracle")
    names = oracle.get("explicit_conversion_names_require_live_resolution") if isinstance(oracle, Mapping) else None
    if not isinstance(names, list):
        return
    for index, name in enumerate(names):
        if not isinstance(name, str):
            raise OperationContractError("INVALID_PREVIEW", "External Source conversion name must be a string.")
        query, rows = _read_named_type_rows("Conversion", name, read=read, take=2)
        if len(rows) != 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "Every explicit External Sources Conversion setting must resolve live to exactly one object.",
                details={"name": name, "rows": rows},
            )
        roles[f"conversion[{index}]"] = _resolved_waql_row(query, rows[0])


def _prepare_definition_oracle(
    plan: Mapping[str, Any],
    *,
    version: str,
    roles: dict[str, ResolvedObject],
    read: ReadCall,
) -> dict[str, Any]:
    raw_banks = plan.get("soundbanks")
    if not isinstance(raw_banks, list) or not all(isinstance(row, Mapping) for row in raw_banks):
        raise OperationContractError("INVALID_PREVIEW", "Definition plan lacks derived SoundBank rows.")
    target_names = {str(bank.get("name")).casefold() for bank in raw_banks}
    banks: list[dict[str, Any]] = []
    for bank_index, raw_bank in enumerate(raw_banks):
        name = _non_empty_string(raw_bank.get("name"), field=f"definition.soundbanks[{bank_index}].name")
        query, rows = _read_named_type_rows("SoundBank", name, read=read, take=2)
        if len(rows) > 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "A Definition target SoundBank name resolves to more than one object.",
                details={"name": name, "rows": rows},
            )
        preexisting_id: Any = None
        before_inclusions: list[dict[str, Any]] = []
        before_map: dict[str, dict[str, Any]] = {}
        if rows:
            resolved_bank = _resolved_waql_row(query, rows[0])
            preexisting_id = resolved_bank.object
            roles[f"definition.bank[{bank_index}]"] = resolved_bank
            before_result = read(SOUNDBANK_GET_INCLUSIONS_URI, {"soundbank": preexisting_id}, {})
            before_map = _inclusion_map(before_result)
            before_inclusions = _inclusion_rows(before_map)

        expected_map: dict[str, dict[str, Any]] = {}
        declared_inclusions: list[dict[str, Any]] = []
        boundary_reasons = list(raw_bank.get("verification_boundary_reasons", []))
        if before_map:
            boundary_reasons.append("nonempty_preexisting_inclusions")
        raw_inclusions = raw_bank.get("expected_inclusions")
        if not isinstance(raw_inclusions, list):
            raise OperationContractError("INVALID_PREVIEW", "A Definition target lacks inclusion declarations.")
        for exclusion_index, exclusion in enumerate(raw_bank.get("exclusions", [])):
            role = f"definition.bank[{bank_index}].exclusion[{exclusion_index}]"
            kind = exclusion["object_type"]
            if kind == "Trigger":
                identity = {"kind": "exact-type-name", "type": kind, "name": exclusion["name"]}
            else:
                group = _resolve_identity({"kind": "exact-type-name", "type": kind + "Group",
                    "name": exclusion["group_name"]}, role=role + ".group", read=read)
                roles[role + ".group"] = group
                identity = {"kind": "scoped-name", "type": kind, "name": exclusion["name"],
                    "parent": {"kind": "id", "value": group.object}}
            roles[role] = _resolve_identity(identity, role=role, read=read)
        for inclusion_index, raw_inclusion in enumerate(raw_inclusions):
            if not isinstance(raw_inclusion, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "A Definition inclusion is malformed.")
            expected_type = _non_empty_string(
                raw_inclusion.get("object_type"),
                field=f"definition.soundbanks[{bank_index}].inclusions[{inclusion_index}].object_type",
            )
            identity = raw_inclusion.get("identity")
            resolved = _resolve_definition_identity(
                identity,
                expected_type=expected_type,
                version=version,
                role=f"definition.bank[{bank_index}].inclusion[{inclusion_index}]",
                read=read,
            )
            roles[f"definition.bank[{bank_index}].inclusion[{inclusion_index}]"] = resolved
            key = _identity_key(resolved.object)
            if key in expected_map:
                boundary_reasons.append("repeated_resolved_object")
            filters = raw_inclusion.get("filters")
            normalized_filters = _closed_inclusion_filters(filters, field="definition.filters")
            declared_inclusions.append({"object": resolved.object, "filters": list(normalized_filters)})
            expected_map[key] = {"object": resolved.object, "filters": set(normalized_filters)}
        definition_inclusions = _inclusion_rows(expected_map)
        # getInclusions exposes no exclusions, and the available sources do not
        # establish cross-file merge, filter precedence or old-row preservation.
        expected_after = None if boundary_reasons else definition_inclusions
        banks.append(
            {
                "name": name,
                "query": query,
                "pre_state_rows": rows,
                "preexisting_id": preexisting_id,
                "before_inclusions": before_inclusions,
                "definition_inclusions": declared_inclusions if boundary_reasons else definition_inclusions,
                "expected_inclusions": expected_after,
                "verification_boundary_reasons": sorted(set(boundary_reasons)),
            }
        )

    all_query = "from type SoundBank take 257"
    all_result = read(OBJECT_GET_URI, {"waql": all_query}, {"return": list(IDENTITY_RETURN_FIELDS)})
    all_rows = _rows(all_result)
    if len(all_rows) >= 257:
        raise OperationContractError(
            "RESULT_LIMIT_EXCEEDED",
            "The closed Definition route cannot select a bounded unrelated control SoundBank.",
            details={"limit": 256, "returned": len(all_rows)},
        )
    controls = sorted(
        (row for row in all_rows if str(row.get("name", "")).casefold() not in target_names),
        key=lambda row: (str(row.get("path", "")), str(row.get("id", ""))),
    )
    control: dict[str, Any] | None = None
    if controls:
        row = controls[0]
        control_id = row.get("id")
        if not _valid_object_id(control_id):
            raise OperationContractError("INVALID_READBACK", "Control SoundBank lacks a canonical GUID.")
        roles["definition.control_bank"] = _resolved_waql_row(all_query, row)
        before_result = read(SOUNDBANK_GET_INCLUSIONS_URI, {"soundbank": control_id}, {})
        control = {
            "id": control_id,
            "name": row.get("name"),
            "row": row,
            "inclusions": _inclusion_rows(_inclusion_map(before_result)),
        }
    return {"banks": banks, "control": control, "all_soundbanks_query": all_query}


def _resolve_definition_identity(
    identity: Any,
    *,
    expected_type: str,
    version: str,
    role: str,
    read: ReadCall,
) -> ResolvedObject:
    if not isinstance(identity, Mapping):
        raise OperationContractError("INVALID_PREVIEW", f"{role} identity is malformed.")
    kind = identity.get("kind")
    if kind == "guid":
        resolved = _resolve_identity({"kind": "id", "value": identity.get("value")}, role=role, read=read)
    elif kind == "short_id":
        value = identity.get("value")
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"{role} short ID is not a uint32.",
            )
        from wwise_waapi.short_id_query_sources import short_id_query
        definition_kinds = {"Event": "event", "DialogueEvent": "dialogue-event", "AuxBus": "aux-bus", "Effect": "effect"}
        if expected_type not in definition_kinds:
            raise OperationContractError("INVALID_PREVIEW", "Definition Short ID type is not a closed directive type.")
        args, options = short_id_query(version, number=value, kind=definition_kinds[expected_type], unique=True)
        result = read(OBJECT_GET_URI, args, options)
        rows = _rows(result)
        if len(rows) != 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "Every Definition Short ID must resolve live to exactly one object before dispatch.",
                details={
                    "role": role,
                    "expected_type": expected_type,
                    "short_id": value,
                    "rows": rows,
                },
            )
        row = rows[0]
        live_short_id = row.get("shortId")
        object_id = row.get("id")
        from wwise_waapi.builders.query import STRUCTURED_GUID_PATTERN
        canonical_guid = isinstance(object_id, str) and re.fullmatch(STRUCTURED_GUID_PATTERN, object_id) is not None
        if type(live_short_id) is not int or live_short_id != value or not canonical_guid:
            raise OperationContractError(
                "IDENTITY_MISMATCH",
                "A Definition Short ID readback did not preserve the requested numeric identity.",
                details={"short_id": value, "row": row},
            )
        resolved = ResolvedObject(
            identity=ObjectIdentity(id=object_id),
            object=object_id,
            resolution="live-short-id",
            row=dict(row),
        )
    elif kind == "name":
        name = _non_empty_string(identity.get("value"), field=f"{role}.name")
        query, rows = _read_named_type_rows(expected_type, name, read=read, take=2)
        if len(rows) != 1:
            raise OperationContractError(
                "AMBIGUOUS_IDENTITY",
                "Every Definition name must resolve live to exactly one typed object before dispatch.",
                details={"role": role, "expected_type": expected_type, "name": name, "rows": rows},
            )
        resolved = _resolved_waql_row(query, rows[0])
    else:
        raise OperationContractError("INVALID_PREVIEW", f"{role} uses an unsupported derived identity kind.")
    allowed_types = {
        "Event": {"Event"},
        "DialogueEvent": {"DialogueEvent"},
        "AuxBus": {"AuxBus"},
        "Effect": {"Effect", "EffectShareSet"},
    }.get(expected_type, {expected_type})
    if resolved.row.get("type") not in allowed_types:
        raise OperationContractError(
            "INVALID_TARGET_TYPE",
            f"{role} does not match the Definition directive object type.",
            details={"expected": sorted(allowed_types), "actual": resolved.row.get("type"), "row": dict(resolved.row)},
        )
    return resolved


def _read_named_type_rows(
    object_type: str,
    name: str,
    *,
    read: ReadCall,
    take: int,
) -> tuple[str, list[dict[str, Any]]]:
    allowed_types = {"Project", "SoundBank", "Conversion", "Event", "DialogueEvent", "AuxBus", "Effect"}
    if object_type not in allowed_types or not isinstance(take, int) or take < 1 or take > 257:
        raise OperationContractError("INVALID_PREVIEW", "Closed typed-name query parameters are invalid.")
    encoded_name = json.dumps(name, ensure_ascii=False)
    query = f"from type {object_type} where name = {encoded_name} take {take}"
    result = read(OBJECT_GET_URI, {"waql": query}, {"return": list(IDENTITY_RETURN_FIELDS)})
    return query, _rows(result)


def _resolved_waql_row(query: str, row: Mapping[str, Any]) -> ResolvedObject:
    object_id = row.get("id")
    if not _valid_object_id(object_id):
        raise OperationContractError("INVALID_READBACK", "A typed-name readback row lacks a canonical GUID.")
    return ResolvedObject(
        identity=ObjectIdentity(waql=query),
        object=object_id,
        resolution="live-waql",
        row=dict(row),
    )


def _prepare_soundbank_inclusions(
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


def validate_prepared_roles(prepared: Mapping[str, Any], *, read_call: ReadCall, history_resolver=None, copy_proof_context=None) -> Mapping[str, Any]:
    """Re-read every canonical role and prove it still matches the preview snapshot."""

    if prepared.get("contract") != PREPARED_OPERATION_CONTRACT:
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation contract is missing or unsupported.")
    from .source_copy_proof import ORIGIN, revalidate_origin
    save_origin = prepared.get('pre_state', {}).get(ORIGIN)
    if save_origin is not None:
        revalidate_origin(save_origin, copy_proof_context, read=read_call, verify_copy=verify_prepared_operation)
    operation = prepared.get("operation")
    roles = prepared.get("resolved_roles")
    if not isinstance(operation, str) or not isinstance(roles, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation lacks operation or resolved_roles.")
    try:
        clear_field = _require_stored_reference_clear_observation(prepared)
    except OperationContractError as exc:
        return {"contract": ROLE_VALIDATION_CONTRACT, "operation": operation,
            "ok": False, "status": "repreview_required",
            "assertions": [{"name": "stored reference clear requires a fresh Preview",
            "passed": False, "evidence": exc.as_dict()}], "readbacks": []}
    assertions: list[Mapping[str, Any]] = []
    readbacks: list[Mapping[str, Any]] = []
    if operation == "waapi.undoGroup":
        request_payload = prepared.get("request")
        dispatch_payload = prepared.get("dispatch")
        pre_state = prepared.get("pre_state")
        if (
            not isinstance(request_payload, Mapping)
            or not isinstance(dispatch_payload, Mapping)
            or not isinstance(pre_state, Mapping)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "waapi.undoGroup preview lacks request, dispatch, or execution plan data.",
            )
        version = request_payload.get("version")
        arguments = request_payload.get("arguments")
        if not isinstance(version, str) or not isinstance(arguments, Mapping):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "waapi.undoGroup preview lacks versioned arguments.",
            )
        actual_plan = pre_state.get("execution_plan")
        base_plan = build_undo_group_execution_plan(version, arguments)
        expected_dispatch = {
            key: base_plan["begin"][key] for key in ("uri", "args", "options")
        }
        passed = isinstance(actual_plan, Mapping)
        child_assertions: list[Mapping[str, Any]] = []
        child_readbacks: list[Mapping[str, Any]] = []
        if passed:
            actual_calls = actual_plan.get("calls")
            base_calls = base_plan.get("calls")
            passed = (
                isinstance(actual_calls, list)
                and isinstance(base_calls, list)
                and len(actual_calls) == len(base_calls)
                and actual_plan.get("begin") == base_plan.get("begin")
                and actual_plan.get("end") == base_plan.get("end")
                and actual_plan.get("cancel") == base_plan.get("cancel")
                and dict(dispatch_payload) == expected_dispatch
            )
            if passed:
                for index, (actual_child, base_child) in enumerate(
                    zip(actual_calls, base_calls, strict=True)
                ):
                    if not isinstance(actual_child, Mapping):
                        passed = False
                        break
                    binding_keys = (
                        "child_operation",
                        "child_request",
                        "child_schema_digest",
                        "api",
                        "timeout_seconds",
                        "result_limit_bytes",
                    )
                    binding_ok = all(
                        actual_child.get(key) == base_child.get(key)
                        for key in binding_keys
                    )
                    prepared_child = actual_child.get("prepared_operation")
                    if isinstance(prepared_child, Mapping):
                        child_validation = validate_prepared_roles(
                            prepared_child, read_call=read_call
                        )
                        binding_ok = binding_ok and child_validation.get("ok") is True
                        child_assertions.extend(
                            {
                                **dict(item),
                                "name": f"child[{index}] {item.get('name', 'role validation')}",
                            }
                            for item in child_validation.get("assertions", [])
                            if isinstance(item, Mapping)
                        )
                        child_readbacks.extend(
                            item
                            for item in child_validation.get("readbacks", [])
                            if isinstance(item, Mapping)
                        )
                    else:
                        binding_ok = binding_ok and all(
                            actual_child.get(key) == base_child.get(key)
                            for key in ("args", "options", "request_validation")
                        )
                    passed = passed and binding_ok
        if passed and isinstance(actual_plan, Mapping):
            from .object_graph_paths import prepare_compound_path_context
            def path_guard_read(uri, args, options):
                result = read_call(uri, args, options)
                child_readbacks.append({'role': 'compound-path-context-before', 'uri': uri,
                    'args': args, 'options': options, 'result': result})
                return result
            try:
                rebuilt_context = prepare_compound_path_context(actual_plan['calls'], read=path_guard_read)
                context_unchanged = lifecycle_snapshot_equal(rebuilt_context, actual_plan.get('path_context'))
                from .object_graph_paths import compound_phase_arguments
                context_unchanged = context_unchanged and all(lifecycle_snapshot_equal(
                    child.get('args'), compound_phase_arguments(actual_plan['calls'], index, rebuilt_context))
                    for index, child in enumerate(actual_plan['calls']) if 'prepared_operation' in child)
            except ValueError:
                context_unchanged = False
            passed = passed and context_unchanged
            child_assertions.append({'name': 'compound original GUID ancestry is unchanged', 'passed': context_unchanged})
        current_platform_children = [
            child for child in actual_plan.get("calls", [])
            if isinstance(child, Mapping)
            and isinstance(child.get("prepared_operation"), Mapping)
            and child["prepared_operation"].get("verification_plan", {}).get("kind") == "same-guid-property"
            and child["prepared_operation"]["verification_plan"].get("platform") is None
        ] if isinstance(actual_plan, Mapping) else []
        if current_platform_children or "compound_current_platform" in pre_state:
            expected_platform = pre_state.get("compound_current_platform")
            actual_platform = None
            context = None
            if version != "2021.1" and _compound_platform_guid(expected_platform):
                context = read_call(GET_PROJECT_INFO_URI, {}, {})
                actual_platform = context.get("currentPlatformId") if isinstance(context, Mapping) else None
                child_readbacks.append({"role": "compound-current-platform", "uri": GET_PROJECT_INFO_URI,
                    "args": {}, "options": {}, "result": dict(context) if isinstance(context, Mapping) else context})
            platform_unchanged = (_compound_project_platform(context, actual_platform)
                                  and _same_identity(actual_platform, expected_platform))
            passed = passed and platform_unchanged
            child_assertions.append({"name": "compound omitted property platform unchanged", "passed": platform_unchanged,
                                     "evidence": {"expected": expected_platform, "actual": actual_platform}})
        platform_field_children = [child for child in actual_plan.get("calls", [])
            if isinstance(child, Mapping) and isinstance(child.get("prepared_operation"), Mapping)
            and child["prepared_operation"].get("verification_plan", {}).get("kind") in
                {"same-guid-property", "same-guid-reference", "object-linked-state"}
        ] if isinstance(actual_plan, Mapping) else []
        if platform_field_children:
            scope_bound = pre_state.get("compound_platform_scope_version") == 1
            passed = passed and scope_bound
            child_assertions.append({"name": "compound effective platform scopes were prepared", "passed": scope_bound})
        aliases = pre_state.get("compound_platform_aliases", {})
        if aliases:
            context = read_call(GET_PROJECT_INFO_URI, {}, {})
            rows = context.get("platforms") if isinstance(context, Mapping) else None
            child_readbacks.append({"role": "compound-platform-aliases", "uri": GET_PROJECT_INFO_URI,
                "args": {}, "options": {}, "result": dict(context) if isinstance(context, Mapping) else context})
            for name, expected_id in aliases.items():
                matches = [row for row in rows if isinstance(row, Mapping) and row.get("name") == name] if isinstance(rows, list) else []
                unchanged = (len(matches) == 1 and _compound_project_platform(context, matches[0].get("id"))
                             and _same_identity(matches[0].get("id"), expected_id))
                passed = passed and unchanged
                child_assertions.append({"name": "compound platform name still resolves to its sealed GUID", "passed": unchanged,
                    "evidence": {"name": name, "expected": expected_id, "actual": matches}})
        for guard in pre_state.get("compound_linkage_guards", []):
            args = guard["args"]
            result = read_call(OBJECT_IS_LINKED_URI, args, {})
            actual_linked = result.get("linked") if isinstance(result, Mapping) else None
            unchanged = type(actual_linked) is bool and actual_linked is guard["linked"]
            passed = passed and unchanged
            child_readbacks.append({"role": "compound-linkage", "uri": OBJECT_IS_LINKED_URI,
                "args": dict(args), "options": {}, "result": dict(result) if isinstance(result, Mapping) else result})
            child_assertions.append({"name": "compound field linkage unchanged", "passed": unchanged,
                "evidence": {"args": dict(args), "expected": guard["linked"], "actual": actual_linked}})
        assertions.append(
            {
                "name": "waapi.undoGroup execution plan still matches the immutable reviewed composite",
                "passed": passed,
                "evidence": {
                    "expected_plan": base_plan,
                    "actual_plan": actual_plan,
                    "expected_dispatch": expected_dispatch,
                    "actual_dispatch": dict(dispatch_payload),
                },
            }
        )
        return {
            "contract": ROLE_VALIDATION_CONTRACT,
            "operation": operation,
            "ok": passed,
            "status": "valid" if passed else "repreview_required",
            "assertions": [
                _json_mapping(item) for item in (*assertions, *child_assertions)
            ],
            "readbacks": [_json_mapping(item) for item in child_readbacks],
        }
    if operation == "waapi.call":
        request_payload = prepared.get("request")
        dispatch_payload = prepared.get("dispatch")
        if not isinstance(request_payload, Mapping) or not isinstance(dispatch_payload, Mapping):
            raise OperationContractError("INVALID_PREVIEW", "waapi.call preview lacks request or dispatch data.")
        version = request_payload.get("version")
        arguments = request_payload.get("arguments")
        if not isinstance(version, str) or not isinstance(arguments, Mapping):
            raise OperationContractError("INVALID_PREVIEW", "waapi.call preview lacks versioned arguments.")
        api, call_args, call_options, execution_contract = _public_call_arguments(version, arguments)
        if api == TRANSPORT_EXECUTE_ACTION_URI:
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
        if api == SAVE_CAPTURE_URI:
            try:
                validate_capture_artifact(prepared.get("verification_plan", {}), call_args,
                    arguments["io_root"], execution_contract["io_audit"], version)
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if api == "ak.wwise.core.blendContainer.addAssignment" and "blend_assignment" in prepared.get("pre_state", {}):
            from .blend_assignment import observe as observe_blend, materialize_index, BlendAssignmentError
            plan = prepared.get("pre_state", {}).get("blend_assignment")
            if not isinstance(plan, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Blend assignment lacks its immutable observation")
            try:
                current = observe_blend(call_args["object"], call_args["child"], read=read_call, version=version)
            except BlendAssignmentError as exc:
                raise OperationContractError("STALE_BLEND_ASSIGNMENT", str(exc)) from exc
            if any(current[key] != value for key, value in plan["before"].items() if key != "native_assignments"):
                raise OperationContractError("STALE_BLEND_ASSIGNMENT", "Blend identities, owner membership or assignments changed after Preview")
            call_args = materialize_index(call_args, len(current["assignments"]))
        if api == "ak.wwise.core.audio.setConversionPlugin":
            from .conversion_plugin import PLAN_CONTRACT, observe as observe_conversion, ConversionPluginError
            plan = prepared.get("pre_state", {}).get("conversion_plugin")
            if not isinstance(plan, Mapping) or plan.get("contract") != PLAN_CONTRACT:
                raise OperationContractError("INVALID_PREVIEW", "Conversion setter requires a new result-only Preview; historical placement previews cannot execute")
            try:
                current = observe_conversion(call_args, read=read_call, version=version)
            except ConversionPluginError as exc:
                raise OperationContractError("STALE_CONVERSION_PLUGIN", str(exc)) from exc
            if current != plan["before"]:
                raise OperationContractError("STALE_CONVERSION_PLUGIN", "Conversion, platform catalog or installed class changed after Preview")
        if api in {LOG_ADD_ITEM_URI, LOG_CLEAR_URI}:
            from .runtime_log_effects import channel_snapshot, same_channel_contents
            before = prepared.get("pre_state", {}).get("log_channel_before")
            plan = prepared.get("verification_plan", {})
            try:
                current = channel_snapshot(read_call(LOG_GET_URI, {"channel": call_args.get("channel", "general")}, {}), version=version)
            except OperationContractError:
                raise
            except (ValueError, SemanticValidationError) as exc:
                raise OperationContractError("INVALID_LOG_OBSERVATION", "Current log channel did not match its pinned native schema.") from exc
            if current["outcome"] != "complete":
                raise OperationContractError("LOG_OBSERVATION_TOO_LARGE", "Current log channel exceeds the complete observation policy.", details=current)
            if not isinstance(before, Mapping) or not same_channel_contents(before, current) or plan.get("kind") != "log-channel-effect":
                raise OperationContractError("STALE_LOG_CHANNEL", "Log channel changed after Preview; inspect and preview again before changing it.")
        if api in {REMOTE_CONNECT_URI, REMOTE_DISCONNECT_URI}:
            from .remote_transition import remote_connection_snapshot
            before = prepared.get("pre_state", {}).get("remote_connection_before")
            try:
                current = remote_connection_snapshot(version, read_call)
            except (ValueError, SemanticValidationError) as exc:
                raise OperationContractError("INVALID_REMOTE_CONNECTION_OBSERVATION", str(exc)) from exc
            readbacks.append({"uri": REMOTE_GET_CONNECTION_STATUS_URI, "args": {}, "options": {}, "result": current})
            if not isinstance(before, Mapping) or dict(before) != current:
                raise OperationContractError("STALE_REMOTE_CONNECTION", "Remote connection changed after Preview; inspect and preview again.",
                    details={"expected": before, "actual": current, "remote_mutation_dispatched": False})
        if arguments.get("provider_profile_binding") is not None:
            from .source_control_profiles import check_profile
            try:
                check_profile(arguments["provider_profile_binding"])
            except ValueError as exc:
                raise OperationContractError("SOURCE_CONTROL_PROFILE_PROOF_REQUIRED", str(exc)) from exc
            if arguments["provider_profile_binding"] != prepared.get("pre_state", {}).get("provider_profile_binding"):
                raise OperationContractError("SOURCE_CONTROL_PROFILE_PROOF_REQUIRED", "Provider profile recipe changed after Preview")
        if api in CLI_PROJECT_FILE_URIS:
            try:
                validate_cli_project_effect(prepared.get('pre_state', {}).get('cli_project_effect'),
                    api, call_args, execution_contract['io_audit'], version)
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if api in PROJECT_CREATE_URIS:
            try:
                validate_console_project_creation(prepared.get('verification_plan', {}), call_args, execution_contract['io_audit'], version, uri=api)
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if api == 'ak.wwise.console.project.open':
            try:
                validate_console_project_open(prepared.get('verification_plan', {}), call_args, execution_contract['io_audit'], version)
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if api == TONE_URI:
            plan = prepared.get('verification_plan', {})
            try:
                validate_tone_binding(plan, call_args, execution_contract['io_audit'], version)
            except SoundBankContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if api in LAYOUT_MUTATION_URIS:
            def layout_guard_read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
                result = read_call(uri, args, options)
                readbacks.append({'uri': uri, 'args': dict(args), 'options': dict(options), 'result': dict(result)})
                return result
            try:
                validate_layout = layout_live_binding_validator(read=layout_guard_read)
                validate_layout(arguments['layout_binding'])
                current = layout_guard_read('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
                validate_layout_read_result('current', current)
                pre_state = prepared.get('pre_state')
                if not isinstance(pre_state, Mapping) or current != pre_state.get('layout_original_current'):
                    raise ValueError('Current layout changed since preview; inspect and preview again')
                if api == LAYOUT_RESET_URI:
                    catalog = reset_selection_observation(arguments['layout_binding'],
                        read=layout_guard_read, validate=validate_layout)
                    if catalog != pre_state.get('layout_reset_catalog'):
                        raise ValueError('Live layout catalog changed after reset Preview')
                elif api == LAYOUT_SET_URI:
                    absence = require_layout_absence(call_args['name'], read=read_call)
                    readbacks.append(absence)
                    if blueprint_view_catalog(arguments['layout_binding'], read=layout_guard_read) != pre_state.get('layout_blueprint_view_catalog'):
                        raise ValueError('Nested blueprint live view catalog changed after preview')
                elif api == LAYOUT_REMOVE_URI:
                    require_temporary_layout(call_args['name'], read=layout_guard_read)
                elif api == LAYOUT_GET_OR_CREATE_URI:
                    if current.get('name') != arguments['layout_binding']['layout_name']:
                        raise ValueError('The layout for view creation is no longer current')
                    if view_creation_observation(arguments['layout_binding'], read=layout_guard_read) != pre_state.get('layout_view_prestate'):
                        raise ValueError('View catalog or instances changed after preview; inspect and preview again')
                elif api == LAYOUT_SPLITTER_URI:
                    if current.get('name') != arguments['layout_binding']['layout_name']:
                        raise ValueError('The layout for splitter movement is no longer current')
                    if splitter_state_observation(arguments['layout_binding'], read=layout_guard_read) != pre_state.get('layout_splitter_prestate'):
                        raise ValueError('Splitter identity, axis or rectangle changed after preview')
                elif api in {LAYOUT_CLOSE_URI, LAYOUT_UNDOCK_URI, LAYOUT_DOCK_URI}:
                    if current.get('name') != arguments['layout_binding']['layout_name']:
                        raise ValueError('The layout for the view mutation is no longer current')
                    validate_layout_view_binding(arguments['layout_binding'], read=layout_guard_read)
                    if api == LAYOUT_DOCK_URI and dock_state_observation(arguments['layout_binding'], read=layout_guard_read) != pre_state.get('layout_dock_prestate'):
                        raise ValueError('Dock target, view or rectangles changed after preview')
            except ValueError as exc:
                raise OperationContractError('STALE_LAYOUT_IDENTITY', str(exc)) from exc
        if api == 'ak.wwise.ui.model.setState':
            query = state_query_from_assignments(call_args)
            observed = canonical_state_result(read_call(MODEL_READ_URI, query, {}), query)
            if canonical_sha256(observed) != canonical_sha256(prepared.get('pre_state', {}).get('model_state_before')):
                raise OperationContractError('STALE_MODEL_STATE', 'Widget state changed after Preview; inspect and preview again')
        expected = {"uri": api, "args": dict(call_args), "options": dict(call_options)}
        actual = {
            "uri": dispatch_payload.get("uri"),
            "args": dispatch_payload.get("args"),
            "options": dispatch_payload.get("options"),
        }
        passed = actual == expected
        assertions.append(
            {
                "name": "waapi.call dispatch still matches the reviewed versioned contract",
                "passed": passed,
                "evidence": {
                    "expected": expected,
                    "actual": actual,
                    "route": execution_contract["route"],
                },
            }
        )
        if arguments.get("history_binding") is not None:
            from .edit_history_business import observe_history_state, resolved_prepared_history
            try:
                history_binding = resolved_prepared_history(prepared, history_resolver)
                history_observation = (observe_history_state(history_binding, after_action=False, read=read_call)
                    if history_binding["source_receipt"] is not None else {"matches": True, "readbacks": [], "effect_expectation": "none"})
            except ValueError as exc:
                history_observation = {"matches": False, "error": str(exc), "readbacks": getattr(exc, "readbacks", [])}
            unchanged = history_observation["matches"]
            passed = passed and unchanged
            readbacks.extend(history_observation["readbacks"])
            assertions.append({"name": "owned history expectation scoped prestate unchanged", "passed": unchanged,
                "evidence": history_observation})
        if arguments.get("source_control_binding") is not None:
            from .source_control_object_files import observe_object_file_binding
            def object_file_read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
                result = read_call(uri, args, options)
                readbacks.append({"role": "source-control-object-files", "uri": uri,
                                  "args": dict(args), "options": dict(options), "result": dict(result)})
                return result
            try:
                observed = observe_object_file_binding(api, arguments["source_control_binding"], read=object_file_read)
            except ValueError as exc:
                observed = {"error": str(exc)}
            from .source_control_object_files import observe_bound_file_state
            try:
                file_state = observe_bound_file_state(api, arguments["source_control_binding"])
            except ValueError as exc:
                file_state = {"error": str(exc)}
            binding_unchanged = (observed == prepared.get("pre_state", {}).get("source_control_binding") == arguments["source_control_binding"]
                                 and file_state == prepared.get("pre_state", {}).get("source_control_file_state"))
            passed = passed and binding_unchanged
            assertions.append({"name": "source-control object identities and exact file accessors unchanged",
                "passed": binding_unchanged, "evidence": {"expected": arguments["source_control_binding"], "actual": observed,
                    "expected_file_state": prepared.get("pre_state", {}).get("source_control_file_state"), "actual_file_state": file_state}})
        role_snapshots: list[tuple[str, Any, Mapping[str, Any]]] = []
        for role, snapshot_value in roles.items():
            if not isinstance(snapshot_value, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    f"Resolved role {role!r} is malformed.",
                )
            object_id = snapshot_value.get("object")
            expected_row = snapshot_value.get("row")
            if object_id is None or not isinstance(expected_row, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    f"Resolved role {role!r} lacks object/row evidence.",
                )
            _identity_key(object_id)
            role_snapshots.append((str(role), object_id, expected_row))
        if role_snapshots:
            role_batch = _bounded_multi_identity_read(
                [object_id for _, object_id, _ in role_snapshots],
                fields=(*IDENTITY_RETURN_FIELDS, "classId", "parent") if prepared.get("pre_state", {}).get("active_source_plugin_binding") is not None else IDENTITY_RETURN_FIELDS,
                read=read_call,
                context="Prepared waapi.call business role validation",
            )
            readbacks.append(
                {
                    "role": "resolved-roles",
                    "roles": [role for role, _, _ in role_snapshots],
                    "uri": OBJECT_GET_URI,
                    "args": role_batch["args"],
                    "options": role_batch["options"],
                    "result": role_batch["result"],
                }
            )
            passed = passed and role_batch["exact"]
            assertions.append(
                {
                    "name": "waapi.call resolved role GUID batch is exact",
                    "passed": role_batch["exact"],
                    "evidence": {
                        "requested_unique_ids": role_batch["args"]["from"]["id"],
                        "missing_ids": role_batch["missing_ids"],
                        "duplicate_ids": role_batch["duplicate_ids"],
                        "extra_rows": role_batch["extra_rows"],
                        "malformed_rows": role_batch["malformed_rows"],
                    },
                }
            )
            for role, object_id, expected_row in role_snapshots:
                rows = role_batch["rows_by_key"].get(_identity_key(object_id), [])
                role_passed = len(rows) == 1
                if role_passed:
                    actual = rows[0]
                    role_passed = all(
                        (
                            _same_identity(actual.get(field_name), expected_row.get(field_name))
                            if field_name == "id"
                            else actual.get(field_name) == expected_row.get(field_name)
                        )
                        for field_name in ("id", "name", "type", "path")
                        if field_name in expected_row
                    )
                passed = passed and role_passed
                assertions.append(
                    {
                        "name": f"waapi.call {role} identity is unchanged",
                        "passed": role_passed,
                        "evidence": {
                            "expected": dict(expected_row),
                            "actual": rows,
                        },
                    }
                )
        source_guard = prepared.get("pre_state", {}).get("active_source_plugin_binding")
        if source_guard is not None:
            current, failure = None, None
            def source_binding_read(uri, args, options):
                result = read_call(uri, args, options)
                readbacks.append({"role": "source-plugin-binding", "uri": uri,
                    "args": dict(args), "options": dict(options), "result": result})
                return result
            if role_batch["exact"]:
                try:
                    current, _ = _observe_active_source_plugin_binding(call_args["sound"], call_args["source"],
                        read=source_binding_read, rows=role_batch["result"]["return"])
                except OperationContractError as exc:
                    failure = exc.as_dict()
            unchanged = current == source_guard
            passed = passed and unchanged
            assertions.append({"name": "Source plugin class and direct parent binding are unchanged", "passed": unchanged,
                "evidence": {"expected": source_guard, "actual": current, "failure": failure}})
        return {
            "contract": ROLE_VALIDATION_CONTRACT,
            "operation": operation,
            "ok": passed,
            "status": "valid" if passed else "repreview_required",
            "assertions": [_json_mapping(item) for item in assertions],
            "readbacks": [_json_mapping(item) for item in readbacks] if api in LAYOUT_MUTATION_URIS or arguments.get("source_control_binding") is not None or arguments.get("history_binding") is not None or source_guard is not None else [],
        }
    if operation in UI_COMMAND_OPERATIONS:
        request_payload = prepared.get("request")
        dispatch_payload = prepared.get("dispatch")
        pre_state = prepared.get("pre_state")
        if (
            not isinstance(request_payload, Mapping)
            or not isinstance(dispatch_payload, Mapping)
            or not isinstance(pre_state, Mapping)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"{operation} preview lacks request, dispatch, or UI-command plan evidence.",
            )
        stored_plan = pre_state.get("ui_command_plan")
        if not isinstance(stored_plan, Mapping):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"{operation} preview lacks its sealed UI-command plan.",
            )
        replay_request = parse_operation_request(request_payload)
        host_platform: str | None = None
        if operation == "ui.commands.register" or (
            operation == "ui.commands.unregister"
            and "commands" in replay_request.arguments
        ):
            host_result = read_call(GET_INFO_URI, {}, {})
            if not isinstance(host_result, Mapping):
                raise OperationContractError(
                    "INVALID_READBACK",
                    "ui.commands.register getInfo execution guard must return an object.",
                )
            host_platform = _ui_command_host_platform(host_result)
            readbacks.append(
                {
                    "role": "authoring-host",
                    "uri": GET_INFO_URI,
                    "args": {},
                    "options": {},
                    "result": dict(host_result),
                }
            )
        replayed_plan = _build_ui_command_operation_plan(
            replay_request,
            arguments=replay_request.arguments,
            host_platform=host_platform,
        )
        stored_valid = validate_ui_command_plan(stored_plan)
        expected_dispatch = {
            "uri": replayed_plan["dispatch"]["uri"],
            "args": dict(replayed_plan["dispatch"]["arguments"]),
            "options": dict(replayed_plan["dispatch"]["options"]),
        }
        assertions.extend(
            [
                {
                    "name": f"{operation} plan still matches the immutable closed request",
                    "passed": replayed_plan == stored_valid,
                    "evidence": {
                        "expected_plan_sha256": replayed_plan["plan_sha256"],
                        "actual_plan_sha256": stored_valid["plan_sha256"],
                    },
                },
                {
                    "name": f"{operation} dispatch still matches its sealed UI-command plan",
                    "passed": dict(dispatch_payload) == expected_dispatch,
                    "evidence": {
                        "expected": expected_dispatch,
                        "actual": dict(dispatch_payload),
                    },
                },
            ]
        )
        inventory = read_call(UI_COMMAND_GET_COMMANDS_URI, {}, {})
        if not isinstance(inventory, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                "ui.commands.getCommands execution guard must return an object.",
            )
        readbacks.append(
            {
                "role": "ui-command-inventory",
                "uri": UI_COMMAND_GET_COMMANDS_URI,
                "args": {},
                "options": {},
                "result": dict(inventory),
            }
        )
        try:
            runtime_evidence = validate_ui_command_runtime_preconditions(
                stored_valid,
                inventory,
            )
        except UiCommandContractError as exc:
            assertions.append(
                {
                    "name": f"{operation} live inventory and file proofs still satisfy the sealed preconditions",
                    "passed": False,
                    "evidence": exc.as_dict(),
                }
            )
        else:
            assertions.append(
                {
                    "name": f"{operation} live inventory and file proofs still satisfy the sealed preconditions",
                    "passed": True,
                    "evidence": runtime_evidence,
                }
            )
        ok = bool(assertions) and all(
            item.get("passed") is True for item in assertions
        )
        return {
            "contract": ROLE_VALIDATION_CONTRACT,
            "operation": operation,
            "ok": ok,
            "status": "valid" if ok else "repreview_required",
            "assertions": [_json_mapping(item) for item in assertions],
            "readbacks": [_json_mapping(item) for item in readbacks],
        }
    if operation in REPLAY_GUARD_OPERATIONS:
        request_payload = prepared.get("request")
        dispatch_payload = prepared.get("dispatch")
        pre_state = prepared.get("pre_state")
        if (
            not isinstance(request_payload, Mapping)
            or not isinstance(dispatch_payload, Mapping)
            or not isinstance(pre_state, Mapping)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"{operation} preview lacks request, dispatch, or pre-state evidence.",
            )
        replay_request = parse_operation_request(request_payload)

        def reject_read(
            uri: str,
            args: Mapping[str, Any],
            options: Mapping[str, Any],
        ) -> Mapping[str, Any]:
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"{operation} unexpectedly requested a live read during immutable replay.",
                details={"uri": uri, "args": dict(args), "options": dict(options)},
            )

        replayed = prepare_operation(replay_request, read_call=reject_read).as_dict()
        expected_dispatch = replayed.get("dispatch")
        expected_pre_state = replayed.get("pre_state")
        dispatch_matches = (
            isinstance(expected_dispatch, Mapping)
            and dict(dispatch_payload) == dict(expected_dispatch)
        )
        pre_state_matches = (
            isinstance(expected_pre_state, Mapping)
            and dict(pre_state) == dict(expected_pre_state)
        )
        assertions.extend(
            [
                {
                    "name": f"{operation} dispatch still matches the immutable closed request",
                    "passed": dispatch_matches,
                    "evidence": {
                        "expected_uri": (
                            expected_dispatch.get("uri")
                            if isinstance(expected_dispatch, Mapping)
                            else None
                        ),
                        "actual_uri": dispatch_payload.get("uri"),
                        "expected_sha256": (
                            hashlib.sha256(canonical_json_bytes(expected_dispatch)).hexdigest()
                            if isinstance(expected_dispatch, Mapping)
                            else None
                        ),
                        "actual_sha256": hashlib.sha256(
                            canonical_json_bytes(dispatch_payload)
                        ).hexdigest(),
                    },
                },
                {
                    "name": f"{operation} sealed source/mode/host-control evidence is unchanged",
                    "passed": pre_state_matches,
                    "evidence": {
                        "expected_sha256": (
                            hashlib.sha256(canonical_json_bytes(expected_pre_state)).hexdigest()
                            if isinstance(expected_pre_state, Mapping)
                            else None
                        ),
                        "actual_sha256": hashlib.sha256(
                            canonical_json_bytes(pre_state)
                        ).hexdigest(),
                    },
                },
            ]
        )
    pre_state = prepared.get("pre_state")
    role_snapshots: list[tuple[str, Any, Mapping[str, Any]]] = []
    for role, snapshot_value in roles.items():
        if not isinstance(snapshot_value, Mapping):
            raise OperationContractError("INVALID_PREVIEW", f"Resolved role {role!r} is malformed.")
        object_id = snapshot_value.get("object")
        expected_row = snapshot_value.get("row")
        if object_id is None or not isinstance(expected_row, Mapping):
            raise OperationContractError("INVALID_PREVIEW", f"Resolved role {role!r} lacks object/row evidence.")
        _identity_key(object_id)
        role_snapshots.append((str(role), object_id, expected_row))

    role_batch: dict[str, Any] | None = None
    short_id_roles = {str(role) for role, snapshot in roles.items() if snapshot.get("resolution") == "live-short-id"}
    if role_snapshots:
        role_fields = list(IDENTITY_RETURN_FIELDS)
        if isinstance(pre_state, Mapping) and "source_transfer_parent_guard" in pre_state:
            role_fields.append("classId")
        if short_id_roles:
            role_fields.append("shortId")
        role_batch = _bounded_multi_identity_read(
            [object_id for _, object_id, _ in role_snapshots],
            fields=role_fields,
            read=read_call,
            context="Prepared role validation",
        )
        readbacks.append(
            {
                "role": "resolved-roles",
                "roles": [role for role, _, _ in role_snapshots],
                "uri": OBJECT_GET_URI,
                "args": role_batch["args"],
                "options": role_batch["options"],
                "result": role_batch["result"],
            }
        )
        assertions.append(
            {
                "name": "resolved role GUID batch is exact",
                "passed": role_batch["exact"],
                "evidence": {
                    "requested_unique_ids": role_batch["args"]["from"]["id"],
                    "missing_ids": role_batch["missing_ids"],
                    "duplicate_ids": role_batch["duplicate_ids"],
                    "extra_rows": role_batch["extra_rows"],
                    "malformed_rows": role_batch["malformed_rows"],
                },
            }
        )

    for role, object_id, expected_row in role_snapshots:
        assert role_batch is not None  # role_snapshots is non-empty in this loop.
        rows = role_batch["rows_by_key"].get(_identity_key(object_id), [])
        assertions.append(
            {
                "name": f"{role} resolves exactly once",
                "passed": len(rows) == 1,
                "evidence": rows,
            }
        )
        if len(rows) != 1:
            continue
        actual = rows[0]
        comparison_fields = (*IDENTITY_RETURN_FIELDS, "shortId") if role in short_id_roles else IDENTITY_RETURN_FIELDS
        if isinstance(pre_state, Mapping) and "source_transfer_parent_guard" in pre_state:
            comparison_fields = (*comparison_fields, "classId")
        for field_name in comparison_fields:
            if field_name not in expected_row:
                continue
            expected = _parent_value(expected_row.get(field_name)) if field_name == "parent" else expected_row.get(field_name)
            observed = _parent_value(actual.get(field_name)) if field_name == "parent" else actual.get(field_name)
            unchanged = observed == expected
            if field_name in {"id", "parent"}:
                unchanged = _same_identity(observed, expected)
            elif field_name in {"shortId", "classId"}:
                unchanged = type(observed) is int and observed == expected
            assertions.append(
                {
                    "name": f"{role}.{field_name} unchanged",
                    "passed": unchanged,
                    "evidence": {"expected": expected, "actual": observed},
                }
            )

    related = pre_state.get("related_conditions", []) if isinstance(pre_state, Mapping) else []
    related_assertions, related_reads = _related_condition_assertions(related, read=read_call)
    assertions.extend(related_assertions)
    readbacks.extend(related_reads)
    from .edit_history_business import cache_field_project_info, observe_field_read_platform
    field_platform_read = cache_field_project_info(read_call)
    assertions.extend(_condition_metadata_assertions(pre_state, read=field_platform_read))
    assertions.extend(_effect_shareset_placement_assertions(pre_state, read=read_call))
    platform_observation = observe_field_read_platform(pre_state or {}, read=field_platform_read)
    if platform_observation is not None:
        readbacks.extend(platform_observation["readbacks"])
        assertions.append({"name": "source field original read-platform binding unchanged", "passed": platform_observation["matches"],
            "evidence": {key: value for key, value in platform_observation.items() if key != "readbacks"}})
    curve_type_cache: dict[str, Any] = {}
    for expected in pre_state.get("inline_curve_guards", []) if isinstance(pre_state, Mapping) else []:
        def curve_read(uri, args, options):
            if uri == "ak.wwise.core.object.getTypes" and uri in curve_type_cache:
                return curve_type_cache[uri]
            result = read_call(uri, args, options)
            if uri == "ak.wwise.core.object.getTypes":
                curve_type_cache[uri] = result
            readbacks.append({"role": "inline-curve-field-metadata", "uri": uri, "args": dict(args), "options": dict(options), "result": dict(result)})
            return result
        try:
            actual = observe_inline_curve_proof(expected, read=curve_read)
        except (ValueError, TypeError) as exc:
            actual = {"error": str(exc)}
        assertions.append({"name": "inline curve field and class evidence unchanged", "passed": _native_snapshot_equal(actual, expected),
                           "evidence": {"expected": expected, "actual": actual}})
    operation_object_fields.guard(
        pre_state=pre_state, roles=roles, clear_field=clear_field, read_call=read_call,
        readbacks=readbacks, assertions=assertions,
    )
    operation_transfer.guard(
        pre_state=pre_state, read_call=read_call, readbacks=readbacks, assertions=assertions,
        copy_proof_context=copy_proof_context,
    )
    operation_platform_link.guard(
        pre_state=pre_state, read_call=read_call, readbacks=readbacks, assertions=assertions,
    )
    operation_rtpc.guard(
        pre_state=pre_state, prepared=prepared, read_call=read_call, readbacks=readbacks,
        assertions=assertions,
    )
    operation_plugin_creation.guard(
        operation=operation, prepared=prepared, pre_state=pre_state, read_call=read_call,
        readbacks=readbacks, assertions=assertions,
    )
    operation_graph_guard.guard(
        pre_state=pre_state, prepared=prepared, read_call=read_call,
        readbacks=readbacks, assertions=assertions,
    )
    import_guard = pre_state.get("import_guard") if isinstance(pre_state, Mapping) else None
    if isinstance(import_guard, Mapping):
        import_dispatch = prepared.get("dispatch", {})
        import_args = import_dispatch.get("args", {}) if isinstance(import_dispatch, Mapping) else {}
        import_operation = import_args.get("importOperation") if isinstance(import_args, Mapping) else None
        for binding in import_guard.get("dialogue_associations", []):
            if import_operation not in {"createNew", "replaceExisting"}:
                continue
            path = binding.get("path")
            if not isinstance(path, str):
                raise OperationContractError("INVALID_PREVIEW", "Dialogue import prewrite guard requires its sealed Event path.")
            # Retained prepared states may predate event_id/event_before. A
            # fresh bounded exact-path read closes the same boundary for them.
            existing = _read_object_path_rows(path, fields=IDENTITY_RETURN_FIELDS, read=read_call)
            _require_import_dialogue_existing_event_mode(import_operation, event_path=path,
                event_exists=binding.get("event_id") is not None or bool(binding.get("event_before")) or bool(existing))
        for index, item in enumerate(import_guard.get("file_proofs", [])):
            if not isinstance(item, Mapping) or not isinstance(item.get("proof"), Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Import file proof guard is malformed.")
            field = str(item.get("field", f"file[{index}]"))
            try:
                actual = verify_import_file_proof(item["proof"], field=field)
            except ImportContractError as exc:
                passed = False
                evidence: Any = {"expected": dict(item["proof"]), "error": exc.as_dict()}
            else:
                passed = True
                evidence = {"expected": dict(item["proof"]), "actual": actual}
            assertions.append({"name": f"{field} unchanged since preview", "passed": passed, "evidence": evidence})
        expected_originals_context = import_guard.get("originals_context")
        if expected_originals_context is not None:
            if not isinstance(expected_originals_context, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Import Originals-root execution guard is malformed.",
                )
            prepared_request = prepared.get("request")
            prepared_version = (
                prepared_request.get("version")
                if isinstance(prepared_request, Mapping)
                else None
            )
            if not isinstance(prepared_version, str):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Import Originals-root execution guard lacks the prepared Wwise version.",
                )
            _import_originals_root_from_context(
                expected_originals_context,
                version=prepared_version,
            )

            def import_originals_context_read(
                uri: str,
                args: Mapping[str, Any],
                options: Mapping[str, Any],
            ) -> Mapping[str, Any]:
                result = read_call(uri, args, options)
                if not isinstance(result, Mapping):
                    raise OperationContractError(
                        "INVALID_READBACK",
                        f"{uri} import Originals-root guard readback must be an object.",
                    )
                normalized = dict(result)
                readbacks.append(
                    {
                        "role": "import-originals-context",
                        "uri": uri,
                        "args": dict(args),
                        "options": dict(options),
                        "result": normalized,
                    }
                )
                return normalized

            try:
                actual_originals_context = _read_import_originals_context(
                    prepared_version,
                    read=import_originals_context_read,
                )
            except OperationContractError as exc:
                passed = False
                evidence = {
                    "expected": dict(expected_originals_context),
                    "error": exc.as_dict(),
                }
            else:
                passed = actual_originals_context == dict(expected_originals_context)
                evidence = {
                    "expected": dict(expected_originals_context),
                    "actual": actual_originals_context,
                }
            assertions.append(
                {
                    "name": "live Project Originals root is unchanged since preview",
                    "passed": passed,
                    "evidence": evidence,
                }
            )
        expected_language_inventory = import_guard.get("language_inventory")
        if expected_language_inventory is not None:
            if not isinstance(expected_language_inventory, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Import language inventory guard is malformed.")

            def import_language_read(
                uri: str,
                args: Mapping[str, Any],
                options: Mapping[str, Any],
            ) -> Mapping[str, Any]:
                result = read_call(uri, args, options)
                if not isinstance(result, Mapping):
                    raise OperationContractError(
                        "INVALID_READBACK",
                        f"{uri} import language guard readback must be an object.",
                    )
                normalized = dict(result)
                readbacks.append(
                    {
                        "role": "import-language-inventory",
                        "uri": uri,
                        "args": dict(args),
                        "options": dict(options),
                        "result": normalized,
                    }
                )
                return normalized

            try:
                prepared_request = prepared.get("request")
                prepared_version = (
                    prepared_request.get("version")
                    if isinstance(prepared_request, Mapping)
                    else None
                )
                if not isinstance(prepared_version, str):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Import language inventory guard lacks the prepared Wwise version.",
                    )
                actual_language_inventory = _read_import_language_inventory(
                    prepared_version,
                    read=import_language_read,
                )
            except OperationContractError as exc:
                passed = False
                evidence = {"expected": dict(expected_language_inventory), "error": exc.as_dict()}
            else:
                passed = actual_language_inventory == dict(expected_language_inventory)
                evidence = {
                    "expected": dict(expected_language_inventory),
                    "actual": actual_language_inventory,
                }
            assertions.append(
                {
                    "name": "live Project language inventory is unchanged since preview",
                    "passed": passed,
                    "evidence": evidence,
                }
            )
        for snapshot in [*import_guard.get("existing_sfx_source_snapshots", []),
                         *import_guard.get("empty_sfx_source_snapshots", [])]:
            if (not isinstance(snapshot, Mapping) or not _valid_object_id(snapshot.get("owner_id"))
                    or snapshot.get("version") != prepared_version):
                raise OperationContractError("INVALID_PREVIEW", "Existing SFX source guard is malformed.")
            actual = _existing_sfx_source_snapshot(snapshot["owner_id"], version=snapshot["version"], read=read_call)
            assertions.append({"name": "existing SFX source identities and placement unchanged since preview",
                               "passed": actual == snapshot, "evidence": {"expected": snapshot, "actual": actual}})
        for binding in import_guard.get("planned_owner_field_metadata", []):
            for expected in binding["fields"]:
                actual = _read_property_info(read_call, class_id=binding["class_id"], name=expected["name"]).as_dict()
                assertions.append({"name": "planned localized owner field metadata unchanged since Preview",
                    "passed": _native_snapshot_equal(actual, expected), "evidence": {"expected": expected, "actual": actual}})
        actual_source_snapshots: dict[tuple[str, str | None], dict[str, Any]] = {}
        for snapshot in import_guard.get("owner_only_replace_subtrees", []):
            actual = _capture_object_list_replace_subtrees([{"id": snapshot["root_id"]}], read=read_call)[0]
            assertions.append({"name": "localized owner-only replacement subtree unchanged since Preview",
                "passed": actual == snapshot, "evidence": {"expected": snapshot, "actual": actual}})
        for snapshot in import_guard.get("source_owner_replace_subtrees", []):
            if (not isinstance(snapshot, Mapping) or not isinstance(snapshot.get("owner"), Mapping)
                    or not _valid_object_id(snapshot["owner"].get("id")) or not isinstance(snapshot["owner"].get("path"), str)
                    or not isinstance(snapshot.get("rows"), list) or not snapshot["rows"]):
                raise OperationContractError("INVALID_PREVIEW", "An explicit table Sound replacement needs its exact bounded subtree snapshot.")
            owner = snapshot["owner"]
            try:
                current_owners = _read_object_id_rows(owner["id"], fields=OBJECT_REPLACE_SNAPSHOT_FIELDS, read=read_call)
                if len(current_owners) == 1:
                    collision = ResolvedObject(identity=ObjectIdentity(path=owner["path"]), object=owner["id"], resolution="live-id", row=current_owners[0])
                    actual_subtree = _capture_replace_subtree_snapshot(collision, read=read_call)
                else:
                    actual_subtree = []
            except OperationContractError as exc:
                passed, evidence = False, {"expected": snapshot["rows"], "error": exc.as_dict()}
            else:
                passed, evidence = actual_subtree == snapshot["rows"], {"expected": snapshot["rows"], "actual": actual_subtree}
            assertions.append({"name": "explicit table Sound replacement subtree unchanged since Preview",
                "passed": passed, "evidence": evidence})
        for snapshot in import_guard.get("localized_source_snapshots", []):
            if not isinstance(snapshot, Mapping) or not isinstance(snapshot.get("rows"), list):
                raise OperationContractError("INVALID_PREVIEW", "Localized source guard is malformed.")
            owner_id = str(snapshot.get("owner_id"))
            cache_key = (owner_id.casefold(), snapshot.get("preserve_media_version"))
            if cache_key not in actual_source_snapshots:
                actual_source_snapshots[cache_key] = _localized_source_snapshot(owner_id, read=read_call,
                    preserve_media_version=snapshot.get("preserve_media_version"))
            actual = actual_source_snapshots[cache_key]
            assertions.append({
                "name": "localized Voice source identities unchanged since preview",
                "passed": actual == snapshot,
                "evidence": {"expected": snapshot, "actual": actual},
            })
        if import_guard.get("source_operation") == "audio.importTabDelimited":
            for target in prepared.get("verification_plan", {}).get("targets", []):
                if not _is_tab_audio_file_source_target(target, "audio.importTabDelimited") or target.get("requested_target_id") is not None:
                    continue
                if target.get("replaced_source_owner_id") is not None:
                    continue  # The exact declared Sound replacement retires the complete sealed child set.
                owner_id = target.get("explicit_source_owner", {}).get("id")
                if owner_id is None and target.get("table_source_binding") is True and not target.get("pre_state_rows"):
                    continue  # Immutable owner/Source absence snapshots already guard this new owner.
                actual = actual_source_snapshots.get((str(owner_id).casefold(), prepared_version))
                if actual is None:
                    actual = actual_source_snapshots.get((str(owner_id).casefold(), None))
                if actual is None:
                    raise OperationContractError("INVALID_PREVIEW", "A path-spelled TSV Source requires its complete owner-child snapshot.")
                try:
                    _require_unique_import_source_wire_path(target, actual)
                except OperationContractError as exc:
                    passed, evidence = False, {"error": exc.as_dict()}
                else:
                    passed, evidence = True, {"path": target["canonical_target_path"], "selected_id": target.get("preexisting_id")}
                assertions.append({"name": "TSV native Source wire path retains one exact identity", "passed": passed, "evidence": evidence})
        for binding in import_guard.get("dialogue_associations", []):
            for expected in binding.get("entry_field_metadata", []):
                actual_info = _read_property_info(read_call, name=expected["name"], class_id=binding["entry_class_id"])
                assertions.append({"name":"import Dialogue Entry field metadata unchanged since Preview", "passed":actual_info.as_dict() == expected, "evidence":actual_info.as_dict()})
            actual = _read_import_dialogue_referrers(binding["owner_id"], read=read_call) if binding["owner_id"] else []
            assertions.append({"name": "import Dialogue owner referrers unchanged since Preview",
                "passed": actual == binding["before"],
                "evidence": {"expected": binding, "actual_referrers": actual}})
        for binding in import_guard.get("switch_assignments", []):
            if "group_metadata" in binding:
                actual = _read_property_info(read_call, name=SWITCH_GROUP_REFERENCE, class_id=binding["container_class_id"]).as_dict()
                assertions.append({"name": "import Switch group metadata unchanged since Preview",
                    "passed": actual == binding["group_metadata"], "evidence": {"expected": binding["group_metadata"], "actual": actual}})
            if binding.get("container_id") is None:
                # Its exact absence is already sealed in path_snapshots; no
                # group or assignments can be queried before this import.
                continue
            reference_result = read_call(OBJECT_GET_URI, {"from": {"id": [binding["container_id"]]}}, {"return": ["id", SWITCH_GROUP_REFERENCE]})
            reference_rows = _rows(reference_result)
            actual_group = switch_assignment.group_reference(reference_rows)
            actual = switch_assignment.assignment_snapshot(
                read_call(SWITCHCONTAINER_GET_ASSIGNMENTS_URI, {"id": binding["container_id"]}, {})
            )
            assertions.append({"name": "import Switch group and assignments unchanged since Preview",
                "passed": _same_identity(actual_group, binding.get("before_group_id", binding["group_id"])) and actual == binding["before"],
                "evidence": {"expected": binding, "actual_group": actual_group, "actual_assignments": actual}})
        for index, snapshot in enumerate(import_guard.get("path_snapshots", [])):
            if not isinstance(snapshot, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "Import path snapshot is malformed.")
            path = snapshot.get("path")
            fields = snapshot.get("fields")
            expected = snapshot.get("rows")
            if not isinstance(path, str) or not isinstance(fields, list) or not isinstance(expected, list):
                raise OperationContractError("INVALID_PREVIEW", "Import path snapshot lacks path/fields/rows.")
            args = {"from": {"path": [path]}}
            stored_options = snapshot.get("options")
            if stored_options is None:
                options = _import_object_get_options(fields)
            else:
                if (
                    not isinstance(stored_options, Mapping)
                    or set(stored_options) != {"return", "language"}
                    or stored_options.get("return") != fields
                    or _localized_import_read_language(
                        stored_options.get("language")
                    )
                    != stored_options.get("language")
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "Localized import path snapshot options are malformed.",
                    )
                # Replay the immutable preview options exactly; do not rebuild
                # the language from ambient Authoring state at confirmation.
                options = dict(stored_options)
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "Import path guard must return an object.")
            actual = _rows(result)
            readbacks.append({"role": f"import-path[{index}]", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
            assertions.append(
                {
                    "name": f"import path snapshot {index} unchanged",
                    "passed": actual == expected,
                    "evidence": {
                        "path": path,
                        "options": options,
                        "expected": expected,
                        "actual": actual,
                    },
                }
            )

    soundbank_guard = pre_state.get("soundbank_guard") if isinstance(pre_state, Mapping) else None
    if isinstance(soundbank_guard, Mapping):
        guard_operation = soundbank_guard.get("kind")
        version = soundbank_guard.get("version")
        plan_arguments = soundbank_guard.get("plan_arguments")
        io_root = soundbank_guard.get("io_root")
        authority = soundbank_guard.get("project_context_authority")
        if (
            guard_operation not in {
                "soundbank.generate",
                "soundbank.convertExternalSources",
                "soundbank.processDefinitionFiles",
            }
            or guard_operation != operation
            or not isinstance(version, str)
            or not isinstance(plan_arguments, Mapping)
            or not isinstance(io_root, str)
            or not isinstance(authority, str)
        ):
            raise OperationContractError("INVALID_PREVIEW", "Closed SoundBank execution guard is malformed.")

        def soundbank_read(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
            result = read_call(uri, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", f"{uri} SoundBank guard readback must be an object.")
            normalized = dict(result)
            readbacks.append({"role": "soundbank-guard", "uri": uri, "args": dict(args), "options": dict(options), "result": normalized})
            return normalized

        for selection in soundbank_guard.get("generation_selection_reads", []):
            actual = _rows(soundbank_read(OBJECT_GET_URI, {"waql": selection["query"]},
                {"return": list(IDENTITY_RETURN_FIELDS)}))
            expected = selection["rows"]
            assertions.append({"name": "SoundBank generation selection is unchanged since preview",
                "passed": sorted(actual, key=lambda row: str(row.get("id"))) == sorted(expected, key=lambda row: str(row.get("id"))),
                "evidence": {"query": selection["query"], "expected": expected, "actual": actual}})

        try:
            project_info, fresh_authority, project_validation = _soundbank_project_info(
                version,
                io_root=io_root,
                roles={},
                read=soundbank_read,
            )
            if fresh_authority != authority:
                raise OperationContractError(
                    "PROJECT_CONTEXT_AUTHORITY_CHANGED",
                    "The live SoundBank project-context authority changed after preview.",
                    details={"expected": authority, "actual": fresh_authority},
                )
            fresh_plan = _build_soundbank_plan(
                str(guard_operation),
                plan_arguments,
                version=version,
                project_info=project_info,
                io_root=io_root,
                project_context_authority=fresh_authority,
                read=soundbank_read,
            )
        except OperationContractError as exc:
            assertions.append(
                {
                    "name": "closed SoundBank inputs and project context can be replayed unchanged",
                    "passed": False,
                    "evidence": exc.as_dict(),
                }
            )
            fresh_plan = None
        else:
            assertions.append(
                {
                    "name": "live SoundBank project evidence still matches its closed versioned authority",
                    "passed": True,
                    "evidence": dict(project_validation),
                }
            )
        if isinstance(fresh_plan, Mapping):
            expected_sha = soundbank_guard.get("plan_sha256")
            actual_sha = fresh_plan.get("plan_sha256")
            assertions.append(
                {
                    "name": "closed SoundBank plan hash is unchanged since preview",
                    "passed": isinstance(expected_sha, str) and actual_sha == expected_sha,
                    "evidence": {"expected": expected_sha, "actual": actual_sha},
                }
            )
            prepared_dispatch = prepared.get("dispatch")
            expected_dispatch = {
                "uri": describe_operation(str(guard_operation)).uri,
                "args": fresh_plan.get("dispatch_args"),
                "options": {},
            }
            assertions.append(
                {
                    "name": "closed SoundBank dispatch still matches the replayed plan",
                    "passed": isinstance(prepared_dispatch, Mapping) and dict(prepared_dispatch) == expected_dispatch,
                    "evidence": {"expected": expected_dispatch, "actual": prepared_dispatch},
                }
            )

        expected_snapshots = soundbank_guard.get("artifact_snapshots")
        if not isinstance(expected_snapshots, list):
            raise OperationContractError("INVALID_PREVIEW", "SoundBank artifact snapshot guard is malformed.")
        for index, expected in enumerate(expected_snapshots):
            if not isinstance(expected, Mapping) or not isinstance(expected.get("root"), str):
                raise OperationContractError("INVALID_PREVIEW", "A SoundBank artifact snapshot is malformed.")
            try:
                actual = capture_artifact_tree(expected["root"], io_root=io_root)
            except SoundBankContractError as exc:
                passed = False
                evidence: Any = {"expected": dict(expected), "error": exc.as_dict()}
            else:
                passed = actual.get("snapshot_sha256") == expected.get("snapshot_sha256")
                evidence = {
                    "root": expected.get("root"),
                    "expected_snapshot_sha256": expected.get("snapshot_sha256"),
                    "actual_snapshot_sha256": actual.get("snapshot_sha256"),
                }
            assertions.append(
                {
                    "name": f"SoundBank artifact tree {index} is unchanged since preview",
                    "passed": passed,
                    "evidence": evidence,
                }
            )

        definition_oracle = soundbank_guard.get("definition_oracle")
        if isinstance(definition_oracle, Mapping):
            raw_banks = definition_oracle.get("banks")
            if not isinstance(raw_banks, list):
                raise OperationContractError("INVALID_PREVIEW", "Definition guard bank rows are malformed.")
            for index, raw_bank in enumerate(raw_banks):
                if not isinstance(raw_bank, Mapping):
                    raise OperationContractError("INVALID_PREVIEW", "Definition guard bank row is malformed.")
                name = raw_bank.get("name")
                expected_rows = raw_bank.get("pre_state_rows")
                if not isinstance(name, str) or not isinstance(expected_rows, list):
                    raise OperationContractError("INVALID_PREVIEW", "Definition guard bank identity is malformed.")
                _, actual_rows = _read_named_type_rows("SoundBank", name, read=soundbank_read, take=2)
                assertions.append(
                    {
                        "name": f"Definition target SoundBank {index} identity pre-state is unchanged",
                        "passed": actual_rows == expected_rows,
                        "evidence": {"name": name, "expected": expected_rows, "actual": actual_rows},
                    }
                )
                existing_id = raw_bank.get("preexisting_id")
                if existing_id is not None:
                    inclusion_result = soundbank_read(
                        SOUNDBANK_GET_INCLUSIONS_URI,
                        {"soundbank": existing_id},
                        {},
                    )
                    actual_inclusions = _inclusion_rows(_inclusion_map(inclusion_result))
                    expected_inclusions = raw_bank.get("before_inclusions")
                    assertions.append(
                        {
                            "name": f"Definition target SoundBank {index} inclusions are unchanged",
                            "passed": actual_inclusions == expected_inclusions,
                            "evidence": {"expected": expected_inclusions, "actual": actual_inclusions},
                        }
                    )
            control = definition_oracle.get("control")
            if isinstance(control, Mapping):
                result = soundbank_read(
                    SOUNDBANK_GET_INCLUSIONS_URI,
                    {"soundbank": control.get("id")},
                    {},
                )
                actual = _inclusion_rows(_inclusion_map(result))
                expected = control.get("inclusions")
                assertions.append(
                    {
                        "name": "unrelated control SoundBank inclusions are unchanged before dispatch",
                        "passed": actual == expected,
                        "evidence": {"expected": expected, "actual": actual},
                    }
                )

    if isinstance(pre_state, Mapping) and operation == "audio.import":
        file_proofs = pre_state.get("audio_import_files")
        if isinstance(file_proofs, list):
            for proof in file_proofs:
                if not isinstance(proof, Mapping):
                    raise OperationContractError("INVALID_PREVIEW", "audio.import file proof is malformed.")
                try:
                    actual_proof = _regular_file_proof(proof.get("path"), field=f"imports[{proof.get('index')}].audio_file")
                    passed = actual_proof.get("size") == proof.get("size") and actual_proof.get("sha256") == proof.get("sha256")
                    evidence: Any = {"expected": dict(proof), "actual": actual_proof}
                except OperationContractError as exc:
                    passed = False
                    evidence = {"expected": dict(proof), "error": exc.as_dict()}
                assertions.append({"name": f"imports[{proof.get('index')}].audio_file unchanged", "passed": passed, "evidence": evidence})
        target_specs = pre_state.get("audio_import_targets")
        if isinstance(target_specs, list):
            for target in target_specs:
                if not isinstance(target, Mapping) or not isinstance(target.get("canonical_target_path"), str):
                    raise OperationContractError("INVALID_PREVIEW", "audio.import target proof is malformed.")
                args = {"from": {"path": [target["canonical_target_path"]]}}
                options = {"return": list(IDENTITY_RETURN_FIELDS)}
                result = read_call(OBJECT_GET_URI, args, options)
                if not isinstance(result, Mapping):
                    raise OperationContractError("INVALID_READBACK", "audio.import target readback must be an object.")
                rows = _rows(result)
                readbacks.append({"role": f"imports[{target.get('index')}].target", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
                assertions.append(
                    {
                        "name": f"imports[{target.get('index')}].target remains absent",
                        "passed": len(rows) == 0,
                        "evidence": {"target_path": target["canonical_target_path"], "rows": rows},
                    }
                )

    if isinstance(pre_state, Mapping) and operation == "soundbank.setInclusions":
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

    if isinstance(pre_state, Mapping) and operation in SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS:
        switch_assignment.revalidate(
            pre_state,
            roles,
            read_call=read_call,
            resolve_identity=_resolve_identity,
            assertions=assertions,
            readbacks=readbacks,
        )

    ok = bool(assertions) and all(item.get("passed") is True for item in assertions)
    return {
        "contract": ROLE_VALIDATION_CONTRACT,
        "operation": operation,
        "ok": ok,
        "status": "valid" if ok else "repreview_required",
        "assertions": [_json_mapping(item) for item in assertions],
        "readbacks": [_json_mapping(item) for item in readbacks],
    }


def _music_import_clip_media_evidence(
    track: Mapping[str, Any], *, copied_path: Any, version: str, read: ReadCall,
) -> dict[str, Any]:
    """Prove a Clip owned by this Track uses the imported media, not a source GUID link."""
    readbacks: list[dict[str, Any]] = []

    def references(value: Any) -> list[str]:
        if not isinstance(value, list) or len(value) > MULTI_IDENTITY_READ_MAX_IDS:
            raise OperationContractError("INVALID_READBACK", "Music list must be a bounded reference array.")
        ids = [row.get("id") if isinstance(row, Mapping) else None for row in value]
        if not all(_valid_object_id(item) for item in ids) or len(set(ids)) != len(ids):
            raise OperationContractError("INVALID_READBACK", "Music list has malformed or duplicate identities.")
        return ids

    def batch(ids: list[str], fields: list[str], expected_types: set[str]) -> list[dict[str, Any]]:
        if not ids:
            return []
        if len(ids) > MULTI_IDENTITY_READ_MAX_IDS or len(set(ids)) != len(ids):
            raise OperationContractError("INVALID_READBACK", "Music list read exceeds its unique identity bound.")
        args, options = {"from": {"id": ids}}, {"return": fields}
        result = read(OBJECT_GET_URI, args, options)
        if not isinstance(result, Mapping):
            raise OperationContractError("INVALID_READBACK", "Music list readback must be an object.")
        readbacks.append({"uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
        rows = _rows(result)
        actual = [row.get("id") for row in rows]
        if (len(actual) != len(ids) or not all(_valid_object_id(value) for value in actual)
                or set(actual) != set(ids)
                or any(_object_type_token(row.get("type")) not in expected_types for row in rows)):
            raise OperationContractError("INVALID_READBACK", "Music list readback changed identity or type.")
        return rows

    sequence_ids = references(track.get("@Sequences"))
    sequences = batch(sequence_ids, ["id", "type", "@Clips"], {"musictracksequence"})
    clip_ids = [clip for row in sequences for clip in references(row.get("@Clips", []))]
    field = "originalWavFilePath" if version == "2021.1" else "originalFilePath"
    # A Track may also contain MIDI/event clips. Read their exact type first;
    # only MusicClip can establish this WAV/AMB import's media postcondition.
    clips = batch(clip_ids, ["id", "type", field], {"musicclip", "musicclipmidi", "musiceventcue"})
    expected_key = _import_file_path_key(copied_path)
    matched = [row["id"] for row in clips
               if _object_type_token(row.get("type")) == "musicclip" and expected_key is not None
               and _import_file_path_key(row.get(field)) == expected_key]
    return {"ok": bool(matched), "matching_clip_ids": matched,
            "scope": "same_track_clip_media_path_not_source_guid_reference", "readbacks": readbacks}


def verify_prepared_operation(
    prepared: Mapping[str, Any],
    *,
    execution_result: Mapping[str, Any],
    read_call: ReadCall,
    history_resolver=None,
    compound_path_context=None,
    compound_created_children=(),
    compound_phase_path_context=None,
) -> VerificationResult:
    """Run the closed postcondition for one persisted prepared operation."""

    if prepared.get("contract") != PREPARED_OPERATION_CONTRACT:
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation contract is missing or unsupported.")
    operation = prepared.get("operation")
    if not isinstance(operation, str):
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation lacks an operation name.")
    plan = prepared.get("verification_plan")
    if not isinstance(plan, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Prepared operation lacks a verification plan.")
    pre_state = prepared.get("pre_state")
    if pre_state is None:
        pre_state = {}
    elif not isinstance(pre_state, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Prepared condition metadata must be an object.")
    try:
        clear_field = _require_stored_reference_clear_observation(prepared)
    except OperationContractError as exc:
        return VerificationResult(operation, "indeterminate", (), (),
            "This historical clear has no bound stored-reference observation; do not execute it again. " + str(exc),
            verification_strength="unobserved_stored_reference", business_state_verified=False)
    readbacks: list[Mapping[str, Any]] = []
    assertions: list[Mapping[str, Any]] = []
    success_status = "verified"
    verification_strength = "operation_specific_readback"
    business_state_verified = True

    def read_object(
        *,
        object_id: Any = None,
        path: str | None = None,
        fields: Sequence[str],
        language: str | None = None,
        platform: str | None = None,
    ) -> list[dict[str, Any]]:
        args = {"from": {"id": [object_id]}} if object_id is not None else {"from": {"path": [path]}}
        options = _import_object_get_options(fields, language=language)
        if platform is not None:
            options["platform"] = platform
        result = read_call(OBJECT_GET_URI, args, options)
        if not isinstance(result, Mapping):
            raise OperationContractError("INVALID_READBACK", "object.get verification result must be an object.")
        readbacks.append({"uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
        return _rows(result)

    def read_direct_children(*, object_id: Any, fields: Sequence[str]) -> list[dict[str, Any]]:
        args = {"from": {"id": [object_id]}, "transform": [{"select": ["children"]}]}
        options = {"return": list(fields)}
        result = read_call(OBJECT_GET_URI, args, options)
        if not isinstance(result, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                "object.get child verification result must be an object.",
            )
        readbacks.append({"uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
        return _rows(result)

    def check(name: str, passed: bool, evidence: Any) -> None:
        assertions.append({"name": name, "passed": bool(passed), "evidence": evidence})

    related = pre_state.get("related_conditions", []) if isinstance(pre_state, Mapping) else []
    related_assertions, related_reads = _related_condition_assertions(related, read=read_call)
    assertions.extend(related_assertions)
    readbacks.extend(related_reads)
    deferred_render_chains, render_association = operation_graph_verification.defer_render_chains(
        plan, pre_state, assertions,
    )
    from .edit_history_business import cache_field_project_info, observe_field_read_platform
    field_platform_read = cache_field_project_info(read_call)
    assertions.extend(_condition_metadata_assertions(pre_state, read=field_platform_read, after_write=True,
        deferred_render_chains=deferred_render_chains, compound_path_context=compound_path_context))
    assertions.extend(_effect_shareset_placement_assertions(pre_state, read=read_call, after_write=True))
    platform_observation = observe_field_read_platform(pre_state or {}, read=field_platform_read)
    if platform_observation is not None:
        readbacks.extend(platform_observation["readbacks"])
        check("source field original read-platform binding unchanged", platform_observation["matches"],
            {key: value for key, value in platform_observation.items() if key != "readbacks"})

    def check_result_schema(uri: str, version: str) -> None:
        try:
            validation = validate_semantic_result(
                uri,
                execution_result.get("result"),
                version=version,
            )
        except SemanticValidationError as exc:
            check("WAAPI result matches the packaged reflected schema", False, exc.as_dict())
        else:
            check("WAAPI result matches the packaged reflected schema", True, validation.as_dict())

    def verified_readback(
        uri: str,
        args: Mapping[str, Any],
        *,
        version: str,
    ) -> Mapping[str, Any]:
        result = read_call(uri, args, {})
        if not isinstance(result, Mapping):
            raise OperationContractError(
                "INVALID_READBACK",
                f"{uri} verification result must be an object.",
                details={"actual_type": type(result).__name__},
            )
        normalized = dict(result)
        readbacks.append({"uri": uri, "args": dict(args), "options": {}, "result": normalized})
        try:
            validation = validate_semantic_result(uri, normalized, version=version)
        except SemanticValidationError as exc:
            check(f"{uri} readback matches the packaged reflected schema", False, exc.as_dict())
        else:
            check(
                f"{uri} readback matches the packaged reflected schema",
                True,
                validation.as_dict(),
            )
        return normalized

    curve_type_cache: dict[str, Any] = {}
    for expected in prepared.get("pre_state", {}).get("inline_curve_guards", []):
        def curve_read(uri, args, options):
            if uri == "ak.wwise.core.object.getTypes" and uri in curve_type_cache:
                return curve_type_cache[uri]
            result = read_call(uri, args, options)
            readbacks.append({"role": "inline-curve-field-metadata", "uri": uri, "args": dict(args), "options": dict(options), "result": dict(result)})
            if uri == "ak.wwise.core.object.getTypes":
                curve_type_cache[uri] = result
            return result
        try:
            actual = observe_inline_curve_proof(expected, read=curve_read)
        except (ValueError, TypeError) as exc:
            actual = {"error": str(exc)}
        check("inline curve field and class evidence unchanged after execution", _native_snapshot_equal(actual, expected),
              {"expected": expected, "actual": actual})

    kind = plan.get("kind")
    if kind == "source-control-provider-protected":
        success_status = "result_schema_checked"
        verification_strength = "protected_result_schema_only"
        business_state_verified = False
        protected = execution_result.get("result")
        check("protected provider result was validated before publication",
              isinstance(protected, Mapping) and protected.get("protected_native_result") is True
              and protected.get("native_result_schema_valid") is True,
              {"provider_identity_verified": False, "provider_effects_verified": False, "native_text_disclosed": False})
    elif kind == "ui-command-plan":
        raw_ui_plan = plan.get("plan")
        version = plan.get("version")
        if not isinstance(raw_ui_plan, Mapping) or not isinstance(version, str):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "UI-command verification lacks its sealed plan or version.",
            )
        try:
            ui_plan = validate_ui_command_plan(raw_ui_plan)
        except UiCommandContractError as exc:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "UI-command verification plan failed its immutable seal.",
                details=exc.as_dict(),
            ) from exc
        try:
            result_evidence = validate_empty_ui_command_result(
                ui_plan,
                execution_result.get("result"),
            )
        except UiCommandContractError as exc:
            check(
                "UI-command result matches the closed empty-result contract",
                False,
                exc.as_dict(),
            )
        else:
            check(
                "UI-command result matches the closed empty-result contract",
                True,
                result_evidence,
            )
        try:
            reflected = validate_semantic_result(
                str(ui_plan["dispatch"]["uri"]),
                execution_result.get("result"),
                version=version,
                authoring_ui_profile=True,
            )
        except SemanticValidationError as exc:
            check(
                "UI-command result matches the Authoring-profile reflected schema",
                False,
                exc.as_dict(),
            )
        else:
            check(
                "UI-command result matches the Authoring-profile reflected schema",
                True,
                reflected.as_dict(),
            )
        ui_operation = ui_plan.get("operation")
        if ui_operation == "execute":
            success_status = "result_schema_checked"
            verification_strength = "result_schema_only"
            business_state_verified = False
        elif ui_operation in {"register", "unregister"}:
            inventory = read_call(UI_COMMAND_GET_COMMANDS_URI, {}, {})
            if not isinstance(inventory, Mapping):
                raise OperationContractError(
                    "INVALID_READBACK",
                    "ui.commands.getCommands postcondition readback must return an object.",
                )
            readbacks.append(
                {
                    "uri": UI_COMMAND_GET_COMMANDS_URI,
                    "args": {},
                    "options": {},
                    "result": dict(inventory),
                }
            )
            try:
                inventory_evidence = verify_ui_command_inventory_postcondition(
                    raw_ui_plan,
                    inventory,
                )
            except UiCommandContractError as exc:
                check(
                    f"UI-command {ui_operation} inventory postcondition holds",
                    False,
                    exc.as_dict(),
                )
            else:
                check(
                    f"UI-command {ui_operation} inventory postcondition holds",
                    True,
                    inventory_evidence,
                )
            verification_strength = "operation_specific_readback"
            business_state_verified = True
        else:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "UI-command verification plan names an unsupported operation.",
                details={"operation": ui_operation},
            )
    elif kind == "undo-group-result-schemas":
        version = plan.get("version")
        execution_plan = plan.get("execution_plan")
        compound_payload = execution_result.get("result")
        if (
            not isinstance(version, str)
            or not isinstance(execution_plan, Mapping)
            or not isinstance(compound_payload, Mapping)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Undo Group verification lacks a versioned execution plan or recorded compound result.",
            )
        raw_phases = compound_payload.get("phases")
        phases = raw_phases if isinstance(raw_phases, list) else []
        inner_plan = execution_plan.get("calls")
        if not isinstance(inner_plan, list):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Undo Group execution plan lacks its inner call list.",
            )
        expected_uris = [UNDO_BEGIN_GROUP_URI]
        expected_uris.extend(
            item.get("api") for item in inner_plan if isinstance(item, Mapping)
        )
        expected_uris.append(UNDO_END_GROUP_URI)
        actual_uris = [
            phase.get("uri") if isinstance(phase, Mapping) else None
            for phase in phases
        ]
        check(
            "Undo Group recorded the exact immutable phase order",
            actual_uris == expected_uris,
            {"expected": expected_uris, "actual": actual_uris},
        )
        partial_schema = False
        child_business_state_verified = True
        verified_child_count = 0
        if actual_uris == expected_uris:
            for index, phase in enumerate(phases):
                if not isinstance(phase, Mapping):
                    check(f"Undo Group phase {index} is structured", False, phase)
                    continue
                dispatch_result = phase.get("dispatch_result")
                uri = phase.get("uri")
                if not isinstance(dispatch_result, Mapping) or not isinstance(uri, str):
                    check(
                        f"Undo Group phase {index} recorded a structured dispatch result",
                        False,
                        dict(phase),
                    )
                    continue
                check(
                    f"Undo Group phase {index} dispatch succeeded",
                    dispatch_result.get("ok") is True,
                    {"uri": uri, "error_code": dispatch_result.get("error_code")},
                )
                try:
                    validation = validate_semantic_result(
                        uri,
                        dispatch_result.get("result"),
                        version=version,
                    )
                except SemanticValidationError as exc:
                    check(
                        f"Undo Group phase {index} result matches the packaged reflected schema",
                        False,
                        exc.as_dict(),
                    )
                else:
                    partial_schema = partial_schema or bool(validation.unresolved_refs)
                    check(
                        f"Undo Group phase {index} result matches the packaged reflected schema",
                        True,
                        validation.as_dict(),
                    )
            path_context = execution_plan.get('path_context')
            created_children = ()
            if path_context is not None:
                from .object_graph_paths import compound_created_child_roots
                created_children = compound_created_child_roots(inner_plan, phases)
            if path_context is not None:
                from .object_graph_paths import compound_expected_context, observe_compound_path_context
                path_context = compound_expected_context(path_context, inner_plan)
                context_assertion, context_read = observe_compound_path_context(path_context, read=read_call)
                assertions.append(context_assertion)
                readbacks.append(context_read)
            for index, child_plan in enumerate(inner_plan):
                if not isinstance(child_plan, Mapping):
                    child_business_state_verified = False
                    continue
                prepared_child = child_plan.get("prepared_operation")
                child_phase = phases[index + 1]
                dispatch_result = (
                    child_phase.get("dispatch_result")
                    if isinstance(child_phase, Mapping)
                    else None
                )
                if not isinstance(prepared_child, Mapping) or not isinstance(
                    dispatch_result, Mapping
                ):
                    child_business_state_verified = False
                    continue
                phase_path_context = None
                if path_context is not None or prepared_child.get('pre_state', {}).get('owned_result_stages'):
                    from .object_graph_paths import compound_rename_edits
                    phase_path_context = {'edits': compound_rename_edits(inner_plan[:index + 1])}
                child_verification = verify_prepared_operation(
                    prepared_child,
                    execution_result=dispatch_result,
                    read_call=read_call,
                    compound_path_context=path_context,
                    compound_created_children=created_children,
                    compound_phase_path_context=phase_path_context,
                )
                verified_child_count += 1
                child_business_state_verified = (
                    child_business_state_verified
                    and child_verification.business_state_verified
                )
                assertion_start, readback_start = len(assertions), len(readbacks)
                assertions.extend(
                    {
                        **dict(assertion),
                        "compound_child_index": index,
                        "name": (
                            f"Undo Group child[{index}] "
                            f"{assertion.get('name', 'postcondition')}"
                        ),
                    }
                    for assertion in child_verification.assertions
                )
                readbacks.extend(
                    {
                        **dict(readback),
                        "compound_child_index": index,
                    }
                    for readback in child_verification.readbacks
                )
                # The parent owns these exact flattened ranges. No independent
                # child transaction or inferred after-state is manufactured.
                child_header = child_verification.as_dict()
                child_header.pop("assertions")
                child_header.pop("readbacks")
                assertions.append({
                    "name": f"Undo Group child[{index}] actual observation association",
                    "kind": "compound_child_observation",
                    "passed": child_verification.business_state_verified,
                    "evidence": {
                        "index": index,
                        "prepared_sha256": canonical_sha256(prepared_child),
                        **({'path_context_sha256': canonical_sha256(path_context),
                            'phase_args_sha256': canonical_sha256(child_plan['args']),
                            'created_children_sha256': canonical_sha256(created_children)} if path_context is not None else {}),
                        "dispatch_sha256": canonical_sha256(dispatch_result),
                        "verification": child_header,
                        "assertions": {"start": assertion_start, "count": len(assertions) - assertion_start,
                            "sha256": canonical_sha256(assertions[assertion_start:])},
                        "readbacks": {"start": readback_start, "count": len(readbacks) - readback_start,
                            "sha256": canonical_sha256(readbacks[readback_start:])},
                    },
                })

        business_state_verified = (
            child_business_state_verified
            and verified_child_count == len(inner_plan)
        )
        success_status = (
            "verified" if business_state_verified else "result_schema_checked"
        )
        verification_strength = (
            "compound_child_readback"
            if business_state_verified
            else "compound_mixed_child_verification"
            if verified_child_count
            else (
                "partial_reflected_schema"
                if partial_schema
                else "complete_reflected_schema"
            )
        )
    elif kind == "profiler-capture-artifact":
        check_result_schema(plan["uri"], plan["version"])
        business_state_verified = False
        verification_strength = "profiler_capture_artifact"
        try:
            observed = verify_capture_artifact(plan)
        except SoundBankContractError as exc:
            check("Exact authorized capture artifact can be observed safely", False, exc.as_dict())
        else:
            readbacks.append(observed)
            check("Exact authorized capture artifact was created or changed and is nonempty",
                observed["changed"] and observed["nonempty"], observed)
            business_state_verified = all(item.get("passed") is True for item in assertions)
    elif kind == 'tone-wav-artifact':
        check_result_schema(TONE_URI, plan['version'])
        business_state_verified = False
        verification_strength = 'tone_file_creation'
        try:
            observed = verify_tone_output_file(plan)
        except SoundBankContractError as exc:
            check('Requested owned Tone output file was created or rewritten', False,
                {'code': exc.error_code, 'message': str(exc), **exc.details})
        else:
            readbacks.append(observed)
            check('Requested owned Tone output file was created or rewritten', True, observed)
            business_state_verified = all(item.get('passed') is True for item in assertions)
    elif kind == 'console-project-open':
        check_result_schema(plan['uri'], plan['version'])
        readbacks.append({'kind': 'console-open-project-identity', 'project': dict(plan['project']),
            'file_proof': dict(plan['file_proof'])})
        # The Gateway must additionally observe the live path/GUID/name transition.
        business_state_verified = False
        success_status = 'result_schema_checked'
        verification_strength = 'saved_project_input_identity'
    elif kind in {'console-project-create', 'authoring-project-create'}:
        business_state_verified = False
        check_result_schema(plan['uri'], plan['version'])
        try:
            observed = inspect_created_project(plan)
        except SoundBankContractError as exc:
            if exc.error_code not in {'MISSING_ARTIFACT', 'MISSING_PATH', 'INVALID_PATH_KIND', 'INVALID_PROJECT_ARTIFACT', 'SYMLINK_NOT_ALLOWED'}:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
            check('Requested saved project artifact is present and valid', False,
                {'code': exc.error_code, 'message': str(exc), **exc.details})
        else:
            readbacks.append(observed)
            if plan['uri'] == AUTHORING_CREATE_URI:
                check('Saved project name matches its requested project-file name',
                    observed['project']['name'] == Path(plan['path']).stem, observed['project'])
            check('Requested project platforms were saved', observed['platforms_match'], observed['platforms'])
            check('Requested project languages were saved', observed['languages_match'], observed['languages'])
            check('Requested default language was saved', observed['default_language_matches'], observed['default_language'])
            business_state_verified = not observed['unresolved']
            success_status = 'verified' if business_state_verified else 'result_schema_checked'
        verification_strength = 'saved_project_artifact'
    elif kind == "console-project-process":
        uri, version = plan['uri'], plan['version']
        check_result_schema(uri, version)
        try:
            observed = observe_cli_project_outcome(uri, version, execution_result.get('result'))
        except ValueError as exc:
            # A missing/unknown result is uncertainty, not proof of a failed
            # project effect. The durable execution remains non-retryable.
            raise OperationContractError('UNRECOGNIZED_CLI_PROCESS_OUTCOME', str(exc)) from exc
        readbacks.append(observed)
        check('Console command did not report errors', not observed.get('reported_errors', False), observed)
        business_state_verified = False
        success_status = 'result_schema_checked'
        verification_strength = 'documented_cli_process_outcome'
        effect = pre_state.get('cli_project_effect')
        if effect is not None and not observed.get('reported_errors', False):
            try:
                effect_result = inspect_cli_project_effect(effect)
            except SoundBankContractError as exc:
                if exc.error_code not in {'MISSING_ARTIFACT', 'MISSING_PATH', 'INVALID_PATH_KIND', 'INVALID_PROJECT_ARTIFACT', 'SYMLINK_NOT_ALLOWED'}:
                    raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
                check('Requested Console project/file effect is independently observable', False,
                    {'code': exc.error_code, 'message': str(exc), **exc.details})
            else:
                readbacks.extend(effect_result['observations'])
                for assertion in effect_result['checks']:
                    check(assertion['name'], assertion['passed'], assertion.get('evidence', {}))
                business_state_verified = not effect_result['unresolved']
                success_status = 'verified' if business_state_verified else 'result_schema_checked'
                verification_strength = 'independent_console_project_file_artifact'


    elif kind == "soundengine-state-effect":
        check_result_schema(plan["uri"], plan["version"])
        roles = validate_prepared_roles(prepared, read_call=read_call)
        readbacks.extend(roles.get("readbacks", ()))
        check("Exact bound group and value identities still match the immutable Preview", roles.get("ok") is True, roles)
        if roles.get("ok") is True:
            # The matching getState documentation permits a brief asynchronous
            # update delay. Observe once after a bounded 10ms settling interval;
            # neither the original write nor a mismatching observation is retried.
            time.sleep(plan["observation_delay_seconds"])
            observed = read_call(plan["getter_uri"], plan["getter_args"], plan["getter_options"])
            readbacks.append({"uri": plan["getter_uri"], "args": plan["getter_args"],
                "options": plan["getter_options"], "result": observed})
            try:
                validation = validate_semantic_result(plan["getter_uri"], observed, version=plan["version"])
            except SemanticValidationError as exc:
                check("Independent SoundEngine observation matches its reflected result contract", False, exc.as_dict())
            else:
                check("Independent SoundEngine observation matches its reflected result contract", True, validation.as_dict())
            value = observed.get("return") if isinstance(observed, Mapping) else None
            actual_id = value.get("id") if isinstance(value, Mapping) else None
            check("Independent runtime group value matches the requested State or Switch identity",
                _valid_object_id(actual_id) and _same_identity(actual_id, plan["expected_value_id"]),
                {"expected_value_id": plan["expected_value_id"], "actual_value_id": actual_id,
                    "scope": plan["getter_args"]})
        verification_strength = "independent_soundengine_state_observation"
    elif kind == "blend-assignment":
        from .blend_assignment import observe as observe_blend, compare as compare_blend, BlendAssignmentError
        check_result_schema(str(plan["uri"]), str(plan["version"]))
        def blend_read(uri, args, options):
            result = read_call(uri, args, options)
            readbacks.append({"uri": uri, "args": dict(args), "options": dict(options), "result": result})
            return result
        try:
            after = observe_blend(plan["before"]["track"]["id"], plan["before"]["child"]["id"], read=blend_read, version=plan["version"])
        except BlendAssignmentError as exc:
            check("Complete indexed Blend assignment readback is available", False, {"error": str(exc)})
        else:
            for item in compare_blend(plan, after):
                check(item["name"], item["passed"], item.get("evidence", {}))
        business_state_verified = not plan["verification_scope"]["unobserved"]
        success_status = "verified" if business_state_verified else "result_schema_checked"
        verification_strength = "blend_assignment_order_and_observed_preservation" if business_state_verified else "blend_assignment_partial_observation"
    elif kind == "result-schema":
        success_status = "result_schema_checked"
        business_state_verified = False
        uri = plan.get("uri")
        version = plan.get("version")
        if not isinstance(uri, str) or not isinstance(version, str):
            raise OperationContractError("INVALID_PREVIEW", "result-schema verification lacks uri/version.")
        try:
            validation = validate_semantic_result(
                uri,
                execution_result.get("result"),
                version=version,
            )
        except SemanticValidationError as exc:
            check(
                "WAAPI result matches the packaged reflected schema",
                False,
                exc.as_dict(),
            )
        else:
            verification_strength = (
                "partial_reflected_schema"
                if validation.unresolved_refs
                else "complete_reflected_schema"
            )
            check(
                "WAAPI result matches the packaged reflected schema",
                True,
                validation.as_dict(),
            )
    elif kind == "authoring-model-state":
        uri, version = plan['uri'], plan['version']
        try:
            validation = validate_semantic_result(uri, execution_result.get('result'), version=version, authoring_ui_profile=True)
        except SemanticValidationError as exc:
            check('Authoring operation returned its exact reflected result', False, exc.as_dict())
        else:
            check('Authoring operation returned its exact reflected result', True, validation.as_dict())
        business_state_verified = False
        success_status = 'result_schema_checked'
        verification_strength = 'native_result_only_observable_effect_unfinished'
        if uri in {MODEL_READ_URI, 'ak.wwise.ui.model.setState'}:
            native = plan['native_args']
            query = native if uri == MODEL_READ_URI else state_query_from_assignments(native)
            observed_raw = execution_result.get('result') if uri == MODEL_READ_URI else read_call(MODEL_READ_URI, query, {})
            observed = canonical_state_result(observed_raw, query)
            readbacks.append({'uri': MODEL_READ_URI, 'args': query, 'options': {}, 'result': observed_raw})
            if uri != MODEL_READ_URI:
                expected = {row['widgetID']: {item['attribute']: item['value'] for item in row['state']} for row in native['state']}
                check('Independently read widget state matches the selected assignments', canonical_sha256(observed) == canonical_sha256(expected), {'expected': expected, 'observed': observed})
            business_state_verified = True
            success_status = 'verified'
            verification_strength = 'independent_widget_state_observation'
        if uri == 'ak.wwise.ui.model.createHandle':
            value = execution_result.get('result', {}).get('handleID')
            import re
            valid_id = isinstance(value, str) and bool(re.fullmatch(r'\{[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}\}', value))
            check('Frontend creation returned an owned native identity', valid_id, {'handleID': value})
            if valid_id:
                widgets = select_registered_template(plan['binding']['resources']['template'], plan['binding']['plan'].get('template_key'))[0]['widgets']
                query = {'handleID': value, 'state': [{'widgetID': row['key'], 'state': []} for row in widgets]}
                observed_raw = read_call(MODEL_READ_URI, query, {})
                canonical_state_result(observed_raw, query)
                readbacks.append({'uri': MODEL_READ_URI, 'args': query, 'options': {}, 'result': observed_raw})
        if uri == 'ak.wwise.ui.model.registerWafm':
            check('Authoring accepted the owned template registration', execution_result.get('result', {}).get('success') is True, execution_result.get('result'))
        if uri == 'ak.wwise.ui.window.create':
            import re
            value = execution_result.get('result', {}).get('windowID')
            check('Window creation returned an owned native identity', isinstance(value, str) and bool(re.fullmatch(r'\{[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}\}', value)), {'windowID': value})
    elif kind == 'authoring-layout-reset-observation':
        try:
            validation = validate_semantic_result(str(plan['uri']), execution_result.get('result'),
                version=str(plan['version']), authoring_ui_profile=True)
        except SemanticValidationError as exc:
            check('Layout reset returned its exact Authoring result contract', False, exc.as_dict())
        else:
            check('Layout reset returned its exact Authoring result contract', True, validation.as_dict())
        for subject, read_uri, read_args in [
                ('names', 'ak.wwise.ui.layout.getLayoutNames', {}),
                ('current', 'ak.wwise.ui.layout.getCurrentLayoutName', {}),
                *[('contents', 'ak.wwise.ui.layout.getLayout', {'name': name}) for name in plan['selected_names']]]:
            observed = read_call(read_uri, read_args, {})
            readbacks.append({'uri': read_uri, 'args': read_args, 'options': {}, 'result': observed})
            try:
                validate_layout_read_result(subject, observed)
                complete = (isinstance(observed.get('layouts'), list) if subject == 'names' else
                    isinstance(observed.get('name'), str) if subject == 'current' else
                    isinstance(observed.get('Layout'), Mapping))
                check('Post-reset ' + subject + ' observation is present', complete, {'uri': read_uri, 'args': read_args, 'result': observed})
            except ValueError as exc:
                check('Post-reset ' + subject + ' observation is valid', False, {'error': str(exc), 'result': observed})
        success_status = 'result_schema_checked'
        verification_strength = 'result_schema_only'
        business_state_verified = False
    elif kind == "authoring-layout-state":
        uri, version = plan.get('uri'), plan.get('version')
        if uri not in LAYOUT_MUTATION_URIS or not isinstance(version, str):
            raise OperationContractError('INVALID_PREVIEW', 'Layout verifier lacks its exact versioned operation')
        try:
            validation = validate_semantic_result(uri, execution_result.get('result'), version=version, authoring_ui_profile=True)
        except SemanticValidationError as exc:
            check('Layout mutation returned its exact result contract', False, exc.as_dict())
        else:
            check('Layout mutation returned its exact result contract', True, validation.as_dict())
        if uri == LAYOUT_SET_URI:
            registered = read_call('ak.wwise.ui.layout.getLayout', {'name': plan['expected_name']}, {})
            validate_layout_read_result('contents', registered)
            readbacks.append({'uri': 'ak.wwise.ui.layout.getLayout', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': registered})
            expected_layout = plan.get('expected_layout')
            check('Registered layout retains its declared name', isinstance(expected_layout, Mapping)
                and registered.get('Layout', {}).get('Name') == expected_layout.get('Layout', {}).get('Name'),
                {'expected_name': expected_layout.get('Layout', {}).get('Name') if isinstance(expected_layout, Mapping) else None,
                 'actual_name': registered.get('Layout', {}).get('Name')})
            if isinstance(expected_layout, Mapping) and set(expected_layout.get('Layout', {})) - {'Name'}:
                check('Registered layout retains every declared nested field and child order',
                    declared_layout_matches(expected_layout, registered),
                    {'mismatches': declared_layout_mismatches(expected_layout, registered),
                     'expected_layout_sha256': canonical_sha256(expected_layout),
                     'observed_layout_sha256': canonical_sha256(registered),
                     'comparison': 'all declared fields and exact child order; native default fields may be additional'})
        elif uri == LAYOUT_REMOVE_URI:
            try:
                absent = require_layout_absence(plan['expected_name'], read=read_call)
            except ValueError as exc:
                check('Temporary layout is absent after unregister', False, {'reason': str(exc)})
            else:
                readbacks.append(absent)
                check('Temporary layout is absent after unregister', True, absent)
        elif uri == LAYOUT_SPLITTER_URI:
            current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
            validate_layout_read_result('current', current)
            readbacks.append({'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current})
            scoped = current.get('name') == plan['expected_name']
            check('Splitter movement remains in the reviewed current layout', scoped, current)
            if scoped:
                instances_raw = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
                readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': instances_raw})
                view_identities = layout_view_identities(canonical_view_instances(instances_raw))
                check('Splitter movement preserves every existing view identity and type',
                    view_identities == plan['preserved_view_identities'],
                    {'before': plan['preserved_view_identities'], 'after': view_identities})
                layout = read_call('ak.wwise.ui.layout.getLayout', {'name': plan['expected_name']}, {})
                readbacks.append({'uri': 'ak.wwise.ui.layout.getLayout', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': layout})
                try:
                    observed = splitter_element_context(layout, plan['splitter_id'])
                    same_axis = observed['axis'] == plan['axis'] and observed['parent_id'] == plan['parent_id']
                    check('The exact splitter retains its reviewed parent and axis', same_axis, observed)
                    raw = read_call('ak.wwise.ui.layout.getElementRectangle', {'id': plan['splitter_id']}, {})
                    readbacks.append({'uri': 'ak.wwise.ui.layout.getElementRectangle', 'args': {'id': plan['splitter_id']}, 'options': {}, 'result': raw})
                    rectangle = require_layout_rectangle(raw)
                    before = require_layout_rectangle(plan['rectangle_before'])
                    movement_edges = ('left', 'right') if plan['axis'] == 'x' else ('top', 'bottom')
                    expected = {edge: value + (plan['pixel_delta'] if edge in movement_edges else 0)
                                for edge, value in before.items()}
                    check('Splitter moves by the exact signed pixel displacement without resizing or perpendicular drift',
                        same_axis and rectangle == expected,
                        {'axis': plan['axis'], 'pixel_delta': plan['pixel_delta'], 'before': before,
                         'expected': expected, 'actual': rectangle, 'automatic_replay': False})
                except ValueError as exc:
                    check('Exact splitter displacement is independently observed', False, {'reason': str(exc)})
        elif uri == LAYOUT_DOCK_URI:
            current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
            validate_layout_read_result('current', current)
            observed = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
            instances = canonical_view_instances(observed)
            readbacks.extend([
                {'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current},
                {'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': observed}])
            matches = [row for row in instances if _same_identity(row['viewID'], plan['view_id'])]
            scoped = current.get('name') == plan['expected_name']
            docked = len(matches) == 1 and matches[0]['viewName'] == plan['view_type'] and matches[0].get('viewIsDocked') is True
            check('Docked view remains in the reviewed current layout', scoped, current)
            view_identities = layout_view_identities(instances)
            check('Docking preserves every existing view identity and type',
                view_identities == plan['preserved_view_identities'],
                {'before': plan['preserved_view_identities'], 'after': view_identities})
            check('The exact discovered view is independently observed docked', docked, {'view_id': plan['view_id'], 'actual': matches})
            if scoped and docked:
                layout = read_call('ak.wwise.ui.layout.getLayout', {'name': plan['expected_name']}, {})
                readbacks.append({'uri': 'ak.wwise.ui.layout.getLayout', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': layout})
                try:
                    target = layout_element_observation(layout, plan['target_id'])
                    if target['kind'] != plan['target_kind']:
                        raise ValueError('The exact dock target changed its kind')
                    topology = docking_topology_proof(layout, view_id=plan['view_id'], target_id=plan['target_id'],
                        side=plan['dock_side'], previous_target_ids=plan['target_previous_ids'])
                    rectangles = {}
                    for role, identity in (('view', plan['view_id']), ('target', plan['target_id']), ('peer', topology['peer_id'])):
                        raw = read_call('ak.wwise.ui.layout.getElementRectangle', {'id': identity}, {})
                        readbacks.append({'uri': 'ak.wwise.ui.layout.getElementRectangle', 'args': {'id': identity}, 'options': {}, 'result': raw})
                        rectangles[role] = require_layout_rectangle(raw)
                    side_matches = docking_side_matches(rectangles['view'], rectangles['peer'], plan['dock_side'])
                    if topology['relationship'] == 'container_boundary':
                        view_rect, target_rect = rectangles['view'], rectangles['target']
                        side_matches = side_matches and (target_rect['left'] <= view_rect['left'] < view_rect['right'] <= target_rect['right']
                            and target_rect['top'] <= view_rect['top'] < view_rect['bottom'] <= target_rect['bottom'])
                    check('Docking matches the exact requested target and side', side_matches,
                        {'target_id': plan['target_id'], 'side': plan['dock_side'], 'rectangles': rectangles, 'topology': topology,
                         'unresolved_boundary': None if side_matches else 'requested side not proven; overlapping container topology requires native characterization'})
                except ValueError as exc:
                    check('Docking matches the exact requested target and side', False, {'reason': str(exc)})
        elif uri == LAYOUT_UNDOCK_URI:
            observed = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
            instances = canonical_view_instances(observed)
            readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': observed})
            matches = [row for row in instances if _same_identity(row['viewID'], plan['view_id'])]
            floating = len(matches) == 1 and matches[0]['viewName'] == plan['view_type'] and matches[0].get('viewIsDocked') is False
            check('The discovered view is independently observed floating', floating, {'view_id': plan['view_id'], 'actual': matches})
            if floating and plan.get('coordinates'):
                current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
                validate_layout_read_result('current', current)
                readbacks.append({'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current})
                in_scope = current.get('name') == plan['expected_name']
                check('Floating placement remains in the reviewed current layout', in_scope, current)
                if in_scope:
                    rectangle = read_call('ak.wwise.ui.layout.getElementRectangle', {'id': plan['view_id']}, {})
                    validate_layout_read_result('rectangle', rectangle)
                    readbacks.append({'uri': 'ak.wwise.ui.layout.getElementRectangle', 'args': {'id': plan['view_id']}, 'options': {}, 'result': rectangle})
                    for native, edge in (('posX', 'left'), ('posY', 'top')):
                        if native in plan['coordinates']:
                            check('Floating view ' + edge + ' matches its declared position', rectangle.get(edge) == plan['coordinates'][native],
                                {'expected': plan['coordinates'][native], 'actual': rectangle.get(edge)})
        elif uri == LAYOUT_CLOSE_URI:
            observed, pending = {}, True
            for poll in range(16):
                observed = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
                instances = canonical_view_instances(observed)
                pending = any(_same_identity(row['viewID'], plan['view_id']) for row in instances)
                readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'poll': poll + 1,
                    'result_sha256': canonical_sha256(observed), 'view_present': pending})
                if not pending:
                    break
                if poll < 15:
                    time.sleep(0.2)
            readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']},
                'options': {}, 'result': observed})
            check('Closed view disappears from independently read layout instances', not pending,
                {'view_id': plan['view_id'], 'pending_async_close': pending, 'polls': poll + 1})
        elif uri == LAYOUT_GET_OR_CREATE_URI:
            result = execution_result.get('result')
            view_id = result.get('id') if isinstance(result, Mapping) else None
            valid_id = isinstance(view_id, str) and _PLUGIN_GUID.fullmatch(view_id) is not None
            check('View result includes its exact native GUID', valid_id, {'id': view_id})
            if valid_id:
                current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
                validate_layout_read_result('current', current)
                current_scope_matches = current.get('name') == plan['expected_name']
                readbacks.append({'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current})
                check('Created or reused view remains in the reviewed current layout', current_scope_matches,
                    {'expected': plan['expected_name'], 'actual': current.get('name')})
                observed = read_call('ak.wwise.ui.layout.getViewInstances', {'name': plan['expected_name']}, {})
                instances = canonical_view_instances(observed)
                readbacks.append({'uri': 'ak.wwise.ui.layout.getViewInstances', 'args': {'name': plan['expected_name']}, 'options': {}, 'result': observed})
                matches = [row for row in instances if _same_identity(row['viewID'], view_id)]
                check('Returned view exists with the requested live type', len(matches) == 1 and matches[0]['viewName'] == plan['view_type'],
                    {'expected_type': plan['view_type'], 'id': view_id, 'actual': matches})
                existing = plan.get('existing_view_ids', [])
                if existing:
                    check('Existing view is reused', any(_same_identity(item, view_id) for item in existing),
                        {'existing_ids': existing, 'returned_id': view_id})
                elif plan.get('coordinates') and current_scope_matches:
                    rectangle = read_call('ak.wwise.ui.layout.getElementRectangle', {'id': view_id}, {})
                    validate_layout_read_result('rectangle', rectangle)
                    readbacks.append({'uri': 'ak.wwise.ui.layout.getElementRectangle', 'args': {'id': view_id}, 'options': {}, 'result': rectangle})
                    for native, edge in (('posX', 'left'), ('posY', 'top')):
                        if native in plan['coordinates']:
                            check('New view initial ' + edge + ' matches its declared coordinate', rectangle.get(edge) == plan['coordinates'][native],
                                {'expected': plan['coordinates'][native], 'actual': rectangle.get(edge), 'rectangle': rectangle})
        else:
            current = read_call('ak.wwise.ui.layout.getCurrentLayoutName', {}, {})
            validate_layout_read_result('current', current)
            readbacks.append({'uri': 'ak.wwise.ui.layout.getCurrentLayoutName', 'args': {}, 'options': {}, 'result': current})
            check('Current layout matches the requested business layout', current.get('name') == plan.get('expected_name'),
                {'expected': plan.get('expected_name'), 'actual': current.get('name')})
    elif kind == "project-setting-state":
        uri = plan.get("uri")
        version = plan.get("version")
        object_id = plan.get("object_id")
        if (
            uri
            not in {
                "ak.wwise.core.sound.setActiveSource",
                "ak.wwise.core.gameParameter.setRange",
            }
            or not isinstance(version, str)
            or not _valid_object_id(object_id)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Project-setting verification lacks its exact URI, version, or object GUID.",
            )
        check_result_schema(str(uri), version)
        if uri == "ak.wwise.core.sound.setActiveSource":
            expected_source = plan.get("expected_active_source_id")
            platform = plan.get("platform")
            if not _valid_object_id(expected_source) or (
                platform is not None and not isinstance(platform, str)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Active-source verification lacks its exact source or platform.",
                )
            source_guard = prepared.get("pre_state", {}).get("active_source_plugin_binding")
            if source_guard is not None:
                def source_read(uri, args, options):
                    result = read_call(uri, args, options)
                    readbacks.append({"uri": uri, "args": dict(args), "options": dict(options), "result": result})
                    return result
                try:
                    current, source_rows = _observe_active_source_plugin_binding(object_id, expected_source,
                        read=source_read, platform=platform, include_active=True)
                    rows = [row for row in source_rows if _same_identity(row.get("id"), object_id)]
                except OperationContractError as exc:
                    current, rows = None, []
                    check("Source plugin binding remains valid", False, exc.as_dict())
                check("Source plugin class and direct parent match the immutable Preview", current == source_guard,
                    {"expected": source_guard, "actual": current})
            else:
                rows = read_object(
                    object_id=object_id,
                    fields=("id", "name", "type", "path", "activeSource"),
                    platform=platform,
                )
            check(
                "active-source target resolves exactly once",
                len(rows) == 1,
                rows,
            )
            if len(rows) == 1:
                actual_source = _reference_identity(
                    _field_value(rows[0], "activeSource")
                )
                check(
                    "Sound active source matches the requested source",
                    _same_identity(actual_source, expected_source),
                    {
                        "expected": expected_source,
                        "actual": actual_source,
                        "platform": platform,
                    },
                )
        else:
            expected_minimum = plan.get("expected_minimum")
            expected_maximum = plan.get("expected_maximum")
            if not isinstance(expected_minimum, (int, float)) or not isinstance(
                expected_maximum, (int, float)
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Game Parameter range verification lacks its exact numeric bounds.",
                )
            rows = read_object(
                object_id=object_id,
                fields=("id", "name", "type", "path", "@Min", "@Max"),
            )
            check(
                "Game Parameter target resolves exactly once",
                len(rows) == 1,
                rows,
            )
            if len(rows) == 1:
                actual_minimum = _field_value(rows[0], "@Min")
                actual_maximum = _field_value(rows[0], "@Max")
                check(
                    "Game Parameter minimum matches exactly",
                    isinstance(actual_minimum, (int, float))
                    and not isinstance(actual_minimum, bool)
                    and float(actual_minimum) == float(expected_minimum),
                    {"expected": expected_minimum, "actual": actual_minimum},
                )
                check(
                    "Game Parameter maximum matches exactly",
                    isinstance(actual_maximum, (int, float))
                    and not isinstance(actual_maximum, bool)
                    and float(actual_maximum) == float(expected_maximum),
                    {"expected": expected_maximum, "actual": actual_maximum},
                )
    elif kind == "remote-connection-state":
        uri = plan.get("uri")
        version = plan.get("version")
        expected_connected = plan.get("expected_connected")
        if (
            uri not in {REMOTE_CONNECT_URI, REMOTE_DISCONNECT_URI}
            or not isinstance(version, str)
            or not isinstance(expected_connected, bool)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Remote connection verification lacks a valid uri/version/postcondition.",
            )
        check_result_schema(str(uri), version)
        status = verified_readback(REMOTE_GET_CONNECTION_STATUS_URI, {}, version=version)
        actual_connected = status.get("isConnected")
        check(
            "remote connection state matches the requested postcondition",
            isinstance(actual_connected, bool) and actual_connected is expected_connected,
            {"expected": expected_connected, "actual": actual_connected, "status": status.get("status")},
        )
        if expected_connected:
            from .remote_transition import DISCOVERY_URI, needs_remote_discovery, observe_remote_target
            target = plan.get("expected_target")
            if not isinstance(target, Mapping) or not isinstance(target.get("host"), str):
                raise OperationContractError("INVALID_PREVIEW", "Remote verification lacks the exact requested target.")
            discovery = (verified_readback(DISCOVERY_URI, {}, version=version)
                if actual_connected is True and isinstance(status.get("console"), Mapping) and needs_remote_discovery(target) else None)
            observation = observe_remote_target(target, status, discovery=discovery)
            readbacks.append({"kind": "remote-target-observation", **observation})
            for observed_check in observation["checks"]:
                check(f"remote target {observed_check['field']} matches the requested identity", observed_check["passed"], observed_check)
            if observation["unresolved"]:
                business_state_verified = False
                success_status = "result_schema_checked"
                verification_strength = "partial_remote_target_observation"
    elif kind == "log-channel-effect":
        from .runtime_log_effects import channel_snapshot, compare_channel
        uri, version = plan.get("uri"), plan.get("version")
        before = (pre_state or {}).get("log_channel_before")
        if uri not in {LOG_ADD_ITEM_URI, LOG_CLEAR_URI} or version not in {"2023.1", "2024.1", "2025.1"} or not isinstance(before, Mapping) or before.get("outcome") != "complete" or type(plan.get("console")) is not bool:
            raise OperationContractError("INVALID_PREVIEW", "Log effect verification lacks its bounded channel prestate and host.")
        business_state_verified = False
        verification_strength = "bounded_log_channel_observation"
        check_result_schema(uri, version)
        if all(item["passed"] for item in assertions) and plan['console'] and plan.get('native_observation_support', {}).get('state') == 'supported' and uri == LOG_ADD_ITEM_URI:
            from .runtime_log_observer import event_observation
            verification_strength = 'bounded_execute_time_log_event'
            try:
                observation = event_observation(execution_result, plan)
            except (ValueError, SemanticValidationError):
                check('Execute-time log event matches its pinned publish schema', False, {})
                observation = {'outcome': 'malformed_event', 'effect_observed': False}
            check('Execute-time log observer integrity and unsubscribe succeeded',
                observation['outcome'] not in {'console_event_cleanup_failed', 'malformed_event',
                    'overflow', 'invalid_event_ingress', 'console_event_mismatch'},
                {'outcome': observation['outcome']})
            readbacks.append({'kind': 'log-channel-observation', **observation})
            business_state_verified = observation['effect_observed']
            if not business_state_verified:
                success_status = 'result_schema_checked'
        elif all(item["passed"] for item in assertions):
            try:
                after = channel_snapshot(read_call(LOG_GET_URI, {"channel": plan["channel"]}, {}), version=version)
            except OperationContractError:
                raise
            except (ValueError, SemanticValidationError) as exc:
                check("Log channel readback matches its pinned schema", False, {"outcome": "malformed"})
                readbacks.append({"kind": "log-channel-observation", "outcome": "malformed", "effect_observed": False})
            else:
                observation = compare_channel(plan, before, after)
                readbacks.append({"kind": "log-channel-observation", **observation, "post_channel": after})
                business_state_verified = observation["effect_observed"]
                if not business_state_verified:
                    success_status = "result_schema_checked"
    elif kind == "profiler-user-cursor":
        uri, version = plan.get("uri"), plan.get("version")
        if uri not in {PROFILER_MOVE_CURSOR_URI, PROFILER_SET_CURSOR_TIME_URI} or version != "2025.1":
            raise OperationContractError("INVALID_PREVIEW", "Profiler cursor verification lacks its matching URI/version.")
        business_state_verified = False
        verification_strength = "independent_profiler_user_cursor_observation"
        check_result_schema(uri, version)
        returned_time = _execution_payload(execution_result).get("return")
        valid_time = type(returned_time) is int and returned_time >= -1
        check("Profiler control returned an available time or the unavailable sentinel", valid_time,
            {"returned_time_ms": returned_time})
        if valid_time and all(item["passed"] for item in assertions):
            # One independent observation only. Native snapping, endpoints and
            # concurrent cursor changes do not imply the requested time survives.
            observed = verified_readback(PROFILER_GET_CURSOR_TIME_URI, {"cursor": "user"}, version=version)
            observed_time = observed.get("return")
            valid_observed_time = type(observed_time) is int and observed_time >= -1
            check("Profiler user-cursor read returned an available time or the unavailable sentinel", valid_observed_time,
                {"observed_time_ms": observed_time})
            observation = {"kind": "profiler-user-cursor-observation", "returned_time_ms": returned_time,
                "observed_time_ms": observed_time, "capture_data_verified": False,
                "outcome": "malformed"}
            if valid_observed_time and all(item["passed"] for item in assertions):
                if returned_time == -1 or observed_time == -1:
                    success_status = "result_schema_checked"
                    observation["outcome"] = "unavailable"
                else:
                    matches = returned_time == observed_time
                    observation["outcome"] = "matched" if matches else "changed"
                    check("Independent user-cursor time matches the control's returned snapped time", matches,
                        {"returned_time_ms": returned_time, "observed_time_ms": observed_time})
                    business_state_verified = matches and all(item["passed"] for item in assertions)
            readbacks.append(observation)
    elif kind == "transport-action-state":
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
    elif kind == "transport-created":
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
    elif kind == "transport-destroyed":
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
    elif kind == "soundbank-artifact-exact":
        source_operation = plan.get("source_operation")
        version = plan.get("version")
        uri = plan.get("uri")
        closed_plan = plan.get("plan")
        before_snapshots = plan.get("artifact_snapshots")
        expected_uri = {
            "soundbank.generate": "ak.wwise.core.soundbank.generate",
            "soundbank.convertExternalSources": "ak.wwise.core.soundbank.convertExternalSources",
        }.get(source_operation)
        if (
            source_operation not in {"soundbank.generate", "soundbank.convertExternalSources"}
            or source_operation != operation
            or uri != expected_uri
            or version not in SUPPORTED_WWISE_VERSION_KEYS
            or not isinstance(closed_plan, Mapping)
            or not isinstance(before_snapshots, list)
            or not all(isinstance(item, Mapping) for item in before_snapshots)
        ):
            raise OperationContractError("INVALID_PREVIEW", "Closed SoundBank artifact verification plan is malformed.")
        check_result_schema(str(uri), str(version))
        payload = _execution_payload(execution_result)
        for proof_index, proof in enumerate(_soundbank_input_file_proofs(closed_plan, include_project=True)):
            try:
                actual_proof = verify_soundbank_file_proof(proof, field=f"soundbank.input_proof[{proof_index}]")
            except SoundBankContractError as exc:
                check(f"SoundBank input file proof {proof_index} is unchanged after execution", False, exc.as_dict())
            else:
                check(
                    f"SoundBank input file proof {proof_index} is unchanged after execution",
                    True,
                    {"expected": dict(proof), "actual": actual_proof},
                )
        if source_operation == "soundbank.generate":
            logs = payload.get("logs", [])
            log_rows = [dict(row) for row in logs if isinstance(row, Mapping)] if isinstance(logs, list) else []
            check(
                "SoundBank generation logs have a structured array shape when present",
                isinstance(logs, list) and len(log_rows) == len(logs),
                logs,
            )
            error_logs = [row for row in log_rows if _log_entry_is_error(row)]
            check("SoundBank generation log contains no error", not error_logs, error_logs)
            error_text = payload.get("error")
            check(
                "SoundBank generation first-error field is absent or empty",
                error_text is None or error_text == "",
                {"error": error_text},
            )

        after_snapshots: list[dict[str, Any]] = []
        for index, before in enumerate(before_snapshots):
            root = before.get("root")
            io_root = before.get("io_root")
            if not isinstance(root, str) or not isinstance(io_root, str):
                raise OperationContractError("INVALID_PREVIEW", "SoundBank artifact snapshot lacks root/io_root.")
            try:
                after = capture_artifact_tree(root, io_root=io_root)
            except SoundBankContractError as exc:
                check(f"SoundBank artifact tree {index} can be captured after execution", False, exc.as_dict())
                after_snapshots.append(
                    {
                        "root": root,
                        "resolved_root": before.get("resolved_root", root),
                        "io_root": io_root,
                        "files": [],
                        "capture_error": exc.as_dict(),
                    }
                )
                continue
            after_snapshots.append(after)
            try:
                delta = compare_artifact_trees(before, after, require_expected_change=False)
            except SoundBankContractError as exc:
                check(f"SoundBank artifact tree {index} delta is valid", False, exc.as_dict())
            else:
                check(
                    f"SoundBank artifact tree {index} changed or remained structurally valid",
                    bool(delta.get("verified")),
                    delta,
                )
        check(
            "every reviewed SoundBank artifact root was captured after execution",
            len(after_snapshots) == len(before_snapshots)
            and all("capture_error" not in item for item in after_snapshots),
            {
                "expected": len(before_snapshots),
                "actual": len(after_snapshots),
                "capture_errors": [item.get("capture_error") for item in after_snapshots if "capture_error" in item],
            },
        )

        if source_operation == "soundbank.generate" and not closed_plan.get("oracle", {}).get("business_state_requires_artifacts"):
            success_status = "result_schema_checked"
            verification_strength = "result_schema_and_diagnostics_only"
            business_state_verified = False
            check("generation has a result-only boundary without verified artifact or bank-data delivery", True,
                {"boundary": closed_plan.get("oracle", {}).get("verification_boundary")})
        elif source_operation == "soundbank.generate":
            artifact_plan = closed_plan.get("artifact_plan")
            platforms = artifact_plan.get("platforms") if isinstance(artifact_plan, Mapping) else None
            if not isinstance(platforms, list):
                raise OperationContractError("INVALID_PREVIEW", "SoundBank generation artifact oracle is malformed.")
            for platform_index, platform in enumerate(platforms):
                if not isinstance(platform, Mapping):
                    raise OperationContractError("INVALID_PREVIEW", "SoundBank generation platform oracle is malformed.")
                banks = platform.get("expected_user_soundbanks")
                if not isinstance(banks, list):
                    raise OperationContractError("INVALID_PREVIEW", "SoundBank generation Bank oracle is malformed.")
                for bank_index, bank in enumerate(banks):
                    expected_artifacts = bank.get("expected_artifacts") if isinstance(bank, Mapping) else None
                    if (
                        not isinstance(bank, Mapping)
                        or bank.get("artifact_expectation") not in {"nonlocalized", "localized", "mixed"}
                        or not isinstance(expected_artifacts, list)
                        or not expected_artifacts
                    ):
                        raise OperationContractError("INVALID_PREVIEW", "SoundBank generation exact artifact oracle is malformed.")
                    for artifact_index, artifact in enumerate(expected_artifacts):
                        if (
                            not isinstance(artifact, Mapping)
                            or artifact.get("kind") not in {"nonlocalized", "localized"}
                            or not isinstance(artifact.get("path"), str)
                            or (
                                artifact.get("kind") == "localized"
                                and not isinstance(artifact.get("language"), str)
                            )
                            or (
                                artifact.get("kind") == "nonlocalized"
                                and artifact.get("language") is not None
                            )
                        ):
                            raise OperationContractError(
                                "INVALID_PREVIEW",
                                "A SoundBank generation exact artifact row is malformed.",
                            )
                        evidence = _artifact_candidate_evidence(
                            artifact["path"],
                            before_snapshots,
                            after_snapshots,
                        )
                        check(
                            f"requested SoundBank artifact {platform_index}:{bank_index}:{artifact_index} was created or modified and is non-empty",
                            evidence.get("after_nonempty") is True
                            and evidence.get("created_or_modified") is True,
                            {
                                "bank": bank.get("name"),
                                "platform": platform.get("name"),
                                "expectation": bank.get("artifact_expectation"),
                                "artifact": dict(artifact),
                                "evidence": evidence,
                            },
                        )
        else:
            raw_requests = closed_plan.get("requests")
            if not isinstance(raw_requests, list):
                raise OperationContractError("INVALID_PREVIEW", "External Sources output oracle is malformed.")
            allowed_by_root: dict[str, set[str]] = {}
            for request_index, raw_request in enumerate(raw_requests):
                if not isinstance(raw_request, Mapping):
                    raise OperationContractError("INVALID_PREVIEW", "External Sources request oracle is malformed.")
                output_root = raw_request.get("output_root")
                outputs = raw_request.get("expected_outputs")
                if not isinstance(output_root, str) or not isinstance(outputs, list):
                    raise OperationContractError("INVALID_PREVIEW", "External Sources output rows are malformed.")
                allowed = allowed_by_root.setdefault(str(Path(output_root).resolve(strict=False)), {"Wwise.dat"})
                for output_index, raw_output in enumerate(outputs):
                    if not isinstance(raw_output, Mapping):
                        raise OperationContractError("INVALID_PREVIEW", "External Sources expected output is malformed.")
                    absolute_path = raw_output.get("absolute_path")
                    relative_path = raw_output.get("relative_path")
                    evidence = _artifact_candidate_evidence(absolute_path, before_snapshots, after_snapshots)
                    check(
                        f"External Sources output {request_index}:{output_index} was created or modified and is non-empty",
                        evidence.get("after_nonempty") is True and evidence.get("created_or_modified") is True,
                        evidence,
                    )
                    if isinstance(relative_path, str):
                        allowed.add(relative_path)
            for before, after in zip(before_snapshots, after_snapshots, strict=False):
                root = str(Path(str(before.get("root"))).resolve(strict=False))
                allowed = sorted(allowed_by_root.get(root, {"Wwise.dat"}))
                try:
                    delta = compare_artifact_trees(
                        before,
                        after,
                        allowed_relative_paths=allowed,
                        require_expected_change=False,
                        enforce_no_unexpected_changes=True,
                    )
                except SoundBankContractError as exc:
                    check(f"External Sources output tree {root} delta is closed", False, exc.as_dict())
                else:
                    check(
                        f"External Sources output tree {root} changed only at reviewed paths",
                        bool(delta.get("verified")),
                        delta,
                    )
    elif kind == "soundbank-definition-exact":
        source_operation = plan.get("source_operation")
        version = plan.get("version")
        uri = plan.get("uri")
        oracle = plan.get("definition_oracle")
        closed_plan = plan.get("plan")
        if (
            source_operation != "soundbank.processDefinitionFiles"
            or operation != source_operation
            or uri != "ak.wwise.core.soundbank.processDefinitionFiles"
            or version not in {"2022.1", "2023.1", "2024.1", "2025.1"}
            or not isinstance(oracle, Mapping)
            or not isinstance(closed_plan, Mapping)
        ):
            raise OperationContractError("INVALID_PREVIEW", "Closed Definition verification plan is malformed.")
        check_result_schema(str(uri), str(version))
        for proof_index, proof in enumerate(_soundbank_input_file_proofs(closed_plan, include_project=False)):
            try:
                actual_proof = verify_soundbank_file_proof(proof, field=f"definition.input_proof[{proof_index}]")
            except SoundBankContractError as exc:
                check(f"Definition input file proof {proof_index} is unchanged after execution", False, exc.as_dict())
            else:
                check(
                    f"Definition input file proof {proof_index} is unchanged after execution",
                    True,
                    {"expected": dict(proof), "actual": actual_proof},
                )
        raw_banks = oracle.get("banks")
        if not isinstance(raw_banks, list) or not raw_banks:
            raise OperationContractError("INVALID_PREVIEW", "Closed Definition verification lacks target banks.")
        for index, raw_bank in enumerate(raw_banks):
            if not isinstance(raw_bank, Mapping) or not isinstance(raw_bank.get("name"), str):
                raise OperationContractError("INVALID_PREVIEW", "Closed Definition target Bank is malformed.")
            if raw_bank.get("expected_inclusions") is None:
                success_status = "result_schema_checked"
                verification_strength = "result_schema_only"
                business_state_verified = False
                check(f"Definition target SoundBank {index} has an explicit result-only boundary", True,
                    {"name": raw_bank["name"], "reasons": raw_bank.get("verification_boundary_reasons")})
                continue
            name = str(raw_bank["name"])
            query = f"from type SoundBank where name = {json.dumps(name, ensure_ascii=False)} take 2"
            args = {"waql": query}
            options = {"return": list(IDENTITY_RETURN_FIELDS)}
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "Definition target SoundBank readback must be an object.")
            rows = _rows(result)
            readbacks.append({"uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
            check(f"Definition target SoundBank {index} resolves exactly once", len(rows) == 1, {"name": name, "rows": rows})
            if len(rows) != 1:
                continue
            bank_id = rows[0].get("id")
            check(f"Definition target SoundBank {index} returned a canonical GUID", _valid_object_id(bank_id), bank_id)
            preexisting_id = raw_bank.get("preexisting_id")
            if preexisting_id is not None:
                check(
                    f"Definition target SoundBank {index} preserved its existing GUID",
                    _same_identity(bank_id, preexisting_id),
                    {"expected": preexisting_id, "actual": bank_id},
                )
            if not _valid_object_id(bank_id):
                continue
            inclusion_result = read_call(SOUNDBANK_GET_INCLUSIONS_URI, {"soundbank": bank_id}, {})
            if not isinstance(inclusion_result, Mapping):
                raise OperationContractError("INVALID_READBACK", "Definition getInclusions readback must be an object.")
            readbacks.append(
                {
                    "uri": SOUNDBANK_GET_INCLUSIONS_URI,
                    "args": {"soundbank": bank_id},
                    "options": {},
                    "result": dict(inclusion_result),
                }
            )
            actual = _inclusion_rows(_inclusion_map(inclusion_result))
            expected = raw_bank.get("expected_inclusions")
            check(
                f"Definition target SoundBank {index} has the exact inclusion set",
                actual == expected,
                {"expected": expected, "actual": actual},
            )
        control = oracle.get("control")
        if isinstance(control, Mapping):
            control_id = control.get("id")
            result = read_call(SOUNDBANK_GET_INCLUSIONS_URI, {"soundbank": control_id}, {})
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "Control SoundBank getInclusions readback must be an object.")
            readbacks.append(
                {
                    "uri": SOUNDBANK_GET_INCLUSIONS_URI,
                    "args": {"soundbank": control_id},
                    "options": {},
                    "result": dict(result),
                }
            )
            actual = _inclusion_rows(_inclusion_map(result))
            expected = control.get("inclusions")
            check("unrelated control SoundBank inclusions are unchanged", actual == expected, {"expected": expected, "actual": actual})
    elif kind == "object-plugin-created":
        return operation_plugin_creation.verify(
            operation=operation, plan=plan, execution_result=execution_result, check=check,
            check_result_schema=check_result_schema, read_object=read_object,
            read_direct_children=read_direct_children, read_call=read_call,
            assertions=assertions, readbacks=readbacks,
        )
    elif kind in {"object-create-graph", "object-set-batch"}:
        return operation_graph_verification.verify(
            operation=operation, kind=kind, plan=plan, pre_state=pre_state, prepared=prepared,
            execution_result=execution_result, read_call=read_call, assertions=assertions,
            readbacks=readbacks, check=check, check_result_schema=check_result_schema,
            read_object=read_object, read_direct_children=read_direct_children,
            deferred_render_chains=deferred_render_chains, render_association=render_association,
            field_platform_read=field_platform_read, compound_path_context=compound_path_context,
            compound_phase_path_context=compound_phase_path_context,
            compound_created_children=compound_created_children,
        )
    # Compatibility for already-persisted legacy previews only. Current public
    # object.create producers emit object-create-graph.
    elif kind == "created-guid-present":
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
    elif kind == "guid-absent":
        operation_delete.verify(plan=plan, read_object=read_object, check=check)
    elif kind in {"copied-guid-under-parent", "moved-guid-under-parent"}:
        return operation_transfer.verify(
            kind=kind, plan=plan, operation=operation, pre_state=pre_state,
            execution_result=execution_result, check=check, read_object=read_object,
            read_call=read_call, assertions=assertions, readbacks=readbacks,
        )
    elif kind == "same-guid-renamed":
        operation_object_text.verify_name(plan=plan, pre_state=pre_state, check=check, read_object=read_object)
    elif kind == "history-result-schema-only":
        from .edit_history_business import resolved_prepared_history
        try:
            resolved_prepared_history(prepared, history_resolver)
        except ValueError as exc:
            check("latest-history reference retains its owning context", False, {"error": str(exc)})
        check_result_schema(str(plan["uri"]), str(plan["version"]))
        success_status = "result_schema_checked"
        verification_strength = "result_schema_only"
        business_state_verified = False
    elif kind == "history-scoped-effect":
        check_result_schema(str(plan["uri"]), str(plan["version"]))
        from .edit_history_business import observe_history_state, resolved_prepared_history
        try:
            history_binding = resolved_prepared_history(prepared, history_resolver)
            history_observation = observe_history_state(history_binding, after_action=True, read=read_call)
            readbacks.extend(history_observation["readbacks"])
            check("latest project history action matches the owned scoped state expectation", history_observation["matches"], history_observation)
        except ValueError as exc:
            readbacks.extend(getattr(exc, "readbacks", []))
            check("latest project history action has complete scoped readback", False,
                  {"error": str(exc), "stack_head_observed": False})
        verification_strength = "scoped_history_effect_readback"
    elif kind == "same-guid-notes":
        operation_object_text.verify_notes(plan=plan, check=check, read_object=read_object)
    elif kind == "same-guid-property":
        operation_object_fields.verify_property(plan=plan, read_object=read_object, check=check)
    elif kind == "same-guid-reference":
        terminal = operation_object_fields.verify_reference(
            plan=plan, operation=operation, pre_state=pre_state, read_object=read_object,
            check=check, clear_field=clear_field, assertions=assertions, readbacks=readbacks,
        )
        if terminal is not None:
            return terminal
    elif kind == "ui-capture-screen-result":
        success_status = "result_schema_checked"
        verification_strength = "result_schema_only"
        business_state_verified = False
        version = plan.get("version")
        max_chars = plan.get("max_base64_chars")
        if (
            not isinstance(version, str)
            or isinstance(max_chars, bool)
            or not isinstance(max_chars, int)
            or max_chars < 1
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "UI capture verification plan is malformed.",
            )
        check_result_schema("ak.wwise.ui.captureScreen", version)
        payload = _execution_payload(execution_result)
        content_type = payload.get("contentType")
        encoded = payload.get("contentBase64")
        check(
            "screen capture reports an image content type",
            isinstance(content_type, str) and content_type.startswith("image/"),
            {"content_type": content_type},
        )
        encoded_is_bounded = (
            isinstance(encoded, str)
            and bool(encoded)
            and len(encoded) <= max_chars
        )
        check(
            "screen capture base64 is present and bounded",
            encoded_is_bounded,
            {
                "encoded_length": len(encoded) if isinstance(encoded, str) else None,
                "limit": max_chars,
            },
        )
        decoded_length: int | None = None
        valid_base64 = False
        if encoded_is_bounded:
            try:
                decoded = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                pass
            else:
                decoded_length = len(decoded)
                valid_base64 = decoded_length > 0
        check(
            "screen capture content is valid non-empty base64",
            valid_base64,
            {"decoded_length": decoded_length},
        )
    elif kind == "object-linked-state":
        operation_platform_link.verify(
            plan=plan, check_result_schema=check_result_schema,
            verified_readback=verified_readback, check=check,
        )
    elif kind == "object-rtpc-state":
        operation_rtpc.verify(
            plan=plan, check_result_schema=check_result_schema, read_call=read_call,
            readbacks=readbacks, check=check,
        )
    elif kind == "closed-audio-import":
        source_operation = plan.get("source_operation")
        version = plan.get("version")
        uri = plan.get("uri")
        import_operation = plan.get("import_operation")
        result_contract = plan.get("result_contract")
        native_directive_boundaries = plan.get("native_directive_boundaries", [])
        expected_uri = (
            {
                "audio.import": "ak.wwise.core.audio.import",
                "audio.importTabDelimited": "ak.wwise.core.audio.importTabDelimited",
            }.get(source_operation)
            if isinstance(source_operation, str)
            else None
        )
        if (
            not isinstance(source_operation, str)
            or source_operation not in {"audio.import", "audio.importTabDelimited"}
            or operation != source_operation
            or uri != expected_uri
            or not isinstance(version, str)
            or version not in SUPPORTED_WWISE_VERSION_KEYS
            or not isinstance(import_operation, str)
            or import_operation not in {"createNew", "useExisting", "replaceExisting"}
            or plan.get("error_log_is_failure") is not True
            or not isinstance(native_directive_boundaries, list)
            or not all(
                boundary
                in {
                    "decision_path_sequence_not_read_back",
                    "dialogue_event_result_and_target_verified_side_effect_not_fully_reconstructed",
                    "switch_assignment_result_and_target_verified_side_effect_not_fully_reconstructed",
                }
                for boundary in native_directive_boundaries
            )
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio import verification metadata is malformed or inconsistent.",
            )
        expected_result_contract = (
            "required_log_files_objects"
            if source_operation == "audio.import" and version in {"2023.1", "2024.1", "2025.1"}
            else "objects_only"
        )
        if result_contract != expected_result_contract:
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio import result contract does not match its URI and version.",
                details={
                    "source_operation": source_operation,
                    "version": version,
                    "expected": expected_result_contract,
                    "actual": result_contract,
                },
                )
        if native_directive_boundaries:
            success_status = "result_schema_checked"
            verification_strength = "operation_specific_readback_with_explicit_native_directive_boundary"
            business_state_verified = False

        check_result_schema(str(uri), str(version))
        payload = _execution_payload(execution_result)
        expected_result_keys = (
            {"log", "files", "objects"}
            if expected_result_contract == "required_log_files_objects"
            else {"objects"}
        )
        objects_value = payload.get("objects")
        object_rows = (
            [dict(row) for row in objects_value if isinstance(row, Mapping)]
            if isinstance(objects_value, list)
            else []
        )
        shape_ok = (
            set(payload) == expected_result_keys
            and isinstance(objects_value, list)
            and len(object_rows) == len(objects_value)
        )
        log_rows: list[dict[str, Any]] = []
        result_files: list[str] = []
        if expected_result_contract == "required_log_files_objects":
            log_value = payload.get("log")
            files_value = payload.get("files")
            log_rows = (
                [dict(row) for row in log_value if isinstance(row, Mapping)]
                if isinstance(log_value, list)
                else []
            )
            result_files = [item for item in files_value if isinstance(item, str)] if isinstance(files_value, list) else []
            shape_ok = (
                shape_ok
                and isinstance(log_value, list)
                and len(log_rows) == len(log_value)
                and isinstance(files_value, list)
                and len(result_files) == len(files_value)
            )
        check(
            "closed import result has the exact versioned shape",
            shape_ok,
            {
                "source_operation": source_operation,
                "version": version,
                "expected_keys": sorted(expected_result_keys),
                "actual_keys": sorted(str(key) for key in payload),
            },
        )
        if expected_result_contract == "required_log_files_objects":
            well_formed_logs = all(_audio_import_log_entry_is_well_formed(row) for row in log_rows)
            check("closed import log entries are well formed", well_formed_logs, log_rows)
            error_logs = [row for row in log_rows if _log_entry_is_error(row)]
            check("closed import log contains no error", not error_logs, error_logs)

        raw_targets = plan.get("targets")
        if (
            not isinstance(raw_targets, list)
            or not raw_targets
            or not all(isinstance(row, Mapping) for row in raw_targets)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio import verification targets are malformed or empty.",
            )
        targets = [dict(row) for row in raw_targets]
        if isinstance(plan.get("owner_only_language_inventory"), Mapping):
            actual_languages = _read_import_language_inventory(version, read=read_call)
            check("owner-only TSV preserves the live Project language inventory",
                  actual_languages == plan["owner_only_language_inventory"],
                  {"expected": plan["owner_only_language_inventory"], "actual": actual_languages})
        originals_context = plan.get("originals_context")
        media_present = any(
            target.get("media_expected") is True
            or (
                target.get("media_expected") is None
                and isinstance(target.get("source_file"), Mapping)
            )
            for target in targets
        )
        if media_present:
            originals_root: str | None = _import_originals_root_from_context(
                originals_context,
                version=version,
            )
        else:
            if originals_context is not None:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A structure-only import must not bind an Originals filesystem context.",
                )
            originals_root = None
        raw_allowed_result_paths = plan.get("allowed_result_paths")
        if (
            not isinstance(raw_allowed_result_paths, list)
            or not raw_allowed_result_paths
            or not all(isinstance(path, str) and path.startswith("\\") for path in raw_allowed_result_paths)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio import result-path allowlist is malformed or empty.",
            )
        allowed_result_paths = {path.casefold() for path in raw_allowed_result_paths}
        target_paths: list[str] = []
        expected_source_paths: list[str] = []
        expected_target_types: dict[str, str] = {}
        event_paths: list[str] = []
        event_action_fields = _IMPORT_EVENT_ACTION_FIELDS_BY_VERSION.get(version)
        event_action_types = _IMPORT_EVENT_ACTION_TYPES_BY_VERSION.get(version)
        if not isinstance(event_action_fields, tuple) or not isinstance(event_action_types, Mapping):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio import Event verification lacks a versioned readback contract.",
                details={"version": version},
            )
        for target in targets:
            target_path = target.get("canonical_target_path")
            source_proof = target.get("source_file")
            media_expected = target.get("media_expected")
            if media_expected is None:
                # Backward-compatible interpretation for sealed v1 previews
                # produced before structure-only rows were introduced.
                media_expected = isinstance(source_proof, Mapping)
            source_kind = (
                source_proof.get("kind", "regular_file")
                if isinstance(source_proof, Mapping)
                else None
            )
            pre_state_rows = target.get("pre_state_rows")
            expected_source_path = target.get(
                "expected_audio_file_source_result_path"
            )
            notes_destination = target.get("requested_notes_destination")
            if (
                not isinstance(target_path, str)
                or not target_path.startswith("\\")
                or not isinstance(media_expected, bool)
                or (
                    media_expected
                    and (
                        not isinstance(source_proof, Mapping)
                        or source_kind not in {"regular_file", "inline_base64"}
                        or not isinstance(source_proof.get("sha256"), str)
                    )
                )
                or (not media_expected and source_proof is not None)
                or not isinstance(pre_state_rows, list)
                or len(pre_state_rows) > 1
                or not all(isinstance(row, Mapping) for row in pre_state_rows)
                or any(
                    field_name in target and not isinstance(target.get(field_name), str)
                    for field_name in (
                        "requested_object_type",
                        "requested_language",
                        "requested_originals_subfolder",
                        "requested_notes",
                        "requested_audio_source_notes",
                    )
                )
                or notes_destination not in {"target_object", "audio_file_source"}
                or (
                    "requested_event" in target
                    and not isinstance(target.get("requested_event"), Mapping)
                )
                or (
                    "validated_properties" in target
                    and (
                        not isinstance(target.get("validated_properties"), list)
                        or not all(
                            isinstance(item, Mapping)
                            and isinstance(item.get("name"), str)
                            and isinstance(item.get("metadata_type"), str)
                            for item in target.get("validated_properties", [])
                        )
                    )
                )
                or (
                    "validated_references" in target
                    and (
                        not isinstance(target.get("validated_references"), list)
                        or not all(
                            isinstance(item, Mapping)
                            and isinstance(item.get("name"), str)
                            and _valid_object_id(item.get("target_id"))
                            for item in target.get("validated_references", [])
                        )
                    )
                )
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import target oracle is malformed.",
                    details={"target": target},
                )
            if media_expected:
                source_name_path = (
                    source_proof.get("path")
                    if source_kind == "regular_file"
                    else source_proof.get("relative_path")
                )
                if not isinstance(source_name_path, str):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A closed audio import source proof lacks its filename.",
                        details={"target_path": target_path, "source_proof": source_proof},
                    )
                try:
                    derived_source_path = expected_audio_file_source_result_path(
                        target_path,
                        source_name_path,
                        target_is_audio_file_source=_is_explicit_import_source_target(target, source_operation),
                    )
                except ImportContractError as exc:
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A closed audio import target has an unsafe AudioFileSource result path.",
                        details=exc.as_dict(),
                    ) from exc
            else:
                derived_source_path = None
            if source_operation == "audio.import" and _import_requires_explicit_source(target):
                derived_source_path = _localized_generated_source_path(target, derived_source_path)
            if expected_source_path != derived_source_path:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import target has a drifted AudioFileSource result path.",
                    details={
                        "target_path": target_path,
                        "expected": derived_source_path,
                        "actual": expected_source_path,
                    },
                )
            explicit_source_pre_state = target.get(
                "explicit_audio_file_source_pre_state_rows"
            )
            requires_explicit_source_pre_state = (
                source_operation == "audio.import"
                and _import_requires_explicit_source({**target, "media_expected": media_expected})
            )
            if requires_explicit_source_pre_state != (
                explicit_source_pre_state is not None
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Explicit AudioFileSource pre-state evidence does not match the dynamic media topology.",
                    details={
                        "target_path": target_path,
                        "required": requires_explicit_source_pre_state,
                        "present": explicit_source_pre_state is not None,
                    },
                )
            if explicit_source_pre_state is not None:
                if (
                    not isinstance(explicit_source_pre_state, list)
                    or len(explicit_source_pre_state) > 1
                    or not all(
                        isinstance(row, Mapping)
                        for row in explicit_source_pre_state
                    )
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "An explicit AudioFileSource pre-state is not bound to one dynamic media target.",
                        details={"target_path": target_path},
                    )
                if explicit_source_pre_state:
                    explicit_source_row = explicit_source_pre_state[0]
                    if (
                        not _valid_object_id(explicit_source_row.get("id"))
                        or explicit_source_row.get("path") != expected_source_path
                        or _object_type_token(explicit_source_row.get("type"))
                        != "audiofilesource"
                    ):
                        raise OperationContractError(
                            "INVALID_PREVIEW",
                            "An explicit AudioFileSource pre-state lacks its exact path, type, or GUID.",
                            details={
                                "target_path": target_path,
                                "source_path": expected_source_path,
                                "source_pre_state": explicit_source_row,
                            },
                        )
                    if import_operation == "createNew":
                        raise OperationContractError(
                            "INVALID_PREVIEW",
                            "A closed createNew import cannot claim an existing explicit AudioFileSource.",
                            details={
                                "target_path": target_path,
                                "source_path": expected_source_path,
                            },
                        )
            target_paths.append(target_path.casefold())
            expected_target_types[target_path.casefold()] = str(
                target.get("requested_object_type", "Sound")
            )
            if isinstance(expected_source_path, str):
                expected_source_paths.append(expected_source_path.casefold())
            preexisting_id = target.get("preexisting_id")
            if pre_state_rows:
                pre_state_id = pre_state_rows[0].get("id")
                if (
                    not _valid_object_id(pre_state_id)
                    or not _valid_object_id(preexisting_id)
                    or not _same_identity(pre_state_id, preexisting_id)
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A closed audio import target has inconsistent pre-state identity evidence.",
                        details={"target_path": target_path},
                    )
            elif preexisting_id is not None:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import target claims a pre-existing GUID without a pre-state row.",
                    details={"target_path": target_path},
                )
            if import_operation == "createNew" and pre_state_rows:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed createNew import target must have been absent at preview time.",
                    details={"target_path": target_path},
                )
            expected_notes_destination = (
                "audio_file_source"
                if source_operation == "audio.import" and import_operation == "useExisting" and bool(pre_state_rows)
                and not _is_ordinary_audio_file_source_target(target, source_operation)
                else "target_object"
            )
            if notes_destination != expected_notes_destination:
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "A closed audio import target has a drifted Notes destination.",
                    details={
                        "target_path": target_path,
                        "expected": expected_notes_destination,
                        "actual": notes_destination,
                    },
                )
            if (
                notes_destination == "audio_file_source"
                and "requested_notes" in target
                and "requested_audio_source_notes" in target
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "An existing useExisting target cannot bind both Notes fields to one AudioFileSource.",
                    details={"target_path": target_path},
                )
            if "requested_dialogue_event" in target:
                binding = target.get("dialogue_association_binding")
                event = target["requested_dialogue_event"]
                if (not isinstance(event, Mapping) or set(event) - {"path", "existing_id", "conditions", "probability", "weight"} or not isinstance(binding, Mapping)
                        or event.get("path") != binding.get("path") or not isinstance(binding.get("before"), list)):
                    raise OperationContractError("INVALID_PREVIEW", "Dialogue association must retain its closed Event and complete owner prestate binding.")
            validated_events = target.get("validated_events")
            events = (
                validated_events
                if isinstance(validated_events, list)
                else (
                    [target["requested_event"]]
                    if isinstance(target.get("requested_event"), Mapping)
                    else []
                )
            )
            event_pre_state = target.get("event_pre_state")
            if events and not isinstance(event_pre_state, list):
                event_pre_state = [
                    {
                        "path": events[0].get("path"),
                        "rows": target.get("event_pre_state_rows"),
                    }
                ]
            if not isinstance(event_pre_state, list):
                event_pre_state = []
            if len(events) != len(event_pre_state):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Closed import Event pre-state does not match the sealed Event list.",
                    details={"target_path": target_path},
                )
            for event, pre_state in zip(events, event_pre_state, strict=True):
                if not isinstance(event, Mapping) or not isinstance(pre_state, Mapping):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A closed import Event entry is malformed.",
                    )
                event_path = event.get("path")
                event_action = event.get("action")
                event_pre_state_rows = pre_state.get("rows")
                if (
                    set(event) != {"path", "action"}
                    or not isinstance(event_path, str)
                    or not event_path.startswith("\\")
                    or not isinstance(event_action, str)
                    or event_action not in event_action_types
                    or event_pre_state_rows != []
                    or pre_state.get("path") != event_path
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A closed audio import Event oracle must bind one supported action to a distinct absent Event path.",
                        details={
                            "version": version,
                            "target_path": target_path,
                            "event": dict(event),
                            "event_pre_state_rows": event_pre_state_rows,
                        },
                    )
                event_paths.append(event_path.casefold())
        if len(target_paths) != len(set(target_paths)):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio import verification target paths must be unique.",
            )
        if len(expected_source_paths) != len(set(expected_source_paths)):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio import AudioFileSource result paths must be unique.",
            )
        if any(path not in allowed_result_paths for path in expected_source_paths):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio import result-path allowlist omits a sealed AudioFileSource path.",
            )
        if len(event_paths) != len(set(event_paths)):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Closed audio import Event paths must be unique per import row.",
            )
        for target in targets:
            for binding in target.get("dialogue_association_bindings", []):
                expected_target_types[binding["path"].casefold()] = "DialogueEvent"
            if _is_ordinary_audio_file_source_target(target, source_operation) or target.get("table_source_binding") is True:
                owner_path = target.get("explicit_source_owner_path", target.get("ordinary_source_owner_path"))
                replacement_field = "table_source_replaces_existing" if source_operation == "audio.importTabDelimited" else "ordinary_source_replaces_existing"
                if (owner_path != target["canonical_parent_path"]
                        or target.get(replacement_field) is not (import_operation == "replaceExisting" and bool(target["pre_state_rows"]))):
                    raise OperationContractError("INVALID_PREVIEW", "The named Source must retain its exact owner and replacement scope.")
                expected_target_types[owner_path.casefold()] = "Sound"
                retired_owner = target.get("replaced_source_owner_id")
                if retired_owner is not None and (source_operation != "audio.importTabDelimited"
                        or import_operation != "replaceExisting"
                        or sum(other["canonical_target_path"] == owner_path and _same_identity(other.get("preexisting_id"), retired_owner)
                               for other in targets) != 1):
                    raise OperationContractError("INVALID_PREVIEW", "Source owner retirement requires the exact existing Sound declared for replacement.")
        returned_paths = [row.get("path") for row in object_rows]
        expected_source_path_set = set(expected_source_paths)
        unexpected_result_rows: list[dict[str, Any]] = []
        for row in object_rows:
            result_path = row.get("path")
            result_key = result_path.casefold() if isinstance(result_path, str) else None
            expected_target_type = (
                expected_target_types.get(result_key)
                if isinstance(result_key, str)
                else None
            )
            if (
                result_key is None
                or result_key not in allowed_result_paths
                or (
                    result_key in expected_source_path_set
                    and _object_type_token(row.get("type")) != "audiofilesource"
                )
                or (
                    expected_target_type is not None
                    and not _import_object_type_matches(
                        row.get("type"),
                        expected_target_type,
                    )
                )
            ):
                unexpected_result_rows.append(row)
        normalized_returned_paths = [path.casefold() for path in returned_paths if isinstance(path, str)]
        check(
            "closed import result contains only sealed targets, AudioFileSources, or missing ancestors",
            not unexpected_result_rows
            and len(normalized_returned_paths) == len(returned_paths)
            and len(normalized_returned_paths) == len(set(normalized_returned_paths)),
            {
                "allowed_paths": sorted(allowed_result_paths),
                "returned_paths": returned_paths,
                "unexpected_rows": unexpected_result_rows,
            },
        )

        for ordinal, target in enumerate(targets):
            target_path = str(target["canonical_target_path"])
            target_number = target.get("index", target.get("row_number", ordinal))
            label = f"import target {target_number}"
            verified_switch_referrers: set[str] = set()
            source_proof = target.get("source_file")
            media_expected = target.get("media_expected")
            if media_expected is None:
                media_expected = isinstance(source_proof, Mapping)
            source_kind = (
                source_proof.get("kind", "regular_file")
                if isinstance(source_proof, Mapping)
                else None
            )
            read_language = _localized_import_read_language(
                target.get("requested_language")
            )
            if source_kind == "regular_file" and isinstance(source_proof, Mapping):
                try:
                    current_source_proof = verify_import_file_proof(
                        source_proof,
                        field=f"{label} source_file",
                    )
                except ImportContractError as exc:
                    check(f"{label} source WAV still matches its preview proof", False, exc.as_dict())
                else:
                    check(
                        f"{label} source WAV still matches its preview proof",
                        current_source_proof.get("sha256") == source_proof.get("sha256"),
                        {
                            "path": current_source_proof.get("path"),
                            "sha256": current_source_proof.get("sha256"),
                        },
                    )
            elif source_kind == "inline_base64" and isinstance(source_proof, Mapping):
                check(
                    f"{label} inline WAV proof is sealed",
                    isinstance(source_proof.get("relative_path"), str)
                    and isinstance(source_proof.get("size"), int)
                    and source_proof.get("size", 0) > 0
                    and isinstance(source_proof.get("sha256"), str)
                    and len(str(source_proof.get("sha256"))) == 64,
                    {
                        "relative_path": source_proof.get("relative_path"),
                        "size": source_proof.get("size"),
                        "sha256": source_proof.get("sha256"),
                    },
                )
            elif media_expected:
                check(
                    f"{label} has one supported source proof",
                    False,
                    {"source_proof": source_proof},
                )

            returned_matches = [
                row for row in object_rows if _same_identity(row.get("path"), target_path)
            ]
            existing_use_existing = (
                import_operation == "useExisting"
                and bool(target["pre_state_rows"])
            )
            check(
                (
                    f"{label} target result is optional but unique"
                    if existing_use_existing
                    else f"{label} is returned exactly once"
                ),
                (
                    len(returned_matches) <= 1
                    if existing_use_existing
                    else len(returned_matches) == 1
                ),
                {"target_path": target_path, "matches": returned_matches},
            )
            returned_id = returned_matches[0].get("id") if len(returned_matches) == 1 else None
            if len(returned_matches) == 1:
                check(
                    f"{label} returned path is exact",
                    returned_matches[0].get("path") == target_path,
                    {"expected": target_path, "actual": returned_matches[0].get("path")},
                )
                check(
                    f"{label} returned a canonical GUID",
                    _valid_object_id(returned_id),
                    returned_matches[0],
                )

            expected_source_path = target.get(
                "expected_audio_file_source_result_path"
            )
            explicit_source_pre_state = target.get(
                "explicit_audio_file_source_pre_state_rows"
            )
            explicit_source_preexisting_id = (
                explicit_source_pre_state[0].get("id")
                if isinstance(explicit_source_pre_state, list)
                and len(explicit_source_pre_state) == 1
                and isinstance(explicit_source_pre_state[0], Mapping)
                else None
            )
            returned_source_matches = (
                [
                    row
                    for row in object_rows
                    if _same_identity(row.get("path"), expected_source_path)
                ]
                if isinstance(expected_source_path, str)
                else []
            )
            # An unchanged, preview-bound source may be omitted from the native
            # result only when exact live ownership/language/hash and complete
            # source collection proofs below still establish the postcondition.
            sfx_snapshot = target.get("existing_sfx_source_snapshot")
            sfx_source_id = target.get("existing_sfx_source_id")
            bound_sfx_source = (
                isinstance(sfx_source_id, str) and _PLUGIN_GUID.fullmatch(sfx_source_id) is not None
                and isinstance(sfx_snapshot, Mapping) and sfx_snapshot.get("version") == version
                and sfx_snapshot.get("owner_id") == target.get("preexisting_id")
                and target.get("requested_language") == "SFX"
                and isinstance(sfx_snapshot.get("rows"), list)
                and sum(isinstance(row, Mapping) and row.get("id") == sfx_source_id
                        and row.get("path") == expected_source_path
                        and _object_type_token(row.get("type")) == "audiofilesource"
                        and _same_identity(_reference_identity(row.get("parent")), target.get("preexisting_id"))
                        and isinstance(row.get("audioSource:language"), Mapping)
                        and row["audioSource:language"].get("name") == "SFX"
                        for row in sfx_snapshot["rows"]) == 1
            )
            omitted_sound_source = (
                existing_use_existing
                and isinstance(expected_source_path, str)
                and not returned_source_matches
                and (_valid_object_id(target.get("localized_audio_file_source_id")) or bound_sfx_source)
                and (_object_type_token(target.get("requested_object_type", "Sound")) in {"sound", "soundsfx", "soundvoice"}
                     or _is_tab_audio_file_source_target(target, source_operation))
            )
            if isinstance(expected_source_path, str):
                check(
                    (
                        f"{label} AudioFileSource is returned exactly once"
                        if existing_use_existing and not omitted_sound_source
                        else f"{label} AudioFileSource result is optional but unique"
                    ),
                    (
                        len(returned_source_matches) == 1
                        if existing_use_existing and not omitted_sound_source
                        else len(returned_source_matches) <= 1
                    ),
                    {
                        "expected_path": expected_source_path,
                        "matches": returned_source_matches,
                    },
                )
            returned_source_id = (
                returned_source_matches[0].get("id")
                if len(returned_source_matches) == 1
                else None
            )
            if len(returned_source_matches) == 1:
                returned_source = returned_source_matches[0]
                check(
                    f"{label} AudioFileSource returned path is exact",
                    returned_source.get("path") == expected_source_path,
                    {
                        "expected": expected_source_path,
                        "actual": returned_source.get("path"),
                    },
                )
                check(
                    f"{label} AudioFileSource returned a canonical GUID",
                    _valid_object_id(returned_source_id),
                    returned_source,
                )
                check(
                    f"{label} AudioFileSource returned the exact object type",
                    _object_type_token(returned_source.get("type"))
                    == "audiofilesource",
                    returned_source,
                )

            target_fields = _import_target_return_fields(target, version=version)
            explicit_source_target = _is_explicit_import_source_target(target, source_operation)
            localized_tab_owner = (source_operation == "audio.importTabDelimited" and not explicit_source_target
                                   and isinstance(target.get("localized_source_snapshot"), Mapping))
            if localized_tab_owner or target.get("localized_owner_fields") is True:
                target_fields = _dedupe_fields([*target_fields, "@IsVoice"])
            target_rows = read_object(
                path=target_path,
                fields=target_fields,
                language=read_language,
            )
            check(f"{label} exact path resolves once", len(target_rows) == 1, target_rows)
            live_id: Any = None
            live_row: Mapping[str, Any] | None = target_rows[0] if len(target_rows) == 1 else None
            audio_source_row: Mapping[str, Any] | None = None
            if live_row is not None:
                live_id = live_row.get("id")
                source_owner_id = live_id
                ordinary_source = (_is_ordinary_audio_file_source_target(target, source_operation)
                                   or target.get("table_source_binding") is True)
                source_owner_path = target.get("explicit_source_owner_path", target.get("ordinary_source_owner_path"))
                if ordinary_source:
                    owner_rows = read_object(path=source_owner_path, fields=[*IDENTITY_RETURN_FIELDS, "classId", "@IsVoice"])
                    owner = owner_rows[0] if len(owner_rows) == 1 else {}
                    source_owner_id = owner.get("id")
                    check(f"{label} named Source has its exact Sound owner",
                        _valid_object_id(source_owner_id)
                        and owner.get("path") == source_owner_path
                        and owner.get("name") == source_owner_path.rpartition("\\")[2]
                        and _object_type_token(owner.get("type")) == "sound"
                        and _object_class_matches(owner.get("classId"), target.get("source_owner_class_id"))
                        and _field_value(owner, "@IsVoice") is (target.get("requested_language") != "SFX"), owner_rows)
                    returned_owners = [row for row in object_rows if row.get("path") == source_owner_path]
                    check(f"{label} returned Sound owner matches its independent live identity",
                        len(returned_owners) <= 1 and all(_same_identity(row.get("id"), source_owner_id) for row in returned_owners),
                        {"live_owner": source_owner_id, "returned_owners": returned_owners})
                    check(f"{label} named Source retains its exact requested name",
                        live_row.get("name") == target_path.rpartition("\\")[2],
                        {"expected": target_path.rpartition("\\")[2], "actual": live_row.get("name")})
                elif explicit_source_target:
                    source_owner_id = target["explicit_source_owner"]["id"]
                if explicit_source_target:
                    owner_before = target.get("explicit_source_owner")
                    replaced_owner = target.get("replaced_source_owner_id")
                    if replaced_owner is not None:
                        old_owner_rows = read_object(object_id=replaced_owner, fields=IDENTITY_RETURN_FIELDS)
                        check(f"{label} explicit Sound replacement retires and rebinds its owner",
                            _valid_object_id(source_owner_id) and not _same_identity(source_owner_id, replaced_owner) and not old_owner_rows,
                            {"old_owner": replaced_owner, "new_owner": source_owner_id, "old_rows": old_owner_rows})
                    elif isinstance(owner_before, Mapping):
                        owner_rows = read_object(object_id=source_owner_id, fields=[*IDENTITY_RETURN_FIELDS, "classId", "@IsVoice"])
                        expected_owner = dict(owner_before)
                        for owner_target in targets:
                            if owner_target["canonical_target_path"] == owner_before["path"] and "requested_notes" in owner_target:
                                expected_owner["notes"] = owner_target["requested_notes"]
                        check(f"{label} exact Source owner is preserved", owner_rows == [expected_owner], {"expected": expected_owner, "actual": owner_rows})
                check(f"{label} live GUID is canonical", _valid_object_id(live_id), live_row)
                check(
                    f"{label} exact live path matches",
                    live_row.get("path") == target_path,
                    {"expected": target_path, "actual": live_row.get("path")},
                )
                if returned_id is not None:
                    check(
                        f"{label} result and readback GUIDs match",
                        _same_identity(returned_id, live_id),
                        {"result": returned_id, "readback": live_id},
                    )
                binding = target.get("switch_assignment_binding")
                if isinstance(binding, Mapping):
                    container_rows = read_object(path=binding["container_path"],
                        fields=[*IDENTITY_RETURN_FIELDS, "classId", SWITCH_GROUP_REFERENCE])
                    container_replaced = import_operation == "replaceExisting" and any(
                        replaced.get("preexisting_id") and replaced["canonical_target_path"] == binding["container_path"]
                        for replaced in targets)
                    returned_containers = [row for row in object_rows if row.get("path") == binding["container_path"]]
                    expected_container_id = (binding["container_id"] if binding["container_id"] is not None and not container_replaced
                        else returned_containers[0].get("id") if len(returned_containers) == 1 else None)
                    container_id = container_rows[0].get("id") if len(container_rows) == 1 else None
                    # A derived missing ancestor need not be returned as an
                    # imported target. Its sealed absence, exact path/class
                    # readback and complete group/pairs establish the outcome.
                    derived_container = (binding["container_id"] is None and not returned_containers
                        and binding["container_path"] in target.get("missing_ancestor_paths", []))
                    container_ok = (len(container_rows) == 1 and _valid_object_id(container_id)
                        and (derived_container or _same_identity(container_id, expected_container_id))
                        and container_rows[0].get("path") == binding["container_path"]
                        and container_rows[0].get("type") == "SwitchContainer"
                        and _object_class_matches(container_rows[0].get("classId"), binding["container_class_id"]))
                    check(f"{label} Switch container exact identity and class match", container_ok,
                        {"expected_id": expected_container_id, "rows": container_rows})
                    actual_group = switch_assignment.group_reference(container_rows)
                    assignment_args = {"id": container_id}
                    assignment_result = (read_call(SWITCHCONTAINER_GET_ASSIGNMENTS_URI, assignment_args, {})
                                         if container_ok else {"return": []})
                    if container_ok:
                        readbacks.append({"uri": SWITCHCONTAINER_GET_ASSIGNMENTS_URI, "args": assignment_args, "options": {}, "result": dict(assignment_result)})
                    replaced_ids = {
                        _identity_key(replaced["preexisting_id"])
                        for replaced in targets
                        if import_operation == "replaceExisting" and replaced.get("preexisting_id")
                    }
                    expected = ([] if container_replaced else
                                [pair for pair in binding["before"] if pair["child"] not in replaced_ids])
                    for assigned_target in targets:
                        other = assigned_target.get("switch_assignment_binding", {})
                        if other.get("container_path") != binding["container_path"]:
                            continue
                        value_ids = other.get("value_ids", [other.get("value_id")])
                        if not value_ids:
                            continue
                        owner_rows = read_object(path=assigned_target["canonical_target_path"], fields=[*IDENTITY_RETURN_FIELDS, "parent"])
                        returned_owners = [row for row in object_rows if _same_identity(row.get("path"), assigned_target["canonical_target_path"])]
                        expected_owner_id = (assigned_target.get("preexisting_id") if import_operation == "useExisting"
                                             and assigned_target.get("pre_state_rows") else
                                             returned_owners[0].get("id") if len(returned_owners) == 1 else None)
                        if (len(owner_rows) != 1 or not _same_identity(owner_rows[0].get("id"), expected_owner_id)
                                or not _same_identity(_reference_identity(owner_rows[0].get("parent")), container_id)):
                            check(f"{label} Switch assignment owner is a direct container child", False, owner_rows)
                            continue
                        for value_id in value_ids:
                            pair = {"child": _identity_key(owner_rows[0]["id"]), "stateOrSwitch": _identity_key(value_id)}
                            if pair not in expected:
                                expected.append(pair)
                    expected.sort(key=lambda row: (row["child"], row["stateOrSwitch"]))
                    actual = switch_assignment.assignment_snapshot(assignment_result)
                    switch_effect_ok = container_ok and _same_identity(actual_group, binding["group_id"]) and actual == expected
                    check(f"{label} Switch assignment effect and unrelated pairs preserved", switch_effect_ok,
                        {"expected_group": binding["group_id"], "actual_group": actual_group, "expected_pairs": expected, "actual_pairs": actual})
                    if switch_effect_ok:
                        verified_switch_referrers.add(_identity_key(container_id))
                expected_type = target.get("requested_object_type", "Sound")
                check(
                    f"{label} reflected type matches the request",
                    _import_object_type_matches(live_row.get("type"), expected_type)
                    and _object_class_matches(live_row.get("classId"), target.get("metadata_class_id")),
                    {"expected": expected_type, "actual": live_row.get("type"),
                        "expected_class": target.get("metadata_class_id"), "actual_class": live_row.get("classId")},
                )
                if target.get("localized_owner_only") is True and existing_use_existing:
                    preserved_fields = (["sound:originalWavFilePath", "audioSource:language"] if version == "2021.1"
                        else ["activeSource", "originalFilePath", "sound:originalWavFilePath", "audioSource:language"])
                    before_owner = target["pre_state_rows"][0]
                    check(f"{label} owner-only TSV preserves the owner media selection and placement",
                          all(_native_snapshot_equal(_field_value(live_row, field), _field_value(before_owner, field))
                              for field in preserved_fields),
                          {"before": {field: _field_value(before_owner, field) for field in preserved_fields},
                           "after": {field: _field_value(live_row, field) for field in preserved_fields}})
                if localized_tab_owner or target.get("localized_owner_fields") is True:
                    check(f"{label} localized TSV owner remains a Sound Voice",
                          _field_value(live_row, "@IsVoice") is True,
                          {"is_voice": _field_value(live_row, "@IsVoice")})
                for property_spec in target.get("validated_properties", []):
                    property_name = property_spec.get("name")
                    expected_value = property_spec.get("value")
                    actual_value = _field_value(live_row, f"@{property_name}")
                    check(
                        f"{label} property {property_name} matches exactly",
                        _typed_value_equal(
                            actual_value,
                            expected_value,
                            str(property_spec.get("metadata_type", "")),
                        ),
                        {
                            "property": property_name,
                            "expected": expected_value,
                            "actual": actual_value,
                            "metadata_type": property_spec.get("metadata_type"),
                        },
                    )
                for reference_spec in target.get("validated_references", []):
                    reference_name = reference_spec.get("name")
                    expected_reference = reference_spec.get("target_id")
                    actual_reference = _reference_identity(
                        _field_value(live_row, f"@{reference_name}")
                    )
                    check(
                        f"{label} reference {reference_name} matches exactly",
                        _same_identity(actual_reference, expected_reference),
                        {
                            "reference": reference_name,
                            "expected": expected_reference,
                            "actual": actual_reference,
                        },
                    )
                notes_destination = target["requested_notes_destination"]
                if (
                    "requested_notes" in target
                    and notes_destination == "target_object"
                ):
                    check(
                        f"{label} notes match exactly",
                        live_row.get("notes") == target.get("requested_notes"),
                        {"expected": target.get("requested_notes"), "actual": live_row.get("notes")},
                    )
                elif target["pre_state_rows"] and "owner_only_replace_subtree" not in target:
                    before_notes = target["pre_state_rows"][0].get("notes")
                    check(
                        f"{label} untouched notes remain unchanged",
                        live_row.get("notes") == before_notes,
                        {"expected": before_notes, "actual": live_row.get("notes")},
                    )

                music_media = (
                    _object_type_token(expected_type) == "musictrack"
                    and media_expected and isinstance(expected_source_path, str)
                )
                active_source_id = _reference_identity(
                    _field_value(live_row, "activeSource")
                )
                if explicit_source_target:
                    active_source_id = live_id
                elif localized_tab_owner:
                    # TSV rows bind the imported filename/language, even when
                    # Wwise keeps another Source active. An absent pre-source
                    # must instead be established by the unique native result.
                    active_source_id = target.get("localized_audio_file_source_id") or returned_source_id
                legacy_bound_sfx = version == "2021.1" and isinstance(sfx_snapshot, Mapping)
                if legacy_bound_sfx:
                    def read_sfx_sources(uri, args, options):
                        result = read_call(uri, args, options)
                        readbacks.append({"uri": uri, "args": args, "options": options, "result": result})
                        return result

                    try:
                        after_sfx = _existing_sfx_source_snapshot(str(live_id), version=version, read=read_sfx_sources)
                        active_source_id = _legacy_sfx_active_source(live_row, after_sfx, source_class=target.get("audio_source_class_id"))
                    except OperationContractError as exc:
                        active_source_id = None
                        check(f"{label} active SFX source has an independent file-path proof", False, exc.as_dict())
                    else:
                        check(f"{label} existing SFX source identities and placement preserved",
                              after_sfx == sfx_snapshot, {"expected": sfx_snapshot, "actual": after_sfx})
                        check(f"{label} active SFX source remains the preview-bound GUID",
                              _same_identity(active_source_id, sfx_source_id), {"expected": sfx_source_id, "actual": active_source_id})
                elif music_media or (version == "2021.1" and active_source_id is None):
                    active_source_id = (returned_source_id or target.get("localized_audio_file_source_id")
                                        or (sfx_source_id if omitted_sound_source and bound_sfx_source else None))
                if omitted_sound_source:
                    check(
                        f"{label} omitted source result has a canonical live active source",
                        _valid_object_id(active_source_id),
                        {"activeSource": _field_value(live_row, "activeSource")},
                    )
                if len(returned_source_matches) == 1:
                    returned_source = returned_source_matches[0]
                    returned_parent_id = _reference_identity(
                        returned_source.get("parent")
                    )
                    check(
                        f"{label} returned AudioFileSource parent is the live target",
                        _same_identity(returned_parent_id, source_owner_id),
                        {
                            "expected": source_owner_id,
                            "actual": returned_parent_id,
                            "parent": returned_source.get("parent"),
                        },
                    )
                    if not music_media:
                        check(
                            f"{label} returned AudioFileSource is the active source",
                            _same_identity(returned_source_id, active_source_id),
                            {
                                "result": returned_source_id,
                                "activeSource": active_source_id,
                            },
                        )
                if active_source_id is not None:
                    source_fields = _dedupe_fields([*_import_audio_source_return_fields(version=version), "parent"])
                    if music_media or omitted_sound_source or legacy_bound_sfx or localized_tab_owner or explicit_source_target:
                        if version == "2021.1":
                            source_fields.append("originalWavFilePath")
                    source_rows = read_object(
                        object_id=active_source_id,
                        fields=source_fields,
                        language=read_language,
                    )
                    check(f"{label} active Audio Source resolves once", len(source_rows) == 1, source_rows)
                    if len(source_rows) == 1:
                        audio_source_row = source_rows[0]
                        if media_expected:
                            check(f"{label} actual AudioFileSource class matches live metadata",
                                _object_class_matches(audio_source_row.get("classId"), target.get("audio_source_class_id")),
                                {"expected": target.get("audio_source_class_id"), "actual": audio_source_row.get("classId")})
                            check(f"{label} actual AudioFileSource belongs to the verified target",
                                  _object_type_token(audio_source_row.get("type")) == "audiofilesource"
                                  and _same_identity(_reference_identity(audio_source_row.get("parent")), source_owner_id),
                                  {"target_id": live_id, "source": audio_source_row})
                        if target.get("existing_sfx_source_id") is not None:
                            check(f"{label} reimport preserves the bound SFX source GUID",
                                  _same_identity(audio_source_row.get("id"), target["existing_sfx_source_id"]),
                                  {"expected": target["existing_sfx_source_id"], "actual": audio_source_row.get("id")})
                        if legacy_bound_sfx:
                            expected_original = next((source.get("originalWavFilePath") for source in sfx_snapshot["rows"]
                                                      if _same_identity(source.get("id"), sfx_source_id)), None)
                            check(f"{label} active SFX original-file path remains bound",
                                  expected_original is not None and audio_source_row.get("originalWavFilePath") == expected_original,
                                  {"expected": expected_original, "actual": audio_source_row.get("originalWavFilePath")})
                        if target.get("localized_audio_file_source_id") is not None:
                            check(
                                f"{label} reimport preserves the bound localized source GUID",
                                _same_identity(audio_source_row.get("id"), target["localized_audio_file_source_id"]),
                                {"expected": target["localized_audio_file_source_id"], "actual": audio_source_row.get("id")},
                            )
                        if omitted_sound_source:
                            check(
                                f"{label} omitted source result is proven by exact live ownership",
                                _object_type_token(audio_source_row.get("type")) == "audiofilesource"
                                and _same_identity(_reference_identity(audio_source_row.get("parent")), source_owner_id),
                                audio_source_row,
                            )
                        if music_media:
                            check(
                                f"{label} live music source belongs to the Track",
                                _object_type_token(audio_source_row.get("type")) == "audiofilesource"
                                and _same_identity(_reference_identity(audio_source_row.get("parent")), source_owner_id),
                                audio_source_row,
                            )
                        check(
                            f"{label} active Audio Source GUID is stable",
                            _same_identity(audio_source_row.get("id"), active_source_id),
                            {"expected": active_source_id, "actual": audio_source_row.get("id")},
                        )
                        if isinstance(expected_source_path, str):
                            check(
                                f"{label} active Audio Source path matches the sealed result path",
                                audio_source_row.get("path") == expected_source_path,
                                {
                                    "expected": expected_source_path,
                                    "actual": audio_source_row.get("path"),
                                },
                            )
                elif (
                    "requested_audio_source_notes" in target
                    or (
                        "requested_notes" in target
                        and notes_destination == "audio_file_source"
                    )
                    or len(returned_source_matches) == 1
                ):
                    check(
                        f"{label} exposes an active Audio Source for notes verification",
                        False,
                        {"activeSource": _field_value(live_row, "activeSource")},
                    )

                sfx_snapshot = target.get("existing_sfx_source_snapshot")
                if isinstance(sfx_snapshot, Mapping) and not legacy_bound_sfx:
                    def read_sfx_sources(uri, args, options):
                        result = read_call(uri, args, options)
                        readbacks.append({"uri": uri, "args": args, "options": options, "result": result})
                        return result

                    try:
                        after_sfx = _existing_sfx_source_snapshot(str(live_id), version=version, read=read_sfx_sources)
                    except OperationContractError as exc:
                        check(f"{label} existing SFX source collection remains valid", False, exc.as_dict())
                    else:
                        check(f"{label} existing SFX source identities and placement preserved",
                              after_sfx == sfx_snapshot, {"expected": sfx_snapshot, "actual": after_sfx})

                localized_snapshot = target.get("localized_source_snapshot")
                if isinstance(localized_snapshot, Mapping):
                    if target.get("replaced_source_owner_id") is not None:
                        retired_ids = [row["id"] for row in target["source_owner_replace_subtree"]]
                        retirement_args = {"from": {"id": retired_ids}}
                        retirement_options = {"return": list(IDENTITY_RETURN_FIELDS)}
                        retirement = read_call(OBJECT_GET_URI, retirement_args, retirement_options) if retired_ids else {"return": []}
                        if retired_ids:
                            readbacks.append({"uri": OBJECT_GET_URI, "args": retirement_args, "options": retirement_options, "result": retirement})
                        check(f"{label} replaced Sound retires its complete old subtree", not _rows(retirement), retirement)
                    def read_localized_sources(uri, args, options):
                        result = read_call(uri, args, options)
                        readbacks.append({"uri": uri, "args": args, "options": options, "result": result})
                        return result

                    try:
                        after_sources = _localized_source_snapshot(str(source_owner_id), read=read_localized_sources,
                            preserve_media_version=localized_snapshot.get("preserve_media_version"))
                    except OperationContractError as exc:
                        check(f"{label} localized source collection remains valid", False, exc.as_dict())
                    else:
                        after_rows = after_sources["rows"]
                        selected = [row for row in after_rows
                                    if row.get("path") == expected_source_path
                                    and _object_type_token(row.get("type")) == "audiofilesource"
                                    and row["audioSource:language"]["name"] == target.get("requested_language")]
                        if "preserve_media_version" in localized_snapshot:
                            preserved, preservation_evidence = _localized_import_source_preservation(localized_snapshot, after_sources, targets)
                            check(f"{label} TSV preserves Sources and media outside planned table changes", preserved, preservation_evidence)
                        if target.get("localized_owner_only") is not True:
                            check(f"{label} localized source is unique after import", len(selected) == 1, selected)
                        before_by_id = {row["id"].casefold(): row for row in localized_snapshot["rows"]}
                        after_by_id = {row["id"].casefold(): row for row in after_rows}
                        expected_ids = set(before_by_id) | {row["id"].casefold() for row in selected}
                        check(
                            f"{label} localized import preserves existing source identities and other languages",
                            preserved if "preserve_media_version" in localized_snapshot else (
                                set(after_by_id) == expected_ids
                                and all(after_by_id.get(key) == row for key, row in before_by_id.items())),
                            {"before": localized_snapshot["rows"], "after": after_rows},
                        )

                if ordinary_source and not isinstance(localized_snapshot, Mapping) and _valid_object_id(source_owner_id):
                    def read_new_owner_sources(uri, args, options):
                        result = read_call(uri, args, options)
                        readbacks.append({"uri": uri, "args": args, "options": options, "result": result})
                        return result
                    after = _localized_source_snapshot(source_owner_id, read=read_new_owner_sources)
                    planned_sources = {(other["canonical_target_path"], other.get("requested_language"))
                        for other in targets if _is_explicit_import_source_target(other, source_operation)
                        and other.get("explicit_source_owner_path", other.get("ordinary_source_owner_path")) == source_owner_path}
                    actual_sources = {(row["path"], _import_language_name(row.get("audioSource:language"))) for row in after["rows"]}
                    check(f"{label} new Sound contains exactly its declared named Sources",
                        len(after["rows"]) == len(planned_sources) and actual_sources == planned_sources,
                        {"expected": sorted(planned_sources), "actual": after["rows"]})

                if explicit_source_preexisting_id is not None:
                    live_source_id = (
                        audio_source_row.get("id")
                        if isinstance(audio_source_row, Mapping)
                        else None
                    )
                    if import_operation == "useExisting":
                        check(
                            f"{label} useExisting preserved the explicit AudioFileSource GUID",
                            _same_identity(
                                live_source_id,
                                explicit_source_preexisting_id,
                            )
                            and (
                                returned_source_id is None
                                or _same_identity(
                                    returned_source_id,
                                    explicit_source_preexisting_id,
                                )
                            ),
                            {
                                "expected": explicit_source_preexisting_id,
                                "readback": live_source_id,
                                "result": returned_source_id,
                            },
                        )
                    elif import_operation == "replaceExisting":
                        check(
                            f"{label} replaceExisting returned a distinct AudioFileSource GUID",
                            _valid_object_id(live_source_id)
                            and not _same_identity(
                                live_source_id,
                                explicit_source_preexisting_id,
                            ),
                            {
                                "old": explicit_source_preexisting_id,
                                "new": live_source_id,
                            },
                        )
                        old_source_rows = read_object(
                            object_id=explicit_source_preexisting_id,
                            fields=IDENTITY_RETURN_FIELDS,
                        )
                        check(
                            f"{label} replaceExisting removed the old AudioFileSource GUID",
                            len(old_source_rows) == 0,
                            old_source_rows,
                        )

                expected_audio_source_notes: Any = None
                verify_audio_source_notes = False
                if "requested_audio_source_notes" in target:
                    expected_audio_source_notes = target.get(
                        "requested_audio_source_notes"
                    )
                    verify_audio_source_notes = True
                elif (
                    "requested_notes" in target
                    and notes_destination == "audio_file_source"
                ):
                    expected_audio_source_notes = target.get("requested_notes")
                    verify_audio_source_notes = True
                if verify_audio_source_notes and audio_source_row is not None:
                    check(
                        f"{label} Audio Source notes match exactly",
                        audio_source_row.get("notes")
                        == expected_audio_source_notes,
                        {
                            "expected": expected_audio_source_notes,
                            "actual": audio_source_row.get("notes"),
                            "source_field": (
                                "audio_source_notes"
                                if "requested_audio_source_notes" in target
                                else "notes"
                            ),
                        },
                    )

                source_state = audio_source_row if audio_source_row is not None else live_row
                if media_expected and "requested_language" in target and target.get("localized_owner_only") is not True:
                    language_value = _field_value(source_state, "audioSource:language")
                    if language_value is None and source_state is not live_row:
                        language_value = _field_value(live_row, "audioSource:language")
                    actual_language = _import_language_name(language_value)
                    check(
                        f"{label} language matches exactly",
                        actual_language == target.get("requested_language"),
                        {"expected": target.get("requested_language"), "actual": actual_language},
                    )

                if media_expected:
                    copied_path = _field_value(source_state, "originalFilePath")
                    if (music_media or legacy_bound_sfx or localized_tab_owner or explicit_source_target) and version == "2021.1":
                        copied_path = _field_value(source_state, "originalWavFilePath")
                    if music_media:
                        try:
                            music_evidence = _music_import_clip_media_evidence(
                                live_row, copied_path=copied_path, version=version, read=read_call,
                            )
                        except OperationContractError as exc:
                            check(f"{label} Track Clip uses the imported media", False, exc.as_dict())
                        else:
                            readbacks.extend(music_evidence.pop("readbacks"))
                            check(f"{label} Track Clip uses the imported media", music_evidence["ok"], music_evidence)
                    if copied_path is None and source_state is not live_row and not legacy_bound_sfx:
                        copied_path = _field_value(live_row, "originalFilePath")
                    if copied_path is None and not legacy_bound_sfx:
                        copied_path = _field_value(
                            live_row,
                            "sound:originalWavFilePath",
                        )
                    derived_original: dict[str, str] | None = None
                    try:
                        derived_original = _import_relative_original_path(
                            copied_path,
                            originals_root=originals_root,
                        )
                    except OperationContractError as exc:
                        check(
                            f"{label} copied original WAV is inside the sealed Project Originals root",
                            False,
                            {
                                "reported_path": copied_path,
                                "originals_root": originals_root,
                                "error": exc.as_dict(),
                            },
                        )
                        if "requested_originals_subfolder" in target:
                            check(
                                f"{label} Originals subfolder matches",
                                False,
                                {
                                    "requested": target.get("requested_originals_subfolder"),
                                    "error": exc.as_dict(),
                                },
                            )
                        copied_path = None
                    else:
                        copied_path = derived_original["copied_path"]
                        check(
                            f"{label} copied original WAV is inside the sealed Project Originals root",
                            True,
                            derived_original,
                        )
                        if "requested_originals_subfolder" in target:
                            check(
                                f"{label} Originals subfolder matches",
                                _import_originals_subfolder_matches(
                                    derived_original["relative_path"],
                                    target.get("requested_originals_subfolder"),
                                ),
                                {
                                    "requested": target.get("requested_originals_subfolder"),
                                    "originals_root": derived_original["originals_root"],
                                    "copied_path": derived_original["copied_path"],
                                    "derived_relative_path": derived_original["relative_path"],
                                },
                            )
                    if copied_path is not None:
                        try:
                            copied_proof = import_regular_file_proof(
                                copied_path,
                                field=f"{label} original WAV",
                            )
                        except ImportContractError as exc:
                            check(
                                f"{label} copied original WAV is readable and regular",
                                False,
                                exc.as_dict(),
                            )
                        else:
                            check(
                                f"{label} copied original WAV hash matches the source",
                                copied_proof.get("sha256")
                                == source_proof.get("sha256"),
                                {
                                    "source_path": source_proof.get(
                                        "path",
                                        source_proof.get("relative_path"),
                                    ),
                                    "source_sha256": source_proof.get("sha256"),
                                    "copied_path": copied_proof.get("path"),
                                    "copied_sha256": copied_proof.get("sha256"),
                                },
                            )
                            if expected_result_contract == "required_log_files_objects":
                                file_matches: list[str] = []
                                for item in result_files:
                                    try:
                                        result_file = _import_relative_original_path(
                                            item,
                                            originals_root=originals_root,
                                        )
                                    except OperationContractError:
                                        continue
                                    if _import_file_path_key(
                                        result_file["copied_path"]
                                    ) == _import_file_path_key(
                                        copied_proof.get("path")
                                    ):
                                        file_matches.append(item)
                                check(
                                    f"{label} copied original WAV is reported exactly once",
                                    len(file_matches) == 1,
                                    {
                                        "copied_path": copied_proof.get("path"),
                                        "matches": file_matches,
                                    },
                                )

            preexisting_id = target.get("preexisting_id")
            if import_operation == "createNew":
                check(
                    f"{label} createNew produced a new GUID",
                    not target["pre_state_rows"] and _valid_object_id(live_id),
                    {"pre_state_rows": target["pre_state_rows"], "live_id": live_id},
                )
            elif import_operation == "useExisting":
                if preexisting_id is not None:
                    check(
                        f"{label} useExisting preserved the GUID",
                        _same_identity(live_id, preexisting_id),
                        {"expected": preexisting_id, "actual": live_id},
                    )
                else:
                    check(
                        f"{label} useExisting created a GUID for an absent target",
                        _valid_object_id(live_id),
                        {"live_id": live_id},
                    )
            elif preexisting_id is not None:
                check(
                    f"{label} replaceExisting returned a distinct GUID",
                    _valid_object_id(live_id) and not _same_identity(live_id, preexisting_id),
                    {"old": preexisting_id, "new": live_id},
                )
                old_rows = read_object(object_id=preexisting_id, fields=IDENTITY_RETURN_FIELDS)
                check(f"{label} replaceExisting removed the old GUID", len(old_rows) == 0, old_rows)
            else:
                check(
                    f"{label} replaceExisting created a GUID for an absent target",
                    _valid_object_id(live_id),
                    {"live_id": live_id},
                )

            if "owner_only_replace_subtree" in target:
                retired_ids = [row["id"] for row in target["owner_only_replace_subtree"]["rows"]]
                retirement_args = {"from": {"id": retired_ids}}
                retirement_options = {"return": list(IDENTITY_RETURN_FIELDS)}
                retirement = read_call(OBJECT_GET_URI, retirement_args, retirement_options)
                readbacks.append({"uri": OBJECT_GET_URI, "args": retirement_args, "options": retirement_options, "result": retirement})
                check(f"{label} owner-only replacement retires its complete old subtree", not _rows(retirement), retirement)

            verified_event_action_ids: set[str] = set()
            events = target.get("validated_events")
            if not isinstance(events, list):
                events = (
                    [target["requested_event"]]
                    if isinstance(target.get("requested_event"), Mapping)
                    else []
                )
            for event_index, event in enumerate(events):
                event_assertion_start = len(assertions)
                if not isinstance(event, Mapping):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A closed audio import Event oracle entry is malformed.",
                    )
                event_path = event.get("path")
                if not isinstance(event_path, str) or not event_path.startswith("\\"):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "A closed audio import Event oracle lacks an absolute path.",
                        details={"target_path": target_path, "event": dict(event)},
                    )
                event_rows = read_object(path=event_path, fields=IDENTITY_RETURN_FIELDS)
                event_label = (
                    f"{label} Event"
                    if len(events) == 1
                    else f"{label} Event {event_index}"
                )
                check(f"{event_label} exact path resolves once", len(event_rows) == 1, event_rows)
                if len(event_rows) == 1:
                    event_row = event_rows[0]
                    event_id = event_row.get("id")
                    check(
                        f"{event_label} path matches exactly",
                        event_row.get("path") == event_path,
                        {"expected": event_path, "actual": event_row.get("path")},
                    )
                    check(
                        f"{event_label} type is Event",
                        _object_type_token(event_row.get("type")) == "event",
                        event_row.get("type"),
                    )
                    check(f"{event_label} GUID is canonical", _valid_object_id(event_id), event_id)
                    if _valid_object_id(event_id):
                        action_rows = read_direct_children(
                            object_id=event_id,
                            fields=event_action_fields,
                        )
                        check(
                            f"{event_label} contains exactly one direct Action",
                            len(action_rows) == 1,
                            action_rows,
                        )
                        if len(action_rows) == 1:
                            action_row = action_rows[0]
                            action_id = action_row.get("id")
                            expected_action = event.get("action")
                            expected_action_type = event_action_types.get(expected_action)
                            actual_action_type = _normalize_import_event_action_type(
                                _field_value(action_row, "ActionType")
                            )
                            actual_target = _field_value(action_row, "Target")
                            check(
                                f"{event_label} child type is Action",
                                _object_type_token(action_row.get("type")) == "action",
                                action_row.get("type"),
                            )
                            check(
                                f"{event_label} Action GUID is canonical",
                                _valid_object_id(action_id),
                                action_id,
                            )
                            check(
                                f"{event_label} Action parent is the exact Event",
                                _same_identity(_reference_identity(action_row.get("parent")), event_id),
                                {
                                    "expected_event_id": event_id,
                                    "actual_parent": action_row.get("parent"),
                                },
                            )
                            check(
                                f"{event_label} Action type matches exactly",
                                actual_action_type == expected_action_type,
                                {
                                    "requested_action": expected_action,
                                    "expected_action_type": expected_action_type,
                                    "actual_action_type": actual_action_type,
                                    "raw": _field_value(action_row, "ActionType"),
                                },
                            )
                            check(
                                f"{event_label} Action target is the imported object",
                                _import_event_action_target_matches(
                                    actual_target,
                                    expected_id=live_id,
                                    expected_path=target_path,
                                ),
                                {
                                    "expected_id": live_id,
                                    "expected_path": target_path,
                                    "actual_target": actual_target,
                                },
                            )
                            if all(assertion["passed"] for assertion in assertions[event_assertion_start:]):
                                verified_event_action_ids.add(_identity_key(action_id))
            dialogue = target.get("dialogue_association_binding")
            if live_row is not None and isinstance(dialogue, Mapping):
                def dialogue_read(uri, args, options):
                    result = read_call(uri, args, options)
                    readbacks.append({"uri": uri, "args": args, "options": options, "result": dict(result)})
                    return result
                bindings = target.get("dialogue_association_bindings", [dialogue])
                events_by_id = {}
                all_events_ok = True
                for binding in bindings:
                    rows = read_object(path=binding["path"], fields=[*IDENTITY_RETURN_FIELDS, "classId", "parent"])
                    valid = (len(rows) == 1 and _valid_object_id(rows[0].get("id")) and rows[0].get("type") == "DialogueEvent"
                        and rows[0].get("classId") == binding["event_class_id"] and rows[0].get("path") == binding["path"]
                        and rows[0].get("name") == binding["path"].rpartition("\\")[2]
                        and (not isinstance(binding.get("event_before"), Mapping) or "notes" not in binding["event_before"]
                            or rows[0].get("notes") == binding["event_before"]["notes"])
                        and (binding.get("event_id") is None or _same_identity(rows[0]["id"], binding["event_id"]))
                        and _same_identity(_parent_value(rows[0].get("parent")), binding["parent_id"]))
                    all_events_ok = all_events_ok and valid
                    if valid: events_by_id[_identity_key(rows[0]["id"])] = binding
                    check(f"{label} exact requested DialogueEvent identity and parent", valid, rows)
                referrers = _read_import_dialogue_referrers(live_id, read=dialogue_read)
                old = {_identity_key(row["id"]): row for row in dialogue["before"]}
                added = [row for row in referrers if _identity_key(row["id"]) not in old]
                owner_replaced = import_operation == "replaceExisting" and dialogue.get("owner_id") is not None
                requested_events = {identity for identity,binding in events_by_id.items() if binding.get("requested_effect") == "associate_explicit_path"}
                after_referrers = {_identity_key(row["id"]):row for row in referrers}
                preserved = True
                for identity,before in old.items():
                    requested_entry = before.get("type") == "MultiSwitchEntry" and _identity_key(_reference_identity(before.get("owner"))) in requested_events
                    # Entry.path is a diagnostic display, not a condition oracle.
                    # An explicitly requested path update may change that display.
                    ignored = {"path"} if requested_entry else set()
                    after = after_referrers.get(identity, {})
                    preserved = preserved and {k:v for k,v in before.items() if k not in ignored} == {k:v for k,v in after.items() if k not in ignored}
                if owner_replaced:
                    # replaceExisting deletes the old Sound. Only captured
                    # referrer facts are checked; its old AudioNode links must
                    # clear or follow an explicitly requested Event association.
                    fields = _dedupe_fields([field for row in old.values() for field in row])
                    old_rows = _rows(dialogue_read(OBJECT_GET_URI, {"from":{"id":[row["id"] for row in old.values()]}}, {"return":fields})) if old else []
                    after_old = {_identity_key(row["id"]):row for row in old_rows if _valid_object_id(row.get("id"))}
                    preserved = len(after_old) == len(old_rows) and set(after_old) <= set(old)
                    for identity,before in old.items():
                        after = after_old.get(identity)
                        requested_entry = before.get("type") == "MultiSwitchEntry" and _identity_key(_reference_identity(before.get("owner"))) in requested_events
                        if requested_entry and after is None:
                            continue  # The requested path may materialize a new Entry.
                        if after is None:
                            preserved = False
                            continue
                        ignored = ({"AudioNode", "path"} if requested_entry else {"AudioNode"}) if before.get("type") == "MultiSwitchEntry" else set()
                        preserved = preserved and {k:v for k,v in before.items() if k not in ignored} == {k:v for k,v in after.items() if k not in ignored}
                        if "AudioNode" in ignored:
                            audio_node = _reference_identity(after.get("AudioNode"))
                            preserved = preserved and (audio_node is None or requested_entry and _same_identity(audio_node, live_id))
                    check(f"{label} replacement preserves captured referrer identities and reconciles retired-owner links", preserved,
                        {"before":list(old.values()),"after":old_rows})
                planned = [row for row in added if _identity_key(row["id"]) in verified_event_action_ids]
                switch_members = [row for row in added if _identity_key(row["id"]) in verified_switch_referrers]
                entries = [row for row in referrers if row.get("type") == "MultiSwitchEntry"
                    and _identity_key(_reference_identity(row.get("owner"))) in events_by_id]
                unplanned = [row for row in (referrers if owner_replaced else added) if row not in planned and row not in switch_members and row not in entries]
                planned_ok = ({_identity_key(row["id"]) for row in planned} == verified_event_action_ids
                    and all(row.get("type") == "Action" for row in planned)
                    and all(row.get("type") == "SwitchContainer" for row in switch_members))
                # Preserve old links and reject foreign effects, but do not
                # require an unrequested default Entry or inspect path internals.
                optional_entries_ok = all(row.get("type") == "MultiSwitchEntry"
                    and row.get("classId") == dialogue["entry_class_id"]
                    and _identity_key(_reference_identity(row.get("owner"))) in events_by_id
                    and _same_identity(_reference_identity(row.get("AudioNode")), live_id) for row in entries)
                for binding in bindings:
                    numeric = binding.get("numeric_properties", {})
                    if numeric:
                        candidates = [entry for entry in entries if events_by_id.get(_identity_key(_reference_identity(entry.get("owner"))), {}).get("path") == binding["path"]]
                        numeric_rows = [row for entry in candidates for row in read_object(object_id=entry["id"], fields=["id", *numeric])]
                        check(f"{label} requested Dialogue Probability/Weight", any(all(_field_value(row, key) == value for key,value in numeric.items()) for row in numeric_rows), numeric_rows)
                requested_entries_present = all(
                    binding.get("requested_effect") != "associate_explicit_path" or any(
                        events_by_id.get(_identity_key(_reference_identity(entry.get("owner"))), {}).get("path") == binding["path"]
                        for entry in entries)
                    for binding in bindings)
                check(f"{label} Dialogue creation has only planned effects and preserves referrers",
                    all_events_ok and planned_ok and optional_entries_ok and not unplanned and preserved and requested_entries_present,
                    {"events": events_by_id, "owner_id": live_id, "before": dialogue["before"], "actual": referrers, "verified_event_actions": sorted(verified_event_action_ids),
                        "verified_switch_containers": sorted(verified_switch_referrers)})
    # Compatibility for already-persisted legacy previews only. Current public
    # audio.import and audio.importTabDelimited producers emit closed-audio-import.
    elif kind == "audio-import-created-objects":
        payload = _execution_payload(execution_result)
        objects_value = payload.get("objects")
        object_rows = [dict(row) for row in objects_value if isinstance(row, Mapping)] if isinstance(objects_value, list) else []
        version = plan.get("version")
        if version in {"2023.1", "2024.1", "2025.1"}:
            log_value = payload.get("log")
            files_value = payload.get("files")
            log_rows = [dict(row) for row in log_value if isinstance(row, Mapping)] if isinstance(log_value, list) else []
            well_formed_log_rows = all(_audio_import_log_entry_is_well_formed(row) for row in log_rows)
            shape_ok = (
                isinstance(log_value, list)
                and len(log_rows) == len(log_value)
                and all(
                    isinstance(row.get("severity"), str)
                    and isinstance(row.get("message"), str)
                    and (
                        "index" not in row
                        or (not isinstance(row.get("index"), bool) and isinstance(row.get("index"), (int, float)))
                    )
                    for row in log_rows
                )
                and isinstance(files_value, list)
                and all(isinstance(item, str) for item in files_value)
                and isinstance(objects_value, list)
                and len(object_rows) == len(objects_value)
            )
            check(
                "import result shape matches version",
                shape_ok,
                {"version": version, "keys": sorted(payload), "log": log_value, "files": files_value},
            )
            check("audio import log entries are well formed", well_formed_log_rows, log_rows)
            error_logs = [row for row in log_rows if _log_entry_is_error(row)]
            check("audio import log has no errors", not error_logs, error_logs)
        else:
            check(
                "import result shape matches version",
                isinstance(objects_value, list) and len(object_rows) == len(objects_value),
                {"version": version, "keys": sorted(payload)},
            )
        targets = plan.get("targets")
        if not isinstance(targets, list):
            raise OperationContractError("INVALID_PREVIEW", "audio.import verification targets are malformed.")
        for target in targets:
            if not isinstance(target, Mapping):
                raise OperationContractError("INVALID_PREVIEW", "audio.import verification target is malformed.")
            target_path = target.get("canonical_target_path")
            matches = [row for row in object_rows if _same_identity(row.get("path"), target_path)]
            check(
                "import target returned exactly once",
                len(matches) == 1,
                {"index": target.get("index"), "target_path": target_path, "matches": matches},
            )
            if len(matches) != 1:
                continue
            returned = matches[0]
            object_id = returned.get("id")
            check("import target returned canonical GUID", _valid_object_id(object_id), returned)
            if not _valid_object_id(object_id):
                continue
            rows = read_object(object_id=object_id, fields=("id", "name", "type", "path", "parent", "notes"))
            check("imported GUID resolves exactly once", len(rows) == 1, {"id": object_id, "rows": rows})
            if len(rows) == 1:
                row = rows[0]
                check("imported GUID remains stable", _same_identity(row.get("id"), object_id), {"expected": object_id, "actual": row.get("id")})
                check(
                    "imported path matches returned target",
                    _same_identity(row.get("path"), target_path),
                    {"expected": target_path, "actual": row.get("path")},
                )
                if target.get("requested_type") is not None:
                    check(
                        "imported type matches request",
                        row.get("type") == target.get("requested_type"),
                        {"expected": target.get("requested_type"), "actual": row.get("type")},
                    )
                if target.get("notes_supplied") is True:
                    check(
                        "imported notes match request",
                        row.get("notes") == target.get("requested_notes"),
                        {"expected": target.get("requested_notes"), "actual": row.get("notes")},
                    )
    elif kind == "soundbank-inclusions-exact":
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
    elif kind == switch_assignment.VERIFICATION_KIND:
        switch_assignment.verify(
            plan,
            read_call=read_call,
            read_object=read_object,
            check=check,
            readbacks=readbacks,
        )
    else:
        raise OperationContractError("INVALID_PREVIEW", f"Unknown verification plan kind {kind!r}.")
    outcome = _verification(
        operation,
        assertions,
        readbacks,
        success_status=success_status,
        verification_strength=verification_strength,
        business_state_verified=business_state_verified,
        verification_scope=plan.get("verification_scope") if plan.get("source_copy_live_fields") is True or kind in {"blend-assignment", "soundbank-definition-exact"} else None,
    )

    if kind == "soundbank-definition-exact" and plan.get("verification_scope", {}).get("mode") == "result_schema_only":
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
            "The bounded native result and input/control safety checks were checked. Definition merge, inclusion preservation/removal and GameSync exclusion effects remain unverified. Do not replay the executed import.",
            outcome.verification_strength, False, plan.get("verification_scope"))
    if kind == "result-schema" and plan.get("uri") == PROFILER_ENABLE_DATA_URI:
        message = (
            "Wwise acknowledged the submitted capture-data directives; the native result schema was checked. "
            if outcome.ok else
            "The capture-data control result did not match its native result schema. "
        ) + PROFILER_CAPTURE_DATA_VERIFICATION["boundary"] + " Do not replay the executed control."
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
            outcome.readbacks, message, outcome.verification_strength, False,
            dict(PROFILER_CAPTURE_DATA_VERIFICATION))
    if kind == "blend-assignment" and not outcome.business_state_verified:
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
            "Blend assignment result and bounded observations were checked; complete effect remains unverified for the disclosed scope. Do not replay automatically.",
            outcome.verification_strength, False, plan["verification_scope"])
    if kind == 'authoring-layout-reset-observation':
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
            ('Native result schema checked and bounded post-reset state observed. Layout defaults, selection effects and unrelated-state preservation remain unverified under #188; do not replay automatically.'
             if outcome.ok else 'Reset result or required post-reset observations failed validation. Default-state effects remain unverified; do not replay automatically.'),
            outcome.verification_strength, outcome.business_state_verified)
    if kind in {"history-scoped-effect", "history-result-schema-only"}:
        message = ("Only the native result schema was checked. No effect expectation was selected; native history-entry identity, effects and preservation remain unobserved."
                   if kind == "history-result-schema-only" and outcome.ok else
                   "The owned receipt's scoped expected state matches. Native history-entry identity and effects outside this scope remain unobserved."
                   if outcome.ok else "The history result or scoped expected state could not be verified. Do not replay or compensate automatically.")
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
            outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified)
    if kind == 'console-project-process':
        if outcome.business_state_verified:
            if any(row.get('verification_scope') == 'saved_project_file_only' for row in outcome.readbacks):
                message = 'The saved project file confirms the requested platform name and base, project identity, and existing platforms and languages.'
            else:
                message = 'The requested Console command effects passed independent verification.'
        elif outcome.ok:
            message = 'The documented Console command outcome passed; file and project effects remain unverified.'
        elif any(row.get('kind') == 'cli-process-outcome' and row.get('reported_errors') is True
                 for row in outcome.readbacks):
            message = 'The Console command reported errors; partial effects are possible and execution must not be retried.'
        else:
            message = 'The Console command failed verification; inspect the retained checks and do not retry execution.'
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
            outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified)
    if kind == "profiler-capture-artifact":
        message = ("The exact authorized capture destination was created or content-changed and is nonempty. "
            if outcome.business_state_verified else
            "The exact authorized capture artifact could not be verified. Do not replay the executed save. ")
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
            message + "Native capture format validity, capture-data completeness, and unrelated file preservation remain unverified.",
            outcome.verification_strength, outcome.business_state_verified, plan["verification_scope"])
    if kind == 'tone-wav-artifact':
        message = ('The requested Tone output file creation could not be verified; do not retry execution.'
            if outcome.status == 'verification_failed' else
            'The exact owned Tone output file was created or rewritten. File contents and audio quality were not checked.')
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
            outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified,
            plan['verification_scope'])
    if kind == "authoring-project-create":
        message = ("The saved project artifact does not match the requested creation; do not replay the executed call."
            if outcome.status == "verification_failed" else
            "The saved project artifact matches the requested observable creation fields."
            if outcome.business_state_verified else
            "The saved project was observed; explicit-empty collection effects remain unresolved. Do not replay the executed call.")
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
            outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified)
    if kind == "transport-action-state":
        message = ("Requested transport states matched one bounded observation. Continuing playback, causality and an atomic all-transport snapshot are unverified."
            if outcome.business_state_verified else
            "The later transport observation did not establish every requested state. Transient playback may have ended before observation. State does not establish acoustic output or restart position. Do not replay the executed action.")
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
            outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified,
            {"comparison": "one_state_read_per_preview_target", "continuous_state_verified": False,
                "atomic_scope_verified": False, "causality_verified": False,
                "observation": next((dict(row) for row in outcome.readbacks if row.get("kind") == "transport-action-observation"), {})})
    if kind == "log-channel-effect":
        observation = next((dict(row) for row in outcome.readbacks if row.get("kind") == "log-channel-observation"), {"outcome": "malformed_control_result"})
        message = ("The requested log addition was delivered in one bounded execute-time event. Exclusive writer causation, individual entry identity and continuing channel contents are unverified."
            if outcome.business_state_verified and plan['console'] and plan.get('uri') == LOG_ADD_ITEM_URI else
            "The requested log effect was observed in one bounded channel comparison. Concurrent identical writers, individual entry identity and continuing channel state are unverified."
            if outcome.business_state_verified else
            "The log effect remains unverified; inspect the bounded channel observation. Missing or indistinguishable content does not prove the call never took effect. Do not replay the executed control.")
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
            outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified,
            {"log_observation": observation, "unrelated_channels": "not requested by the compiled native call; not independently observed"})
    if kind == "profiler-user-cursor":
        message = ("The user cursor matched the control's returned snapped time at one independent observation. "
            "Capture data completeness and a continuing cursor position are unverified."
            if outcome.business_state_verified else
            "The cursor was unavailable; its effect remains unverified. Do not replay the executed control."
            if outcome.status == "result_schema_checked" else
            "The control result or later user-cursor observation did not verify the cursor effect. "
            "A changed observation does not prove the control never took effect. Do not replay the executed control.")
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
            outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified,
            {"comparison": "one_user_cursor_read_against_returned_snapped_time",
                "continuing_cursor_position_verified": False,
                "cursor_observation": next((dict(row) for row in outcome.readbacks
                    if row.get("kind") == "profiler-user-cursor-observation"), {"outcome": "malformed_control_result"})})
    if kind == "remote-connection-state" and not outcome.business_state_verified:
        message = ("The requested remote target did not match independent observations; do not replay the executed transition."
            if outcome.status == "verification_failed" else
            "Connection state was observed; the exact requested remote target remains explicitly unresolved. Do not replay the executed transition.")
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions,
            outcome.readbacks, message, outcome.verification_strength, outcome.business_state_verified)
    return outcome


def _soundbank_input_file_proofs(
    plan: Mapping[str, Any],
    *,
    include_project: bool,
) -> list[Mapping[str, Any]]:
    project_context = plan.get("project_context")
    project_proof = project_context.get("project_file_proof") if isinstance(project_context, Mapping) else None
    project_seal = project_proof.get("proof_sha256") if isinstance(project_proof, Mapping) else None
    found: list[Mapping[str, Any]] = []
    seen: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, Mapping):
            if value.get("contract") == "waapi-skill.regular-file-proof/v1":
                seal = value.get("proof_sha256")
                if not isinstance(seal, str):
                    raise OperationContractError("INVALID_PREVIEW", "A SoundBank file proof lacks its SHA-256 seal.")
                if seal not in seen and (include_project or seal != project_seal):
                    seen.add(seal)
                    found.append(value)
                return
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(plan)
    return found


def _artifact_candidate_evidence(
    value: Any,
    before_snapshots: Sequence[Mapping[str, Any]],
    after_snapshots: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if not isinstance(value, str):
        return {"path": value, "after_nonempty": False, "created_or_modified": False, "error": "candidate path is not a string"}
    candidate = Path(value).resolve(strict=False)
    matches: list[tuple[int, Path, Mapping[str, Any], Mapping[str, Any]]] = []
    for index, before in enumerate(before_snapshots):
        if index >= len(after_snapshots):
            continue
        after = after_snapshots[index]
        if not isinstance(after, Mapping):
            continue
        root_value = before.get("resolved_root", before.get("root"))
        if not isinstance(root_value, str):
            continue
        root = Path(root_value).resolve(strict=False)
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        matches.append((len(root.parts), root, before, after))
    if not matches:
        return {
            "path": str(candidate),
            "after_nonempty": False,
            "created_or_modified": False,
            "error": "candidate is not represented by a reviewed artifact snapshot",
        }
    _, root, before, after = max(matches, key=lambda item: item[0])
    relative = candidate.relative_to(root).as_posix()

    def row(snapshot: Mapping[str, Any]) -> Mapping[str, Any] | None:
        files = snapshot.get("files")
        if not isinstance(files, list):
            return None
        for item in files:
            if isinstance(item, Mapping) and item.get("path") == relative:
                return item
        return None

    before_row = row(before)
    after_row = row(after)
    nonempty = bool(after_row and isinstance(after_row.get("size"), int) and after_row["size"] > 0)
    changed = bool(
        after_row
        and (
            before_row is None
            or before_row.get("size") != after_row.get("size")
            or before_row.get("sha256") != after_row.get("sha256")
        )
    )
    return {
        "path": str(candidate),
        "snapshot_root": str(root),
        "relative_path": relative,
        "before": None if before_row is None else dict(before_row),
        "after": None if after_row is None else dict(after_row),
        "after_nonempty": nonempty,
        "created_or_modified": changed,
    }


def _mapping_sequence(value: Any, *, field: str) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        raise OperationContractError("INVALID_ARGUMENT", f"{field} must be a JSON array.")
    if not all(isinstance(item, Mapping) for item in value):
        raise OperationContractError("INVALID_ARGUMENT", f"Every {field} item must be a JSON object.")
    return [dict(item) for item in value]


def _validate_import_source_control_option(
    arguments: Mapping[str, Any],
    *,
    version: str,
) -> None:
    try:
        normalize_auto_check_out_to_source_control(
            arguments.get("auto_check_out_to_source_control"),
            version=version,
            supplied="auto_check_out_to_source_control" in arguments,
        )
    except ImportContractError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details=exc.details,
        ) from exc


def _validate_nested_request_shape(
    operation: str,
    arguments: Mapping[str, Any],
    *,
    version: str,
) -> None:
    if operation == "object.copy" and "verify_saved_source" in arguments and type(arguments["verify_saved_source"]) is not bool:
        raise OperationContractError("INVALID_ARGUMENT", "verify_saved_source must be a boolean.")
    if operation == "ui.commands.execute":
        request = OperationRequest(
            OPERATION_REQUEST_CONTRACT,
            version,
            operation,
            dict(arguments),
        )
        _build_ui_command_operation_plan(request, arguments=arguments)
        return
    if operation == "ui.commands.unregister":
        owned_mode = "commands" in arguments
        existing_mode = (
            "command_ids" in arguments or "acknowledgement" in arguments
        )
        if owned_mode == existing_mode:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "ui.commands.unregister requires exactly one request mode: "
                "closed command descriptors, or command_ids plus acknowledgement.",
            )
        if existing_mode:
            if set(arguments) != {"command_ids", "acknowledgement"}:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "Existing-ID ui.commands.unregister accepts only command_ids and acknowledgement.",
                )
            request = OperationRequest(
                OPERATION_REQUEST_CONTRACT,
                version,
                operation,
                dict(arguments),
            )
            _build_ui_command_operation_plan(request, arguments=arguments)
            return
        if set(arguments) - {"commands", "source_authority"}:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                    "Descriptor-backed ui.commands.unregister accepts only commands and source_authority.",
            )
    if operation in {"ui.commands.register", "ui.commands.unregister"}:
        context_operation = operation
        raw_commands = arguments.get("commands")
        if (
            not isinstance(raw_commands, list)
            or not 1 <= len(raw_commands) <= UI_COMMAND_MAX_COMMANDS
            or not all(isinstance(item, Mapping) for item in raw_commands)
        ):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                f"{context_operation} commands must contain 1-"
                f"{UI_COMMAND_MAX_COMMANDS} JSON objects.",
            )
        for index, raw_command in enumerate(raw_commands):
            command = dict(raw_command)
            _require_exact_keys(
                command,
                required=("id", "display_name", "handler"),
                optional=(
                    "context_menu",
                    "default_shortcut",
                    "main_menu",
                ),
                context=f"{context_operation} commands[{index}]",
            )
            handler = command.get("handler")
            if not isinstance(handler, Mapping):
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    f"{context_operation} commands[{index}].handler must be a JSON object.",
                )
            kind = handler.get("kind")
            optional_by_kind = {
                "notification": (),
                "program": (
                    "argument_tokens",
                    "program_path",
                    "redirect_outputs",
                    "start_mode",
                    "working_directory",
                ),
                "lua_script": (
                    "argument_tokens",
                    "lua_module_directories",
                    "lua_script_path",
                    "lua_selected_return",
                    "start_mode",
                    "working_directory",
                ),
            }
            if kind not in optional_by_kind:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    f"{context_operation} commands[{index}].handler.kind is unsupported.",
                    details={"kind": kind},
                )
            if kind == "lua_script" and version not in UI_COMMAND_LUA_VERSIONS:
                raise OperationContractError(
                    "UNAVAILABLE_IN_VERSION",
                    f"{context_operation} lua_script handlers are not available in Wwise {version}.",
                    details={
                        "version": version,
                        "supported_versions": sorted(UI_COMMAND_LUA_VERSIONS),
                    },
                )
            required = (
                ("kind", "program_path")
                if kind == "program"
                else (
                    ("kind", "lua_script_path")
                    if kind == "lua_script"
                    else ("kind",)
                )
            )
            _require_exact_keys(
                handler,
                required=required,
                optional=tuple(
                    field_name
                    for field_name in optional_by_kind[str(kind)]
                    if field_name not in required
                ),
                context=f"{context_operation} commands[{index}].handler",
            )
            for field_name, required, optional in (
                (
                    "context_menu",
                    (),
                    ("base_path", "enabled_for", "visible_for"),
                ),
                ("main_menu", ("base_path",), ()),
            ):
                value = command.get(field_name)
                if value is None:
                    continue
                if not isinstance(value, Mapping):
                    raise OperationContractError(
                        "INVALID_ARGUMENT",
                        f"{context_operation} commands[{index}].{field_name} must be a JSON object.",
                    )
                _require_exact_keys(
                    value,
                    required=required,
                    optional=optional,
                    context=(
                        f"{context_operation} commands[{index}].{field_name}"
                    ),
                )
        requires_source_authority = any(
            isinstance(command.get("handler"), Mapping)
            and command["handler"].get("kind") in {"program", "lua_script"}
            for command in raw_commands
        )
        authority = arguments.get("source_authority")
        if requires_source_authority and authority is None:
            raise OperationContractError(
                "SOURCE_AUTHORITY_REQUIRED",
                f"{context_operation} requires source_authority for Program or Lua handlers.",
                details={"expected": UI_COMMAND_SOURCE_AUTHORITY},
            )
        if authority is not None and authority != UI_COMMAND_SOURCE_AUTHORITY:
            raise OperationContractError(
                "INVALID_SOURCE_AUTHORITY",
                f"{context_operation} source_authority uses an unknown assertion.",
                details={"expected": UI_COMMAND_SOURCE_AUTHORITY},
            )
        return
    if operation in {"lua.executeCliFile", "lua.executeCoreFile"}:
        try:
            seal_isolated_lua_file(
                arguments.get("script_file"),
                io_root=arguments.get("io_root"),
                source_authority=arguments.get("source_authority"),
            )
            normalize_lua_wa_args(
                arguments.get("wa_args"),
                reserved_fields=(
                    CLI_LUA_RESERVED_FIELDS
                    if operation == "lua.executeCliFile"
                    else CORE_LUA_RESERVED_FIELDS
                ),
            )
        except DebugLuaContractError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details=exc.details,
            ) from exc
        if "watchdog_seconds" in arguments:
            watchdog = arguments.get("watchdog_seconds")
            if (
                operation != "lua.executeCliFile"
                or version not in {"2024.1", "2025.1"}
            ):
                raise OperationContractError(
                    "UNAVAILABLE_IN_VERSION",
                    "watchdog_seconds is available only for lua.executeCliFile in Wwise 2024.1-2025.1.",
                    details={"operation": operation, "version": version},
                )
            if isinstance(watchdog, bool) or not isinstance(watchdog, int) or watchdog < 0:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "watchdog_seconds must be a non-negative integer.",
                )
        return
    if operation == "lua.executeCoreInline":
        try:
            seal_inline_lua_source(
                arguments.get("lua_code"),
                io_root=arguments.get("io_root"),
                source_authority=arguments.get("source_authority"),
            )
            normalize_lua_wa_args(
                arguments.get("wa_args"),
                reserved_fields=CORE_LUA_RESERVED_FIELDS,
            )
        except DebugLuaContractError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details=exc.details,
            ) from exc
        return
    if operation in {"debug.setAsserts", "debug.setAutomationMode"}:
        if not isinstance(arguments.get("enable"), bool):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                f"{operation} enable must be a JSON boolean.",
            )
        return
    if operation in {
        "debug.restartWaapiServers",
        "debug.testAssert",
        "debug.testCrash",
    }:
        if arguments:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                f"{operation} accepts no caller-authored native fields.",
            )
        return
    if operation == "audio.import":
        import_items = _mapping_sequence(arguments.get("imports"), field="imports")
        scopes: list[tuple[str, Mapping[str, Any]]] = []
        defaults = arguments.get("defaults")
        if defaults is not None:
            if not isinstance(defaults, Mapping):
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "audio.import defaults must be a JSON object.",
                )
            _require_exact_keys(
                defaults,
                required=(),
                optional=IMPORT_ITEM_OPTIONAL_FIELDS,
                context="audio.import defaults",
            )
            scopes.append(("audio.import defaults", defaults))
        for index, item in enumerate(import_items):
            _require_exact_keys(
                item,
                required=IMPORT_ITEM_REQUIRED_FIELDS,
                optional=IMPORT_ITEM_OPTIONAL_FIELDS,
                context=f"audio.import imports[{index}]",
            )
            scopes.append((f"audio.import imports[{index}]", item))
        for scope_name, item in scopes:
            event = item.get("event")
            if event is not None:
                if not isinstance(event, Mapping):
                    raise OperationContractError(
                        "INVALID_ARGUMENT",
                        f"{scope_name}.event must be a structured JSON object.",
                    )
                _require_exact_keys(
                    event,
                    required=("path",),
                    optional=("action",),
                    context=f"{scope_name}.event",
                )
            if "import_location" in item:
                _validate_identity_payload_shape(
                    item.get("import_location"),
                    role=f"{scope_name}.import_location",
                )
            references = item.get("references", [])
            if references is not None:
                if not isinstance(references, list):
                    raise OperationContractError(
                        "INVALID_ARGUMENT",
                        f"{scope_name}.references must be a JSON array.",
                    )
                for reference_index, reference in enumerate(references):
                    if not isinstance(reference, Mapping):
                        raise OperationContractError(
                            "INVALID_ARGUMENT",
                            f"{scope_name}.references[{reference_index}] must be a JSON object.",
                        )
                    _validate_identity_payload_shape(
                        reference.get("target"),
                        role=f"{scope_name}.references[{reference_index}].target",
                    )
        _validate_import_source_control_option(arguments, version=version)
        return
    if operation == "audio.importTabDelimited":
        _validate_identity_payload_shape(arguments.get("import_location"), role="import_location")
        _validate_import_source_control_option(arguments, version=version)
        return
    if operation == "ui.captureScreen":
        if "view_name" in arguments:
            _non_empty_string(arguments.get("view_name"), field="view_name")
        if "view_channel" in arguments:
            channel = arguments.get("view_channel")
            if isinstance(channel, bool) or not isinstance(channel, int) or not 1 <= channel <= 4:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "ui.captureScreen view_channel must be an integer from 1 through 4.",
                )
        if "rect" in arguments:
            rect = arguments.get("rect")
            if not isinstance(rect, Mapping):
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "ui.captureScreen rect must be a JSON object.",
                )
            _require_exact_keys(
                rect,
                required=("x", "y", "width", "height"),
                context="ui.captureScreen rect",
            )
            for field_name in ("x", "y", "width", "height"):
                value = rect.get(field_name)
                minimum = 1 if field_name in {"width", "height"} else 0
                if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                    raise OperationContractError(
                        "INVALID_ARGUMENT",
                        f"ui.captureScreen rect.{field_name} must be an integer >= {minimum}.",
                    )
        return
    if operation == "object.createPlugin":
        _validate_identity_payload_shape(arguments.get("target"), role="target")
        try:
            normalize_plugin_creation(arguments.get("plugin"))
        except PluginOperationContractError as exc:
            _raise_plugin_operation_error(exc)
        return
    if operation == "object.create":
        _validate_identity_payload_shape(arguments.get("parent"), role="parent")
        conflict = arguments.get("on_name_conflict", "fail")
        if "platform" in arguments:
            _non_empty_string(arguments.get("platform"), field="platform")
        if "list" in arguments:
            try:
                normalize_object_list_name(
                    arguments.get("list"),
                    request_path="$.arguments.list",
                )
            except ObjectOperationContractError as exc:
                raise OperationContractError(
                    exc.error_code,
                    str(exc),
                    details=exc.details,
                ) from exc
            if conflict == "replace":
                raise OperationContractError(
                    "LIST_REPLACE_REQUIRES_OBJECT_SET",
                    "object.create list insertion does not expose destructive replace; use a closed object.set list with list_mode=replaceAll.",
                )
        replace_owned_root_supplied = "replace_owned_root" in arguments
        if conflict == "replace":
            if not replace_owned_root_supplied:
                raise OperationContractError(
                    "REPLACE_OWNERSHIP_REQUIRED",
                    "object.create with on_name_conflict=replace requires replace_owned_root.",
                )
            _validate_identity_payload_shape(
                arguments.get("replace_owned_root"),
                role="replace_owned_root",
            )
        elif replace_owned_root_supplied:
            raise OperationContractError(
                "REPLACE_OWNERSHIP_NOT_ALLOWED",
                "replace_owned_root is accepted only when object.create uses on_name_conflict=replace.",
                details={"on_name_conflict": conflict},
            )
        node = {
            key: arguments[key]
            for key in ("type", "name", "notes", "properties", "references", "children")
            if key in arguments
        }
        try:
            normalized = normalize_object_tree(
                node,
                on_name_conflict=conflict,
                replace_owned=replace_owned_root_supplied,
            )
            if any(isinstance(reference.target, (tuple, ObjectCurveDescriptor)) for item in normalized.nodes for reference in item.references):
                raise OperationContractError("NATIVE_VALUE_UNION_UNAVAILABLE", "Pinned object.create propertyValue accepts scalar references or null, never arrays or inline curves.")
        except ObjectOperationContractError as exc:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        return
    if operation == "object.delete":
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        try:
            normalize_auto_check_out_to_source_control(
                arguments.get("auto_check_out_to_source_control"),
                version=version,
                supplied="auto_check_out_to_source_control" in arguments,
            )
        except ImportContractError as exc:
            raise OperationContractError(
                exc.error_code,
                str(exc),
                details=exc.details,
            ) from exc
        return
    if operation in {"object.setName", "object.setNotes"}:
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        return
    if operation in {"object.setProperty", "object.setReference"}:
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        if (
            operation == "object.setReference"
            and arguments.get("target") is not None
        ):
            _validate_identity_payload_shape(arguments.get("target"), role="target")
        if "platform" in arguments:
            _non_empty_string(arguments.get("platform"), field="platform")
        return
    if operation == "object.setLinked":
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        _non_empty_string(arguments.get("property"), field="property")
        _non_empty_string(arguments.get("platform"), field="platform")
        if not isinstance(arguments.get("linked"), bool):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "object.setLinked linked must be a JSON boolean.",
            )
        return
    if operation == "object.setRTPC":
        _validate_identity_payload_shape(arguments.get("object"), role="object")
        owned = isinstance(arguments.get("control_input"), Mapping) and "new_control_input" in arguments["control_input"]
        if not owned:
            _validate_identity_payload_shape(arguments.get("control_input"), role="control_input")
        if owned:
            paths = ["$.objects[0].lists[0].objects[0]", "$.objects[0].lists[0].objects[0].control_input"]
            bindings = arguments.get("graph_result_bindings")
            if not isinstance(bindings, list) or [row.get("request_path") for row in bindings] != paths:
                raise OperationContractError("PLANNED_REFERENCE_BINDING_INVALID", "New named RTPC outcomes require their exact graph occurrence bindings.")
        elif "graph_result_bindings" in arguments:
            raise OperationContractError("PLANNED_REFERENCE_BINDING_INVALID", "Existing-input named RTPC updates retain their exact identity contract.")
        mode = arguments.get("mode", "add_or_replace")
        if mode not in {"add", "add_or_replace"}:
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "object.setRTPC mode must be add or add_or_replace.",
                details={"mode": mode},
            )
        descriptor_payload = {
            "property": arguments.get("property"),
            "control_input": arguments.get("control_input"),
            "points": arguments.get("points"),
            **({"notes": arguments.get("notes")} if "notes" in arguments else {}),
        }
        try:
            normalize_rtpc_descriptors(
                [descriptor_payload],
                request_path="$.arguments.rtpcs",
                max_rtpcs=1,
            )
        except ObjectOperationContractError as exc:
            raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        return
    if operation == "object.set":
        raw_objects = _mapping_sequence(arguments.get("objects"), field="objects")
        if not raw_objects:
            raise OperationContractError(
                "INVALID_SCOPE",
                "object.set requires at least one existing target object.",
            )
        if len(raw_objects) > 32:
            raise OperationContractError(
                "LIMIT_EXCEEDED",
                "object.set supports at most 32 existing target objects per request.",
                details={"count": len(raw_objects), "limit": 32},
            )
        conflict = arguments.get("on_name_conflict", "fail")
        list_mode = arguments.get("list_mode", "append")
        if "platform" in arguments:
            _non_empty_string(arguments.get("platform"), field="platform")
        descriptor_keys: set[bytes] = set()
        total_nodes = len(raw_objects)
        saw_list_assignment = False
        for index, item in enumerate(raw_objects):
            _require_exact_keys(
                item,
                required=("object",),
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
                    "music_playlist",
                    "music_transitions",
                ),
                context=f"object.set objects[{index}]",
            )
            _validate_identity_payload_shape(item.get("object"), role=f"objects[{index}].object")
            if "platform" in item:
                _non_empty_string(item.get("platform"), field=f"objects[{index}].platform")
            row_conflict = item.get("on_name_conflict", conflict)
            row_list_mode = item.get("list_mode", list_mode)
            descriptor_key = canonical_json_bytes(item.get("object"))
            if descriptor_key in descriptor_keys:
                raise OperationContractError(
                    "DUPLICATE_TARGET",
                    "object.set target identity descriptors must be unique.",
                    details={"index": index, "identity": item.get("object")},
                )
            descriptor_keys.add(descriptor_key)
            if not any(
                field in item
                for field in (
                    "name",
                    "notes",
                    "properties",
                    "references",
                    "import",
                    "children",
                    "lists",
                    "music_playlist",
                    "music_transitions",
                )
            ):
                raise OperationContractError(
                    "NO_OP",
                    f"object.set objects[{index}] must request at least one field, child, or list change.",
                )
            if "music_transitions" in item:
                if len(raw_objects) != 1 or set(item) != {"object", "music_transitions"} or set(arguments) != {"objects"}:
                    raise OperationContractError("MUSIC_TRANSITION_STANDALONE_REQUIRED",
                        "A TransitionRoot/rule declaration requires one existing owner and its own transaction.")
                from .music_transitions import validate_descriptor as validate_transitions
                total_nodes += validate_transitions(item["music_transitions"], version)
            if "music_playlist" in item:
                if len(raw_objects) != 1 or set(item) != {"object", "music_playlist"} or set(arguments) != {"objects"}:
                    raise OperationContractError("MUSIC_PLAYLIST_STANDALONE_REQUIRED",
                        "A complete Music Playlist declaration requires one existing owner and its own transaction.")
                from .music_playlist import validate_descriptor
                total_nodes += validate_descriptor(item["music_playlist"], version)
            try:
                normalize_property_descriptors(
                    item.get("properties", []),
                    request_path=f"$.objects[{index}].properties",
                )
                normalized_references = normalize_reference_descriptors(
                    item.get("references", []),
                    request_path=f"$.objects[{index}].references",
                    allow_unions=True,
                )
                total_nodes += sum(isinstance(reference.target, (ObjectCurveDescriptor, OwnedControlInputDescriptor)) for reference in normalized_references)
                if "import" in item:
                    if version not in OBJECT_SET_IMPORT_VERSIONS:
                        raise OperationContractError(
                            "VERSION_BEHAVIOR_BOUNDARY",
                            "object.set import is available only in Wwise 2023.1-2025.1.",
                            details={"version": version},
                        )
                    normalize_object_import(
                        item.get("import"),
                        request_path=f"$.objects[{index}].import",
                    )
                forest = normalize_object_forest(
                    item.get("children", []),
                    on_name_conflict=row_conflict,
                    replace_owned=row_conflict == "replace",
                    base_path=f"$.objects[{index}].children",
                    allow_platform=True,
                    allow_language=True,
                    allow_import=version in OBJECT_SET_IMPORT_VERSIONS,
                )
                total_nodes += len(forest.nodes) + sum(isinstance(reference.target, ObjectCurveDescriptor)
                    for node in forest.nodes for reference in node.references)
                lists = normalize_object_lists(
                    item.get("lists", []),
                    request_path=f"$.objects[{index}].lists",
                    allow_platform=True,
                    allow_language=True,
                    allow_import=version in OBJECT_SET_IMPORT_VERSIONS,
                )
                nested_lists = [descriptor for node in [*forest.nodes, *(node for descriptor in lists for node in descriptor.nodes)] for descriptor in node.lists]
                list_nodes = sum(len(descriptor.nodes) for descriptor in lists)
                total_nodes += list_nodes + sum(isinstance(reference.target, ObjectCurveDescriptor)
                    for descriptor in lists for node in descriptor.nodes for reference in node.references)
                all_references = [*normalized_references,
                    *(reference for node in forest.nodes for reference in node.references),
                    *(reference for descriptor in lists for node in descriptor.nodes for reference in node.references)]
                reference_lists = any(isinstance(reference.target, tuple) for reference in all_references)
                saw_list_assignment = saw_list_assignment or bool(lists) or bool(nested_lists) or reference_lists
                if version not in OBJECT_SET_REFERENCE_ARRAY_VERSIONS and any(
                    isinstance(reference.target, tuple) for reference in all_references
                ):
                    raise OperationContractError("NATIVE_VALUE_UNION_UNAVAILABLE",
                        "String reference arrays require the pinned object.set 2023.1-2025.1 alternative; the recursive owned objectArray is a separate branch.")
                if row_list_mode == "append" and any(
                    not descriptor.objects for descriptor in lists
                ):
                    raise OperationContractError(
                        "NO_OP",
                        f"object.set objects[{index}] append lists must contain at least one object.",
                    )
                if (
                    item.get("list_mode") == "replaceAll"
                    and not lists and not nested_lists and not reference_lists
                ):
                    raise OperationContractError(
                        "NO_OP",
                        f"object.set objects[{index}] list_mode=replaceAll requires one closed List assignment (owned objects or documented references).",
                    )
            except ObjectOperationContractError as exc:
                raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
        if list_mode == "replaceAll" and not saw_list_assignment:
            raise OperationContractError(
                "NO_OP",
                "object.set list_mode=replaceAll requires at least one closed List assignment (owned objects or documented references).",
            )
        if total_nodes > DEFAULT_MAX_NODES:
            raise OperationContractError(
                "NODE_LIMIT_EXCEEDED",
                "object.set target and child nodes exceed the single bounded result budget.",
                details={"count": total_nodes, "limit": DEFAULT_MAX_NODES},
            )
        return
    if operation == "soundbank.generate":
        soundbanks = _mapping_sequence(arguments.get("soundbanks"), field="soundbanks")
        artifact_expectations: list[str] = []
        for bank_index, bank in enumerate(soundbanks):
            _require_exact_keys(
                bank,
                required=("name", "artifact_expectation"),
                optional=("events", "aux_busses", "inclusions", "rebuild", "temporary"),
                context=f"soundbank.generate soundbanks[{bank_index}]",
            )
            artifact_expectation = bank.get("artifact_expectation")
            if artifact_expectation not in {
                "nonlocalized",
                "localized",
                "mixed",
            }:
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "soundbank.generate soundbanks[] artifact_expectation must "
                    "be nonlocalized, localized, or mixed.",
                    details={
                        "index": bank_index,
                        "actual": artifact_expectation,
                    },
                )
            if "temporary" in bank and not isinstance(bank["temporary"], bool):
                raise OperationContractError("INVALID_ARGUMENT", "temporary must be boolean.")
            artifact_expectations.append(str(artifact_expectation))
            for field_name in ("events", "aux_busses"):
                if field_name not in bank:
                    continue
                values = bank.get(field_name)
                if not isinstance(values, list):
                    raise OperationContractError("INVALID_ARGUMENT", f"soundbanks[{bank_index}].{field_name} must be an array.")
                for value_index, value in enumerate(values):
                    _validate_identity_payload_shape(
                        value,
                        role=f"soundbanks[{bank_index}].{field_name}[{value_index}]",
                    )
        if "all_user_bank_expectations" in arguments:
            if "all_user_soundbanks" not in arguments:
                raise OperationContractError("INVALID_SCOPE", "Bank artifact overrides require all-user scope.")
            overrides = _mapping_sequence(arguments["all_user_bank_expectations"], field="all_user_bank_expectations")
            if len(overrides) > 64:
                raise OperationContractError("LIMIT_EXCEEDED", "All-user artifact overrides exceed the 64-bank bound.")
            for index, override in enumerate(overrides):
                _require_exact_keys(override, required=("soundbank", "artifact_expectation"),
                    context=f"all_user_bank_expectations[{index}]")
                _validate_identity_payload_shape(override["soundbank"], role=f"all_user_bank_expectations[{index}].soundbank")
                if override["artifact_expectation"] not in {"nonlocalized", "localized", "mixed"}:
                    raise OperationContractError("INVALID_ARGUMENT", "Bank artifact override needs a disclosed layout.")
                artifact_expectations.append(override["artifact_expectation"])
        for field in ("skip_languages", "write_to_disk"):
            if field in arguments and not isinstance(arguments[field], bool):
                raise OperationContractError("INVALID_ARGUMENT", f"{field} must be a boolean.")
        if arguments.get("skip_languages") is True and any(
            mode in {"localized", "mixed"} for mode in artifact_expectations
        ):
            raise OperationContractError("INVALID_SCOPE", "Localized artifact expectations conflict with skip_languages=true.")
        languages = arguments.get("languages", [])
        if not isinstance(languages, list) or not all(isinstance(language, str) and language.strip() for language in languages):
            raise OperationContractError("INVALID_ARGUMENT", "languages must be a bounded list of nonempty project language names or IDs.")
        if any(language.casefold() == "sfx" for language in languages):
            raise OperationContractError("INVALID_SCOPE", "SFX is not a localized project language.")
        all_mode = arguments.get("all_user_soundbanks")
        if not soundbanks and all_mode not in {"nonlocalized", "localized", "mixed"}:
            raise OperationContractError("INVALID_SCOPE", "An empty bank list requires explicit all_user_soundbanks scope.")
        if soundbanks and all_mode is not None:
            raise OperationContractError("INVALID_SCOPE", "All-user scope cannot be combined with selected banks.")
        return
    if operation == "soundbank.convertExternalSources":
        for index, row in enumerate(_mapping_sequence(arguments.get("sources"), field="sources")):
            _require_exact_keys(
                row,
                required=("input", "platform"),
                optional=("output",),
                context=f"soundbank.convertExternalSources sources[{index}]",
            )
        return
    if operation == "soundbank.processDefinitionFiles":
        files = arguments.get("files")
        if not isinstance(files, list) or not files or not all(isinstance(item, str) for item in files):
            raise OperationContractError(
                "INVALID_ARGUMENT",
                "soundbank.processDefinitionFiles files must be a non-empty JSON string array.",
            )
        return
    if operation == "soundbank.setInclusions":
        _validate_identity_payload_shape(arguments.get("soundbank"), role="soundbank")
        for index, item in enumerate(_mapping_sequence(arguments.get("inclusions"), field="inclusions")):
            _require_exact_keys(item, required=("object", "filters"), context=f"inclusions[{index}]")
            _validate_identity_payload_shape(item.get("object"), role=f"inclusions[{index}].object")
        return
    if operation in SWITCH_ASSIGNMENT_BUSINESS_OPERATIONS:
        for field_name in switch_assignment.ROLES:
            _validate_identity_payload_shape(arguments.get(field_name), role=field_name)
        return


def _canonical_import_target_paths(object_path: str, *, version: str) -> tuple[str, str]:
    if not object_path.startswith("\\") or object_path.endswith("\\"):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "audio.import object_path must be an absolute Wwise object path with a final object name.",
            details={"object_path": object_path},
        )
    raw_segments = object_path[1:].split("\\")
    if len(raw_segments) < 3 or any(not segment or segment in {".", ".."} for segment in raw_segments):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "audio.import object_path must name a direct target below a live writable parent.",
            details={"object_path": object_path},
        )
    canonical_segments: list[str] = []
    for segment in raw_segments:
        if segment.startswith("<"):
            match = _TYPED_PATH_SEGMENT.fullmatch(segment)
            if match is None or not match.group(1).strip():
                raise OperationContractError(
                    "INVALID_ARGUMENT",
                    "Typed Wwise path segments must use <Type>Name.",
                    details={"object_path": object_path, "segment": segment},
                )
            canonical_segments.append(match.group(1))
        else:
            canonical_segments.append(segment)
    if any(not segment or segment in {".", ".."} for segment in canonical_segments):
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "Typed Wwise path segments must not normalize to empty, dot, or dot-dot names.",
            details={"object_path": object_path, "canonical_segments": canonical_segments},
        )
    try:
        allowed_roots = allowed_import_hierarchy_roots(version)
    except ImportContractError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details=exc.details,
        ) from exc
    if canonical_segments[0] not in allowed_roots:
        raise OperationContractError(
            "INVALID_TARGET",
            f"The closed audio.import operation does not allow {canonical_segments[0]!r} in Wwise {version}.",
            details={
                "version": version,
                "management_root": canonical_segments[0],
                "allowed_roots": list(allowed_roots),
            },
        )
    target_path = "\\" + "\\".join(canonical_segments)
    parent_path = "\\" + "\\".join(canonical_segments[:-1])
    return target_path, parent_path


def _require_import_parent(
    parent: ResolvedObject,
    *,
    index: int,
    version: str,
) -> None:
    parent_type = parent.row.get("type")
    parent_path = parent.row.get("path")
    allowed_types = (
        IMPORT_WRITABLE_PARENT_TYPES
        | IMPORT_REFLECTED_WRITABLE_PARENT_TYPES_BY_VERSION.get(
            version,
            frozenset(),
        )
    )
    if parent_type not in allowed_types or not isinstance(parent_path, str):
        raise OperationContractError(
            "INVALID_TARGET_TYPE",
            "audio.import requires a live writable audio hierarchy parent container.",
            details={
                "index": index,
                "version": version,
                "allowed_types": sorted(allowed_types),
                "parent": parent.as_dict(),
            },
        )


def _regular_file_proof(value: Any, *, field: str) -> dict[str, Any]:
    path_text = _non_empty_string(value, field=field)
    path = Path(path_text)
    if not path.is_absolute():
        raise OperationContractError("INVALID_FILE", f"{field} must be an absolute path.", details={"path": path_text})
    try:
        path_lstat = path.lstat()
    except OSError as exc:
        raise OperationContractError("INVALID_FILE", f"{field} is not accessible.", details={"path": path_text, "error": str(exc)}) from exc
    if not stat.S_ISREG(path_lstat.st_mode):
        raise OperationContractError(
            "INVALID_FILE",
            f"{field} must identify a regular file, not a directory, device, or symbolic link.",
            details={"path": path_text},
        )
    try:
        canonical = path.resolve(strict=True)
    except OSError as exc:
        raise OperationContractError("INVALID_FILE", f"{field} could not be resolved.", details={"path": path_text, "error": str(exc)}) from exc
    digest = hashlib.sha256()
    try:
        with canonical.open("rb") as handle:
            before = stat_result = os.fstat(handle.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise OperationContractError("INVALID_FILE", f"{field} must identify a regular file.", details={"path": str(canonical)})
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
            after = os.fstat(handle.fileno())
    except OperationContractError:
        raise
    except OSError as exc:
        raise OperationContractError("INVALID_FILE", f"{field} could not be hashed.", details={"path": str(canonical), "error": str(exc)}) from exc
    if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
        raise OperationContractError("FILE_CHANGED", f"{field} changed while its preview proof was being captured.", details={"path": str(canonical)})
    return {"path": str(canonical), "size": stat_result.st_size, "sha256": digest.hexdigest()}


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


def _log_entry_is_error(row: Mapping[str, Any]) -> bool:
    severity = row.get("severity")
    return isinstance(severity, str) and ("error" in severity.casefold() or "fatal" in severity.casefold())


def _audio_import_log_entry_is_well_formed(row: Mapping[str, Any]) -> bool:
    severity = row.get("severity")
    message = row.get("message")
    index = row.get("index")
    recognized = {"normal", "message", "warning", "error", "fatal", "fatal error"}
    return (
        isinstance(severity, str)
        and severity.casefold() in recognized
        and isinstance(message, str)
        and (index is None or (not isinstance(index, bool) and isinstance(index, (int, float))))
    )


def _import_object_type_matches(actual: Any, requested: Any) -> bool:
    actual_token = _object_type_token(actual)
    requested_token = _object_type_token(requested)
    aliases: Mapping[str, frozenset[str]] = {
        "actormixer": frozenset({"actormixer", "propertycontainer"}),
        "propertycontainer": frozenset({"actormixer", "propertycontainer"}),
        "blendcontainer": frozenset({"blendcontainer"}),
        "folder": frozenset({"folder"}),
        "musicplaylistcontainer": frozenset({"musicranseqcntr", "musicplaylistcontainer"}),
        "musicranseqcntr": frozenset({"musicranseqcntr", "musicplaylistcontainer"}),
        "musicsegment": frozenset({"musicsegment"}),
        "musicswitchcontainer": frozenset({"musicswitchcontainer"}),
        "musictrack": frozenset({"musictrack"}),
        "randomcontainer": frozenset({"randomsequencecontainer"}),
        "sequencecontainer": frozenset({"randomsequencecontainer"}),
        "randomsequencecontainer": frozenset({"randomsequencecontainer"}),
        "sound": frozenset({"sound"}),
        "soundsfx": frozenset({"sound"}),
        "soundvoice": frozenset({"sound"}),
        "switchcontainer": frozenset({"switchcontainer"}),
        "virtualfolder": frozenset({"folder", "virtualfolder"}),
    }
    return actual_token in aliases.get(requested_token, frozenset({requested_token}))


def _valid_transport_id(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and 0 <= value <= 0xFFFFFFFF


def _transport_list_rows(result: Mapping[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    value = result.get("list")
    if not isinstance(value, list) or not all(isinstance(item, Mapping) for item in value):
        return [], False
    rows = [dict(item) for item in value]
    return rows, all(_valid_transport_id(row.get("transport")) for row in rows)


_UNAVAILABLE_VERSION_SCHEMA = object()


def _project_supported_version_contract(value: Any, *, version: str) -> Any:
    """Remove Registry schema nodes that do not belong to one exact lane."""

    if isinstance(value, Mapping):
        supported = value.get("supported_versions")
        if supported is not None:
            if not isinstance(supported, list) or not all(
                isinstance(item, str) for item in supported
            ):
                raise RuntimeError("Registry supported_versions must be a string array")
            if version not in supported:
                return _UNAVAILABLE_VERSION_SCHEMA
        projected: dict[str, Any] = {}
        for key, item in value.items():
            child = _project_supported_version_contract(item, version=version)
            if child is not _UNAVAILABLE_VERSION_SCHEMA:
                projected[str(key)] = child
        properties = projected.get("properties")
        if isinstance(properties, Mapping):
            allowed = set(properties)
            for keyword in ("required", "optional"):
                names = projected.get(keyword)
                if isinstance(names, list):
                    projected[keyword] = [name for name in names if name in allowed]
        return projected
    if isinstance(value, list):
        projected_items = []
        for item in value:
            child = _project_supported_version_contract(item, version=version)
            if child is not _UNAVAILABLE_VERSION_SCHEMA:
                projected_items.append(child)
        return projected_items
    return value


def _operation_argument_contract(
    operation: str,
    value: Mapping[str, Any],
    *,
    version: str | None,
) -> dict[str, Any]:
    contract = _json_mapping(value)
    if version is not None and operation in {
        "object.set",
        "audio.importTabDelimited",
        "lua.executeCliFile",
        "lua.executeCoreFile",
        "lua.executeCoreInline",
        "ui.commands.register",
        "ui.commands.unregister",
    }:
        projected = _project_supported_version_contract(contract, version=version)
        if not isinstance(projected, dict):  # pragma: no cover - root invariant
            raise RuntimeError("Operation argument contract is unavailable in its own version lane")
        contract = projected
    if operation == "waapi.undoGroup":
        # The normal Composer owns child-operation discovery and typed facts.
        # The canonical Registry records only Gateway-generated bound requests;
        # it never exposes native URI/args/options as a public child grammar.
        return contract
    if operation == "object.create":
        contract["default_container_parent_contract"] = (
            operation_object_create._object_create_default_container_parent_contract(version=version)
        )
        contract["same_name_merge_path_contract"] = (
            operation_object_create._object_create_same_name_merge_path_contract(version=version)
        )
        return contract
    if operation == "object.set":
        contract["default_container_target_contract"] = (
            _object_set_default_container_target_contract(version=version)
        )
        return contract
    if operation != "audio.import":
        return contract

    path_contract = _audio_import_object_path_contract(version=version)
    try:
        properties = contract["properties"]
        item_properties = properties["imports"]["items"]["properties"]
        default_properties = properties["defaults"]["properties"]
        item_properties["object_path"]["path_contract"] = _json_mapping(
            path_contract
        )
        default_properties["object_path"]["path_contract"] = _json_mapping(
            path_contract
        )
    except (KeyError, TypeError) as exc:
        raise RuntimeError(
            "audio.import operation schema no longer exposes both object_path fields"
        ) from exc
    return contract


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


def _audio_import_object_path_contract(
    *,
    version: str | None,
) -> dict[str, Any]:
    resolved_target: dict[str, Any] = {
        "minimum_segments": 3,
        "hierarchy_root_case_sensitive": True,
    }
    if version is None:
        resolved_target["allowed_hierarchy_roots_by_version"] = {
            lane: list(allowed_import_hierarchy_roots(lane))
            for lane in SUPPORTED_WWISE_VERSION_KEYS
        }
    else:
        resolved_target["wwise_version"] = version
        resolved_target["allowed_hierarchy_roots"] = list(
            allowed_import_hierarchy_roots(version)
        )
    return {
        "contract": "waapi-skill.audio-import-object-path/v1",
        "resolved_target": resolved_target,
        "absolute_form": True,
        "import_location_selection": {
            "wire_significant": True,
            "absolute_object_path": {
                "ordinary_action": "omit",
                "infer_from_common_parent": False,
                "include_only_when_user_explicitly_requests_native_field": True,
            },
            "relative_object_path": {
                "requires_effective_import_location": True,
                "effective_sources": [
                    "$.arguments.imports[].import_location",
                    "$.arguments.defaults.import_location",
                ],
            },
        },
        "relative_form": {
            "allowed": True,
            "requires_effective_import_location": True,
        },
    }


__all__ = [
    "COMPOSER_INPUT_MODE",
    "BUSINESS_DECLARATION_INPUT_MODE",
    "audio_import_business_contract",
    "INLINE_TYPED_INPUT_MODE",
    "CONDITIONAL_LOCAL_FILESYSTEM_OPERATIONS",
    "DYNAMIC_LOCAL_FILESYSTEM_OPERATIONS",
    "LOCAL_FILESYSTEM_OPERATION_ROLES",
    "NO_LOCAL_FILESYSTEM_OPERATIONS",
    "INTERNAL_CANONICAL_INPUT_MODE",
    "OPERATION_INPUT_MODE_LANES",
    "OPERATION_REQUEST_CONTRACT",
    "PREPARED_OPERATION_CONTRACT",
    "VERIFICATION_RESULT_CONTRACT",
    "ROLE_VALIDATION_CONTRACT",
    "SUPPORTED_OPERATION_INPUT_MODES",
    "OperationContractError",
    "OperationInputModeLane",
    "OperationRequest",
    "OperationSpec",
    "PreparedOperation",
    "VerificationResult",
    "describe_operation",
    "list_operation_specs",
    "operation_input_mode",
    "operation_input_modes_by_version",
    "operation_uses_business_declaration",
    "operation_business_contract",
    "operation_request_machine_contract",
    "operation_request_schema_digest",
    "parse_operation_request",
    "prepare_object_set_batch_check",
    "prepare_operation",
    "validate_operation_input_mode_lanes",
    "validate_operation_identity_fragment",
    "validate_prepared_roles",
    "verify_prepared_operation",
]
