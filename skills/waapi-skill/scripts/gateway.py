#!/usr/bin/env python3
"""Stable JSON gateway from agent commands to the WAAPI Skill runtime."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import secrets
from contextlib import nullcontext
from contextvars import ContextVar
import stat
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, NoReturn, Sequence


SKILL_ROOT = Path(__file__).resolve().parents[1]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from wwise_waapi import gateway_config, gateway_copy, gateway_dispatch  # noqa: E402
from wwise_waapi.gateway_transaction_evidence import (  # noqa: E402
    execution_success_persistence_failure_payload,
    transaction_agent_result,
    transaction_cleanup_payload,
    verification_deferred_payload,
)
from wwise_waapi.gateway_transaction_limits import (  # noqa: E402
    TRANSACTION_VERIFY_SUCCESS_STDOUT_BUDGET_BYTES,
    layout_blueprint_terminal_budget,
    transaction_verify_terminal_budget,
)
from wwise_waapi.gateway_transaction_outcomes import (  # noqa: E402
    transaction_history_view_payload,
    transaction_none_state_outcome_payload,
)
from wwise_waapi.gateway_transaction_projection import (  # noqa: E402
    TRANSACTION_EXECUTE_SUCCESS_STDOUT_BUDGET_BYTES,
    TRANSACTION_VERIFICATION_RESULT_SUMMARY_CONTRACT,
    TRANSACTION_VERIFY_SUCCESS_SUMMARY_CONTRACT,
    project_successful_transaction_execute_payload,
    project_successful_transaction_verify_payload,
    successful_verification_result_summary,
    transaction_verify_cleanup_projection_safe,
)
from wwise_waapi.gateway_transaction_review import (  # noqa: E402
    transaction_dispatch_summary,
    transaction_show_summary,
)
from wwise_waapi.gateway_request_schema import (  # noqa: E402
    core_business_schema_builder,
    describe_request_schema,
)
from wwise_waapi.gateway_container_continuations import (  # noqa: E402
    _dynamic_disclosure_copy_commands,
    _next_map_sibling_disclosure,
    _root_dynamic_disclosure_commands,
)
from wwise_waapi.gateway_container_projection import gateway_stdout_payload  # noqa: E402
from wwise_waapi.gateway_operation_schema import (  # noqa: E402
    describe_operation_schema,
    operation_composer_input_contract,
)
from wwise_waapi.gateway_operations import list_gateway_operations  # noqa: E402
from wwise_waapi.gateway_schema_binding import (  # noqa: E402
    operation_draft_schema_digest,
    public_typed_contract,
)
from wwise_waapi.gateway_query_schema import describe_query_schema  # noqa: E402
from wwise_waapi.gateway_topic_schema import describe_topic_schema  # noqa: E402
from wwise_waapi.gateway_catalog import (  # noqa: E402
    describe_capability,
    describe_native_capability,
    list_capabilities,
    list_native_capabilities,
    list_object_types,
)
from wwise_waapi.gateway_metadata import dispatch_metadata  # noqa: E402
from wwise_waapi.gateway_metadata_reads import (  # noqa: E402
    GatewayMetadataReads,
)
from wwise_waapi.gateway_query import dispatch_object_query  # noqa: E402
from wwise_waapi.gateway_query_pages import (  # noqa: E402
    preflight_query_page,
    project_successful_query_object_payload,
)
from wwise_waapi.gateway_metadata_input import (  # noqa: E402
    preflight_metadata_input,
)
from wwise_waapi.gateway_query_fields import (  # noqa: E402
    _bind_query_custom_fields_from_live_metadata,
)
from wwise_waapi.gateway_query_input import (  # noqa: E402
    _query_sequence_condition,
    preflight_query_object_input,
)
from wwise_waapi.gateway_query_projection import (  # noqa: E402
    _project_query_business_rows,
)
from wwise_waapi.gateway_query_originals import (  # noqa: E402
    MAX_ORIGINAL_FILE_PATH_BYTES,
    MAX_ORIGINAL_FILE_REFERENCE_PATH_BYTES,
    normalize_original_file_system_path,
    original_file_reference_match_requested,
)
from wwise_waapi.gateway_cleanup import (  # noqa: E402
    cancel_live_command,
    close_after_error,
    close_after_result,
)
from wwise_waapi.gateway_topic_stream import (  # noqa: E402
    dispatch_topic_stream,
    mark_stream_terminal,
    require_stream_sink,
    topic_stream_stdout_json_encoder,
)
from wwise_waapi.gateway_boundaries import (  # noqa: E402
    authoring_host_required_payload,
    command_line_host_required_payload,
    live_authoring_api_boundary,
    live_authoring_transaction_boundary,
    live_capability,
    local_filesystem_transaction_boundary,
    query_object_required_payload,
    runtime_authoring_host_required_payload,
    unreflected_interface_payload,
)
from wwise_waapi.gateway_topic_input import (  # noqa: E402
    preflight_topic,
    reserved_topic_wait_timeout,
)
from wwise_waapi.gateway_topic_wait import (  # noqa: E402
    dispatch_topic_wait,
    normalize_topic_event_result,
    topic_subscription_cleanup_status,
)
from wwise_waapi.gateway_identity import (  # noqa: E402
    _business_object_path_from_segments,
    _canonical_guid,
    _canonical_wwise_path,
    _single_exact_lookup,
    normalize_exact_object_absence,
)
from wwise_waapi.gateway_reads import (  # noqa: E402
    _opening_project_timeout_allows_read,
    _retained_read_get_info,
    _retained_read_has_session,
    _retained_read_host_scope,
    authoring_resource_context,
    current_project,
    transaction_read_call,
)
from wwise_waapi.gateway_response import (  # noqa: E402
    dispatch_call_summary,
    require_project_identity,
    require_single_result_row,
    require_status_info,
    strict_call_result_mapping,
    strict_object_get_rows,
)
from wwise_waapi.gateway_copy import (  # noqa: E402
    GATEWAY_RUNNER_PATH,
    OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT,
    operation_draft_copy_command,
    operation_draft_exact_copy_binding,
    operation_draft_prefix_copy_binding,
)
from wwise_waapi.gateway_encoding import (  # noqa: E402
    bounded_gateway_label,
    constrain_live_gateway_result,
    gateway_json_document_size,
    gateway_stdout_json_encoder,
    probe_gateway_json_document_size,
)
from wwise_waapi.gateway_config import (  # noqa: E402
    load_gateway_config,
    require_runtime_directory_outside_project,
    resolve_catalog_versions,
    resolve_operation_schema_version,
    resolve_transaction_state_directory,
    resolve_transaction_store,
    selected_connection_binding,
)
from wwise_waapi.gateway_connection import (  # noqa: E402
    attach_gateway_session_context,
    attest_draft_live_connection,
    detect_live_host,
    live_dispatcher,
    require_persisted_connection_binding,
    resolve_connection,
)
from wwise_waapi.gateway_contracts import (  # noqa: E402
    DEFAULT_METADATA_DISCOVERY_TIMEOUT,
    DEFAULT_TIMEOUT,
    DEFAULT_TRANSACTION_TIMEOUT,
    ENV_EVIDENCE_DIR,
    GATEWAY_RESULT_CONTRACT,
    GET_INFO_URI,
    GET_PROJECT_INFO_URI,
    GET_SELECTED_URI,
    MAX_GATEWAY_RESULT_JSON_BYTES,
    MAX_METADATA_DISCOVERY_GATEWAY_RESULT_BYTES,
    OBJECT_GET_URI,
    OFFLINE_CATALOG_COMMANDS,
    OFFLINE_COMMANDS,
    TOPIC_STREAM_RECORD_CONTRACT,
)
from wwise_waapi.gateway_errors import (  # noqa: E402
    BusinessFieldInputError,
    GatewayInputError,
    GatewayResultShapeError,
    GatewayTimeoutError,
    cleanup_failure_evidence,
    normalize_gateway_exception,
    require_mapping,
)
from wwise_waapi.gateway_transport import (  # noqa: E402
    ClientFactory,
    GatewayConnection,
    GatewayDeadline,
    GatewayTransport,
    default_client_factory,
)
from wwise_waapi.recovery import PREWRITE_GUARD_REJECTION, recovery_receipt
from wwise_waapi.design_preview import design_preview, design_receipt  # noqa: E402
from wwise_waapi.draft_authorization import (  # noqa: E402
    DraftAction, PreviewAuthorization, draft_action, transaction_capability,
)
from wwise_waapi.native_catalog import NATIVE_HOSTS  # noqa: E402
from wwise_waapi.capabilities import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    CapabilityCatalog,
    CapabilityNotFoundError,
    CapabilityRecord,
    FIXED_COMMANDS_BY_URI,
)
from wwise_waapi.authoring_layout import (  # noqa: E402
    LAYOUT_READS, LAYOUT_READ_URIS, LAYOUT_VERSIONS, MAX_LAYOUT_RESULT_BYTES,
    layout_read_arguments, validate_layout_read_result, layout_identity_rows,
)
from wwise_waapi.layout_blueprint import validate_blueprint  # noqa: E402
from wwise_waapi.authoring_model_business import MODEL_OPERATIONS, MODEL_READ_URI, validate_model_plan, model_resource_roles, creation_resource_receipt, canonical_state_result, model_file_audit  # noqa: E402
from wwise_waapi.authoring_resources import AuthoringResourceStore  # noqa: E402
from wwise_waapi.authoring_layout_handles import LayoutHandleStore, LayoutHandleError  # noqa: E402
from wwise_waapi.authoring_layout_business import (  # noqa: E402
    LAYOUT_MUTATION_URIS, LAYOUT_SET_URI, LAYOUT_GET_OR_CREATE_URI, LAYOUT_CLOSE_URI, LAYOUT_UNDOCK_URI, LAYOUT_DOCK_URI, LAYOUT_SPLITTER_URI, LAYOUT_RESET_URI, layout_binding_descriptor,
)
from wwise_waapi.canonical import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    canonical_json_bytes,
    canonical_sha256,
)
from wwise_waapi.builders.common import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    SemanticValidationError,
)
from wwise_waapi.manifest import command_manifest_resources  # noqa: E402
from wwise_waapi.builders.debug_lua import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    DebugLuaContractError,
    MAX_WAL_TREE_NODES,
    normalize_wal_tree_result,
)
from wwise_waapi.builders.metadata import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    parse_get_types_result,
)
from wwise_waapi.metadata_catalog import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_OBJECT_TYPE_SEARCH_RESULTS,
)
from wwise_waapi.metadata_cache import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    GET_TYPES_URI as CACHE_GET_TYPES_URI,
    MetadataSessionIdentity,
)
from wwise_waapi.metadata_discovery import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_METADATA_DISCOVERY_LIMIT,
    MAX_METADATA_DISCOVERY_QUERIES,
    MAX_METADATA_DISCOVERY_QUERY_CHARS,
    MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS,
    discover_metadata,
    metadata_typed_value_type,
)
from wwise_waapi.platform_commands import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    GATEWAY_SHELL_TOOL_TIMEOUT_MS,
)
from wwise_waapi.builders.query import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_QUERY_TAKE,
    build_object_get_query,
)
from wwise_waapi.object_query_outputs import (  # noqa: E402
    QUERY_BUSINESS_OUTPUTS,
)
from wwise_waapi.object_query_related import (  # noqa: E402
    RELATED_FIELD_MODES,
)
from wwise_waapi.object_query_schema import (  # noqa: E402
    MAX_QUERY_BUSINESS_OUTPUTS,
    MAX_QUERY_CUSTOM_OUTPUTS,
    MAX_QUERY_PAGE_BYTES,
    QUERY_BUSINESS_KINDS,
    QUERY_BUSINESS_RELATIONSHIPS,
    QUERY_BUSINESS_VIEWS,
    QUERY_SCHEMA_SECTIONS,
    SELECTED_REQUIRED_RETURN_FIELDS,
    query_business_schema_payload,
)
from wwise_waapi.builders.stable_reads import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_BUS_PIPELINE_IDS,
    STABLE_READ_RESULT_LIMIT_BYTES,
    build_profiler_game_objects_request,
    build_profiler_voice_contributions_request,
    build_project_default_work_units_request,
    normalize_profiler_game_objects_result,
    normalize_profiler_time,
    normalize_profiler_voice_contributions_result,
    normalize_project_default_work_units_result,
)
from wwise_waapi.typed_requests import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_TYPED_ARRAY_ITEMS,
    TYPED_REQUEST_COMPLEX_TRACER_URI,
    TypedRequestError,
    TypedRequestFact,
    dynamic_array_item_choices,
    dynamic_array_item_handle,
    dynamic_container_disclosure,
    dynamic_map_container_choices,
    dynamic_map_entry_handle,
    materialize_typed_request,
    request_contract,
    typed_schema_lineage_business_pointer,
    typed_schema_lineage_token,
)
from wwise_waapi.builders.schema import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    validate_resolved_semantic_result,
    validate_semantic_payload,
    validate_semantic_result,
)
from wwise_waapi.authorization import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,
    AUTHORIZATION_MODE_POLICY,
)
from wwise_waapi.dispatcher import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    WwiseDispatcher,
    _safe_type_name as safe_type_name,
)
from wwise_waapi.execution_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    AUTHORING_UI_EXECUTION_PROFILE,
    CONTEXT_RUNTIME_ONLY_POST_EXECUTION_URIS,
    CONSOLE_EXECUTION_PROFILE,
    POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY,
    POST_EXECUTION_PROJECT_GUARD_POLICIES,
    POST_EXECUTION_PROJECT_GUARD_REVALIDATE,
    PROJECT_GUARD_INVARIANT,
    PROJECT_GUARD_MODES,
    PROJECT_GUARD_TRANSITION_TO_PATH,
)
from wwise_waapi.operation_registry import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    INLINE_TYPED_INPUT_MODE,
    OPERATION_REQUEST_CONTRACT,
    PREPARED_OPERATION_CONTRACT,
    UNDO_GROUP_MAX_CALLS,
    OperationContractError,
    VerificationResult,
    audio_import_business_contract,
    operation_business_contract,
    build_undo_group_execution_plan,
    describe_operation,
    existing_reference_source_business_kind,
    list_operation_specs,
    operation_input_mode,
    operation_uses_business_declaration,
    operation_request_schema_digest,
    parse_operation_request,
    prepare_object_set_batch_check,
    validate_prepared_roles,
    verify_prepared_operation,
)
from wwise_waapi.operation_object import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    ObjectOperationContractError,
    normalize_object_identity,
)
from wwise_waapi.waql import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    quote_waql_literal,
)
from wwise_waapi.typed_operations import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    DRAFT_TYPED_OPERATIONS,
    INLINE_OPERATIONS,
    TypedOperationInputError,
    compound_business_child_operations,
    draft_operation_request_contract,
    materialize_inline_operation_request,
)
from wwise_waapi.operation_drafts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    OPERATION_DRAFT_CONTRACT,
    OperationDraftBindingDrift,
    OperationDraftCheckRequired,
    OperationDraftNotAvailable,
    OperationDraftRecord,
    OperationDraftSealReplayMismatch,
    OperationDraftState,
    OperationDraftStore,
)
from wwise_waapi.business_declaration_state import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    BusinessDeclarationSession,
)
from wwise_waapi.business_adapters import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    business_adapter,
)
from wwise_waapi.audio_import_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS,
)
from wwise_waapi.console_project_operations import CLI_PROJECT_FILE_URIS, CONSOLE_PROJECT_LOAD_URIS, exact_console_project_absence
from wwise_waapi.cli_console_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    CliConsoleBusinessCliError,
    add_cli_console_plan_arguments,
    cli_console_plan_from_namespace,
)
from wwise_waapi.host_ui_debug_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    HostUiDebugBusinessCliError,
    add_host_ui_debug_plan_arguments,
    host_ui_debug_plan_from_namespace,
)
from wwise_waapi.host_ui_debug_business import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    materialize_waapi_schema_read_args,
)
from wwise_waapi.core_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    core_business_contract_data,
    core_business_operations,
    core_business_role_live_type,
)
from wwise_waapi.core_business import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    materialize_core_business_request,
)
from wwise_waapi.project_setting_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    project_setting_business_contract_data,
)
from wwise_waapi.source_control_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    SOURCE_CONTROL_GET_SOURCE_FILES_URI,
    SOURCE_CONTROL_SET_PROVIDER_URI,
    source_control_business_contract_data,
    source_control_business_draft_operations,
)
from wwise_waapi.source_control_business import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    project_source_control_result,
)
from wwise_waapi.source_control_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    SourceControlBusinessCliError,
    add_source_control_arguments,
    source_control_plan_from_namespace,
)
from wwise_waapi.media_build_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MEDIA_POOL_GET_URI,
    PEAKS_REGION_URI,
    PEAKS_TRIMMED_URI,
    SOUNDBANK_GET_INCLUSIONS_URI,
    media_build_business_operations,
)
from wwise_waapi.media_build_business import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MediaBuildBusinessError,
    materialize_media_build_business_request,
    normalize_media_build_result,
)
from wwise_waapi.media_build_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MediaBuildBusinessCliError,
    add_media_build_read_arguments,
    media_build_fields_supplied,
    media_build_input_from_namespace,
)
from wwise_waapi.runtime_inspection_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    LOG_ADD_ITEM_URI,
    PROFILER_GET_CURSOR_TIME_URI,
    TRANSPORT_CREATE_URI,
    TRANSPORT_DESTROY_URI,
    TRANSPORT_EXECUTE_ACTION_URI,
    TRANSPORT_GET_STATE_URI,
    runtime_transport_requires_authoring,
    runtime_log_observation_support,
    runtime_inspection_business_contract_data,
    runtime_inspection_business_operations,
    runtime_inspection_business_read_operations,
)
from wwise_waapi.runtime_inspection_business import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    RuntimeInspectionBusinessError,
    materialize_runtime_inspection_business_request,
    normalize_runtime_inspection_result,
    rtpc_validated_name_compatibility,
    profiler_pipeline_id_from_handle,
)
from wwise_waapi.runtime_transport_handles import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    RuntimeTransportContext,
    RuntimeTransportHandleError,
    RuntimeTransportHandleStore,
    validate_runtime_transport_handle,
    runtime_transport_authority_snapshot,
)
from wwise_waapi.soundengine_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    EXECUTE_ACTION_ON_EVENT_URI,
    GET_STATE_URI,
    GET_SWITCH_URI,
    LOAD_BANK_URI,
    POST_EVENT_URI,
    POST_TRIGGER_URI,
    REGISTER_GAME_OBJECT_URI,
    RESET_GAME_PARAMETER_URI,
    SEEK_ON_EVENT_URI,
    SET_DEFAULT_LISTENERS_URI,
    SET_AUX_SENDS_URI,
    SET_LISTENERS_URI,
    SET_LISTENER_SPATIALIZATION_URI,
    SET_MULTIPLE_POSITIONS_URI,
    SET_OBSTRUCTION_OCCLUSION_URI,
    SET_OUTPUT_BUS_VOLUME_URI,
    SET_POSITION_URI,
    SET_SCALING_FACTOR_URI,
    SET_STATE_URI,
    SET_SWITCH_URI,
    SET_GAME_PARAMETER_URI,
    STOP_ALL_URI,
    STOP_PLAYING_ID_URI,
    UNLOAD_BANK_URI,
    UNREGISTER_GAME_OBJECT_URI,
    soundengine_control_business_contract_data,
    soundengine_control_business_operations,
    soundengine_control_business_read_operations,
)
from wwise_waapi.documented_list_fields import discovery_contract as documented_list_discovery_contract
from wwise_waapi.runtime_game_object_handles import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    RuntimeGameObjectContext,
    RuntimeGameObjectHandleError,
    RuntimeGameObjectHandleStore,
    validate_runtime_game_object_handle,
)
from wwise_waapi.soundengine_lifecycle import (  # noqa: E402
    consume_soundengine_control_authority, soundengine_authority_snapshot, soundengine_resource_lease,
)
from wwise_waapi.runtime_playing_handles import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    RuntimePlayingHandleError,
    RuntimePlayingHandleStore,
)
from wwise_waapi.business_declarations import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    SUPPORTED_BUSINESS_KINDS,
    BusinessContext,
    BusinessDeclarationError,
    BusinessHandleRegistry,
    BoundFieldHandle,
    ExistingObjectTarget,
    NewDescendantTarget,
    AnonymousListTarget,
    bind_live_field,
    business_repair,
    normalize_live_object_identity,
    repair_at_draft_revision,
    revalidate_live_field,
    revalidate_live_objects,
    revalidate_live_types,
    resolve_semantic_kind,
    semantic_kind_for_live_type,
    semantic_kinds_for_live_type,
    stable_bound_business_kind_for_live_type,
)
from wwise_waapi.soundbank_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    SoundBankBusinessCliError,
    add_soundbank_plan_arguments,
    soundbank_plan_from_namespace,
)
from wwise_waapi.exact_artifact_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    ExactArtifactBusinessCliError,
    add_exact_artifact_plan_arguments,
    exact_artifact_plan_from_namespace,
)
from wwise_waapi.exact_artifact_business import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    exact_artifact_evidence_from_request,
)
from wwise_waapi.authoring_ui_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    AuthoringUiBusinessCliError,
    add_authoring_ui_command_arguments,
    add_authoring_ui_plan_arguments,
    authoring_ui_command_from_namespace,
    authoring_ui_plan_from_namespace,
)
from wwise_waapi.authoring_ui_business import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    append_authoring_ui_command,
    validate_authoring_ui_business_session,
)
from wwise_waapi.debug_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    DebugBusinessCliError,
    add_debug_intent_arguments,
    debug_intent_from_namespace,
)
from wwise_waapi.compound_undo_business import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    CheckedChildDraftBinding,
    CompoundParentDraftBinding,
    CompoundUndoSnapshotScope,
    snapshot_checked_compound_undo_children,
)
from wwise_waapi.operation_composer import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_TYPED_ACTIONS_PER_APPLY,
    OperationComposerError,
    composition_projection,
    operation_draft_public_projection,
    operation_draft_construction_boundary,
    operation_composer_digest,
    parse_typed_action_cli_arguments,
    parse_typed_action_cli_argument_sequence,
)
from wwise_waapi.platform_paths import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    WWISE_WIRE_PATH_INPUT_AUDIT_CONTRACT,
    WwiseWirePathError,
    adapt_cli_dispatch_paths,
    requires_wwise_wire_path_adaptation,
)
from wwise_waapi.subscriptions import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_WAIT_EVENT_COUNT,
)
from wwise_waapi.transaction_locality import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    is_loopback_waapi_host,
)
from wwise_waapi.transaction_runtime import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    DEFAULT_PREVIEW_TTL_SECONDS,
    PROJECT_GUARD_PHASE_POST_VERIFICATION,
    TRANSACTION_PREVIEW_CONTRACT,
    TransactionGuardError,
    build_project_guard,
    build_runtime_guard,
    build_transaction_preview_artifact,
    validate_transaction_context_runtime_guards,
    validate_transaction_guards,
)
from wwise_waapi.transaction_cleanup import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    project_persistent_artifact,
)
from wwise_waapi.transactions import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    CONFIRMATION_TOKEN_MATERIAL_CONTRACT,
    STATE_DIRECTORY_ENV,
    InvalidTransition,
    PreviewAlreadyExists,
    TransactionExecutionInProgress,
    TransactionNotFound,
    TransactionState,
    TransactionStore,
    new_transaction_id,
)


NAMED_OPERATION_WIRE_PATH_URIS: Mapping[str, str] = {
    "audio.importTabDelimited": "ak.wwise.core.audio.importTabDelimited",
    "lua.executeCliFile": "ak.wwise.cli.executeLuaScript",
    "soundbank.convertExternalSources": (
        "ak.wwise.core.soundbank.convertExternalSources"
    ),
    "soundbank.processDefinitionFiles": (
        "ak.wwise.core.soundbank.processDefinitionFiles"
    ),
}
OBJECT_SET_BUSINESS_BATCH_MAX_ROWS = 8
MAX_GATEWAY_JSON_INPUT_BYTES = 256 * 1024
MAX_GATEWAY_JSON_DEPTH = 32
MAX_GATEWAY_JSON_NODES = 10_000
MAX_GATEWAY_JSON_STRING_BYTES = 64 * 1024
# Transaction preview is the sole public JSON lane that accepts inline audio.
# Keep its envelope well below macOS argv limits while allowing one reviewed
# 180 KiB decoded WAV (roughly 240 KiB of canonical Base64).
MAX_PREVIEW_JSON_INPUT_BYTES = 384 * 1024
MAX_PREVIEW_JSON_STRING_BYTES = 256 * 1024


TRANSACTION_CONFIRMATION_BINDING_CONTRACT = (
    "waapi-skill.confirmation-binding/v1"
)
MAX_MEDIA_POOL_RESULTS = 200
MAX_MEDIA_POOL_FILTERS = 16
MAX_MEDIA_POOL_DATABASES = 8
MAX_MEDIA_POOL_RETURN_FIELDS = 32
MAX_MEDIA_POOL_SEARCH_TEXT_CHARS = 1024
MAX_MEDIA_POOL_FILTER_TOKEN_CHARS = 256
MAX_MEDIA_POOL_FILTER_VALUE_CHARS = 4096
PROFILER_PIPELINE_IDENTITY_RETURN_FIELDS = (
    "pipelineID",
    "gameObjectID",
    "objectGUID",
    "objectName",
    "gameObjectName",
)
MAX_PROFILER_PIPELINE_IDENTITY_ROWS = 4096
MEDIA_POOL_FLOAT_FILTER_FIELDS_BY_VERSION: Mapping[str, frozenset[str]] = {
    "2025.1": frozenset({"WAV/Duration"}),
}
UNDO_GROUP_CANCEL_RESERVE_MIN_SECONDS = 2.0
UNDO_GROUP_CANCEL_RESERVE_MAX_SECONDS = 10.0
UNDO_GROUP_CANCEL_RESERVE_RATIO = 0.20
# Keep the authoritative pretty-printed phase document well below the public
# 1 MiB gateway envelope.  The remaining space is reserved for the transaction
# identity, project/role guard summaries, cleanup projection, and JSON framing.
UNDO_GROUP_MAX_ACCUMULATED_RESULT_BYTES = 256 * 1024
REFLECTION_INVENTORY_CALLS = {
    "ak.wwise.waapi.getFunctions": ("functions", "function"),
    "ak.wwise.waapi.getTopics": ("topics", "topic"),
}
MAX_REFLECTION_INVENTORY_ITEMS = 4096
MAX_REFLECTION_URI_BYTES = 512


OBJECT_SET_BATCH_FIELD_SELECTION_RULE = (
    "Use a disclosed fixed business field or copy a selected field handle discovered "
    "for this exact row object. Meanings are discovery inputs, not mutation fields."
)


# Independent script loads must not share their hot metadata cache.
_metadata_reads = GatewayMetadataReads()
_METADATA_SESSION_CACHE = _metadata_reads.session_cache
metadata_cached_read_call = _metadata_reads.cached_read
metadata_cached_transaction_read_call = metadata_cached_read_call


def _add_business_draft_binding_arguments(
    parser: argparse.ArgumentParser,
) -> None:
    parser.add_argument("draft_id")
    parser.add_argument("--task-authority", required=True)
    parser.add_argument("--expected-revision", required=True, type=int)


def _add_business_declaration_arguments(
    parser: argparse.ArgumentParser,
) -> None:
    _add_business_draft_binding_arguments(parser)
    parser.add_argument("--declaration-id", required=True)
    parser.add_argument(
        "--field",
        action="append",
        nargs=2,
        default=[],
        metavar=("FIELD", "VALUE"),
        help="Set one stable high-level field; repeat for additional fields",
    )
    parser.add_argument(
        "--field-value",
        action="append",
        nargs=2,
        default=[],
        metavar=("FIELD_HANDLE", "VALUE"),
        help="Set one live-bound custom property or reference by opaque handle",
    )
    parser.add_argument(
        "--switch-value",
        help=(
            "Assign this import declaration to one exact user-requested Switch "
            "value without encoding it as a generic field pair"
        ),
    )
    parser.add_argument("--dialogue-event-handle")
    parser.add_argument("--dialogue-event-parent-handle")
    parser.add_argument("--dialogue-event-name")
    parser.add_argument("--dialogue-condition", action="append", nargs=2, default=[], metavar=("GROUP_HANDLE", "VALUE_HANDLE_OR_WILDCARD"))
    parser.add_argument("--dialogue-probability", type=float)
    parser.add_argument("--dialogue-weight", type=float)
    parser.add_argument("--event-parent-handle")
    parser.add_argument("--event-name")
    parser.add_argument(
        "--event-action",
        choices=("Play", "Stop", "Pause", "Resume", "Break", "Seek"),
    )

class _ExactOptionArgumentParser(argparse.ArgumentParser):
    """Require complete public option names for every nested Gateway command."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)


# Only main owns JSON diagnostics. Other callers rely on argparse's SystemExit
# and stderr, including callers that parse generated commands for validation.
_CLI_ENTRY = ContextVar("gateway_cli_entry", default=False)


class _ArgumentRejection(Exception):
    """A safe correction for an error in the initial CLI parse only."""

    def payload(self, parser: argparse.ArgumentParser, args: argparse.Namespace) -> dict[str, Any]:
        commands = next(action.choices for action in parser._actions if action.dest == "command")
        command = getattr(args, "command", None)
        if command not in commands:
            command = None
        usage = f"gateway.py {command}" if command else "gateway.py"
        failure: dict[str, Any] = {
            "contract": GATEWAY_RESULT_CONTRACT,
            "ok": False,
            "status": "error",
            "command": command,
            "error_code": "INVALID_ARGUMENTS",
            "message": f"{self} See {usage} --help. Nothing was dispatched in this invocation.",
        }
        failure["recovery"] = recovery_receipt(failure, policy="unavailable")
        return failure


class _CLIArgumentParser(_ExactOptionArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse diagnostics can contain arbitrary option names, values and credentials.
        if message.startswith("unrecognized arguments:"):
            raise _ArgumentRejection("Remove unrecognized arguments and use complete option names.")
        required = "the following arguments are required: "
        missing = message.removeprefix(required).split(", ") if message.startswith(required) else ()
        for action in self._actions:
            name = "/".join(action.option_strings) or action.dest
            if action.required and name in missing:
                raise _ArgumentRejection(f"Supply the required argument {name}.")
            if message.startswith(f"argument {name}:"):
                if action.choices and len(action.choices) <= 8:
                    choices = ", ".join(map(str, action.choices))
                    if len(choices) <= 200:
                        raise _ArgumentRejection(f"Choose one value for {name} from {choices}.")
                raise _ArgumentRejection(f"Check the value and usage of {name}.")
        raise _ArgumentRejection("Check the command, required arguments and option values.")


class _SingleSchemaSelection(argparse.Action):
    """Reject repeated selectors instead of silently keeping the last one."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, "select only one query description")
        setattr(namespace, self.dest, values)


def build_parser(*, cli_errors: bool = False) -> argparse.ArgumentParser:
    parser_class = _CLIArgumentParser if cli_errors else _ExactOptionArgumentParser
    parser = parser_class(
        prog="gateway.py",
        description=(
            "Call the manifest-backed WAAPI Skill gateway and print one JSON result, "
            "or flushed JSON records for stream-topic."
        ),
    )
    parser.add_argument(
        "--version",
        "--wwise-version",
        dest="version",
        help="Wwise version for offline catalog/schema browsing only; live operations use config-set values",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help=(
            f"Whole-command deadline in seconds; defaults to {DEFAULT_TIMEOUT:g} for ordinary reads/bounded topics, "
            f"{DEFAULT_METADATA_DISCOVERY_TIMEOUT:g} for live metadata discovery, "
            f"{DEFAULT_TRANSACTION_TIMEOUT:g} for preview/execute/verify transactions, "
            "and no time limit for stream-topic"
        ),
    )
    parser.add_argument("--evidence-dir", help=f"Dispatcher evidence directory; defaults to ${ENV_EVIDENCE_DIR}")
    parser.add_argument(
        "--state-dir",
        help=(
            f"Gateway runtime state directory; defaults to ${STATE_DIRECTORY_ENV}, "
            "then $XDG_STATE_HOME/waapi-skill or $HOME/.local/state/waapi-skill"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    status = subparsers.add_parser("status", help="Return live Wwise version and current project information")
    status.add_argument(
        "--detail", action="store_true",
        help="Include complete version-validated Wwise and current project results",
    )
    subparsers.add_parser("buses", help="Return all Bus objects with id, name, type, and path")
    selected = subparsers.add_parser(
        "selected",
        help="Return current UI selection or a clear command-line/UI boundary",
    )
    subparsers.add_parser(
        "project-default-work-units",
        help="Report version-aware default project Work Units without fabricating unavailable fields",
    )

    profiler_game_objects = subparsers.add_parser(
        "profiler-game-objects",
        help="Return profiler game objects through a cross-version registration-time projection",
    )
    profiler_game_objects_capture = profiler_game_objects.add_mutually_exclusive_group(
        required=True
    )
    profiler_game_objects_capture.add_argument(
        "--capture",
        choices=("latest", "user-cursor"),
        help="Choose the latest capture or the user-positioned profiler cursor",
    )
    profiler_game_objects_capture.add_argument(
        "--capture-ms",
        help="Exact non-negative capture time in milliseconds",
    )
    profiler_game_objects.set_defaults(time=None)

    profiler_voice_contributions = subparsers.add_parser(
        "profiler-voice-contributions",
        help="Return one bounded voice contribution tree with version-aware DSF availability",
    )
    profiler_voice_capture = profiler_voice_contributions.add_mutually_exclusive_group(
        required=True
    )
    profiler_voice_capture.add_argument(
        "--capture",
        choices=("latest", "user-cursor"),
        help="Choose the latest capture or the user-positioned profiler cursor",
    )
    profiler_voice_capture.add_argument(
        "--capture-ms",
        help="Exact non-negative capture time in milliseconds",
    )
    profiler_voice_identity = profiler_voice_contributions.add_mutually_exclusive_group(
        required=True
    )
    profiler_voice_identity.add_argument(
        "--voice-object-id",
        help="Exact canonical Wwise object GUID for the requested active voice",
    )
    profiler_voice_identity.add_argument(
        "--voice-instance-handle",
        help="Copy-ready handle returned by a bounded Profiler voice result",
    )
    profiler_voice_contributions.add_argument(
        "--game-object-id",
        help="Optional exact runtime game-object ID used only to disambiguate voices",
    )
    profiler_voice_contributions.add_argument(
        "--bus-object-id",
        action="append",
        default=[],
        help=(
            "Repeat exact canonical Wwise Bus GUIDs in the requested voice-path "
            "order; omit for the dry path"
        ),
    )
    profiler_voice_contributions.add_argument(
        "--bus-instance-handle",
        action="append",
        default=[],
        help=(
            "Repeat copy-ready handles from bounded Profiler bus results in the "
            "requested voice-path order; omit for the dry path"
        ),
    )
    profiler_voice_contributions.add_argument(
        "--bus-path", choices=("dry-path", "wwise-default"),
        help="Choose the dry voice path or leave path selection to Wwise; conflicts with Bus selectors",
    )
    profiler_voice_contributions.set_defaults(
        time=None,
        voice_pipeline_id=None,
        bus_pipeline_id=[],
    )

    request_schema = subparsers.add_parser(
        "request-schema",
        help="Return the one typed construction continuation for a migrated WAAPI API",
    )
    request_schema.add_argument("api")
    request_schema.add_argument("--design", action="store_true")

    layout_read = subparsers.add_parser(
        "layout-read", help="Inspect layouts and views through a bounded Authoring read",
    )
    layout_read.add_argument("subject", choices=tuple(LAYOUT_READS))
    layout_read.add_argument("--layout-name")
    layout_read.add_argument("--element-handle")
    layout_read.add_argument("--view-handle")
    layout_inspect = subparsers.add_parser("layout-inspect", help="Discover session-bound layout, element and view identities")
    layout_inspect.add_argument("--layout-name", required=True)

    waapi_schema = subparsers.add_parser(
        "waapi-schema",
        help="Read one exact WAAPI schema through a bounded business route",
    )
    waapi_schema.add_argument("target_uri")
    waapi_schema_examples = waapi_schema.add_mutually_exclusive_group()
    waapi_schema_examples.add_argument(
        "--include-examples",
        dest="include_examples",
        action="store_true",
    )
    waapi_schema_examples.add_argument(
        "--exclude-examples",
        dest="include_examples",
        action="store_false",
    )
    waapi_schema.set_defaults(include_examples=None)

    core_call = subparsers.add_parser(
        "core-call",
        help="Run one reviewed generic Core read from closed business identities",
    )
    core_call.add_argument(
        "api",
        choices=tuple(
            sorted(
                core_business_operations()
                | media_build_business_operations()
                | runtime_inspection_business_read_operations()
                | soundengine_control_business_read_operations()
                | {"ak.wwise.core.sourceControl.getStatus"}
            )
        ),
    )
    core_call.add_argument("--source-id")
    core_call.add_argument("--target-id")
    core_call.add_argument("--object-id")
    core_call.add_argument("--field-meaning")
    core_call.add_argument("--platform-name")
    core_call.add_argument("--log-channel")
    from wwise_waapi.profiler_meter_objects import add_meter_object_arguments
    add_meter_object_arguments(core_call)
    core_call.add_argument("--profiler-position")
    core_call.add_argument("--profiler-cursor")
    core_call_result_selection = core_call.add_mutually_exclusive_group()
    core_call_result_selection.add_argument(
        "--result-view",
        choices=("summary", "identity", "diagnostics", "capture-defaults", "empty-selection"),
    )
    core_call_result_selection.add_argument("--result-field", dest="result_fields", action="append")
    core_call.add_argument("--bus-instance-handle")
    core_call.add_argument("--voice-instance-handle")
    core_call.add_argument("--transport-handle")
    core_call.add_argument("--runtime-observation")
    core_call.add_argument("--runtime-page")
    core_call.add_argument("--state-group-id")
    core_call.add_argument("--switch-group-id")
    core_call.add_argument("--game-object-handle")
    core_call.add_argument("--include", dest="soundengine_outputs", action="append", default=[])
    core_call.add_argument("--platform", dest="soundengine_platform")
    core_call.add_argument("--language", dest="soundengine_language")
    core_call.add_argument("--include-override-source-value", action="append", default=[])
    core_call.add_argument("--include-local-reference", action="append", default=[])
    from wwise_waapi.soundengine_related_outputs import add_soundengine_related_arguments
    add_soundengine_related_arguments(core_call)
    add_media_build_read_arguments(core_call)
    core_call.add_argument("--project-file", action="append", default=[])
    core_call.add_argument("--originals-file", action="append", default=[])
    core_call.add_argument("--exact-file", action="append", default=[])
    core_call.add_argument("--io-root")

    typed_zero_call = subparsers.add_parser(
        "typed-zero-call",
        help="Run one reflected function whose exact schema accepts no business input",
    )
    typed_zero_call.add_argument("api")
    typed_zero_call.add_argument("--schema-digest", required=True)
    zero_intent = typed_zero_call.add_mutually_exclusive_group()
    zero_intent.add_argument("--design", action="store_true")
    zero_intent.add_argument(
        "--apply",
        action="store_true",
        help="Enter the existing Preview authorization lifecycle for a change",
    )
    typed_zero_call.add_argument(
        "--ttl",
        type=int,
        default=DEFAULT_PREVIEW_TTL_SECONDS,
    )

    request_map_container = subparsers.add_parser(
        "request-map-container",
        help="Issue a schema-bound child handle for one open-map key",
    )
    request_map_container.add_argument("api")
    request_map_container.add_argument("--schema-digest")
    request_map_container.add_argument("--map-handle", required=True)
    request_map_container.add_argument("--key", required=True)
    request_map_container.add_argument("--shape", choices=("object", "array"), required=True)
    request_map_container.add_argument(
        "--choice-handle",
        help="Gateway-disclosed opaque branch choice for an ambiguous map member",
    )
    request_map_container.add_argument(
        "--member-key",
        help="Exact child-object key whose opaque branch choices must be disclosed",
    )
    request_map_container.add_argument("--parent-schema-token")

    request_array_item = subparsers.add_parser(
        "request-array-item",
        help="Issue a schema-bound child handle for one ordered complex array item",
    )
    request_array_item.add_argument("api")
    request_array_item.add_argument("--schema-digest")
    request_array_item.add_argument("--array-handle", required=True)
    request_array_item.add_argument("--index", required=True, type=int)
    request_array_item.add_argument("--shape", choices=("object", "array"), required=True)
    request_array_item.add_argument(
        "--choice-handle",
        help="Gateway-disclosed opaque branch choice for an ambiguous complex item",
    )
    request_array_item.add_argument(
        "--member-key",
        help="Exact child-object key whose opaque branch choices must be disclosed",
    )
    request_array_item.add_argument("--parent-schema-token")

    typed_call = subparsers.add_parser(
        "typed-call",
        help="Run one migrated API from Gateway-owned typed field handles",
    )
    typed_call.add_argument("api")
    typed_call.add_argument("--schema-digest", required=True)
    typed_call.add_argument(
        "--io-root",
        help="Absolute caller-owned I/O authority for an isolated typed route",
    )
    call_intent = typed_call.add_mutually_exclusive_group()
    call_intent.add_argument("--design", action="store_true")
    call_intent.add_argument(
        "--apply",
        action="store_true",
        help="Enter the existing Preview authorization lifecycle for a change",
    )
    typed_call.add_argument(
        "--ttl",
        type=int,
        default=DEFAULT_PREVIEW_TTL_SECONDS,
    )
    typed_call.add_argument(
        "--set",
        action="append",
        nargs=3,
        metavar=("FIELD_HANDLE", "TYPE", "VALUE"),
        default=[],
        dest="typed_set_facts",
    )
    typed_call.add_argument(
        "--append",
        action="append",
        nargs=3,
        metavar=("FIELD_HANDLE", "TYPE", "VALUE"),
        default=[],
        dest="typed_append_facts",
    )
    typed_call.add_argument(
        "--present",
        action="append",
        metavar="CONTAINER_HANDLE",
        default=[],
        dest="typed_present_facts",
    )
    typed_call.add_argument(
        "--choose",
        action="append",
        nargs=2,
        metavar=("BRANCH_HANDLE", "CHOICE_HANDLE"),
        default=[],
        dest="typed_branch_facts",
    )

    typed_operation = subparsers.add_parser(
        "typed-operation",
        help="Preview one concise dedicated operation from typed business values",
    )
    typed_operation.add_argument("operation", choices=tuple(sorted(INLINE_OPERATIONS)))
    typed_operation.add_argument("--schema-digest", required=True)
    operation_intent = typed_operation.add_mutually_exclusive_group(required=True)
    operation_intent.add_argument("--apply", action="store_true")
    operation_intent.add_argument("--design", action="store_true")
    typed_operation.add_argument("--ttl", type=int, default=DEFAULT_PREVIEW_TTL_SECONDS)
    typed_operation.add_argument("--object", nargs="+", dest="typed_object")
    typed_operation.add_argument("--text")
    typed_operation.add_argument("--property")
    typed_operation.add_argument("--reference")
    typed_operation.add_argument("--value", nargs=2, metavar=("TYPE", "VALUE"))
    typed_operation.add_argument("--platform")
    typed_operation.add_argument("--target", nargs="+")
    typed_operation.add_argument("--clear", action="store_true")
    typed_operation.add_argument("--linked", choices=("true", "false"))
    typed_operation.add_argument("--parent", nargs="+")
    typed_operation.add_argument("--on-name-conflict", choices=("fail", "rename", "replace"))
    typed_operation.add_argument("--auto-check-out", choices=("true", "false"))
    typed_operation.add_argument("--auto-add", choices=("true", "false"))
    typed_operation.add_argument("--import-file")
    typed_operation.add_argument("--import-location", nargs="+")
    typed_operation.add_argument("--import-language")
    typed_operation.add_argument(
        "--import-operation",
        choices=("createNew", "useExisting", "replaceExisting"),
    )
    typed_operation.add_argument("--file", action="append", dest="files")
    typed_operation.add_argument("--io-root")
    typed_operation.add_argument("--view-name")
    typed_operation.add_argument("--view-channel")
    typed_operation.add_argument("--rect", nargs=4, metavar=("X", "Y", "WIDTH", "HEIGHT"))
    typed_operation.add_argument("--command", dest="typed_ui_command")
    typed_operation.add_argument("--command-object", action="append", dest="command_objects")
    typed_operation.add_argument("--command-platform", action="append", dest="command_platforms")
    typed_operation.add_argument("--enable", choices=("true", "false"))
    typed_call.add_argument(
        "--choose-dynamic",
        action="append",
        nargs=3,
        metavar=("OBJECT_HANDLE", "KEY", "CHOICE_HANDLE"),
        default=[],
        dest="typed_dynamic_branch_facts",
    )
    for action_name in ("map-put", "map-correct"):
        typed_call.add_argument(
            f"--{action_name}",
            action="append",
            nargs=4,
            metavar=("MAP_HANDLE", "KEY", "TYPE", "VALUE"),
            default=[],
            dest=f"typed_{action_name.replace('-', '_')}_facts",
        )
    typed_call.add_argument(
        "--map-remove",
        action="append",
        nargs=2,
        metavar=("MAP_HANDLE", "KEY"),
        default=[],
        dest="typed_map_remove_facts",
    )

    debug_wal_tree = subparsers.add_parser(
        "debug-wal-tree",
        help="Return a bounded deterministic projection of the private WAL tree",
    )
    debug_wal_tree.add_argument(
        "--max-nodes",
        type=int,
        default=128,
        dest="max_nodes",
        metavar=f"1..{MAX_WAL_TREE_NODES}",
        help=(
            "Maximum node summaries or lossless document fragments per page; "
            f"defaults to 128 and is capped at {MAX_WAL_TREE_NODES}"
        ),
    )
    debug_wal_tree.add_argument('--wal-page', help='Copy the Gateway-owned exact-observation continuation')
    debug_validate_call = subparsers.add_parser(
        "debug-validate-call",
        help=(
            "Validate one exact reflected function and, optionally, a bounded "
            "user-owned call artifact without executing that function"
        ),
    )
    debug_validate_call.add_argument(
        "api",
        help="Exact reflected WAAPI function URI to validate",
    )
    debug_validate_call.add_argument(
        "--artifact-file",
        help=(
            "Absolute path to a user-owned strict JSON object containing only "
            "optional args, options, and result objects"
        ),
    )

    query_object = subparsers.add_parser(
        "query-object",
        help="Run a source-grounded read-only object query without composing WAAPI code",
    )
    query_source = query_object.add_mutually_exclusive_group()
    query_source.add_argument(
        "--path-segment",
        action="append",
        dest="path_segments",
        help=(
            "Repeat one user-visible hierarchy name per level; the Gateway "
            "constructs the exact Wwise path and separators"
        ),
    )
    query_object.set_defaults(
        path=None,
        object_id=None,
        object_type=None,
        search=None,
        query=None,
        where=None,
        select=None,
        take=None,
        all_results=False,
    )
    query_object.add_argument("--result-query", help="Copy the Gateway-issued bounded query read handle")
    query_object.add_argument("--result-page", help="Copy the exact-result projection continuation")
    query_source.add_argument("--exact-id", dest="object_id")
    query_source.add_argument("--type-selection", dest="query_type_selection",
        help="Copy a Gateway-disclosed exact live type selection; native queryability is not implied")
    query_source.add_argument("--short-id", type=int, help="Read candidates for one unsigned 32-bit Short ID; never a mutation identity")
    from wwise_waapi.short_id_query_sources import SHORT_ID_KIND_TYPES
    query_object.add_argument("--short-id-kind", choices=tuple(SHORT_ID_KIND_TYPES), help="Closed business type for a Gateway-owned Short ID lookup")
    query_source.add_argument(
        "--kind",
        choices=QUERY_BUSINESS_KINDS,
        dest="semantic_kind",
        help=(
            "Stable Wwise business kind; the Gateway derives the native type "
            "and any required Sound SFX/Voice predicate"
        ),
    )
    query_source.add_argument(
        "--custom-kind",
        dest="custom_kind_meaning",
        help=(
            "User-facing custom object/plug-in kind meaning; the Gateway binds "
            "it to one exact live Wwise type before constructing WAQL"
        ),
    )
    query_source.add_argument("--search-text", dest="search")
    query_source.add_argument(
        "--query-id",
        dest="query_id",
        metavar="QUERY_GUID",
        help=(
            "Exact Query Editor object GUID; raw WAQL is not accepted"
        ),
    )
    query_source.add_argument(
        "--query-path-segment",
        action="append",
        dest="query_path_segments",
        help=(
            "Repeat one Query Editor folder/name below the Queries root; the "
            "Gateway constructs the exact path and separators"
        ),
    )
    query_source.add_argument(
        "--advanced-waql",
        dest="advanced_waql",
        metavar="BOUNDED_WAQL",
        help=(
            "One exact bounded read-only domain expression disclosed only by "
            "query-schema --advanced; the Gateway owns URI, projection, and cap"
        ),
    )
    query_object.add_argument("--max-results", type=int)
    query_object.add_argument("--platform", dest="query_platform", action="append", help="Read values for one exact platform name or GUID")
    query_object.add_argument("--language", dest="query_language", action="append", help="Read values for one exact language name or GUID")
    query_object.add_argument(
        "--include",
        action="append",
        choices=tuple(QUERY_BUSINESS_OUTPUTS),
        default=[],
        dest="business_outputs",
        help=(
            "Repeat one business result field; the Gateway derives the native "
            "projection and returns a stable business key"
        ),
    )
    query_object.add_argument(
        "--include-related", nargs="+", action="append", default=[],
        dest="related_outputs", metavar="PATH_OR_OUTPUT",
        help="Return a closed output along singleton or list relations, retaining each queried object's identity",
    )
    for related_option in RELATED_FIELD_MODES:
        query_object.add_argument(related_option, nargs="+", action="append", default=[],
            dest=related_option[2:].replace("-", "_"), metavar="PATH_OR_MEANING",
            help="Read a live-discovered field on actual related object/member scopes; final argument is its user-facing meaning")
    query_object.add_argument(
        "--include-field",
        action="append",
        default=[],
        dest="custom_field_meanings",
        help=(
            "Repeat one user-facing custom property/reference meaning; the Gateway "
            "discovers and binds the exact live field before object.get"
        ),
    )
    query_object.add_argument(
        "--include-override-source-value",
        action="append",
        default=[],
        dest="override_source_value_meanings",
        metavar="MEANING",
        help=(
            "Read one live-discovered property's value on its source of override; "
            "not an ancestor identity or a runtime RTPC/audio result"
        ),
    )
    query_object.add_argument(
        "--include-local-reference", action="append", default=[],
        dest="local_reference_meanings", metavar="MEANING",
        help="Read one live-discovered reference stored directly on the queried object",
    )
    query_object.add_argument('--where-field', nargs=4, action='append', default=[],
        metavar=('MODE','MEANING','COMPARISON','VALUE'),
        help='Filter the complete source using a live-discovered property/reference and closed value-source mode before the final root limit')
    query_object.add_argument(
        "--predicate",
        nargs=2,
        action="append",
        default=[],
        metavar=("BUSINESS_CONDITION", "VALUE"),
        dest="business_predicates",
        help=(
            "Repeat one closed business condition and value; the Gateway "
            "derives the native accessor, operator, and wire type"
        ),
    )
    query_object.add_argument(
        "--match-original-file-path",
        action="append",
        dest="match_original_file_paths",
        metavar="ABSOLUTE_PATH",
        help=(
            "Repeat for 1..64 absolute Media Pool candidate paths; only the fixed "
            "2025.1 AudioFileSource max-1000 reference-match mode accepts this option"
        ),
    )
    query_object.add_argument(
        "--relationship",
        action="append",
        choices=tuple(QUERY_BUSINESS_RELATIONSHIPS),
        dest="relationships",
        help=(
            "Repeat one user-requested object relationship; the Gateway "
            "derives the exact WAQL select token and order"
        ),
    )
    query_object.add_argument(
        "--view",
        choices=tuple(QUERY_BUSINESS_VIEWS),
        dest="business_view",
        help=(
            "Select one Gateway-owned diagnostic view; the Gateway owns its "
            "complete projection and one exact-object bound. Do not combine "
            "--include, --include-related, --include-field, --include-override-source-value, --include-local-reference, --relationship, --predicate, or "
            "--max-results; use a separate exact-object query for extra fields"
        ),
    )
    query_object.add_argument(
        "--detail",
        action="store_true",
        help=(
            "Include the compiled semantic preview and dispatcher evidence on "
            "success; failures skip compact projection but still obey the "
            "global result ceiling"
        ),
    )

    metadata = subparsers.add_parser(
        "metadata",
        help="Run one fixed property/reference metadata query through its semantic builder",
    )
    metadata.add_argument(
        "operation",
        choices=(
            "types",
            "media-pool-fields",
            "list",
            "detail",
            "discover",
            "property-state",
            "attenuation",
        ),
    )
    metadata_scope = metadata.add_mutually_exclusive_group()
    metadata_scope.add_argument("--type-selection", dest="metadata_type_selection",
                               help="Copy a disclosed live type selection for class metadata")
    metadata_scope.add_argument(
        "--path-segment",
        action="append",
        dest="metadata_path_segments",
        help=(
            "Repeat one user-visible object hierarchy name per level; the "
            "Gateway constructs the exact Wwise object scope"
        ),
    )
    metadata_scope.add_argument(
        "--kind",
        choices=QUERY_BUSINESS_KINDS,
        dest="metadata_semantic_kind",
        help=(
            "Closed business kind for class-scoped field discovery; the Gateway "
            "derives the exact versioned metadata type"
        ),
    )
    metadata_scope.add_argument(
        "--custom-kind",
        dest="metadata_custom_kind_meaning",
        help=(
            "User-facing custom object/plug-in kind meaning; the Gateway binds "
            "it to one exact live Wwise metadata type"
        ),
    )
    metadata_scope.add_argument(
        "--exact-id",
        dest="metadata_exact_id",
        help="Exact canonical object GUID returned by a prior bounded query",
    )
    metadata.add_argument(
        "--meaning",
        action="append",
        dest="metadata_meanings",
        metavar="USER_FACING_FIELD_MEANING",
        help=(
            "Repeat one user-facing property/reference meaning; the Gateway "
            "discovers the exact live field metadata"
        ),
    )
    metadata.add_argument("--page")
    metadata.add_argument("--page-size", type=int, default=20)
    metadata.add_argument("--selection", help="Copy an exact listed locator; field detail/property-state or type selection")
    metadata.add_argument("--detail-page", help="Copy the exact continuation from a metadata detail page")
    metadata.add_argument("--detail-view", choices=("raw", "choices", "dependencies"), default="raw")
    metadata.add_argument("--detail-item", type=int)
    metadata.add_argument("--platform")
    metadata.add_argument(
        "--curve-role",
        metavar="CURVE_ROLE",
        dest="curve_role",
        help=(
            "User-facing attenuation curve role; the Gateway derives Wwise's "
            "exact curveType token. Use request-schema for the configured version's choices"
        ),
    )
    metadata.set_defaults(
        object=None,
        class_id=None,
        object_type=None,
        property=None,
        curve_type=None,
        queries=None,
        limit=None,
        detail=False,
    )

    wait_topic = subparsers.add_parser(
        "wait-topic",
        help="Collect a bounded count of manifest topic events, with optional payload match and guaranteed cleanup",
    )
    wait_topic.add_argument("api")
    add_topic_business_input_arguments(wait_topic)
    wait_topic.add_argument(
        "--event-count",
        type=int,
        default=1,
        metavar=f"1..{MAX_WAIT_EVENT_COUNT}",
        help=(
            "Number of matching events to collect before unsubscribe; defaults to 1 "
            f"and is capped at {MAX_WAIT_EVENT_COUNT}"
        ),
    )
    wait_topic.add_argument(
        "--no-timeout",
        action="store_true",
        help=(
            "Wait without a Skill-imposed time limit until the requested bounded "
            "event count arrives or the command is cancelled; cannot be combined "
            "with global --timeout"
        ),
    )

    stream_topic = subparsers.add_parser(
        "stream-topic",
        help=(
            "Keep one manifest topic subscription open and emit each matching "
            "event immediately as a flushed JSON record"
        ),
    )
    stream_topic.add_argument("api")
    add_topic_business_input_arguments(stream_topic)
    stream_topic.add_argument(
        "--event-count",
        type=int,
        default=None,
        metavar=f"1..{MAX_WAIT_EVENT_COUNT}",
        help=(
            "Explicit maximum matching-event count before unsubscribe; required "
            f"for finite and no-time-limit streams and capped at {MAX_WAIT_EVENT_COUNT}"
        ),
    )
    stream_idle = stream_topic.add_mutually_exclusive_group()
    stream_idle.add_argument(
        "--idle-timeout", type=float,
        help="Stop after this many positive finite seconds without a matching event; defaults to 300 only when no total --timeout is supplied",
    )
    stream_idle.add_argument(
        "--no-idle-timeout", action="store_true",
        help="Explicitly wait for the bounded event count without an idle cutoff",
    )

    topic_schema = subparsers.add_parser(
        "topic-schema",
        help="Describe exact-version business subscription options and event matching offline",
    )
    topic_schema.add_argument("api")
    topic_schema.add_argument(
        "--catalog",
        action="store_true",
        help=(
            "Disclose the complete bounded complex row and exact-entry catalogs; "
            "the SoundBank-generated shortcut view omits them by default"
        ),
    )
    topic_schema.add_argument(
        "--row",
        help=(
            "Disclose the stable scalar fields for one business event-row "
            "collection"
        ),
    )
    topic_schema.add_argument(
        "--row-field-group",
        help="Disclose one field group within the selected event-row collection",
    )
    topic_schema.add_argument(
        "--entry",
        help=(
            "Disclose object/list fields for one exact event-entry scope"
        ),
    )
    topic_schema.add_argument(
        "--match-group",
        help="Disclose stable scalar fields for one event-match root",
    )

    capabilities = subparsers.add_parser(
        "capabilities",
        help="List a compact packaged version-aware capability matrix without connecting to Wwise",
        description=(
            "Start with --summary-only for a broad overview, then add filters for compact rows. "
            "Use describe <uri> for one known capability."
        ),
    )
    capabilities.add_argument("--all-versions", action="store_true")
    capability_source = capabilities.add_mutually_exclusive_group()
    capability_source.add_argument("--native-host", choices=NATIVE_HOSTS, help="Inspect complete attested native reflection independently of executable profiles")
    capability_source.add_argument(
        "--profile",
        choices=(CONSOLE_EXECUTION_PROFILE, AUTHORING_UI_EXECUTION_PROFILE),
        default=CONSOLE_EXECUTION_PROFILE,
        help=(
            "Inspect the packaged WwiseConsole profile (default) or the "
            "Console-plus-five-URI Authoring UI supplement; this offline "
            "selection never overrides live host detection"
        ),
    )
    capabilities.add_argument("--offset", type=int, default=0, help="First matching row for complete offline pagination")
    capabilities.add_argument("--category")
    capabilities.add_argument("--item-type", choices=("function", "topic"))
    capabilities.add_argument("--family")
    capabilities.add_argument("--route")
    capabilities.add_argument("--query", help="Case-insensitive URI substring filter")
    capabilities.add_argument(
        "--summary-only",
        action="store_true",
        help="Return aggregate counts without any capability rows",
    )
    capabilities.add_argument(
        "--detail",
        action="store_true",
        help="Expand returned rows with interface, schema-summary, policy, and evidence detail",
    )
    capabilities.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum returned rows; defaults to 50, while 0 explicitly returns every match",
    )

    describe = subparsers.add_parser(
        "describe",
        help="Describe one URI, its schema, stable route, safety gate, request template when reviewed, and evidence boundary offline",
    )
    describe.add_argument("api")
    description_source = describe.add_mutually_exclusive_group()
    description_source.add_argument("--native-host", choices=NATIVE_HOSTS, help="Inspect host-specific native schema truth without enabling execution")
    describe.add_argument("--all-versions", action="store_true")
    description_source.add_argument(
        "--profile",
        choices=(CONSOLE_EXECUTION_PROFILE, AUTHORING_UI_EXECUTION_PROFILE),
        default=CONSOLE_EXECUTION_PROFILE,
        help=(
            "Inspect the packaged WwiseConsole profile (default) or the "
            "Console-plus-five-URI Authoring UI supplement; this offline "
            "selection never overrides live host detection"
        ),
    )
    describe.add_argument(
        "--full-schema",
        action="store_true",
        help="Include the complete reflected schema; defaults to a compact schema summary",
    )

    operations = subparsers.add_parser(
        "operations",
        help="List compact transaction operations and explicit non-executable boundaries offline",
        description=(
            "Return the compact broad operation inventory. For one named operation, use "
            "operation-schema <name> directly."
        ),
    )
    operations.add_argument(
        "--detail",
        action="store_true",
        help="Expand inventory rows with nested request contracts, constraints, and identity rules",
    )
    operation_schema = subparsers.add_parser(
        "operation-schema",
        help="Describe one closed operation request shape, versioned CLI templates when applicable, and its execution boundary offline",
    )
    operation_schema.add_argument("operation")
    operation_schema.add_argument("--design", action="store_true")
    query_schema = subparsers.add_parser(
        "query-schema",
        help="Browse the offline object query directory (summary by default)",
    )
    query_schema.add_argument("--all-versions", action="store_true")
    query_view = query_schema.add_mutually_exclusive_group()
    query_view.add_argument(
        "--full", dest="schema_view", action="store_const", const="full",
        help="Return the complete business query description for audit",
    )
    query_view.add_argument(
        "--section", dest="schema_view", action=_SingleSchemaSelection,
        choices=tuple(QUERY_SCHEMA_SECTIONS),
        help="Describe one section of the business query for the selected version",
    )
    query_view.add_argument(
        "--output", action=_SingleSchemaSelection,
        choices=tuple(QUERY_BUSINESS_OUTPUTS),
        help="Describe one closed business output, its native result shape and version availability",
    )
    query_view.add_argument(
        "--advanced",
        action="store_true",
        help=(
            "Disclose the bounded native WAQL fallback when the business "
            "declaration cannot express a required server-side read semantic"
        ),
    )

    object_types = subparsers.add_parser(
        "object-types",
        help=(
            "Search the compact packaged Wwise object-type catalog without "
            "connecting to Wwise"
        ),
    )
    object_types.add_argument("--all-versions", action="store_true")
    object_types.add_argument(
        "--query",
        help="Case-insensitive name/category keywords; all keywords must match",
    )
    object_types.add_argument(
        "--object-type",
        help="Exact broad type/category filter, for example WObject or Conversion",
    )
    object_types.add_argument(
        "--limit",
        type=int,
        default=20,
        metavar=f"1..{MAX_OBJECT_TYPE_SEARCH_RESULTS}",
        help=(
            "Maximum rows returned per version; defaults to 20 and is capped "
            f"at {MAX_OBJECT_TYPE_SEARCH_RESULTS}"
        ),
    )
    object_types.add_argument(
        "--summary-only",
        action="store_true",
        help="Return only packaged catalog counts and digests",
    )

    subparsers.add_parser(
        "config-show",
        help="Show effective public config and its external/legacy source without connecting to Wwise",
    )
    config_set = subparsers.add_parser(
        "config-set",
        help="Atomically save public config outside the Skill checkout without connecting to Wwise",
    )
    config_set.add_argument(
        "--reset",
        action="store_true",
        help="Replace an unreadable or invalid external config with validated defaults before applying changes",
    )
    config_set.add_argument("--wwise-version")
    config_set.add_argument("--clear-wwise-version", action="store_true")
    config_set.add_argument("--waapi-host")
    config_set.add_argument("--waapi-port")
    config_set.add_argument("--clear-waapi-port", action="store_true")
    config_set.add_argument("--project-modification-policy")
    config_set.add_argument("--source-control-profile")
    config_set.add_argument("--clear-source-control-profile", action="store_true")

    draft_start = subparsers.add_parser(
        "draft-start",
        help=(
            "Start one task-capability-bound Operation Draft without connecting "
            "to Wwise or creating a transaction Preview"
        ),
    )
    draft_start.add_argument("operation")
    draft_start.add_argument("--design", action="store_true")

    draft_start_undo_child = subparsers.add_parser(
        "draft-start-undo-child",
        help=(
            "Start one parent-owned Business Draft child without exposing an "
            "independent child Preview"
        ),
    )
    draft_start_undo_child.add_argument("draft_id")
    draft_start_undo_child.add_argument("--task-authority", required=True)
    draft_start_undo_child.add_argument(
        "--expected-revision", required=True, type=int
    )
    draft_start_undo_child.add_argument("--operation", required=True)

    draft_apply = subparsers.add_parser(
        "draft-apply",
        help="Apply one closed typed action to an authorized Operation Draft offline",
    )
    draft_apply.add_argument("draft_id")
    draft_apply.add_argument("--task-authority", required=True)
    draft_apply.add_argument("--expected-revision", required=True, type=int)
    draft_apply.add_argument(
        "--compact",
        action="store_true",
        help=(
            "Return only this action's result and a bounded composition summary; "
            "use draft-inspect for the complete current facts"
        ),
    )

    draft_business_configure = subparsers.add_parser(
        "draft-business-configure",
        help="Set complete high-level audio import batch behavior offline",
    )
    _add_business_draft_binding_arguments(draft_business_configure)
    draft_business_configure.add_argument(
        "--mode", choices=("create", "reimport", "replace")
    )
    draft_business_configure.add_argument(
        "--name-conflict",
        choices=("fail", "rename", "merge", "replace"),
    )
    draft_business_configure.add_argument("--replace-owner-handle")
    draft_business_configure.add_argument("--platform")
    draft_business_configure.add_argument("--voice-source-completion", choices=("separate-previews", "atomic-required"))
    draft_business_configure.add_argument(
        "--list-behavior",
        choices=("append", "replace-all"),
    )
    source_control = draft_business_configure.add_mutually_exclusive_group()
    source_control.add_argument(
        "--add-to-source-control",
        dest="add_to_source_control",
        action="store_true",
    )
    source_control.add_argument(
        "--no-add-to-source-control",
        dest="add_to_source_control",
        action="store_false",
    )
    draft_business_configure.set_defaults(add_to_source_control=None)
    check_out = draft_business_configure.add_mutually_exclusive_group()
    check_out.add_argument(
        "--check-out-from-source-control",
        dest="check_out_from_source_control",
        action="store_true",
    )
    check_out.add_argument(
        "--no-check-out-from-source-control",
        dest="check_out_from_source_control",
        action="store_false",
    )
    draft_business_configure.set_defaults(check_out_from_source_control=None)
    draft_business_configure.add_argument(
        "--default",
        action="append",
        nargs=2,
        default=[],
        metavar=("FIELD", "VALUE"),
    )
    draft_business_configure.add_argument(
        "--default-field-value",
        action="append",
        nargs=2,
        default=[],
        metavar=("FIELD_HANDLE", "VALUE"),
    )
    draft_business_configure.add_argument("--default-event-parent-handle")
    draft_business_configure.add_argument("--default-event-name")
    draft_business_configure.add_argument(
        "--default-event-action",
        choices=("Play", "Stop", "Pause", "Resume", "Break", "Seek"),
    )

    draft_declare_import_batch = subparsers.add_parser(
        "draft-declare-import-batch",
        help=(
            "Append one bounded high-level audio import chunk without native "
            "WAAPI rows or JSON shell quoting"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_import_batch)
    draft_declare_import_batch.add_argument(
        "--row-order",
        action="append",
        nargs="+",
        required=True,
        metavar="ID",
        help=(
            "Supply one to six IDs in exact requested import order; the option "
            "may also be repeated with one ID each"
        ),
    )
    draft_declare_import_batch.add_argument(
        "--new-root-row",
        action="append",
        nargs=4,
        default=[],
        metavar=("ID", "PARENT_HANDLE", "NAME", "KIND"),
    )
    draft_declare_import_batch.add_argument(
        "--new-child-row",
        action="append",
        nargs=4,
        default=[],
        metavar=("ID", "PARENT_ID", "NAME", "KIND"),
    )
    draft_declare_import_batch.add_argument(
        "--new-row",
        action="append",
        nargs=4,
        default=[],
        metavar=("ID", "PARENT_HANDLE_OR_ID", "NAME", "KIND"),
    )
    draft_declare_import_batch.add_argument(
        "--existing-row",
        action="append",
        nargs=2,
        default=[],
        metavar=("ID", "OBJECT_HANDLE"),
    )
    draft_declare_import_batch.add_argument(
        "--field",
        action="append",
        nargs=3,
        default=[],
        metavar=("ID", "FIELD", "VALUE"),
    )
    draft_declare_import_batch.add_argument(
        "--field-value",
        action="append",
        nargs=3,
        default=[],
        metavar=("ID", "FIELD_HANDLE", "VALUE"),
    )
    draft_declare_import_batch.add_argument(
        "--media-directory",
        metavar="ABSOLUTE_DIRECTORY",
    )
    draft_declare_import_batch.add_argument(
        "--media-file",
        action="append",
        nargs=2,
        default=[],
        metavar=("ID", "FILE_NAME"),
    )
    draft_declare_import_batch.add_argument(
        "--switch-value",
        action="append",
        nargs=2,
        default=[],
        metavar=("ID", "VALUE"),
    )
    draft_declare_import_batch.add_argument(
        "--event",
        action="append",
        nargs=4,
        default=[],
        metavar=("ID", "PARENT_HANDLE", "NAME", "ACTION"),
    )

    draft_declare_object_change = subparsers.add_parser(
        "draft-declare-object-change",
        help=(
            "Declare one simple existing-object business outcome using only "
            "operation-specific scalar facts; bound object roles stay inside the Draft"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_object_change)
    draft_declare_object_change.add_argument("--new-name")
    draft_declare_object_change.add_argument("--notes")
    draft_declare_object_change.add_argument(
        "--name-conflict",
        choices=("fail", "rename", "replace"),
    )
    add_source = draft_declare_object_change.add_mutually_exclusive_group()
    add_source.add_argument(
        "--add-to-source-control",
        dest="add_to_source_control",
        action="store_true",
    )
    add_source.add_argument(
        "--no-add-to-source-control",
        dest="add_to_source_control",
        action="store_false",
    )
    check_out_change = draft_declare_object_change.add_mutually_exclusive_group()
    check_out_change.add_argument(
        "--check-out-from-source-control",
        dest="check_out_from_source_control",
        action="store_true",
    )
    check_out_change.add_argument(
        "--no-check-out-from-source-control",
        dest="check_out_from_source_control",
        action="store_false",
    )
    saved_source_proof = draft_declare_object_change.add_mutually_exclusive_group()
    saved_source_proof.add_argument(
        "--verify-saved-source",
        action="store_true",
        help="Opt in to saved Source preservation proof where supported; any project Save requires separate authorization.",
    )
    saved_source_proof.add_argument(
        "--no-verify-saved-source",
        dest="verify_saved_source",
        action="store_false",
    )
    draft_declare_object_change.set_defaults(
        add_to_source_control=None,
        check_out_from_source_control=None,
        verify_saved_source=None,
    )

    draft_declare_switch_assignment = subparsers.add_parser(
        "draft-declare-switch-assignment",
        help=(
            "Declare one Switch Container child and Switch/State value "
            "relationship using only live-bound object handles"
        ),
    )
    _add_business_draft_binding_arguments(
        draft_declare_switch_assignment
    )
    draft_declare_switch_assignment.add_argument(
        "--switch-container-handle",
        required=True,
    )
    draft_declare_switch_assignment.add_argument(
        "--child-handle",
        required=True,
    )
    draft_declare_switch_assignment.add_argument(
        "--state-or-switch-handle",
        required=True,
    )

    draft_declare_soundbank_plan = subparsers.add_parser(
        "draft-declare-soundbank-plan",
        help=(
            "Declare one complete high-level SoundBank plan using bound "
            "objects, stable business choices, and exact caller artifacts"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_soundbank_plan)
    add_soundbank_plan_arguments(draft_declare_soundbank_plan)

    draft_declare_artifact_plan = subparsers.add_parser(
        "draft-declare-artifact-plan",
        help=(
            "Declare one complete tabular or Lua artifact plan while the "
            "Gateway owns native loader fields and source authority"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_artifact_plan)
    add_exact_artifact_plan_arguments(draft_declare_artifact_plan)
    draft_declare_cli_console_plan = subparsers.add_parser(
        "draft-declare-cli-console-plan",
        help=(
            "Declare one complete project/build outcome while the Gateway owns "
            "native Wwise CLI and Console request construction"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_cli_console_plan)
    add_cli_console_plan_arguments(draft_declare_cli_console_plan)
    authoring_resource = subparsers.add_parser("authoring-resource", help="Recover owned cleanup authority from one sealed native creation result")
    authoring_resource.add_argument("transaction_id")
    draft_model_plan = subparsers.add_parser("draft-declare-model-plan", help="Declare an owned Authoring window/model/widget outcome")
    _add_business_draft_binding_arguments(draft_model_plan)
    draft_model_plan.add_argument("--plan", required=True)
    draft_layout_plan = subparsers.add_parser("draft-declare-layout-plan", help="Declare one closed Authoring layout outcome")
    _add_business_draft_binding_arguments(draft_layout_plan)
    draft_layout_plan.add_argument("--layout-handle", required=True)
    draft_layout_plan.add_argument("--new-layout-name")
    draft_layout_plan.add_argument('--reset-scope', choices=('native_omission', 'empty_selection', 'selected_layouts'))
    draft_layout_plan.add_argument('--reset-layout-handle', action='append', default=[])
    draft_layout_plan.add_argument("--view-handle")
    draft_layout_plan.add_argument("--position-x", type=int)
    draft_layout_plan.add_argument("--position-y", type=int)
    draft_layout_plan.add_argument("--blueprint")
    draft_layout_plan.add_argument('--splitter-handle')
    draft_layout_plan.add_argument('--pixel-delta', type=int)
    draft_layout_plan.add_argument('--target-element-handle')
    draft_layout_plan.add_argument('--dock-side', choices=('left', 'right', 'top', 'bottom'))
    draft_layout_plan.add_argument('--view-type')
    draft_layout_plan.add_argument('--initial-x', type=int)
    draft_layout_plan.add_argument('--initial-y', type=int)
    draft_declare_host_plan = subparsers.add_parser(
        "draft-declare-host-plan",
        help=(
            "Declare one complete test-tone or Authoring-project outcome while "
            "the Gateway owns native host request construction"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_host_plan)
    add_host_ui_debug_plan_arguments(draft_declare_host_plan)

    draft_declare_ui_plan = subparsers.add_parser(
        "draft-declare-ui-plan",
        help=(
            "Declare one closed Authoring UI capture, execute, register header, "
            "or unregister business plan"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_ui_plan)
    add_authoring_ui_plan_arguments(draft_declare_ui_plan)

    draft_add_ui_command = subparsers.add_parser(
        "draft-add-ui-command",
        help=(
            "Append the next complete high-level command descriptor to a "
            "count-bound Authoring UI registration plan"
        ),
    )
    _add_business_draft_binding_arguments(draft_add_ui_command)
    add_authoring_ui_command_arguments(draft_add_ui_command)

    draft_declare_debug_intent = subparsers.add_parser(
        "draft-declare-debug-intent",
        help=(
            "Declare one stable Debug mode outcome or one zero-value "
            "deliberate host-control intent"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_debug_intent)
    add_debug_intent_arguments(draft_declare_debug_intent)

    draft_declare_undo_plan = subparsers.add_parser(
        "draft-declare-undo-plan",
        help=(
            "Declare one display name and an ordered list of checked child "
            "Business Draft snapshots"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_undo_plan)
    draft_declare_undo_plan.add_argument("--display-name", required=True)
    draft_declare_undo_plan.add_argument("--failure-cancellation",
        choices=("undo-changes", "preserve-changes", "native-default"))
    draft_declare_undo_plan.add_argument(
        "--child-draft",
        action="append",
        nargs=2,
        required=True,
        metavar=("DRAFT_ID", "TASK_AUTHORITY"),
    )

    draft_declare_core_plan = subparsers.add_parser(
        "draft-declare-core-plan",
        help=(
            "Declare one complete reviewed Core business plan while the "
            "Gateway owns the native request"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_core_plan)
    draft_declare_core_plan.add_argument(
        "--role",
        action="append",
        nargs=2,
        default=[],
        metavar=("ROLE", "BOUND_OBJECT_HANDLE"),
    )
    draft_declare_core_plan.add_argument(
        "--type", action="append", nargs=2, default=[],
        metavar=("BUSINESS_FIELD", "BOUND_TYPE_HANDLE"),
    )
    draft_declare_core_plan.add_argument(
        "--field",
        action="append",
        nargs=2,
        default=[],
        metavar=("BUSINESS_FIELD", "BOUND_FIELD_HANDLE"),
    )
    draft_declare_core_plan.add_argument(
        "--value",
        action="append",
        nargs=2,
        default=[],
        metavar=("BUSINESS_FIELD", "VALUE"),
    )
    draft_declare_core_plan.add_argument(
        "--empty", action="append", default=[], metavar="BUSINESS_COLLECTION",
        help="Explicit empty replacement for a collection disclosed by this operation",
    )
    draft_declare_core_plan.add_argument(
        "--item",
        action="append",
        nargs=2,
        default=[],
        metavar=("BUSINESS_COLLECTION", "VALUE"),
    )
    draft_declare_core_plan.add_argument(
        "--curve-point",
        action="append",
        nargs=3,
        default=[],
        metavar=("X", "Y", "SHAPE"),
    )
    draft_declare_core_plan.add_argument(
        "--blend-edge",
        action="append",
        nargs=4,
        default=[],
        metavar=("EDGE_POSITION", "FADE_MODE", "FADE_POSITION_OR_NONE", "SHAPE"),
    )

    draft_declare_project_setting_plan = subparsers.add_parser(
        "draft-declare-project-setting-plan",
        help=(
            "Declare one complete Game Parameter range or Sound active-source "
            "outcome while the Gateway owns the native request"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_project_setting_plan)
    draft_declare_project_setting_plan.add_argument(
        "--sound-handle",
        help="Opaque handle returned for the exact Sound role",
    )
    draft_declare_project_setting_plan.add_argument(
        "--source-handle",
        help="Opaque handle returned for the exact AudioFileSource role",
    )
    draft_declare_project_setting_plan.add_argument(
        "--game-parameter-handle",
        help="Opaque handle returned for the exact Game Parameter role",
    )
    draft_declare_project_setting_plan.add_argument(
        "--minimum",
        help="Requested finite Game Parameter minimum",
    )
    draft_declare_project_setting_plan.add_argument(
        "--maximum",
        help="Requested finite Game Parameter maximum",
    )
    draft_declare_project_setting_plan.add_argument(
        "--curve-update-outcome",
        choices=("stretch", "preserve-x"),
        help="How existing Game Parameter curves respond to the new range",
    )
    draft_declare_project_setting_plan.add_argument(
        "--platform-name",
        help="Optional exact installed platform for the active source",
    )
    draft_declare_runtime_control_plan = subparsers.add_parser(
        "draft-declare-runtime-control-plan",
        help=(
            "Declare one complete runtime inspection/control outcome while the "
            "Gateway owns native enums, handles, and request construction"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_runtime_control_plan)
    draft_declare_runtime_control_plan.add_argument(
        "--cursor-move",
        choices=(
            "first-frame",
            "last-frame",
            "next-frame",
            "previous-frame",
        ),
    )
    draft_declare_runtime_control_plan.add_argument(
        "--cursor-target-ms",
        type=int,
    )
    capture_data_input = draft_declare_runtime_control_plan.add_mutually_exclusive_group()
    capture_data_input.add_argument(
        "--capture-data",
        action="append",
        nargs=2,
        default=[],
        metavar=("DATA_SET", "ENABLE_OR_DISABLE"),
    )
    capture_data_input.add_argument("--capture-data-empty", action="store_true")
    draft_declare_runtime_control_plan.add_argument("--message")
    draft_declare_runtime_control_plan.add_argument("--log-channel")
    draft_declare_runtime_control_plan.add_argument(
        "--severity",
        choices=("message", "warning", "error", "fatal"),
    )
    draft_declare_runtime_control_plan.add_argument("--remote-host")
    draft_declare_runtime_control_plan.add_argument("--application-name")
    draft_declare_runtime_control_plan.add_argument("--command-port", type=int)
    draft_declare_runtime_control_plan.add_argument(
        "--notification-port",
        type=int,
    )
    draft_declare_runtime_control_plan.add_argument("--target-handle")
    draft_declare_runtime_control_plan.add_argument("--game-object-id", type=int)
    draft_declare_runtime_control_plan.add_argument("--transport-handle")
    draft_declare_runtime_control_plan.add_argument(
        "--audition-action",
        choices=("play", "stop", "pause", "toggle-play-stop", "play-directly"),
    )
    draft_declare_runtime_control_plan.add_argument(
        "--transport-scope",
        choices=("one-transport", "all-active"),
    )
    draft_declare_runtime_control_plan.add_argument(
        "--audition-media",
        choices=("originals", "converted"),
    )
    draft_declare_runtime_control_plan.add_argument("--meter-object-handle")
    draft_declare_runtime_control_plan.add_argument("--capture-output-directory")
    draft_declare_runtime_control_plan.add_argument("--capture-name")
    draft_declare_soundengine_plan = subparsers.add_parser(
        "draft-declare-soundengine-plan",
        help=(
            "Declare one complete SoundEngine outcome while the Gateway owns "
            "native IDs, overloads, arrays, and request construction"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_soundengine_plan)
    draft_declare_soundengine_plan.add_argument("--monitor-message")
    draft_declare_soundengine_plan.add_argument("--game-object-name")
    draft_declare_soundengine_plan.add_argument("--game-object-handle")
    draft_declare_soundengine_plan.add_argument("--all-game-objects", action="store_true", default=None)
    draft_declare_soundengine_plan.add_argument("--event-handle")
    draft_declare_soundengine_plan.add_argument("--action")
    draft_declare_soundengine_plan.add_argument("--playing-handle")
    draft_declare_soundengine_plan.add_argument("--fade-duration-ms", type=int)
    draft_declare_soundengine_plan.add_argument("--fade-curve")
    draft_declare_soundengine_plan.add_argument("--position-ms", type=int)
    draft_declare_soundengine_plan.add_argument("--position-percent", type=float)
    draft_declare_soundengine_plan.add_argument(
        "--nearest-marker",
        action="store_true",
        default=None,
    )
    draft_declare_soundengine_plan.add_argument("--state-group-handle")
    draft_declare_soundengine_plan.add_argument("--state-handle")
    draft_declare_soundengine_plan.add_argument("--switch-group-handle")
    draft_declare_soundengine_plan.add_argument("--switch-handle")
    draft_declare_soundengine_plan.add_argument("--trigger-handle")
    draft_declare_soundengine_plan.add_argument("--game-parameter-handle")
    draft_declare_soundengine_plan.add_argument("--value", type=float)
    draft_declare_soundengine_plan.add_argument("--global-scope", action="store_true", default=None)
    draft_declare_soundengine_plan.add_argument("--sound-bank-handle")
    draft_declare_soundengine_plan.add_argument("--emitter-handle")
    draft_declare_soundengine_plan.add_argument(
        "--listener-handle",
        action="append",
    )
    draft_declare_soundengine_plan.add_argument(
        "--clear-listeners",
        action="store_true",
        default=None,
    )
    draft_declare_soundengine_plan.add_argument(
        "--position-frame",
        type=float,
        nargs=9,
        action="append",
    )
    draft_declare_soundengine_plan.add_argument("--obstruction-percent", type=float)
    draft_declare_soundengine_plan.add_argument("--occlusion-percent", type=float)
    draft_declare_soundengine_plan.add_argument(
        "--attenuation-scale-percent",
        type=float,
    )
    draft_declare_soundengine_plan.add_argument("--volume-db", type=float)
    draft_declare_soundengine_plan.add_argument("--volume-percent", type=float)
    draft_declare_soundengine_plan.add_argument("--all-listeners", action="store_true", default=None)
    draft_declare_soundengine_plan.add_argument("--multi-position-mode")
    draft_declare_soundengine_plan.add_argument("--clear-positions", action="store_true", default=None)
    draft_declare_soundengine_plan.add_argument("--spatialization")
    draft_declare_soundengine_plan.add_argument("--channel-layout")
    draft_declare_soundengine_plan.add_argument("--channel-layout-kind")
    draft_declare_soundengine_plan.add_argument(
        "--channel-speaker",
        action="append",
    )
    draft_declare_soundengine_plan.add_argument("--channel-count", type=int)
    draft_declare_soundengine_plan.add_argument(
        "--speaker-offset-db",
        nargs=2,
        action="append",
    )
    draft_declare_soundengine_plan.add_argument(
        "--channel-offset-db",
        nargs=2,
        action="append",
    )
    draft_declare_soundengine_plan.add_argument(
        "--aux-send",
        nargs=3,
        action="append",
    )
    draft_declare_soundengine_plan.add_argument(
        "--aux-send-all-listeners", nargs=2, action="append",
    )
    draft_declare_soundengine_plan.add_argument(
        "--clear-aux-sends",
        action="store_true",
        default=None,
    )
    draft_declare_source_control_plan = subparsers.add_parser(
        "draft-declare-source-control-plan",
        help=(
            "Declare one complete source-control file action or bounded external "
            "read while the Gateway owns native path construction"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_source_control_plan)
    add_source_control_arguments(
        draft_declare_source_control_plan,
        include_max_results=True,
    )

    draft_declare_field_change = subparsers.add_parser(
        "draft-declare-field-change",
        help=(
            "Declare one bound property, reference, or platform-link business "
            "outcome without naming its native Wwise token"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_field_change)
    draft_declare_field_change.add_argument("--object-handle", required=True)
    draft_declare_field_change.add_argument("--field-handle", required=True)
    outcome = draft_declare_field_change.add_mutually_exclusive_group(required=True)
    outcome.add_argument("--business-value")
    outcome.add_argument("--target-handle")
    outcome.add_argument("--clear-reference", action="store_true")
    outcome.add_argument("--link-state", choices=("linked", "unlinked"))
    outcome.add_argument("--new-control-input-kind")
    draft_declare_field_change.add_argument("--new-control-input-name")
    draft_declare_field_change.add_argument("--new-control-input-notes")
    draft_declare_field_change.add_argument("--new-control-input-field-value", action="append", nargs=2, default=[])

    draft_declare_rtpc = subparsers.add_parser(
        "draft-declare-rtpc",
        help=(
            "Declare one bound RTPC property, Control Input, and ordered "
            "business curve"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_rtpc)
    draft_declare_rtpc.add_argument("--declaration-id")
    draft_declare_rtpc.add_argument("--object-handle", required=True)
    draft_declare_rtpc.add_argument("--field-handle", required=True)
    rtpc_input = draft_declare_rtpc.add_mutually_exclusive_group(required=True)
    rtpc_input.add_argument("--control-input-handle")
    rtpc_input.add_argument("--new-control-input-kind")
    draft_declare_rtpc.add_argument("--new-control-input-name")
    draft_declare_rtpc.add_argument("--new-control-input-notes")
    draft_declare_rtpc.add_argument("--new-control-input-field-value", action="append", nargs=2, default=[])
    draft_declare_rtpc.add_argument(
        "--point",
        action="append",
        nargs=3,
        required=True,
        metavar=("X", "Y", "WWISE_SHAPE"),
    )
    draft_declare_rtpc.add_argument(
        "--mode",
        choices=("add-only", "add-or-update"),
    )
    draft_declare_rtpc.add_argument("--notes")

    draft_declare_new = subparsers.add_parser(
        "draft-declare-new",
        help="Declare one new Wwise descendant using only high-level business facts",
    )
    _add_business_declaration_arguments(draft_declare_new)
    draft_declare_new.add_argument("--parent-handle", required=True)
    draft_declare_new.add_argument("--name", help="Required for named descendants; omit only for a certified anonymous List member")
    draft_declare_new.add_argument("--kind", required=True)

    draft_declare_existing = subparsers.add_parser(
        "draft-declare-existing",
        help="Declare one change to an exact bound existing Wwise object",
    )
    _add_business_declaration_arguments(draft_declare_existing)
    draft_declare_existing.add_argument("--object-handle", required=True)

    draft_declare_existing_batch = subparsers.add_parser(
        "draft-declare-existing-batch",
        help=(
            "Atomically declare bounded changes to several exact existing "
            "objects using fixed business fields or selected scoped field handles"
        ),
    )
    _add_business_draft_binding_arguments(draft_declare_existing_batch)
    draft_declare_existing_batch.add_argument(
        "--row-order", action="append", required=True, metavar="DECLARATION_ID"
    )
    draft_declare_existing_batch.add_argument(
        "--row",
        action="append",
        nargs=2,
        required=True,
        metavar=("DECLARATION_ID", "OBJECT_HANDLE"),
    )
    draft_declare_existing_batch.add_argument(
        "--field",
        action="append",
        nargs=3,
        default=[],
        metavar=("DECLARATION_ID", "STABLE_FIELD", "VALUE"),
    )
    draft_declare_existing_batch.add_argument(
        "--field-value",
        action="append",
        nargs=3,
        default=[],
        metavar=("DECLARATION_ID", "FIELD_HANDLE", "VALUE"),
    )

    draft_add_media = subparsers.add_parser(
        "draft-add-media",
        help=(
            "Append one exact media artifact to an existing high-level object.set "
            "declaration without accepting a native import fragment"
        ),
    )
    _add_business_draft_binding_arguments(draft_add_media)
    draft_add_media.add_argument("--declaration-id", required=True)
    media_source = draft_add_media.add_mutually_exclusive_group(required=True)
    media_source.add_argument("--media-file")
    media_source.add_argument("--inline-wav")
    draft_add_media.add_argument("--kind")
    draft_add_media.add_argument("--language")
    draft_add_media.add_argument("--originals-subfolder")
    media_source_control = draft_add_media.add_mutually_exclusive_group()
    media_source_control.add_argument("--add-to-source-control", dest="media_add_to_source_control", action="store_true")
    media_source_control.add_argument("--no-add-to-source-control", dest="media_add_to_source_control", action="store_false")
    draft_add_media.set_defaults(media_add_to_source_control=None)

    draft_clear_object_list = subparsers.add_parser(
        "draft-clear-object-list",
        help=(
            "Declare one exact Wwise object-list clear through a bound owner "
            "without accepting an empty native list row"
        ),
    )
    _add_business_draft_binding_arguments(draft_clear_object_list)
    draft_clear_object_list.add_argument("--declaration-id", required=True)
    draft_clear_object_list.add_argument("--object-handle", required=True)
    draft_clear_object_list.add_argument("--list-name", required=True)

    draft_revise_declaration = subparsers.add_parser(
        "draft-revise-declaration",
        help="Replace the complete high-level field set of one declaration",
    )
    _add_business_declaration_arguments(draft_revise_declaration)

    draft_remove_declaration = subparsers.add_parser(
        "draft-remove-declaration",
        help="Remove one high-level declaration from an editable Draft",
    )
    _add_business_draft_binding_arguments(draft_remove_declaration)
    draft_remove_declaration.add_argument("--declaration-id", required=True)

    context_binding = subparsers.add_parser("draft-bind-switch-child-context", help="Bind a Switch child property target from exact owner and child handles")
    _add_business_draft_binding_arguments(context_binding)
    context_binding.add_argument("--owner-handle", required=True)
    context_binding.add_argument("--child-handle", required=True)

    draft_bind_object = subparsers.add_parser(
        "draft-bind-object",
        help="Resolve one exact live Wwise object into a task-local opaque handle",
    )
    _add_business_draft_binding_arguments(draft_bind_object)
    object_selector = draft_bind_object.add_mutually_exclusive_group(required=True)
    object_selector.add_argument("--object-id")
    object_selector.add_argument("--verified-created-from", metavar="TRANSACTION",
        help="Bind the independently verified root of one durable creation transaction; recheck its exact identity")
    draft_bind_object.add_argument("--created-result-handle",
        help="Copy one returned ordinary created result handle with --verified-created-from; recheck its exact sealed identity")
    object_selector.add_argument("--object-path-segment", action="append")
    object_selector.add_argument(
        "--exact-type-name",
        nargs=2,
        metavar=("TYPE", "NAME"),
    )
    object_selector.add_argument("--scoped-child-name")
    object_selector.add_argument("--direct-child-type")
    object_selector.add_argument(
        "--event-action-of-path-segment",
        action="append",
        help=(
            "Repeat the exact Event path root-to-leaf; the Gateway resolves its "
            "single direct Action child"
        ),
    )
    parent_selector = draft_bind_object.add_mutually_exclusive_group()
    parent_selector.add_argument("--parent-id")
    parent_selector.add_argument("--parent-path-segment", action="append")
    draft_bind_object.add_argument("--role")

    draft_discover_fields = subparsers.add_parser(
        "draft-discover-fields",
        help=(
            "Resolve user-facing field meaning into bounded live candidate handles"
        ),
    )
    _add_business_draft_binding_arguments(draft_discover_fields)
    discovery_scope = draft_discover_fields.add_mutually_exclusive_group(
        required=True
    )
    discovery_scope.add_argument("--object-handle")
    discovery_scope.add_argument("--type-handle")
    discovery_scope.add_argument("--semantic-kind")
    field_mode = draft_discover_fields.add_mutually_exclusive_group(required=True)
    field_mode.add_argument("--list", action="store_true", dest="list_fields")
    field_mode.add_argument("--selection")
    draft_discover_fields.add_argument("--page")
    draft_discover_fields.add_argument("--page-size", type=int, default=20)
    draft_discover_fields.add_argument("--detail-page")
    draft_discover_fields.add_argument("--detail-view", choices=("raw", "choices", "dependencies"), default="raw")
    draft_discover_fields.add_argument("--detail-item", type=int)
    field_mode.add_argument(
        "--meaning",
        action="append",
        dest="meanings",
        metavar="SEARCH_PHRASE",
    )
    draft_discover_fields.add_argument("--platform")
    draft_discover_fields.add_argument("--field-source", choices=("live", "documented-lists"), default="live")

    draft_discover_types = subparsers.add_parser(
        "draft-discover-types",
        help=(
            "Resolve a user-facing object or plug-in kind into bounded live "
            "type handles"
        ),
    )
    _add_business_draft_binding_arguments(draft_discover_types)
    draft_discover_types.add_argument(
        "--meaning",
        action="append",
        dest="meanings",
        required=True,
        metavar="SEARCH_PHRASE",
    )
    draft_discover_types.add_argument(
        "--role",
        choices=("object", "source", "effect", "sink", "metadata", "conversion"),
        required=True,
    )
    draft_apply.add_argument(
        "--facts",
        nargs=argparse.REMAINDER,
        help=(
            "Treat every remaining argv item as one typed action; this keeps "
            "option-looking strings as data"
        ),
    )

    draft_check = subparsers.add_parser(
        "draft-check",
        help=(
            "Live-validate one complete Operation Draft against bounded identity, "
            "metadata, project, and runtime evidence without creating a Preview"
        ),
    )
    draft_check.add_argument("draft_id")
    draft_check.add_argument(
        "--request-change", action="store_true",
        help="Revalidate this reviewed design for a new change request, without confirming it",
    )
    draft_check.add_argument("--task-authority", required=True)
    draft_check.add_argument("--expected-revision", required=True, type=int)
    draft_check.add_argument(
        "--detail",
        action="store_true",
        help="Include complete validation and dispatch evidence",
    )

    staged_source = subparsers.add_parser("continue-voice-source", help="Continue one verified staged Voice with its sealed Source intent")
    staged_source.add_argument("transaction_id")
    copy_proof = subparsers.add_parser('continue-source-copy-proof', help='Continue optional operation-owned saved Source preservation')
    copy_proof.add_argument('owner_id')
    copy_proof.add_argument('--task-authority')
    copy_proof.add_argument('--expected-revision', type=int)
    copy_proof.add_argument('--decline-save', action='store_true')
    preview_from_draft = subparsers.add_parser(
        "preview-from-draft",
        help=(
            "Seal one successfully checked Operation Draft through the canonical "
            "transaction Preview ingress"
        ),
    )
    preview_from_draft.add_argument("draft_id")
    preview_from_draft.add_argument("--task-authority", required=True)
    preview_from_draft.add_argument("--expected-revision", required=True, type=int)
    preview_from_draft.add_argument("--apply", action="store_true")
    preview_from_draft.add_argument(
        "--ttl",
        type=int,
        default=DEFAULT_PREVIEW_TTL_SECONDS,
    )

    draft_inspect = subparsers.add_parser(
        "draft-inspect",
        help="Inspect one authorized Operation Draft without connecting to Wwise",
    )
    draft_inspect.add_argument("draft_id")
    draft_inspect.add_argument("--task-authority", required=True)

    draft_cancel = subparsers.add_parser(
        "draft-cancel",
        help="Cancel one authorized editable Operation Draft without connecting to Wwise",
    )
    draft_cancel.add_argument("draft_id")
    draft_cancel.add_argument("--task-authority", required=True)
    draft_cancel.add_argument("--expected-revision", required=True, type=int)

    transaction_show = subparsers.add_parser(
        "transaction-show",
        help="Show one immutable preview, durable state, and hash-chained event journal offline",
    )
    transaction_show.add_argument("transaction_id")
    transaction_show.add_argument(
        "--summary-only",
        action="store_true",
        help="Return the request, prepared change summary, guard fingerprints, and event-chain summary without raw artifact internals",
    )

    transaction_show.add_argument('--none-state-outcome', choices=('eligible-bindings', 'actual-additions'),
        help='Read fixed bounded offline pages of disclosed media-ID None-state relationships or observed additions; never mutation authority')
    transaction_show.add_argument('--history-view', choices=('expectation', 'verification'),
        help='Read immutable stored history expectation or exact recorded verification in bounded lossless pages; copy generated hash/page continuation, no mutation authority')
    transaction_show.add_argument('--outcome-artifact-hash', help='Copy the immutable artifact hash from the generated outcome continuation')
    transaction_show.add_argument('--outcome-event-hash', help='Copy the exact verification_recorded event hash for the selected recorded outcome')
    transaction_show.add_argument('--outcome-page', help='Copy the exact Gateway-owned outcome or history-view page cursor')

    confirm = subparsers.add_parser(
        "confirm",
        help="Bind explicit confirmation to one immutable preview without connecting to Wwise",
    )
    confirm.add_argument("transaction_id")
    confirm.add_argument("--confirmation-token", required=True)

    reject = subparsers.add_parser("reject", help="Reject one awaiting transaction without connecting to Wwise")
    reject.add_argument("transaction_id")
    reject.add_argument("--reason", default="rejected by user")

    execute = subparsers.add_parser(
        "execute",
        help=(
            "Execute exactly one explicitly confirmed or policy-authorized "
            "immutable transaction after guard and role revalidation"
        ),
    )
    execute.add_argument("transaction_id")

    verify = subparsers.add_parser(
        "verify",
        help="Verify one executed transaction with its operation-specific readback",
    )
    verify.add_argument("transaction_id")

    return parser


def add_topic_business_input_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the one closed business Topic vocabulary to a subscription command."""

    parser.add_argument(
        "--topic-contract-digest",
        help=(
            "Exact contract digest copied from topic-schema; execution rejects "
            "a missing or stale business vocabulary before connecting"
        ),
    )
    parser.add_argument("--signal-model", help="For click/toggle Topics, one Gateway-owned frontend model resource")
    parser.add_argument("--signal-widget", help="For click/toggle Topics, one exact widget key in that model's owned template")
    parser.add_argument(
        "--include-object-identity",
        action="store_true",
        help=(
            "For soundbank.generated, return the SoundBank id, name, type, and "
            "path as one Gateway-owned business projection"
        ),
    )
    parser.add_argument(
        "--match-platform-name",
        help=(
            "For soundbank.generated, match the exact platform name without "
            "copying a reflected value-choice handle"
        ),
    )
    parser.add_argument(
        "--match-soundbank-name",
        help="For soundbank.generated, match the exact SoundBank object name",
    )
    parser.add_argument(
        "--topic-option",
        action="append",
        nargs=2,
        metavar=("FIELD", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--topic-option-empty",
        action="append",
        metavar="FIELD",
        default=[],
    )
    parser.add_argument(
        "--topic-option-as",
        action="append",
        nargs=3,
        metavar=("FIELD", "VALUE_CHOICE", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--event-match",
        action="append",
        nargs=2,
        metavar=("FIELD", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--event-empty",
        action="append",
        metavar="FIELD",
        default=[],
    )
    parser.add_argument(
        "--event-match-as",
        action="append",
        nargs=3,
        metavar=("FIELD", "VALUE_CHOICE", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--event-row",
        action="append",
        nargs=4,
        metavar=("COLLECTION", "INDICES", "FIELD", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--event-row-as",
        action="append",
        nargs=5,
        metavar=("COLLECTION", "INDICES", "FIELD", "VALUE_CHOICE", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--event-row-empty",
        action="append",
        nargs=2,
        metavar=("COLLECTION", "PARENT_INDICES"),
        default=[],
    )
    parser.add_argument(
        "--event-entry",
        action="append",
        nargs=4,
        metavar=("SCOPE", "INDICES", "KEY", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--event-entry-as",
        action="append",
        nargs=5,
        metavar=("SCOPE", "INDICES", "KEY", "VALUE_CHOICE", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--event-entry-empty",
        action="append",
        nargs=4,
        metavar=("SCOPE", "INDICES", "KEY", "OBJECT_OR_LIST"),
        default=[],
    )
    parser.add_argument(
        "--event-entry-object",
        action="append",
        nargs=5,
        metavar=("SCOPE", "INDICES", "KEY", "FIELD", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--event-entry-object-as",
        action="append",
        nargs=6,
        metavar=(
            "SCOPE",
            "INDICES",
            "KEY",
            "FIELD",
            "VALUE_CHOICE",
            "VALUE",
        ),
        default=[],
    )
    parser.add_argument(
        "--event-entry-row",
        action="append",
        nargs=6,
        metavar=("SCOPE", "INDICES", "KEY", "ITEM_INDEX", "FIELD", "VALUE"),
        default=[],
    )
    parser.add_argument(
        "--event-entry-row-as",
        action="append",
        nargs=7,
        metavar=(
            "SCOPE",
            "INDICES",
            "KEY",
            "ITEM_INDEX",
            "FIELD",
            "VALUE_CHOICE",
            "VALUE",
        ),
        default=[],
    )



def execute_gateway(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    client_factory: ClientFactory | None = None,
    stream_sink: Callable[[Mapping[str, Any]], None] | None = None,
) -> tuple[int, dict[str, Any]]:
    with command_manifest_resources():
        exit_code, payload = _execute_gateway_unconstrained(
            argv,
            env=env,
            client_factory=client_factory,
            stream_sink=stream_sink,
        )
    if payload.get("command") in OFFLINE_COMMANDS:
        return exit_code, payload
    result_limit = (
        MAX_METADATA_DISCOVERY_GATEWAY_RESULT_BYTES
        if payload.get("command") == "metadata"
        and payload.get("operation") == "discover"
        and isinstance(payload.get("agent_result"), Mapping)
        and payload["agent_result"].get("result_detail") == "compact"
        else MAX_GATEWAY_RESULT_JSON_BYTES
    )
    if payload.get("command") == "query-object" and "projection_boundary" in payload:
        result_limit = MAX_QUERY_PAGE_BYTES
    return constrain_live_gateway_result(
        exit_code,
        payload,
        limit_bytes=result_limit,
    )


def _execute_gateway_unconstrained(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    client_factory: ClientFactory | None = None,
    stream_sink: Callable[[Mapping[str, Any]], None] | None = None,
) -> tuple[int, dict[str, Any]]:
    original_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser(cli_errors=_CLI_ENTRY.get())
    args = argparse.Namespace()
    try:
        parser.parse_args(original_argv, namespace=args)
    except _ArgumentRejection as rejection:
        return 2, rejection.payload(parser, args)
    source_env = dict(os.environ if env is None else env)
    runtime_endpoint: dict[str, Any] | None = None
    runtime_detected_version: str | None = None
    runtime_is_command_line: bool | None = None
    command_routing_started = False

    def finish(exit_code: int, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        enriched = dict(payload)
        try:
            recovery_policy = load_gateway_config(source_env).config.project_modification_policy
        except Exception:
            recovery_policy = "unavailable"
        recovery = recovery_receipt(enriched, policy=recovery_policy, command_routing_started=command_routing_started)
        if recovery is not None:
            if "agent_result" in enriched:
                agent_result = enriched.pop("agent_result")
                enriched["recovery"] = recovery
                enriched["agent_result"] = agent_result
            else:
                enriched["recovery"] = recovery
        if args.command == "stream-topic":
            mark_stream_terminal(enriched)
        if runtime_endpoint is not None and "endpoint" not in enriched:
            enriched["endpoint"] = dict(runtime_endpoint)
        if runtime_detected_version is not None and "detected_version" not in enriched:
            enriched["detected_version"] = runtime_detected_version
        if runtime_is_command_line is not None and "is_command_line" not in enriched:
            enriched["is_command_line"] = runtime_is_command_line
            if "agent_result" in enriched:
                enriched["agent_result"] = enriched.pop("agent_result")
        if (
            (args.command.startswith("draft-") and args.command != "draft-start")
            or args.command == "transaction-show"
        ):
            # Draft and transaction continuations require opaque state emitted
            # by an earlier Gateway result in this conversation. That earlier
            # result already supplied the one-time session introduction.
            # Repeating it can push a complete continuation past the Agent's
            # visible shell frame, so return only the durable delta/review and
            # its exact next action.
            return exit_code, enriched
        return exit_code, attach_gateway_session_context(
            enriched,
            args=args,
            env=source_env,
        )

    cleanup_failure: BaseException | None = None
    try:
        if args.version is not None and args.command not in OFFLINE_CATALOG_COMMANDS:
            raise GatewayInputError(
                "--version is only available for offline catalog/schema browsing; "
                "use config-set --wwise-version for operations."
            )
        if args.command == "stream-topic":
            require_stream_sink(stream_sink)
        if args.command == "query-object":
            preflight_query_page(
                args,
                env=source_env,
                original_argv=original_argv,
                parse_args=lambda argv: build_parser().parse_args(argv),
            )
        require_persisted_connection_binding(args, env=source_env)
        if args.command == "execute":
            require_transaction_preconnection_policy(args, env=source_env)
        elif args.command in {
            "preview-from-draft",
            "typed-zero-call",
            "typed-call",
            "typed-operation",
        } and args.apply:
            require_project_modification_policy(
                env=source_env,
                action="requested project change",
            )
        if args.command in {"wait-topic", "stream-topic"}:
            route_boundary = preflight_topic(args, env=source_env)
            if route_boundary is not None:
                return finish(2, route_boundary)
        preflight_json_inputs(args)
        if args.command == "query-object" and args.result_query is None:
            preflight_query_object_input(args, env=source_env)
        if args.command == "metadata":
            preflight_metadata_input(args, env=source_env)
        if args.command in {
            "profiler-game-objects",
            "profiler-voice-contributions",
        }:
            preflight_stable_read_input(args, env=source_env)
        if args.command == "typed-call":
            preflight_typed_request_input(args, env=source_env)
        if args.command in {"layout-read", "layout-inspect"}:
            try:
                if args.command == "layout-inspect":
                    layout_read_arguments("contents", args.layout_name)
                elif args.subject in {"rectangle", "frontend"}:
                    expected = args.element_handle if args.subject == "rectangle" else args.view_handle
                    other = args.view_handle if args.subject == "rectangle" else args.element_handle
                    if not isinstance(expected, str) or not re.fullmatch(r"lh1-[0-9a-f]{32}", expected) or other is not None or args.layout_name is not None:
                        raise ValueError("Scoped layout read requires only its Gateway-issued identity handle")
                else:
                    if args.element_handle is not None or args.view_handle is not None:
                        raise ValueError("This layout read does not accept an identity handle")
                    layout_read_arguments(args.subject, args.layout_name)
            except ValueError as exc:
                raise GatewayInputError(str(exc)) from exc
            configured_version = load_gateway_config(source_env).config.wwise_version
            if configured_version is not None and configured_version not in LAYOUT_VERSIONS:
                raise GatewayInputError("Layout reads require Wwise 2024.1 or 2025.1 Authoring; absent from the exact older native catalogs")
        if args.command == "core-call":
            preflight_core_business_input(args, env=source_env)
            if getattr(args, "runtime_observation_record", None) is not None:
                result = runtime_observation_page_payload(args, env=source_env)
                return finish(0, result)
        if args.command in {"draft-apply", "draft-check", "preview-from-draft"}:
            preflight_retired_media_build_draft(args, env=source_env)
        if args.command == "typed-operation":
            preflight_typed_operation_input(args, env=source_env)
        if args.command == "typed-zero-call":
            preflight_typed_zero_input(args, env=source_env)
        if args.command in {"debug-wal-tree", "debug-validate-call"}:
            preflight_debug_read_input(args, env=source_env)
        if args.command == "draft-bind-object":
            preflight_business_object_binding_input(args)
        if args.command in OFFLINE_COMMANDS:
            payload = dispatch_offline_command(args, env=source_env)
            return finish(0 if payload.get("ok") else 2, payload)
        connection = resolve_connection(args, env=source_env)
        runtime_endpoint = {
            "host": connection.host,
            "port": connection.port,
            "url": connection.url,
        }
        factory = client_factory or default_client_factory
        transport = GatewayTransport(connection.url, factory, deadline=connection.deadline)
        try:
            wait_for_project_transition = _verify_is_executed_project_transition(
                args,
                env=source_env,
            )
            live_info, detected_version, runtime_is_command_line = detect_live_host(
                connection, transport, wait_for_project_transition=wait_for_project_transition,
            )
            runtime_detected_version = detected_version
            dispatcher = live_dispatcher(connection, transport, detected_version, runtime_is_command_line)
            command_routing_started = True
            payload = dispatch_command(
                args,
                env=source_env,
                connection=connection,
                detected_version=detected_version,
                live_info=require_mapping(live_info, "getInfo response"),
                dispatcher=dispatcher,
                stream_sink=stream_sink,
            )
            if payload.get("ok"):
                connection.deadline.require_remaining(f"finalize {args.command}")
        except KeyboardInterrupt as cancellation:
            return finish(130, cancel_live_command(args, connection, transport, cancellation))
        except Exception as primary_exc:
            cleanup_failure = close_after_error(transport, primary_exc)
            raise
        else:
            payload, post_result_cleanup_failed = close_after_result(transport, payload)
        if (
            args.command == "verify"
            and not post_result_cleanup_failed
            and payload.get("ok") is True
            and payload.get("status") in (
                TransactionState.VERIFIED.value,
                TransactionState.RESULT_SCHEMA_CHECKED.value,
            )
            and transaction_verify_cleanup_projection_safe(payload.get("cleanup"))
        ):
            payload = project_successful_transaction_verify_payload(
                payload, state_dir=resolve_transaction_state_directory(args, env=source_env))
        if (
            args.command == "query-object"
            and not original_file_reference_match_requested(args)
            and not post_result_cleanup_failed
        ):
            payload = project_successful_query_object_payload(
                payload,
                detail=args.detail,
            )
        if (
            args.command == "draft-check"
            and payload.get("query_layer") == "structured-builder"
            and not post_result_cleanup_failed
        ):
            payload = project_successful_query_object_payload(
                payload,
                detail=args.detail,
            )
    except Exception as exc:  # noqa: BLE001 - the CLI always returns structured failure JSON
        normalized = normalize_gateway_exception(exc)
        details = normalized.get("details")
        if cleanup_failure is not None:
            merged_details = dict(details) if isinstance(details, Mapping) else {}
            merged_details["cleanup_failure"] = cleanup_failure_evidence(cleanup_failure)
            details = merged_details
        error_payload: dict[str, Any] = {
            "contract": GATEWAY_RESULT_CONTRACT,
            "ok": False,
            "status": "error",
            "command": getattr(args, "command", None),
            "error_code": normalized["error_code"],
            "message": normalized["message"],
            "details": details,
        }
        if normalized["error_code"] == "UNKNOWN_PROJECT_LANGUAGE" or (
            isinstance(details, Mapping) and isinstance(details.get("issues"), list) and any(
                isinstance(issue, Mapping) and issue.get("error_code") == "UNKNOWN_PROJECT_LANGUAGE"
                for issue in details["issues"]
            )
        ):
            error_payload["next_command"] = gateway_copy.transaction_next_command(
                "metadata", ["metadata", "types", "--meaning", "Language", "--page-size", "64"],
                state_dir=args.state_dir,
            )
        if getattr(args, "command", None) == "transaction-show" and isinstance(
            details, Mapping
        ):
            for key, maximum in (
                ("transaction_id", 128),
                ("state", 80),
                ("artifact_hash", 128),
            ):
                value = bounded_gateway_label(details.get(key), maximum)
                if value is not None:
                    error_payload[key] = value
        return finish(2, error_payload)
    # ``ok`` describes the completed WAAPI/business operation. A non-zero exit
    # with ``ok: true`` means only post-result cleanup failed; callers must keep
    # mutation execution facts and must not infer that retrying is safe.
    exit_code = 2 if post_result_cleanup_failed else (0 if payload.get("ok") else 2)
    return finish(exit_code, payload)


def preflight_typed_request_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Bind all typed facts to one exact packaged schema before connecting."""

    versions = resolve_catalog_versions(args, env=env)
    if len(versions) != 1:
        raise GatewayInputError("typed-call requires one exact Wwise version")
    from wwise_waapi.edit_history_contracts import HISTORY_VERSIONS
    if args.api in HISTORY_VERSIONS:
        raise GatewayInputError("Standalone history uses its closed Core business Draft with explicit latest_project_history scope")
    if args.api in LAYOUT_READ_URIS:
        raise GatewayInputError("Layout reads use the closed layout-read continuation")
    if core_business_schema_builder(args.api, versions[0]) is not None:
        raise GatewayInputError(
            f"{args.api} uses request-schema and its closed Core business continuation"
        )
    capability = CapabilityCatalog().describe(versions[0], args.api)
    if (
        capability.preferred_route == "fixed_command"
        and "typed-call" not in capability.fixed_commands
    ):
        raise GatewayInputError(
            f"{args.api} uses its Gateway-owned fixed command: "
            f"{', '.join(capability.fixed_commands)}"
        )
    contract = request_contract(versions[0], args.api)
    if contract.as_gateway_payload()["input_shape"] == "draft":
        raise GatewayInputError(
            "This complex typed request must use its single draft-start entry."
        )
    facts = [
        TypedRequestFact("set", handle, value_type, value)
        for handle, value_type, value in args.typed_set_facts
    ]
    facts.extend(
        TypedRequestFact("append", handle, value_type, value)
        for handle, value_type, value in args.typed_append_facts
    )
    facts.extend(
        TypedRequestFact("present", handle, "null", "null")
        for handle in args.typed_present_facts
    )
    facts.extend(
        TypedRequestFact("choose", handle, "branch", choice)
        for handle, choice in args.typed_branch_facts
    )
    facts.extend(
        TypedRequestFact("choose-dynamic", handle, "choice", choice, key=key)
        for handle, key, choice in args.typed_dynamic_branch_facts
    )
    for action_name in ("map_put", "map_correct"):
        facts.extend(
            TypedRequestFact(
                action_name.replace("_", "-"),
                handle,
                value_type,
                value,
                key=key,
            )
            for handle, key, value_type, value in getattr(
                args, f"typed_{action_name}_facts"
            )
        )
    facts.extend(
        TypedRequestFact("map-remove", handle, "null", "null", key=key)
        for handle, key in args.typed_map_remove_facts
    )
    args.typed_request = materialize_typed_request(
        contract,
        schema_digest=args.schema_digest,
        facts=facts,
    )
    isolated = capability.execution_contract["route"] == "isolated_transaction"
    if isolated and not isinstance(args.io_root, str):
        raise GatewayInputError(
            "isolated typed-call requires --io-root for caller-owned file authority"
        )
    if not isolated and args.io_root is not None:
        raise GatewayInputError(
            "typed-call --io-root is accepted only for isolated routes"
        )
    args.typed_io_root = args.io_root if isolated else None
    requires_preview = capability.execution_contract["effect"] != "read"
    if not requires_preview and (args.apply or args.design):
        raise GatewayInputError("typed-call --apply is reserved for changes, as is --design")
    if requires_preview and not (args.apply or args.design):
        raise GatewayInputError(
            "typed-call requires --apply to enter the Preview lifecycle for this API"
        )
    args.typed_requires_preview = requires_preview
    args.typed_read_timeout = (
        float(capability.execution_contract["timeout_seconds"])
        if not requires_preview
        else None
    )


def preflight_core_business_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Validate one closed Core business read before opening WAAPI."""

    versions = resolve_catalog_versions(args, env=env)
    if len(versions) != 1:
        raise GatewayInputError("core-call requires one exact Wwise version")
    if args.result_fields is not None and args.api not in {
        "ak.wwise.core.profiler.getVoices", "ak.wwise.core.profiler.getBusses",
        "ak.wwise.core.profiler.getAudioObjects",
    }:
        raise GatewayInputError("result_fields applies only to profiler.getVoices, getBusses, or getAudioObjects; use the operation's disclosed inputs")
    from wwise_waapi.profiler_meter_objects import METERS_URI, meter_arguments_supplied, compile_meter_object_options
    meter_supplied = meter_arguments_supplied(args)
    if meter_supplied and args.api != METERS_URI:
        raise GatewayInputError('Meter object options apply only to profiler.getMeters')
    args.meter_object_options = None
    if args.api == METERS_URI:
        try:
            args.meter_object_options = compile_meter_object_options(args, versions[0],compile_condition=lambda condition:_query_sequence_condition(versions[0],condition))
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    status_read_uri = "ak.wwise.core.sourceControl.getStatus"
    if args.api == status_read_uri:
        from wwise_waapi.source_control_status_read import status_file_plan
        try:
            source_control_business_contract_data(args.api, versions[0])
            defaults = vars(build_parser().parse_args(["core-call", args.api]))
            allowed = {"api", "command", "version", "timeout", "evidence_dir", "state_dir",
                       "project_file", "originals_file", "exact_file", "io_root"}
            unexpected = [key for key, value in vars(args).items() if key not in allowed and value != defaults.get(key)]
            if unexpected:
                raise ValueError("Status read accepts only its disclosed file locators and I/O root: " + ", ".join(unexpected))
            args.source_status_plan = status_file_plan(args)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        args.core_business_version = versions[0]
        return
    if args.project_file or args.originals_file or args.exact_file or args.io_root is not None:
        raise GatewayInputError("Source-control file locators apply only to the getStatus read alternative")
    if (args.runtime_observation is not None or args.runtime_page is not None) and args.api not in runtime_inspection_business_read_operations():
        raise GatewayInputError("Runtime observation continuation is valid only for its original runtime-inspection operation")
    from wwise_waapi.soundengine_related_outputs import RELATED_INPUTS, compile_soundengine_related_requests
    related_supplied = any(getattr(args, attribute) for _, attribute, _ in RELATED_INPUTS)
    if (related_supplied or args.soundengine_outputs or args.soundengine_platform is not None or args.soundengine_language is not None or args.include_override_source_value or args.include_local_reference) and args.api not in soundengine_control_business_read_operations():
        raise GatewayInputError("--include, --platform and --language apply only to SoundEngine getState/getSwitch")
    if args.api in soundengine_control_business_read_operations():
        contract = soundengine_control_business_contract_data(args.api, versions[0])
        defaults = vars(build_parser().parse_args(["core-call", args.api]))
        allowed = {"api", "command", "version", "timeout", "evidence_dir", "state_dir", "state_group_id",
            "switch_group_id", "game_object_handle", "soundengine_outputs", "soundengine_platform",
            "soundengine_language", "include_field", "include_override_source_value", "include_local_reference",
            *(attribute for _, attribute, _ in RELATED_INPUTS)}
        unexpected = [key for key, value in vars(args).items() if key not in allowed and value != defaults.get(key)]
        if unexpected:
            raise GatewayInputError("SoundEngine getter accepts only its disclosed business inputs: " + ", ".join(unexpected))
        identity_field = (
            "state_group_id" if args.api == GET_STATE_URI else "switch_group_id"
        )
        identity = getattr(args, identity_field)
        if not isinstance(identity, str) or not _canonical_guid(identity):
            raise GatewayInputError(
                f"core-call --{identity_field.replace('_', '-')} requires one exact "
                "GUID copied from Gateway object evidence"
            )
        other_identity = (
            args.switch_group_id if args.api == GET_STATE_URI else args.state_group_id
        )
        if other_identity is not None:
            raise GatewayInputError(
                "SoundEngine state/switch read accepts only its matching group identity"
            )
        required = set(contract["declaration"]["required_fields"])
        if "game_object_handle" in required and args.game_object_handle is None:
            raise GatewayInputError(
                "This Wwise version requires --game-object-handle for getSwitch"
            )
        if args.game_object_handle is not None:
            validate_runtime_game_object_handle(args.game_object_handle)
            if args.api != GET_SWITCH_URI:
                raise GatewayInputError("getState does not accept a game object handle")
        from wwise_waapi.soundengine_object_returns import compile_soundengine_object_returns, compile_soundengine_field_meanings
        try:
            args.soundengine_return_options, args.query_output_bindings = compile_soundengine_object_returns(
                versions[0], args.soundengine_outputs, platform=args.soundengine_platform, language=args.soundengine_language)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        try:
            args.soundengine_field_declarations = compile_soundengine_field_meanings(args)
            args.soundengine_related_requests, related_declarations = compile_soundengine_related_requests(args, versions[0])
            args.soundengine_field_declarations.update(related_declarations)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        args.object_type = "State" if args.api == GET_STATE_URI else "Switch"
        args.path = args.object_id = None
        args.query_related_version = versions[0]
        args.soundengine_read_business_request = {
            **args.soundengine_field_declarations,

            identity_field: identity.upper(),
            **({"outputs": list(args.soundengine_outputs)} if args.soundengine_outputs else {}),
            **({"platform": args.soundengine_platform} if args.soundengine_platform is not None else {}),
            **({"language": args.soundengine_language} if args.soundengine_language is not None else {}),
            **(
                {"game_object_handle": args.game_object_handle}
                if args.game_object_handle is not None
                else {}
            ),
        }
        args.core_business_version = versions[0]
        return
    if args.api in runtime_inspection_business_read_operations():
        try:
            runtime_inspection_business_contract_data(args.api, versions[0])
            from wwise_waapi.runtime_inspection_observations import RuntimeInspectionObservationStore, resolve_pipeline, validate_pipeline_handle
            from wwise_waapi.media_pool_continuation import MediaPoolContinuationError
            if args.runtime_observation is not None or args.runtime_page is not None:
                if args.runtime_observation is None or args.runtime_page is None or meter_supplied or any(value is not None for value in
                        (args.log_channel, args.max_results, args.profiler_position, args.profiler_cursor, args.result_view, args.result_fields,
                         args.bus_instance_handle, args.voice_instance_handle, args.transport_handle)):
                    raise GatewayInputError("Copy only the exact runtime observation and page continuation")
                observation = RuntimeInspectionObservationStore(resolve_transaction_state_directory(args, env=env)).resolve(args.runtime_observation)
                if observation["context"]["configuration"] != selected_connection_binding(env) or observation["plan"]["operation"] != args.api:
                    raise GatewayInputError("Runtime observation configuration or operation changed")
                args.runtime_observation_record = observation
                return
            args.profiler_pipeline_bindings = {}
            for kind, handle in (("bus", args.bus_instance_handle), ("voice", args.voice_instance_handle)):
                if handle is not None:
                    validate_pipeline_handle(handle)
                    args.profiler_pipeline_bindings[handle] = resolve_pipeline(
                        RuntimeInspectionObservationStore(resolve_transaction_state_directory(args, env=env)), handle,
                        kind=kind, configuration=selected_connection_binding(env))
            if args.api == TRANSPORT_GET_STATE_URI:
                validate_runtime_transport_handle(args.transport_handle)
                if any(
                    value is not None
                    for value in (
                        args.log_channel,
                        args.max_results,
                        args.profiler_position,
                        args.profiler_cursor,
                        args.result_view,
                        args.result_fields,
                        args.bus_instance_handle,
                        args.voice_instance_handle,
                    )
                ):
                    raise RuntimeInspectionBusinessError(
                        "transport.getState accepts only transport_handle"
                    )
                args.runtime_inspection_request = None
                args.runtime_inspection_limit = 1
                args.runtime_inspection_business_request = {
                    "transport_handle": args.transport_handle,
                }
                args.core_business_version = versions[0]
                return
            request, limit, business_request = materialize_runtime_inspection_business_request(
                args.api,
                versions[0],
                log_channel=args.log_channel,
                max_results=args.max_results,
                profiler_position=args.profiler_position,
                profiler_cursor=args.profiler_cursor,
                result_view=args.result_view,
                result_fields=args.result_fields,
                bus_instance_handle=args.bus_instance_handle,
                voice_instance_handle=args.voice_instance_handle,
                transport_handle=args.transport_handle,
                pipeline_bindings=args.profiler_pipeline_bindings,
            )
        except (RuntimeInspectionBusinessError, ValueError) as exc:
            raise GatewayInputError(str(exc)) from exc
        args.runtime_inspection_request = request
        args.runtime_inspection_limit = limit
        args.runtime_inspection_business_request = business_request
        args.core_business_version = versions[0]
        return
    if args.api in media_build_business_operations():
        try:
            restored_plan = None
            args.media_query_record = None
            if args.api == MEDIA_POOL_GET_URI and args.media_query is not None:
                from wwise_waapi.media_pool_continuation import MediaPoolContinuationError, MediaPoolQueryStore
                store = MediaPoolQueryStore(resolve_transaction_state_directory(args, env=env))
                record = store.resolve(args.media_query)
                if record["context"].get("configuration") != selected_connection_binding(env):
                    raise MediaPoolContinuationError("Media Pool query configuration changed; start the search again")
                args.media_query_record = record
                restored_plan = record["plan"]
            media_input = media_build_input_from_namespace(
                args,
                operation=args.api,
                version=versions[0],
                restored_media_pool_plan=restored_plan,
            )
        except (MediaBuildBusinessCliError, ValueError, OSError) as exc:
            raise GatewayInputError(str(exc)) from exc
        args.media_build_request = media_input.materialized_request
        args.media_build_plan = media_input.deferred_media_pool_plan
        args.core_business_version = versions[0]
        return
    if media_build_fields_supplied(args):
        raise GatewayInputError(
            "This Core business read does not accept media/build fields"
        )
    contract = core_business_contract_data(args.api, versions[0])
    if contract["execution_shape"] != "bounded_read":
        raise GatewayInputError(
            "This Core business operation requires its Gateway-owned Draft continuation"
        )
    if args.api == "ak.wwise.core.object.diff":
        for field in ("source_id", "target_id"):
            value = getattr(args, field)
            if not isinstance(value, str) or not _canonical_guid(value):
                raise GatewayInputError(
                    f"core-call --{field.replace('_', '-')} requires one exact GUID "
                    "copied from Gateway object evidence"
                )
        if args.source_id.upper() == args.target_id.upper():
            raise GatewayInputError("object.diff requires two distinct objects")
        if any(
            value is not None
            for value in (args.object_id, args.field_meaning, args.platform_name)
        ):
            raise GatewayInputError(
                "object.diff accepts only source and target business identities"
            )
    elif args.api in {
        "ak.wwise.core.switchContainer.getAssignments",
        "ak.wwise.core.blendContainer.getAssignments",
    }:
        if not isinstance(args.object_id, str) or not _canonical_guid(args.object_id):
            raise GatewayInputError(
                "This relationship read requires --object-id copied from Gateway evidence"
            )
        if any(
            value is not None
            for value in (
                args.source_id,
                args.target_id,
                args.field_meaning,
                args.platform_name,
            )
        ):
            raise GatewayInputError(
                "This relationship read accepts only its one object identity"
            )
    elif args.api == "ak.wwise.core.object.isLinked":
        if not isinstance(args.object_id, str) or not _canonical_guid(args.object_id):
            raise GatewayInputError(
                "object.isLinked requires --object-id copied from Gateway evidence"
            )
        if not isinstance(args.field_meaning, str) or not args.field_meaning.strip():
            raise GatewayInputError("object.isLinked requires --field-meaning")
        if not isinstance(args.platform_name, str) or not args.platform_name.strip():
            raise GatewayInputError("object.isLinked requires --platform-name")
        if args.source_id is not None or args.target_id is not None:
            raise GatewayInputError(
                "object.isLinked accepts one object, field meaning, and platform"
            )
    else:  # pragma: no cover - contract registry invariant
        raise GatewayInputError("Unsupported Core business read")
    args.core_business_version = versions[0]


def preflight_retired_media_build_draft(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Reject archived shallow media/build Drafts before any live connection."""

    try:
        record = OperationDraftStore(
            resolve_transaction_state_directory(args, env=env)
        ).inspect(
            args.draft_id,
            task_authority=args.task_authority,
        )
    except OperationDraftNotAvailable:
        return
    if record.operation in media_build_business_operations():
        raise GatewayInputError(
            f"{record.operation} uses its closed Core business continuation; "
            "the retired typed Draft cannot continue"
        )


def preflight_typed_operation_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Materialize one exact dedicated operation before opening WAAPI."""

    versions = resolve_catalog_versions(args, env=env)
    if len(versions) != 1:
        raise GatewayInputError("typed-operation requires one configured Wwise version")
    version = versions[0]
    if operation_input_mode(args.operation, version) != INLINE_TYPED_INPUT_MODE:
        raise GatewayInputError(
            "This operation is not available through the concise typed-operation entry"
        )
    if operation_request_schema_digest(args.operation, version) != args.schema_digest:
        raise GatewayInputError("Typed operation schema digest is stale")
    values: dict[str, object] = {}
    if args.typed_object is not None:
        values["object"] = tuple(args.typed_object)
    for field in ("text", "property", "reference", "platform", "linked"):
        value = getattr(args, field)
        if value is not None:
            values[field] = value
    if args.enable is not None:
        values["enable"] = args.enable
    if args.parent is not None:
        values["parent"] = tuple(args.parent)
    if args.on_name_conflict is not None:
        values["on_name_conflict"] = args.on_name_conflict
    if args.auto_check_out is not None:
        values["auto_check_out_to_source_control"] = args.auto_check_out
    if args.auto_add is not None:
        values["auto_add_to_source_control"] = args.auto_add
    if args.import_file is not None:
        values["import_file"] = args.import_file
    if args.import_location is not None:
        values["import_location"] = tuple(args.import_location)
    if args.import_language is not None:
        values["import_language"] = args.import_language
    if args.import_operation is not None:
        values["import_operation"] = args.import_operation
    if args.files is not None:
        values["files"] = tuple(args.files)
    if args.io_root is not None:
        values["io_root"] = args.io_root
    if args.view_name is not None:
        values["view_name"] = args.view_name
    if args.view_channel is not None:
        values["view_channel"] = args.view_channel
    if args.rect is not None:
        values["rect"] = tuple(args.rect)
    if args.typed_ui_command is not None:
        values["command"] = args.typed_ui_command
    if args.command_objects is not None:
        values["objects"] = tuple(args.command_objects)
    if args.command_platforms is not None:
        values["platforms"] = tuple(args.command_platforms)
    if args.value is not None:
        values["value_type"], values["value"] = args.value
    if args.target is not None:
        values["target"] = tuple(args.target)
    if args.clear:
        values["clear"] = True
    try:
        args.typed_operation_request = materialize_inline_operation_request(
            args.operation,
            version,
            values,
        )
    except TypedOperationInputError as exc:
        raise GatewayInputError(str(exc)) from exc


def preflight_typed_zero_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Bind a zero-input read to its exact generated schema before connecting."""

    versions = resolve_catalog_versions(args, env=env)
    if len(versions) != 1:
        raise GatewayInputError("typed-zero-call requires one configured Wwise version")
    from wwise_waapi.edit_history_contracts import HISTORY_VERSIONS
    if args.api in HISTORY_VERSIONS:
        raise GatewayInputError("Standalone history uses its closed Core business Draft with explicit latest_project_history scope")
    if args.api in LAYOUT_READ_URIS:
        raise GatewayInputError("Layout reads use the closed layout-read continuation")
    contract = request_contract(versions[0], args.api)
    dedicated_zero = {
        "ak.wwise.debug.restartWaapiServers": "debug.restartWaapiServers",
        "ak.wwise.debug.testAssert": "debug.testAssert",
        "ak.wwise.debug.testCrash": "debug.testCrash",
    }.get(args.api)
    if dedicated_zero is not None:
        raise GatewayInputError(
            "This dangerous host control uses operation-schema "
            f"{dedicated_zero} and its Gateway-owned business Draft as its single entry."
        )
    if contract.schema_digest != args.schema_digest:
        raise GatewayInputError("Typed request schema digest is stale")
    if contract.fields:
        raise GatewayInputError("typed-zero-call is available only for zero-input schemas")
    execution = {
        "effect": contract.effect,
        "route": contract.route,
    }
    if contract.route == "fixed_command":
        raise GatewayInputError(
            "This zero-input API retains its packaged fixed command: "
            + ", ".join(contract.gateway_commands)
        )
    requires_preview = execution.get("effect") != "read"
    if not requires_preview and (args.apply or args.design):
        raise GatewayInputError("typed-zero-call --apply is reserved for changes, as is --design")
    if requires_preview and not (args.apply or args.design):
        raise GatewayInputError(
            "typed-zero-call requires --apply to enter the Preview lifecycle for this API"
        )
    args.typed_zero_requires_preview = requires_preview
    args.typed_zero_read_timeout = (
        float(contract.timeout_seconds)
        if not requires_preview
        else None
    )
    args.typed_request = materialize_typed_request(
        contract,
        schema_digest=contract.schema_digest,
        facts=(),
    )


def preflight_stable_read_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Compile profiler capture and object intent before opening WAAPI."""

    (version,) = resolve_catalog_versions(args, env=env)
    capture = getattr(args, "capture", None)
    capture_ms = getattr(args, "capture_ms", None)
    args.time = (
        "capture"
        if capture == "latest"
        else "user"
        if capture == "user-cursor"
        else capture_ms
    )
    if args.command == "profiler-game-objects":
        build_profiler_game_objects_request(
            version=version,
            time=args.time,
        )
        return
    from wwise_waapi.runtime_inspection_observations import RuntimeInspectionObservationStore, resolve_pipeline, validate_pipeline_handle
    args.profiler_pipeline_bindings = {}
    def resolve_handle(value, kind):
        try:
            validate_pipeline_handle(value)
            binding = resolve_pipeline(RuntimeInspectionObservationStore(resolve_transaction_state_directory(args, env=env)),
                value, kind=kind, configuration=selected_connection_binding(env))
            args.profiler_pipeline_bindings[value] = binding
            return profiler_pipeline_id_from_handle(value, kind=kind, binding=binding)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    if args.voice_instance_handle is not None:
        try:
            args.voice_pipeline_id = resolve_handle(args.voice_instance_handle, "voice")
        except RuntimeInspectionBusinessError as exc:
            raise GatewayInputError(str(exc)) from exc
        if args.game_object_id is not None:
            raise GatewayInputError(
                "--game-object-id is only used with --voice-object-id; a voice "
                "instance handle is already exact"
            )
    elif not _canonical_guid(args.voice_object_id):
        raise GatewayInputError(
            "profiler-voice-contributions --voice-object-id must be a canonical GUID"
        )
    bus_object_ids = tuple(args.bus_object_id)
    bus_instance_handles = tuple(args.bus_instance_handle)
    if args.bus_path is not None and (bus_object_ids or bus_instance_handles):
        raise GatewayInputError("--bus-path conflicts with explicit Bus object identities or instance handles")
    if bus_object_ids and bus_instance_handles:
        raise GatewayInputError(
            "profiler-voice-contributions accepts either Bus object identities or "
            "Gateway Bus instance handles, not both"
        )
    if max(len(bus_object_ids), len(bus_instance_handles)) > MAX_BUS_PIPELINE_IDS:
        raise GatewayInputError(
            "profiler-voice-contributions accepts at most "
            f"{MAX_BUS_PIPELINE_IDS} ordered Bus identities"
        )
    if (
        any(not _canonical_guid(value) for value in bus_object_ids)
        or len({value.casefold() for value in bus_object_ids}) != len(bus_object_ids)
    ):
        raise GatewayInputError(
            "profiler-voice-contributions --bus-object-id values must be unique "
            "canonical GUIDs"
        )
    if bus_instance_handles:
        try:
            args.bus_pipeline_id = [
                resolve_handle(value, "bus")
                for value in bus_instance_handles
            ]
        except RuntimeInspectionBusinessError as exc:
            raise GatewayInputError(str(exc)) from exc
        if len(set(args.bus_pipeline_id)) != len(args.bus_pipeline_id):
            raise GatewayInputError(
                "profiler-voice-contributions Bus instance handles must be unique"
            )
    if args.game_object_id is not None:
        minimum_game_object_id = -(1 << 63) if version in {"2024.1", "2025.1"} else 0
        if re.fullmatch(r"-?[0-9]+", args.game_object_id) is None:
            raise GatewayInputError(
                "profiler-voice-contributions --game-object-id must be an integer "
                f"in [{minimum_game_object_id}, {(1 << 64) - 1}] for Wwise {version}"
            )
        game_object_id = int(args.game_object_id)
        if not minimum_game_object_id <= game_object_id <= (1 << 64) - 1:
            raise GatewayInputError(
                "profiler-voice-contributions --game-object-id must be an integer "
                f"in [{minimum_game_object_id}, {(1 << 64) - 1}] for Wwise {version}"
            )
        args.game_object_id = game_object_id
    # Validate the shared capture value now; pipeline IDs are derived from the
    # bounded getVoices/getBusses reads after connection.
    args.time = normalize_profiler_time(args.time)


def preflight_debug_read_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Reject fixed debug-read scalar boundaries before opening WAAPI."""

    if args.command == "debug-wal-tree":
        if (
            isinstance(args.max_nodes, bool)
            or not isinstance(args.max_nodes, int)
            or not 1 <= args.max_nodes <= MAX_WAL_TREE_NODES
        ):
            raise GatewayInputError(
                "debug-wal-tree --max-nodes must be between 1 and "
                f"{MAX_WAL_TREE_NODES}"
            )
        if args.wal_page is not None:
            from wwise_waapi.wal_read_continuation import parse_wal_page, WalContinuationError
            try:
                parse_wal_page(args.wal_page)
            except WalContinuationError as exc:
                raise GatewayInputError(str(exc)) from exc
        return
    if args.command != "debug-validate-call":
        raise GatewayInputError(f"unsupported debug-read command: {args.command}")

    (version,) = resolve_catalog_versions(args, env=env)
    try:
        target = CapabilityCatalog().describe(version, args.api)
    except CapabilityNotFoundError as exc:
        raise GatewayInputError(
            f"debug-validate-call target is not reflected in Wwise {version}: {args.api}"
        ) from exc
    if target.item_type != "function":
        raise GatewayInputError("debug-validate-call target must be a WAAPI function")

    call_args: dict[str, Any] = {"id": target.uri}
    if args.artifact_file is not None:
        artifact = Path(args.artifact_file).expanduser()
        if not artifact.is_absolute():
            raise GatewayInputError(
                "debug-validate-call --artifact-file must be an absolute path"
            )
        try:
            artifact_stat = artifact.lstat()
        except OSError as exc:
            raise GatewayInputError(
                "debug-validate-call --artifact-file must exist"
            ) from exc
        if stat.S_ISLNK(artifact_stat.st_mode) or not stat.S_ISREG(artifact_stat.st_mode):
            raise GatewayInputError(
                "debug-validate-call --artifact-file must be a regular non-symlink file"
            )
        if artifact_stat.st_size > MAX_GATEWAY_JSON_INPUT_BYTES:
            raise GatewayInputError(
                "debug-validate-call --artifact-file exceeds the "
                f"{MAX_GATEWAY_JSON_INPUT_BYTES}-byte input limit"
            )
        try:
            text = artifact.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise GatewayInputError(
                "debug-validate-call --artifact-file must be readable UTF-8"
            ) from exc
        envelope = parse_json_object(text, "--artifact-file")
        unknown = sorted(set(envelope) - {"args", "options", "result"})
        if unknown:
            raise GatewayInputError(
                "debug-validate-call --artifact-file accepts only args, options, "
                f"and result objects; unknown keys: {', '.join(unknown)}"
            )
        for section, value in envelope.items():
            if not isinstance(value, dict):
                raise GatewayInputError(
                    f"debug-validate-call artifact {section} must be a JSON object"
                )
            call_args[section] = value
        args.artifact_digest = canonical_sha256(envelope)
        args.artifact_file = str(artifact)
    else:
        args.artifact_digest = None
    args.debug_validation_args = call_args


def preflight_json_inputs(args: argparse.Namespace) -> None:
    """Validate the remaining typed command-line documents before WAAPI."""

    if args.command == 'draft-declare-layout-plan' and args.blueprint is not None:
        try:
            validate_blueprint(parse_json_object(args.blueprint, '--blueprint', max_document_bytes=256 * 1024))
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    elif args.command == "draft-apply":
        # The authorized Draft binding decides the operation-local typed
        # Composer grammar. Dispatch performs that state-bound decision before
        # parsing any action facts.
        return


def dispatch_offline_command(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    """Run catalog commands without requiring a WAAPI port or live Wwise."""

    if args.command == "topic-schema":
        return describe_topic_schema(args, env=env)
    if args.command in {"request-schema", "request-map-container", "request-array-item"}:
        return describe_request_schema(args, env=env)
    if args.command == "draft-start-undo-child":
        store = OperationDraftStore(
            resolve_transaction_state_directory(args, env=env)
        )
        parent = store.inspect(
            args.draft_id,
            task_authority=args.task_authority,
        )
        if parent.operation != "waapi.undoGroup":
            raise GatewayInputError(
                "Compound Undo children require one waapi.undoGroup parent Draft"
            )
        if parent.state is not OperationDraftState.EDITABLE:
            raise GatewayInputError(
                "Compound Undo parent Draft is no longer editable"
            )
        if parent.revision != args.expected_revision:
            raise GatewayInputError(
                "Compound Undo parent revision changed; inspect it before starting a child"
            )
        parent_session = (
            parent.composition.get("business_session")
            if parent.composition is not None
            else None
        )
        if parent.check is not None or parent_session is not None:
            raise GatewayInputError(
                "Compound Undo parent already owns a declared plan"
            )
        if args.operation not in compound_business_child_operations(
            parent.version
        ):
            raise GatewayInputError(
                f"{args.operation} is not an eligible closed Compound Undo child "
                f"for Wwise {parent.version}"
            )
        started = store.start(
            connection_binding=parent.connection_binding,
            intent=parent.intent,
            operation=args.operation,
            version=parent.version,
            schema_digest=operation_draft_schema_digest(
                args.operation,
                parent.version,
            ),
            composer_digest=operation_composer_digest(
                args.operation,
                parent.version,
            ),
            compound_parent=CompoundParentDraftBinding(
                draft_id=parent.draft_id,
                task_authority=args.task_authority,
                expected_revision=parent.revision,
            ).as_dict(),
        )
        payload = operation_draft_payload(
            args.command,
            started.record,
            state_dir=args.state_dir,
            task_authority=started.task_authority,
        )
        payload["task_authority"] = started.task_authority
        return payload
    if args.command == "draft-start":
        request_version = resolve_operation_schema_version(args, env=env)
        if request_version is None:
            raise GatewayInputError(
                "draft-start requires an explicit or configured Wwise version."
            )
        if args.operation in LAYOUT_READ_URIS:
            raise GatewayInputError("Layout reads use request-schema and its closed layout-read continuation")
        if args.operation in (
            media_build_business_operations()
            | runtime_inspection_business_read_operations()
            | soundengine_control_business_read_operations()
        ):
            raise GatewayInputError(
                f"{args.operation} uses request-schema and its closed Core business "
                "continuation; the retired typed Draft is not public"
            )
        schema_digest = operation_draft_schema_digest(
            args.operation, request_version
        )
        composer_digest = operation_composer_digest(
            args.operation,
            request_version,
        )
        store = OperationDraftStore(
            resolve_transaction_state_directory(args, env=env)
        )
        if args.design and draft_action(args.operation, request_version) in (
            DraftAction.TERMINAL_READ, DraftAction.READ_TRANSACTION,
        ):
            raise GatewayInputError("Design Preview is reserved for proposed changes.")
        started = store.start(
            connection_binding={"configuration": selected_connection_binding(env)},
            intent="design" if args.design else "standard",
            operation=args.operation,
            version=request_version,
            schema_digest=schema_digest,
            composer_digest=composer_digest,
        )
        payload = operation_draft_payload(
            args.command,
            started.record,
            state_dir=args.state_dir,
            task_authority=started.task_authority,
        )
        payload["task_authority"] = started.task_authority
        return payload
    if args.command == "draft-apply":
        store = OperationDraftStore(
            resolve_transaction_state_directory(args, env=env)
        )
        inspected = store.inspect(
            args.draft_id,
            task_authority=args.task_authority,
        )
        if operation_uses_business_declaration(
            inspected.operation,
            inspected.version,
        ):
            raise GatewayInputError(
                f"{inspected.operation} no longer accepts shallow draft-apply actions; "
                "use the Gateway-owned business declaration commands from draft-start"
            )
        schema_digest = operation_draft_schema_digest(
            inspected.operation, inspected.version
        )
        composer_digest = operation_composer_digest(
            inspected.operation,
            inspected.version,
        )
        parsed_actions = parse_operation_draft_cli_actions(args)
        record = store.apply_actions(
            args.draft_id,
            task_authority=args.task_authority,
            expected_revision=args.expected_revision,
            schema_digest=schema_digest,
            composer_digest=composer_digest,
            actions=parsed_actions,
        )
        return operation_draft_payload(
            args.command,
            record,
            state_dir=args.state_dir,
            compact_actions=parsed_actions if args.compact else None,
            prior_record=inspected if args.compact else None,
            task_authority=args.task_authority,
        )
    if args.command in {
        "draft-add-media",
        "draft-business-configure",
        "draft-clear-object-list",
        "draft-declare-field-change",
        "draft-declare-import-batch",
        "draft-declare-object-change",
        "draft-declare-switch-assignment",
        "draft-declare-rtpc",
        "draft-declare-existing",
        "draft-declare-new",
        "draft-remove-declaration",
        "draft-revise-declaration",
    }:
        return dispatch_offline_business_draft_update(args, env=env)
    if args.command in {"draft-inspect", "draft-cancel"}:
        store = OperationDraftStore(
            resolve_transaction_state_directory(args, env=env)
        )
        if args.command == "draft-inspect":
            record = store.inspect(
                args.draft_id,
                task_authority=args.task_authority,
            )
        else:
            record = store.cancel(
                args.draft_id,
                task_authority=args.task_authority,
                expected_revision=args.expected_revision,
            )
        return operation_draft_payload(
            args.command,
            record,
            state_dir=args.state_dir,
        )

    if args.command == "config-show":
        return gateway_config.show_config(env=env)
    if args.command == "config-set":
        return gateway_config.set_config(args, env=env)

    if args.command == "capabilities" and args.native_host:
        return list_native_capabilities(args, env=env)
    if args.command == "capabilities":
        return list_capabilities(args, env=env)
    if args.command == "describe" and args.native_host:
        return describe_native_capability(args, env=env)
    if args.command == "describe":
        return describe_capability(args, env=env)
    if args.command == "object-types":
        return list_object_types(args, env=env)
    if args.command == "query-schema":
        return describe_query_schema(args, env=env)
    if args.command == "operations":
        return list_gateway_operations(args, env=env)
    if args.command == "operation-schema":
        return describe_operation_schema(args, env=env)
    if args.command in {"transaction-show", "confirm", "reject"}:
        store = resolve_transaction_store(args, env=env)
        transaction_id = args.transaction_id
        if args.command == "transaction-show":
            snapshot = store.load_snapshot(transaction_id)
            record = snapshot.record
            preview = snapshot.preview
            events = snapshot.events
            payload = {
                "contract": GATEWAY_RESULT_CONTRACT,
                "ok": True,
                "status": "ok",
                "command": "transaction-show",
                "offline": True,
                "transaction_id": transaction_id,
                "state": record.state.value,
                "artifact_hash": preview.artifact_hash,
            }
            if args.history_view is not None:
                if args.summary_only or args.none_state_outcome is not None:
                    raise GatewayInputError('History detail pages cannot be combined with summary or None-state views')
                payload.update(transaction_history_view_payload(snapshot, args, envelope=payload,
                    state_dir=resolve_transaction_state_directory(args, env=env)))
                # Strictly read-only: no confirmation/execute continuation fallthrough.
                return payload
            if args.none_state_outcome is not None:
                if args.summary_only:
                    raise GatewayInputError('A None-state outcome detail page cannot be combined with --summary-only')
                payload.update(transaction_none_state_outcome_payload(snapshot, args, envelope=payload,
                    state_dir=resolve_transaction_state_directory(args, env=env)))
                # This fixed read-only view never falls through to confirm/execute.
                if gateway_json_document_size(payload) > 32 * 1024:
                    raise GatewayResultShapeError('The complete outcome page and continuation exceed their fixed output bound',
                        details={'transaction_id': args.transaction_id, 'view': args.none_state_outcome,
                            'max_utf8_bytes': 32 * 1024, 'observed_utf8_bytes': gateway_json_document_size(payload)})
                return payload
            if args.outcome_artifact_hash or args.outcome_event_hash or args.outcome_page:
                raise GatewayInputError('Outcome hash/page options require --none-state-outcome or --history-view')
            if args.summary_only:
                try:
                    payload.update(transaction_show_summary(preview.artifact, events,
                        state_dir=resolve_transaction_state_directory(args, env=env)))
                except GatewayResultShapeError as exc:
                    exc.details.update(
                        {
                            "transaction_id": transaction_id,
                            "state": record.state.value,
                            "artifact_hash": preview.artifact_hash,
                        }
                    )
                    raise
            else:
                artifact_view = project_persistent_artifact(preview.artifact)
                payload.update({"artifact": artifact_view, "events": list(events)})
            staged = preview.artifact.get("request", {}).get("arguments", {}).get("voice_source_staging")
            if staged is not None:
                from wwise_waapi.voice_source_staging import projection as stage_projection
                payload["staged_completion"] = stage_projection(staged, verified=record.state is TransactionState.VERIFIED)
            if project_persistent_artifact(preview.artifact) != preview.artifact:
                payload["artifact_projection"] = "persistent_project_guidance; artifact_hash_identifies_unchanged_stored_artifact"
            if record.state is TransactionState.AWAITING_CONFIRMATION:
                require_current_preview_authority(preview.artifact)
                confirmation_token = snapshot.confirmation_token
                if confirmation_token is None:
                    raise GatewayInputError(
                        "awaiting transaction snapshot did not produce a confirmation token"
                    )
                # Keep the actionable continuation after the complete review
                # body.  If a large result is truncated before the immutable
                # request or event evidence is visible, the confirm argv is
                # not exposed early enough to invite an unsafe continuation.
                payload["confirmation"] = {
                    "contract": TRANSACTION_CONFIRMATION_BINDING_CONTRACT,
                    "token": confirmation_token,
                    "binding": {
                        "material_contract": CONFIRMATION_TOKEN_MATERIAL_CONTRACT,
                        "transaction_id": transaction_id,
                        "artifact_hash": preview.artifact_hash,
                        "state": record.state.value,
                        "event_sequence": record.event_sequence,
                        "last_event_hash": record.last_event_hash,
                    },
                }
                payload["next_command"] = gateway_copy.transaction_next_command(
                    "confirm",
                    [
                        "confirm",
                        transaction_id,
                        "--confirmation-token",
                        confirmation_token,
                    ],
                    state_dir=args.state_dir,
                    requires_explicit_user_confirmation=True,
                )
            elif record.state is TransactionState.POLICY_AUTHORIZED:
                require_current_preview_authority(preview.artifact, policy_authorized=True)
                authorization = transaction_authorization(
                    record=record,
                    events=events,
                )
                current_policy = load_gateway_config(env).config.project_modification_policy
                payload["authorization"] = {
                    **authorization,
                    "current_policy": current_policy,
                }
                if current_policy == "allow_changes":
                    payload["next_command"] = gateway_copy.transaction_next_command(
                        "execute",
                        ["execute", transaction_id],
                        state_dir=args.state_dir,
                    )
                else:
                    payload["policy_execution_blocked"] = True
                    payload["repreview_required"] = True
            return payload
        if args.command == "confirm":
            require_transaction_confirmation_policy(
                store=store,
                transaction_id=transaction_id,
                env=env,
            )
            require_current_preview_authority(store.load_preview(transaction_id).artifact)
            record = store.confirm(
                transaction_id,
                confirmation_token=args.confirmation_token,
            )
            return transaction_state_payload(
                "confirm",
                record,
                offline=True,
                state_dir=args.state_dir,
            )
        record = store.reject(transaction_id, details={"reason": args.reason})
        return transaction_state_payload(
            "reject",
            record,
            offline=True,
            state_dir=args.state_dir,
        )
    raise GatewayInputError(f"unsupported offline command: {args.command}")


def require_project_modification_policy(
    *,
    env: Mapping[str, str],
    action: str,
) -> str:
    """Re-read and return the canonical policy at each mutation boundary."""

    policy = load_gateway_config(env).config.project_modification_policy
    if policy == "read_only":
        raise GatewayInputError(
            f"project_modification_policy=read_only blocks transaction {action}"
        )
    return policy


POLICY_AUTHORIZATION_AUTHORITY = "caller_asserted_current_user_change_request"


def sealed_read_transaction_contract(
    artifact: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    """Return a current, immutable read-transaction contract or fail closed.

    A handful of reflected read functions use the transaction lane for bounded
    schema validation and result verification.  ``read_only`` must permit those
    reads without permitting a model to relabel a mutation.  Classification is
    therefore restricted to a hash-checked ``waapi.call`` artifact whose
    request, dispatch, sealed contract, and current packaged catalog all agree.
    """

    if artifact.get("contract") != TRANSACTION_PREVIEW_CONTRACT:
        return None
    request = artifact.get("request")
    prepared = artifact.get("prepared_operation")
    if not isinstance(request, Mapping) or not isinstance(prepared, Mapping):
        return None
    if request.get("operation") != "waapi.call" or prepared.get("request") != request:
        return None
    version = request.get("version")
    arguments = request.get("arguments")
    dispatch_payload = prepared.get("dispatch")
    pre_state = prepared.get("pre_state")
    if (
        not isinstance(version, str)
        or not isinstance(arguments, Mapping)
        or not isinstance(dispatch_payload, Mapping)
        or not isinstance(pre_state, Mapping)
    ):
        return None
    api = arguments.get("api")
    call_args = arguments.get("args", {})
    call_options = arguments.get("options", {})
    if (
        not isinstance(api, str)
        or not isinstance(call_args, Mapping)
        or not isinstance(call_options, Mapping)
        or dict(dispatch_payload)
        != {
            "uri": api,
            "args": dict(call_args),
            "options": dict(call_options),
        }
    ):
        return None
    sealed_contract = pre_state.get("execution_contract")
    if not isinstance(sealed_contract, Mapping):
        return None
    try:
        capability = transaction_capability(version, api)
    except (CapabilityNotFoundError, ValueError):
        return None
    current_contract = capability.execution_contract
    try:
        request_validation = validate_semantic_payload(
            api,
            call_args,
            call_options,
            version=version,
            authoring_ui_profile=api in MODEL_OPERATIONS,
        )
    except (SemanticValidationError, TypeError, ValueError):
        return None
    expected_sealed_contract = {
        **dict(current_contract),
        "request_validation": request_validation.as_dict(),
        "request_validation_strength": (
            "partial_reflected_schema"
            if request_validation.unresolved_refs
            else "complete_reflected_schema"
        ),
        "io_audit": None,
    }
    if (
        capability.preferred_route != "transaction_operation"
        or "waapi.call" not in capability.transaction_operations
        or current_contract.get("effect") != "read"
        or tuple(current_contract.get("accepted_authorization_modes", ()))
        != (AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,)
        or dict(sealed_contract) != expected_sealed_contract
    ):
        return None
    execution_policy = artifact.get("execution_policy")
    if (
        not isinstance(execution_policy, Mapping)
        or execution_policy.get("requires_authorization") is not True
        or tuple(execution_policy.get("accepted_authorization_modes", ()))
        != (AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,)
    ):
        return None
    return current_contract


def require_transaction_preconnection_policy(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> str:
    """Block read-only policy violations before opening a WAAPI connection."""

    policy = load_gateway_config(env).config.project_modification_policy
    if policy != "read_only":
        return policy
    store = resolve_transaction_store(args, env=env)
    try:
        artifact = store.load_preview(args.transaction_id).artifact
    except TransactionNotFound as exc:
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction execution"
        ) from exc
    if not isinstance(artifact, Mapping) or sealed_read_transaction_contract(artifact) is None:
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction execution"
        )
    return policy


def _verify_is_executed_project_transition(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> bool:
    """Recognize the one verify lane allowed to wait for Authoring to settle."""

    if args.command != "verify":
        return False
    try:
        store = resolve_transaction_store(args, env=env)
        if store.load(args.transaction_id).state is not TransactionState.EXECUTED_UNVERIFIED:
            return False
        artifact = store.load_preview(args.transaction_id).artifact
        request = require_mapping(artifact.get("request"), "transaction request")
        version = request.get("version")
        if not isinstance(version, str):
            return False
        mode, _target = transaction_project_guard_spec(request, version=version)
    except (GatewayInputError, TransactionNotFound, InvalidTransition, ValueError):
        return False
    return mode != PROJECT_GUARD_INVARIANT


def require_transaction_confirmation_policy(
    *,
    store: TransactionStore,
    transaction_id: str,
    env: Mapping[str, str],
) -> str:
    """Permit explicit confirmation in read-only mode only for sealed reads."""

    policy = load_gateway_config(env).config.project_modification_policy
    if policy != "read_only":
        return policy
    try:
        artifact = store.load_preview(transaction_id).artifact
    except TransactionNotFound as exc:
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction confirmation"
        ) from exc
    if not isinstance(artifact, Mapping) or sealed_read_transaction_contract(artifact) is None:
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction confirmation"
        )
    return policy


def require_current_preview_authority(
    artifact: Mapping[str, Any], *, policy_authorized: bool = False,
) -> PreviewAuthorization:
    """Never issue new authority from historical or incomplete Preview evidence."""

    decision = PreviewAuthorization.for_artifact(artifact, policy_authorized=policy_authorized)
    if artifact.get("runtime_guard") != build_runtime_guard(gateway_config.SKILL_ROOT, artifact["request"]["version"]):
        raise GatewayInputError("Packaged runtime changed. Recreate the Preview.")
    return decision


def transaction_authorization(
    *,
    record: Any,
    events: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Project the durable execution authority without conflating policy and consent."""

    if record.state is TransactionState.CONFIRMED:
        if not any(event.get("event_type") == "confirmed" for event in events):
            raise GatewayInputError(
                "confirmed transaction is missing its durable confirmation event"
            )
        return {
            "mode": AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,
            "explicit_confirmation": True,
            "notice_required": False,
        }
    if record.state is TransactionState.POLICY_AUTHORIZED:
        event = next(
            (
                candidate
                for candidate in reversed(events)
                if candidate.get("event_type") == "policy_authorized"
            ),
            None,
        )
        details = event.get("details") if isinstance(event, Mapping) else None
        if not isinstance(details, Mapping):
            raise GatewayInputError(
                "policy-authorized transaction is missing its durable authorization event"
            )
        if (
            details.get("policy") != "allow_changes"
            or details.get("authority") != POLICY_AUTHORIZATION_AUTHORITY
            or details.get("explicit_confirmation") is not False
        ):
            raise GatewayInputError(
                "policy-authorized transaction has invalid durable authorization evidence"
            )
        return {
            "mode": AUTHORIZATION_MODE_POLICY,
            "policy": "allow_changes",
            "authority": POLICY_AUTHORIZATION_AUTHORITY,
            "explicit_confirmation": False,
            "notice_required": True,
        }
    raise InvalidTransition(
        f"Transaction {record.transaction_id!r} is not authorized for execution; "
        f"current state is {record.state.value!r}."
    )


def require_transaction_execution_authorization(
    *,
    record: Any,
    events: Sequence[Mapping[str, Any]],
    env: Mapping[str, str],
    read_only_transaction: bool = False,
) -> dict[str, Any]:
    """Revalidate durable authority and the current external policy before dispatch."""

    authorization = transaction_authorization(record=record, events=events)
    current_policy = load_gateway_config(env).config.project_modification_policy
    if read_only_transaction:
        if (
            record.state is not TransactionState.CONFIRMED
            or authorization.get("mode")
            != AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION
        ):
            raise GatewayInputError(
                "Read transactions require durable explicit confirmation."
            )
        return {
            **authorization,
            "current_policy": current_policy,
            "read_only_transaction": True,
        }
    if current_policy == "read_only":
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction execution"
        )
    if (
        record.state is TransactionState.POLICY_AUTHORIZED
        and current_policy != "allow_changes"
    ):
        raise GatewayInputError(
            "A policy-authorized transaction can execute only while "
            "project_modification_policy=allow_changes; create a new preview "
            "under the current policy."
        )
    return {**authorization, "current_policy": current_policy}


def resolve_profiler_voice_path(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    env: Mapping[str, str],
    live_info: Mapping[str, Any],
) -> tuple[int, tuple[int, ...]] | dict[str, Any]:
    """Resolve semantic voice/Bus identities to one live pipeline path."""

    if isinstance(args.time, str):
        choice = args.time
        cursor = gateway_dispatch.dispatch(dispatcher, PROFILER_GET_CURSOR_TIME_URI, connection=connection, version=detected_version,
            args={"cursor": choice}, options={}, allow_destructive=True, result_limit_bytes=4096)
        raw_cursor = cursor.get("result")
        args.time = raw_cursor.get("return") if cursor.get("ok") and isinstance(raw_cursor, Mapping) else None
        if type(args.time) is not int or args.time < 0:
            raise GatewayResultShapeError("Profiler cursor did not return an available fixed capture position",
                details={"api": PROFILER_GET_CURSOR_TIME_URI, "cursor": choice, "result": repr(raw_cursor)[:160]},
                error_code="INVALID_STABLE_READ_RESULT")
    if args.profiler_pipeline_bindings:
        project, _project_call = current_project(dispatcher, connection=connection, version=detected_version)
        context = {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
            "project": {key: project.get(key) for key in ("id", "path", "filePath")},
            "live": {key: live_info.get(key) for key in ("version", "sessionId", "processId")}}
        if type(args.time) is not int or args.time < 0 or any(binding["context"] != context or binding["time"] != args.time
                for binding in args.profiler_pipeline_bindings.values()):
            raise GatewayInputError("Profiler instance observation belongs to another capture position, project or host context; refresh the read")

    def read_rows(api: str) -> tuple[list[dict[str, Any]], Mapping[str, Any]]:
        request_args = {"time": args.time}
        request_options = {
            "return": list(PROFILER_PIPELINE_IDENTITY_RETURN_FIELDS)
        }
        validation = validate_semantic_payload(
            api,
            request_args,
            request_options,
            version=detected_version,
        )
        result = gateway_dispatch.dispatch(
            dispatcher,
            api,
            connection=connection,
            version=detected_version,
            args=request_args,
            options=request_options,
            # These are read-only implementation dependencies of the closed
            # voice-contribution Adapter. Their separate public routes now use
            # the same Gateway-owned runtime-inspection business contracts.
            allow_destructive=True,
            result_limit_bytes=STABLE_READ_RESULT_LIMIT_BYTES,
        )
        if not result.get("ok"):
            return [], {
                "ok": False,
                "status": "error",
                **dict(common),
                "api_attempted": api,
                "schema_validation": {
                    "request": validation.as_dict(),
                    "result": None,
                },
                "call": dispatch_call_summary(result),
            }
        payload = result.get("result")
        rows = payload.get("return") if isinstance(payload, Mapping) else None
        if not isinstance(rows, list) or len(rows) > MAX_PROFILER_PIPELINE_IDENTITY_ROWS:
            raise GatewayResultShapeError(
                "Profiler identity lookup returned an invalid bounded row array.",
                details={
                    "api": api,
                    "maximum_rows": MAX_PROFILER_PIPELINE_IDENTITY_ROWS,
                },
                error_code="INVALID_STABLE_READ_RESULT",
            )
        required = set(PROFILER_PIPELINE_IDENTITY_RETURN_FIELDS)
        # voiceReturn/busReturn use uint64 through 2023, then the pinned
        # common id64bits union (int64 or uint64) in 2024/2025.
        minimum_game_object_id = -(1 << 63) if detected_version in {"2024.1", "2025.1"} else 0
        normalized: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            if not isinstance(row, Mapping) or not required <= set(row):
                raise GatewayResultShapeError(
                    "Profiler identity lookup returned a malformed row.",
                    details={"api": api, "row_index": index},
                    error_code="INVALID_STABLE_READ_RESULT",
                )
            pipeline_id = row.get("pipelineID")
            game_object_id = row.get("gameObjectID")
            object_guid = row.get("objectGUID")
            if (
                isinstance(pipeline_id, bool)
                or not isinstance(pipeline_id, int)
                or not 0 <= pipeline_id <= 0xFFFFFFFF
                or isinstance(game_object_id, bool)
                or not isinstance(game_object_id, int)
                or not minimum_game_object_id <= game_object_id <= (1 << 64) - 1
                or not _canonical_guid(object_guid)
            ):
                raise GatewayResultShapeError(
                    "Profiler identity lookup returned invalid identity values.",
                    details={"api": api, "row_index": index},
                    error_code="INVALID_STABLE_READ_RESULT",
                )
            normalized.append(dict(row))
        kind = "voice" if api.endswith("getVoices") else "bus"
        for binding in args.profiler_pipeline_bindings.values():
            if binding["kind"] == kind:
                matching = [row for row in normalized if row["pipelineID"] == binding["native_id"]]
                if len(matching) != 1 or any(matching[0].get(key) != value for key, value in binding["identity"].items()):
                    raise GatewayInputError("Profiler capture instance identity changed or is unavailable; refresh the original read")
        return normalized, result

    voices, voice_result = read_rows("ak.wwise.core.profiler.getVoices")
    if not voice_result.get("ok", True):
        return dict(voice_result)
    if args.voice_pipeline_id is not None:
        voice_matches = [row for row in voices if row["pipelineID"] == args.voice_pipeline_id]
        if len(voice_matches) != 1:
            return {
                "ok": True,
                "status": "needs_clarification",
                **dict(common),
                "operation": "profiler-voice-contributions",
                "agent_result": {
                    "voice_instance_handle": args.voice_instance_handle,
                    "matching_voice_count": len(voice_matches),
                    "repair": "refresh the bounded Profiler voice result and copy its current handle",
                },
            }
    else:
        voice_matches = [
            row for row in voices
            if str(row["objectGUID"]).casefold() == args.voice_object_id.casefold()
            and (args.game_object_id is None or row["gameObjectID"] == args.game_object_id)
        ]
        if len(voice_matches) != 1:
            return {
                "ok": True,
                "status": "needs_clarification",
                **dict(common),
                "operation": "profiler-voice-contributions",
                "agent_result": {
                    "requested_voice_object_id": args.voice_object_id,
                    "matching_voice_count": len(voice_matches),
                    "candidates": [
                        {"object_name": row["objectName"], "game_object_id": row["gameObjectID"],
                         "game_object_name": row["gameObjectName"]}
                        for row in voice_matches
                    ],
                    "repair": "provide --game-object-id when more than one active voice matches",
                },
            }
    voice = voice_matches[0]
    bus_pipeline_ids: list[int] = []
    if args.bus_pipeline_id or args.bus_object_id:
        busses, bus_result = read_rows("ak.wwise.core.profiler.getBusses")
        if not bus_result.get("ok", True):
            return dict(bus_result)
        requested_busses = (list(zip(args.bus_instance_handle, args.bus_pipeline_id, strict=True))
            if args.bus_pipeline_id else [(identity, None) for identity in args.bus_object_id])
        for requested, pipeline_id in requested_busses:
            matches = [
                row for row in busses
                if (row["pipelineID"] == pipeline_id if pipeline_id is not None
                    else str(row["objectGUID"]).casefold() == requested.casefold())
                and row["gameObjectID"] == voice["gameObjectID"]
            ]
            if len(matches) != 1:
                return {
                    "ok": True,
                    "status": "needs_clarification",
                    **dict(common),
                    "operation": "profiler-voice-contributions",
                    "agent_result": {
                        ("bus_instance_handle" if pipeline_id is not None else "requested_bus_object_id"): requested,
                        "matching_bus_count": len(matches),
                        "repair": ("refresh the bounded Profiler bus result for the selected voice and copy its current handle"
                            if pipeline_id is not None else "choose one Bus identity active for the selected game object"),
                    },
                }
            bus_pipeline_ids.append(int(matches[0]["pipelineID"]))
    return int(voice["pipelineID"]), tuple(bus_pipeline_ids)


def dispatch_profiler_voice_contributions_request(
    request: Any,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Run the one existing bounded voice-contribution read adapter."""

    request_validation = validate_semantic_payload(
        request.uri,
        request.args,
        request.options,
        version=detected_version,
    )
    result = gateway_dispatch.dispatch(
        dispatcher,
        request.uri,
        connection=connection,
        version=detected_version,
        args=request.args,
        options=request.options,
        result_limit_bytes=STABLE_READ_RESULT_LIMIT_BYTES,
    )
    if not result.get("ok"):
        return {
            "ok": False,
            "status": "error",
            **dict(common),
            "semantic_preview": request.as_dict(),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": None,
            },
            "call": dispatch_call_summary(result),
        }
    raw_result = result.get("result")
    result_validation = validate_resolved_semantic_result(
        request.uri,
        raw_result,
        version=detected_version,
    )
    projection = normalize_profiler_voice_contributions_result(
        version=detected_version,
        result=raw_result,
    )
    return {
        "ok": True,
        "status": "ok",
        **dict(common),
        "semantic_preview": request.as_dict(),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict(),
        },
        "call": dispatch_call_summary(result),
        "agent_result": projection,
    }


def dispatch_debug_validation(
    call_args: Mapping[str, Any],
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate one Gateway-owned exact Debug call envelope."""

    api = TYPED_REQUEST_COMPLEX_TRACER_URI
    capability = CapabilityCatalog().describe(detected_version, api)
    normalized_args = dict(call_args)
    supplied_sections = [
        name for name in ("args", "options", "result") if name in normalized_args
    ]
    request_validation = validate_semantic_payload(
        api, normalized_args, {}, version=detected_version
    )
    result = gateway_dispatch.dispatch(
        dispatcher,
        api,
        connection=connection,
        version=detected_version,
        args=normalized_args,
        options={},
        result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    if result.get("waapi_error_uri") == "ak.wwise.invalid_procedure_uri":
        return {
            "ok": True,
            "status": "unsupported_boundary",
            **dict(common),
            "api_attempted": api,
            "validated_api": normalized_args["id"],
            "supplied_sections": supplied_sections,
            "error_code": "DEBUG_BUILD_REQUIRED",
            "message": (
                "The running Wwise build does not register this Debug read; "
                "use a matching Debug-capable Authoring build for live execution proof."
            ),
            "executed": False,
            "call": dispatch_call_summary(result),
            "agent_result": None,
        }
    result_validation = (
        validate_semantic_result(api, result.get("result"), version=detected_version)
        if result.get("ok")
        else None
    )
    return {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **dict(common),
        "api_attempted": api,
        "validated_api": normalized_args["id"],
        "supplied_sections": supplied_sections,
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict() if result_validation else None,
        },
        "agent_result": (
            {
                "validated_api": normalized_args["id"],
                "supplied_sections": supplied_sections,
                "accepted_by_wwise": True,
            }
            if result.get("ok")
            else None
        ),
    }


def dispatch_soundengine_business_read(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Read one live State or Switch through closed business identities."""

    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    assert project is not None
    business_request = args.soundengine_read_business_request
    identity_field = (
        "state_group_id" if args.api == GET_STATE_URI else "switch_group_id"
    )
    group_id = business_request[identity_field]
    required_type = "StateGroup" if args.api == GET_STATE_URI else "SwitchGroup"
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    identity_result = read_call(
        OBJECT_GET_URI,
        {"from": {"id": [group_id]}},
        {"return": ["id", "name", "type", "path"]},
    )
    identity_rows = identity_result.get("return")
    identity = (
        identity_rows[0]
        if isinstance(identity_rows, list) and len(identity_rows) == 1
        else None
    )
    try:
        normalized_identity = normalize_live_object_identity(identity)
    except ValueError:
        normalized_identity = None
    if (
        normalized_identity is None
        or normalized_identity.object_id != group_id
        or normalized_identity.object_type != required_type
    ):
        raise GatewayResultShapeError(
            f"SoundEngine read requires one exact live {required_type} identity.",
            details={"requested_id": group_id, "actual_rows": identity_rows},
            error_code="SOUNDENGINE_READ_IDENTITY_MISMATCH",
        )
    native_args = {
        "stateGroup" if args.api == GET_STATE_URI else "switchGroup": group_id,
    }
    game_object_record = None
    handle = business_request.get("game_object_handle")
    if handle is not None:
        state_dir = resolve_transaction_state_directory(args, env=env)
        require_runtime_directory_outside_project(state_dir, project=project)
        try:
            game_object_record = RuntimeGameObjectHandleStore(state_dir).resolve(
                handle,
                context=_runtime_game_object_context_from_live(
                    endpoint=common["endpoint"],
                    project=project,
                    detected_version=detected_version,
                    live_info=live_info,
                ),
            )
        except RuntimeGameObjectHandleError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details={"api": args.api, "handle_kind": "game_object", "handle": handle,
                    "required_identity": "live scoped runtime game object", "operation_dispatched": False},
                error_code=exc.error_code,
            ) from exc
        native_args["gameObject"] = game_object_record.game_object_id
    if args.query_custom_field_meanings:
        clarification = _bind_query_custom_fields_from_live_metadata(
            args, connection=connection, detected_version=detected_version, dispatcher=dispatcher)
        if clarification is not None:
            raise GatewayResultShapeError("Refine the getter's field meanings against live State/Switch class metadata.",
                details=clarification, error_code="SOUNDENGINE_FIELD_SELECTION_REQUIRED")
        args.soundengine_return_options = {**args.soundengine_return_options,
            "return": list(dict.fromkeys(["id", "name", "type", *(native for _, native, _ in args.query_output_bindings)]))}
    capability = live_capability(detected_version, args.api, live_info=live_info)
    def before_getter():
        if game_object_record is not None:
            try:
                current = RuntimeGameObjectHandleStore(state_dir).resolve(handle,
                    context=_runtime_game_object_context_from_live(endpoint=common["endpoint"], project=project,
                        detected_version=detected_version, live_info=live_info))
                if current != game_object_record:
                    raise RuntimeGameObjectHandleError("GAME_OBJECT_HANDLE_NOT_AVAILABLE",
                        "Runtime game-object generation changed before the getter.")
            except RuntimeGameObjectHandleError as exc:
                raise GatewayResultShapeError(str(exc), details={"handle_kind": "game_object", "next_getter_dispatched": False},
                    error_code=exc.error_code) from exc
    related_projection = None
    if args.soundengine_related_requests:
        from wwise_waapi.soundengine_related_outputs import SoundEngineRelatedProjection
        from wwise_waapi.object_query_related_runtime import RelatedQueryError
        def read_getter(options):
            validate_semantic_payload(args.api, native_args, options, version=detected_version)
            observation = gateway_dispatch.dispatch(dispatcher, args.api, connection=connection, version=detected_version,
                args=native_args, options=options, allow_destructive=True,
                result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
                operation_timeout=float(capability.execution_contract["timeout_seconds"]))
            if observation.get("ok") is not True:
                raise GatewayResultShapeError("Runtime getter preparation failed.",
                    details={"call": dispatch_call_summary(observation)}, error_code="SOUNDENGINE_RELATED_READ_FAILED")
            validate_semantic_result(args.api, observation.get("result"), version=detected_version)
            return observation["result"]
        related_projection = SoundEngineRelatedProjection(version=detected_version,
            requests=args.soundengine_related_requests, bindings=args.query_output_bindings,
            getter=read_getter, read=read_call,
            scope={key: value for key, value in args.soundengine_return_options.items() if key != "return"},
            expected_type=args.object_type, before_getter=before_getter,
            compile_condition=lambda condition: _query_sequence_condition(detected_version, condition))
        try:
            related_projection.prepare()
            args.soundengine_return_options = related_projection.final_options()
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
    request_validation = validate_semantic_payload(
        args.api,
        native_args,
        args.soundengine_return_options,
        version=detected_version,
    )
    before_getter()
    result = gateway_dispatch.dispatch(
        dispatcher,
        args.api,
        connection=connection,
        version=detected_version,
        args=native_args,
        options=args.soundengine_return_options,
        allow_destructive=True,
        result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    result_validation = (
        validate_semantic_result(
            args.api,
            result.get("result"),
            version=detected_version,
        )
        if result.get("ok")
        else None
    )
    raw_result = result.get("result") if result.get("ok") else None
    returned_object = (
        raw_result.get("return") if isinstance(raw_result, Mapping) else None
    )
    if (
        result.get("ok")
        and (
            not isinstance(returned_object, Mapping)
            or not _canonical_guid(returned_object.get("id"))
            or not isinstance(returned_object.get("name"), str)
            or not returned_object["name"]
            or (args.query_custom_field_meanings and returned_object.get("type") != args.object_type)
        )
    ):
        raise GatewayResultShapeError(
            "SoundEngine state/switch result must contain one bounded returned "
            "object with an exact id/name and the metadata-bound State/Switch type when custom fields are selected.",
            details={"actual_result": raw_result},
            error_code="SOUNDENGINE_READ_RESULT_INVALID",
        )
    agent_result = (
        _project_query_business_rows(args, [returned_object], identity_fields=("id", "name"))[0]
        if result.get("ok")
        else None
    )
    if result.get("ok") and related_projection is not None:
        try:
            agent_result.update(related_projection.project(raw_result))
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
    return {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **dict(common),
        "api_attempted": args.api,
        "business_request": dict(business_request),
        "project_call": dispatch_call_summary(project_call),
        "identity_read": {
            "count": 1,
            "exact": True,
            "required_type": required_type,
        },
        "game_object_binding": (
            {
                "game_object_handle": game_object_record.handle,
                "active": True,
            }
            if game_object_record is not None
            else None
        ),
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict() if result_validation else None,
        },
        **({"related_projection": related_projection.proof()} if related_projection is not None else {}),
        "agent_result": agent_result,
    }


def dispatch_source_control_status_read(args, *, connection, detected_version, live_info, dispatcher, common):
    """Observe each exact file through one catalog-proven read-only call."""
    locality = local_filesystem_transaction_boundary(
        {"operation": "waapi.call", "version": detected_version, "arguments": {"api": args.api}},
        command=args.command, endpoint_host=connection.host, common=common,
    )
    if locality is not None:
        return locality
    from wwise_waapi.source_control_status_read import observe_status_files, MAX_STATUS_NATIVE_BYTES
    from wwise_waapi.source_control_business import materialize_source_control_business_request
    from wwise_waapi.builders.schema import validate_resolved_semantic_payload
    project, project_call = current_project(dispatcher, connection=connection, version=detected_version)
    assert project is not None
    authority = "da1-" + canonical_sha256({"operation": args.api, "plan": args.source_status_plan})[:40]
    context = _business_context_from_live(task_authority=authority, project=project,
        detected_version=detected_version, live_info=live_info)
    session = BusinessDeclarationSession.create(context).with_settings({
        "source_control_roots": _source_control_roots_from_project(project), "source_control_plan": args.source_status_plan})
    request = materialize_source_control_business_request(args.api, session)
    files = request["arguments"]["args"]["files"]
    capability = live_capability(detected_version, args.api, live_info=live_info)
    if capability.execution_contract.get("effect") != "read":
        raise GatewayInputError("Status observation requires the matching catalog read-only effect")
    def read_file(path):
        native_args = {"files": [path]}
        request_validation = validate_resolved_semantic_payload(args.api, native_args, {}, version=detected_version)
        try:
            outcome = gateway_dispatch.dispatch(dispatcher, args.api, connection=connection, version=detected_version,
                args=native_args, options={}, allow_destructive=True,
                result_limit_bytes=min(MAX_STATUS_NATIVE_BYTES, int(capability.execution_contract["result_limit_bytes"])),
                operation_timeout=float(capability.execution_contract["timeout_seconds"]))
        except GatewayTimeoutError as exc:
            # Deadline exhaustion between file calls must retain earlier observations.
            return {"ok": False, "call": {"api": args.api, "ok": False, "api_attempted": False,
                    **exc.as_dict()}, "failure": exc.as_dict()}
        if outcome.get("ok") is not True:
            return {"ok": False, "call": dispatch_call_summary(outcome), "failure": dict(outcome)}
        native = outcome.get("result")
        try:
            result_validation = validate_semantic_result(args.api, native, version=detected_version)
        except SemanticValidationError as exc:
            return {"ok": False, "call": dispatch_call_summary(outcome),
                "failure": {"native_result": native, "validation": exc.as_dict()}}
        return {"ok": True, "result": native, "call": dispatch_call_summary(outcome),
            "schema_validation": {"request": request_validation.as_dict(), "result": result_validation.as_dict()}}
    try:
        report = observe_status_files(files, version=detected_version, call=read_file)
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    return {"ok": report["complete"], "status": "ok" if report["complete"] else "partial",
            **common, "api_attempted": args.api, "complete": report["complete"],
            "project_call": dispatch_call_summary(project_call), "read_only": True,
            "mutation_dispatched": False, "provider_effects_verified": False, "agent_result": report}


def dispatch_core_business_read(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Resolve business identities and run one bounded reviewed Core read."""

    if args.core_business_version != detected_version:
        raise GatewayInputError(
            "Core business version changed after preflight; request-schema must be rerun"
        )
    if args.api == "ak.wwise.core.sourceControl.getStatus":
        return dispatch_source_control_status_read(args, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common)
    if args.api in soundengine_control_business_read_operations():
        return dispatch_soundengine_business_read(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.api in media_build_business_operations():
        return dispatch_media_build_business_read(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.api in runtime_inspection_business_operations():
        return dispatch_runtime_inspection_business_read(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    assert project is not None
    if args.api == "ak.wwise.core.object.diff":
        requested = {
            "source": args.source_id,
            "target": args.target_id,
        }
        plan_fields = {
            "source": "source_handle",
            "target": "target_handle",
        }
    elif args.api == "ak.wwise.core.switchContainer.getAssignments":
        requested = {"switch_container": args.object_id}
        plan_fields = {"switch_container": "switch_container_handle"}
    elif args.api == "ak.wwise.core.blendContainer.getAssignments":
        requested = {"blend_track": args.object_id}
        plan_fields = {"blend_track": "blend_track_handle"}
    elif args.api == "ak.wwise.core.object.isLinked":
        requested = {"object": args.object_id}
        plan_fields = {"object": "object_handle"}
    else:  # pragma: no cover - preflight registry invariant
        raise GatewayInputError("Unsupported Core business read")
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    raw = read_call(
        OBJECT_GET_URI,
        {"from": {"id": list(requested.values())}},
        {"return": ["id", "name", "type", "path"]},
    )
    rows = raw.get("return")
    if not isinstance(rows, list) or len(rows) != len(requested):
        raise GatewayResultShapeError(
            "Core business read requires both exact live object identities.",
            details={
                "actual_count": len(rows) if isinstance(rows, list) else None,
                "expected_count": len(requested),
            },
            error_code="CORE_BUSINESS_IDENTITY_MISMATCH",
        )
    by_id: dict[str, Mapping[str, Any]] = {}
    for row_index, row in enumerate(rows):
        try:
            identity = normalize_live_object_identity(row, version=detected_version)
        except ValueError as exc:
            raise GatewayResultShapeError(
                "Core business identity row is malformed.",
                details={"api": args.api, "reason": "malformed_identity", "row_index": row_index,
                    "requested_ids": list(requested.values()), "operation_dispatched": False},
                error_code="CORE_BUSINESS_IDENTITY_MISMATCH",
            ) from exc
        key = identity.object_id
        if key in by_id:
            raise GatewayResultShapeError(
                "Core business identity read returned a duplicate object.",
                details={"api": args.api, "reason": "duplicate_identity", "row_index": row_index,
                    "object_id": key, "requested_ids": list(requested.values()), "operation_dispatched": False},
                error_code="CORE_BUSINESS_IDENTITY_MISMATCH",
            )
        by_id[key] = {
            **row,
            "id": identity.object_id,
            "name": identity.name,
            "type": identity.object_type,
            "path": identity.path,
        }
    if set(by_id) != {value.upper() for value in requested.values()}:
        raise GatewayResultShapeError(
            "Core business identity read did not match the requested objects.",
            details={"api": args.api, "reason": "identity_set_mismatch", "requested_ids": list(requested.values()),
                "actual_ids": sorted(by_id), "operation_dispatched": False},
            error_code="CORE_BUSINESS_IDENTITY_MISMATCH",
        )
    authority = "da1-" + canonical_sha256(
        {"operation": args.api, "roles": requested}
    )[:40]
    session = BusinessDeclarationSession.create(
        _business_context_from_live(
            task_authority=authority,
            project=project,
            detected_version=detected_version,
            live_info=live_info,
        )
    )
    handles: dict[str, str] = {}
    for role, object_id in requested.items():
        row = by_id[object_id.upper()]
        bound = session.handles.bind_object(
            object_id=str(row["id"]),
            name=str(row["name"]),
            object_type=str(row["type"]),
            path=str(row["path"]),
            role=role,
        )
        handles[plan_fields[role]] = bound.handle
    if args.api == "ak.wwise.core.object.isLinked":
        discovery = discover_metadata(
            read_call=read_call,
            queries=(args.field_meaning,),
            object=args.object_id,
            limit=2,
        )
        eligible = [
            candidate
            for candidate in discovery.candidates
            if candidate.get("kind") in {"property", "reference"}
            and isinstance(candidate.get("metadata"), Mapping)
        ]
        if len(eligible) != 1:
            raise GatewayResultShapeError(
                "Core field meaning requires one live metadata candidate.",
                details={
                    "candidate_count": len(eligible),
                    "candidates": [
                        {
                            "label": candidate.get("name"),
                            "kind": candidate.get("kind"),
                        }
                        for candidate in eligible[:2]
                    ],
                },
                error_code="CORE_BUSINESS_FIELD_AMBIGUOUS",
            )
        bound_field = bind_live_field(
            session.handles,
            read_call=read_call,
            scope_kind="object",
            scope_value=args.object_id,
            token=str(eligible[0]["name"]),
            platform=args.platform_name,
        )
        handles["field_handle"] = bound_field.handle
        handles["platform_name"] = args.platform_name
    session = session.with_settings({"core_plan": handles})
    request = materialize_core_business_request(args.api, session)
    request_validation = validate_semantic_payload(
        request["api"],
        request["args"],
        request["options"],
        version=detected_version,
    )
    capability = live_capability(
        detected_version,
        args.api,
        live_info=live_info,
    )
    result = gateway_dispatch.dispatch(
        dispatcher,
        request["api"],
        connection=connection,
        version=detected_version,
        args=request["args"],
        options=request["options"],
        allow_destructive=True,
        result_limit_bytes=int(
            capability.execution_contract["result_limit_bytes"]
        ),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    result_validation = (
        validate_semantic_result(
            request["api"],
            result.get("result"),
            version=detected_version,
        )
        if result.get("ok")
        else None
    )
    return {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **common,
        "api_attempted": args.api,
        "business_request": {
            "operation": args.api,
            "roles": requested,
            **(
                {
                    "field_meaning": args.field_meaning,
                    "platform_name": args.platform_name,
                }
                if args.api == "ak.wwise.core.object.isLinked"
                else {}
            ),
        },
        "project_call": dispatch_call_summary(project_call),
        "identity_read": {
            "count": len(requested),
            "exact": True,
        },
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": (
                result_validation.as_dict() if result_validation else None
            ),
        },
        "agent_result": result.get("result") if result.get("ok") else None,
    }


def runtime_observation_page_payload(args, *, env):
    from wwise_waapi.runtime_inspection_observations import observation_page
    from wwise_waapi.media_pool_continuation import MediaPoolContinuationError
    try:
        page = observation_page(args.runtime_observation_record, token=args.runtime_page)
    except MediaPoolContinuationError as exc:
        raise GatewayInputError(str(exc)) from exc
    token = page.pop("next_page")
    if token is not None:
        page["next_command"] = gateway_copy.transaction_next_command("core-call", ["core-call", args.api,
            "--runtime-observation", args.runtime_observation_record["handle"], "--runtime-page", token], state_dir=args.state_dir)
    return {"ok": True, "status": "ok" if page["complete"] else "partial", "command": "core-call",
        "api_attempted": args.api, "retained_observation": True, "native_read_dispatched": False, "agent_result": page}


def dispatch_runtime_inspection_business_read(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Execute one bounded runtime-inspection read from business values."""

    if (
        runtime_transport_requires_authoring(args.api, detected_version)
        and live_info.get("isCommandLine") is not False
    ):
        return runtime_authoring_host_required_payload(
            api=args.api,
            command=args.command,
            live_info=live_info,
            common=common,
        )

    project_call = None
    transport_record = None
    if args.api == TRANSPORT_GET_STATE_URI:
        project, project_call = current_project(
            dispatcher,
            connection=connection,
            version=detected_version,
        )
        assert project is not None
        context = _runtime_transport_context_from_live(
            endpoint=common["endpoint"],
            project=project,
            detected_version=detected_version,
            live_info=live_info,
        )
        state_dir = resolve_transaction_state_directory(args, env=env)
        require_runtime_directory_outside_project(state_dir, project=project)
        try:
            transport_record = RuntimeTransportHandleStore(state_dir).resolve(
                args.runtime_inspection_business_request["transport_handle"],
                context=context,
            )
        except RuntimeTransportHandleError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details=exc.details,
                error_code=exc.error_code,
            ) from exc
        try:
            request, _limit, _business_request = (
                materialize_runtime_inspection_business_request(
                    args.api,
                    detected_version,
                    log_channel=None,
                    max_results=None,
                    transport_handle=transport_record.handle,
                    transport_binding=transport_record.binding_dict(),
                )
            )
        except RuntimeInspectionBusinessError as exc:  # pragma: no cover - store invariant
            raise GatewayResultShapeError(
                str(exc),
                details={"api": args.api, "transport_handle": transport_record.handle,
                    "binding_stage": "materialize_stored_transport_binding", "cause_type": type(exc).__name__,
                    "operation_dispatched": False},
                error_code="TRANSPORT_HANDLE_STORE_CORRUPT",
            ) from exc
    else:
        request = dict(args.runtime_inspection_request)
        request["args"] = dict(request["args"])
    observation_context = None
    profiler_rows = args.api.startswith("ak.wwise.core.profiler.") and args.api != PROFILER_GET_CURSOR_TIME_URI
    if profiler_rows:
        project, project_call = current_project(dispatcher, connection=connection, version=detected_version)
        state_dir = resolve_transaction_state_directory(args, env=env)
        require_runtime_directory_outside_project(state_dir, project=project)
        observation_context = {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
            "project": {key: project.get(key) for key in ("id", "path", "filePath")},
            "live": {key: live_info.get(key) for key in ("version", "sessionId", "processId")}}
        if isinstance(request["args"]["time"], str):
            cursor = gateway_dispatch.dispatch(dispatcher, PROFILER_GET_CURSOR_TIME_URI, connection=connection, version=detected_version,
                args={"cursor": request["args"]["time"]}, options={}, allow_destructive=True,
                result_limit_bytes=4096)
            position = cursor.get("result", {}).get("return") if cursor.get("ok") else None
            if type(position) is not int or position < 0:
                raise GatewayResultShapeError("Profiler cursor has no available capture position", details={"api": args.api},
                    error_code="PROFILER_CAPTURE_UNAVAILABLE")
            request["args"]["time"] = position
        for binding in args.profiler_pipeline_bindings.values():
            if binding["context"] != observation_context or binding["time"] != request["args"]["time"]:
                raise GatewayInputError("Profiler instance observation belongs to another capture position, project or host context; refresh the read")
            # Check the same frozen position and canonical identity fields. This
            # is capture evidence, never proof of instantaneous native life.
            identity_api = "ak.wwise.core.profiler.getBusses" if binding["kind"] == "bus" else "ak.wwise.core.profiler.getVoices"
            checked = gateway_dispatch.dispatch(dispatcher, identity_api, connection=connection, version=detected_version,
                args={"time": binding["time"]}, options={"return": list(PROFILER_PIPELINE_IDENTITY_RETURN_FIELDS)},
                allow_destructive=True, result_limit_bytes=STABLE_READ_RESULT_LIMIT_BYTES)
            check_rows = checked.get("result", {}).get("return") if checked.get("ok") else None
            matches = [row for row in check_rows if isinstance(row, Mapping) and row.get("pipelineID") == binding["native_id"]] if isinstance(check_rows, list) else []
            if len(matches) != 1 or any(matches[0].get(key) != value for key, value in binding["identity"].items()):
                raise GatewayInputError("Profiler capture instance identity changed or is unavailable; refresh the original read")
        if args.api.endswith(("getVoices", "getBusses", "getAudioObjects")) and args.runtime_inspection_business_request.get("result_view") in {"summary", "identity", "diagnostics"}:
            identity_fields = ["busGUID", "gameObjectID"] if args.api.endswith("getAudioObjects") else ["objectGUID", "gameObjectID"]
            request["options"] = {"return": list(dict.fromkeys([*request["options"]["return"], *identity_fields]))}
    meter_options = getattr(args, 'meter_object_options', None)
    if meter_options is not None:
        from wwise_waapi.object_query_related_runtime import RelatedQueryError
        def read_meter(options):
            observed = gateway_dispatch.dispatch(dispatcher, args.api, connection=connection, version=detected_version,
                args=request['args'], options=options, allow_destructive=True,
                result_limit_bytes=MAX_GATEWAY_RESULT_JSON_BYTES)
            if not observed.get('ok'):
                raise GatewayResultShapeError('Meter preparation read failed', details={'call':observed}, error_code='METER_OBJECT_READ_FAILED')
            validate_semantic_result(args.api, observed['result'], version=detected_version)
            return observed['result']
        try:
            clarification = meter_options.prepare(read_meter=read_meter,time=request['args']['time'],
                read_metadata=transaction_read_call(dispatcher,connection=connection,version=detected_version))
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
        if clarification is not None:
            return {'ok':True,'status':'needs_clarification',**dict(common),'api_attempted':args.api,'agent_result':clarification}
        request['options'] = meter_options.options()
    if not isinstance(request, Mapping):  # pragma: no cover - preflight invariant
        raise GatewayInputError("Runtime-inspection request was not materialized")
    request_validation = validate_semantic_payload(
        request["api"],
        request["args"],
        request["options"],
        version=detected_version,
    )
    capability = live_capability(
        detected_version,
        args.api,
        live_info=live_info,
    )
    transport_binding_call = None
    if args.api == TRANSPORT_GET_STATE_URI:
        transport_id = request["args"].get("transport")
        list_capability = live_capability(
            detected_version,
            "ak.wwise.core.transport.getList",
            live_info=live_info,
        )
        transport_binding_call = gateway_dispatch.dispatch(
            dispatcher,
            "ak.wwise.core.transport.getList",
            connection=connection,
            version=detected_version,
            args={},
            options={},
            allow_destructive=True,
            result_limit_bytes=int(
                list_capability.execution_contract["result_limit_bytes"]
            ),
            operation_timeout=float(
                list_capability.execution_contract["timeout_seconds"]
            ),
        )
        list_payload = transport_binding_call.get("result")
        rows = list_payload.get("list") if isinstance(list_payload, Mapping) else None
        matches = (
            [
                row
                for row in rows
                if isinstance(row, Mapping) and row.get("transport") == transport_id
            ]
            if isinstance(rows, list)
            else []
        )
        if (
            transport_binding_call.get("ok") is not True
            or not isinstance(rows, list)
            or any(not isinstance(row, Mapping) for row in rows)
            or len(matches) != 1
        ):
            raise GatewayResultShapeError(
                "Transport handle does not resolve to exactly one live transport.",
                details={
                    "transport_handle": args.runtime_inspection_business_request.get(
                        "transport_handle"
                    ),
                    "match_count": len(matches),
                },
                error_code="TRANSPORT_HANDLE_NOT_LIVE",
            )
        assert transport_record is not None
        try:
            RuntimeTransportHandleStore.validate_live_row(
                transport_record,
                matches[0],
            )
        except RuntimeTransportHandleError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details=exc.details,
                error_code=exc.error_code,
            ) from exc
    result = gateway_dispatch.dispatch(
        dispatcher,
        request["api"],
        connection=connection,
        version=detected_version,
        args=request["args"],
        options=request["options"],
        # The dispatcher flag admits this reviewed runtime family; callers still
        # cross only the bounded Gateway-owned request and result contracts.
        allow_destructive=True,
        result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    # These captured result families contain referenced rows/subobjects. Validate
    # the complete native payload before projection, pagination, or authority is issued.
    result_validator = (validate_resolved_semantic_result if args.api in {
        "ak.wwise.core.profiler.getVoices", "ak.wwise.core.profiler.getBusses",
        "ak.wwise.core.profiler.getAudioObjects",
        "ak.wwise.core.profiler.getPerformanceMonitor",
        "ak.wwise.core.log.get", "ak.wwise.core.profiler.getMeters",
    } else validate_semantic_result)
    result_validation_options = {}
    if args.api == "ak.wwise.core.profiler.getMeters" and meter_options is not None and (meter_options.meanings or meter_options.related):
        result_validation_options["meter_projection_fields"] = tuple(request["options"].get("return", ()))
    result_validation = (
        result_validator(
            request["api"],
            result.get("result"),
            version=detected_version,
            **result_validation_options,
        )
        if result.get("ok")
        else None
    )
    source_result = result.get('result')
    if result.get('ok') and meter_options is not None:
        try:
            source_result = meter_options.project(source_result)
        except RelatedQueryError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.code) from exc
    try:
        normalized = (
            normalize_runtime_inspection_result(
                args.api,
                source_result,
                business_request=args.runtime_inspection_business_request,
                max_results=args.runtime_inspection_limit,
                version=detected_version,
            )
            if result.get("ok")
            else None
        )
    except RuntimeInspectionBusinessError as exc:
        raise GatewayResultShapeError(
            str(exc),
            details={
                "api": args.api,
                "observed_result": result.get("result"),
            },
            error_code="RUNTIME_INSPECTION_RESULT_INVALID",
        ) from exc
    if normalized is not None and args.api == "ak.wwise.core.profiler.getRTPCs" and result_validation is not None:
        # Only the successful normalizer establishes the present-name string
        # guard; conservative schema traversal alone must not claim that check.
        compatibility = rtpc_validated_name_compatibility(detected_version)
        if compatibility is not None:
            from dataclasses import replace
            result_validation = replace(result_validation,
                compatibility_rules=(*result_validation.compatibility_rules, compatibility))
    if normalized is not None and any(field in normalized for field in ("return", "meters", "items")):
        import time
        from wwise_waapi.runtime_inspection_observations import RuntimeInspectionObservationStore, observation_pipeline_handle, pipeline_key
        # Retain the complete single native observation before presenting any
        # rows. The native dispatcher byte ceiling remains authoritative.
        field = next(field for field in ("return", "meters", "items") if field in normalized)
        native_rows = result["result"][field]
        complete_result = normalize_runtime_inspection_result(args.api, source_result,
            business_request=args.runtime_inspection_business_request, max_results=max(1, len(native_rows)))
        pipeline_bindings = {}
        native_field = "busPipelineID" if args.api.endswith("getAudioObjects") else "pipelineID"
        kind = "voice" if args.api.endswith("getVoices") else "bus"
        has_pipelines = args.api.endswith(("getVoices", "getBusses", "getAudioObjects"))
        for index, (native, row) in enumerate(zip(native_rows, complete_result[field], strict=True)):
            row.pop("bus_instance_handle", None)
            row.pop("voice_instance_handle", None)
            native_id = native.get(native_field)
            if has_pipelines and type(native_id) is int and 0 <= native_id <= 0xFFFFFFFF:
                guid_field = "busGUID" if args.api.endswith("getAudioObjects") else "objectGUID"
                identity = {key: native[source] for key, source in (("objectGUID", guid_field), ("gameObjectID", "gameObjectID")) if source in native}
                if len(identity) == 2:
                    key = pipeline_key(kind, native_id)
                    if key in pipeline_bindings:
                        if pipeline_bindings[key]["identity"] != identity:
                            raise GatewayResultShapeError("Profiler instance has conflicting captured identities", details={"api": args.api}, error_code="PROFILER_IDENTITY_AMBIGUOUS")
                        pipeline_bindings[key]["row_indexes"].append(index)
                    else:
                        pipeline_bindings[key] = {"kind": kind, "native_id": native_id,
                            "time": request["args"]["time"], "identity": identity, "row_indexes": [index]}
        if profiler_rows or len(native_rows) > args.runtime_inspection_limit or len(canonical_json_bytes(complete_result)) > 4096:
            if observation_context is None:
                project, project_call = current_project(dispatcher, connection=connection, version=detected_version)
                state_dir = resolve_transaction_state_directory(args, env=env)
                require_runtime_directory_outside_project(state_dir, project=project)
                observation_context = {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
                    "project": {key: project.get(key) for key in ("id", "path", "filePath")}}
            store = RuntimeInspectionObservationStore(state_dir)
            # Retain one immutable observation. Issued selector decoration is
            # derived from its opaque key without changing the sealed record.
            handle = store.issue(plan={"operation": args.api, "request": request, "result": complete_result,
                "page_size": args.runtime_inspection_limit, "pipeline_bindings": pipeline_bindings},
                context=observation_context, issued=int(time.time()))
            record = store.resolve(handle)
            # Handle decoration is a deterministic projection of retained data;
            # the record itself is never changed after issue.
            args.runtime_observation_record = record
            page_payload = runtime_observation_page_payload(args, env=env)
            normalized = page_payload["agent_result"]
    return {
        "ok": bool(result.get("ok")),
        "status": ("partial" if normalized is not None and normalized.get("complete") is False else "ok") if result.get("ok") else "error",
        **dict(common),
        "api_attempted": args.api,
        "business_request": {
            "operation": args.api,
            **args.runtime_inspection_business_request,
            "max_results": args.runtime_inspection_limit,
        },
        "call": dispatch_call_summary(result),
        **(
            {"project_call": dispatch_call_summary(project_call)}
            if project_call is not None
            else {}
        ),
        **(
            {"transport_binding_call": dispatch_call_summary(transport_binding_call)}
            if transport_binding_call is not None
            else {}
        ),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict() if result_validation else None,
        },
        **({'native_observation_support': runtime_log_observation_support(live_info)}
            if args.api == 'ak.wwise.core.log.get' else {}),
        "agent_result": normalized,
    }


def _wal_peak_observation_store(args, *, env, project):
    from wwise_waapi.wal_peak_observations import WalPeakObservationStore

    state_dir = resolve_transaction_state_directory(args, env=env)
    if project is not None:
        require_runtime_directory_outside_project(state_dir, project=project)
    return WalPeakObservationStore(state_dir)


def _wal_peak_next_command(args, *, kind, observed_at, page_argv,
                           record=None, seal=None, retain=None):
    from wwise_waapi.wal_peak_observations import native_page_token

    prefix = ["--state-dir", args.state_dir] if args.state_dir is not None else []

    def next_command(offset):
        nonlocal record, seal
        if record is None:
            store, plan, context = retain()
            handle = store.issue(plan=plan, context=context, issued=observed_at)
            record = {"contract": store.CONTRACT, "handle": handle, "plan": plan,
                "context": context, "expires_at": observed_at + 900}
            seal = canonical_sha256(record)
        return gateway_copy.transaction_next_command(args.command, [*prefix, *page_argv(
            native_page_token(kind, observed_at, offset, record["handle"], seal))])

    return next_command


def dispatch_media_build_business_read(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Revalidate and execute one closed media/build business read."""

    def native_failure_evidence(native_call: Mapping[str, Any], *, maximum_inline_bytes: int | None = None) -> dict[str, Any]:
        observation = native_call.get("result")
        inline_limit = maximum_inline_bytes or (6 * 1024 if args.api in {PEAKS_REGION_URI, PEAKS_TRIMMED_URI} else 64 * 1024)
        evidence: dict[str, Any] = {"call": dispatch_call_summary(native_call)}
        if probe_gateway_json_document_size(observation, inline_limit) == "ok":
            evidence["native_observation"] = observation
        else:
            evidence["native_observation_boundary"] = {
                "complete": False, "inline_limit_bytes": inline_limit,
                "native_result_sha256": canonical_sha256(observation),
                "evidence_path": native_call.get("evidence_path"),
            }
        return evidence

    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    assert project is not None
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    field_discovery_call = None
    media_page = None
    media_context_available = False
    if args.api == MEDIA_POOL_GET_URI:
        field_api = "ak.wwise.core.mediaPool.getFields"
        field_capability = live_capability(
            detected_version,
            field_api,
            live_info=live_info,
        )
        field_discovery_call = gateway_dispatch.dispatch(
            dispatcher,
            field_api,
            connection=connection,
            version=detected_version,
            args={},
            options={},
            result_limit_bytes=int(
                field_capability.execution_contract["result_limit_bytes"]
            ),
            operation_timeout=float(
                field_capability.execution_contract["timeout_seconds"]
            ),
        )
        if not field_discovery_call.get("ok"):
            return {
                "ok": False,
                "status": "error",
                **dict(common),
                "api_attempted": args.api,
                "field_discovery_call": dispatch_call_summary(field_discovery_call),
                "agent_result": None,
            }
        field_result = field_discovery_call.get("result")
        available_fields = (
            field_result.get("return")
            if isinstance(field_result, Mapping)
            else None
        )
        if not isinstance(available_fields, list):
            raise GatewayResultShapeError(
                "Media Pool field discovery must return an exact-case field list.",
                details={"result_type": type(field_result).__name__},
                error_code="MEDIA_BUILD_FIELD_DISCOVERY_INVALID",
            )
        try:
            request = materialize_media_build_business_request(
                args.api,
                detected_version,
                args.media_build_plan,
                available_media_fields=available_fields,
            )
        except MediaBuildBusinessError as exc:
            details = None
            if exc.field_choices is not None:
                choices = [name for name in exc.field_choices if len(name) <= 256][:20]
                details = {"field_choices": choices, "field_choices_complete": len(choices) == len(exc.field_choices),
                           "next_command": gateway_copy.transaction_next_command("metadata", ["metadata", "media-pool-fields"])}
            if details is not None:
                raise BusinessFieldInputError(str(exc), details=details, error_code=exc.code) from exc
            raise GatewayInputError(str(exc)) from exc
        from wwise_waapi.media_pool_continuation import MediaPoolContinuationError, prepare_media_pool_page
        media_context_available = (_canonical_guid(live_info.get("sessionId")) and isinstance(live_info.get("processId"), int)
                                   and not isinstance(live_info.get("processId"), bool) and live_info["processId"] > 0)
        media_context = {
            "configuration": selected_connection_binding(env),
            "modification_policy": load_gateway_config(env).config.project_modification_policy,
            "endpoint": common["endpoint"],
            "live": {key: live_info.get(key) for key in ("sessionId", "processId", "version")},
            "project": {key: project.get(key) for key in ("id", "path")},
        }
        try:
            if args.media_query_record is not None:
                state_dir = resolve_transaction_state_directory(args, env=env)
                require_runtime_directory_outside_project(state_dir, project=project)
                if args.media_query_record["context"] != media_context:
                    raise MediaPoolContinuationError("Stored Media Pool query belongs to a different live context; start the search again")
            media_page = prepare_media_pool_page(request, token=args.media_page, context=media_context)
        except MediaPoolContinuationError as exc:
            raise GatewayResultShapeError(str(exc), details={"native_query_dispatched": False}, error_code=exc.code) from exc
    else:
        request = args.media_build_request
    is_peak = args.api in {PEAKS_REGION_URI, PEAKS_TRIMMED_URI}
    if is_peak:
        from wwise_waapi.media_pool_continuation import MediaPoolContinuationError
        from wwise_waapi.peak_read_continuation import PeakContinuationError, finish_peak_page, parse_peak_page, peak_page_argv

        def peak_scope(observed_project, observed_info):
            return {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
                "origin_attested": True, "live": _retained_read_host_scope(observed_info),
                "project": {key: observed_project.get(key) for key in ("id", "path", "filePath")}}

        peak_context = peak_scope(project, live_info)
        peak_context_sha256 = canonical_sha256(peak_context)
        peak_request_sha256 = canonical_sha256(request)

        def peak_argv(token):
            return peak_page_argv(request, token)

        if args.peak_page is not None:
            try:
                locator = parse_peak_page(args.peak_page)
                store = _wal_peak_observation_store(args, env=env, project=project)
                record, seal = store.resolve_page(locator, request_sha256=peak_request_sha256)
                if record["context"] != peak_context:
                    raise PeakContinuationError("Peak configuration, project or host session changed; start the read again")
                plan = record["plan"]
                normalized = finish_peak_page(plan["observation"], offset=locator.offset,
                    observed_at=locator.observed_at, result_hash=plan["native_result_sha256"],
                    next_command=_wal_peak_next_command(args, kind=locator.kind, observed_at=locator.observed_at,
                        page_argv=peak_argv, record=record, seal=seal))
            except (PeakContinuationError, MediaPoolContinuationError, OSError) as exc:
                raise GatewayResultShapeError(str(exc), details={"native_query_dispatched": False},
                    error_code=exc.code if isinstance(exc, PeakContinuationError) else "PEAK_CONTINUATION_CHANGED") from exc
            return {"ok": True, "status": "partial" if normalized.get("projection_complete") is False else "ok",
                **common, "api_attempted": args.api, "business_request": {"operation": args.api, **request["business_request"]},
                "native_query_dispatched": False, "agent_result": normalized}
    if args.api == MEDIA_POOL_GET_URI:
        required_type = None
        identity_rows = None
    else:
        identity_id = request["business_request"].get(
            "audio_source_id"
            if args.api in {PEAKS_REGION_URI, PEAKS_TRIMMED_URI}
            else "soundbank_id"
        )
        required_type = (
            "AudioFileSource"
            if args.api in {PEAKS_REGION_URI, PEAKS_TRIMMED_URI}
            else "SoundBank"
        )
        if not isinstance(identity_id, str):  # pragma: no cover - preflight invariant
            raise GatewayInputError("Media/build request lacks its object identity")
        identity_result = read_call(
            OBJECT_GET_URI,
            {"from": {"id": [identity_id]}},
            {"return": ["id", "name", "type", "path"]},
        )
        identity_rows = identity_result.get("return")
        identity = (
            identity_rows[0]
            if isinstance(identity_rows, list) and len(identity_rows) == 1
            else None
        )
        try:
            normalized_identity = normalize_live_object_identity(identity)
        except ValueError:
            normalized_identity = None
        if (
            normalized_identity is None
            or normalized_identity.object_id != identity_id.upper()
            or normalized_identity.object_type != required_type
        ):
            raise GatewayResultShapeError(
                f"Media/build read requires one exact live {required_type} identity.",
                details={
                    "requested_id": identity_id,
                    "required_type": required_type,
                    "actual_rows": identity_rows,
                },
                error_code="MEDIA_BUILD_IDENTITY_MISMATCH",
            )
    request_validation = validate_semantic_payload(
        request["api"],
        request["args"],
        request["options"],
        version=detected_version,
    )
    capability = live_capability(
        detected_version,
        args.api,
        live_info=live_info,
    )
    result = gateway_dispatch.dispatch(
        dispatcher,
        request["api"],
        connection=connection,
        version=detected_version,
        args=request["args"],
        options=request["options"],
        allow_destructive=True,
        result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]),
    )
    try:
        result_validation = (
            validate_semantic_result(request["api"], result.get("result"), version=detected_version)
            if result.get("ok") else None
        )
    except SemanticValidationError as exc:
        raise GatewayResultShapeError(str(exc), details=native_failure_evidence(result),
            error_code="MEDIA_BUILD_RESULT_INVALID") from exc
    normalized = None
    result_identity_rows: list[Mapping[str, Any]] = []
    if result.get("ok"):
        if args.api == SOUNDBANK_GET_INCLUSIONS_URI:
            raw_result = result.get("result")
            raw_inclusions = (
                raw_result.get("inclusions")
                if isinstance(raw_result, Mapping)
                else None
            )
            if not isinstance(raw_inclusions, list):
                raise GatewayResultShapeError(
                    "SoundBank inclusion result lacks its inclusion list.",
                    details={"result_type": type(raw_result).__name__},
                    error_code="MEDIA_BUILD_RESULT_INVALID",
                )
            if len(raw_inclusions) > 500:
                raise GatewayResultShapeError(
                    "SoundBank inclusion result exceeds 500 rows.",
                    details={"count": len(raw_inclusions), "limit": 500},
                    error_code="MEDIA_BUILD_RESULT_LIMIT_EXCEEDED",
                )
            inclusion_ids = []
            for row in raw_inclusions:
                object_id = row.get("object") if isinstance(row, Mapping) else None
                if not isinstance(object_id, str) or not _canonical_guid(object_id):
                    raise GatewayResultShapeError(
                        "SoundBank inclusion result contains a malformed object identity.",
                        details={"row": row},
                        error_code="MEDIA_BUILD_RESULT_INVALID",
                    )
                inclusion_ids.append(object_id)
            if len({value.upper() for value in inclusion_ids}) != len(inclusion_ids):
                raise GatewayResultShapeError(
                    "SoundBank inclusion result contains duplicate object identities.",
                    details={"count": len(inclusion_ids)},
                    error_code="MEDIA_BUILD_RESULT_INVALID",
                )
            if inclusion_ids:
                resolved = read_call(
                    OBJECT_GET_URI,
                    {"from": {"id": inclusion_ids}},
                    {"return": ["id", "name", "type", "path"]},
                )
                raw_rows = resolved.get("return")
                if not isinstance(raw_rows, list):
                    raise GatewayResultShapeError(
                        "SoundBank inclusion identity read is malformed.",
                        details={"result_type": type(raw_rows).__name__},
                        error_code="MEDIA_BUILD_RESULT_INVALID",
                    )
                result_identity_rows = raw_rows
        try:
            normalized = normalize_media_build_result(
                request,
                result.get("result"),
                identity_rows=result_identity_rows,
            )
        except MediaBuildBusinessError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details={"media_build_error_code": exc.code, **native_failure_evidence(result)},
                error_code=exc.code,
            ) from exc
        if is_peak:
            observed_at = int(time.time())
            result_hash = canonical_sha256(result["result"])
            def retain_peak():
                after_info = _retained_read_get_info(dispatcher, connection=connection,
                    version=detected_version, error_code="PEAK_CONTINUATION_CHANGED")
                after_project, _ = current_project(dispatcher, connection=connection, version=detected_version)
                after_context = peak_scope(after_project, after_info)
                if canonical_sha256(after_context) != peak_context_sha256:
                    raise PeakContinuationError("Peak configuration, project or host session changed during the read")
                return _wal_peak_observation_store(args, env=env, project=after_project), {
                    "request_sha256": peak_request_sha256, "native_result_sha256": result_hash,
                    "observation": normalized}, after_context

            try:
                normalized = finish_peak_page(normalized, offset=0, observed_at=observed_at, result_hash=result_hash,
                    next_command=_wal_peak_next_command(args, kind="pk2", observed_at=observed_at,
                        page_argv=peak_argv, retain=retain_peak) if _retained_read_has_session(live_info) else None)
            except (PeakContinuationError, MediaPoolContinuationError, OSError) as exc:
                raise GatewayResultShapeError(str(exc), details=native_failure_evidence(result, maximum_inline_bytes=4096),
                    error_code=exc.code if isinstance(exc, PeakContinuationError) else "PEAK_PROJECTION_LIMIT_EXCEEDED") from exc
        if args.api == MEDIA_POOL_GET_URI:
            from wwise_waapi.media_pool_continuation import finish_media_pool_page, media_pool_continuation_argv
            try:
                normalized, next_page, next_maximum = finish_media_pool_page(media_page, rows=result["result"]["return"],
                    request=request, normalized=normalized, context_available=media_context_available)
            except MediaPoolContinuationError as exc:
                raise GatewayResultShapeError(str(exc), details=native_failure_evidence(result), error_code=exc.code) from exc
            if next_page is not None:
                from wwise_waapi.media_pool_continuation import MediaPoolQueryStore
                handle = args.media_query
                state_dir = None
                if handle is not None:
                    state_dir = resolve_transaction_state_directory(args, env=env)
                next_command = gateway_copy.transaction_next_command("core-call", media_pool_continuation_argv(args.media_build_plan, token=next_page, maximum=next_maximum))
                if handle is None and probe_gateway_json_document_size(next_command, 64 * 1024) != "ok":
                    try:
                        state_dir = resolve_transaction_state_directory(args, env=env)
                        require_runtime_directory_outside_project(state_dir, project=project)
                        handle = MediaPoolQueryStore(state_dir).issue(plan=args.media_build_plan, context=media_context, issued=media_page.issued)
                    except (MediaPoolContinuationError, GatewayInputError, OSError) as exc:
                        normalized["page"]["query_state_unavailable"] = str(exc)[:512]
                if handle is not None:
                    next_command = gateway_copy.transaction_next_command("core-call", ["core-call", MEDIA_POOL_GET_URI,
                        "--max-results", str(next_maximum), "--media-query", handle, "--media-page", next_page], state_dir=state_dir)
                if probe_gateway_json_document_size(next_command, 64 * 1024) == "ok":
                    normalized["next_command"] = next_command
                else:
                    normalized["page"].update({
                        "continuation_unavailable_reason": "continuation_command_limit_exceeded",
                        "continuation_command_limit_bytes": 64 * 1024,
                    })
            elif args.media_query is not None and normalized.get("complete") is True:
                from wwise_waapi.media_pool_continuation import MediaPoolQueryStore
                try:
                    MediaPoolQueryStore(resolve_transaction_state_directory(args, env=env)).retire(args.media_query)
                except (MediaPoolContinuationError, OSError) as exc:
                    normalized["page"]["query_state_cleanup"] = {"complete": False, "message": str(exc)[:512]}
    incomplete_media_pool = (
        args.api == MEDIA_POOL_GET_URI
        and isinstance(normalized, Mapping)
        and normalized.get("incomplete_reason") == "candidate_limit_reached_before_exact_case_post_filter"
    )
    effective_ok = bool(result.get("ok")) and not incomplete_media_pool
    return {
        "ok": effective_ok,
        "status": (
            "incomplete_boundary"
            if incomplete_media_pool
            else "partial"
            if isinstance(normalized, Mapping) and (
                normalized.get("projection_complete") is False
                or args.api == MEDIA_POOL_GET_URI and normalized.get("complete") is False
            )
            else "ok"
            if result.get("ok")
            else "error"
        ),
        **dict(common),
        "api_attempted": args.api,
        **(
            {
                "error_code": "MEDIA_POOL_POST_FILTER_INCOMPLETE",
                "message": (
                    "The Media Pool candidate response reached maxResults, so "
                    "the exact-case post-filter cannot prove completeness."
                ),
            }
            if incomplete_media_pool
            else {}
        ),
        "business_request": {
            "operation": args.api,
            **dict(request["business_request"]),
        },
        "project_call": dispatch_call_summary(project_call),
        "identity_read": {
            "count": (0 if required_type is None else 1) + len(result_identity_rows),
            "exact": True,
            "required_type": required_type,
        },
        **(
            {
                "field_discovery": {
                    "api": "ak.wwise.core.mediaPool.getFields",
                    "field_count": len(available_fields),
                    "exact_case": True,
                    "call": dispatch_call_summary(field_discovery_call),
                }
            }
            if field_discovery_call is not None
            else {}
        ),
        "call": dispatch_call_summary(result),
        "schema_validation": {
            "request": request_validation.as_dict(),
            "result": result_validation.as_dict() if result_validation else None,
        },
        **({key: value for key, value in native_failure_evidence(result).items() if key != "call"}
           if incomplete_media_pool else {}),
        **({"read_page": normalized["page"]} if incomplete_media_pool else {}),
        **({"next_command": normalized["next_command"]}
           if incomplete_media_pool and "next_command" in normalized else {}),
        **({"read_resource_boundary": {
                "requested_pairs_per_channel": request["business_request"]["peak_pair_count"],
                "requested_channel_mode": request["business_request"]["channel_mode"],
                "combined_native_result_limit_bytes": int(capability.execution_contract["result_limit_bytes"]),
                "native_capability_or_completion_proven": False,
                "next_step": "Review the disclosed schema and choose an explicit smaller read; original resolution, region and channel mode are preserved and never silently changed",
            }, "next_command": gateway_copy.transaction_next_command("request-schema", ["request-schema", args.api])}
           if is_peak and result.get("error_code") == "RESULT_TOO_LARGE" else {}),
        "agent_result": None if incomplete_media_pool else normalized,
    }


def gateway_history_resolver(store: TransactionStore, project_guard: Mapping[str, Any]):
    from wwise_waapi.edit_history_business import owned_history_resolver
    return owned_history_resolver(store, project_guard)


def dispatch_business_core_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one complete Core business plan without native request fields."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "core-project-object" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the Core plan binding."
        )
    contract = core_business_contract_data(
        binding.record.operation,
        detected_version,
    )
    field_types = contract["declaration"]["field_types"]
    plan: dict[str, Any] = {}

    def put_scalar(name: str, value: Any, *, accepted: set[str]) -> None:
        value_type = field_types.get(name)
        if value_type not in accepted:
            raise GatewayInputError(
                f"Core business field {name!r} is unavailable through this input form"
            )
        if name in plan:
            raise GatewayInputError(f"Core business field {name!r} was supplied twice")
        plan[name] = value

    def append_item(name: str, value: Any, *, accepted: set[str]) -> None:
        value_type = field_types.get(name)
        if value_type not in accepted:
            raise GatewayInputError(
                f"Core business collection {name!r} is unavailable through this input form"
            )
        current = plan.setdefault(name, [])
        if not isinstance(current, list):  # pragma: no cover - local invariant
            raise GatewayInputError(f"Core business field {name!r} has conflicting forms")
        current.append(value)

    for name, handle in args.role:
        value_type = field_types.get(name)
        if value_type == "bound_object_handle":
            put_scalar(name, handle, accepted={value_type})
        elif value_type == "bound_object_handle_list":
            append_item(name, handle, accepted={value_type})
        else:
            raise GatewayInputError(
                f"Core business role {name!r} is not disclosed for this operation"
            )
    for name, handle in args.type:
        put_scalar(name, handle, accepted={"bound_type_handle"})
    for name, handle in args.field:
        value_type = field_types.get(name)
        if value_type == "bound_field_handle":
            put_scalar(name, handle, accepted={value_type})
        elif value_type == "bound_field_handle_list":
            append_item(name, handle, accepted={value_type})
        else:
            raise GatewayInputError(
                f"Core business field role {name!r} is not disclosed for this operation"
            )
    for name in args.empty:
        if "empty" not in contract["declaration"]["input_forms"].get(name, {}):
            raise GatewayInputError(f"Core business collection {name!r} does not admit an empty replacement")
        if name in plan:
            raise GatewayInputError(f"Core business field {name!r} has conflicting or repeated forms")
        plan[name] = []
    for name, raw in args.value:
        value_type = field_types.get(name)
        if value_type == "boolean":
            value = _parse_business_value("boolean", raw, field=name)
        elif value_type in {"finite_number_lte_zero", "finite_number_gte_zero"}:
            value = _parse_business_value("number", raw, field=name)
        elif value_type in {"nonnegative_integer", "integer_clamped_to_assignment_count"}:
            value = _parse_business_value("integer", raw, field=name)
        elif value_type in {
            "attenuation_curve_kind",
            "attenuation_curve_source",
            "paste_list_mode",
            "platform_name",
            "wwise_object_name",
            "exact_user_io_root",
            "latest_project_history_scope",
            "owned_history_expectation_receipt",
        }:
            value = raw
        else:
            raise GatewayInputError(
                f"Core business value {name!r} is not disclosed for this operation"
            )
        put_scalar(name, value, accepted={str(value_type)})
    for name, raw in args.item:
        append_item(
            name,
            raw,
            accepted={"platform_name_list", "language_name_list"},
        )
    if args.curve_point or field_types.get("points") == "attenuation_curve_points":
        if field_types.get("points") != "attenuation_curve_points":
            raise GatewayInputError("Curve points are unavailable for this Core operation")
        points: list[dict[str, Any]] = []
        for index, (raw_x, raw_y, shape) in enumerate(args.curve_point):
            try:
                x = float(raw_x)
                y = float(raw_y)
            except ValueError as exc:
                raise GatewayInputError(
                    f"Curve point {index} requires finite numeric X and Y values"
                ) from exc
            if not math.isfinite(x) or not math.isfinite(y):
                raise GatewayInputError(
                    f"Curve point {index} requires finite numeric X and Y values"
                )
            points.append({"x": x, "y": y, "shape": shape})
        plan["points"] = points
    if args.blend_edge:
        if field_types.get("edges") != "blend_assignment_edges":
            raise GatewayInputError("Blend edges are unavailable for this Core operation")
        edges: list[dict[str, Any]] = []
        for index, (raw_edge, mode, raw_fade, shape) in enumerate(args.blend_edge):
            try:
                edge_position = float(raw_edge)
                fade_position = None if raw_fade == "none" else float(raw_fade)
            except ValueError as exc:
                raise GatewayInputError(
                    f"Blend edge {index} requires finite numeric positions"
                ) from exc
            if not math.isfinite(edge_position) or (
                fade_position is not None and not math.isfinite(fade_position)
            ):
                raise GatewayInputError(
                    f"Blend edge {index} requires finite numeric positions"
                )
            edge = {
                "edge_position": edge_position,
                "fade_mode": mode,
                "shape": shape,
            }
            if fade_position is not None:
                edge["fade_position"] = fade_position
            edges.append(edge)
        plan["edges"] = edges

    from wwise_waapi.edit_history_contracts import HISTORY_VERSIONS
    if binding.record.operation in HISTORY_VERSIONS:
        from wwise_waapi.edit_history_business import capture_history_binding, history_draft_reference
        if set(plan) not in ({"history_scope"}, {"history_scope", "expectation_receipt"}) or plan["history_scope"] != "latest_project_history":
            raise GatewayInputError("History requires explicit latest_project_history scope and an optional owned expectation receipt")
        current_guard = build_project_guard(endpoint=common["endpoint"], version=detected_version,
            live_info=live_info, project=binding.project)
        try:
            history = capture_history_binding(binding.record.operation, TransactionStore(binding.state_dir),
                plan.pop("expectation_receipt", None), current_guard=current_guard)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        plan["history_binding"] = history_draft_reference(history, store=TransactionStore(binding.state_dir), context=session.context)

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({"core_plan": plan})
        adapter.materialize(candidate, history_state_dir=binding.state_dir)
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def dispatch_business_project_setting_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one complete project-setting plan without native request fields."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "project-setting-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the project-setting binding."
        )
    contract = project_setting_business_contract_data(
        binding.record.operation,
        detected_version,
    )
    field_types = contract["declaration"]["field_types"]
    plan: dict[str, Any] = {}
    supplied = {
        "sound_handle": args.sound_handle,
        "source_handle": args.source_handle,
        "game_parameter_handle": args.game_parameter_handle,
        "minimum": args.minimum,
        "maximum": args.maximum,
        "curve_update_outcome": args.curve_update_outcome,
        "platform_name": args.platform_name,
    }
    for name, raw in supplied.items():
        if raw is None:
            continue
        value_type = field_types.get(name)
        if value_type in {
            "bound_sound_handle",
            "bound_audio_file_source_handle",
            "bound_sound_source_handle",
            "bound_game_parameter_handle",
        }:
            value: Any = raw
        elif value_type == "finite_number":
            try:
                value = float(raw)
            except ValueError as exc:
                raise GatewayInputError(
                    f"Project-setting field {name!r} requires one finite number"
                ) from exc
            if not math.isfinite(value):
                raise GatewayInputError(
                    f"Project-setting field {name!r} requires one finite number"
                )
        elif value_type in {"platform_name", "range_curve_update_outcome"}:
            value = raw
        else:
            raise GatewayInputError(
                f"Project-setting field {name!r} is not disclosed for this operation"
            )
        plan[name] = value

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({"project_setting_plan": plan})
        adapter.materialize(candidate)
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def dispatch_business_runtime_control_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one complete runtime control outcome without native fields."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if (
        pending.operation == "ak.wwise.core.remote.connect"
        or runtime_transport_requires_authoring(pending.operation, detected_version)
    ) and live_info.get("isCommandLine") is not False:
        return runtime_authoring_host_required_payload(
            api=pending.operation,
            command=args.command,
            live_info=live_info,
            common=common,
        )

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "runtime-control-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the runtime-control binding."
        )
    contract = adapter.contract(detected_version)
    field_types = contract["declaration"]["field_types"]
    supplied = {
        "cursor_move": args.cursor_move,
        "cursor_target_ms": args.cursor_target_ms,
        "capture_data_changes": [] if args.capture_data_empty else args.capture_data or None,
        "message": args.message,
        "log_channel": args.log_channel,
        "severity": args.severity,
        "remote_host": args.remote_host,
        "application_name": args.application_name,
        "command_port": args.command_port,
        "notification_port": args.notification_port,
        "target_handle": args.target_handle,
        "game_object_id": args.game_object_id,
        "transport_handle": args.transport_handle,
        "audition_action": args.audition_action,
        "transport_scope": args.transport_scope,
        "audition_media": args.audition_media,
        "meter_object_handle": args.meter_object_handle,
        "capture_output_directory": args.capture_output_directory,
        "capture_name": args.capture_name,
    }
    plan = {
        name: value
        for name, value in supplied.items()
        if value is not None and name in field_types
    }
    undisclosed = [
        name
        for name, value in supplied.items()
        if value is not None and name not in field_types
    ]
    if undisclosed:
        raise GatewayInputError(
            "Runtime-control fields are not disclosed for this operation: "
            + ", ".join(sorted(undisclosed))
        )
    transport_record = None
    requires_transport_binding = (
        binding.record.operation == TRANSPORT_DESTROY_URI
        or (
            binding.record.operation == TRANSPORT_EXECUTE_ACTION_URI
            and plan.get("transport_scope") == "one-transport"
        )
    )
    if "transport_handle" in plan and requires_transport_binding:
        context = _runtime_transport_context_from_live(
            endpoint=common["endpoint"],
            project=binding.project,
            detected_version=detected_version,
            live_info=live_info,
        )
        try:
            transport_record = RuntimeTransportHandleStore(
                binding.state_dir
            ).resolve(
                plan["transport_handle"],
                context=context,
            )
        except RuntimeTransportHandleError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details=exc.details,
                error_code=exc.error_code,
            ) from exc
    candidate_settings = {
        "runtime_control_plan": plan,
        **(
            {"runtime_transport_binding": transport_record.binding_dict()}
            if transport_record is not None
            else {}
        ),
    }
    candidate = session.with_settings(candidate_settings)
    materialized = adapter.materialize(candidate)
    arguments = materialized.get("arguments")
    native_args = arguments.get("args") if isinstance(arguments, Mapping) else None
    transport_id = (
        native_args.get("transport") if isinstance(native_args, Mapping) else None
    )
    transport_binding_call = None
    if transport_id is not None:
        transport_rows = binding.read_call(
            "ak.wwise.core.transport.getList",
            {},
            {},
        ).get("list")
        matches = (
            [
                row
                for row in transport_rows
                if isinstance(row, Mapping) and row.get("transport") == transport_id
            ]
            if isinstance(transport_rows, list)
            else []
        )
        if (
            not isinstance(transport_rows, list)
            or any(not isinstance(row, Mapping) for row in transport_rows)
            or len(matches) != 1
        ):
            raise GatewayResultShapeError(
                "Transport handle does not resolve to exactly one live transport.",
                details={
                    "transport_handle": plan.get("transport_handle"),
                    "match_count": len(matches),
                },
                error_code="TRANSPORT_HANDLE_NOT_LIVE",
            )
        if transport_record is not None:
            try:
                RuntimeTransportHandleStore.validate_live_row(
                    transport_record,
                    matches[0],
                )
            except RuntimeTransportHandleError as exc:
                raise GatewayResultShapeError(
                    str(exc),
                    details=exc.details,
                    error_code=exc.error_code,
                ) from exc
        transport_binding_call = {
            "transport_handle": plan.get("transport_handle"),
            "live_match": True,
        }

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(candidate_settings)
        adapter.materialize(candidate)
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
            **(
                {"transport_binding": transport_binding_call}
                if transport_binding_call is not None
                else {}
            ),
        }
    )
    return payload


def dispatch_business_soundengine_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one complete SoundEngine outcome without native request fields."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if (
        adapter.family != "soundengine-control-business"
        or not adapter.accepts_update_command(args.command)
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the SoundEngine binding."
        )
    contract = soundengine_control_business_contract_data(
        binding.record.operation,
        detected_version,
    )
    field_types = contract["declaration"]["field_types"]
    supplied = {
        "monitor_message": args.monitor_message,
        "game_object_name": args.game_object_name,
        "all_game_objects": args.all_game_objects,
        "game_object_handle": args.game_object_handle,
        "event_handle": args.event_handle,
        "action": args.action,
        "playing_handle": args.playing_handle,
        "fade_duration_ms": args.fade_duration_ms,
        "fade_curve": args.fade_curve,
        "position_ms": args.position_ms,
        "position_percent": args.position_percent,
        "nearest_marker": args.nearest_marker,
        "state_group_handle": args.state_group_handle,
        "state_handle": args.state_handle,
        "switch_group_handle": args.switch_group_handle,
        "switch_handle": args.switch_handle,
        "trigger_handle": args.trigger_handle,
        "game_parameter_handle": args.game_parameter_handle,
        "value": args.value,
        "global_scope": args.global_scope,
        "sound_bank_handle": args.sound_bank_handle,
        "emitter_handle": args.emitter_handle,
        "obstruction_percent": args.obstruction_percent,
        "occlusion_percent": args.occlusion_percent,
        "attenuation_scale_percent": args.attenuation_scale_percent,
        "volume_db": args.volume_db,
        "volume_percent": args.volume_percent,
        "all_listeners": args.all_listeners,
        "clear_listeners": args.clear_listeners,
        "multi_position_mode": args.multi_position_mode,
        "clear_positions": args.clear_positions,
        "spatialization": args.spatialization,
        "channel_layout": args.channel_layout,
        "channel_layout_kind": args.channel_layout_kind,
        "channel_speakers": args.channel_speaker,
        "channel_count": args.channel_count,
        "speaker_offsets_db": args.speaker_offset_db,
        "channel_offsets_db": args.channel_offset_db,
        "aux_sends": args.aux_send,
        "aux_sends_all_listeners": args.aux_send_all_listeners,
        "clear_aux_sends": args.clear_aux_sends,
    }
    if args.listener_handle is not None:
        if "listener_handles" in field_types:
            supplied["listener_handles"] = args.listener_handle
        else:
            supplied["listener_handle"] = (
                args.listener_handle[0]
                if len(args.listener_handle) == 1
                else args.listener_handle
            )
    if args.position_frame is not None:
        if "position_frames" in field_types:
            supplied["position_frames"] = args.position_frame
        else:
            supplied["position_frame"] = (
                args.position_frame[0]
                if len(args.position_frame) == 1
                else args.position_frame
            )
    plan = {
        name: value
        for name, value in supplied.items()
        if value is not None and name in field_types
    }
    undisclosed = [
        name
        for name, value in supplied.items()
        if value is not None and name not in field_types
    ]
    if undisclosed:
        raise GatewayInputError(
            "SoundEngine fields are not disclosed for this operation: "
            + ", ".join(sorted(undisclosed))
        )

    game_object_record = None
    if "game_object_handle" in plan:
        game_object_record = RuntimeGameObjectHandleStore(binding.state_dir).resolve(
            plan["game_object_handle"],
            context=_runtime_game_object_context_from_live(
                endpoint=common["endpoint"],
                project=binding.project,
                detected_version=detected_version,
                live_info=live_info,
            ),
        )
    playing_record = None
    if "playing_handle" in plan:
        playing_record = RuntimePlayingHandleStore(binding.state_dir).resolve(
            plan["playing_handle"],
            context=_runtime_game_object_context_from_live(
                endpoint=common["endpoint"],
                project=binding.project,
                detected_version=detected_version,
                live_info=live_info,
            ),
        )
    runtime_context = _runtime_game_object_context_from_live(
        endpoint=common["endpoint"],
        project=binding.project,
        detected_version=detected_version,
        live_info=live_info,
    )
    runtime_game_object_records = {}
    runtime_handle_values: list[str] = []
    for field in ("emitter_handle", "listener_handle"):
        value = plan.get(field)
        if isinstance(value, str):
            runtime_handle_values.append(value)
    listener_handles = plan.get("listener_handles")
    if isinstance(listener_handles, list):
        runtime_handle_values.extend(listener_handles)
    aux_sends = plan.get("aux_sends")
    if isinstance(aux_sends, list):
        runtime_handle_values.extend(
            row[0]
            for row in aux_sends
            if isinstance(row, list) and len(row) == 3 and isinstance(row[0], str)
        )
    for handle in dict.fromkeys(runtime_handle_values):
        record = RuntimeGameObjectHandleStore(binding.state_dir).resolve(
            handle,
            context=runtime_context,
        )
        runtime_game_object_records[handle] = record.as_dict()

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(
            {
                "soundengine_plan": plan,
                **(
                    {"runtime_game_object_binding": game_object_record.as_dict()}
                    if game_object_record is not None
                    else {}
                ),
                **(
                    {"runtime_playing_binding": playing_record.as_dict()}
                    if playing_record is not None
                    else {}
                ),
                **(
                    {"runtime_game_object_bindings": runtime_game_object_records}
                    if runtime_game_object_records
                    else {}
                ),
            }
        )
        adapter.materialize(candidate)
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def _source_control_roots_from_project(
    project: Mapping[str, Any],
) -> dict[str, str]:
    directories = project.get("directories")
    if not isinstance(directories, Mapping):
        raise GatewayResultShapeError(
            "Live project information lacks source-control directory roots.",
            details={"reason": "directory_map_missing", "required_fields": ["directories.root", "directories.originals"],
                "actual_directories_type": type(directories).__name__, "operation_dispatched": False},
            error_code="SOURCE_CONTROL_ROOTS_UNAVAILABLE",
        )
    project_root = directories.get("root")
    originals_root = directories.get("originals")
    if not all(
        isinstance(value, str) and bool(value)
        for value in (project_root, originals_root)
    ):
        raise GatewayResultShapeError(
            "Live project information contains invalid source-control roots.",
            details={"reason": "directory_roots_invalid", "required_fields": ["directories.root", "directories.originals"],
                "invalid_fields": ["directories." + key for key, value in (("root", project_root), ("originals", originals_root))
                    if not isinstance(value, str) or not value], "operation_dispatched": False},
            error_code="SOURCE_CONTROL_ROOTS_UNAVAILABLE",
        )
    return {
        "project": str(project_root),
        "originals": str(originals_root),
    }


def dispatch_business_source_control_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one closed external source-control plan and sealed live roots."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "source-control-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the source-control binding."
        )
    try:
        plan = source_control_plan_from_namespace(
            args,
            operation=binding.record.operation,
        )
    except SourceControlBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc
    if binding.record.operation == SOURCE_CONTROL_SET_PROVIDER_URI:
        from wwise_waapi.source_control_profiles import capture_profile
        resolution = load_gateway_config(env)
        configured = resolution.config.source_control_profile
        plan = {"provider_profile_binding": capture_profile(config_file=resolution.external_path,
            profile_file=Path(configured) if configured is not None else None,
            state_root=binding.store.state_dir, project_root=Path(binding.project["path"]).parent)}
    if plan.get("object_files"):
        from wwise_waapi.source_control_object_files import capture_object_file_binding
        try:
            plan["object_file_binding"] = capture_object_file_binding(binding.record.operation, session,
                plan.pop("object_files"), read=binding.read_call)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    if plan.get("object_moves"):
        from wwise_waapi.source_control_object_moves import capture_move_inputs
        try:
            plan["object_move_inputs"] = capture_move_inputs(binding.record.operation, session,
                plan.pop("object_moves"), read=binding.read_call)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    roots = _source_control_roots_from_project(binding.project)

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(
            {
                "source_control_roots": roots,
                "source_control_plan": plan,
            }
        )
        adapter.materialize(candidate)
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def dispatch_business_model_plan(args: argparse.Namespace, *, env: Mapping[str, str], connection: GatewayConnection,
    detected_version: str, live_info: Mapping[str, Any], dispatcher: WwiseDispatcher, common: Mapping[str, Any]) -> dict[str, Any]:
    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(args.draft_id, task_authority=args.task_authority)
    if pending.operation not in MODEL_OPERATIONS:
        raise GatewayInputError('This Draft does not expose an Authoring resource plan')
    boundary = live_authoring_api_boundary(pending.operation, command=args.command, live_info=live_info, common=common)
    if boundary is not None:
        return boundary
    binding = _open_business_binding(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher)
    plan = validate_model_plan(pending.operation, detected_version,
        parse_json_object(args.plan, '--plan', max_document_bytes=256 * 1024))
    context = authoring_resource_context(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher)
    resource_store = AuthoringResourceStore(state_dir)
    resources = {field: resource_store.resolve(plan[field], context=context, kind=kind)
        for field, kind in model_resource_roles(pending.operation).items()}
    if pending.operation == 'ak.wwise.ui.model.registerWafm':
        resources['registration_name'] = 'Gateway_' + secrets.token_hex(16)
        if plan.get('registration_medium', 'inline') == 'file':
            from wwise_waapi.authoring_wafm import compile_template_registration
            from wwise_waapi.operation_import import regular_file_proof
            from wwise_waapi.transactions import _atomic_write_json
            if not is_loopback_waapi_host(connection.host):
                raise GatewayInputError('Gateway-owned WAFM data files require a local Authoring host')
            artifact_root = resource_store.root / 'wafm-artifacts'
            if artifact_root.exists() and (path_is_link_or_reparse(artifact_root) or not artifact_root.is_dir()):
                raise GatewayInputError('Owned WAFM artifact directory is not a plain directory')
            artifact_root.mkdir(mode=0o700, exist_ok=True)
            document = compile_template_registration(plan, version=detected_version, namespace=resources['registration_name'])
            artifact_path = artifact_root / (resources['registration_name'] + '.wafm')
            _atomic_write_json(artifact_path, document)
            resources['wafm_file'] = regular_file_proof(artifact_path, field='owned_wafm_file')
    if pending.operation == 'ak.wwise.ui.window.close':
        resource_store.require_no_children(plan['window'], context=context)
    descriptor = {'operation': pending.operation, 'context': context, 'plan': plan, 'resources': resources}
    descriptor['sha256'] = canonical_sha256(descriptor)
    adapter = business_adapter(pending.operation)
    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({'authoring_model_plan': plan, 'authoring_model_binding': descriptor})
        adapter.materialize(candidate)
        return candidate
    record = binding.store.apply_business_update(args.draft_id, task_authority=args.task_authority,
        expected_revision=args.expected_revision, schema_digest=operation_draft_schema_digest(pending.operation, detected_version),
        composer_digest=operation_composer_digest(pending.operation, detected_version), context=binding.context,
        update=update, event_type='settings.revised')
    return operation_draft_payload(args.command, record, offline=False, state_dir=args.state_dir, task_authority=args.task_authority)


def dispatch_business_layout_plan(args: argparse.Namespace, *, env: Mapping[str, str],
    connection: GatewayConnection, detected_version: str, live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher, common: Mapping[str, Any]) -> dict[str, Any]:
    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(args.draft_id, task_authority=args.task_authority)
    if pending.operation not in LAYOUT_MUTATION_URIS:
        raise GatewayInputError('This Draft does not expose a layout business plan')
    boundary = live_authoring_api_boundary(pending.operation, command=args.command, live_info=live_info, common=common)
    if boundary is not None:
        return boundary
    binding = _open_business_binding(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher)
    adapter = business_adapter(binding.record.operation)
    context = layout_identity_context(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher, project=binding.project)
    layout_observations: dict[tuple[str, str], Any] = {}
    identity = resolve_layout_identity(args.layout_handle, role='layout', context=context, args=args,
        env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
    plan = {'layout_handle': args.layout_handle}
    reset_request = None
    if pending.operation == LAYOUT_RESET_URI:
        selected = []
        if len(args.reset_layout_handle) > 32:
            raise GatewayInputError('Reset selection exceeds the disclosed 32-handle Gateway resource ceiling')
        for handle in args.reset_layout_handle:
            record = resolve_layout_identity(handle, role='layout', context=context, args=args,
                env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
            selected.append(layout_binding_descriptor(record))
        reset_request = {'scope': args.reset_scope, 'layouts': selected}
        plan.update(reset_scope=args.reset_scope, reset_layout_handles=list(args.reset_layout_handle))
    elif args.reset_scope is not None or args.reset_layout_handle:
        raise GatewayInputError('Reset selection choices belong only to reset-layouts')
    if pending.operation == LAYOUT_SET_URI:
        plan['new_layout_name'] = args.new_layout_name
    elif args.new_layout_name is not None:
        raise GatewayInputError('--new-layout-name belongs only to temporary layout registration')
    blueprint = None
    if args.blueprint is not None:
        if pending.operation != LAYOUT_SET_URI:
            raise GatewayInputError('Nested blueprint belongs only to temporary layout registration')
        blueprint = validate_blueprint(parse_json_object(args.blueprint, '--blueprint', max_document_bytes=256 * 1024))
        plan['blueprint'] = blueprint
    view_request = None
    if pending.operation == LAYOUT_GET_OR_CREATE_URI:
        view_request = {'view_type': args.view_type}
        for field in ('initial_x', 'initial_y'):
            if getattr(args, field) is not None:
                view_request[field] = getattr(args, field)
        plan.update(view_request)
    elif args.view_type is not None or args.initial_x is not None or args.initial_y is not None:
        raise GatewayInputError('View type and initial coordinates belong only to get-or-create-view')
    view_identity = None
    if pending.operation in {LAYOUT_CLOSE_URI, LAYOUT_UNDOCK_URI, LAYOUT_DOCK_URI}:
        view_identity = resolve_layout_identity(args.view_handle, role='view', context=context, args=args,
            env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
        if view_identity['layout_name'] != identity['layout_name']:
            raise GatewayInputError('View and layout handles must identify the same layout')
        plan['view_handle'] = args.view_handle
    elif args.view_handle is not None:
        raise GatewayInputError('--view-handle belongs only to a scoped view mutation')
    position_request = None
    if pending.operation == LAYOUT_UNDOCK_URI:
        position_request = {field: getattr(args, field) for field in ('position_x', 'position_y') if getattr(args, field) is not None}
        plan.update(position_request)
    elif args.position_x is not None or args.position_y is not None:
        raise GatewayInputError('Floating positions belong only to the undock-view plan')
    target_identity = None
    dock_request = None
    if pending.operation == LAYOUT_DOCK_URI:
        target_identity = resolve_layout_identity(args.target_element_handle, role='element', context=context, args=args,
            env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
        dock_request = {'dock_side': args.dock_side}
        plan.update(target_element_handle=args.target_element_handle, **dock_request)
    elif args.target_element_handle is not None or args.dock_side is not None:
        raise GatewayInputError('Target element and docking side belong only to dock-view')
    splitter_identity = None
    splitter_request = None
    if pending.operation == LAYOUT_SPLITTER_URI:
        splitter_identity = resolve_layout_identity(args.splitter_handle, role='element', context=context, args=args,
            env=env, connection=connection, version=detected_version, dispatcher=dispatcher, observations=layout_observations)
        splitter_request = {'pixel_delta': args.pixel_delta}
        plan.update(splitter_handle=args.splitter_handle, **splitter_request)
    elif args.splitter_handle is not None or args.pixel_delta is not None:
        raise GatewayInputError('Splitter identity and pixel displacement belong only to move-splitter')
    settings = {'authoring_layout_plan': plan,
                'authoring_layout_binding': layout_binding_descriptor(identity,
                    registration_name=args.new_layout_name if pending.operation == LAYOUT_SET_URI else None,
                    view_request=view_request, view_identity=view_identity, position_request=position_request,
                    target_identity=target_identity, dock_request=dock_request,
                    splitter_identity=splitter_identity, splitter_request=splitter_request, blueprint=blueprint,
                    reset_request=reset_request)}
    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(settings)
        materialized = adapter.materialize(candidate)
        layout_blueprint_terminal_budget(materialized)
        return candidate
    record = binding.store.apply_business_update(args.draft_id, task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(binding.record.operation, detected_version),
        composer_digest=operation_composer_digest(binding.record.operation, detected_version),
        context=binding.context, update=update, event_type='settings.revised')
    return operation_draft_payload(args.command, record, offline=False, state_dir=args.state_dir,
        task_authority=args.task_authority)


def read_layout_observation(subject: str, native_args: Mapping[str, Any], *,
    dispatcher: WwiseDispatcher, connection: GatewayConnection, version: str) -> Any:
    result = gateway_dispatch.dispatch(dispatcher, LAYOUT_READS[subject], connection=connection, version=version,
        args=native_args, options={}, operation_timeout=10, result_limit_bytes=MAX_LAYOUT_RESULT_BYTES)
    if not result.get('ok'):
        raise GatewayResultShapeError('Bounded layout identity observation failed',
            error_code='LAYOUT_IDENTITY_READ_FAILED', details={'call': dispatch_call_summary(result)})
    raw = result.get('result')
    try:
        validate_layout_read_result(subject, raw)
    except ValueError as exc:
        raise GatewayResultShapeError(str(exc), error_code='INVALID_LAYOUT_READ_RESULT',
            details={'native_observation': raw, 'business_arrangement_verified': False}) from exc
    return raw


def layout_identity_context(args: argparse.Namespace, *, env: Mapping[str, str],
    connection: GatewayConnection, detected_version: str, live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher, project: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if project is None:
        project, _ = current_project(dispatcher, connection=connection, version=detected_version)
    try:
        from wwise_waapi.authoring_layout import PINNED_SHA256
        identity = MetadataSessionIdentity.from_live_context(endpoint=connection.url,
            live_info=live_info, project=project, resource_digest=PINNED_SHA256[detected_version])
    except ValueError as exc:
        raise GatewayInputError('Layout identities require exact live session/process/build/project facts: ' + str(exc)) from exc
    return {'session': identity.as_dict(), 'configuration': selected_connection_binding(env),
            'project_path': project['path']}


def resolve_layout_identity(handle: str, *, role: str, context: Mapping[str, Any],
    args: argparse.Namespace, env: Mapping[str, str], connection: GatewayConnection,
    version: str, dispatcher: WwiseDispatcher,
    observations: dict[tuple[str, str], Any] | None = None) -> dict[str, Any]:
    try:
        record = LayoutHandleStore(resolve_transaction_state_directory(args, env=env)).resolve(
            handle, context=context, role=role)
        subject = 'instances' if role == 'view' else 'contents'
        name = record['layout_name']
        if observations is None:
            observations = {}
        key = (subject, name)
        if key not in observations:
            observations[key] = read_layout_observation(subject, {'name': name}, dispatcher=dispatcher,
                connection=connection, version=version)
        raw = observations[key]
        if role == 'layout':
            found = raw == record['observation']
        else:
            elements, views = layout_identity_rows(raw if role == 'element' else {},
                raw if role == 'view' else {'viewInstances': []})
            found = any(row['native_id'] == record['native_id'] and row['observation'] == record['observation']
                for row in (views if role == 'view' else elements))
        if not found:
            raise LayoutHandleError('Layout identity is stale or changed; inspect the layout again')
        return record
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc


def dispatch_command(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    stream_sink: Callable[[Mapping[str, Any]], None] | None = None,
) -> dict[str, Any]:
    common = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "command": args.command,
        "endpoint": {"host": connection.host, "port": connection.port, "url": connection.url},
        "detected_version": detected_version,
        "is_command_line": bool(live_info.get("isCommandLine")),
    }
    if args.command == 'authoring-resource':
        resource_store = AuthoringResourceStore(resolve_transaction_state_directory(args, env=env))
        with resource_store.lease():
            transaction_store = resolve_transaction_store(args, env=env)
            snapshot = transaction_store.load_snapshot(args.transaction_id)
            request = snapshot.preview.artifact['request']
            operation = request.get('arguments', {}).get('api')
            if operation not in MODEL_OPERATIONS:
                raise GatewayInputError('This transaction owns no Authoring creation resource')
            boundary = live_authoring_api_boundary(operation, command=args.command, live_info=live_info, common=common)
            if boundary is not None: return boundary
            events = [event for event in transaction_store.read_events(args.transaction_id) if event.get('event_type') == 'execution_completed']
            if len(events) != 1:
                raise GatewayInputError('Resource recovery requires exactly one sealed successful native execution; never repeat creation')
            execution = events[0].get('details', {}).get('dispatch_result', {})
            context = authoring_resource_context(args, env=env, connection=connection,
                detected_version=detected_version, live_info=live_info, dispatcher=dispatcher)
            result = creation_resource_receipt(request, execution, transaction_id=args.transaction_id, context=context, store=resource_store)
            return {'ok': True, 'status': 'owned_identity_recovered', **common,
                'transaction_id': args.transaction_id, 'executed': False, 'verified': False, 'agent_result': result}
    if args.command == "draft-declare-model-plan":
        return dispatch_business_model_plan(args, env=env, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common)
    if args.command == "draft-declare-layout-plan":
        return dispatch_business_layout_plan(args, env=env, connection=connection,
            detected_version=detected_version, live_info=live_info, dispatcher=dispatcher, common=common)
    if args.command == "layout-inspect":
        boundary = live_authoring_api_boundary(LAYOUT_READS['contents'], command=args.command, live_info=live_info, common=common)
        if boundary is not None:
            return boundary
        if detected_version not in LAYOUT_VERSIONS:
            return unreflected_interface_payload(LAYOUT_READS['contents'], detected_version, command=args.command, common=common)
        context = layout_identity_context(args, env=env, connection=connection,
            detected_version=detected_version, live_info=live_info, dispatcher=dispatcher)
        layout = read_layout_observation('contents', {'name': args.layout_name}, dispatcher=dispatcher,
            connection=connection, version=detected_version)
        instances = read_layout_observation('instances', {'name': args.layout_name}, dispatcher=dispatcher,
            connection=connection, version=detected_version)
        workspace = layout.get('Layout')
        if not isinstance(workspace, Mapping) or not isinstance(workspace.get('Name'), str):
            raise GatewayInputError('Layout contents are unavailable; no identity handles issued')
        # The lookup name selects getLayout; serialized Layout.Name is a separate
        # workspace name (the matching SDK documents divergent values). Retain
        # that exact observed document in the capability, without equating names.
        try:
            elements, views = layout_identity_rows(layout, instances)
            store = LayoutHandleStore(resolve_transaction_state_directory(args, env=env))
            layout_handle = store.issue(context=context, layout_name=args.layout_name, role='layout',
                native_id=args.layout_name, observation=layout)
            def issue(rows: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
                return [{'handle': store.issue(context=context, layout_name=args.layout_name, role=role,
                    native_id=row['native_id'], observation=row['observation']), 'kind': row['kind'],
                    **({'location': row['location'], 'name': row['observation'].get('Name')} if role == 'element'
                       else {'display_name': row['observation'].get('viewDisplayName'),
                             'docked': row['observation'].get('viewIsDocked')})}
                    for row in rows]
            element_handles, view_handles = issue(elements, 'element'), issue(views, 'view')
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        projection = {'layout_name': args.layout_name, 'workspace_name': workspace['Name'],
                      'layout_handle': layout_handle,
                      'elements': element_handles, 'views': view_handles}
        return {**common, 'ok': True, 'status': 'ok', 'complete': True, 'truncated': False,
                **projection, 'identity_lifetime_seconds': 900, 'agent_result': projection}
    if args.command == "layout-read":
        api = LAYOUT_READS[args.subject]
        boundary = live_authoring_api_boundary(
            api, command=args.command, live_info=live_info, common=common,
        )
        if boundary is not None:
            return boundary
        if detected_version not in LAYOUT_VERSIONS:
            return unreflected_interface_payload(api, detected_version, command=args.command, common=common)
        capability = live_capability(detected_version, api, live_info=live_info)
        if capability.execution_contract.get("route") != "bounded_call" or args.command not in capability.gateway_commands:
            raise GatewayInputError("Layout read is not bound to its packaged closed route")
        native_id = None
        if args.subject in {'rectangle', 'frontend'}:
            context = layout_identity_context(args, env=env, connection=connection,
                detected_version=detected_version, live_info=live_info, dispatcher=dispatcher)
            role = 'element' if args.subject == 'rectangle' else 'view'
            handle = args.element_handle if role == 'element' else args.view_handle
            record = resolve_layout_identity(handle, role=role, context=context, args=args, env=env,
                connection=connection, version=detected_version, dispatcher=dispatcher)
            native_id = record['native_id']
        native_args = layout_read_arguments(args.subject, args.layout_name, native_id)
        result = gateway_dispatch.dispatch(
            dispatcher, api, connection=connection, version=detected_version,
            args=native_args, options={}, operation_timeout=10,
            result_limit_bytes=MAX_LAYOUT_RESULT_BYTES,
        )
        if not result.get("ok"):
            return {**common, "ok": False, "status": "error", "api_attempted": api,
                    "call": dispatch_call_summary(result)}
        raw = result.get("result")
        try:
            observation = validate_layout_read_result(args.subject, raw)
        except ValueError as exc:
            raise GatewayResultShapeError(str(exc), error_code="INVALID_LAYOUT_READ_RESULT",
                details={"api": api, "call": dispatch_call_summary(result),
                         "native_observation": raw, "business_arrangement_verified": False}) from exc
        return {**common, "ok": True, "status": "ok", "api_attempted": api,
                "complete": True, "truncated": False, "result": raw,
                "observation": observation, "call": dispatch_call_summary(result),
                "agent_result": raw}
    if args.command == "core-call":
        return dispatch_core_business_read(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-core-plan":
        return dispatch_business_core_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-project-setting-plan":
        return dispatch_business_project_setting_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-runtime-control-plan":
        return dispatch_business_runtime_control_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-soundengine-plan":
        return dispatch_business_soundengine_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-source-control-plan":
        return dispatch_business_source_control_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "continue-voice-source":
        return dispatch_voice_source_continuation(args, env=env, connection=connection,
            detected_version=detected_version, live_info=live_info, dispatcher=dispatcher, common=common)
    if args.command == 'continue-source-copy-proof':
        return dispatch_source_copy_proof(args, env=env, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common)
    if args.command == "draft-check":
        # One domain continuation; native writes still use ordinary Previews.
        return dispatch_operation_draft_check(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-bind-switch-child-context":
        return dispatch_switch_child_context_binding(args, env=env, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common)
    if args.command == "draft-bind-object":
        return dispatch_business_object_binding(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-soundbank-plan":
        return dispatch_business_soundbank_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-artifact-plan":
        return dispatch_business_exact_artifact_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-cli-console-plan":
        return dispatch_business_cli_console_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-host-plan":
        return dispatch_business_host_ui_debug_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command in {"draft-declare-ui-plan", "draft-add-ui-command"}:
        return dispatch_business_authoring_ui_update(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-debug-intent":
        return dispatch_business_debug_intent(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-undo-plan":
        return dispatch_business_compound_undo_plan(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-discover-fields":
        return dispatch_business_field_discovery(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-existing-batch":
        return dispatch_business_existing_batch(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-discover-types":
        return dispatch_business_type_discovery(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "preview-from-draft":
        return dispatch_operation_draft_preview(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "waapi-schema":
        api = "ak.wwise.waapi.getSchema"
        try:
            capability = live_capability(
                detected_version,
                api,
                live_info=live_info,
            )
        except CapabilityNotFoundError:
            return unreflected_interface_payload(
                api,
                detected_version,
                command=args.command,
                common=common,
            )
        if (
            capability.execution_contract.get("route") != "bounded_call"
            or args.command not in capability.gateway_commands
        ):
            raise GatewayInputError(
                f"{api} is not bound to the packaged {args.command} route in "
                f"Wwise {detected_version}"
            )
        try:
            schema_args = materialize_waapi_schema_read_args(
                detected_version,
                target_uri=args.target_uri,
                include_examples=args.include_examples,
            )
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
        request_validation = validate_semantic_payload(
            api,
            schema_args,
            {},
            version=detected_version,
        )
        result = gateway_dispatch.dispatch(
            dispatcher,
            api,
            connection=connection,
            version=detected_version,
            args=schema_args,
            options={},
        )
        if not result.get("ok"):
            return {
                "ok": False,
                "status": "error",
                **common,
                "api_attempted": api,
                "schema_target": args.target_uri,
                "call": dispatch_call_summary(result),
                "schema_validation": {
                    "request": request_validation.as_dict(),
                    "result": None,
                },
            }
        raw_result = strict_call_result_mapping(
            result,
            command="waapi-schema",
            error_code="INVALID_SCHEMA_RESULT",
        )
        result_validation = validate_semantic_result(
            api,
            raw_result,
            version=detected_version,
        )
        return {
            "ok": True,
            "status": "ok",
            **common,
            "api_attempted": api,
            "schema_target": args.target_uri,
            "reflection_context": status_wwise_summary(live_info),
            "semantic_preview": {
                "uri": api,
                "business_request": {
                    "target_uri": args.target_uri,
                    **(
                        {"include_examples": args.include_examples}
                        if args.include_examples is not None
                        else {}
                    ),
                },
                "native_request_fields": "gateway_owned",
            },
            "call": dispatch_call_summary(result),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": result_validation.as_dict(),
            },
            "agent_result": raw_result,
        }
    if args.command == "status":
        info = gateway_dispatch.dispatch(
            dispatcher,
            GET_INFO_URI,
            connection=connection,
            version=detected_version,
        )
        info_payload = (
            require_status_info(
                strict_call_result_mapping(
                    info,
                    command="status getInfo",
                    error_code="INVALID_STATUS_RESULT",
                ),
                expected_version=detected_version,
            )
            if info.get("ok")
            else None
        )
        if detected_version == "2021.1":
            project_call = gateway_dispatch.dispatch(
                dispatcher,
                OBJECT_GET_URI,
                connection=connection,
                version=detected_version,
                args={"waql": "from type Project take 1"},
                options={"return": ["id", "name", "type", "path"]},
            )
            project_rows = (
                strict_object_get_rows(
                    project_call,
                    command="status project",
                    maximum_rows=1,
                    error_code="INVALID_STATUS_RESULT",
                )
                if project_call.get("ok")
                else []
            )
            project = (
                require_single_result_row(
                    project_rows,
                    command="status project",
                    error_code="INVALID_STATUS_RESULT",
                )
                if project_call.get("ok")
                else None
            )
        else:
            project_call = gateway_dispatch.dispatch(
                dispatcher,
                GET_PROJECT_INFO_URI,
                connection=connection,
                version=detected_version,
            )
            project = (
                strict_call_result_mapping(
                    project_call,
                    command="status getProjectInfo",
                    error_code="INVALID_STATUS_RESULT",
                )
                if project_call.get("ok")
                else None
            )
        if project is not None:
            project = require_project_identity(
                project,
                command="status project",
                error_code="INVALID_STATUS_RESULT",
            )
        ok = bool(info.get("ok") and project_call.get("ok") and project is not None)
        payload = {
            "ok": ok,
            "status": "ok" if ok else "error",
            **common,
            "calls": [dispatch_call_summary(info), dispatch_call_summary(project_call)],
            "wwise": status_wwise_summary(info_payload),
            "project": status_project_summary(project),
        }
        if args.detail and ok:
            project_api = OBJECT_GET_URI if detected_version == "2021.1" else GET_PROJECT_INFO_URI
            payload["schema_validation"] = {
                "wwise": validate_resolved_semantic_result(
                    GET_INFO_URI, info_payload, version=detected_version,
                ).as_dict(),
                "project": validate_resolved_semantic_result(
                    project_api, project_call["result"], version=detected_version,
                ).as_dict(),
            }
            payload["agent_result"] = {
                "wwise": info_payload,
                "project": project,
                "project_source": {
                    "api": project_api,
                    "get_project_info": "not_reflected" if detected_version == "2021.1" else "available",
                },
            }
        return payload
    if args.command == "project-default-work-units":
        if detected_version == "2021.1":
            projection = normalize_project_default_work_units_result(
                version=detected_version,
                result=None,
            )
            return {
                "ok": True,
                "status": "ok",
                **common,
                "api_attempted": None,
                "call": None,
                "message": (
                    "Wwise 2021.1 has no reflected getProjectInfo API; "
                    "the 2025.1 default Work Unit fields are unavailable."
                ),
                "agent_result": projection,
            }
        request = build_project_default_work_units_request(
            version=detected_version,
        )
        request_validation = validate_semantic_payload(
            request.uri,
            request.args,
            request.options,
            version=detected_version,
        )
        result = gateway_dispatch.dispatch(
            dispatcher,
            request.uri,
            connection=connection,
            version=detected_version,
            args=request.args,
            options=request.options,
            result_limit_bytes=STABLE_READ_RESULT_LIMIT_BYTES,
        )
        if not result.get("ok"):
            return {
                "ok": False,
                "status": "error",
                **common,
                "semantic_preview": request.as_dict(),
                "schema_validation": {
                    "request": request_validation.as_dict(),
                    "result": None,
                },
                "call": dispatch_call_summary(result),
            }
        raw_result = result.get("result")
        result_validation = validate_semantic_result(
            request.uri,
            raw_result,
            version=detected_version,
        )
        projection = normalize_project_default_work_units_result(
            version=detected_version,
            result=raw_result,
        )
        return {
            "ok": True,
            "status": "ok",
            **common,
            "semantic_preview": request.as_dict(),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": result_validation.as_dict(),
            },
            "call": dispatch_call_summary(result),
            "agent_result": projection,
        }
    if args.command == "typed-call":
        typed_request = args.typed_request
        if typed_request.version != detected_version:
            raise GatewayInputError(
                "Typed request version changed after preflight; request-schema must be rerun"
            )
        capability = live_capability(
            detected_version,
            typed_request.uri,
            live_info=live_info,
        )
        if capability.execution_contract["effect"] != "read":
            request_payload = {
                "contract": OPERATION_REQUEST_CONTRACT,
                "version": detected_version,
                "operation": "waapi.call",
                "arguments": {
                    "api": typed_request.uri,
                    "args": dict(typed_request.args),
                    "options": dict(typed_request.options),
                    **(
                        {"io_root": args.typed_io_root}
                        if args.typed_io_root is not None
                        else {}
                    ),
                },
            }
            return create_transaction_preview(
                request_payload,
                args=args,
                env=env,
                connection=connection,
                detected_version=detected_version,
                live_info=live_info,
                dispatcher=dispatcher,
                common={
                    **common,
                    "typed_request": {
                        "contract": typed_request.as_dict()["contract"],
                        "schema_digest": typed_request.schema_digest,
                    },
                },
            )
        request_validation = validate_semantic_payload(
            typed_request.uri,
            typed_request.args,
            typed_request.options,
            version=detected_version,
            authoring_ui_profile=live_info.get("isCommandLine") is False,
        )
        result = gateway_dispatch.dispatch(
            dispatcher,
            typed_request.uri,
            connection=connection,
            version=detected_version,
            args=typed_request.args,
            options=typed_request.options,
            allow_destructive=True,
            result_limit_bytes=int(
                capability.execution_contract["result_limit_bytes"]
            ),
            operation_timeout=float(
                capability.execution_contract["timeout_seconds"]
            ),
        )
        result_validation = (
            validate_semantic_result(
                typed_request.uri,
                result.get("result"),
                version=detected_version,
                authoring_ui_profile=live_info.get("isCommandLine") is False,
            )
            if result.get("ok")
            else None
        )
        return {
            "ok": bool(result.get("ok")),
            "status": "ok" if result.get("ok") else "error",
            **common,
            "api_attempted": typed_request.uri,
            "typed_request": {
                "contract": typed_request.as_dict()["contract"],
                "schema_digest": typed_request.schema_digest,
            },
            "call": dispatch_call_summary(result),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": (
                    result_validation.as_dict() if result_validation else None
                ),
            },
            "agent_result": result.get("result") if result.get("ok") else None,
        }
    if args.command == "typed-operation":
        return create_transaction_preview(
            args.typed_operation_request,
            args=args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common={
                **common,
                "typed_operation": {
                    "operation": args.operation,
                    "schema_digest": args.schema_digest,
                },
            },
        )
    if args.command == "typed-zero-call":
        typed_request = args.typed_request
        if typed_request.version != detected_version:
            raise GatewayInputError(
                "Typed request version changed after preflight; request-schema must be rerun"
            )
        authoring_boundary = live_authoring_api_boundary(
            typed_request.uri,
            command="typed-zero-call",
            live_info=live_info,
            common=common,
        )
        if authoring_boundary is not None:
            return authoring_boundary
        capability = live_capability(
            detected_version,
            typed_request.uri,
            live_info=live_info,
        )
        if capability.execution_contract["effect"] != "read":
            if tuple(capability.transaction_operations) == ("waapi.call",):
                request_payload = {
                    "contract": OPERATION_REQUEST_CONTRACT,
                    "version": detected_version,
                    "operation": "waapi.call",
                    "arguments": {
                        "api": typed_request.uri,
                        "args": {},
                        "options": {},
                    },
                }
            else:
                raise GatewayInputError(
                    "This zero-input API does not have an executable typed Preview route"
                )
            return create_transaction_preview(
                request_payload,
                args=args,
                env=env,
                connection=connection,
                detected_version=detected_version,
                live_info=live_info,
                dispatcher=dispatcher,
                common={
                    **common,
                    "typed_request": {
                        "contract": typed_request.as_dict()["contract"],
                        "schema_digest": typed_request.schema_digest,
                        "business_values_required": False,
                        "gateway_owned_acknowledgement": False,
                    },
                },
            )
        request_validation = validate_semantic_payload(
            typed_request.uri,
            typed_request.args,
            typed_request.options,
            version=detected_version,
            authoring_ui_profile=live_info.get("isCommandLine") is False,
        )
        result = gateway_dispatch.dispatch(
            dispatcher,
            typed_request.uri,
            connection=connection,
            version=detected_version,
            args=typed_request.args,
            options=typed_request.options,
            allow_destructive=(
                capability.execution_contract["effect"] == "read"
            ),
            result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
            operation_timeout=float(capability.execution_contract["timeout_seconds"]),
        )
        result_validation = (
            validate_semantic_result(
                typed_request.uri,
                result.get("result"),
                version=detected_version,
                authoring_ui_profile=live_info.get("isCommandLine") is False,
            )
            if result.get("ok")
            else None
        )
        inventory = (
            normalize_reflection_inventory_result(
                typed_request.uri,
                result,
                version=detected_version,
            )
            if result.get("ok") and typed_request.uri in REFLECTION_INVENTORY_CALLS
            else None
        )
        return {
            "ok": bool(result.get("ok")),
            "status": "ok" if result.get("ok") else "error",
            **common,
            "api_attempted": typed_request.uri,
            "typed_request": {
                "contract": typed_request.as_dict()["contract"],
                "schema_digest": typed_request.schema_digest,
                "business_values_required": False,
            },
            "call": dispatch_call_summary(result),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": result_validation.as_dict() if result_validation else None,
            },
            "inventory": inventory,
            **({"reflection_context": status_wwise_summary(live_info)} if inventory is not None else {}),
            "agent_result": (
                inventory
                if inventory is not None
                else result.get("result") if result.get("ok") else None
            ),
        }
    if args.command == "profiler-game-objects":
        request = build_profiler_game_objects_request(
            version=detected_version,
            time=args.time,
        )
        request_validation = validate_semantic_payload(
            request.uri,
            request.args,
            request.options,
            version=detected_version,
        )
        result = gateway_dispatch.dispatch(
            dispatcher,
            request.uri,
            connection=connection,
            version=detected_version,
            args=request.args,
            options=request.options,
            result_limit_bytes=STABLE_READ_RESULT_LIMIT_BYTES,
        )
        if not result.get("ok"):
            return {
                "ok": False,
                "status": "error",
                **common,
                "semantic_preview": request.as_dict(),
                "schema_validation": {
                    "request": request_validation.as_dict(),
                    "result": None,
                },
                "call": dispatch_call_summary(result),
            }
        raw_result = result.get("result")
        result_validation = validate_semantic_result(
            request.uri,
            raw_result,
            version=detected_version,
        )
        projection = normalize_profiler_game_objects_result(
            version=detected_version,
            result=raw_result,
        )
        return {
            "ok": True,
            "status": "ok",
            **common,
            "semantic_preview": request.as_dict(),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": result_validation.as_dict(),
            },
            "call": dispatch_call_summary(result),
            "agent_result": projection,
        }
    if args.command == "profiler-voice-contributions":
        resolved = resolve_profiler_voice_path(
            args,
            connection=connection,
            detected_version=detected_version,
            dispatcher=dispatcher,
            common=common,
            env=env,
            live_info=live_info,
        )
        if isinstance(resolved, dict):
            return resolved
        voice_pipeline_id, bus_pipeline_ids = resolved
        request = build_profiler_voice_contributions_request(
            version=detected_version,
            time=args.time,
            voice_pipeline_id=voice_pipeline_id,
            bus_pipeline_ids=None if args.bus_path == "wwise-default" else bus_pipeline_ids,
        )
        return dispatch_profiler_voice_contributions_request(
            request,
            connection=connection,
            detected_version=detected_version,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "debug-wal-tree":
        api = "ak.wwise.debug.getWalTree"
        try:
            capability = CapabilityCatalog().describe(detected_version, api)
        except CapabilityNotFoundError:
            return unreflected_interface_payload(
                api,
                detected_version,
                command=args.command,
                common=common,
            )
        if (
            capability.preferred_route != "fixed_command"
            or args.command not in capability.fixed_commands
        ):
            raise GatewayInputError(
                f"{api} is not bound to the packaged {args.command} route in Wwise {detected_version}"
            )
        from wwise_waapi.canonical import sha256_hex
        from wwise_waapi.media_pool_continuation import MediaPoolContinuationError
        from wwise_waapi.wal_read_continuation import finish_wal_page, inline_wal_result, parse_wal_page, WalContinuationError

        def wal_host_scope(observed_info):
            return {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
                "origin_attested": True, "live": dict(observed_info)}

        wal_context = wal_host_scope(live_info)
        request_sha256 = canonical_sha256({"api": api, "max_nodes": args.max_nodes})
        session_available = _retained_read_has_session(live_info)

        def wal_argv(token):
            return ["debug-wal-tree", "--max-nodes", str(args.max_nodes), "--wal-page", token]

        def wal_project_scope(observed_info, *, opening=False):
            project_call = gateway_dispatch.dispatch(dispatcher, GET_PROJECT_INFO_URI, connection=connection, version=detected_version)
            if project_call.get("ok"):
                try:
                    project = require_project_identity(strict_call_result_mapping(project_call, command=args.command,
                        error_code="WAL_CONTINUATION_CHANGED"), command=args.command, error_code="WAL_CONTINUATION_CHANGED")
                except GatewayResultShapeError:
                    return None, None
                return {"project": {key: project.get(key) for key in ("id", "path", "filePath")}}, project
            if exact_console_project_absence(project_call, detected_version, observed_info):
                return {"project": None, "project_state": "certified_no_project"}, None
            if project_call.get("error_code") == "TIMEOUT":
                if opening and _opening_project_timeout_allows_read(project_call, connection=connection):
                    return None, None
                raise GatewayResultShapeError("Project context timed out during WAL paging",
                    details={"project_call": dispatch_call_summary(project_call)}, error_code="TIMEOUT")
            return None, None

        if args.wal_page is not None:
            try:
                locator = parse_wal_page(args.wal_page)
                if not session_available:
                    raise WalContinuationError("WAL paging requires the positively identified origin host session")
                store = _wal_peak_observation_store(args, env=env, project=None)
                record, seal = store.resolve_page(locator, request_sha256=request_sha256)
                # Reject host, configuration and page-size changes before the
                # project read, then attest the available project identity.
                if any(record["context"].get(key) != value for key, value in wal_context.items()):
                    raise WalContinuationError("WAL configuration, endpoint, build or host session changed; restart the original read")
                project_scope, project = wal_project_scope(live_info)
                if project_scope is None or record["context"] != {**wal_context, **project_scope}:
                    raise WalContinuationError("WAL project context changed or could not be certified; restart the original read")
                if project is not None:
                    require_runtime_directory_outside_project(resolve_transaction_state_directory(args, env=env), project=project)
                plan = record["plan"]
                projection = finish_wal_page(**plan["observation"], offset=locator.offset, observed_at=locator.observed_at,
                    result_sha256=plan["native_result_sha256"], next_command=_wal_peak_next_command(
                        args, kind=locator.kind, observed_at=locator.observed_at, page_argv=wal_argv, record=record, seal=seal))
            except (WalContinuationError, MediaPoolContinuationError, OSError) as exc:
                raise GatewayResultShapeError(str(exc), details={"native_query_dispatched": False},
                    error_code=exc.code if isinstance(exc, WalContinuationError) else "WAL_CONTINUATION_CHANGED") from exc
            projection["page"].update(project_identity_available=project is not None,
                host_session_identity_available=True,
                project_state=project_scope.get("project_state", "identified"))
            return {"ok": True, "status": "ok", **common, "api_attempted": api,
                "native_query_dispatched": False, "agent_result": projection}
        project_scope, _ = wal_project_scope(live_info, opening=True) if session_available else (None, None)
        origin_digest = canonical_sha256({**wal_context, **project_scope}) if project_scope is not None else None
        request_validation = validate_semantic_payload(
            api,
            {},
            {},
            version=detected_version,
        )
        result = gateway_dispatch.dispatch(
            dispatcher,
            api,
            connection=connection,
            version=detected_version,
            args={},
            options={},
            result_limit_bytes=int(
                capability.execution_contract["result_limit_bytes"]
            ),
            operation_timeout=float(
                capability.execution_contract["timeout_seconds"]
            ),
        )
        if result.get("waapi_error_uri") == "ak.wwise.invalid_procedure_uri":
            return {
                "ok": True,
                "status": "unsupported_boundary",
                **common,
                "api_attempted": api,
                "error_code": "DEBUG_BUILD_REQUIRED",
                "message": (
                    "The running Wwise build does not register this Debug read; "
                    "use a matching Debug-capable Authoring build for live execution proof."
                ),
                "executed": False,
                "call": dispatch_call_summary(result),
                "schema_validation": {
                    "request": request_validation.as_dict(),
                    "result": None,
                },
                "agent_result": None,
            }
        if not result.get("ok"):
            return {
                "ok": False,
                "status": "error",
                **common,
                "api_attempted": api,
                "call": dispatch_call_summary(result),
                "schema_validation": {
                    "request": request_validation.as_dict(),
                    "result": None,
                },
            }
        result_validation = validate_semantic_result(
            api,
            result.get("result"),
            version=detected_version,
        )
        try:
            normalized = normalize_wal_tree_result(result.get("result"), take=args.max_nodes)
            projection = inline_wal_result(result["result"], normalized)
            if projection is None:
                observed_at = int(time.time())
                document = canonical_json_bytes(result["result"])
                result_hash = sha256_hex(document)
                observation = {"document": document.decode("utf-8"),
                    "total_count": normalized["total_count"], "take": normalized["take"]}

                def retain_wal():
                    after_info = _retained_read_get_info(dispatcher, connection=connection,
                        version=detected_version, error_code="WAL_CONTINUATION_CHANGED")
                    after_scope, after_project = wal_project_scope(after_info)
                    if after_scope is None:
                        raise WalContinuationError("WAL project context could not be certified after the read")
                    after_context = {**wal_host_scope(after_info), **after_scope}
                    if canonical_sha256(after_context) != origin_digest:
                        raise WalContinuationError("WAL configuration, project or host session changed during the read")
                    return _wal_peak_observation_store(args, env=env, project=after_project), {
                        "request_sha256": request_sha256, "native_result_sha256": result_hash,
                        "observation": observation}, after_context

                projection = finish_wal_page(**observation, offset=0, observed_at=observed_at, result_sha256=result_hash,
                    next_command=_wal_peak_next_command(args, kind="wal2", observed_at=observed_at,
                        page_argv=wal_argv, retain=retain_wal) if origin_digest is not None else None)
                projection["page"].update(host_session_identity_available=session_available,
                    project_identity_available=project_scope is not None and project_scope["project"] is not None,
                    project_state=project_scope.get("project_state", "identified") if project_scope is not None else "unobserved")
                if not projection["observation_complete"] and origin_digest is None:
                    projection["page"]["continuation_unavailable_reason"] = (
                        "project_identity_unavailable" if session_available else "host_session_identity_unavailable")
        except (WalContinuationError, MediaPoolContinuationError, OSError) as exc:
            raise GatewayResultShapeError(str(exc), details={"native_query_dispatched": True},
                error_code=exc.code if isinstance(exc, WalContinuationError) else "WAL_PROJECTION_LIMIT_EXCEEDED") from exc
        except DebugLuaContractError as exc:
            raise GatewayResultShapeError(
                str(exc),
                details=exc.details,
                error_code=exc.error_code,
            ) from exc
        return {
            "ok": True,
            "status": "ok",
            **common,
            "api_attempted": api,
            "call": dispatch_call_summary(result),
            "schema_validation": {
                "request": request_validation.as_dict(),
                "result": result_validation.as_dict(),
            },
            "agent_result": projection,
        }
    if args.command == "debug-validate-call":
        api = TYPED_REQUEST_COMPLEX_TRACER_URI
        try:
            capability = CapabilityCatalog().describe(detected_version, api)
        except CapabilityNotFoundError:
            return unreflected_interface_payload(
                api,
                detected_version,
                command=args.command,
                common=common,
            )
        if (
            capability.preferred_route != "fixed_command"
            or args.command not in capability.fixed_commands
        ):
            raise GatewayInputError(
                f"{api} is not bound to the packaged {args.command} route in Wwise {detected_version}"
            )
        artifact = (
            {
                "path": args.artifact_file,
                "digest": args.artifact_digest,
                "authority": "user_owned_exact_artifact",
            }
            if args.artifact_file is not None
            else None
        )
        return dispatch_debug_validation(
            args.debug_validation_args,
            connection=connection,
            detected_version=detected_version,
            dispatcher=dispatcher,
            common={**common, "artifact": artifact},
        )
    if args.command == "buses":
        preview = build_object_get_query(
            type="Bus",
            take=MAX_QUERY_TAKE,
            return_fields=("id", "name", "type", "path"),
            version=detected_version,
        )
        envelope = preview.envelope
        result = gateway_dispatch.dispatch(
            dispatcher,
            envelope.uri,
            connection=connection,
            version=detected_version,
            args=envelope.args,
            options=envelope.options,
        )
        rows = (
            strict_object_get_rows(
                result,
                command="buses",
                maximum_rows=MAX_QUERY_TAKE,
                required_string_fields=("id", "name", "type", "path"),
            )
            if result.get("ok")
            else []
        )
        return {
            "ok": bool(result.get("ok")),
            "status": "ok" if result.get("ok") else "error",
            **common,
            "semantic_preview": preview.as_dict(),
            "query_bound": {
                "mode": "take",
                "value": MAX_QUERY_TAKE,
                "source": "fixed-command-default",
            },
            "call": dispatch_call_summary(result),
            "count": len(rows) if result.get("ok") else None,
            "buses": rows if result.get("ok") else None,
            "possibly_truncated": (
                len(rows) == MAX_QUERY_TAKE if result.get("ok") else None
            ),
            "agent_result": rows if result.get("ok") else None,
        }
    if args.command == "selected":
        return_fields = SELECTED_REQUIRED_RETURN_FIELDS
        request_validation = None
        try:
            selected_capability = live_capability(
                detected_version,
                GET_SELECTED_URI,
                live_info=live_info,
            )
        except CapabilityNotFoundError:
            # Preserve the existing explicit absent-from-manifest boundary and
            # its dispatcher evidence for versions without this reflected API.
            pass
        else:
            if (
                selected_capability.preferred_route != "fixed_command"
                or "selected" not in selected_capability.fixed_commands
            ):
                raise GatewayInputError(
                    f"{GET_SELECTED_URI} is not bound to the packaged selected route "
                    f"in Wwise {detected_version}"
                )
            request_validation = validate_semantic_payload(
                GET_SELECTED_URI,
                {},
                {"return": list(return_fields)},
                version=detected_version,
            )
        result = gateway_dispatch.dispatch(
            dispatcher,
            GET_SELECTED_URI,
            connection=connection,
            version=detected_version,
            args={},
            options={"return": list(return_fields)},
        )
        if not result.get("ok") and selected_ui_boundary(result, live_info=live_info):
            absent = result.get("error_code") == "API_NOT_FOUND"
            return {
                "ok": True,
                "status": "unsupported_boundary",
                **common,
                "api_attempted": GET_SELECTED_URI,
                "call": dispatch_call_summary(result),
                "return_fields": list(return_fields),
                "schema_validation": {
                    "request": (
                        request_validation.as_dict()
                        if request_validation is not None
                        else None
                    ),
                    "result": None,
                },
                "message": (
                    "ak.wwise.ui.getSelectedObjects is absent from this version's packaged manifest."
                    if absent
                    else (
                        "The connected Wwise instance is command-line/headless, so "
                        "ak.wwise.ui.getSelectedObjects is unavailable."
                    )
                ),
                "count": None,
                "objects": None,
            }
        rows = strict_selected_rows(result) if result.get("ok") else []
        result_validation = (
            validate_semantic_result(
                GET_SELECTED_URI,
                result.get("result"),
                version=detected_version,
            )
            if result.get("ok")
            else None
        )
        return {
            "ok": bool(result.get("ok")),
            "status": "ok" if result.get("ok") else "error",
            **common,
            "api_attempted": GET_SELECTED_URI,
            "call": dispatch_call_summary(result),
            "return_fields": list(return_fields),
            "schema_validation": {
                "request": (
                    request_validation.as_dict()
                    if request_validation is not None
                    else None
                ),
                "result": (
                    result_validation.as_dict()
                    if result_validation is not None
                    else None
                ),
            },
            "count": len(rows) if result.get("ok") else None,
            "objects": rows if result.get("ok") else None,
            "agent_result": rows if result.get("ok") else None,
        }
    if args.command == "query-object":
        return dispatch_object_query(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "metadata":
        return dispatch_metadata(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
            metadata_cached_read_call=metadata_cached_read_call,
        )
    if args.command == "stream-topic":
        return dispatch_topic_stream(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
            stream_sink=stream_sink,
        )
    if args.command == "wait-topic":
        return dispatch_topic_wait(
            args, env=env, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common,
        )
    if args.command in {"execute", "verify"}:
        return dispatch_transaction_command(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    raise GatewayInputError(f"unsupported command: {args.command}")


def _validated_tab_import_wire_path_input_audit(
    *,
    call_uri: str,
    prepared: Mapping[str, Any],
    import_guard: Mapping[str, Any],
    io_audit: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Bind the one reviewed tab-import read path to dispatch and file proof."""

    if (
        io_audit.get("contract") != WWISE_WIRE_PATH_INPUT_AUDIT_CONTRACT
        or io_audit.get("uri") != call_uri
        or io_audit.get("scope") != "transient_dispatch_read_paths_only"
    ):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit has an unsupported contract, URI, or scope.",
        )
    audit_paths = io_audit.get("paths")
    if not isinstance(audit_paths, list) or len(audit_paths) != 1:
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit must contain exactly one path.",
        )
    audit_path = audit_paths[0]
    expected_path_keys = {
        "section",
        "json_path",
        "field",
        "role",
        "raw_path",
        "resolved_path",
    }
    if (
        not isinstance(audit_path, Mapping)
        or set(audit_path) != expected_path_keys
        or audit_path.get("section") != "args"
        or audit_path.get("json_path") != "$.args.importFile"
        or audit_path.get("field") != "importFile"
        or audit_path.get("role") != "read"
    ):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit does not name the reviewed importFile input.",
        )

    dispatch = prepared.get("dispatch")
    dispatch_args = dispatch.get("args") if isinstance(dispatch, Mapping) else None
    import_file = (
        dispatch_args.get("importFile")
        if isinstance(dispatch_args, Mapping)
        else None
    )
    file_proofs = import_guard.get("file_proofs")
    if (
        import_guard.get("source_operation") != "audio.importTabDelimited"
        or not isinstance(dispatch, Mapping)
        or dispatch.get("uri") != call_uri
        or not isinstance(import_file, str)
        or not isinstance(file_proofs, list)
    ):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit is not bound to one prepared importFile proof.",
        )
    import_file_proof_rows = [
        row
        for row in file_proofs
        if isinstance(row, Mapping) and row.get("field") == "import_file"
    ]
    if len(import_file_proof_rows) != 1:
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import path audit requires one unique importFile proof.",
        )
    file_proof = import_file_proof_rows[0].get("proof")
    proven_path = file_proof.get("path") if isinstance(file_proof, Mapping) else None
    if (
        not isinstance(proven_path, str)
        or not Path(proven_path).is_absolute()
        or audit_path.get("raw_path") != import_file
        or audit_path.get("resolved_path") != proven_path
        or import_file != proven_path
    ):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The tab-delimited import dispatch, path audit, and canonical file proof differ.",
        )
    return io_audit


def prepared_wire_path_io_audit(
    *,
    operation: str,
    call_uri: str,
    prepared: Mapping[str, Any],
) -> Mapping[str, Any]:
    """Return the sealed I/O audit for one closed path-bearing dispatch."""

    pre_state = prepared.get("pre_state")
    if not isinstance(pre_state, Mapping):
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISSING",
            "The authorized preview lacks sealed execution state for path adaptation.",
        )
    import_guard: Mapping[str, Any] | None = None
    if operation == "waapi.call" and requires_wwise_wire_path_adaptation(call_uri):
        execution_contract = pre_state.get("execution_contract")
        io_audit = (
            execution_contract.get("io_audit")
            if isinstance(execution_contract, Mapping)
            else None
        )
        context = "CLI or Console"
    else:
        expected_uri = NAMED_OPERATION_WIRE_PATH_URIS.get(operation)
        if expected_uri != call_uri:
            raise WwiseWirePathError(
                "WIRE_PATH_OPERATION_MISMATCH",
                "The path-bearing dispatch does not match a reviewed named operation.",
                details={
                    "operation": operation,
                    "uri": call_uri,
                    "expected_uri": expected_uri,
                },
            )
        if operation == "lua.executeCliFile":
            io_audit = pre_state.get("lua_io_audit")
            context = "Lua"
        elif operation == "audio.importTabDelimited":
            import_guard = pre_state.get("import_guard")
            io_audit = (
                import_guard.get("wire_path_input_audit")
                if isinstance(import_guard, Mapping)
                else None
            )
            context = "tab-delimited import"
        else:
            soundbank_guard = pre_state.get("soundbank_guard")
            io_audit = (
                soundbank_guard.get("io_audit")
                if isinstance(soundbank_guard, Mapping)
                else None
            )
            context = "SoundBank"
    if not isinstance(io_audit, Mapping):
        audit_name = (
            "path audit"
            if operation == "audio.importTabDelimited"
            else "isolated-I/O audit"
        )
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISSING",
            f"The authorized {context} preview lacks its sealed {audit_name}.",
        )
    if operation == "audio.importTabDelimited":
        if not isinstance(import_guard, Mapping):
            raise WwiseWirePathError(
                "WIRE_PATH_AUDIT_MISSING",
                "The authorized tab-delimited import preview lacks its sealed import guard.",
            )
        return _validated_tab_import_wire_path_input_audit(
            call_uri=call_uri,
            prepared=prepared,
            import_guard=import_guard,
            io_audit=io_audit,
        )
    if io_audit.get("uri") != call_uri:
        raise WwiseWirePathError(
            "WIRE_PATH_AUDIT_MISMATCH",
            "The sealed isolated-I/O audit names a different dispatch URI.",
            details={"uri": call_uri, "audit_uri": io_audit.get("uri")},
        )
    return io_audit


def dispatch_voice_source_continuation(args, *, env, connection, detected_version, live_info, dispatcher, common):
    """Open/reuse one task-bound Source Draft from verified creation only."""
    from wwise_waapi.voice_source_staging import KEY, validate_record, revalidate, child_session
    from wwise_waapi.operation_drafts import OperationDraftRevisionConflict
    state_dir = resolve_transaction_state_directory(args, env=env)
    snapshot = TransactionStore(state_dir).load_snapshot(args.transaction_id)
    artifact = snapshot.preview.artifact
    request = artifact.get("request", {})
    record = request.get("arguments", {}).get(KEY)
    if (snapshot.record.state is not TransactionState.VERIFIED or request.get("operation") != "object.set"
            or not isinstance(record, Mapping) or record.get("stage") != "voice"):
        raise GatewayInputError("Source completion requires fully verified staged Voice creation; never replay uncertain creation.")
    validate_record(record, detected_version)
    if artifact.get("connection_configuration") != selected_connection_binding(env):
        raise GatewayInputError("Staged creation connection configuration changed")
    project, _ = current_project(dispatcher, connection=connection, version=detected_version)
    guard = build_project_guard(endpoint=common["endpoint"], version=detected_version, live_info=live_info, project=project)
    if artifact.get("project_guard") != guard:
        raise GatewayInputError("Staged creation project/runtime changed")
    verifications = [event.get("details", {}).get("verification", {}) for event in snapshot.events if event.get("event_type") == "verification_recorded"]
    if len(verifications) != 1 or verifications[0].get("business_state_verified") is not True:
        raise GatewayInputError("All declared Voice fields require independent successful verification")
    identity = _verified_created_root_identity(verifications[0])
    if identity is None:
        raise GatewayInputError("Staged creation lacks one independently verified root identity")
    origin = {**dict(record), "stage": "source", "origin": {"transaction_id": args.transaction_id,
        "artifact_hash": snapshot.preview.artifact_hash, "identity": identity,
        "languages": artifact["prepared_operation"]["pre_state"][KEY]["languages"]}}
    validate_record(origin, detected_version)
    store = OperationDraftStore(state_dir)
    started = store.start(operation="object.set", version=detected_version,
        schema_digest=operation_draft_schema_digest("object.set", detected_version),
        composer_digest=operation_composer_digest("object.set", detected_version),
        connection_binding={"configuration": selected_connection_binding(env),
            "live": {"version": dict(live_info["version"]), "project_id": project["id"]}},
        voice_source_origin=origin)
    child = started.record
    raw_child_session = child.composition.get("business_session")
    if raw_child_session is None or not raw_child_session["declarations"]:
        read = transaction_read_call(dispatcher, connection=connection, version=detected_version)
        revalidate(origin, read, languages=origin["origin"]["languages"], owner=True, before_source=True)
        context = _business_context_from_live(task_authority=started.task_authority, project=project,
            detected_version=detected_version, live_info=live_info)
        seed = child_session(origin, context)
        # Use ordinary settings/declaration transitions, including resuming an
        # interrupted initialization. Neither transition executes a project write.
        for _ in range(3):
            current = (BusinessDeclarationSession.create(context) if child.composition.get("business_session") is None
                else BusinessDeclarationSession.from_dict(child.composition["business_session"]))
            if current.declarations:
                break
            if current.settings not in ({}, seed.settings):
                raise GatewayInputError("Incomplete Source continuation settings differ from the original intent")
            configure = current.settings != seed.settings
            declaration, = seed.declarations
            def initialize(current):
                bound = (current if current.handles.as_dict() == seed.handles.as_dict()
                    else current.with_handle_registry(seed.handles))
                return (bound.with_settings(seed.settings) if configure else bound.with_new_declaration(
                    declaration_id=declaration.declaration_id, target=declaration.target, fields=declaration.fields))
            try:
                child = store.apply_business_update(child.draft_id, task_authority=started.task_authority,
                    expected_revision=child.revision, schema_digest=child.schema_digest, composer_digest=child.composer_digest,
                    context=context, update=initialize, event_type="settings.revised" if configure else "declaration.added")
            except OperationDraftRevisionConflict:
                child = store.inspect(child.draft_id, task_authority=started.task_authority)
        if not child.composition.get("business_session", {}).get("declarations"):
            raise GatewayInputError("Source continuation initialization did not complete within its bounded transitions")
    payload = operation_draft_payload(args.command, child, offline=False, state_dir=args.state_dir,
        task_authority=started.task_authority)
    source_snapshot = TransactionStore(state_dir).load_snapshot(child.seal["transaction_id"]) if child.seal is not None else None
    complete = source_snapshot is not None and source_snapshot.record.state is TransactionState.VERIFIED
    payload.update(endpoint=dict(common["endpoint"]), detected_version=detected_version,
        task_authority=started.task_authority, staged_completion={"complete": False,
            "current_stage": "Source_Draft_reused" if child.state is not OperationDraftState.EDITABLE else "Source_Preview_required",
            "creation_transaction": args.transaction_id, "repeat_creation": False})
    payload["staged_completion"]["complete"] = complete
    if source_snapshot is not None:
        payload["staged_completion"].update(source_transaction=source_snapshot.record.transaction_id,
            source_state=source_snapshot.record.state.value, current_stage="complete" if complete else "Source_incomplete_no_replay")
    if child.state is OperationDraftState.EDITABLE:
        payload["next_command"] = gateway_copy.transaction_next_command("draft-check", ["draft-check", child.draft_id,
            "--task-authority", started.task_authority, "--expected-revision", str(child.revision)], state_dir=args.state_dir)
    return payload


def source_copy_save_choice(next_command, *, stage, state_dir):
    """Disclose refusal without changing the normal policy-owned continuation."""
    return {
        'contract': 'waapi-skill.source-copy-save-choice/v1',
        'stage': stage,
        'selection_source': 'explicit_decline_otherwise_existing_policy',
        'save_notice': 'Save persists all pending changes in the current project, including changes outside this copy.',
        'evaluate_in_order': [
            {'choice': 'decline_save', 'condition': 'user_explicitly_declines_save',
                'command_pointer': '/continuation/next_command'},
            {'choice': 'prepare_save', 'condition': 'otherwise_continue_under_existing_policy',
                'command_pointer': '/next_command'},
        ],
        'first_true_choice_is_the_only_next_action': True,
        'decline_outcome': {'executes_save': False, 'complete_copy_preservation': False,
            'remaining_scope': 'ordinary_live_copy_observations',
            'remaining_action': ('normal_copy_preview_and_authorization' if stage == 'baseline'
                else 'finalize_existing_copy_without_complete_saved_proof')},
        'next_command': gateway_copy.transaction_next_command('continue-source-copy-proof',
            [*next_command['gateway_argv'], '--decline-save'], state_dir=state_dir),
    }


def dispatch_source_copy_proof(args, *, env, connection, detected_version, live_info, dispatcher, common):
    try:
        return _dispatch_source_copy_proof(args, env=env, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common)
    except TransactionExecutionInProgress:
        return {'ok': False, 'status': 'execution_in_progress', **common,
            'transaction_id': args.owner_id, 'error_code': 'TRANSACTION_EXECUTION_IN_PROGRESS',
            'message': 'The copy/Save flow is executing; refusal has not been recorded.', 'automatic_retry': False}


def _dispatch_source_copy_proof(args, *, env, connection, detected_version, live_info, dispatcher, common):
    from wwise_waapi.source_copy_proof import ORIGIN, SAVE, final_origin, revalidate_origin
    state_dir = resolve_transaction_state_directory(args, env=env)
    transactions = TransactionStore(state_dir)
    if args.owner_id.startswith('od1-'):
        return _dispatch_source_copy_baseline(args, env=env, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common, state_dir=state_dir)
    with transactions.execution_lease(args.owner_id):
        parent = transactions.load_snapshot(args.owner_id)
        project, _ = current_project(dispatcher, connection=connection, version=detected_version)
        guard = build_project_guard(endpoint=common['endpoint'], version=detected_version, live_info=live_info, project=project)
        context = source_copy_proof_context(configuration=selected_connection_binding(env), project_guard=guard, state_dir=state_dir)
        origin = final_origin(parent)
        if args.decline_save:
            from wwise_waapi.source_copy_proof import unexecuted_child
            refused_child = unexecuted_child(origin, context)
            verify_args = argparse.Namespace(**vars(args))
            verify_args.command, verify_args.transaction_id = 'verify', args.owner_id
            verify_args.source_copy_decline = refused_child
            return _dispatch_transaction_command_with_execution_lease(verify_args, env=env, connection=connection,
                detected_version=detected_version, live_info=live_info, dispatcher=dispatcher, common=common, store=transactions)
        revalidate_origin(origin, context, before_write=False)
        store = OperationDraftStore(state_dir)
        try:
            child = store.inspect_source_copy_child(origin, include_expired=True)
        except OperationDraftNotAvailable:
            child = None
        if child is not None:
            return _source_copy_child_payload(args, child, origin, state_dir=state_dir, common=common,
                detected_version=detected_version, store=store, project=project, live_info=live_info)
        started = store.start(operation=SAVE, version=detected_version,
            schema_digest=operation_draft_schema_digest(SAVE, detected_version),
            composer_digest=operation_composer_digest(SAVE, detected_version),
            connection_binding={'configuration': context['binding']['connection_configuration'],
                'live': {'version': dict(live_info['version']), 'project_id': project['id']}},
            source_copy_save_origin=origin)
        return _source_copy_child_payload(args, started.record, origin, state_dir=state_dir, common=common,
            detected_version=detected_version, store=store, project=project, live_info=live_info)


def _dispatch_source_copy_baseline(args, *, env, connection, detected_version, live_info, dispatcher, common, state_dir):
    from wwise_waapi.source_copy_proof import (ORIGIN, RETURN, SAVE, CHILD_PREFIX, KEY, require,
        baseline_origin, child_capability, resolve_save_receipt, validate_return)
    store = OperationDraftStore(state_dir)
    project, _ = current_project(dispatcher, connection=connection, version=detected_version)
    guard = build_project_guard(endpoint=common['endpoint'], version=detected_version, live_info=live_info, project=project)
    context = source_copy_proof_context(configuration=selected_connection_binding(env), project_guard=guard, state_dir=state_dir)
    if args.owner_id.startswith(CHILD_PREFIX):
        # This child capability is deterministic only from its durable origin;
        # the parent token stays private until a successful parent CAS.
        child = store.load_source_copy_return_child(args.owner_id)
        origin = child.composition[ORIGIN]
        require(origin['context'] == context['binding'], 'Baseline receipt context changed')
        receipt = resolve_save_receipt(origin, context, child=child)
        require(receipt is not None, 'Baseline Save has not completed its normal verification')
        started = store.bind_source_copy_decision(
            origin, receipt=receipt, policy=load_gateway_config(env).config.project_modification_policy)
        parent = started.record
        payload = operation_draft_payload(args.command, parent, offline=False, state_dir=args.state_dir)
        payload['next_command'] = gateway_copy.transaction_next_command('draft-check', ['draft-check', parent.draft_id,
            '--task-authority', started.task_authority, '--expected-revision', str(parent.revision)], state_dir=args.state_dir)
        return payload
    parent = store.inspect(args.owner_id, task_authority=args.task_authority)
    parent.require_standard_intent()
    parent.require_reviewed_change_policy(load_gateway_config(env).config.project_modification_policy)
    require(parent.revision == args.expected_revision, 'Baseline parent revision changed')
    materialized = store.materialize_request(parent.draft_id, task_authority=args.task_authority,
        expected_revision=args.expected_revision, schema_digest=operation_draft_schema_digest(parent.operation, detected_version),
        composer_digest=operation_composer_digest(parent.operation, detected_version))
    origin = baseline_origin(parent, materialized.request_digest, context)
    if not args.decline_save:
        try:
            child = store.inspect_source_copy_child(origin, include_expired=True)
        except OperationDraftNotAvailable:
            child = None
        if child is not None:
            return _source_copy_child_payload(args, child, origin, state_dir=state_dir, common=common,
                detected_version=detected_version, store=store, project=project, live_info=live_info)
    observed = build_transaction_preview_artifact(materialized.request, live_version=detected_version,
        read_call=transaction_read_call(dispatcher, connection=connection, version=detected_version), project_guard=guard,
        copy_proof_context={**context, "proof_decision": parent.composition.get("source_copy_proof_decision"),
            "request_digest": materialized.request_digest},
        skill_root=gateway_config.SKILL_ROOT, ttl_seconds=DEFAULT_PREVIEW_TTL_SECONDS).as_dict()['prepared_operation']
    require(observed['pre_state'].get(KEY, {}).get('status') == 'baseline_save_pending'
        and canonical_sha256(observed) == parent.check['prepared_digest'], 'Checked dirty baseline state changed; check the parent Draft again')
    if args.decline_save:
        started = store.bind_source_copy_decision(origin, task_authority=args.task_authority,
            expected_revision=args.expected_revision, policy=load_gateway_config(env).config.project_modification_policy)
        payload = operation_draft_payload(args.command, started.record, offline=False, state_dir=args.state_dir)
        payload['next_command'] = gateway_copy.transaction_next_command('draft-check', ['draft-check', parent.draft_id,
            '--task-authority', args.task_authority, '--expected-revision', str(started.record.revision)], state_dir=args.state_dir)
        return payload
    envelope = {'draft_id': parent.draft_id, 'task_authority': args.task_authority,
        'source_revision': parent.revision, 'origin_digest': canonical_sha256(origin)}
    started = store.start(operation=SAVE, version=detected_version,
        schema_digest=operation_draft_schema_digest(SAVE, detected_version), composer_digest=operation_composer_digest(SAVE, detected_version),
        connection_binding={'configuration': context['binding']['connection_configuration'],
            'live': {'version': dict(live_info['version']), 'project_id': project['id']}},
        source_copy_save_origin=origin, source_copy_parent_return=envelope)
    return _source_copy_child_payload(args, started.record, origin, state_dir=state_dir, common=common,
        detected_version=detected_version, store=store, project=project, live_info=live_info)


def _source_copy_child_payload(args, child, origin, *, state_dir, common, detected_version, store, project, live_info):
    from wwise_waapi.source_copy_proof import child_capability
    _, token = child_capability(origin)
    if child.state is OperationDraftState.EDITABLE and child.composition.get('business_session') is None:
        business_context = _business_context_from_live(task_authority=token, project=project,
            detected_version=detected_version, live_info=live_info)
        child = store.apply_business_update(child.draft_id, task_authority=token, expected_revision=child.revision,
            schema_digest=child.schema_digest, composer_digest=child.composer_digest, context=business_context,
            update=lambda session: session.with_settings({'core_plan': {}}), event_type='settings.revised')
    payload = operation_draft_payload(args.command, child, offline=False, state_dir=args.state_dir, task_authority=token)
    payload.update(task_authority=token, endpoint=dict(common['endpoint']), detected_version=detected_version)
    if child.state is OperationDraftState.EDITABLE:
        command = ['draft-check', child.draft_id, '--task-authority', token, '--expected-revision', str(child.revision)]
    elif child.seal is not None:
        saved = TransactionStore(state_dir).load_snapshot(child.seal['transaction_id'])
        if saved.record.state in {TransactionState.RESULT_SCHEMA_CHECKED, TransactionState.VERIFIED}:
            command = (['verify', origin['parent']['transaction_id']] if origin['stage'] == 'final'
                else ['continue-source-copy-proof', child.draft_id])
        elif saved.record.state is TransactionState.EXECUTED_UNVERIFIED:
            command = ['verify', saved.record.transaction_id]
        else:
            command = ['transaction-show', saved.record.transaction_id, '--summary-only']
    else:
        command = None
    if command is not None:
        payload['next_command'] = gateway_copy.transaction_next_command(command[0], command, state_dir=args.state_dir)
    payload['source_copy_saved_proof'] = {'stage': origin['stage'],
        'parent': {key: value for key, value in origin['parent'].items() if key in {'draft_id', 'transaction_id'}},
        'save_notice': 'Save persists all pending changes in the current project, including changes outside this copy.',
        'decline_choice_source': {'response': 'earlier_source_copy_save_choice',
            'command_pointer': '/continuation/next_command', 'may_use_prior_command': True,
            'current_backend_guards_apply': True, 'valid_only_before_save_attempt': True},
        'complete_copy_preservation': False, 'automatic_retry': False}
    return payload


def source_copy_proof_context(*, configuration, project_guard, state_dir):
    return {'project_guard': dict(project_guard), 'state_dir': Path(state_dir),
        'binding': {'project_guard': dict(project_guard), 'connection_configuration': configuration}}


def source_copy_preview_context(*, request, configuration, project_guard, state_dir, draft, request_digest):
    from wwise_waapi.source_copy_proof import DECISION, ORIGIN

    composition = (draft.composition or {}) if draft is not None else {}
    origin = composition.get(ORIGIN)
    if origin is None and not (request["operation"] == "object.copy"
            and request["arguments"].get("verify_saved_source") is True):
        return None
    return {**source_copy_proof_context(configuration=configuration, project_guard=project_guard, state_dir=state_dir),
        "save_origin": origin, "proof_decision": composition.get(DECISION), "request_digest": request_digest}


def dispatch_operation_draft_check(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Run a bounded live validation, then CAS-publish only check evidence."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    store = OperationDraftStore(state_dir)
    inspected = store.inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    schema_digest = operation_draft_schema_digest(
        inspected.operation, inspected.version
    )
    composer_digest = operation_composer_digest(
        inspected.operation,
        inspected.version,
    )
    materialized = store.materialize_request(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
    )
    if materialized.record.version != detected_version:
        raise OperationDraftBindingDrift(
            "Operation Draft version does not match the connected Wwise version.",
            details={
                "draft_version": materialized.record.version,
                "live_version": detected_version,
            },
        )
    request_payload = dict(materialized.request)
    if (inspected.operation == "object.set" and detected_version == "2025.1"
            and request_payload.get("operation") == "object.set"
            and "voice_source_staging" not in request_payload.get("arguments", {})):
        from wwise_waapi.voice_source_staging import observed_atomic_boundary
        if observed_atomic_boundary(request_payload, live_info):
            if inspected.intent == "design":
                raise GatewayInputError(
                    "Design limitation: this Console build cannot prove atomic Voice and localized "
                    "Source creation. Separate changes would be required. Nothing was created."
                )
            session = BusinessDeclarationSession.from_dict(inspected.composition["business_session"])
            atomic_required = session.settings.get("voice_source_completion") == "atomic-required"
            payload = operation_draft_payload(args.command, inspected, offline=False, state_dir=args.state_dir,
                task_authority=args.task_authority)
            payload.update(ok=False, status="incomplete", error_code="VOICE_SOURCE_ATOMIC_UNRESOLVED" if atomic_required else "VOICE_SOURCE_STAGED_COMPLETION_REQUIRED",
                message="This atomic localized Source request is unresolved in the observed Console build and default view. Your complete Voice and Source intent remains in this Draft; choose two separately authorized Previews to continue.",
                original_request_sha256=materialized.request_digest,
                staged_completion={"complete": False, "atomic_requirement": atomic_required, "declarations_preserved": True})
            if not atomic_required:
                payload["next_command"] = gateway_copy.transaction_next_command("draft-business-configure", ["draft-business-configure",
                    inspected.draft_id, "--task-authority", args.task_authority, "--expected-revision", str(inspected.revision),
                    "--voice-source-completion", "separate-previews"], state_dir=args.state_dir)
            return payload
    authoring_boundary = live_authoring_transaction_boundary(
        request_payload, command="draft-check", live_info=live_info, common=common,
    )
    if authoring_boundary is not None:
        return authoring_boundary
    if inspected.operation.startswith("ak."):
        capability = live_capability(
            detected_version,
            inspected.operation,
            live_info=live_info,
        )
        action = draft_action(inspected.operation, detected_version, live_capability=capability)
        if action is DraftAction.TERMINAL_READ:
            project, _ = current_project(
                dispatcher, connection=connection, version=detected_version,
            )
            attest_draft_live_connection(
                args, env=env, live_info=live_info, project=project,
            )
            arguments = require_mapping(
                request_payload.get("arguments"),
                "typed Draft request arguments",
            )
            request_args = require_mapping(
                arguments.get("args"), "typed Draft request args"
            )
            request_options = require_mapping(
                arguments.get("options"), "typed Draft request options"
            )
            validation = validate_semantic_payload(
                inspected.operation,
                request_args,
                request_options,
                version=detected_version,
                authoring_ui_profile=live_info.get("isCommandLine") is False,
            )
            if inspected.operation == "ak.wwise.core.sourceControl.getStatus":
                # The existing Draft now terminates as a read. Retain the closed
                # request/I/O checks and fresh object-file proof it previously
                # received during transaction preparation.
                from wwise_waapi.operation_registry import prepare_operation
                status_request = parse_operation_request(request_payload, expected_version=detected_version)
                locality = local_filesystem_transaction_boundary(request_payload, command=args.command,
                    endpoint_host=connection.host, common=common)
                if locality is not None:
                    return locality
                prepare_operation(status_request, read_call=transaction_read_call(
                    dispatcher, connection=connection, version=detected_version))
            result = gateway_dispatch.dispatch(
                dispatcher,
                inspected.operation,
                connection=connection,
                version=detected_version,
                args=request_args,
                options=request_options,
                allow_destructive=inspected.operation == "ak.wwise.core.sourceControl.getStatus",
                result_limit_bytes=int(
                    capability.execution_contract["result_limit_bytes"]
                ),
                operation_timeout=float(
                    capability.execution_contract["timeout_seconds"]
                ),
            )
            result_validation = (
                validate_semantic_result(
                    inspected.operation,
                    result.get("result"),
                    version=detected_version,
                    authoring_ui_profile=live_info.get("isCommandLine") is False,
                )
                if result.get("ok")
                else None
            )
            agent_result = result.get("result") if result.get("ok") else None
            payload = {
                "contract": GATEWAY_RESULT_CONTRACT,
                "ok": bool(result.get("ok")),
                "status": "ok" if result.get("ok") else "error",
                "command": args.command,
                "offline": False,
                **common,
                "api_attempted": inspected.operation,
                "typed_request": {
                    "contract": "waapi-skill.typed-request/v1",
                    "schema_digest": schema_digest,
                },
                "call": dispatch_call_summary(result),
                "schema_validation": {
                    "request": validation.as_dict(),
                    "result": (
                        result_validation.as_dict()
                        if result_validation is not None
                        else None
                    ),
                },
                "agent_result": agent_result,
            }
            return payload
    else:
        action = draft_action(inspected.operation, detected_version)
    canonical_request = parse_operation_request(
        request_payload,
        expected_version=detected_version,
    )
    locality_boundary = local_filesystem_transaction_boundary(
        request_payload,
        command=args.command,
        endpoint_host=connection.host,
        common=common,
    )
    if locality_boundary is not None:
        return locality_boundary
    project_guard_mode, target_project_path = transaction_project_guard_spec(
        request_payload,
        version=detected_version,
    )
    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
        allow_none=project_guard_mode != PROJECT_GUARD_INVARIANT,
        no_project_operation=request_payload.get("arguments", {}).get("api") if request_payload.get("operation") == "waapi.call" else None,
        live_info=live_info,
    )
    configuration = selected_connection_binding(env)
    attest_draft_live_connection(
        args, env=env, live_info=live_info, project=project, configuration=configuration,
    )
    if project is not None:
        require_runtime_directory_outside_project(state_dir, project=project)
    if target_project_path is not None:
        require_runtime_directory_outside_project(
            state_dir,
            project={"path": target_project_path},
        )
    project_guard = build_project_guard(
        endpoint=common["endpoint"],
        version=detected_version,
        live_info=live_info,
        project=project,
        project_guard_mode=project_guard_mode,
        target_project_path=target_project_path,
    )
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    read_call = metadata_cached_read_call(
        read_call,
        connection=connection,
        version=detected_version,
        live_info=live_info,
        project=project,
        state_dir=state_dir,
    )
    compiled_business = None
    raw_business_session = (
        materialized.record.composition.get("business_session")
        if materialized.record.composition is not None
        else None
    )
    business_operation = materialized.record.operation
    if raw_business_session is not None and operation_uses_business_declaration(
        business_operation,
        canonical_request.version,
    ):
        adapter = business_adapter(business_operation)
        business_session = BusinessDeclarationSession.from_dict(raw_business_session)
        bound_objects = tuple(
            business_session.handles.resolve_object(row["handle"])
            for row in business_session.handles.as_dict()["objects"]
        )
        revalidate_live_objects(
            business_session.handles,
            bound_objects,
            read_call=read_call,
        )
        business_session.handles.revalidate_property_targets(read_call)
        if adapter.supports_field_discovery:
            for row in business_session.handles.as_dict()["fields"]:
                bound_field = business_session.handles.bound_field(row["handle"])
                revalidate_live_field(
                    business_session.handles,
                    bound_field,
                    read_call=read_call,
                )
        if adapter.supports_type_discovery:
            bound_types = tuple(
                business_session.handles.resolve_type(row["handle"])
                for row in business_session.handles.as_dict()["types"]
            )
            revalidate_live_types(
                business_session.handles,
                bound_types,
                read_call=read_call,
            )

        def build_business_continuation(
            _request: Mapping[str, Any],
            _request_digest: str,
            deadline: Any,
        ) -> Mapping[str, Any]:
            deadline.checkpoint()
            return gateway_copy.transaction_next_command(
                "preview-from-draft",
                [
                    "preview-from-draft",
                    materialized.record.draft_id,
                    "--task-authority",
                    args.task_authority,
                    "--expected-revision",
                    str(materialized.record.revision + 1),
                ],
                state_dir=args.state_dir,
            )

        try:
            compiled_business = adapter.compile_preview(
                business_session,
                build_continuation=build_business_continuation,
            )
        except BusinessDeclarationError as exc:
            # Internal declaration revisions count rows, not public Draft
            # updates. Report the revision the caller actually supplied.
            raise repair_at_draft_revision(
                exc, draft_revision=materialized.record.revision
            ) from exc
        if compiled_business is not None:
            if (
                compiled_business.request != materialized.request
                or compiled_business.request_digest != materialized.request_digest
            ):
                raise OperationDraftBindingDrift(
                    "Compiled business Preview differs from the Draft canonical request."
                )
    if canonical_request.operation == "object.set":
        read_call = prepare_object_set_batch_check(
            canonical_request,
            read_call=read_call,
        )
    checked_artifact = build_transaction_preview_artifact(
        request_payload,
        live_version=detected_version,
        read_call=read_call,
        project_guard=project_guard,
        history_resolver=gateway_history_resolver(TransactionStore(state_dir), project_guard),
        copy_proof_context=source_copy_preview_context(request=canonical_request.as_dict(), configuration=configuration,
            project_guard=project_guard, state_dir=state_dir, draft=materialized.record, request_digest=materialized.request_digest),
        skill_root=gateway_config.SKILL_ROOT,
        ttl_seconds=DEFAULT_PREVIEW_TTL_SECONDS,
    ).as_dict()
    if business_operation in soundengine_control_business_operations():
        checked_artifact["prepared_operation"]["pre_state"]["soundengine_authority"] = soundengine_authority_snapshot(
            request_payload, state_dir=state_dir,
            context=_runtime_game_object_context_from_live(
                endpoint=common["endpoint"], project=project,
                detected_version=detected_version, live_info=live_info,
            ),
            declared_settings=business_session.settings,
        )
    if str(business_operation).startswith("ak.wwise.core.transport."):
        try:
            checked_artifact["prepared_operation"]["pre_state"]["transport_authority"] = runtime_transport_authority_snapshot(
                request_payload, state_dir=state_dir,
                context=_runtime_transport_context_from_live(endpoint=common["endpoint"], project=project,
                    detected_version=detected_version, live_info=live_info), declared_settings=business_session.settings)
        except RuntimeTransportHandleError as exc:
            raise GatewayResultShapeError(str(exc), details=exc.details, error_code=exc.error_code) from exc
    prepared = require_mapping(
        checked_artifact.get("prepared_operation"),
        "checked prepared operation",
    )
    if business_operation == "audio.import" and compiled_business is not None:
        from wwise_waapi.audio_import_business import validate_audio_import_replacement_scope
        try:
            validate_audio_import_replacement_scope(business_session, compiled_business, prepared)
        except BusinessDeclarationError as exc:
            raise repair_at_draft_revision(exc, draft_revision=materialized.record.revision) from exc
    runtime_guard = require_mapping(
        checked_artifact.get("runtime_guard"),
        "checked runtime guard",
    )
    runtime_fingerprint = runtime_guard.get("fingerprint")
    if not isinstance(runtime_fingerprint, str):
        raise GatewayInputError("Checked runtime guard lacks its fingerprint")
    reviewing = materialized.record.intent == "design"
    design = reviewing and not args.request_change
    record = store.record_check(
        args.draft_id,
        request_change=args.request_change,
        design_preview=design_preview(business_operation, prepared) if reviewing else None,
        design_policy=load_gateway_config(env).config.project_modification_policy,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        request_digest=materialized.request_digest,
        project_guard=project_guard,
        runtime_guard_fingerprint=runtime_fingerprint,
        prepared_digest=canonical_sha256(prepared),
        source_copy_file_binding=(
            {key: prepared['pre_state']['source_copy_saved_proof'][key] for key in ('graph_format', 'source_id', 'destination_id', 'authority', 'files')}
            if prepared.get('pre_state', {}).get('source_copy_saved_proof', {}).get('status') == 'baseline_save_pending' else None),
        business_preview=(
            None if design or compiled_business is None else compiled_business.preview
        ),
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "is_command_line": common["is_command_line"],
            "project_call": dispatch_call_summary(project_call),
        }
    )
    if design:
        payload["agent_result"] = payload.pop("agent_result")
        return payload
    if (
        record.composition is not None
        and record.composition.get("compound_parent") is not None
    ):
        return payload
    payload["next_command"] = _draft_preview_command(
        record,
        action=action,
        task_authority=args.task_authority,
        state_dir=args.state_dir,
    )
    saved_baseline = prepared.get('pre_state', {}).get('source_copy_saved_proof', {})
    if saved_baseline.get('status') == 'baseline_save_pending':
        payload['source_copy_saved_proof'] = {'status': 'baseline_save_pending', 'complete_copy_preservation': False,
            'save_notice': 'Save persists all pending changes in the current project, including changes outside this copy.'}
        payload['next_command'] = gateway_copy.transaction_next_command('continue-source-copy-proof',
            ['continue-source-copy-proof', record.draft_id, '--task-authority', args.task_authority,
                '--expected-revision', str(record.revision)], state_dir=args.state_dir)
        payload['continuation'] = source_copy_save_choice(payload['next_command'], stage='baseline', state_dir=args.state_dir)
    return payload


def _parse_business_value(value_type: str, raw: str, *, field: str) -> Any:
    if value_type in {"string", "reference"}:
        return raw
    if value_type == "boolean":
        if raw not in {"true", "false"}:
            raise GatewayInputError(f"{field} requires true or false")
        return raw == "true"
    if value_type == "integer":
        try:
            value = int(raw)
        except ValueError as exc:
            raise GatewayInputError(f"{field} requires an integer") from exc
        if str(value) != raw and not (value == 0 and raw == "-0"):
            raise GatewayInputError(f"{field} requires a canonical integer")
        return value
    if value_type == "number":
        try:
            value = float(raw)
        except ValueError as exc:
            raise GatewayInputError(f"{field} requires a number") from exc
        if not math.isfinite(value):
            raise GatewayInputError(f"{field} requires a finite number")
        return value
    raise GatewayInputError(f"{field} has an unsupported business value type")


def _parse_bound_field_business_value(
    bound: BoundFieldHandle,
    raw: str,
    *,
    field: str,
    session: BusinessDeclarationSession,
) -> Any:
    """Parse one live field value, retaining only reviewed business units."""

    choices = bound.restrictions.get("enum_choices")
    if choices is not None and raw.startswith("choice:"):
        index = raw.removeprefix("choice:")
        if not re.fullmatch(r"0|[1-9][0-9]?", index) or int(index) >= len(choices):
            raise BusinessFieldInputError(
                "Copy one choice input returned for this field.",
                error_code="FIELD_CHOICE_UNAVAILABLE",
                details={"field": field, "choice_count": len(choices)},
            )
        return choices[int(index)]
    matches = [
        row["value"] for row in bound.restrictions.get("enum_labels", [])
        if row["label"] == raw
    ]
    literal = None
    if matches:
        try:
            literal = _parse_business_value(bound.value_type, raw, field=field)
        except GatewayInputError:
            pass
    candidate_values = set(matches)
    if matches and literal in (choices or []):
        candidate_values.add(literal)
    if len(candidate_values) > 1:
        raise BusinessFieldInputError(
            "This text identifies conflicting enum choices; copy the selected choice input.",
            error_code="FIELD_CHOICE_AMBIGUOUS",
            details={"field": field, "label": raw, "candidate_count": len(candidate_values),
                     "choices": bound.restrictions["enum_labels"],
                     "recovery": "copy value_input.choices[].input from field discovery"},
        )
    if matches:
        return matches[0]
    from wwise_waapi.business_fields import field_is_action_duration

    if field_is_action_duration(session, bound):
        matched = re.fullmatch(
            r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*"
            r"(ms|millisecond|milliseconds|s|sec|secs|second|seconds|秒)",
            raw.strip(),
            flags=re.IGNORECASE,
        )
        if matched is not None:
            value = float(matched.group(1))
            if matched.group(2).casefold() in {"ms", "millisecond", "milliseconds"}:
                value /= 1000.0
            if not math.isfinite(value):
                raise GatewayInputError(f"{field} requires a finite time value")
            return value
    return _parse_business_value(bound.value_type, raw, field=field)


def _new_control_input_business_value(args, session):
    """Parse the same closed class-field intent for both owned-input routes."""
    values = {}
    for handle, raw in args.new_control_input_field_value:
        if handle in values:
            raise GatewayInputError("Set each new Control Input property once")
        field = session.handles.bound_field(handle)
        values[handle] = _parse_bound_field_business_value(field, raw, field="new_control_input", session=session)
    return {"kind_handle": args.new_control_input_kind, "name": args.new_control_input_name,
        "field_values": values,
        **({"notes": args.new_control_input_notes} if args.new_control_input_notes is not None else {})}


def _parse_audio_import_business_fields(
    session: BusinessDeclarationSession,
    pairs: Sequence[Sequence[str]],
    *,
    switch_value: str | None = None,
    allow_switch_value_pair: bool = True,
    field_value_pairs: Sequence[Sequence[str]] = (),
    dialogue_event_handle: str | None = None,
    dialogue_event_parent_handle: str | None = None,
    dialogue_event_name: str | None = None,
    dialogue_condition: Sequence[Sequence[str]] = (),
    dialogue_probability: float | None = None,
    dialogue_weight: float | None = None,
    event_parent_handle: str | None = None,
    event_name: str | None = None,
    event_action: str | None = None,
) -> dict[str, Any]:
    raw_field_types = audio_import_business_contract(
        session.context.wwise_version
    )["field_value_types"]
    if not isinstance(raw_field_types, Mapping):  # pragma: no cover - Registry invariant
        raise GatewayInputError("audio import business field contract is invalid")
    field_types = dict(raw_field_types)
    fields: dict[str, Any] = {}
    literal_pairs = [*pairs]
    if switch_value is not None:
        literal_pairs.append(("switch_value", switch_value))
    generic_pair_count = len(pairs)
    for index, pair in enumerate(literal_pairs):
        if len(pair) != 2:
            raise GatewayInputError("business --field requires FIELD VALUE")
        name, raw = pair
        if (
            name == "switch_value"
            and not allow_switch_value_pair
            and index < generic_pair_count
        ):
            raise GatewayInputError(
                "Per-declaration switch_value requires the dedicated "
                "--switch-value business argument"
            )
        value_type = field_types.get(name)
        if value_type is None:
            raise GatewayInputError(
                f"Unknown audio import business field {name!r}; use a disclosed stable field"
            )
        if name in fields:
            raise GatewayInputError(f"Business field {name!r} was supplied twice")
        fields[name] = _parse_business_value(value_type, raw, field=name)
    if field_value_pairs:
        dynamic: dict[str, Any] = {}
        for pair in field_value_pairs:
            if len(pair) != 2:
                raise GatewayInputError(
                    "business --field-value requires FIELD_HANDLE VALUE"
                )
            handle, raw = pair
            if handle in dynamic:
                raise GatewayInputError("One Field Handle was supplied twice")
            bound = session.handles.bound_field(handle)
            dynamic[handle] = _parse_bound_field_business_value(
                bound,
                raw,
                field=bound.token,
                session=session,
            )
        fields["field_values"] = dynamic
    if dialogue_event_handle is not None or dialogue_event_parent_handle is not None or dialogue_event_name is not None or dialogue_condition or dialogue_probability is not None or dialogue_weight is not None:
        if dialogue_event_handle is not None:
            if dialogue_event_parent_handle is not None or dialogue_event_name is not None:
                raise GatewayInputError("Existing Dialogue Event handle cannot be combined with parent/name creation fields")
            fields["dialogue_event"] = {"event_handle":dialogue_event_handle}
        else:
            if dialogue_event_parent_handle is None or dialogue_event_name is None:
                raise GatewayInputError("Dialogue Event requires an existing --dialogue-event-handle or both creation parent/name fields")
            fields["dialogue_event"] = {"parent_handle": dialogue_event_parent_handle, "name": dialogue_event_name}
        if dialogue_condition:
            fields["dialogue_event"]["conditions"] = [{"group_handle": group, "value_handle": value} for group, value in dialogue_condition]
        for key, value in (("probability", dialogue_probability), ("weight", dialogue_weight)):
            if value is not None: fields["dialogue_event"][key] = value
    event_parts = (event_parent_handle, event_name, event_action)
    if any(value is not None for value in event_parts):
        if event_parent_handle is None or event_name is None:
            raise GatewayInputError(
                "Event creation requires --event-parent-handle and --event-name together"
            )
        fields["event"] = {
            "parent_handle": event_parent_handle,
            "name": event_name,
            "action": event_action or "Play",
        }
    return fields


def _parse_object_graph_business_fields(
    session: BusinessDeclarationSession,
    operation: str,
    pairs: Sequence[Sequence[str]],
    *,
    field_value_pairs: Sequence[Sequence[str]] = (),
) -> dict[str, Any]:
    declaration = operation_business_contract(operation, session.context.wwise_version)[
        "declaration"
    ]
    raw_field_types = declaration.get("field_value_types")
    if not isinstance(raw_field_types, Mapping):
        raise GatewayInputError("object graph business field contract is invalid")
    fields: dict[str, Any] = {}
    for pair in pairs:
        if len(pair) != 2:
            raise GatewayInputError("business --field requires FIELD VALUE")
        name, raw = pair
        value_type = raw_field_types.get(name)
        if not isinstance(value_type, str):
            raise GatewayInputError(
                f"Unknown object graph business field {name!r}; use a disclosed stable field"
            )
        if name in fields:
            raise GatewayInputError(f"Business field {name!r} was supplied twice")
        if name in {"music_playlist", "music_transitions"} and value_type == name:
            if name == "music_transitions":
                from wwise_waapi.music_transitions import MAX_BYTES
            else:
                from wwise_waapi.music_playlist import MAX_BYTES
            if len(raw.encode("utf-8")) > MAX_BYTES:
                raise GatewayInputError(name + " exceeds its UTF-8 byte limit")
            fields[name] = parse_json_object(raw, name)
        else:
            fields[name] = _parse_business_value(value_type, raw, field=name)
    if field_value_pairs:
        dynamic: dict[str, Any] = {}
        for pair in field_value_pairs:
            if len(pair) != 2:
                raise GatewayInputError(
                    "business --field-value requires FIELD_HANDLE VALUE"
                )
            handle, raw = pair
            if handle in dynamic:
                raise GatewayInputError("One Field Handle was supplied twice")
            bound = session.handles.bound_field(handle)
            if operation in {"object.create", "object.set"} and bound.field_kind == "reference" and raw.strip() == "null":
                dynamic[handle] = None
            elif operation in {"object.create", "object.set"} and bound.field_kind == "reference" and raw.lstrip().startswith("{"):
                try:
                    dynamic[handle] = json.loads(raw)
                except ValueError as exc:
                    raise GatewayInputError("Inline curve input requires a closed curve_points document") from exc
            elif operation in {"object.create", "object.set"} and bound.field_kind in {"reference", "list"} and raw.lstrip().startswith("["):
                try:
                    value = json.loads(raw)
                except ValueError as exc:
                    raise GatewayInputError("Reference arrays require a JSON array of bound object handles") from exc
                if not isinstance(value, list) or len(value) > 32 or not all(isinstance(item, str) for item in value):
                    raise GatewayInputError("Reference arrays require at most 32 bound object handles")
                dynamic[handle] = value
            else:
                dynamic[handle] = _parse_bound_field_business_value(
                    bound,
                    raw,
                    field="bound business field",
                    session=session,
                )
        fields["field_values"] = dynamic
    return fields


def dispatch_offline_business_draft_update(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> dict[str, Any]:
    store = OperationDraftStore(resolve_transaction_state_directory(args, env=env))
    inspected = store.inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if not operation_uses_business_declaration(
        inspected.operation,
        inspected.version,
    ):
        raise GatewayInputError("This Draft has no Business Declaration Adapter")
    adapter = business_adapter(inspected.operation)
    if not adapter.accepts_update_command(args.command):
        raise GatewayInputError(
            f"{inspected.operation} does not expose {args.command}"
        )
    if (
        getattr(args, "switch_value", None) is not None
        and adapter.family != "audio-import"
    ):
        raise GatewayInputError(
            "--switch-value is available only for audio.import business declarations"
        )
    raw_session = (
        inspected.composition.get("business_session")
        if inspected.composition is not None
        else None
    )
    if raw_session is None:
        raise GatewayInputError(
            "Bind one exact live project object before adding business declarations"
        )
    session = BusinessDeclarationSession.from_dict(raw_session)
    from wwise_waapi.object_graph_business import validate_object_graph_draft
    role_declaration = adapter.role_declaration
    if args.command == "draft-declare-import-batch":
        if adapter.family != "audio-import":
            raise GatewayInputError(
                "draft-declare-import-batch is available only for audio.import"
            )
        row_specs: dict[str, tuple[str, tuple[str, ...]]] = {}

        def add_row(
            declaration_id: str,
            form: str,
            values: tuple[str, ...],
        ) -> None:
            if declaration_id in row_specs:
                raise GatewayInputError(
                    f"Import batch declaration id {declaration_id!r} was supplied twice"
                )
            row_specs[declaration_id] = (form, values)

        for declaration_id, parent_handle, name, kind in args.new_root_row:
            add_row(
                declaration_id,
                "new-root",
                (parent_handle, name, kind),
            )
        for declaration_id, parent_id, name, kind in args.new_child_row:
            add_row(
                declaration_id,
                "new-child",
                (parent_id, name, kind),
            )
        for declaration_id, parent_reference, name, kind in args.new_row:
            add_row(
                declaration_id,
                "new-auto",
                (parent_reference, name, kind),
            )
        for declaration_id, object_handle in args.existing_row:
            add_row(declaration_id, "existing", (object_handle,))

        row_order = [
            declaration_id
            for group in args.row_order
            for declaration_id in (
                group if isinstance(group, list) else [group]
            )
        ]
        if (
            len(row_order) != len(set(row_order))
            or set(row_order) != set(row_specs)
        ):
            raise GatewayInputError(
                "Import batch row order must name every supplied declaration exactly once"
            )
        if len(row_order) > AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS:
            raise GatewayInputError(
                "Import batch commands accept at most "
                f"{AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS} rows; append another "
                "bounded chunk with the next response revision"
            )
        available_parent_ids = {
            row.declaration_id for row in session.declarations
        } | set(row_specs)
        for declaration_id, (form, values) in tuple(row_specs.items()):
            if form != "new-auto":
                continue
            parent_reference, name, kind = values
            row_specs[declaration_id] = (
                (
                    "new-child"
                    if parent_reference in available_parent_ids
                    else "new-root"
                ),
                (parent_reference, name, kind),
            )

        fields_by_id: dict[str, list[tuple[str, str]]] = {}
        field_values_by_id: dict[str, list[tuple[str, str]]] = {}
        switch_values: dict[str, str] = {}
        events: dict[str, tuple[str, str, str]] = {}
        for declaration_id, field_name, value in args.field:
            fields_by_id.setdefault(declaration_id, []).append(
                (field_name, value)
            )
        resolved_media_directory: Path | None = None
        if args.media_file and args.media_directory is None:
            prior_media_directories = {
                Path(str(row.fields["media_file"])).parent
                for row in session.declarations
                if "media_file" in row.fields
            }
            if len(prior_media_directories) != 1:
                raise GatewayInputError(
                    "Import batch media files require one absolute media directory "
                    "unless this Draft already has exactly one media directory"
                )
            resolved_media_directory = next(iter(prior_media_directories))
        if args.media_directory is not None and not args.media_file:
            raise GatewayInputError(
                "Import batch media directory requires at least one media file"
            )
        media_file_ids: set[str] = set()
        if args.media_file:
            media_directory = resolved_media_directory or Path(args.media_directory)
            if (
                not media_directory.is_absolute()
                or ".." in media_directory.parts
                or not media_directory.is_dir()
            ):
                raise GatewayInputError(
                    "Import batch media directory must be one existing absolute directory without traversal"
                )
            for declaration_id, file_name in args.media_file:
                if (
                    not file_name
                    or file_name in {".", ".."}
                    or "/" in file_name
                    or "\\" in file_name
                    or "\x00" in file_name
                ):
                    raise GatewayInputError(
                        "Import batch media file name must be one leaf name without separators or traversal"
                    )
                if declaration_id in media_file_ids:
                    raise GatewayInputError(
                        f"Import batch media file for {declaration_id!r} was supplied twice"
                    )
                if any(
                    field_name == "media_file"
                    for field_name, _value in fields_by_id.get(
                        declaration_id,
                        [],
                    )
                ):
                    raise GatewayInputError(
                        f"Import batch media file for {declaration_id!r} has two transports"
                    )
                media_file_ids.add(declaration_id)
                fields_by_id.setdefault(declaration_id, []).append(
                    ("media_file", str(media_directory / file_name))
                )
        for declaration_id, field_handle, value in args.field_value:
            field_values_by_id.setdefault(declaration_id, []).append(
                (field_handle, value)
            )
        for declaration_id, value in args.switch_value:
            if declaration_id in switch_values:
                raise GatewayInputError(
                    f"Import batch Switch value for {declaration_id!r} was supplied twice"
                )
            switch_values[declaration_id] = value
        for declaration_id, parent_handle, name, action in args.event:
            if declaration_id in events:
                raise GatewayInputError(
                    f"Import batch Event for {declaration_id!r} was supplied twice"
                )
            if action not in {"Play", "Stop", "Pause", "Resume", "Break", "Seek"}:
                raise GatewayInputError(
                    f"Import batch Event action {action!r} is not supported"
                )
            events[declaration_id] = (parent_handle, name, action)

        supplied_fact_ids = (
            set(fields_by_id)
            | set(field_values_by_id)
            | set(switch_values)
            | set(events)
        )
        unknown_fact_ids = supplied_fact_ids - set(row_specs)
        if unknown_fact_ids:
            raise GatewayInputError(
                "Import batch fields reference an unknown declaration id"
            )

        def update(
            current: BusinessDeclarationSession,
        ) -> BusinessDeclarationSession:
            candidate = current
            for declaration_id in row_order:
                form, values = row_specs[declaration_id]
                event = events.get(declaration_id)
                fields = _parse_audio_import_business_fields(
                    candidate,
                    fields_by_id.get(declaration_id, []),
                    switch_value=switch_values.get(declaration_id),
                    allow_switch_value_pair=False,
                    field_value_pairs=field_values_by_id.get(
                        declaration_id,
                        [],
                    ),
                    event_parent_handle=None if event is None else event[0],
                    event_name=None if event is None else event[1],
                    event_action=None if event is None else event[2],
                )
                if form == "new-root":
                    parent_handle, name, kind = values
                    target = NewDescendantTarget(
                        parent_handle=parent_handle,
                        name=name,
                        kind=kind,
                    )
                    candidate = candidate.with_new_declaration(
                        declaration_id=declaration_id,
                        target=target,
                        fields=fields,
                    )
                elif form == "new-child":
                    parent_id, name, kind = values
                    parent_matches = [
                        row
                        for row in candidate.declarations
                        if row.declaration_id == parent_id
                    ]
                    if len(parent_matches) != 1:
                        raise business_repair(
                            "BATCH_PARENT_NOT_AVAILABLE",
                            field="parent_declaration_id",
                            draft_revision=current.revision,
                            action=(
                                "put each parent before its children in --row-order"
                            ),
                        )
                    candidate = candidate.with_new_declaration(
                        declaration_id=declaration_id,
                        target=NewDescendantTarget(
                            parent_handle=parent_matches[0].result_handle,
                            name=name,
                            kind=kind,
                        ),
                        fields=fields,
                    )
                else:
                    (object_handle,) = values
                    candidate = candidate.with_existing_declaration(
                        declaration_id=declaration_id,
                        target=ExistingObjectTarget(object_handle),
                        fields=fields,
                    )
            adapter.materialize(candidate)
            return candidate

        event_type = "declaration.batch-added"
    elif args.command == "draft-add-media":
        media_row = {
            name: value
            for name, value in (
                ("media_file", args.media_file),
                ("inline_wav", args.inline_wav),
                ("kind", args.kind),
                ("language", args.language),
                ("originals_subfolder", args.originals_subfolder),
                ("add_to_source_control", args.media_add_to_source_control),
            )
            if value is not None
        }

        def update(
            current: BusinessDeclarationSession,
        ) -> BusinessDeclarationSession:
            matches = [
                row
                for row in current.declarations
                if row.declaration_id == args.declaration_id
            ]
            if len(matches) != 1:
                raise business_repair(
                    "DECLARATION_NOT_AVAILABLE",
                    field="declaration_id",
                    draft_revision=current.revision,
                    action="use one declaration id from the current task",
                )
            fields = dict(matches[0].fields)
            raw_media = fields.get("media_files", [])
            if not isinstance(raw_media, list):  # pragma: no cover - state invariant
                raise RuntimeError("business media_files state must be a list")
            fields["media_files"] = [*raw_media, media_row]
            candidate = current.revise_declaration(
                declaration_id=args.declaration_id,
                fields=fields,
            )
            adapter.materialize(candidate)
            return candidate

        event_type = "declaration.revised"
    elif args.command == "draft-clear-object-list":
        existing = [
            row
            for row in session.declarations
            if row.declaration_id == args.declaration_id
        ]
        if len(existing) > 1:  # pragma: no cover - session invariant
            raise RuntimeError("business declaration id is not unique")

        def update(
            current: BusinessDeclarationSession,
        ) -> BusinessDeclarationSession:
            matches = [
                row
                for row in current.declarations
                if row.declaration_id == args.declaration_id
            ]
            if not matches:
                candidate = current.with_existing_declaration(
                    declaration_id=args.declaration_id,
                    target=ExistingObjectTarget(args.object_handle),
                    fields={
                        "clear_object_lists": [args.list_name],
                        "list_behavior": "replace-all",
                    },
                )
            else:
                row = matches[0]
                exact_owner = (
                    row.target.object_handle if isinstance(row.target, ExistingObjectTarget) else row.result_handle
                )
                if exact_owner != args.object_handle:
                    raise business_repair(
                        "DECLARATION_TARGET_MISMATCH",
                        field="object_handle",
                        draft_revision=current.revision,
                        action="reuse this declaration id only for its exact bound or planned owner",
                    )
                fields = dict(row.fields)
                raw_names = fields.get("clear_object_lists", [])
                if not isinstance(raw_names, list):  # pragma: no cover
                    raise RuntimeError("clear_object_lists state must be a list")
                fields["clear_object_lists"] = [*raw_names, args.list_name]
                fields["list_behavior"] = "replace-all"
                candidate = current.revise_declaration(
                    declaration_id=args.declaration_id,
                    fields=fields,
                )
            adapter.materialize(candidate)
            return candidate

        event_type = "declaration.revised" if existing else "declaration.added"
    elif args.command == "draft-declare-field-change":
        bound_field = session.handles.bound_field(args.field_handle)
        fields: dict[str, Any] = {"field_handle": args.field_handle}
        if args.new_control_input_kind is not None:
            if inspected.operation != "object.set":
                raise GatewayInputError("New owned ControlInput replacement uses the disclosed object.set Business Draft")
            fields = {"field_values": {args.field_handle: {"new_control_input_business":
                _new_control_input_business_value(args, session)}}}
        elif args.new_control_input_name is not None or args.new_control_input_notes is not None or args.new_control_input_field_value:
            raise GatewayInputError("New Control Input fields require --new-control-input-kind")
        elif inspected.operation == "object.set":
            raise GatewayInputError("The graph field-change outcome requires one new owned ControlInput")
        elif args.business_value is not None:
            fields["business_value"] = _parse_bound_field_business_value(
                bound_field,
                args.business_value,
                field="business_value",
                session=session,
            )
        elif args.target_handle is not None:
            fields["reference_outcome"] = args.target_handle
        elif args.clear_reference:
            fields["reference_outcome"] = "clear"
        elif args.link_state is not None:
            fields["link_state"] = args.link_state
        else:  # pragma: no cover - argparse requires one outcome
            raise GatewayInputError("Field change requires one business outcome")

        def update(
            current: BusinessDeclarationSession,
        ) -> BusinessDeclarationSession:
            candidate = current.with_existing_declaration(
                declaration_id="change",
                target=ExistingObjectTarget(args.object_handle),
                fields=fields,
            )
            adapter.materialize(candidate)
            return candidate

        event_type = "declaration.added"
    elif args.command == "draft-declare-rtpc":
        points: list[dict[str, Any]] = []
        for index, (raw_x, raw_y, shape) in enumerate(args.point):
            try:
                x = float(raw_x)
                y = float(raw_y)
            except ValueError as exc:
                raise GatewayInputError(
                    f"RTPC point {index} requires finite numeric X and Y values"
                ) from exc
            if not math.isfinite(x) or not math.isfinite(y):
                raise GatewayInputError(
                    f"RTPC point {index} requires finite numeric X and Y values"
                )
            points.append(
                {
                    "x": int(x) if x.is_integer() else x,
                    "y": int(y) if y.is_integer() else y,
                    "shape": shape,
                }
            )
        input_fields = {"control_input_handle": args.control_input_handle}
        if args.new_control_input_kind is not None:
            input_fields = {"new_control_input": _new_control_input_business_value(args, session)}
        elif (args.new_control_input_name is not None or args.new_control_input_notes is not None
              or args.new_control_input_field_value):
            raise GatewayInputError("New Control Input fields require --new-control-input-kind")
        fields = {
            **input_fields,
            "curve_points": points,
            "field_handle": args.field_handle,
            **({} if args.mode is None else {"mode": args.mode}),
            **({} if args.notes is None else {"notes": args.notes}),
        }

        def update(
            current: BusinessDeclarationSession,
        ) -> BusinessDeclarationSession:
            if inspected.operation == "object.set":
                if args.declaration_id is None:
                    raise GatewayInputError("Graph RTPC declarations require --declaration-id")
                candidate = current.with_rtpc_declaration(declaration_id=args.declaration_id,
                    owner_handle=args.object_handle, fields=fields)
            else:
                if args.declaration_id is not None:
                    raise GatewayInputError("--declaration-id belongs to graph RTPC declarations")
                candidate = current.with_existing_declaration(
                    declaration_id="rtpc", target=ExistingObjectTarget(args.object_handle), fields=fields)
            adapter.materialize(candidate)
            return candidate

        event_type = "declaration.added"
    elif args.command == "draft-declare-object-change":
        lifecycle_contract = adapter.contract(inspected.version)
        lifecycle_roles = list(lifecycle_contract["binding"]["roles"])
        lifecycle_handles = _object_lifecycle_handles_by_role(
            session,
            lifecycle_roles,
        )
        missing_roles = [
            role for role in lifecycle_roles if role not in lifecycle_handles
        ]
        if missing_roles:
            raise GatewayInputError(
                "Bind every disclosed object-lifecycle role before declaration: "
                + ", ".join(missing_roles)
            )
        fields = {
            name: value
            for name, value in (
                ("new_name", args.new_name),
                ("notes", args.notes),
                ("name_conflict", args.name_conflict),
                ("add_to_source_control", args.add_to_source_control),
                ("verify_saved_source", args.verify_saved_source),
                (
                    "check_out_from_source_control",
                    args.check_out_from_source_control,
                ),
            )
            if value is not None
        }
        if "parent" in lifecycle_handles:
            fields["parent_handle"] = lifecycle_handles["parent"]

        def update(
            current: BusinessDeclarationSession,
        ) -> BusinessDeclarationSession:
            candidate = current.with_existing_declaration(
                declaration_id="change",
                target=ExistingObjectTarget(lifecycle_handles["object"]),
                fields=fields,
            )
            adapter.materialize(candidate)
            return candidate

        event_type = "declaration.added"
    elif (
        role_declaration is not None
        and args.command == role_declaration.command
    ):
        values = {
            name: getattr(args, name)
            for name in role_declaration.required_fields
        }

        def update(
            current: BusinessDeclarationSession,
        ) -> BusinessDeclarationSession:
            candidate = role_declaration.update(current, values)
            adapter.materialize(candidate)
            return candidate

        event_type = "declaration.added"
    elif args.command == "draft-business-configure":
        settings: dict[str, Any] = {}
        if adapter.family == "object-creation-graph":
            names = (
                (
                    "add_to_source_control",
                    "list_behavior",
                    "name_conflict",
                    "platform",
                    "voice_source_completion",
                )
                if inspected.operation == "object.set"
                else (
                    "add_to_source_control",
                    "name_conflict",
                    "platform",
                    "replace_owner_handle",
                )
            )
            for name in names:
                value = getattr(args, name)
                if value is not None:
                    settings[name] = value
        else:
            defaults = _parse_audio_import_business_fields(
                session,
                args.default,
                field_value_pairs=args.default_field_value,
                event_parent_handle=args.default_event_parent_handle,
                event_name=args.default_event_name,
                event_action=args.default_event_action,
            )
            if args.mode is not None:
                settings["mode"] = args.mode
            if args.add_to_source_control is not None:
                settings["add_to_source_control"] = args.add_to_source_control
            if args.check_out_from_source_control is not None:
                settings["check_out_from_source_control"] = (
                    args.check_out_from_source_control
                )
            if defaults:
                settings["defaults"] = defaults
        if not settings:
            raise GatewayInputError(
                "Business configuration requires at least one explicit batch setting"
            )
        def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
            # Choosing transaction shape must not erase previously supplied
            # graph settings; ordinary configuration replacement stays intact.
            chosen = ({**current.settings, **settings} if "voice_source_completion" in settings else settings)
            candidate = current.with_settings(chosen)
            if adapter.family == "object-creation-graph" and candidate.declarations:
                validate_object_graph_draft(inspected.operation, candidate)
            return candidate

        event_type = "settings.revised"
    elif args.command == "draft-remove-declaration":
        def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
            candidate = current.remove_declaration(args.declaration_id)
            if adapter.family == "object-creation-graph":
                validate_object_graph_draft(inspected.operation, candidate)
            return candidate

        event_type = "declaration.removed"
    else:
        fields = (
            _parse_object_graph_business_fields(
                session,
                inspected.operation,
                args.field,
                field_value_pairs=args.field_value,
            )
            if adapter.family == "object-creation-graph"
            else _parse_audio_import_business_fields(
                session,
                args.field,
                switch_value=args.switch_value,
                allow_switch_value_pair=False,
                field_value_pairs=args.field_value,
                dialogue_event_handle=args.dialogue_event_handle,
                dialogue_event_parent_handle=args.dialogue_event_parent_handle,
                dialogue_event_name=args.dialogue_event_name,
                dialogue_condition=args.dialogue_condition,
                dialogue_probability=args.dialogue_probability,
                dialogue_weight=args.dialogue_weight,
                event_parent_handle=args.event_parent_handle,
                event_name=args.event_name,
                event_action=args.event_action,
            )
        )
        if args.command == "draft-declare-new":
            def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
                candidate = current.with_new_declaration(
                    declaration_id=args.declaration_id,
                    target=(AnonymousListTarget if args.name is None else NewDescendantTarget)(
                        parent_handle=args.parent_handle,
                        name="" if args.name is None else args.name,
                        kind=args.kind,
                    ),
                    fields=fields,
                )
                if adapter.family == "object-creation-graph":
                    validate_object_graph_draft(inspected.operation, candidate)
                return candidate

            event_type = "declaration.added"
        elif args.command == "draft-declare-existing":
            def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
                candidate = current.with_existing_declaration(
                    declaration_id=args.declaration_id,
                    target=ExistingObjectTarget(args.object_handle),
                    fields=fields,
                )
                if adapter.family == "object-creation-graph":
                    validate_object_graph_draft(inspected.operation, candidate)
                return candidate

            event_type = "declaration.added"
        else:
            def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
                candidate = current.revise_declaration(
                    declaration_id=args.declaration_id,
                    fields=fields,
                )
                if adapter.family == "object-creation-graph":
                    validate_object_graph_draft(inspected.operation, candidate)
                return candidate

            event_type = "declaration.revised"
    schema_digest = operation_draft_schema_digest(
        inspected.operation,
        inspected.version,
    )
    composer_digest = operation_composer_digest(
        inspected.operation,
        inspected.version,
    )
    record = store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        context=session.context,
        update=update,
        event_type=event_type,
    )
    return operation_draft_payload(
        args.command,
        record,
        state_dir=args.state_dir,
        prior_record=inspected,
        task_authority=args.task_authority,
    )


def dispatch_business_soundbank_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind and validate one complete SoundBank plan without dispatching it."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if not adapter.accepts_update_command(args.command):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the SoundBank plan binding."
        )
    try:
        plan = soundbank_plan_from_namespace(
            args,
            operation=binding.record.operation,
        )
    except SoundBankBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        candidate = current.with_settings({"soundbank_plan": plan})
        adapter.materialize(candidate)
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def dispatch_business_exact_artifact_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind one exact artifact plan without exposing its native loader."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if (
        pending.operation == "lua.executeCliFile"
        and live_info.get("isCommandLine") is not True
    ):
        return command_line_host_required_payload(
            command=args.command,
            live_info=live_info,
            common=common,
            operation=pending.operation,
        )

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if not adapter.accepts_update_command(args.command):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the artifact plan binding."
        )
    try:
        plan = exact_artifact_plan_from_namespace(
            args,
            operation=binding.record.operation,
        )
    except ExactArtifactBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        provisional = current.with_settings({"artifact_plan": plan})
        request = adapter.materialize(provisional)
        settings: dict[str, Any] = {"artifact_plan": plan}
        evidence = exact_artifact_evidence_from_request(
            binding.record.operation,
            request,
        )
        if evidence is not None:
            settings["artifact_evidence"] = evidence
        candidate = current.with_settings(settings)
        adapter.materialize(candidate)
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def dispatch_business_cli_console_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind one complete high-level CLI/Console plan to the live host."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if live_info.get("isCommandLine") is not True:
        return command_line_host_required_payload(
            command=args.command,
            live_info=live_info,
            common=common,
            operation=pending.operation,
        )
    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
        allow_no_project=pending.operation in CONSOLE_PROJECT_LOAD_URIS,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "cli-console-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the CLI/Console plan binding."
        )
    try:
        plan = cli_console_plan_from_namespace(
            args,
            operation=binding.record.operation,
            version=detected_version,
        )
    except CliConsoleBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(
        current: BusinessDeclarationSession,
    ) -> BusinessDeclarationSession:
        candidate = current.with_settings({"cli_console_plan": plan})
        adapter.materialize(candidate)
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def dispatch_business_host_ui_debug_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind one complete test-tone or Authoring-project business plan."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if (
        pending.operation.startswith("ak.wwise.ui.project.")
        and live_info.get("isCommandLine") is not False
    ):
        return authoring_host_required_payload(
            api=None,
            command=args.command,
            live_info=live_info,
            common=common,
            operation=pending.operation,
        )
    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
        allow_no_project=pending.operation in {
            "ak.wwise.ui.project.create",
            "ak.wwise.ui.project.open",
            "ak.wwise.ui.project.close",
        },
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "host-ui-debug-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the host/UI/Debug plan binding."
        )
    try:
        plan = host_ui_debug_plan_from_namespace(
            args,
            operation=binding.record.operation,
            version=detected_version,
        )
    except HostUiDebugBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({"host_ui_debug_plan": plan})
        materialized = parse_operation_request(
            adapter.materialize(candidate), expected_version=detected_version).as_dict()
        transaction_verify_terminal_budget(materialized)
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def dispatch_business_authoring_ui_update(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one closed Authoring UI plan stage on an Authoring host."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    pending = OperationDraftStore(state_dir).inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if live_info.get("isCommandLine") is not False:
        return authoring_host_required_payload(
            api=None,
            command=args.command,
            live_info=live_info,
            common=common,
            operation=pending.operation,
        )
    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "authoring-ui-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the Authoring UI plan binding."
        )
    try:
        if args.command == "draft-declare-ui-plan":
            plan = authoring_ui_plan_from_namespace(
                args,
                operation=binding.record.operation,
            )

            def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
                candidate = current.with_settings({"ui_plan": plan})
                validate_authoring_ui_business_session(
                    binding.record.operation,
                    candidate,
                )
                if adapter.is_complete(candidate):
                    parse_operation_request(
                        adapter.materialize(candidate),
                        expected_version=detected_version,
                    )
                return candidate

        else:
            if binding.record.operation != "ui.commands.register":
                raise GatewayInputError(
                    "draft-add-ui-command is available only for ui.commands.register"
                )
            command = authoring_ui_command_from_namespace(args)

            def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
                candidate = append_authoring_ui_command(current, command)
                validate_authoring_ui_business_session(
                    binding.record.operation,
                    candidate,
                )
                if adapter.is_complete(candidate):
                    parse_operation_request(
                        adapter.materialize(candidate),
                        expected_version=detected_version,
                    )
                return candidate

    except AuthoringUiBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc
    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def dispatch_business_debug_intent(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Record one closed Debug business intent without native request fields."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "debug-host-control" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    session = (
        BusinessDeclarationSession.create(binding.context)
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    if session.context != binding.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the Debug intent binding."
        )
    try:
        intent = debug_intent_from_namespace(
            args,
            operation=binding.record.operation,
        )
    except DebugBusinessCliError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings({"debug_intent": intent})
        parse_operation_request(
            adapter.materialize(candidate),
            expected_version=detected_version,
        )
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def dispatch_business_compound_undo_plan(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Snapshot one ordered list of already checked child Business Drafts."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if adapter.family != "compound-undo-business" or not adapter.accepts_update_command(
        args.command
    ):
        raise GatewayInputError(
            f"{binding.record.operation} does not expose {args.command}"
        )
    child_bindings = args.child_draft
    if (
        not isinstance(child_bindings, list)
        or not 1 <= len(child_bindings) <= UNDO_GROUP_MAX_CALLS
    ):
        raise GatewayInputError(
            "Compound Undo requires between 1 and "
            f"{UNDO_GROUP_MAX_CALLS} checked child Drafts"
        )
    current_project_guard = build_project_guard(
        endpoint=common["endpoint"],
        version=detected_version,
        live_info=live_info,
        project=binding.project,
    )
    try:
        checked_child_bindings = tuple(
            CheckedChildDraftBinding.from_cli_pair(pair, index=index)
            for index, pair in enumerate(child_bindings)
        )
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc
    try:
        snapshots = snapshot_checked_compound_undo_children(
            CompoundUndoSnapshotScope(
                store=binding.store,
                parent_draft_id=binding.record.draft_id,
                parent_intent=binding.record.intent,
                parent_task_authority=args.task_authority,
                parent_revision=binding.record.revision,
                parent_context=binding.context,
                project_guard=current_project_guard,
                version=detected_version,
                schema_digest_for=operation_draft_schema_digest,
                composer_digest_for=operation_composer_digest,
            ),
            checked_child_bindings,
        )
    except ValueError as exc:
        raise GatewayInputError(str(exc)) from exc

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate = current.with_settings(
            {
                "undo_plan": {
                    "display_name": args.display_name,
                    "children": snapshots,
                    **({"failure_cancellation": args.failure_cancellation}
                       if args.failure_cancellation is not None else {}),
                }
            }
        )
        parse_operation_request(
            adapter.materialize(candidate),
            expected_version=detected_version,
        )
        return candidate

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="settings.revised",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
        }
    )
    return payload


def _business_context_from_live(
    *,
    task_authority: str,
    project: Mapping[str, Any],
    detected_version: str,
    live_info: Mapping[str, Any],
) -> BusinessContext:
    version = live_info.get("version")
    display_name = version.get("displayName") if isinstance(version, Mapping) else None
    if not isinstance(display_name, str) or not display_name:
        raise GatewayResultShapeError(
            "Live Wwise build identity is unavailable for business handle binding.",
            details={"required_field": "version.displayName"},
            error_code="INVALID_STATUS_RESULT",
        )
    return BusinessContext.create(
        task_authority=task_authority,
        project_id=str(project["id"]),
        project_path=str(project["path"]),
        wwise_version=detected_version,
        wwise_build=display_name,
    )


def _business_context_without_project(
    *,
    task_authority: str,
    detected_version: str,
    live_info: Mapping[str, Any],
) -> BusinessContext:
    """Bind a project-transition-only declaration while no project is open.

    The host/UI project adapters do not expose object or field handles. Their
    immutable transaction Preview captures the real ``state=none`` project
    guard later, so this private sentinel cannot stand in for live project
    identity in a mutation or verifier.
    """

    version = live_info.get("version")
    display_name = version.get("displayName") if isinstance(version, Mapping) else None
    if not isinstance(display_name, str) or not display_name:
        raise GatewayResultShapeError(
            "Live Wwise build identity is unavailable for business handle binding.",
            details={"required_field": "version.displayName"},
            error_code="INVALID_STATUS_RESULT",
        )
    return BusinessContext.create(
        task_authority=task_authority,
        project_id="waapi-skill:no-current-project",
        project_path="waapi-skill:no-current-project",
        wwise_version=detected_version,
        wwise_build=display_name,
    )


def _runtime_transport_context_from_live(
    *,
    endpoint: Mapping[str, Any],
    project: Mapping[str, Any],
    detected_version: str,
    live_info: Mapping[str, Any],
) -> RuntimeTransportContext:
    version = live_info.get("version")
    display_name = version.get("displayName") if isinstance(version, Mapping) else None
    endpoint_url = endpoint.get("url")
    if not isinstance(endpoint_url, str) or not endpoint_url:
        host = endpoint.get("host")
        port = endpoint.get("port")
        if not isinstance(host, str) or isinstance(port, bool) or not isinstance(port, int):
            raise GatewayResultShapeError(
                "Live endpoint identity is unavailable for transport handle binding.",
                details={"required_fields": ["endpoint.url", "endpoint.host", "endpoint.port"],
                    "binding": "runtime_transport_context"},
                error_code="INVALID_STATUS_RESULT",
            )
        endpoint_url = f"ws://{host}:{port}/waapi"
    if not isinstance(display_name, str) or not display_name:
        raise GatewayResultShapeError(
            "Live Wwise build identity is unavailable for transport handle binding.",
            details={"required_field": "version.displayName", "binding": "runtime_transport_context"},
            error_code="INVALID_STATUS_RESULT",
        )
    return RuntimeTransportContext(
        endpoint_url=endpoint_url,
        project_id=str(project["id"]),
        project_path=str(project["path"]),
        wwise_version=detected_version,
        wwise_build=display_name,
    )


def _runtime_game_object_context_from_live(
    *,
    endpoint: Mapping[str, Any],
    project: Mapping[str, Any],
    detected_version: str,
    live_info: Mapping[str, Any],
) -> RuntimeGameObjectContext:
    transport_context = _runtime_transport_context_from_live(
        endpoint=endpoint,
        project=project,
        detected_version=detected_version,
        live_info=live_info,
    )
    return RuntimeGameObjectContext(
        endpoint_url=transport_context.endpoint_url,
        project_id=transport_context.project_id,
        project_path=transport_context.project_path,
        wwise_version=transport_context.wwise_version,
        wwise_build=transport_context.wwise_build,
    )


@dataclass(frozen=True, slots=True)
class _BusinessObjectSelector:
    request: Mapping[str, Any]
    kind: str
    expected_id: str | None = None
    expected_path: str | None = None
    expected_type: str | None = None
    expected_name: str | None = None
    expected_class_id: int | None = None


def _business_object_selector_from_namespace(
    args: argparse.Namespace,
) -> _BusinessObjectSelector:
    if getattr(args, "created_result_handle", None) is not None and args.verified_created_from is None:
        raise GatewayInputError("A created result handle requires its exact --verified-created-from transaction")
    parent_supplied = (
        args.parent_id is not None or args.parent_path_segment is not None
    )
    if (
        args.direct_child_type is None
        and args.scoped_child_name is None
        and parent_supplied
    ):
        raise GatewayInputError(
            "Business object parent selectors require --direct-child-type or "
            "--scoped-child-name."
        )
    if args.scoped_child_name is not None:
        if args.parent_path_segment is None or args.parent_id is not None:
            raise GatewayInputError(
                "Business scoped-child binding requires one complete parent path."
            )
        complete_path = _business_object_path_from_segments(
            [*args.parent_path_segment, args.scoped_child_name]
        )
        return _BusinessObjectSelector(
            request={"from": {"path": [complete_path]}},
            kind="scoped-child",
            expected_path=complete_path,
            expected_name=args.scoped_child_name,
        )
    if args.verified_created_from is not None:
        return _BusinessObjectSelector(request={}, kind="verified-created-root")
    if args.object_id is not None:
        if not _canonical_guid(args.object_id):
            raise GatewayInputError(
                "Business object --object-id must be one canonical Wwise GUID."
            )
        return _BusinessObjectSelector(
            request={"from": {"id": [args.object_id]}},
            kind="id",
            expected_id=args.object_id,
        )
    if args.object_path_segment is not None:
        raw_identity = {
            "kind": "path",
            "value": _business_object_path_from_segments(
                args.object_path_segment
            ),
        }
    elif args.exact_type_name is not None:
        raw_identity = {
            "kind": "exact-type-name",
            "type": args.exact_type_name[0],
            "name": args.exact_type_name[1],
        }
    elif args.event_action_of_path_segment is not None:
        raw_identity = {
            "kind": "direct-child",
            "type": "Action",
            "parent": {
                "kind": "path",
                "value": _business_object_path_from_segments(
                    args.event_action_of_path_segment
                ),
            },
        }
    elif args.direct_child_type is not None:
        if args.parent_id is not None:
            if not _canonical_guid(args.parent_id):
                raise GatewayInputError(
                    "Business direct-child --parent-id must be one canonical Wwise GUID."
                )
            parent = {"kind": "id", "value": args.parent_id}
        elif args.parent_path_segment is not None:
            parent = {
                "kind": "path",
                "value": _business_object_path_from_segments(
                    args.parent_path_segment
                ),
            }
        else:
            raise GatewayInputError(
                "Business direct-child binding requires one parent id or path."
            )
        raw_identity = {
            "kind": "direct-child",
            "type": args.direct_child_type,
            "parent": parent,
        }
    else:  # pragma: no cover - argparse requires exactly one selector
        raise GatewayInputError(
            "Business object binding requires an exact GUID, literal path "
            "segments, typed name, or direct-child type plus parent"
        )
    try:
        identity = normalize_object_identity(
            raw_identity,
            path="draft-bind-object.selector",
        )
    except ObjectOperationContractError as exc:
        raise GatewayInputError(str(exc)) from exc
    if identity.kind == "path":
        assert identity.value is not None
        request: Mapping[str, Any] = {"from": {"path": [identity.value]}}
    elif identity.kind == "direct-child":
        assert identity.type is not None and identity.parent is not None
        parent_literal = identity.parent.value
        assert isinstance(parent_literal, (str, int)) and not isinstance(
            parent_literal, bool
        )
        try:
            request = {
                "waql": (
                    f"from object {quote_waql_literal(str(parent_literal))} "
                    "select children where type = "
                    f"{quote_waql_literal(identity.type)} take 2"
                )
            }
        except ValueError as exc:
            raise GatewayInputError(
                "Business direct-child selector contains an unsupported literal."
            ) from exc
    else:
        assert identity.type is not None and identity.name is not None
        request = {
            "waql": (
                f"from type {identity.type} where name = "
                f"{quote_waql_literal(identity.name)} take 2"
            )
        }
    return _BusinessObjectSelector(
        request=request,
        kind=identity.kind,
        expected_path=(
            str(identity.value) if identity.kind == "path" else None
        ),
        expected_type=identity.type,
        expected_name=identity.name,
    )


def preflight_business_object_binding_input(args: argparse.Namespace) -> None:
    """Materialize one closed identity before opening a live client."""

    args._business_object_selector = (  # noqa: SLF001 - argparse namespace cache
        _business_object_selector_from_namespace(args)
    )


@dataclass(frozen=True, slots=True)
class _BusinessBinding:
    state_dir: Path
    store: OperationDraftStore
    record: OperationDraftRecord
    project: Mapping[str, Any]
    project_call: Any
    context: BusinessContext
    read_call: Callable[[str, Mapping[str, Any], Mapping[str, Any]], Mapping[str, Any]]


def _open_business_binding(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    allow_no_project: bool = False,
) -> _BusinessBinding:
    state_dir = resolve_transaction_state_directory(args, env=env)
    store = OperationDraftStore(state_dir)
    record = store.inspect(args.draft_id, task_authority=args.task_authority)
    if not operation_uses_business_declaration(
        record.operation,
        record.version,
    ):
        raise GatewayInputError("This Draft has no Business Declaration Adapter")
    if record.version != detected_version:
        raise OperationDraftBindingDrift(
            "Operation Draft version does not match the connected Wwise version."
        )
    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
        allow_none=allow_no_project,
        no_project_operation=record.operation,
        live_info=live_info,
    )
    record = attest_draft_live_connection(
        args, env=env, live_info=live_info, project=project,
    )
    if project is None:
        if not allow_no_project:  # pragma: no cover - current_project is strict above
            raise GatewayInputError("A live Wwise project is required")
        context = _business_context_without_project(
            task_authority=args.task_authority,
            detected_version=detected_version,
            live_info=live_info,
        )
        # Only project transition business adapters can reach this sentinel,
        # and none consumes ``binding.project``. Keeping the dataclass shape
        # closed avoids making project identity optional for every other adapter.
        bound_project: Mapping[str, Any] = {
            "id": context.project_id,
            "path": context.project_path,
        }
    else:
        context = _business_context_from_live(
            task_authority=args.task_authority,
            project=project,
            detected_version=detected_version,
            live_info=live_info,
        )
        bound_project = project
    return _BusinessBinding(
        state_dir=state_dir,
        store=store,
        record=record,
        project=bound_project,
        project_call=project_call,
        context=context,
        read_call=transaction_read_call(
            dispatcher,
            connection=connection,
            version=detected_version,
        ),
    )


def _verified_created_root_identity(verification: Mapping[str, Any]) -> dict[str, str] | None:
    from wwise_waapi.creation_observations import verified_created_root_identity
    return verified_created_root_identity(verification)


def _created_root_business_result(verification: Mapping[str, Any], transaction_id: str) -> dict[str, Any]:
    identity = _verified_created_root_identity(verification)
    from wwise_waapi.creation_observations import verified_created_objects
    owned_roots = [row for row in verified_created_objects(verification)
        if row.get("request_path") == "$" and row.get("list_name") == "Playlist"
        and row.get("class_id") == 5636096 and row.get("name_role") == "declaration_label" and "owner_id" in row]
    if identity is None and len(owned_roots) == 1:
        return {"contract": "waapi-skill.verified-created-owned-list/v1", "identity_status": "verified_owned_list_member",
            "verified_root": None, "verified_member": owned_roots[0]["object"], "configuration_complete": True,
            "configuration_operations": ["object.setReference", "object.setNotes"],
            "configuration_binding": {"append": ["--object-id", owned_roots[0]["object"]["id"]],
                "requires_separate_Draft_and_Preview": True}, "repeat_creation": False}
    return {
        "contract": "waapi-skill.verified-created-root/v1",
        "identity_status": "verified" if identity is not None else "unavailable",
        "verified_root": identity,
        "configuration_complete": verification.get("business_state_verified") is True,
        "configuration_complete_scope": "this_creation_declaration_only_followup_fields_require_separate_verification",
        "next_change": "bind_the_verified_creation_transaction_and_revalidate_live_name_type_path",
        "configuration_binding": {"selector": "--verified-created-from", "transaction_id": transaction_id,
                                  "scope": "created_root_only", "requires_separate_Draft_and_Preview": True},
        "repeat_creation": False,
    }


def dispatch_switch_child_context_binding(args, *, env, connection, detected_version, live_info, dispatcher, common):
    from wwise_waapi.switch_child_context import capture
    binding = _open_business_binding(args, env=env, connection=connection, detected_version=detected_version,
        live_info=live_info, dispatcher=dispatcher)
    if binding.record.operation != "object.setProperty":
        raise GatewayInputError("Switch child context targets are reviewed for object.setProperty only")
    session = BusinessDeclarationSession.from_dict(binding.record.composition["business_session"])
    owner = session.handles.resolve_object(args.owner_handle)
    child = session.handles.resolve_object(args.child_handle)
    revalidate_live_objects(session.handles, (owner, child), read_call=binding.read_call)
    proof = capture(detected_version, owner.object_id, child.object_id, read=binding.read_call)
    captured = []
    def bind(current):
        handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
        captured.append(handles.bind_property_target(proof))
        return current.with_handle_registry(handles)
    record = binding.store.apply_business_update(args.draft_id, task_authority=args.task_authority,
        expected_revision=args.expected_revision, schema_digest=operation_draft_schema_digest(binding.record.operation, detected_version),
        composer_digest=operation_composer_digest(binding.record.operation, detected_version), context=binding.context,
        update=bind, event_type="handles.bound")
    payload = operation_draft_payload(args.command, record, offline=False, state_dir=args.state_dir, task_authority=args.task_authority)
    payload["bound_context"] = {"handle": captured[0].handle, "context_id": proof["context_id"],
        "business_role": "switch_child_context", "native_identity": proof["rows"]["context"]}
    payload["next_actions"] = {"discover_fields": gateway_copy.transaction_next_command("draft-discover-fields", ["draft-discover-fields", record.draft_id,
        "--task-authority", args.task_authority, "--expected-revision", str(record.revision), "--object-handle", captured[0].handle,
        "--meaning", "<requested-property-meaning>"], state_dir=args.state_dir)}
    return payload


def dispatch_business_object_binding(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    role_declaration = adapter.role_declaration
    if role_declaration is None:
        business_contract = adapter.contract(detected_version)
        contract_binding = business_contract.get("binding")
        contract_roles = (
            tuple(contract_binding.get("roles", ()))
            if isinstance(contract_binding, Mapping)
            else ()
        )
        role_required = (
            contract_binding.get("role_required") is True
            if isinstance(contract_binding, Mapping)
            else False
        )
        if (
            isinstance(contract_binding, Mapping)
            and contract_binding.get("available") is False
        ):
            raise GatewayInputError(
                f"Business object roles are unavailable for {binding.record.operation}"
            )
        if args.role is not None and not contract_roles:
            raise GatewayInputError(
                f"Business object roles are unavailable for {binding.record.operation}"
            )
        if args.role is not None and args.role not in contract_roles:
            raise GatewayInputError(
                "Business object binding requires one disclosed role: "
                + ", ".join(contract_roles)
            )
        if role_required and args.role is None:
            raise GatewayInputError(
                "Business object binding requires one disclosed role: "
                + ", ".join(contract_roles)
            )
    else:
        raw_session = (
            binding.record.composition.get("business_session")
            if binding.record.composition is not None
            else None
        )
        bound_count = (
            0
            if raw_session is None
            else len(
                BusinessDeclarationSession.from_dict(raw_session).handles.as_dict()[
                    "objects"
                ]
            )
        )
        if bound_count >= len(role_declaration.roles):
            raise GatewayInputError(
                "Every business object role is already bound; submit the declaration"
            )
        expected_role = role_declaration.roles[bound_count]
        if args.role != expected_role:
            raise GatewayInputError(
                f"The next business object binding requires --role {expected_role}"
            )
    closed_selector = getattr(args, "_business_object_selector", None)
    if not isinstance(closed_selector, _BusinessObjectSelector):
        raise GatewayInputError(
            "Business object selector preflight evidence is unavailable."
        )
    if args.verified_created_from is not None:
        snapshot = resolve_transaction_store(args, env=env).load_snapshot(args.verified_created_from)
        artifact = snapshot.preview.artifact
        request = artifact.get("request", {})
        selected_result = getattr(args, "created_result_handle", None)
        allowed_operations = {"object.create", "object.set"} if selected_result is not None else {"object.create"}
        allowed_states = {TransactionState.VERIFIED} if selected_result is not None else {
            TransactionState.VERIFIED, TransactionState.VERIFICATION_FAILED}
        if request.get("operation") not in allowed_operations or snapshot.record.state not in allowed_states:
            raise GatewayInputError("Staged configuration requires recorded independent creation verification; diagnose uncertainty without replaying creation.")
        if artifact.get("connection_configuration") != selected_connection_binding(env):
            raise GatewayInputError("Creation connection configuration changed; its identity cannot authorize this staged binding.")
        current_guard = build_project_guard(endpoint=common["endpoint"], version=detected_version,
                                            live_info=live_info, project=binding.project)
        if artifact.get("project_guard") != current_guard:
            raise GatewayInputError("Creation project/runtime context changed; stop staged configuration and diagnose the exact object read-only.")
        verifications = [event.get("details", {}).get("verification", {}) for event in snapshot.events
                         if event.get("event_type") == "verification_recorded"]
        if selected_result is None:
            identity = (_verified_created_root_identity(verifications[0]) if len(verifications) == 1 else None)
        else:
            from wwise_waapi.creation_observations import verified_created_occurrence_identity
            identity = (verified_created_occurrence_identity(verifications[0], selected_result) if len(verifications) == 1 else None)
        if identity is None:
            raise GatewayInputError("No independent verified created identity matches this transaction/selection; diagnose the object read-only and never guess or repeat creation.")
        closed_selector = _BusinessObjectSelector(
            request={"from": {"id": [identity["id"]]}}, kind="verified-created-node" if selected_result is not None else "verified-created-root",
            expected_id=identity["id"], expected_name=identity["name"],
            expected_type=identity["type"], expected_path=identity["path"],
            expected_class_id=identity.get("classId"),
        )
    raw = binding.read_call(
        OBJECT_GET_URI,
        closed_selector.request,
        {"return": ["id", "name", "type", "path", "classId"]},
    )
    rows = raw.get("return")
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], Mapping):
        candidates = [
            {
                field: row[field]
                for field in ("id", "name", "type", "path")
                if field in row
            }
            for row in (rows[:2] if isinstance(rows, list) else [])
            if isinstance(row, Mapping)
        ]
        raise GatewayResultShapeError(
            "Exact business object binding requires one live Wwise object row.",
            details={
                "actual_count": len(rows) if isinstance(rows, list) else None,
                "candidates": candidates,
            },
            error_code="BUSINESS_OBJECT_NOT_UNIQUE",
        )
    row = dict(rows[0])
    owned_identity = None
    try:
        from wwise_waapi.documented_list_fields import capture_owned_empty_identity
        owned_identity = capture_owned_empty_identity(detected_version, row, read=binding.read_call)
        identity = normalize_live_object_identity(row, owned_identity=owned_identity, version=detected_version)
    except ValueError as exc:
        raise GatewayResultShapeError(
            "Exact business object binding returned a malformed live identity.",
            details={"required_fields": ["id", "name", "type", "path"]},
            error_code="BUSINESS_OBJECT_BINDING_MISMATCH",
        ) from exc
    row.update(
        {
            "id": identity.object_id,
            "name": identity.name,
            "type": identity.object_type,
            "path": identity.path,
        }
    )
    if identity.object_type == "BlendTrack" and not identity.path.startswith("\\") and closed_selector.kind != "id":
        raise GatewayInputError("A BlendTrack relative display identity requires its exact canonical GUID selector")
    if (
        (
            closed_selector.expected_id is not None
            and identity.object_id != closed_selector.expected_id.upper()
        )
        or (
            closed_selector.expected_path is not None
            and identity.path != closed_selector.expected_path
        )
        or (
            closed_selector.expected_type is not None
            and identity.object_type != closed_selector.expected_type
        )
        or (
            closed_selector.expected_name is not None
            and identity.name != closed_selector.expected_name
        )
        or (closed_selector.expected_class_id is not None
            and (type(row.get("classId")) is not int or row["classId"] != closed_selector.expected_class_id))
    ):
        raise GatewayResultShapeError(
            "Live business object row does not match its exact selector.",
            details={"required_fields": ["id", "name", "type", "path"]},
            error_code="BUSINESS_OBJECT_BINDING_MISMATCH",
        )
    role_live_type = (
        core_business_role_live_type(binding.record.operation, detected_version, args.role)
        if adapter.family == "core-project-object" else None
    )
    if role_live_type is not None and identity.object_type != role_live_type:
        raise GatewayResultShapeError(
            "Live business object class does not match its Gateway-owned role.",
            details={"role": args.role, "expected_type": role_live_type, "actual_type": identity.object_type},
            error_code="BUSINESS_OBJECT_BINDING_MISMATCH",
        )
    compatible_business_kinds = semantic_kinds_for_live_type(
        str(row["type"]),
        version=detected_version,
    )
    semantic_kind: str | None = None
    business_kind_source: str | None = None
    if adapter.requires_sound_subtype and str(row["type"]).casefold() == "sound":
        subtype_raw = binding.read_call(
            OBJECT_GET_URI,
            {"from": {"id": [str(row["id"])]}},
            {"return": ["id", "@IsVoice"]},
        )
        subtype_rows = subtype_raw.get("return")
        if (
            not isinstance(subtype_rows, list)
            or len(subtype_rows) != 1
            or not isinstance(subtype_rows[0], Mapping)
            or str(subtype_rows[0].get("id", "")).upper()
            != str(row["id"]).upper()
            or type(subtype_rows[0].get("@IsVoice")) is not bool
        ):
            raise GatewayResultShapeError(
                "Live Sound binding requires one exact IsVoice readback.",
                details={"required_fields": ["id", "@IsVoice"]},
                error_code="BUSINESS_OBJECT_SUBTYPE_UNRESOLVED",
            )
        semantic_kind = (
            "sound-voice" if subtype_rows[0]["@IsVoice"] else "sound-sfx"
        )
        business_kind_source = "live_sound_voice_discriminator"
    elif set(compatible_business_kinds) == {
        "random-container",
        "sequence-container",
    }:
        subtype_raw = binding.read_call(
            OBJECT_GET_URI,
            {"from": {"id": [str(row["id"])]}},
            {"return": ["id", "@RandomOrSequence"]},
        )
        subtype_rows = subtype_raw.get("return")
        if (
            not isinstance(subtype_rows, list)
            or len(subtype_rows) != 1
            or not isinstance(subtype_rows[0], Mapping)
            or str(subtype_rows[0].get("id", "")).upper()
            != str(row["id"]).upper()
            or type(subtype_rows[0].get("@RandomOrSequence")) is not int
            or subtype_rows[0]["@RandomOrSequence"] not in {0, 1}
        ):
            raise GatewayResultShapeError(
                "Live Random/Sequence binding requires one exact discriminator readback.",
                details={"required_fields": ["id", "@RandomOrSequence"]},
                error_code="BUSINESS_OBJECT_KIND_UNRESOLVED",
            )
        semantic_kind = (
            "random-container"
            if subtype_rows[0]["@RandomOrSequence"] == 1
            else "sequence-container"
        )
        business_kind_source = "live_random_or_sequence_discriminator"
    business_kind_candidates = compatible_business_kinds
    business_kind = (
        semantic_kind
        or (
            business_kind_candidates[0]
            if len(business_kind_candidates) == 1
            else None
        )
    )
    if role_live_type is not None:
        # The contract role and exact live class provide the comparison noun;
        # no user label or global SemanticKind/create-kind table is involved.
        business_kind = args.role
        business_kind_candidates = (args.role,)
        business_kind_source = "closed_role_live_type"
    elif binding.record.operation == "object.setReference" and args.role is None:
        # This adapter's first bound object is the existing field owner. Later
        # reference targets do not inherit its operation-local comparison role.
        raw_session = binding.record.composition.get("business_session")
        source_unbound = raw_session is None or not BusinessDeclarationSession.from_dict(
            raw_session
        ).handles.as_dict()["objects"]
        source_kind = (existing_reference_source_business_kind(
            binding.record.operation, detected_version, str(row["type"])
        ) if source_unbound else None)
        if source_kind is not None:
            business_kind = source_kind
            business_kind_candidates = (source_kind,)
            business_kind_source = "named_reference_source_live_type"
    elif (
        business_kind is None
        and isinstance(args.role, str)
        and closed_selector.expected_type is not None
    ):
        business_kind = args.role
        business_kind_source = "closed_role_exact_type_selector"
    if business_kind is None:
        business_kind = stable_bound_business_kind_for_live_type(
            str(row["type"]),
            version=detected_version,
        )
        if business_kind is not None:
            business_kind_source = "stable_live_type"
    captured: list[Any] = []

    def bind(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
        bound = handles.bind_object(
            object_id=str(row["id"]),
            name=str(row["name"]),
            object_type=str(row["type"]),
            path=str(row["path"]),
            semantic_kind=semantic_kind,
            role=args.role,
            class_id=row.get("classId") if owned_identity is not None or row["type"] == "PluginInnerObject" and row["name"] == "" else None,
            owned_identity=owned_identity,
        )
        captured.append(bound)
        return current.with_handle_registry(handles)

    schema_digest = operation_draft_schema_digest(
        binding.record.operation,
        detected_version,
    )
    composer_digest = operation_composer_digest(
        binding.record.operation,
        detected_version,
    )
    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        context=binding.context,
        update=bind,
        event_type="handles.bound",
    )
    bound = captured[0]
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
            "bound_object": {
                "handle": bound.handle,
                "name": bound.name,
                "type": bound.object_type,
                "business_kind": business_kind,
                "business_kind_resolution": {
                    "status": (
                        "resolved" if business_kind is not None else "ambiguous"
                    ),
                    "candidates": list(business_kind_candidates),
                    "reflected_type": str(row["type"]),
                    **(
                        {}
                        if business_kind_source is None
                        else {"source": business_kind_source}
                    ),
                },
                "semantic_kind": bound.semantic_kind,
                **({} if bound.role is None else {"role": bound.role}),
            },
        }
    )
    if binding.record.operation == "object.set":
        bound_payload = payload.get("bound_object")
        if isinstance(bound_payload, dict):
            bound_payload["path"] = bound.path
        draft = payload.get("draft")
        continuation = (
            draft.get("next_action_binding")
            if isinstance(draft, Mapping)
            else None
        )
        routes = (
            continuation.get("object_binding")
            if isinstance(continuation, dict)
            else None
        )
        selector_route = (
            "by_id"
            if args.object_id is not None
            else "by_path_segments"
            if args.object_path_segment is not None
            else "event_action_by_event_path_segments"
            if args.event_action_of_path_segment is not None
            else None
        )
        if isinstance(continuation, dict):
            continuation.pop("declare_new", None)
            if (
                isinstance(routes, Mapping)
                and selector_route is not None
                and selector_route in routes
            ):
                continuation["object_binding"] = {
                    "repeat_selector_form": selector_route,
                    selector_route: routes[selector_route],
                }
            else:
                continuation.pop("object_binding", None)
    return payload


def _normalized_business_field_meaning(value: str) -> str:
    return "".join(
        character for character in value.casefold() if character.isalnum()
    )


def _unique_exact_business_field_candidates(
    candidates: Sequence[Mapping[str, Any]],
    meaning: str,
) -> list[Mapping[str, Any]]:
    """Return one exact live token/display match, or no preferred candidate."""

    normalized_meaning = _normalized_business_field_meaning(meaning)
    exact: list[Mapping[str, Any]] = []
    for candidate in candidates:
        metadata = candidate.get("metadata")
        display = metadata.get("display") if isinstance(metadata, Mapping) else None
        labels = [candidate.get("name")]
        if isinstance(display, Mapping):
            labels.append(display.get("name"))
        if any(
            isinstance(label, str)
            and _normalized_business_field_meaning(label) == normalized_meaning
            for label in labels
        ):
            exact.append(candidate)
    return exact if len(exact) == 1 else []


def dispatch_business_field_discovery(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind bounded live candidates without accepting a model-authored token."""

    meanings = tuple(args.meanings or ())
    if args.detail_item is not None and (args.detail_view == "raw" or args.detail_item < 0):
        raise GatewayInputError("--detail-item requires a nonnegative typed choices/dependencies item index")
    if not (args.list_fields or args.selection) and (
        not 1 <= len(meanings) <= MAX_METADATA_DISCOVERY_QUERIES
        or any(
            not isinstance(value, str)
            or not value.strip()
            or value != value.strip()
            or len(value) > MAX_METADATA_DISCOVERY_QUERY_CHARS
            for value in meanings
        )
        or len({" ".join(value.split()).casefold() for value in meanings})
        != len(meanings)
        or sum(len(value) for value in meanings)
        > MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS
    ):
        raise GatewayInputError(
            "Business field meanings must be 1..8 distinct bounded search phrases"
        )

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if not adapter.supports_field_discovery:
        raise GatewayInputError(
            f"Business field discovery is unavailable for {binding.record.operation}"
        )
    if adapter.family == "core-project-object":
        field_types = adapter.contract(detected_version)["declaration"]["field_types"]
        if not any(
            value_type in {"bound_field_handle", "bound_field_handle_list"}
            for value_type in field_types.values()
        ):
            raise GatewayInputError(
                f"Business field discovery is unavailable for {binding.record.operation}"
            )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    if raw_session is None:
        raise GatewayInputError("Bind the exact target object before field discovery")
    session = BusinessDeclarationSession.from_dict(raw_session)
    if binding.context != session.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the business declaration binding."
        )
    source = None
    if args.object_handle is not None:
        source = (session.handles.resolve_property_target(args.object_handle) if binding.record.operation == "object.setProperty"
            else session.handles.resolve_object(args.object_handle))
        from wwise_waapi.switch_child_context import BoundContext, validate as validate_context
        if isinstance(source, BoundContext):
            validate_context(source.proof, read=binding.read_call)
        scope_kind = "object"
        scope_value: str | int = source.object_id
        discovery_scope = {"object": source.object_id}
    elif args.type_handle is not None:
        bound_type = session.handles.resolve_type(args.type_handle)
        scope_kind = "class"
        scope_value = bound_type.class_id
        discovery_scope = {"class_id": bound_type.class_id}
    else:
        kind = resolve_semantic_kind(
            args.semantic_kind,
            version=detected_version,
        )
        scope_kind = "class"
        scope_value = kind.metadata_object_type
        discovery_scope = {"object_type": kind.metadata_object_type}
    if (
        binding.record.operation
        in {"object.setLinked", "object.setProperty", "object.setReference"}
        or adapter.family == "core-project-object"
    ) and source is None:
        raise GatewayInputError(
            f"{binding.record.operation} field discovery requires its exact bound object"
        )
    if binding.record.operation == "object.setRTPC" and source is None and args.type_handle is None:
        raise GatewayInputError("New Control Input fields require one selected Modulator Type Handle")
    if binding.record.operation == "object.setLinked" and args.platform is None:
        raise GatewayInputError(
            "object.setLinked field discovery requires one explicit platform"
        )
    if args.field_source == "documented-lists":
        if binding.record.operation not in {"object.create", "object.set"}:
            raise GatewayInputError("Documented List selection belongs to the existing object graph operations")
        if args.platform is not None or args.detail_page or args.detail_view != "raw" or meanings:
            raise GatewayInputError("Documented Lists use the bounded list/selection path without scalar metadata detail or platform")
        from wwise_waapi.documented_list_fields import browse_lists, bind_documented_field
        result = browse_lists(detected_version, scope_kind=scope_kind, scope_value=scope_value,
            read=binding.read_call, context={"draft": args.draft_id, "context": session.context.as_binding_dict()},
            page_size=args.page_size, page=args.page, selection=args.selection)
        if source is not None and result.get("scope", {}).get("owner") not in (None, {
                "id": source.object_id, "name": source.name, "type": source.object_type, "path": source.path}):
            raise GatewayInputError("The documented List owner changed; bind it again")
        captured = []
        record = binding.record
        if args.selection:
            def bind_documented(current):
                handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
                captured.append(bind_documented_field(handles, result))
                return current.with_handle_registry(handles)
            record = binding.store.apply_business_update(args.draft_id, task_authority=args.task_authority,
                expected_revision=args.expected_revision,
                schema_digest=operation_draft_schema_digest(binding.record.operation, detected_version),
                composer_digest=operation_composer_digest(binding.record.operation, detected_version),
                context=binding.context, update=bind_documented, event_type="handles.bound")
        payload = operation_draft_payload(args.command, record, offline=False,
            state_dir=args.state_dir, task_authority=args.task_authority)
        if not args.selection:
            payload["agent_result"] = result
        else:
            bound = captured[0]
            from wwise_waapi.documented_list_fields import legacy_playlist_authority
            planned_array = (binding.record.operation == 'object.set' and result['scope']['scope_kind'] == 'class'
                and legacy_playlist_authority(result) is not None)
            payload["meaning_results"] = [{"meaning": result["declaration"]["display_name"], "candidates": [{
                "handle": bound.handle, "label": result["declaration"]["display_name"], "field_kind": "list",
                "value_type": "list", "evidence": result,
                "value_input": {"use": "object_list_or_clear_list_selection", "native_token_input": "forbidden",
                    "accepted_forms": ["owned_list_construction", "owned_list_clear"] +
                        (["json_array_of_bound_object_handles"] if binding.record.operation == "object.set"
                         and detected_version in {"2023.1", "2024.1", "2025.1"} else []) +
                        (["json_array_of_same_draft_result_handles"] if planned_array else []),
                    "maximum_array_members": 32,
                    **({'planned_array_validation': 'new_direct_children_of_this_declared_owner; independently_bind_GUIDs_before_SET'} if planned_array else {}),
                    "array_validation": "exact_source_element_classes_and_fresh_native_members; ownership_not_inferred"}}]}]
        return payload
    read_call = metadata_cached_read_call(
        binding.read_call,
        connection=connection,
        version=detected_version,
        live_info=live_info,
        project=binding.project,
        state_dir=binding.state_dir,
    )
    if args.page and not args.list_fields:
        raise GatewayInputError("--page requires --list")
    if (args.detail_page or args.detail_view != "raw" or args.detail_item is not None) and not args.selection:
        raise GatewayInputError("--detail-page requires --selection")
    detail_projection = None
    if args.list_fields or args.selection:
        from wwise_waapi.metadata_discovery import browse_metadata
        browsed = browse_metadata(
            read_call=binding.read_call,
            context={"draft": args.draft_id, "context": session.context.as_binding_dict(),
                     "endpoint": dict(common["endpoint"]), "live_info": dict(live_info)},
            **discovery_scope, page_size=args.page_size, page=args.page, selection=args.selection,
            complete_detail=True, project_detail=False,
        )
        if args.selection:
            from wwise_waapi.metadata_discovery import MetadataDiscoveryError, MAX_METADATA_DISCOVERY_AGENT_RESULT_BYTES, _require_result_size
            try:
                _require_result_size(browsed, maximum_bytes=MAX_METADATA_DISCOVERY_AGENT_RESULT_BYTES, pretty=True)
            except MetadataDiscoveryError:
                from wwise_waapi.metadata_detail import detail_page
                detail_projection = detail_page(browsed["metadata"], selection=args.selection, scope=browsed["scope"], cursor=args.detail_page, view=args.detail_view, item_index=args.detail_item)
            if (args.detail_page or args.detail_view != "raw") and detail_projection is None:
                from wwise_waapi.metadata_detail import detail_page
                detail_projection = detail_page(browsed["metadata"], selection=args.selection, scope=browsed["scope"], cursor=args.detail_page, view=args.detail_view, item_index=args.detail_item)
        def detail_continuation(result, revision, view=None, item=None):
            if result.get("next_detail_page"):
                scope_flag, scope_handle = (("--object-handle", args.object_handle) if args.object_handle else ("--type-handle", args.type_handle) if args.type_handle else ("--semantic-kind", args.semantic_kind))
                continuation = ["draft-discover-fields", args.draft_id, "--task-authority", args.task_authority, "--expected-revision", str(revision), scope_flag, scope_handle, "--selection", args.selection, "--detail-view", view or args.detail_view, "--detail-page", result["next_detail_page"]]
                if item is not None or (view is None and args.detail_item is not None):
                    continuation.extend(["--detail-item", str(item if item is not None else args.detail_item)])
                if args.platform:
                    continuation.extend(["--platform", args.platform])
                result["next_command"] = gateway_copy.transaction_next_command("draft-discover-fields", continuation, state_dir=args.state_dir)
            if result.get("detail_required"):
                scope_flag, scope_handle = (("--object-handle", args.object_handle) if args.object_handle else ("--type-handle", args.type_handle) if args.type_handle else ("--semantic-kind", args.semantic_kind))
                continuation = ["draft-discover-fields", args.draft_id, "--task-authority", args.task_authority, "--expected-revision", str(revision), scope_flag, scope_handle, "--selection", args.selection, "--detail-view", result["detail_view"], "--detail-item", str(result["detail_item"])]
                if args.platform:
                    continuation.extend(["--platform", args.platform])
                result["next_command"] = gateway_copy.transaction_next_command("draft-discover-fields", continuation, state_dir=args.state_dir)
            for item_row in result.get("items", []):
                if isinstance(item_row, Mapping) and item_row.get("detail_required"):
                    detail_continuation(item_row, revision, item_row["detail_view"], item_row["detail_item"])
            if "field" in result:
                for key in ("choices", "dependency_page"):
                    detail_continuation(result["field"][key], revision, result["field"][key]["detail_view"])
        if args.list_fields or args.detail_page or args.detail_view != "raw":
            payload = operation_draft_payload(args.command, binding.record, offline=False,
                state_dir=args.state_dir, task_authority=args.task_authority)
            payload.update({"endpoint": dict(common["endpoint"]), "detected_version": detected_version,
                            "agent_result": detail_projection if not args.list_fields else browsed})
            if not args.list_fields:
                from wwise_waapi.metadata_detail import fit_detail_continuations
                payload["agent_result"] = fit_detail_continuations(payload["agent_result"], lambda page: detail_continuation(page, binding.record.revision))
            return payload
        meanings = (browsed["selected_field_token"],)
        read_call = binding.read_call
    discovery = discover_metadata(
        read_call=read_call,
        queries=meanings,
        **discovery_scope,
        limit=MAX_METADATA_DISCOVERY_LIMIT,
        exact_field=meanings[0] if args.selection else None,
    )
    eligible: list[Mapping[str, Any]] = []
    incompatible: list[dict[str, Any]] = []
    for candidate in discovery.candidates:
        kind = candidate.get("kind")
        metadata = candidate.get("metadata")
        if not isinstance(metadata, Mapping):
            continue
        if binding.record.operation == "object.setReference" and scope_kind == "object" and kind == "unknown":
            from wwise_waapi.reference_kind_evidence import certify
            from wwise_waapi.builders.metadata import bind_get_property_info_result, GET_PROPERTY_INFO_URI
            native_info = read_call(GET_PROPERTY_INFO_URI, {"object": scope_value, "property": candidate["name"]}, {})
            info = bind_get_property_info_result(native_info, field_token=str(candidate["name"]),
                available_names=(str(candidate["name"]),))
            info = certify(info, version=detected_version, object_id=scope_value, read=read_call)
            if info.reference_kind_evidence:
                candidate = {**candidate, "kind": "reference", "kind_evidence": dict(info.reference_kind_evidence)}
                kind = "reference"
        if binding.record.operation in {"object.create", "object.set"} and scope_kind == "class" and kind == "unknown":
            from wwise_waapi.reference_kind_evidence import certify_class
            from wwise_waapi.builders.metadata import bind_get_property_info_result, GET_PROPERTY_INFO_URI
            native_info = read_call(GET_PROPERTY_INFO_URI, {"classId": scope_value, "property": candidate["name"]}, {})
            info = bind_get_property_info_result(native_info, field_token=str(candidate["name"]), available_names=(str(candidate["name"]),))
            info = certify_class(info, version=detected_version, class_id=scope_value, read=read_call)
            if info.reference_kind_evidence:
                candidate = {**candidate, "kind": "reference", "kind_evidence": dict(info.reference_kind_evidence)}
                kind = "reference"
        value_type = metadata_typed_value_type(str(metadata.get("type", "")))
        if binding.record.operation == "object.setProperty":
            accepted = kind == "property" and value_type is not None
        elif binding.record.operation == "object.setReference":
            accepted = kind == "reference"
        elif binding.record.operation == "object.setRTPC" and source is None:
            from wwise_waapi.owned_control_inputs import CONTROL_INPUT_CLASSES
            if bound_type.name not in CONTROL_INPUT_CLASSES or bound_type.class_id != CONTROL_INPUT_CLASSES[bound_type.name]:
                raise GatewayInputError("New Control Input fields require a selected Modulator type")
            accepted = kind == "property" and value_type is not None
        elif binding.record.operation == "object.setRTPC":
            supports = metadata.get("supports")
            rtpc = supports.get("rtpc") if isinstance(supports, Mapping) else None
            accepted = (
                kind == "property"
                and value_type in {"number", "integer"}
                and rtpc not in {None, False, "", "None", "none"}
            )
        elif binding.record.operation in {"object.set", "audio.import"}:
            accepted = (
                (kind == "property" and value_type is not None)
                or kind == "reference"
            )
        elif binding.record.operation == "object.createPlugin":
            accepted = (kind == "property" and value_type is not None) or kind == "reference"
        elif binding.record.operation == "object.create":
            accepted = (
                (kind == "property" and value_type is not None)
                or kind == "reference"
            )
        elif adapter.family == "core-project-object":
            accepted = (
                kind == "property" and value_type is not None
                if binding.record.operation
                in {
                    "ak.wwise.core.object.setRandomizer",
                    "ak.wwise.core.object.setStateProperties",
                }
                else (
                    (kind == "property" and value_type is not None)
                    or kind == "reference"
                )
            )
        else:
            supports = metadata.get("supports")
            accepted = (
                kind in {"property", "reference"}
                and (kind == "reference" or value_type is not None)
                and isinstance(supports, Mapping)
                and supports.get("unlink") is True
            )
        if accepted:
            eligible.append(candidate)
        else:
            unavailable_type = "type" not in metadata and kind != "reference"
            incompatible.append({
                "field": candidate.get("name"),
                **({"error_code": "FIELD_TYPE_UNAVAILABLE", "unavailable_facts": ["type"]}
                   if unavailable_type else {}),
                "reason": ("Native metadata omits the type needed to certify a typed field value"
                           if unavailable_type else "RTPC requires a numeric property with live RTPC support"
                           if binding.record.operation == "object.setRTPC"
                           else "Live field kind/type/support is incompatible with this operation"),
                "operation": binding.record.operation,
            })
    missing_meanings = [
        meaning
        for meaning in meanings
        if not any(
            any(
                isinstance(matched, str)
                and " ".join(matched.split()).casefold()
                == " ".join(meaning.split()).casefold()
                for matched in candidate.get("matched_queries", [])
            )
            for candidate in eligible
        )
    ]
    if missing_meanings:
        raise BusinessFieldInputError(
            "Live field discovery found no compatible candidate for every requested meaning",
            details={
                "stage": "field_discovery", "object_handle": args.object_handle,
                "scope_kind": scope_kind, "draft_changed": False,
                "meaning_results": [
                    {"meaning": meaning, "candidate_count": 0, "match_status": "no_matches"}
                    for meaning in missing_meanings
                ],
                "candidate_count_scope": "returned_compatible_live_fields",
                "rejected_candidates": incompatible[:8],
                "fallback_detail_scan": dict(discovery.fallback_detail_scan),
                "recovery": (
                    "Inspect the exact field metadata or select a field with a certified type; no declaration was changed."
                    if any(row.get("error_code") == "FIELD_TYPE_UNAVAILABLE" for row in incompatible)
                    else "Refine the missing discovery meaning for this bound object; no declaration was changed."
                ),
            },
        )
    narrowed: list[Mapping[str, Any]] = []
    for meaning in meanings:
        matching = [
            candidate
            for candidate in eligible
            if any(
                isinstance(matched, str)
                and " ".join(matched.split()).casefold()
                == " ".join(meaning.split()).casefold()
                for matched in candidate.get("matched_queries", [])
            )
        ]
        preferred = _unique_exact_business_field_candidates(matching, meaning)
        for candidate in preferred or matching:
            if candidate not in narrowed:
                narrowed.append(candidate)
    eligible = narrowed

    captured: list[Any] = []
    rejected: list[Mapping[str, Any]] = []
    rejected_errors: list[BusinessDeclarationError] = []

    def bind(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
        for candidate in eligible:
            try:
                captured.append(
                    bind_live_field(
                        handles,
                        read_call=read_call,
                        scope_kind=scope_kind,
                        scope_value=scope_value,
                        token=str(candidate["name"]),
                        platform=args.platform,
                    )
                )
            except BusinessDeclarationError as exc:
                rejected_errors.append(exc)
                rejected.append(
                    {
                        "error_code": exc.error_code,
                        "field_kind": candidate.get("kind"),
                        "field": candidate.get("name"),
                        "reason": str(exc)[:512],
                        "details": exc.details,
                    }
                )
        if not captured:
            raise BusinessFieldInputError("Selected live fields could not be bound", details={"rejected_candidates": rejected[:8], "draft_changed": False})
        captured_tokens = {bound.token for bound in captured}
        if any(
            not any(
                str(candidate.get("name")) in captured_tokens
                and any(
                    isinstance(matched, str)
                    and " ".join(matched.split()).casefold()
                    == " ".join(meaning.split()).casefold()
                    for matched in candidate.get("matched_queries", [])
                )
                for candidate in eligible
            )
            for meaning in meanings
        ):
            raise BusinessFieldInputError("Selected live fields could not be bound", details={"rejected_candidates": rejected[:8], "draft_changed": False})
        return current.with_handle_registry(handles)

    schema_digest = operation_draft_schema_digest(
        binding.record.operation,
        detected_version,
    )
    composer_digest = operation_composer_digest(
        binding.record.operation,
        detected_version,
    )
    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        context=binding.context,
        update=bind,
        event_type="handles.bound",
    )
    metadata_by_name = {
        str(candidate["name"]): candidate
        for candidate in eligible
    }
    from wwise_waapi.business_fields import field_value_input
    from wwise_waapi.metadata_discovery import metadata_unit

    field_candidates: list[dict[str, Any]] = []
    for bound in captured:
        candidate = metadata_by_name[bound.token]
        metadata = candidate.get("metadata")
        display = metadata.get("display") if isinstance(metadata, Mapping) else None
        label = (
            display.get("name")
            if isinstance(display, Mapping)
            and isinstance(display.get("name"), str)
            and display["name"].strip()
            else bound.token
        )
        restrictions = dict(bound.restrictions)
        value_input = field_value_input(session, bound, choice_limit=20 if detail_projection is not None else None)
        if binding.record.operation in {"object.create", "object.set"} and bound.field_kind == "reference":
            value_input["accepted_forms"] = ["bound_object_handle", "null_to_clear_reference"]
            if binding.record.operation == "object.set":
                from wwise_waapi.object_inline_curve import require_inline_curve_field
                try:
                    require_inline_curve_field(metadata.get("restriction", {}))
                    inline_curve_eligible = True
                except ValueError:
                    inline_curve_eligible = False
                if inline_curve_eligible:
                    value_input["accepted_forms"].append("json_curve_points")
                    value_input["curve_points"] = {"keys": ["x", "y", "shape"], "maximum_points": 256,
                        "applicability": "fresh_explicit_Curve_type_allowance_and_custom_target_restrictions"}
        label_detail = "metadata_detail.field.choices" if detail_projection is not None else "metadata.restriction.values"
        if "enum_labels" in restrictions:
            restrictions["enum_labels"] = [dict(row) for row in restrictions["enum_labels"]]
            for row in restrictions["enum_labels"]:
                if len(row["label"].encode("utf-8")) > 512:
                    row["label"] = row["label"].encode("utf-8")[:512].decode("utf-8", errors="ignore")
                    row["label_complete"] = False
                    row["label_detail"] = label_detail
        for choice in value_input.get("choices", []):
            if any(len(label.encode("utf-8")) > 512 for label in choice["labels"]):
                choice["labels"] = [label.encode("utf-8")[:512].decode("utf-8", errors="ignore") for label in choice["labels"]]
                choice["labels_complete"] = False
                choice["label_detail"] = label_detail
        if detail_projection is not None:
            if len(label.encode("utf-8")) > 1024:
                label = bound.token
            for key in ("enum_choices", "enum_labels"):
                if isinstance(restrictions.get(key), list) and len(restrictions[key]) > 20:
                    restrictions[key] = restrictions[key][:20]
                    restrictions["enum_complete"] = False
                    restrictions["enum_detail"] = "metadata_detail.field.choices"
            if isinstance(value_input.get("choices"), list) and len(value_input["choices"]) > 20:
                value_input["total_choice_count"] = len(value_input["choices"])
                value_input["choices"] = value_input["choices"][:20]
                value_input["choices_complete"] = False
                value_input["choice_continuation"] = "metadata_detail.field.choices.next_command"
        field_candidates.append(
            {
                "handle": bound.handle,
                "label": label,
                "field_kind": bound.field_kind,
                **({"kind_evidence": dict(candidate["kind_evidence"])} if candidate.get("kind_evidence") else {}),
                "value_type": bound.value_type,
                "platform": bound.platform,
                **({"applicability": dict(bound.applicability)} if bound.applicability is not None else {}),
                "restrictions": restrictions,
                "metadata": (dict(browsed["metadata"] if args.selection else metadata) if detail_projection is None else {"name": bound.token, "type": metadata["type"], "detail_projection": "metadata_detail", "complete": False}),
                "unit": metadata_unit(metadata),
                "value_input": value_input,
                "matched_meanings": list(candidate.get("matched_queries", [])),
                **({"scope_evidence": {"kind": "class_metadata", "placement": "unresolved",
                    "required_before_mutation": True, "mutation_authority": False}} if scope_kind == "class" else {}),
            }
        )
    meaning_results: list[dict[str, Any]] = []
    for meaning in meanings:
        matching = [
            candidate
            for candidate in field_candidates
            if any(
                isinstance(matched, str)
                and " ".join(matched.split()).casefold()
                == " ".join(meaning.split()).casefold()
                for matched in candidate["matched_meanings"]
            )
        ]
        meaning_results.append(
            {
                "meaning": meaning,
                "candidates": matching,
                "candidate_count": len(matching),
            }
        )
    selection_required = any(
        result["candidate_count"] != 1 for result in meaning_results
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
            "field_candidates": field_candidates,
            "candidate_count": len(field_candidates),
            "meaning_results": meaning_results,
            "meaning_count": len(meaning_results),
            "rejected_candidate_count": len(rejected) + len(incompatible),
            "rejected_candidates": [*incompatible, *rejected][:8],
            "selection_required": selection_required,
            "selection_rule": (
                "copy_exactly_one_candidate.handle_per_requested_meaning"
            ),
        }
    )
    if binding.record.operation == "object.set":
        payload.pop("field_candidates", None)
        for result in meaning_results:
            result["candidates"] = [
                {
                    key: value
                    for key, value in candidate.items()
                    if key != "matched_meanings"
                }
                for candidate in result["candidates"]
            ]
        payload["candidate_projection"] = (
            "meaning_results[].candidates_without_duplicate_top_level_rows"
        )
    if detail_projection is not None:
        from wwise_waapi.metadata_detail import fit_detail_continuations
        payload["metadata_detail"] = fit_detail_continuations(detail_projection, lambda page: detail_continuation(page, record.revision))
    return payload


def dispatch_business_existing_batch(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Declare one atomic batch from fixed fields or selected scoped handles."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    if binding.record.operation != "object.set":
        raise GatewayInputError(
            "draft-declare-existing-batch is available only for object.set"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    if raw_session is None:
        raise GatewayInputError("Bind every exact target before declaring the batch")
    session = BusinessDeclarationSession.from_dict(raw_session)
    if binding.context != session.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the business declaration binding."
        )
    declaration_contract = operation_business_contract(
        binding.record.operation,
        detected_version,
    ).get("declaration", {})
    raw_stable_field_types = (
        declaration_contract.get("field_value_types")
        if isinstance(declaration_contract, Mapping)
        else None
    )
    stable_field_names = (
        frozenset(raw_stable_field_types)
        if isinstance(raw_stable_field_types, Mapping)
        else frozenset()
    )

    row_order = list(args.row_order)
    rows: dict[str, str] = {}
    for first, second in args.row:
        first_is_handle = re.fullmatch(r"boh1-[0-9a-f]{32}", first) is not None
        second_is_handle = re.fullmatch(r"boh1-[0-9a-f]{32}", second) is not None
        if first_is_handle and not second_is_handle:
            declaration_id, object_handle = second, first
        else:
            declaration_id, object_handle = first, second
        if declaration_id in rows:
            raise GatewayInputError(
                f"Object-set batch declaration id {declaration_id!r} was supplied twice"
            )
        rows[declaration_id] = object_handle
    if (
        not 1 <= len(row_order) <= OBJECT_SET_BUSINESS_BATCH_MAX_ROWS
        or len(row_order) != len(set(row_order))
        or set(row_order) != set(rows)
    ):
        raise GatewayInputError(
            "Object-set batch row order must name each of 1..8 supplied rows exactly once"
        )

    stable_by_id: dict[str, list[tuple[str, str]]] = {}
    dynamic_by_id: dict[str, list[tuple[str, str]]] = {}
    for declaration_id, field_name, value in args.field:
        if field_name not in stable_field_names:
            raise BusinessFieldInputError(
                "Unknown fixed business field; choose a disclosed field or discover a field handle.",
                error_code="UNKNOWN_BUSINESS_FIELD",
                details={"declaration_id": declaration_id, "field": field_name,
                         "choices": sorted(stable_field_names), "draft_changed": False},
            )
        stable_by_id.setdefault(declaration_id, []).append((field_name, value))
    for declaration_id, handle, value in args.field_value:
        dynamic_by_id.setdefault(declaration_id, []).append((handle, value))
    if (set(stable_by_id) | set(dynamic_by_id)) - set(rows):
        raise GatewayInputError(
            "Object-set batch fields reference an unknown declaration id"
        )
    if any(
        declaration_id not in stable_by_id and declaration_id not in dynamic_by_id
        for declaration_id in row_order
    ):
        raise GatewayInputError("Every object-set batch row requires one business outcome")
    field_count = sum(len(pairs) for pairs in stable_by_id.values()) + sum(
        len(pairs) for pairs in dynamic_by_id.values()
    )
    adapter = business_adapter(binding.record.operation)

    def update(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        candidate_session = current
        for declaration_id in row_order:
            fields = _parse_object_graph_business_fields(
                candidate_session,
                binding.record.operation,
                stable_by_id.get(declaration_id, []),
                field_value_pairs=dynamic_by_id.get(declaration_id, []),
            )
            candidate_session = candidate_session.with_existing_declaration(
                declaration_id=declaration_id,
                target=ExistingObjectTarget(rows[declaration_id]),
                fields=fields,
            )
        adapter.materialize(candidate_session)
        return candidate_session

    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=operation_draft_schema_digest(
            binding.record.operation,
            detected_version,
        ),
        composer_digest=operation_composer_digest(
            binding.record.operation,
            detected_version,
        ),
        context=binding.context,
        update=update,
        event_type="declaration.batch-added",
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
            "batch_receipt": {
                "row_count": len(row_order),
                "field_count": field_count,
                "metadata_scope": "each_exact_bound_object",
                "applied_atomically": True,
            },
        }
    )
    return payload


def dispatch_business_type_discovery(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Issue opaque handles for bounded live object or plug-in type matches."""

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if not adapter.supports_type_discovery:
        raise GatewayInputError(
            f"Business type discovery is unavailable for {binding.record.operation}"
        )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    if raw_session is None:
        raise GatewayInputError(
            "Bind the exact object or parent before type discovery"
        )
    session = BusinessDeclarationSession.from_dict(raw_session)
    if binding.context != session.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the business declaration binding."
        )
    meanings = tuple(args.meanings)
    if (
        not 1 <= len(meanings) <= MAX_METADATA_DISCOVERY_QUERIES
        or any(
            not isinstance(value, str)
            or not value.strip()
            or len(value) > MAX_METADATA_DISCOVERY_QUERY_CHARS
            for value in meanings
        )
        or sum(len(value) for value in meanings)
        > MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS
    ):
        raise GatewayInputError("Business type meanings exceed their fixed bounds")
    read_call = metadata_cached_read_call(
        binding.read_call,
        connection=connection,
        version=detected_version,
        live_info=live_info,
        project=binding.project,
        state_dir=binding.state_dir,
    )
    try:
        rows = parse_get_types_result(read_call(CACHE_GET_TYPES_URI, {}, {}))
    except (TypeError, ValueError) as exc:
        raise GatewayResultShapeError(
            "Live object type discovery returned an invalid catalog.",
            details={"api": CACHE_GET_TYPES_URI, "requested_role": str(args.role),
                "required_result": "return array of native type metadata", "cause_type": type(exc).__name__,
                "selection_advanced": False},
            error_code="INVALID_METADATA_RESULT",
        ) from exc
    role = str(args.role)

    def role_matches(type_category: str) -> bool:
        category = type_category.casefold()
        if role == "source":
            return category == "source"
        if role in {"effect", "sink", "metadata", "conversion"}:
            return category == {"effect": "effect", "sink": "audiodevice", "metadata": "metadata", "conversion": "conversion"}[role]
        return category not in {"source", "effect", "audiodevice", "metadata", "conversion"}

    def score(meaning: str, *, name: str, category: str) -> int:
        query = meaning.strip().casefold()
        candidate = name.casefold()
        if query == candidate:
            return 1_000
        if query in candidate:
            return 700 + len(query)
        tokens = tuple(
            token
            for token in "".join(
                character if character.isalnum() else " "
                for character in query
            ).split()
            if token
        )
        searchable = f"{candidate} {category.casefold()}"
        matched = sum(token in searchable for token in tokens)
        return 100 * matched if matched and matched == len(tokens) else 0

    ranked: list[tuple[Any, list[str], int]] = []
    for row in rows:
        if not role_matches(row.type):
            continue
        scores = {
            meaning: score(meaning, name=row.name, category=row.type)
            for meaning in meanings
        }
        matched = [meaning for meaning in meanings if scores[meaning] > 0]
        if matched:
            ranked.append((row, matched, sum(scores.values())))
    ranked.sort(
        key=lambda item: (-item[2], item[0].name.casefold(), item[0].class_id)
    )
    selected = ranked[:MAX_METADATA_DISCOVERY_LIMIT]
    if not selected:
        raise GatewayInputError(
            "Live type discovery found no candidate compatible with this role"
        )
    catalog_digest = canonical_sha256(
        {"return": [row.as_dict() for row in rows]}
    )
    captured: list[Any] = []

    def bind(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
        for row, _matched, _score in selected:
            captured.append(
                handles.bind_type(
                    class_id=row.class_id,
                    name=row.name,
                    type_category=row.type,
                    catalog_digest=catalog_digest,
                )
            )
        return current.with_handle_registry(handles)

    schema_digest = operation_draft_schema_digest(
        binding.record.operation,
        detected_version,
    )
    composer_digest = operation_composer_digest(
        binding.record.operation,
        detected_version,
    )
    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        context=binding.context,
        update=bind,
        event_type="handles.bound",
    )
    candidates = [
        {
            "handle": bound.handle,
            "label": bound.name,
            "role": role,
            "matched_meanings": list(selected[index][1]),
        }
        for index, bound in enumerate(captured)
    ]
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
            "type_candidates": candidates,
            "candidate_count": len(candidates),
            "selection_required": True,
            "selection_rule": "copy_one_returned_type_candidate.handle",
        }
    )
    return payload


def dispatch_operation_draft_preview(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    """Reserve, create/resume through canonical ingress, then commit the seal."""

    state_dir = resolve_transaction_state_directory(args, env=env)
    draft_store = OperationDraftStore(state_dir)
    inspected = draft_store.inspect(
        args.draft_id,
        task_authority=args.task_authority,
    )
    if (
        inspected.composition is not None
        and inspected.composition.get("compound_parent") is not None
    ):
        raise GatewayInputError(
            "Compound Undo child Drafts return to their parent and cannot be "
            "previewed independently"
        )
    schema_digest = operation_draft_schema_digest(
        inspected.operation, inspected.version
    )
    composer_digest = operation_composer_digest(
        inspected.operation,
        inspected.version,
    )
    if inspected.version != detected_version:
        raise OperationDraftBindingDrift(
            "Operation Draft version does not match the connected Wwise version.",
            details={
                "draft_version": inspected.version,
                "live_version": detected_version,
            },
        )
    inspected.require_standard_intent()
    # Some checked Business Drafts are themselves closed requests to preview a
    # project change.  Do not make the caller restate that fact with the easily
    # misread generic ``--apply`` transport flag.
    action = draft_action(inspected.operation, inspected.version)
    if action is DraftAction.CHANGE_WITH_IMPLICIT_APPLY:
        args.apply = True
    elif action is DraftAction.CHANGE and not args.apply:
        raise GatewayInputError("Change intent is missing. Follow the exact checked continuation.")
    policy = load_gateway_config(env).config.project_modification_policy
    reservation: Any | None = None
    reserve_transaction_id: Callable[[], str] | None = None
    if inspected.state is OperationDraftState.EDITABLE:
        materialized = draft_store.materialize_request(
            args.draft_id,
            task_authority=args.task_authority,
            expected_revision=args.expected_revision,
            schema_digest=schema_digest,
            composer_digest=composer_digest,
        )
        check = inspected.check
        if (
            not isinstance(check, Mapping)
            or check.get("source_revision") != inspected.revision - 1
            or check.get("request_digest") != materialized.request_digest
            or check.get("schema_digest") != inspected.schema_digest
            or check.get("composer_digest") != inspected.composer_digest
            or check.get("live_version") != inspected.version
            or not isinstance(check.get("project_guard"), Mapping)
            or not isinstance(check.get("prepared_digest"), str)
            or not isinstance(check.get("runtime_guard_fingerprint"), str)
        ):
            raise OperationDraftCheckRequired(
                "The current Operation Draft revision needs matching successful "
                "live-check evidence before Preview."
            )
        request_payload = materialized.request
        preview_draft = materialized.record
        request_digest = materialized.request_digest
        expected_project_guard = check["project_guard"]
        expected_prepared_digest = check["prepared_digest"]
        expected_runtime_guard_fingerprint = check[
            "runtime_guard_fingerprint"
        ]

        def reserve_after_live_validation() -> str:
            nonlocal reservation
            reservation = draft_store.reserve_seal(
                args.draft_id,
                task_authority=args.task_authority,
                expected_revision=args.expected_revision,
                schema_digest=schema_digest,
                composer_digest=composer_digest,
                transaction_id=new_transaction_id(),
                apply=bool(args.apply),
                ttl_seconds=args.ttl,
                policy=policy,
            )
            return reservation.transaction_id

        reserve_transaction_id = reserve_after_live_validation
    else:
        reservation = draft_store.reserve_seal(
            args.draft_id,
            task_authority=args.task_authority,
            expected_revision=args.expected_revision,
            schema_digest=schema_digest,
            composer_digest=composer_digest,
            transaction_id=new_transaction_id(),
            apply=bool(args.apply),
            ttl_seconds=args.ttl,
            policy=policy,
        )
        request_payload = reservation.request
        preview_draft = reservation.record
        request_digest = reservation.record.check["request_digest"]
        expected_project_guard = reservation.project_guard
        expected_prepared_digest = reservation.check_prepared_digest
        expected_runtime_guard_fingerprint = (
            reservation.check_runtime_guard_fingerprint
        )
    sealed_transaction_state: str | None = None
    sealed_artifact_hash: str | None = None
    if (
        reservation is not None
        and reservation.record.state is OperationDraftState.SEALED
    ):
        seal = reservation.record.seal
        if not isinstance(seal, Mapping):
            raise OperationDraftSealReplayMismatch(
                "Sealed Operation Draft is missing its durable Preview binding."
            )
        sealed_transaction_state = seal.get("transaction_state")
        sealed_artifact_hash = seal.get("artifact_hash")
        if not isinstance(sealed_transaction_state, str) or not isinstance(
            sealed_artifact_hash, str
        ):
            raise OperationDraftSealReplayMismatch(
                "Sealed Operation Draft has an incomplete durable Preview binding."
            )
        transaction_store = TransactionStore(state_dir)
        try:
            sealed_snapshot = transaction_store.load_snapshot(
                reservation.transaction_id
            )
        except TransactionNotFound as exc:
            raise OperationDraftSealReplayMismatch(
                "Sealed Operation Draft cannot be replayed because its immutable "
                "transaction Preview is missing."
            ) from exc
        _validate_draft_transaction_snapshot(
            snapshot=sealed_snapshot,
            reservation=reservation,
            artifact_hash=sealed_artifact_hash,
            transaction_state=sealed_transaction_state,
            ttl_seconds=args.ttl,
        )
    previewed = create_transaction_preview(
        request_payload,
        args=args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
        common=common,
        reserved_transaction_id=(
            None if reservation is None else reservation.transaction_id
        ),
        reserve_transaction_id=reserve_transaction_id,
        expected_project_guard=expected_project_guard,
        expected_policy=policy,
        expected_prepared_digest=expected_prepared_digest,
        expected_runtime_guard_fingerprint=expected_runtime_guard_fingerprint,
        existing_preview_required=(
            reservation is not None
            and reservation.record.state is OperationDraftState.SEALED
        ),
        expected_artifact_hash=sealed_artifact_hash,
        expected_transaction_state=sealed_transaction_state,
        preview_draft=preview_draft,
        request_digest=request_digest,
    )
    if previewed.get("ok") is not True:
        return previewed
    if reservation is None:
        raise OperationDraftSealReplayMismatch(
            "Canonical ingress completed without publishing the Draft seal reservation."
        )
    transaction_id = previewed.get("transaction_id")
    artifact_hash = previewed.get("artifact_hash")
    transaction_state = previewed.get("state")
    if (
        transaction_id != reservation.transaction_id
        or not isinstance(artifact_hash, str)
        or not isinstance(transaction_state, str)
    ):
        raise OperationDraftSealReplayMismatch(
            "Canonical ingress returned a different reserved Preview binding."
        )
    transaction_store = TransactionStore(state_dir)
    snapshot = transaction_store.load_snapshot(reservation.transaction_id)
    _validate_draft_transaction_snapshot(
        snapshot=snapshot,
        reservation=reservation,
        artifact_hash=artifact_hash,
        transaction_state=transaction_state,
        ttl_seconds=args.ttl,
    )
    draft_store.commit_seal(
        args.draft_id,
        task_authority=args.task_authority,
        source_revision=reservation.source_revision,
        transaction_id=reservation.transaction_id,
        artifact_hash=artifact_hash,
        transaction_state=transaction_state,
    )
    return previewed


def create_transaction_preview(
    request_payload: Mapping[str, Any],
    *,
    args: argparse.Namespace,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    reserved_transaction_id: str | None = None,
    reserve_transaction_id: Callable[[], str] | None = None,
    expected_project_guard: Mapping[str, Any] | None = None,
    expected_policy: str | None = None,
    expected_prepared_digest: str | None = None,
    expected_runtime_guard_fingerprint: str | None = None,
    existing_preview_required: bool = False,
    expected_artifact_hash: str | None = None,
    expected_transaction_state: str | None = None,
    preview_draft: OperationDraftRecord | None = None,
    request_digest: str | None = None,
) -> dict[str, Any]:
    """Create one durable Preview from raw canonical operation-request JSON.

    This is the single production ingress shared by every current or future
    request Adapter.  It owns the complete fail-fast host/locality checks,
    project and runtime guards, canonical reparse/preparation, immutable store
    write, authorization state, and bounded review result.
    """

    if reserved_transaction_id is not None and reserve_transaction_id is not None:
        raise ValueError(
            "reserved_transaction_id and reserve_transaction_id are mutually exclusive"
        )
    if not isinstance(request_payload, Mapping) or (
        request_payload.get("contract")
        in {PREPARED_OPERATION_CONTRACT, TRANSACTION_PREVIEW_CONTRACT}
        or "prepared_operation" in request_payload
    ):
        raise GatewayInputError(
            "Transaction preview ingress requires one raw canonical "
            "operation-request JSON object; parsed, prepared, and Preview "
            "objects cannot bypass canonical reparse."
        )

    authoring_boundary = live_authoring_transaction_boundary(
        request_payload,
        command=args.command,
        live_info=live_info,
        common=common,
    )
    if authoring_boundary is not None:
        return authoring_boundary
    locality_boundary = local_filesystem_transaction_boundary(
        request_payload,
        command=args.command,
        endpoint_host=connection.host,
        common=common,
    )
    if locality_boundary is not None:
        return locality_boundary

    # Every request that reaches Preview construction is reparsed here.  The
    # artifact builder below repeats that parse at the immutable seam.  The
    # raw host/locality boundaries intentionally precede semantic parsing so
    # unavailable-host and remote-filesystem failures remain fail-fast.
    canonical_request = parse_operation_request(
        request_payload,
        expected_version=detected_version,
    ).as_dict()
    transaction_verify_terminal_budget(canonical_request)
    project_guard_mode, target_project_path = transaction_project_guard_spec(
        canonical_request,
        version=detected_version,
    )
    project, project_call = current_project(
        dispatcher,
        connection=connection,
        version=detected_version,
        allow_none=project_guard_mode != PROJECT_GUARD_INVARIANT,
        no_project_operation=canonical_request.get("arguments", {}).get("api") if canonical_request.get("operation") == "waapi.call" else None,
        live_info=live_info,
    )
    config_resolution = load_gateway_config(env)
    configuration = selected_connection_binding(env, resolution=config_resolution)
    attest_draft_live_connection(
        args, env=env, live_info=live_info, project=project, configuration=configuration,
    )
    state_dir = resolve_transaction_state_directory(args, env=env)
    if project is not None:
        require_runtime_directory_outside_project(state_dir, project=project)
    if target_project_path is not None:
        require_runtime_directory_outside_project(
            state_dir,
            project={"path": target_project_path},
        )
    project_guard = build_project_guard(
        endpoint=common["endpoint"],
        version=detected_version,
        live_info=live_info,
        project=project,
        project_guard_mode=project_guard_mode,
        target_project_path=target_project_path,
    )
    if expected_project_guard is not None and (
        not isinstance(expected_project_guard, Mapping)
        or dict(expected_project_guard) != project_guard
    ):
        raise OperationDraftBindingDrift(
            "Live project/runtime context changed after the Operation Draft check."
        )
    current_policy = config_resolution.config.project_modification_policy
    if expected_policy is not None and current_policy != expected_policy:
        raise OperationDraftSealReplayMismatch(
            "Project modification policy changed after the seal reservation.",
            details={
                "reserved_policy": expected_policy,
                "current_policy": current_policy,
            },
        )
    if args.apply and current_policy == "read_only":
        raise GatewayInputError(
            "project_modification_policy=read_only blocks transaction "
            "requested project change"
        )
    store = TransactionStore(state_dir)
    if reserved_transaction_id is not None:
        try:
            existing_snapshot = store.load_snapshot(reserved_transaction_id)
        except TransactionNotFound:
            existing_snapshot = None
        if existing_snapshot is not None:
            return _resume_reserved_transaction_preview(
                snapshot=existing_snapshot,
                configuration=configuration,
                store=store,
                canonical_request=canonical_request,
                project_guard=project_guard,
                ttl_seconds=args.ttl,
                apply=bool(args.apply),
                policy=current_policy,
                common=common,
                project_call=project_call,
                continuation_state_dir=args.state_dir,
                expected_prepared_digest=expected_prepared_digest,
                expected_runtime_guard_fingerprint=(
                    expected_runtime_guard_fingerprint
                ),
                expected_artifact_hash=expected_artifact_hash,
                expected_transaction_state=expected_transaction_state,
            )
        if existing_preview_required:
            raise OperationDraftSealReplayMismatch(
                "Sealed Operation Draft cannot be replayed because its immutable "
                "transaction Preview is missing."
            )
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )
    read_call = metadata_cached_read_call(
        read_call,
        connection=connection,
        version=detected_version,
        live_info=live_info,
        project=project,
        state_dir=state_dir,
    )
    artifact = build_transaction_preview_artifact(
        request_payload,
        live_version=detected_version,
        read_call=read_call,
        project_guard=project_guard,
        history_resolver=gateway_history_resolver(store, project_guard),
        copy_proof_context=source_copy_preview_context(request=canonical_request, configuration=configuration,
            project_guard=project_guard, state_dir=state_dir, draft=preview_draft, request_digest=request_digest),
        skill_root=gateway_config.SKILL_ROOT,
        ttl_seconds=args.ttl,
    ).as_dict()
    if canonical_request.get("arguments", {}).get("api") in soundengine_control_business_operations():
        artifact["prepared_operation"]["pre_state"]["soundengine_authority"] = soundengine_authority_snapshot(
            canonical_request, state_dir=state_dir,
            context=_runtime_game_object_context_from_live(
                endpoint=common["endpoint"], project=project,
                detected_version=detected_version, live_info=live_info,
            ),
        )
    if str(canonical_request.get("arguments", {}).get("api")).startswith("ak.wwise.core.transport."):
        artifact["prepared_operation"]["pre_state"]["transport_authority"] = runtime_transport_authority_snapshot(
            canonical_request, state_dir=state_dir,
            context=_runtime_transport_context_from_live(endpoint=common["endpoint"], project=project,
                detected_version=detected_version, live_info=live_info))
    artifact["connection_configuration"] = configuration
    prepared = require_mapping(
        artifact.get("prepared_operation"),
        "prepared operation",
    )
    pre_state = require_mapping(
        prepared.get("pre_state"),
        "prepared pre-state",
    )
    if getattr(args, "design", False):
        operation = canonical_request["operation"]
        if operation == "waapi.call":
            operation = canonical_request["arguments"]["api"]
        review = design_preview(operation, prepared)
        review["limitations"].append(
            "No Draft retained. A later explicit change requires a fresh typed request "
            "and fresh selection of any targets."
        )
        return design_receipt(args.command, review)
    if pre_state.get('source_copy_saved_proof', {}).get('status') == 'baseline_save_pending':
        raise GatewayInputError('Selected project documents are dirty; follow the checked Draft baseline Save continuation or explicitly decline it before copy Preview.')
    sealed_contract = pre_state.get("execution_contract")
    if (
        isinstance(sealed_contract, Mapping)
        and sealed_contract.get("effect") == "read"
    ):
        if sealed_read_transaction_contract(artifact) is None:
            raise GatewayInputError(
                "Read transaction preview did not match its current packaged "
                "execution contract."
            )
        if args.apply:
            raise GatewayInputError(
                "preview --apply is reserved for project or process changes; "
                "omit --apply for this read transaction."
            )
    if (
        expected_prepared_digest is not None
        and canonical_sha256(prepared) != expected_prepared_digest
    ):
        raise OperationDraftBindingDrift(
            "Live identity, metadata, or pre-state changed after the Operation Draft check."
        )
    runtime_guard = require_mapping(artifact.get("runtime_guard"), "runtime guard")
    if (
        expected_runtime_guard_fingerprint is not None
        and runtime_guard.get("fingerprint") != expected_runtime_guard_fingerprint
    ):
        raise OperationDraftBindingDrift(
            "Packaged runtime changed after the Operation Draft check."
        )
    decision = PreviewAuthorization.for_artifact(artifact)
    transaction_id = (
        reserved_transaction_id
        or (reserve_transaction_id() if reserve_transaction_id is not None else None)
        or new_transaction_id()
    )
    try:
        created = store.create_preview(transaction_id, artifact)
    except PreviewAlreadyExists:
        if reserved_transaction_id is None:
            raise
        existing_snapshot = store.load_snapshot(transaction_id)
        return _resume_reserved_transaction_preview(
            snapshot=existing_snapshot,
            configuration=configuration,
            store=store,
            canonical_request=canonical_request,
            project_guard=project_guard,
            ttl_seconds=args.ttl,
            apply=bool(args.apply),
            policy=current_policy,
            common=common,
            project_call=project_call,
            continuation_state_dir=args.state_dir,
            candidate_artifact=artifact,
            expected_prepared_digest=expected_prepared_digest,
            expected_runtime_guard_fingerprint=(
                expected_runtime_guard_fingerprint
            ),
        )
    if decision.preview_state(apply=args.apply, policy=current_policy) == "policy_authorized":
        transaction = store.authorize_by_policy(
            transaction_id,
            policy="allow_changes",
            authority=POLICY_AUTHORIZATION_AUTHORITY,
        )
        authorization = {
            "mode": AUTHORIZATION_MODE_POLICY,
            "policy": "allow_changes",
            "authority": POLICY_AUTHORIZATION_AUTHORITY,
            "explicit_confirmation": False,
            "notice_required": True,
        }
        next_command = gateway_copy.transaction_next_command(
            "execute",
            ["execute", transaction_id],
            state_dir=args.state_dir,
        )
        status = TransactionState.POLICY_AUTHORIZED.value
    else:
        transaction = store.submit_for_confirmation(transaction_id)
        authorization = {
            "mode": AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,
            "policy": current_policy,
            "explicit_confirmation": False,
            "notice_required": True,
            "requires_later_user_message": True,
        }
        if decision.confirmation_only and not decision.read:
            authorization["reason"] = "dangerous_host_control_requires_confirmation"
        next_command = gateway_copy.transaction_next_command(
            "transaction-show",
            ["transaction-show", transaction_id, "--summary-only"],
            state_dir=args.state_dir,
            requires_later_user_message=True,
        )
        status = TransactionState.AWAITING_CONFIRMATION.value
    cleanup = transaction_cleanup_payload(prepared, phase="preview")
    try:
        review = transaction_show_summary(
            artifact,
            store.read_events(transaction_id),
            state_dir=store.state_dir,
        )
    except GatewayResultShapeError as exc:
        exc.details.update(
            {
                "transaction_id": transaction_id,
                "state": transaction.state.value,
                "artifact_hash": created.artifact_hash,
            }
        )
        raise
    project_call_summary = (
        dispatch_call_summary(project_call)
        if isinstance(project_call, Mapping)
        else None
    )
    agent_result = transaction_agent_result(
        request=require_mapping(artifact.get("request"), "transaction request"),
        transaction_id=transaction_id,
        artifact_hash=created.artifact_hash,
        state=transaction.state.value,
        executed=False,
        authorization=authorization,
        cleanup=cleanup,
        next_command=next_command,
    )
    return {
        "ok": True,
        "status": status,
        **common,
        "transaction_id": transaction_id,
        "state": transaction.state.value,
        "artifact_hash": created.artifact_hash,
        **review,
        "project_call": project_call_summary,
        "executed": False,
        "verified": False,
        "change_requested": bool(args.apply),
        "authorization": authorization,
        "cleanup": cleanup,
        "next_command": next_command,
        "agent_result": agent_result,
    }


def _resume_reserved_transaction_preview(
    *,
    snapshot: Any,
    configuration: Mapping[str, Any],
    store: TransactionStore,
    canonical_request: Mapping[str, Any],
    project_guard: Mapping[str, Any],
    ttl_seconds: int,
    apply: bool,
    policy: str,
    common: Mapping[str, Any],
    project_call: Mapping[str, Any],
    continuation_state_dir: str | Path | None = None,
    candidate_artifact: Mapping[str, Any] | None = None,
    expected_prepared_digest: str | None = None,
    expected_runtime_guard_fingerprint: str | None = None,
    expected_artifact_hash: str | None = None,
    expected_transaction_state: str | None = None,
) -> dict[str, Any]:
    """Resume one reserved immutable Preview without allocating another id."""

    artifact = snapshot.preview.artifact
    if not isinstance(artifact, Mapping):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction Preview is not a JSON object."
        )
    if (
        artifact.get("request") != canonical_request
        or artifact.get("connection_configuration") != configuration
        or artifact.get("project_guard") != project_guard
        or _preview_artifact_ttl_seconds(artifact) != ttl_seconds
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction Preview does not match the durable Draft seal."
        )
    prepared = artifact.get("prepared_operation")
    runtime_guard = artifact.get("runtime_guard")
    if not isinstance(prepared, Mapping) or not isinstance(runtime_guard, Mapping):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction is missing its checked prepared/runtime binding."
        )
    if (
        expected_prepared_digest is not None
        and canonical_sha256(prepared) != expected_prepared_digest
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction prepared state differs from the checked Draft."
        )
    if (
        expected_runtime_guard_fingerprint is not None
        and runtime_guard.get("fingerprint")
        != expected_runtime_guard_fingerprint
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction runtime differs from the checked Draft."
        )
    if candidate_artifact is not None and _preview_artifact_replay_core(
        artifact
    ) != _preview_artifact_replay_core(candidate_artifact):
        raise OperationDraftSealReplayMismatch(
            "Concurrent seal preparation disagreed with the immutable reserved Preview."
        )
    if (
        expected_artifact_hash is not None
        and snapshot.preview.artifact_hash != expected_artifact_hash
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction artifact hash differs from the sealed Draft."
        )
    transaction_id = snapshot.record.transaction_id
    decision = require_current_preview_authority(artifact)
    desired_state = TransactionState(decision.preview_state(apply=apply, policy=policy))
    record = snapshot.record
    if (
        expected_transaction_state is not None
        and record.state.value != expected_transaction_state
    ):
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction state differs from the sealed Draft.",
            details={
                "expected_state": expected_transaction_state,
                "actual_state": record.state.value,
            },
        )
    if record.state is TransactionState.DRAFT:
        if desired_state is TransactionState.POLICY_AUTHORIZED:
            record = store.authorize_by_policy(
                transaction_id,
                policy="allow_changes",
                authority=POLICY_AUTHORIZATION_AUTHORITY,
            )
        else:
            record = store.submit_for_confirmation(transaction_id)
    elif record.state is not desired_state:
        raise OperationDraftSealReplayMismatch(
            "Reserved transaction already advanced to an incompatible state.",
            details={
                "expected_state": desired_state.value,
                "actual_state": record.state.value,
            },
        )
    if desired_state is TransactionState.POLICY_AUTHORIZED:
        authorization = {
            "mode": AUTHORIZATION_MODE_POLICY,
            "policy": "allow_changes",
            "authority": POLICY_AUTHORIZATION_AUTHORITY,
            "explicit_confirmation": False,
            "notice_required": True,
        }
        next_command = gateway_copy.transaction_next_command(
            "execute",
            ["execute", transaction_id],
            state_dir=continuation_state_dir,
        )
    else:
        authorization = {
            "mode": AUTHORIZATION_MODE_EXPLICIT_CONFIRMATION,
            "policy": policy,
            "explicit_confirmation": False,
            "notice_required": True,
            "requires_later_user_message": True,
        }
        if decision.confirmation_only and not decision.read:
            authorization["reason"] = "dangerous_host_control_requires_confirmation"
        next_command = gateway_copy.transaction_next_command(
            "transaction-show",
            ["transaction-show", transaction_id, "--summary-only"],
            state_dir=continuation_state_dir,
            requires_later_user_message=True,
        )
    cleanup = transaction_cleanup_payload(prepared, phase="preview")
    events = store.read_events(transaction_id)
    review = transaction_show_summary(artifact, events, state_dir=store.state_dir)
    agent_result = transaction_agent_result(
        request=require_mapping(artifact.get("request"), "transaction request"),
        transaction_id=transaction_id,
        artifact_hash=snapshot.preview.artifact_hash,
        state=record.state.value,
        executed=False,
        authorization=authorization,
        cleanup=cleanup,
        next_command=next_command,
    )
    return {
        "ok": True,
        "status": record.state.value,
        **common,
        "transaction_id": transaction_id,
        "state": record.state.value,
        "artifact_hash": snapshot.preview.artifact_hash,
        **review,
        "project_call": dispatch_call_summary(project_call),
        "executed": False,
        "verified": False,
        "change_requested": apply,
        "authorization": authorization,
        "cleanup": cleanup,
        "next_command": next_command,
        "agent_result": agent_result,
    }


def _validate_draft_transaction_snapshot(
    *,
    snapshot: Any,
    reservation: Any,
    artifact_hash: str,
    transaction_state: str,
    ttl_seconds: int,
) -> None:
    """Require the exact immutable transaction bound to one Draft reservation."""

    artifact = snapshot.preview.artifact
    if not isinstance(artifact, Mapping):
        raise OperationDraftSealReplayMismatch(
            "Operation Draft transaction Preview is not a JSON object."
        )
    prepared = artifact.get("prepared_operation")
    runtime_guard = artifact.get("runtime_guard")
    if not isinstance(prepared, Mapping) or not isinstance(runtime_guard, Mapping):
        raise OperationDraftSealReplayMismatch(
            "Draft transaction is missing its checked prepared/runtime binding."
        )
    if (
        snapshot.preview.artifact_hash != artifact_hash
        or snapshot.record.state.value != transaction_state
        or artifact.get("request") != reservation.request
        or artifact.get("project_guard") != reservation.project_guard
        or _preview_artifact_ttl_seconds(artifact) != ttl_seconds
        or canonical_sha256(prepared) != reservation.check_prepared_digest
        or runtime_guard.get("fingerprint")
        != reservation.check_runtime_guard_fingerprint
    ):
        raise OperationDraftSealReplayMismatch(
            "Immutable transaction state does not match the durable Draft binding."
        )


def _preview_artifact_ttl_seconds(artifact: Mapping[str, Any]) -> int | None:
    created_at = artifact.get("created_at")
    expires_at = artifact.get("expires_at")
    if not isinstance(created_at, str) or not isinstance(expires_at, str):
        return None
    try:
        created = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        expires = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    seconds = (expires - created).total_seconds()
    return int(seconds) if seconds.is_integer() and seconds > 0 else None


def _preview_artifact_replay_core(
    artifact: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        key: value
        for key, value in artifact.items()
        if key not in {"created_at", "expires_at"}
    }


def dispatch_transaction_command(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    store = resolve_transaction_store(args, env=env)
    transaction_id = args.transaction_id
    try:
        sealed = store.load_preview(transaction_id).artifact
        api = sealed.get('request', {}).get('arguments', {}).get('api')
        resource_lease = AuthoringResourceStore(store.state_dir).lease() if api in MODEL_OPERATIONS else nullcontext()
        runtime_resource_lease = (RuntimeTransportHandleStore(store.state_dir).lease() if str(api).startswith("ak.wwise.core.transport.") else
            soundengine_resource_lease(store.state_dir) if api in soundengine_control_business_operations() else nullcontext())
        save_origin = sealed.get('prepared_operation', {}).get('pre_state', {}).get('source_copy_save_origin')
        parent_lease = (store.execution_lease(save_origin['parent']['transaction_id'])
            if isinstance(save_origin, Mapping) and save_origin.get('stage') == 'final' else nullcontext())
        with parent_lease, store.execution_lease(transaction_id), resource_lease, runtime_resource_lease:
            return _dispatch_transaction_command_with_execution_lease(
                args,
                env=env,
                connection=connection,
                detected_version=detected_version,
                live_info=live_info,
                dispatcher=dispatcher,
                common=common,
                store=store,
            )
    except TransactionExecutionInProgress:
        record = store.load(transaction_id)
        return {
            "ok": False,
            "status": "execution_in_progress",
            **common,
            "transaction_id": transaction_id,
            "state": record.state.value,
            "error_code": "TRANSACTION_EXECUTION_IN_PROGRESS",
            "message": (
                "Another command currently owns this transaction's execution lease; "
                "no durable state was changed. Try again after that command finishes."
            ),
            "automatic_retry": False,
        }


def _dispatch_transaction_command_with_execution_lease(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    store: TransactionStore,
) -> dict[str, Any]:
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
    )

    transaction_id = args.transaction_id
    record = store.load(transaction_id)
    preview = store.load_preview(transaction_id)
    artifact = preview.artifact
    if not isinstance(artifact, Mapping):
        raise GatewayInputError("transaction preview artifact must be a JSON object")
    prepared = require_mapping(artifact.get("prepared_operation"), "prepared operation")
    sealed_request = require_mapping(artifact.get("request"), "transaction request")
    authoring_boundary = live_authoring_transaction_boundary(
        sealed_request,
        command=args.command,
        live_info=live_info,
        common=common,
    )
    if authoring_boundary is not None:
        return authoring_boundary
    locality_boundary = local_filesystem_transaction_boundary(
        sealed_request,
        command=args.command,
        endpoint_host=connection.host,
        common=common,
    )
    if locality_boundary is not None:
        return locality_boundary
    if record.state is TransactionState.EXECUTING:
        recovered = store.mark_execution_indeterminate(
            transaction_id,
            details={
                "reason": "A previous process stopped after execution_started without recording a result.",
                "automatic_retry": False,
            },
        )
        return {
            "ok": False,
            "status": "indeterminate",
            **common,
            "transaction_id": transaction_id,
            "state": recovered.state.value,
            "message": "The previous execution attempt is indeterminate and will not be retried automatically.",
            "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate"),
            "automatic_retry": False,
        }

    if args.command == "execute":
        if record.state not in {
            TransactionState.CONFIRMED,
            TransactionState.POLICY_AUTHORIZED,
        }:
            raise InvalidTransition(
                f"Transaction {transaction_id!r} must be explicitly confirmed or "
                "policy-authorized before execution; "
                f"current state is {record.state.value!r}."
            )
        PreviewAuthorization.for_artifact(
            artifact, policy_authorized=record.state is TransactionState.POLICY_AUTHORIZED,
        )
        authorization_events = store.read_events(transaction_id)
        authorization = transaction_authorization(
            record=record,
            events=authorization_events,
        )
        current_policy = load_gateway_config(env).config.project_modification_policy
        if (
            record.state is TransactionState.POLICY_AUTHORIZED
            and current_policy != "allow_changes"
        ):
            repreview = store.require_repreview(
                transaction_id,
                expected_authorization=record.state,
                details={
                    "error_code": "PROJECT_MODIFICATION_POLICY_CHANGED",
                    "authorized_policy": "allow_changes",
                    "current_policy": current_policy,
                    "executed": False,
                },
            )
            return {
                "ok": False,
                "status": "repreview_required",
                "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                **common,
                "transaction_id": transaction_id,
                "state": repreview.state.value,
                "error_code": "PROJECT_MODIFICATION_POLICY_CHANGED",
                "message": (
                    "The transaction was authorized by allow_changes, but the "
                    f"current policy is {current_policy}; create a new preview."
                ),
                "authorization": {
                    **authorization,
                    "current_policy": current_policy,
                },
                "executed": False,
                "verified": False,
                "cleanup": transaction_cleanup_payload(prepared, phase="preview"),
            }
        request_payload = require_mapping(artifact.get("request"), "transaction request")
        transaction_verify_terminal_budget(request_payload)
        project_guard_mode, target_project_path = transaction_project_guard_spec(
            request_payload,
            version=detected_version,
        )
        project, project_call = current_project(
            dispatcher,
            connection=connection,
            version=detected_version,
            allow_none=project_guard_mode != PROJECT_GUARD_INVARIANT,
            no_project_operation=request_payload.get("arguments", {}).get("api") if request_payload.get("operation") == "waapi.call" else None,
            live_info=live_info,
        )
        current_guard = build_project_guard(
            endpoint=common["endpoint"],
            version=detected_version,
            live_info=live_info,
            project=project,
            project_guard_mode=project_guard_mode,
            target_project_path=target_project_path,
        )
        try:
            guard_validation = validate_transaction_guards(
                artifact,
                current_project_guard=current_guard,
                skill_root=gateway_config.SKILL_ROOT,
            )
        except TransactionGuardError as exc:
            repreview = store.require_repreview(
                transaction_id,
                expected_authorization=record.state,
                details=exc.as_dict(),
            )
            return {
                "ok": False,
                "status": "repreview_required",
                "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                **common,
                "transaction_id": transaction_id,
                "state": repreview.state.value,
                "error_code": exc.error_code,
                "message": str(exc),
                "details": exc.details,
                "guard_validation": exc.as_dict(),
                "executed": False,
                "verified": False,
                "cleanup": transaction_cleanup_payload(prepared, phase="preview"),
            }
        log_plan = prepared.get('verification_plan', {})
        if (log_plan.get('kind') == 'log-channel-effect'
                and log_plan.get('native_observation_support') != runtime_log_observation_support(live_info)):
            role_validation = {'ok': False, 'status': 'repreview_required',
                'error_code': 'LOG_OBSERVATION_HOST_DRIFT',
                'message': 'Log observation host/build differs from the immutable Preview.'}
        else:
            from wwise_waapi.source_copy_proof import KEY, ORIGIN
            pre_state = prepared.get("pre_state", {})
            saved_baseline = pre_state.get(KEY)
            needs_copy_proof = pre_state.get(ORIGIN) is not None or (
                isinstance(saved_baseline, Mapping) and saved_baseline.get("status") == "ready")
            role_validation = validate_prepared_roles(prepared, read_call=read_call,
                history_resolver=gateway_history_resolver(store, artifact["project_guard"]),
                copy_proof_context=source_copy_proof_context(
                    configuration=selected_connection_binding(env),
                    project_guard=current_guard, state_dir=store.state_dir) if needs_copy_proof else None)
        if role_validation.get("ok") is not True:
            repreview = store.require_repreview(
                transaction_id,
                expected_authorization=record.state,
                details={"error_code": "ROLE_GUARD_MISMATCH", "role_validation": role_validation},
            )
            return {
                "ok": False,
                "status": "repreview_required",
                "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                **common,
                "transaction_id": transaction_id,
                "state": repreview.state.value,
                "error_code": "ROLE_GUARD_MISMATCH",
                "role_validation": role_validation,
                "executed": False,
                "verified": False,
                "cleanup": transaction_cleanup_payload(prepared, phase="preview"),
            }
        dispatch_payload = require_mapping(prepared.get("dispatch"), "prepared dispatch")
        operation = str(request_payload.get("operation"))
        spec = describe_operation(operation)
        call_uri = dispatch_payload.get("uri")
        if not isinstance(call_uri, str):
            raise OperationContractError(
                "PREVIEW_DISPATCH_MISMATCH",
                "Immutable prepared dispatch lacks a WAAPI URI.",
            )
        if operation != "waapi.call" and call_uri != spec.uri:
            raise OperationContractError(
                "PREVIEW_DISPATCH_MISMATCH",
                "Immutable prepared dispatch URI does not match its closed operation registry entry.",
                details={"operation": operation, "expected": spec.uri, "actual": dispatch_payload.get("uri")},
            )
        capability = live_capability(
            detected_version,
            call_uri,
            live_info=live_info,
        )
        read_transaction_contract = sealed_read_transaction_contract(artifact)
        if (
            capability.execution_contract.get("effect") == "read"
            and read_transaction_contract is None
        ):
            raise OperationContractError(
                "PREVIEW_DISPATCH_MISMATCH",
                "Immutable read transaction no longer matches its sealed and "
                "current packaged execution contract.",
                details={
                    "operation": operation,
                    "uri": call_uri,
                },
            )
        if operation == "waapi.call" and capability.preferred_route != "transaction_operation":
            raise OperationContractError(
                "PREVIEW_DISPATCH_MISMATCH",
                "waapi.call preview no longer resolves to a reviewed transaction route.",
                details={"operation": operation, "uri": call_uri, "route": capability.preferred_route},
            )
        if operation == "waapi.undoGroup":
            request_arguments = request_payload.get("arguments")
            if not isinstance(request_arguments, Mapping):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Immutable waapi.undoGroup request lacks its arguments object.",
                )
            request_plan = build_undo_group_execution_plan(
                detected_version,
                request_arguments,
            )
            stored_pre_state = prepared.get("pre_state")
            stored_plan = (
                stored_pre_state.get("execution_plan")
                if isinstance(stored_pre_state, Mapping)
                else None
            )
            if not isinstance(stored_plan, Mapping):
                raise OperationContractError(
                    "PREVIEW_DISPATCH_MISMATCH",
                    "Immutable waapi.undoGroup execution plan is missing.",
                )
            stored_calls = stored_plan.get("calls")
            request_calls = request_plan.get("calls")
            binding_keys = (
                "child_operation", "child_request", "child_schema_digest", "api",
                "timeout_seconds", "result_limit_bytes",
            )
            plan_bound = (
                isinstance(stored_calls, list)
                and isinstance(request_calls, list)
                and len(stored_calls) == len(request_calls)
                and stored_plan.get("begin") == request_plan.get("begin")
                and stored_plan.get("end") == request_plan.get("end")
                and stored_plan.get("cancel") == request_plan.get("cancel")
                and all(
                    isinstance(stored, Mapping)
                    and all(stored.get(key) == requested.get(key) for key in binding_keys)
                    for stored, requested in zip(stored_calls, request_calls, strict=True)
                )
            )
            if not plan_bound:
                raise OperationContractError(
                    "PREVIEW_DISPATCH_MISMATCH",
                    "Immutable waapi.undoGroup execution plan no longer matches its request.",
                )
            execution_plan = stored_plan
            role_validation_output = undo_group_role_validation_summary(role_validation)
            authorization = require_transaction_execution_authorization(
                record=record,
                events=authorization_events,
                env=env,
                read_only_transaction=False,
            )
            store.begin_execution(
                transaction_id,
                expected_authorization=record.state,
            )
            try:
                compound = dispatch_undo_group_execution_plan(
                    dispatcher,
                    connection=connection,
                    version=detected_version,
                    execution_plan=execution_plan,
                )
            except Exception as exc:  # noqa: BLE001 - begin may already have reached Wwise
                indeterminate = store.mark_execution_indeterminate(
                    transaction_id,
                    details={
                        "reason": "exception during same-connection Undo Group execution",
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                        "automatic_retry": False,
                    },
                )
                return {
                    "ok": False,
                    "status": "indeterminate",
                    **common,
                    "transaction_id": transaction_id,
                    "state": indeterminate.state.value,
                    "message": str(exc),
                    "same_connection": True,
                    "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate"),
                    "automatic_retry": False,
                }
            if compound["status"] == "execution_cancelled":
                cancelled = store.mark_execution_cancelled(
                    transaction_id,
                    details={"compound_execution": compound, "automatic_retry": False},
                )
                return {
                    "ok": False,
                    "status": "execution_cancelled",
                    **common,
                    "transaction_id": transaction_id,
                    "state": cancelled.state.value,
                    "artifact_hash": preview.artifact_hash,
                    "compound_execution": compound,
                    "role_validation": role_validation_output,
                    "guard_validation": guard_validation,
                    "project_call": project_call,
                    "executed": True,
                    "cancelled": True,
                    "rollback_verified": compound.get("rollback_verified") is True,
                    "rollback_verification_scope": "sealed_child_preflight_readbacks_only",
                    "verified": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="execution_cancelled"),
                    "automatic_retry": False,
                }
            if compound["status"] == "indeterminate":
                indeterminate = store.mark_execution_indeterminate(
                    transaction_id,
                    details={"compound_execution": compound, "automatic_retry": False},
                )
                return {
                    "ok": False,
                    "status": "indeterminate",
                    **common,
                    "transaction_id": transaction_id,
                    "state": indeterminate.state.value,
                    "artifact_hash": preview.artifact_hash,
                    "compound_execution": compound,
                    "role_validation": role_validation_output,
                    "guard_validation": guard_validation,
                    "project_call": project_call,
                    "executed": True,
                    "verified": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate"),
                    "automatic_retry": False,
                }
            result = require_mapping(compound.get("dispatch_result"), "Undo Group dispatch result")
            compound_summary = {
                "status": compound["status"],
                "same_connection": compound["same_connection"],
                "automatic_retry": compound["automatic_retry"],
                "phase_count": len(
                    require_mapping(result.get("result"), "Undo Group result").get("phases", ())
                ),
                "authoritative_phases": "dispatch_result.result.phases",
            }
            try:
                executed = store.mark_executed_unverified(
                    transaction_id,
                    details={"dispatch_result": result, "automatic_retry": False},
                )
            except Exception as exc:  # noqa: BLE001 - same-session success must not become replayable
                persistence_payload = execution_success_persistence_failure_payload(
                    common,
                    store=store,
                    transaction_id=transaction_id,
                    artifact_hash=preview.artifact_hash,
                    prepared=prepared,
                    dispatch_result=result,
                    exc=exc,
                )
                persistence_payload.update(
                    {
                        "compound_execution": compound_summary,
                        "role_validation": role_validation_output,
                        "guard_validation": guard_validation,
                        "project_call": project_call,
                        "same_connection": True,
                    }
                )
                return persistence_payload
            return {
                "ok": True,
                "status": "executed_unverified",
                **common,
                "transaction_id": transaction_id,
                "state": executed.state.value,
                "artifact_hash": preview.artifact_hash,
                "dispatch_result": result,
                "compound_execution": compound_summary,
                "role_validation": role_validation_output,
                "guard_validation": guard_validation,
                "project_call": project_call,
                "executed": True,
                "verified": False,
                "same_connection": True,
                "cleanup": transaction_cleanup_payload(
                    prepared,
                    phase="executed",
                    execution_result=result,
                ),
                "automatic_retry": False,
                "next_command": gateway_copy.transaction_next_command(
                    "verify",
                    ["verify", transaction_id],
                    state_dir=args.state_dir,
                ),
            }
        call_args = require_mapping(dispatch_payload.get("args", {}), "prepared dispatch args")
        call_options = require_mapping(dispatch_payload.get("options", {}), "prepared dispatch options")
        schema_validation = validate_semantic_payload(
            call_uri,
            call_args,
            call_options,
            version=detected_version,
            authoring_ui_profile=live_info.get("isCommandLine") is False,
        )
        verification_plan = require_mapping(
            prepared.get("verification_plan"),
            "prepared verification plan",
        )
        if verification_plan.get("kind") == "host-control-terminal":
            return dispatch_host_control_transaction(
                env=env,
                connection=connection,
                detected_version=detected_version,
                dispatcher=dispatcher,
                common=common,
                store=store,
                transaction_id=transaction_id,
                artifact_hash=preview.artifact_hash,
                prepared=prepared,
                call_uri=call_uri,
                call_args=call_args,
                call_options=call_options,
                capability=capability,
                schema_validation=schema_validation.as_dict(),
                role_validation=role_validation,
                guard_validation=guard_validation,
                project_call=project_call,
                verification_plan=verification_plan,
            )
        transport_binding_validation = None
        transport_id = (
            call_args.get("transport")
            if call_uri in {TRANSPORT_DESTROY_URI, TRANSPORT_EXECUTE_ACTION_URI}
            else None
        )
        if isinstance(transport_id, int) and not isinstance(transport_id, bool):
            try:
                if project is None:
                    raise RuntimeTransportHandleError(
                        "TRANSPORT_HANDLE_CONTEXT_DRIFT",
                        "Transport execution lacks its live project identity.",
                    )
                transport_context = _runtime_transport_context_from_live(
                    endpoint=common["endpoint"],
                    project=project,
                    detected_version=detected_version,
                    live_info=live_info,
                )
                handle_store = RuntimeTransportHandleStore(store.state_dir)
                transport_record = handle_store.resolve_native_id(
                    transport_id,
                    context=transport_context,
                )
                if prepared.get("pre_state", {}).get("transport_authority") != transport_record.binding_dict():
                    raise RuntimeTransportHandleError("TRANSPORT_HANDLE_GENERATION_DRIFT",
                        "The immutable Preview binds an older transport capability; create a new Preview.")
                transport_list = read_call(
                    "ak.wwise.core.transport.getList",
                    {},
                    {},
                ).get("list")
                matches = (
                    [
                        row
                        for row in transport_list
                        if isinstance(row, Mapping)
                        and row.get("transport") == transport_id
                    ]
                    if isinstance(transport_list, list)
                    else []
                )
                if len(matches) != 1:
                    raise RuntimeTransportHandleError(
                        "TRANSPORT_HANDLE_NOT_LIVE",
                        "Transport handle no longer resolves to exactly one live row.",
                        details={"match_count": len(matches)},
                    )
                RuntimeTransportHandleStore.validate_live_row(
                    transport_record,
                    matches[0],
                )
                transport_binding_validation = {
                    "transport_handle": transport_record.handle,
                    "live_match": True,
                    "row_identity_match": True,
                }
            except RuntimeTransportHandleError as exc:
                repreview = store.require_repreview(
                    transaction_id,
                    expected_authorization=record.state,
                    details={
                        "error_code": exc.error_code,
                        "transport_binding": exc.details,
                    },
                )
                return {
                    "ok": False,
                    "status": "repreview_required",
                    "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                    **common,
                    "transaction_id": transaction_id,
                    "state": repreview.state.value,
                    "artifact_hash": preview.artifact_hash,
                    "error_code": exc.error_code,
                    "message": str(exc),
                    "details": exc.details,
                    "role_validation": role_validation,
                    "guard_validation": guard_validation,
                    "project_call": project_call,
                    "executed": False,
                    "verified": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="preview"),
                    "automatic_retry": False,
                }
        playing_lifetimes = None
        if call_uri in soundengine_control_business_operations():
            try:
                current_authority = soundengine_authority_snapshot(
                    sealed_request, state_dir=store.state_dir,
                    context=_runtime_game_object_context_from_live(
                        endpoint=common["endpoint"], project=project,
                        detected_version=detected_version, live_info=live_info,
                    ),
                )
                if call_uri == POST_EVENT_URI:
                    playing_lifetimes = RuntimePlayingHandleStore(store.state_dir)
                    playing_lifetimes.require_lifetime_capacity()
                if prepared.get("pre_state", {}).get("soundengine_authority") != current_authority:
                    raise RuntimePlayingHandleError(
                        "SOUNDENGINE_AUTHORITY_GENERATION_DRIFT",
                        "The immutable Preview does not bind the current runtime capability generation; create a new Preview.",
                    )
            except (RuntimeGameObjectHandleError, RuntimePlayingHandleError) as exc:
                repreview = store.require_repreview(
                    transaction_id, expected_authorization=record.state,
                    details={"error_code": exc.error_code},
                )
                return {
                    "ok": False, "status": "repreview_required", **common,
                    "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                    "transaction_id": transaction_id, "state": repreview.state.value,
                    "artifact_hash": preview.artifact_hash, "error_code": exc.error_code,
                    "message": str(exc), "executed": False, "verified": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="preview"),
                    "automatic_retry": False,
                }
        game_object_binding_validation = None
        game_object_id = (
            call_args.get("gameObject")
            if call_uri
            in {
                UNREGISTER_GAME_OBJECT_URI,
                POST_EVENT_URI,
                EXECUTE_ACTION_ON_EVENT_URI,
                SEEK_ON_EVENT_URI,
                SET_SWITCH_URI,
                POST_TRIGGER_URI,
                SET_GAME_PARAMETER_URI,
                RESET_GAME_PARAMETER_URI,
                STOP_ALL_URI,
                SET_POSITION_URI,
                SET_MULTIPLE_POSITIONS_URI,
                SET_SCALING_FACTOR_URI,
                SET_AUX_SENDS_URI,
            }
            else None
        )
        if (
            isinstance(game_object_id, int)
            and not isinstance(game_object_id, bool)
            and 0 <= game_object_id <= 0xFFFFFFFFFFFFFFDF
        ):
            try:
                if project is None:
                    raise RuntimeGameObjectHandleError(
                        "GAME_OBJECT_HANDLE_CONTEXT_DRIFT",
                        "SoundEngine execution lacks its live project identity.",
                    )
                game_object_record = RuntimeGameObjectHandleStore(
                    store.state_dir
                ).resolve_native_id(
                    game_object_id,
                    context=_runtime_game_object_context_from_live(
                        endpoint=common["endpoint"],
                        project=project,
                        detected_version=detected_version,
                        live_info=live_info,
                    ),
                )
                game_object_binding_validation = {
                    "game_object_handle": game_object_record.handle,
                    "active": True,
                    "native_observability": "gateway_registration_lifecycle_only",
                }
            except RuntimeGameObjectHandleError as exc:
                repreview = store.require_repreview(
                    transaction_id,
                    expected_authorization=record.state,
                    details={"error_code": exc.error_code},
                )
                return {
                    "ok": False,
                    "status": "repreview_required",
                    "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                    **common,
                    "transaction_id": transaction_id,
                    "state": repreview.state.value,
                    "artifact_hash": preview.artifact_hash,
                    "error_code": exc.error_code,
                    "message": str(exc),
                    "role_validation": role_validation,
                    "guard_validation": guard_validation,
                    "project_call": project_call,
                    "executed": False,
                    "verified": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="preview"),
                    "automatic_retry": False,
                }
        game_object_collection_validation = None
        runtime_game_object_ids: list[int] = []
        for field in ("emitter", "listener"):
            value = call_args.get(field)
            if (
                isinstance(value, int)
                and not isinstance(value, bool)
                and 0 <= value <= 0xFFFFFFFFFFFFFFDF
            ):
                runtime_game_object_ids.append(value)
        listeners = call_args.get("listeners")
        if isinstance(listeners, list):
            runtime_game_object_ids.extend(
                value
                for value in listeners
                if isinstance(value, int)
                and not isinstance(value, bool)
                and 0 <= value <= 0xFFFFFFFFFFFFFFDF
            )
        aux_send_values = call_args.get("auxSendValues")
        if isinstance(aux_send_values, list):
            runtime_game_object_ids.extend(
                listener_id
                for row in aux_send_values
                if isinstance(row, Mapping)
                and isinstance((listener_id := row.get("listener")), int)
                and not isinstance(listener_id, bool)
                and 0 <= listener_id <= 0xFFFFFFFFFFFFFFDF
            )
        if runtime_game_object_ids:
            try:
                if project is None:
                    raise RuntimeGameObjectHandleError(
                        "GAME_OBJECT_HANDLE_CONTEXT_DRIFT",
                        "SoundEngine execution lacks its live project identity.",
                    )
                context = _runtime_game_object_context_from_live(
                    endpoint=common["endpoint"],
                    project=project,
                    detected_version=detected_version,
                    live_info=live_info,
                )
                resolved = [
                    RuntimeGameObjectHandleStore(store.state_dir).resolve_native_id(
                        native_id,
                        context=context,
                    )
                    for native_id in dict.fromkeys(runtime_game_object_ids)
                ]
                game_object_collection_validation = {
                    "game_object_handles": [record.handle for record in resolved],
                    "active": True,
                    "native_observability": "gateway_registration_lifecycle_only",
                }
            except RuntimeGameObjectHandleError as exc:
                repreview = store.require_repreview(
                    transaction_id,
                    expected_authorization=record.state,
                    details={"error_code": exc.error_code},
                )
                return {
                    "ok": False,
                    "status": "repreview_required",
                    "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                    **common,
                    "transaction_id": transaction_id,
                    "state": repreview.state.value,
                    "artifact_hash": preview.artifact_hash,
                    "error_code": exc.error_code,
                    "message": str(exc),
                    "role_validation": role_validation,
                    "guard_validation": guard_validation,
                    "project_call": project_call,
                    "executed": False,
                    "verified": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="preview"),
                    "automatic_retry": False,
                }
        playing_binding_validation = None
        playing_id = (
            call_args.get("playingId")
            if call_uri in {STOP_PLAYING_ID_URI, SEEK_ON_EVENT_URI}
            else None
        )
        if (
            isinstance(playing_id, int)
            and not isinstance(playing_id, bool)
            and 1 <= playing_id <= 0xFFFFFFFF
        ):
            try:
                if project is None:
                    raise RuntimePlayingHandleError(
                        "PLAYING_HANDLE_CONTEXT_DRIFT",
                        "SoundEngine execution lacks its live project identity.",
                    )
                playing_record = RuntimePlayingHandleStore(
                    store.state_dir
                ).resolve_native_id(
                    playing_id,
                    context=_runtime_game_object_context_from_live(
                        endpoint=common["endpoint"],
                        project=project,
                        detected_version=detected_version,
                        live_info=live_info,
                    ),
                )
                playing_binding_validation = {
                    "playing_handle": playing_record.handle,
                    "active": True,
                    "native_observability": "gateway_post_event_lifecycle_only",
                }
            except RuntimePlayingHandleError as exc:
                repreview = store.require_repreview(
                    transaction_id,
                    expected_authorization=record.state,
                    details={"error_code": exc.error_code},
                )
                return {
                    "ok": False,
                    "status": "repreview_required",
                    "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                    **common,
                    "transaction_id": transaction_id,
                    "state": repreview.state.value,
                    "artifact_hash": preview.artifact_hash,
                    "error_code": exc.error_code,
                    "message": str(exc),
                    "role_validation": role_validation,
                    "guard_validation": guard_validation,
                    "project_call": project_call,
                    "executed": False,
                    "verified": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="preview"),
                    "automatic_retry": False,
                }
        runtime_call_args = call_args
        runtime_call_options = call_options
        wire_path_adaptation: Mapping[str, Any] | None = None
        if requires_wwise_wire_path_adaptation(call_uri) and not (call_uri == 'ak.wwise.ui.model.registerWafm' and not isinstance(call_args.get('wafm'), str)):
            sealed_project_guard = artifact.get("project_guard")
            try:
                io_audit = prepared_wire_path_io_audit(
                    operation=operation,
                    call_uri=call_uri,
                    prepared=prepared,
                )
                if not isinstance(sealed_project_guard, Mapping):
                    raise WwiseWirePathError(
                        "WIRE_PATH_CONTEXT_UNAVAILABLE",
                        "The authorized path-bearing preview lacks its sealed project guard.",
                    )
                adapted_dispatch = adapt_cli_dispatch_paths(
                    uri=call_uri,
                    args=call_args,
                    options=call_options,
                    io_audit=io_audit,
                    project_guard=sealed_project_guard,
                    current_project_guard=current_guard,
                )
            except WwiseWirePathError as exc:
                adaptation_error = exc.as_dict()
                repreview = store.require_repreview(
                    transaction_id,
                    expected_authorization=record.state,
                    details={
                        "error_code": exc.error_code,
                        "wire_path_adaptation": adaptation_error,
                    },
                )
                return {
                    "ok": False,
                    "status": "repreview_required",
                    "write_dispatch": dict(PREWRITE_GUARD_REJECTION),
                    **common,
                    "transaction_id": transaction_id,
                    "state": repreview.state.value,
                    "artifact_hash": preview.artifact_hash,
                    "error_code": exc.error_code,
                    "message": str(exc),
                    "details": exc.details,
                    "schema_validation": schema_validation.as_dict(),
                    "wire_path_adaptation": adaptation_error,
                    "role_validation": role_validation,
                    "guard_validation": guard_validation,
                    "project_call": project_call,
                    "executed": False,
                    "verified": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="preview"),
                    "automatic_retry": False,
                }
            runtime_call_args = adapted_dispatch.args
            runtime_call_options = adapted_dispatch.options
            wire_path_adaptation = adapted_dispatch.proof
        wire_path_output = (
            {"wire_path_adaptation": dict(wire_path_adaptation)}
            if wire_path_adaptation is not None
            else {}
        )
        # Re-read at the final mutation boundary as well as before connecting.
        # A policy change during live guard validation must still stop execution.
        authorization = require_transaction_execution_authorization(
            record=record,
            events=authorization_events,
            env=env,
            read_only_transaction=read_transaction_contract is not None,
        )
        if call_uri == TRANSPORT_CREATE_URI:
            try:
                RuntimeTransportHandleStore(store.state_dir).require_lifetime_capacity()
            except RuntimeTransportHandleError as exc:
                raise GatewayResultShapeError(str(exc), details={"operation_dispatched": False, "executed": False}, error_code=exc.error_code) from exc
        if call_uri in MODEL_OPERATIONS:
            model_binding = request_payload['arguments']['model_binding']
            context = authoring_resource_context(args, env=env, connection=connection,
                detected_version=detected_version, live_info=live_info, dispatcher=dispatcher)
            if context != model_binding['context']:
                raise GatewayInputError('Authoring host/session/configuration changed after Preview; create a new Preview')
            resource_store = AuthoringResourceStore(resolve_transaction_state_directory(args, env=env))
            for field, kind in model_resource_roles(call_uri).items():
                receipt = resource_store.resolve(model_binding['plan'][field], context=context, kind=kind)
                if receipt != model_binding['resources'][field]:
                    raise GatewayInputError('Authoring resource ownership changed after Preview')
            if call_uri == 'ak.wwise.ui.window.close':
                resource_store.require_no_children(model_binding['plan']['window'], context=context)
        protected_provider_binding = request_payload.get("arguments", {}).get("provider_profile_binding")
        if protected_provider_binding is not None:
            from wwise_waapi.source_control_profiles import check_profile, ProviderProfileError
            selected = load_gateway_config(env)
            if (str(store.state_dir) != protected_provider_binding["state_root"]
                or str(selected.external_path) != protected_provider_binding["config_file"]
                or selected.config.source_control_profile != protected_provider_binding["profile_file"]):
                raise ProviderProfileError("Provider profile/configuration binding changed; create a new Draft")
            check_profile(protected_provider_binding)
        store.begin_execution(
            transaction_id,
            expected_authorization=record.state,
        )
        transport_authority_revocation = None
        if call_uri == TRANSPORT_DESTROY_URI:
            try:
                retired = handle_store.retire_native_id(transport_id, context=transport_context)
                transport_authority_revocation = {"retired_transport_handle_count": len(retired)}
            except (RuntimeTransportHandleError, OSError, ValueError) as exc:
                failed = store.mark_execution_indeterminate(transaction_id, details={
                    "phase": "transport_authority_consumption_before_native_dispatch", "native_dispatch_attempted": False,
                    "automatic_retry": False, "message": str(exc)})
                return {"ok": False, "status": "transport_handle_retirement_failed", **common,
                    "transaction_id": transaction_id, "state": failed.state.value,
                    "error_code": getattr(exc, "error_code", "TRANSPORT_HANDLE_PERSISTENCE_FAILED"), "message": str(exc),
                    "native_dispatch_attempted": False, "executed": False, "verified": False, "automatic_retry": False}
        if call_uri in {'ak.wwise.ui.window.close', 'ak.wwise.ui.model.destroyHandle', 'ak.wwise.ui.model.createHandle'}:
            try:
                if call_uri == 'ak.wwise.ui.model.createHandle':
                    resource_store.reserve_creation(transaction_id, parents=[model_binding['plan']['window'], model_binding['plan']['template']], context=context)
                else:
                    field = 'window' if call_uri.endswith('window.close') else 'model'
                    resource_store.consume(model_binding['plan'][field], context=context, transaction_id=transaction_id)
            except Exception as exc:
                failed = store.mark_execution_indeterminate(transaction_id, details={'phase': 'resource_retirement_before_native_dispatch',
                    'native_dispatch_attempted': False, 'automatic_retry': False, 'message': str(exc)})
                return {'ok': False, 'status': 'resource_retirement_failed', **common, 'transaction_id': transaction_id,
                    'state': failed.state.value, 'error_code': 'AUTHORING_RESOURCE_PERSISTENCE_FAILED', 'message': str(exc),
                    'native_dispatch_attempted': False, 'executed': False, 'verified': False, 'automatic_retry': False}
        soundengine_authority_revocation = None
        try:
            if call_uri in {STOP_PLAYING_ID_URI, STOP_ALL_URI, EXECUTE_ACTION_ON_EVENT_URI, UNREGISTER_GAME_OBJECT_URI}:
                soundengine_authority_revocation = consume_soundengine_control_authority(
                    call_uri, call_args, state_dir=store.state_dir,
                    context=_runtime_game_object_context_from_live(
                        endpoint=common["endpoint"], project=project,
                        detected_version=detected_version, live_info=live_info,
                    ),
                )
        except (RuntimePlayingHandleError, RuntimeGameObjectHandleError, OSError, ValueError) as exc:
            failed = store.mark_execution_indeterminate(transaction_id, details={
                "phase": "soundengine_authority_consumption_before_native_dispatch",
                "native_dispatch_attempted": False,
                "soundengine_authority_revocation": soundengine_authority_revocation,
                "automatic_retry": False,
                "error_code": getattr(exc, "error_code", "PLAYING_HANDLE_RETIREMENT_FAILED"),
                "message": str(exc),
            })
            return {
                "ok": False, "status": "playing_handle_retirement_failed", **common,
                "transaction_id": transaction_id, "state": failed.state.value,
                "error_code": getattr(exc, "error_code", "PLAYING_HANDLE_RETIREMENT_FAILED"),
                "message": str(exc), "native_dispatch_attempted": False,
                "executed": False, "verified": False,
                "soundengine_authority_revocation": soundengine_authority_revocation,
                "automatic_retry": False,
                "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate"),
            }
        try:
            if prepared.get("pre_state", {}).get("owned_result_stages"):
                result = dispatch_owned_result_stages(dispatcher, connection=connection, version=detected_version,
                    prepared=prepared, operation_timeout=float(capability.execution_contract["timeout_seconds"]))
            elif (call_uri == LOG_ADD_ITEM_URI
                    and prepared.get('verification_plan', {}).get('console') is True
                    and prepared.get('verification_plan', {}).get('native_observation_support', {}).get('state') == 'supported'):
                from wwise_waapi.runtime_log_observer import observe_console_log_add
                result = observe_console_log_add(client=dispatcher.client,
                    plan=prepared['verification_plan'], remaining=connection.deadline.remaining,
                    dispatch_once=lambda: gateway_dispatch.dispatch(dispatcher, call_uri,
                        connection=connection, version=detected_version,
                        args=runtime_call_args, options=runtime_call_options,
                        allow_destructive=True,
                        operation_timeout=float(capability.execution_contract['timeout_seconds']),
                        result_limit_bytes=int(capability.execution_contract['result_limit_bytes'])))
            else:
                result = gateway_dispatch.dispatch(
                    dispatcher,
                    call_uri,
                    connection=connection,
                    version=detected_version,
                    args=runtime_call_args,
                    options=runtime_call_options,
                    protected_provider_binding=protected_provider_binding,
                    allow_destructive=True,
                    operation_timeout=float(capability.execution_contract["timeout_seconds"]),
                    result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
                )
        except Exception as exc:  # noqa: BLE001 - execution may already have reached Wwise
            indeterminate = store.mark_execution_indeterminate(
                transaction_id,
                details={
                    "reason": "exception after execution_started",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                    "soundengine_authority_revocation": soundengine_authority_revocation,
                    "automatic_retry": False,
                    **wire_path_output,
                },
            )
            return {
                "ok": False,
                "status": "indeterminate",
                **common,
                "transaction_id": transaction_id,
                "state": indeterminate.state.value,
                "message": str(exc),
                **wire_path_output,
                "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate"),
                "soundengine_authority_revocation": soundengine_authority_revocation,
                "automatic_retry": False,
            }
        if result.get("ok") is not True:
            indeterminate = store.mark_execution_indeterminate(
                transaction_id,
                details={
                    "dispatch_result": result,
                    "soundengine_authority_revocation": soundengine_authority_revocation,
                    "automatic_retry": False,
                    **wire_path_output,
                },
            )
            return {
                "ok": False,
                "status": "indeterminate",
                **common,
                "transaction_id": transaction_id,
                "state": indeterminate.state.value,
                "dispatch_result": result,
                **wire_path_output,
                "role_validation": role_validation,
                "guard_validation": guard_validation,
                "cleanup": transaction_cleanup_payload(
                    prepared,
                    phase="indeterminate",
                    execution_result=result,
                ),
                "soundengine_authority_revocation": soundengine_authority_revocation,
                "automatic_retry": False,
            }
        soundengine_registration_epoch = None
        if call_uri == REGISTER_GAME_OBJECT_URI:
            try:
                soundengine_registration_epoch = RuntimeGameObjectHandleStore(store.state_dir).registration_epoch(
                    context=_runtime_game_object_context_from_live(
                        endpoint=common["endpoint"], project=project,
                        detected_version=detected_version, live_info=live_info,
                    ), create=True,
                )
            except (RuntimeGameObjectHandleError, OSError, ValueError) as exc:
                failed = store.mark_execution_indeterminate(transaction_id, details={
                    "phase": "soundengine_registration_epoch_after_native_dispatch",
                    "dispatch_result": result, "automatic_retry": False, "message": str(exc),
                })
                return {
                    "ok": False, "status": "game_object_handle_persistence_failed", **common,
                    "transaction_id": transaction_id, "state": failed.state.value,
                    "error_code": getattr(exc, "error_code", "GAME_OBJECT_HANDLE_PERSISTENCE_FAILED"),
                    "message": str(exc), "dispatch_result": result,
                    "executed": True, "verified": False, "automatic_retry": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate", execution_result=result),
                }
        if transport_authority_revocation is not None:
            result["transport_authority_revocation"] = transport_authority_revocation
        if call_uri == TRANSPORT_CREATE_URI:
            try:
                RuntimeTransportHandleStore(store.state_dir).begin_lifetime(
                    transport_id=result.get("result", {}).get("transport"),
                    context=_runtime_transport_context_from_live(endpoint=common["endpoint"], project=project,
                        detected_version=detected_version, live_info=live_info),
                    source_transaction_id=transaction_id, source_artifact_hash=preview.artifact_hash)
            except (RuntimeTransportHandleError, OSError, ValueError) as exc:
                failed = store.mark_execution_indeterminate(transaction_id, details={
                    "phase": "transport_lifetime_after_native_dispatch", "dispatch_result": result,
                    "automatic_retry": False, "message": str(exc)})
                return {"ok": False, "status": "transport_handle_persistence_failed", **common,
                    "transaction_id": transaction_id, "state": failed.state.value,
                    "error_code": getattr(exc, "error_code", "TRANSPORT_HANDLE_PERSISTENCE_FAILED"), "message": str(exc),
                    "dispatch_result": result, "executed": True, "verified": False, "automatic_retry": False,
                    "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate", execution_result=result)}
        if playing_lifetimes is not None:
            native_playing_id = result.get("result", {}).get("return")
            if isinstance(native_playing_id, int) and not isinstance(native_playing_id, bool) and native_playing_id > 0:
                try:
                    playing_lifetimes.begin_lifetime(
                        playing_id=native_playing_id,
                        event_id=call_args["event"], game_object_id=call_args.get("gameObject"),
                        context=_runtime_game_object_context_from_live(
                            endpoint=common["endpoint"], project=project,
                            detected_version=detected_version, live_info=live_info,
                        ),
                        source_transaction_id=transaction_id, source_artifact_hash=preview.artifact_hash,
                        capacity_checked=True,
                    )
                except (RuntimePlayingHandleError, OSError, ValueError) as exc:
                    failed = store.mark_execution_indeterminate(transaction_id, details={
                        "phase": "soundengine_playing_lifetime_after_native_dispatch",
                        "dispatch_result": result, "automatic_retry": False, "message": str(exc),
                    })
                    return {
                        "ok": False, "status": "playing_handle_persistence_failed", **common,
                        "transaction_id": transaction_id, "state": failed.state.value,
                        "error_code": getattr(exc, "error_code", "PLAYING_HANDLE_PERSISTENCE_FAILED"),
                        "message": str(exc), "dispatch_result": result,
                        "executed": True, "verified": False, "automatic_retry": False,
                        "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate", execution_result=result),
                    }
        try:
            executed = store.mark_executed_unverified(
                transaction_id,
                details={
                    "dispatch_result": result,
                    "schema_validation": schema_validation.as_dict(),
                    "role_validation": role_validation,
                    "guard_validation": guard_validation,
                    "project_call": project_call,
                    "transport_binding_validation": transport_binding_validation,
                    "game_object_binding_validation": game_object_binding_validation,
                    "playing_binding_validation": playing_binding_validation,
                    "game_object_collection_validation": game_object_collection_validation,
                    "soundengine_authority_revocation": soundengine_authority_revocation,
                    "soundengine_registration_epoch": soundengine_registration_epoch,
                    "automatic_retry": False,
                    **wire_path_output,
                },
            )
        except Exception as exc:  # noqa: BLE001 - WAAPI success must survive a local journal failure
            persistence_payload = execution_success_persistence_failure_payload(
                common,
                store=store,
                transaction_id=transaction_id,
                artifact_hash=preview.artifact_hash,
                prepared=prepared,
                dispatch_result=result,
                exc=exc,
            )
            persistence_payload.update(
                {
                    "schema_validation": schema_validation.as_dict(),
                    "role_validation": role_validation,
                    "guard_validation": guard_validation,
                    "project_call": project_call,
                    "transport_binding_validation": transport_binding_validation,
                    "game_object_binding_validation": game_object_binding_validation,
                    "playing_binding_validation": playing_binding_validation,
                    "game_object_collection_validation": game_object_collection_validation,
                    **wire_path_output,
                }
            )
            return persistence_payload
        execute_payload = {
            "ok": True,
            "status": "executed_unverified",
            **common,
            "transaction_id": transaction_id,
            "state": executed.state.value,
            "artifact_hash": preview.artifact_hash,
            "dispatch_result": result,
            **wire_path_output,
            "schema_validation": schema_validation.as_dict(),
            "role_validation": role_validation,
            "guard_validation": guard_validation,
            "project_call": project_call,
            "transport_binding_validation": transport_binding_validation,
            "game_object_binding_validation": game_object_binding_validation,
            "playing_binding_validation": playing_binding_validation,
            "game_object_collection_validation": game_object_collection_validation,
            "executed": True,
            "verified": False,
            "cleanup": transaction_cleanup_payload(
                prepared,
                phase="executed",
                execution_result=result,
            ),
            "soundengine_authority_revocation": soundengine_authority_revocation,
            "automatic_retry": False,
        }
        execute_payload["agent_control"] = {
            "terminal": False,
            "required_outcome_before_reply": (
                "verified_or_structured_verification_failure"
            ),
            "next": (
                "execute next_command.copy_instruction.source_field in same turn"
            ),
            "reply_before_next_command": "invalid",
        }
        execute_payload["next_command"] = gateway_copy.transaction_next_command(
            "verify",
            ["verify", transaction_id],
            state_dir=args.state_dir,
        )
        return project_successful_transaction_execute_payload(execute_payload)

    if args.command == "verify":
        if record.state is not TransactionState.EXECUTED_UNVERIFIED:
            raise InvalidTransition(
                f"Transaction {transaction_id!r} must be executed_unverified before verification; "
                f"current state is {record.state.value!r}."
            )
        request_payload = require_mapping(artifact.get("request"), "transaction request")
        transaction_verify_terminal_budget(request_payload)
        project_guard_mode, target_project_path = transaction_project_guard_spec(
            request_payload,
            version=detected_version,
        )
        post_execution_project_guard_policy = transaction_post_execution_project_guard_policy(
            request_payload,
            prepared,
            version=detected_version,
        )
        # Load the immutable execution evidence before any live verification
        # probe.  A guard/readback failure must not discard a result-bound
        # lifecycle identity such as the ID returned by transport.create.
        events = store.read_events(transaction_id)
        execution_events = [event for event in events if event.get("event_type") == "execution_completed"]
        event_details = execution_events[-1].get("details") if execution_events else None
        execution_result = event_details.get("dispatch_result") if isinstance(event_details, Mapping) else None
        if not isinstance(execution_result, Mapping):
            execution_result = {}
        if (
            post_execution_project_guard_policy
            == POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY
            and not execution_events
        ):
            indeterminate = store.record_verification(
                transaction_id,
                TransactionState.INDETERMINATE,
                details={"error_code": "EXECUTION_EVIDENCE_MISSING"},
            )
            return {
                "ok": False,
                "status": "indeterminate",
                **common,
                "transaction_id": transaction_id,
                "state": indeterminate.state.value,
                "error_code": "EXECUTION_EVIDENCE_MISSING",
                "project_call": None,
                "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate"),
                "automatic_retry": False,
            }
        project_call: Mapping[str, Any] | None = None
        try:
            if (
                post_execution_project_guard_policy
                == POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY
            ):
                guard_validation = validate_transaction_context_runtime_guards(
                    artifact,
                    endpoint=common["endpoint"],
                    version=detected_version,
                    live_info=live_info,
                    skill_root=gateway_config.SKILL_ROOT,
                )
            else:
                project, project_call = current_project(
                    dispatcher,
                    connection=connection,
                    version=detected_version,
                    allow_none=project_guard_mode != PROJECT_GUARD_INVARIANT,
                    no_project_operation=request_payload.get("arguments", {}).get("api") if request_payload.get("operation") == "waapi.call" else None,
                    live_info=live_info,
                )
                current_guard = build_project_guard(
                    endpoint=common["endpoint"],
                    version=detected_version,
                    live_info=live_info,
                    project=project,
                    project_guard_mode=project_guard_mode,
                    target_project_path=target_project_path,
                )
                guard_validation = validate_transaction_guards(
                    artifact,
                    current_project_guard=current_guard,
                    skill_root=gateway_config.SKILL_ROOT,
                    check_expiry=False,
                    project_phase=PROJECT_GUARD_PHASE_POST_VERIFICATION,
                )
        except TransactionGuardError as exc:
            deferred = {
                "ok": False,
                "status": "verification_deferred",
                **common,
                "transaction_id": transaction_id,
                "state": record.state.value,
                "error_code": exc.error_code,
                "message": str(exc),
                "guard_validation": exc.as_dict(),
                "cleanup": transaction_cleanup_payload(
                    prepared,
                    phase="executed",
                    execution_result=execution_result,
                ),
                "automatic_retry": False,
                "manual_verification_retry_allowed": True,
            }
            if (
                post_execution_project_guard_policy
                == POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY
            ):
                deferred["project_call"] = None
            return deferred
        except Exception as exc:  # noqa: BLE001 - read-only verification may be retried manually
            return verification_deferred_payload(
                common,
                transaction_id=transaction_id,
                state=record.state.value,
                exc=exc,
                cleanup=transaction_cleanup_payload(
                    prepared,
                    phase="executed",
                    execution_result=execution_result,
                ),
            )
        if not execution_events:
            indeterminate = store.record_verification(
                transaction_id,
                TransactionState.INDETERMINATE,
                details={"error_code": "EXECUTION_EVIDENCE_MISSING"},
            )
            return {
                "ok": False,
                "status": "indeterminate",
                **common,
                "transaction_id": transaction_id,
                "state": indeterminate.state.value,
                "error_code": "EXECUTION_EVIDENCE_MISSING",
                "cleanup": transaction_cleanup_payload(prepared, phase="indeterminate"),
                "automatic_retry": False,
            }
        transport_lifetime_error = None
        soundengine_observation_authority_error = None
        try:
            if request_payload.get("arguments", {}).get("api") == TRANSPORT_CREATE_URI:
                try:
                    RuntimeTransportHandleStore(store.state_dir).require_current_lifetime(
                        transport_id=execution_result.get("result", {}).get("transport"),
                        context=_runtime_transport_context_from_live(endpoint=common["endpoint"], project=project,
                            detected_version=detected_version, live_info=live_info),
                        source_transaction_id=transaction_id, source_artifact_hash=preview.artifact_hash)
                except RuntimeTransportHandleError as exc:
                    if exc.error_code not in {"TRANSPORT_HANDLE_GENERATION_DRIFT", "TRANSPORT_HANDLE_LIFETIME_RETIRED"}:
                        raise
                    transport_lifetime_error = exc
            elif (request_payload.get("arguments", {}).get("api") == TRANSPORT_EXECUTE_ACTION_URI
                    and request_payload.get("arguments", {}).get("args", {}).get("transport") is not None):
                try:
                    current_authority = runtime_transport_authority_snapshot(
                        request_payload, state_dir=store.state_dir,
                        context=_runtime_transport_context_from_live(endpoint=common["endpoint"], project=project,
                            detected_version=detected_version, live_info=live_info))
                    if prepared.get("pre_state", {}).get("transport_authority") != current_authority:
                        raise RuntimeTransportHandleError("TRANSPORT_HANDLE_GENERATION_DRIFT",
                            "The executed transport action no longer binds its original local capability generation.")
                except RuntimeTransportHandleError as exc:
                    if exc.error_code not in {"TRANSPORT_HANDLE_GENERATION_DRIFT", "TRANSPORT_HANDLE_LIFETIME_RETIRED", "TRANSPORT_HANDLE_NOT_BOUND"}:
                        raise
                    transport_lifetime_error = exc
            if prepared.get("verification_plan", {}).get("kind") == "soundengine-state-effect":
                try:
                    current_authority = soundengine_authority_snapshot(
                        request_payload, state_dir=store.state_dir,
                        context=_runtime_game_object_context_from_live(endpoint=common["endpoint"], project=project,
                            detected_version=detected_version, live_info=live_info))
                    if prepared.get("pre_state", {}).get("soundengine_authority") != current_authority:
                        raise RuntimeGameObjectHandleError("SOUNDENGINE_AUTHORITY_GENERATION_DRIFT",
                            "The executed state/switch scope no longer binds its original runtime capability generation.")
                except (RuntimeGameObjectHandleError, RuntimePlayingHandleError) as exc:
                    soundengine_observation_authority_error = exc
            if transport_lifetime_error is not None:
                verification = VerificationResult(
                    operation="waapi.call", status="verification_failed",
                    assertions=({"name": "Execution-bound transport lifetime still belongs to this transaction", "passed": False,
                        "evidence": {"error_code": transport_lifetime_error.error_code, "message": str(transport_lifetime_error),
                            "native_same_id_row_is_not_lifetime_proof": True}},),
                    message="The executed transport lifetime was retired or replaced; its business state is not verified.",
                    verification_strength="gateway_transport_lifetime_invalidated", business_state_verified=False)
            elif soundengine_observation_authority_error is not None:
                verification = VerificationResult(
                    operation="waapi.call", status="verification_failed",
                    assertions=({"name": "Runtime observation retains the execution-bound game-object generation", "passed": False,
                        "evidence": {"error_code": soundengine_observation_authority_error.error_code,
                            "message": str(soundengine_observation_authority_error)}},),
                    message="The original runtime scope cannot be revalidated; no later getter value certifies its effect.",
                    verification_strength="soundengine_observation_authority_unavailable", business_state_verified=False)
            else:
                verification = verify_prepared_operation(
                    prepared,
                    execution_result=execution_result,
                    read_call=read_call,
                    history_resolver=gateway_history_resolver(store, artifact["project_guard"]),
                )
            if project_guard_mode != PROJECT_GUARD_INVARIANT:
                verification = strengthen_project_transition_verification(
                    verification,
                    guard_validation=guard_validation,
                    project_call=project_call,
                    project_creation=(request_payload.get('arguments', {}).get('api') in {'ak.wwise.console.project.create', 'ak.wwise.ui.project.create'}),
                    project_opening=(request_payload.get('arguments', {}).get('api') == 'ak.wwise.console.project.open'),
                )
        except Exception as exc:  # noqa: BLE001 - read-only verification may be retried manually
            return verification_deferred_payload(
                common,
                transaction_id=transaction_id,
                state=record.state.value,
                exc=exc,
                cleanup=transaction_cleanup_payload(
                    prepared,
                    phase="executed",
                    execution_result=execution_result,
                ),
            )
        saved_baseline = prepared.get('pre_state', {}).get('source_copy_saved_proof', {})
        if verification.status == 'verified' and saved_baseline.get('status') == 'ready':
            from wwise_waapi.source_copy_proof import verify_saved, SavedCopyProofError
            try:
                proof_context = source_copy_proof_context(configuration=selected_connection_binding(env),
                    project_guard=current_guard, state_dir=store.state_dir)
                if getattr(args, 'source_copy_decline', None) is not None:
                    from wwise_waapi.source_copy_proof import validate_decline
                    declined_observation = validate_decline(saved_baseline, proof_context, store.load_snapshot(transaction_id), read_call)
                    saved_outcome = None
                    verification = VerificationResult(verification.operation, verification.status, verification.assertions,
                        verification.readbacks, 'Live copy scope passed; optional final Save declined; complete preservation remains unfinished.',
                        verification.verification_strength, verification.business_state_verified,
                        {**dict(verification.verification_scope), 'saved_proof_incomplete_reason': 'final_Save_declined',
                            'declined_save_child': args.source_copy_decline, 'declined_saved_observation': declined_observation})
                else:
                    saved_outcome = verify_saved(saved_baseline, proof_context, store.load_snapshot(transaction_id), read_call)
            except SavedCopyProofError as exc:
                verification = VerificationResult(verification.operation, 'verification_failed',
                    (*verification.assertions, {'name': 'Strict saved Source preservation', 'passed': False,
                        'evidence': exc.as_dict()}), verification.readbacks, str(exc),
                    'saved_source_graph_and_live_roles', False, verification.verification_scope)
                saved_outcome = None
            except Exception as exc:  # A missing file/transport/lock is not a failed graph comparison.
                payload = verification_deferred_payload(common, transaction_id=transaction_id, state=record.state.value,
                    exc=exc, cleanup=transaction_cleanup_payload(prepared, phase='executed', execution_result=execution_result))
                payload['next_command'] = gateway_copy.transaction_next_command('verify', ['verify', transaction_id], state_dir=args.state_dir)
                return payload
            if saved_outcome is not None:
                verification = VerificationResult(verification.operation, verification.status,
                    (*verification.assertions, {'name': 'Strict saved Source preservation', 'passed': True,
                        'evidence': saved_outcome}), verification.readbacks,
                    'Live Source checks and the bound complete supported serialized Source graph passed.',
                    'saved_source_graph_and_live_roles', True,
                    {**dict(verification.verification_scope), **saved_outcome, 'unobserved': ['media_bytes_and_audio_effect']})
        if verification.status == 'verified' and saved_baseline.get('status') == 'ready' and saved_outcome is None and getattr(args, 'source_copy_decline', None) is None:
            next_command = gateway_copy.transaction_next_command('continue-source-copy-proof',
                ['continue-source-copy-proof', transaction_id], state_dir=args.state_dir)
            cleanup = transaction_cleanup_payload(prepared, phase='executed', execution_result=execution_result)
            return {'ok': True, 'status': 'source_copy_saved_proof_pending', **common,
                'transaction_id': transaction_id, 'state': record.state.value, 'executed': True,
                'verified': False, 'automatic_retry': False, 'verification': successful_verification_result_summary(verification.as_dict()),
                'source_copy_saved_proof': {'baseline_origin': saved_baseline['origin'], 'baseline_digest': saved_baseline['digest'],
                    'complete_copy_preservation': False, 'remaining': 'separately authorized final Save then strict saved readback'},
                'continuation': source_copy_save_choice(next_command, stage='final', state_dir=args.state_dir),
                'next_command': next_command, 'cleanup': cleanup,
                'agent_result': transaction_agent_result(request=request_payload, transaction_id=transaction_id,
                    artifact_hash=preview.artifact_hash, state=record.state.value, executed=True, verified=False,
                    cleanup=cleanup, next_command=next_command)}
        outcome = {
            "verified": TransactionState.VERIFIED,
            "result_schema_checked": TransactionState.RESULT_SCHEMA_CHECKED,
            "verification_failed": TransactionState.VERIFICATION_FAILED,
            "indeterminate": TransactionState.INDETERMINATE,
        }[verification.status]
        final_record = store.record_verification(
            transaction_id,
            outcome,
            details={"verification": verification.as_dict()},
        )
        payload = {
            "ok": verification.ok,
            "status": verification.status,
            **common,
            "transaction_id": transaction_id,
            "state": final_record.state.value,
            "artifact_hash": preview.artifact_hash,
            "verification": verification.as_dict(),
            **({"error_code": transport_lifetime_error.error_code, "message": str(transport_lifetime_error)}
                if transport_lifetime_error is not None else {}),
            **({"error_code": soundengine_observation_authority_error.error_code, "message": str(soundengine_observation_authority_error)}
                if soundengine_observation_authority_error is not None else {}),
            "guard_validation": guard_validation,
            "project_call": project_call,
            "executed": True,
            "verified": verification.business_state_verified and verification.ok,
            "result_schema_checked": verification.status == "result_schema_checked",
            "verification_strength": verification.verification_strength,
            "cleanup": transaction_cleanup_payload(
                prepared,
                phase="verified",
                execution_result=execution_result,
            ),
            "automatic_retry": False,
        }
        staged_voice = (sealed_request.get("operation") == "object.set"
            and sealed_request.get("arguments", {}).get("voice_source_staging", {}).get("stage") == "voice")
        if sealed_request.get("operation") == "object.create":
            payload["creation_result"] = _created_root_business_result(verification.as_dict(), transaction_id)
        elif staged_voice:
            payload["creation_result"] = {"verified_root": _verified_created_root_identity(verification.as_dict()),
                "configuration_complete": False, "repeat_creation": False}
        if verification.ok:
            transaction_request = require_mapping(
                artifact.get("request"),
                "transaction request",
            )
            agent_result = transaction_agent_result(
                request=transaction_request,
                transaction_id=transaction_id,
                artifact_hash=preview.artifact_hash,
                state=final_record.state.value,
                executed=True,
                verified=verification.business_state_verified,
                cleanup=payload["cleanup"],
            )
            if transaction_request.get("operation") == "object.create":
                agent_result["business_result"] = _created_root_business_result(verification.as_dict(), transaction_id)
            elif staged_voice:
                agent_result["business_result"] = dict(payload["creation_result"])
            from wwise_waapi.creation_observations import verified_created_objects
            created_objects = verified_created_objects(verification.as_dict())
            if created_objects:
                for created in created_objects:
                    if ("parent_id" in created and "owner_id" not in created
                            and "compound_child_index" not in created and isinstance(created.get("result_handle"), str)
                            and transaction_request.get("operation") in {"object.create", "object.set"}):
                        created["configuration_binding"] = {
                            "append": ["--verified-created-from", transaction_id, "--created-result-handle", created["result_handle"]],
                            "requires_separate_Draft_and_Preview": True,
                            "identity": "sealed_created_node_then_fresh_exact_GUID_name_type_path",
                            "repeat_creation": False}
                agent_result.setdefault("business_result", {}).update(created_objects=created_objects,
                    configuration_complete=verification.business_state_verified,
                    identity_source="independently_verified_creation_occurrences")
            save_origin = prepared.get('pre_state', {}).get('source_copy_save_origin')
            if isinstance(save_origin, Mapping) and save_origin.get('stage') == 'final':
                payload['next_command'] = gateway_copy.transaction_next_command('verify', ['verify', save_origin['parent']['transaction_id']], state_dir=args.state_dir)
            elif isinstance(save_origin, Mapping) and save_origin.get('stage') == 'baseline':
                from wwise_waapi.source_copy_proof import child_capability
                child_id, _ = child_capability(save_origin)
                payload['next_command'] = gateway_copy.transaction_next_command('continue-source-copy-proof',
                    ['continue-source-copy-proof', child_id], state_dir=args.state_dir)
            transaction_arguments = transaction_request.get("arguments")
            if transaction_arguments.get("voice_source_staging") is not None:
                from wwise_waapi.voice_source_staging import projection as stage_projection
                staged_record = transaction_arguments["voice_source_staging"]
                stage_result = stage_projection(staged_record, verified=verification.business_state_verified)
                agent_result.setdefault("business_result", {})["staged_completion"] = stage_result
                payload["staged_completion"] = stage_result
                if staged_record["stage"] == "voice":
                    agent_result["business_result"]["configuration_complete"] = False
                    payload["creation_result"]["configuration_complete"] = False
                    payload["next_command"] = gateway_copy.transaction_next_command("continue-voice-source",
                        ["continue-voice-source", transaction_id], state_dir=args.state_dir)
            transaction_api = (
                transaction_arguments.get("api")
                if isinstance(transaction_arguments, Mapping)
                else None
            )
            if transaction_api == MODEL_READ_URI:
                observed = canonical_state_result(execution_result.get('result'), transaction_arguments['args'])
                agent_result['business_result'] = {'widgets': [{'widget': key, 'attributes': values} for key, values in observed.items()],
                    'observation': 'selected_owned_widget_state', 'automatic_retry': False}
            if transaction_api in {'ak.wwise.ui.window.create', 'ak.wwise.ui.model.registerWafm', 'ak.wwise.ui.model.createHandle'}:
                context = authoring_resource_context(args, env=env, connection=connection,
                    detected_version=detected_version, live_info=live_info, dispatcher=dispatcher)
                agent_result['business_result'] = creation_resource_receipt(transaction_request, execution_result,
                    transaction_id=transaction_id, context=context,
                    store=AuthoringResourceStore(resolve_transaction_state_directory(args, env=env)))
            if transaction_api in {TRANSPORT_CREATE_URI, TRANSPORT_DESTROY_URI}:
                if project is None:  # pragma: no cover - invariant project guard
                    raise GatewayResultShapeError(
                        "Transport verification lacks its live project identity.",
                        details={"transaction_id": transaction_id, "api": transaction_api,
                            "phase": "post_verification_runtime_handle_binding", "state": final_record.state.value,
                            "executed": True, "verification_recorded": True,
                            "verified": verification.business_state_verified and verification.ok,
                            "project_identity_available": False, "handle_persistence": "not_attempted",
                            "automatic_retry": False},
                        error_code="INVALID_STATUS_RESULT",
                    )
                transport_context = _runtime_transport_context_from_live(
                    endpoint=common["endpoint"],
                    project=project,
                    detected_version=detected_version,
                    live_info=live_info,
                )
                handle_store = RuntimeTransportHandleStore(store.state_dir)
                try:
                    if transaction_api == TRANSPORT_CREATE_URI:
                        execution_payload = execution_result.get("result")
                        transport_id = (
                            execution_payload.get("transport")
                            if isinstance(execution_payload, Mapping)
                            else None
                        )
                        list_readbacks = [
                            row
                            for row in verification.readbacks
                            if row.get("uri")
                            == "ak.wwise.core.transport.getList"
                            and isinstance(row.get("result"), Mapping)
                        ]
                        transport_list = (
                            list_readbacks[-1]["result"].get("list")
                            if list_readbacks
                            else None
                        )
                        bound_rows = (
                            [
                                row
                                for row in transport_list
                                if isinstance(row, Mapping)
                                and row.get("transport") == transport_id
                            ]
                            if isinstance(transport_list, list)
                            else []
                        )
                        if len(bound_rows) != 1:
                            raise RuntimeTransportHandleError(
                                "TRANSPORT_HANDLE_NOT_LIVE",
                                "Verified transport cannot be bound to one exact live row.",
                                details={"match_count": len(bound_rows)},
                            )
                        issued = handle_store.issue(
                            transport_id=transport_id,
                            context=transport_context,
                            source_transaction_id=transaction_id,
                            source_artifact_hash=preview.artifact_hash,
                            transport_row_sha256=canonical_sha256(bound_rows[0]),
                            require_current_lifetime=True,
                        )
                        agent_result["business_result"] = {
                            "contract": "waapi-skill.runtime-control-result/v1",
                            "transport_handle": issued.handle,
                        }
                    else:
                        native_args = transaction_arguments.get("args")
                        transport_id = (
                            native_args.get("transport")
                            if isinstance(native_args, Mapping)
                            else None
                        )
                        retired = handle_store.retire_native_id(
                            transport_id,
                            context=transport_context,
                        )
                        agent_result["business_result"] = {
                            "contract": "waapi-skill.runtime-control-result/v1",
                            "retired_transport_handle_count": len(retired) + execution_result.get("transport_authority_revocation", {}).get("retired_transport_handle_count", 0),
                        }
                except (RuntimeTransportHandleError, OSError, ValueError) as exc:
                    payload.update(
                        {
                            "ok": False,
                            "status": "transport_handle_persistence_failed",
                            "verified": False,
                            "error_code": getattr(
                                exc,
                                "error_code",
                                "TRANSPORT_HANDLE_PERSISTENCE_FAILED",
                            ),
                            "message": str(exc),
                            "agent_result": None,
                            "automatic_retry": False,
                        }
                    )
                    return payload
            if transaction_api == POST_EVENT_URI:
                if project is None:  # pragma: no cover - invariant project guard
                    raise GatewayResultShapeError(
                        "SoundEngine verification lacks its live project identity.",
                        details={"transaction_id": transaction_id, "api": transaction_api,
                            "phase": "post_verification_runtime_handle_binding", "state": final_record.state.value,
                            "executed": True, "verification_recorded": True,
                            "verified": verification.business_state_verified and verification.ok,
                            "project_identity_available": False, "handle_persistence": "not_attempted",
                            "automatic_retry": False},
                        error_code="INVALID_STATUS_RESULT",
                    )
                execution_payload = execution_result.get("result")
                playing_id = (
                    execution_payload.get("return")
                    if isinstance(execution_payload, Mapping)
                    else None
                )
                native_args = transaction_arguments.get("args")
                event_id = (
                    native_args.get("event")
                    if isinstance(native_args, Mapping)
                    else None
                )
                game_object_id = (
                    native_args.get("gameObject")
                    if isinstance(native_args, Mapping)
                    else None
                )
                try:
                    issued = RuntimePlayingHandleStore(store.state_dir).issue(
                        playing_id=playing_id,
                        event_id=event_id,
                        game_object_id=game_object_id,
                        context=_runtime_game_object_context_from_live(
                            endpoint=common["endpoint"],
                            project=project,
                            detected_version=detected_version,
                            live_info=live_info,
                        ),
                        source_transaction_id=transaction_id,
                        source_artifact_hash=preview.artifact_hash,
                        require_current_lifetime=True,
                    )
                    agent_result["business_result"] = {
                        "contract": "waapi-skill.soundengine-control-result/v1",
                        "playing_handle": issued.handle,
                    }
                except (RuntimePlayingHandleError, OSError, ValueError) as exc:
                    payload.update(
                        {
                            "ok": False,
                            "status": (
                                "soundengine_playback_not_started"
                                if getattr(exc, "error_code", None)
                                == "PLAYING_HANDLE_NOT_STARTED"
                                else "playing_authority_unavailable"
                                if getattr(exc, "error_code", None) in {
                                    "PLAYING_HANDLE_LIFETIME_RETIRED", "PLAYING_HANDLE_GENERATION_DRIFT",
                                }
                                else "playing_handle_persistence_failed"
                            ),
                            "error_code": getattr(
                                exc,
                                "error_code",
                                "PLAYING_HANDLE_PERSISTENCE_FAILED",
                            ),
                            "message": str(exc),
                            "agent_result": None,
                            "automatic_retry": False,
                        }
                    )
                    return payload
            if transaction_api == REGISTER_GAME_OBJECT_URI:
                if project is None:  # pragma: no cover - invariant project guard
                    raise GatewayResultShapeError(
                        "SoundEngine verification lacks its live project identity.",
                        details={"transaction_id": transaction_id, "api": transaction_api,
                            "phase": "post_verification_runtime_handle_binding", "state": final_record.state.value,
                            "executed": True, "verification_recorded": True,
                            "verified": verification.business_state_verified and verification.ok,
                            "project_identity_available": False, "handle_persistence": "not_attempted",
                            "automatic_retry": False},
                        error_code="INVALID_STATUS_RESULT",
                    )
                native_args = transaction_arguments.get("args")
                game_object_id = (
                    native_args.get("gameObject")
                    if isinstance(native_args, Mapping)
                    else None
                )
                game_object_name = (
                    native_args.get("name")
                    if isinstance(native_args, Mapping)
                    else None
                )
                try:
                    registration_epoch = event_details.get("soundengine_registration_epoch") if isinstance(event_details, Mapping) else None
                    if isinstance(registration_epoch, bool) or not isinstance(registration_epoch, int):
                        raise RuntimeGameObjectHandleError("GAME_OBJECT_REGISTRATION_EVIDENCE_MISSING", "Registration execution lacks its immutable epoch binding.")
                    issued = RuntimeGameObjectHandleStore(store.state_dir).issue(
                        game_object_id=game_object_id,
                        game_object_name=game_object_name,
                        context=_runtime_game_object_context_from_live(
                            endpoint=common["endpoint"],
                            project=project,
                            detected_version=detected_version,
                            live_info=live_info,
                        ),
                        source_transaction_id=transaction_id,
                        source_artifact_hash=preview.artifact_hash,
                        expected_registration_epoch=registration_epoch,
                    )
                    agent_result["business_result"] = {
                        "contract": "waapi-skill.soundengine-control-result/v1",
                        "game_object_handle": issued.handle,
                        "game_object_name": issued.game_object_name,
                    }
                except (RuntimeGameObjectHandleError, OSError, ValueError) as exc:
                    payload.update(
                        {
                            "ok": False,
                            "status": (
                                "game_object_authority_unavailable"
                                if getattr(exc, "error_code", None) in {"GAME_OBJECT_REGISTRATION_RETIRED", "GAME_OBJECT_REGISTRATION_EVIDENCE_MISSING"}
                                else "game_object_handle_persistence_failed"
                            ),
                            "error_code": getattr(
                                exc,
                                "error_code",
                                "GAME_OBJECT_HANDLE_PERSISTENCE_FAILED",
                            ),
                            "message": str(exc),
                            "agent_result": None,
                            "automatic_retry": False,
                        }
                    )
                    return payload
            soundengine_authority_revocation = (
                event_details.get("soundengine_authority_revocation")
                if isinstance(event_details, Mapping) else None
            )
            if isinstance(soundengine_authority_revocation, Mapping):
                agent_result["business_result"] = {
                    "contract": "waapi-skill.soundengine-control-result/v1",
                    **soundengine_authority_revocation,
                }
            if transaction_api == UNREGISTER_GAME_OBJECT_URI and soundengine_authority_revocation is None:
                if project is None:  # pragma: no cover - invariant project guard
                    raise GatewayResultShapeError(
                        "SoundEngine verification lacks its live project identity.",
                        details={"transaction_id": transaction_id, "api": transaction_api,
                            "phase": "post_verification_runtime_handle_binding", "state": final_record.state.value,
                            "executed": True, "verification_recorded": True,
                            "verified": verification.business_state_verified and verification.ok,
                            "project_identity_available": False, "handle_persistence": "not_attempted",
                            "automatic_retry": False},
                        error_code="INVALID_STATUS_RESULT",
                    )
                native_args = transaction_arguments.get("args")
                game_object_id = (
                    native_args.get("gameObject")
                    if isinstance(native_args, Mapping)
                    else None
                )
                try:
                    retired = RuntimeGameObjectHandleStore(
                        store.state_dir
                    ).retire_native_id(
                        game_object_id,
                        context=_runtime_game_object_context_from_live(
                            endpoint=common["endpoint"],
                            project=project,
                            detected_version=detected_version,
                            live_info=live_info,
                        ),
                    )
                    agent_result["business_result"] = {
                        "contract": "waapi-skill.soundengine-control-result/v1",
                        "retired_game_object_handle_count": len(retired),
                    }
                except (RuntimeGameObjectHandleError, OSError, ValueError) as exc:
                    payload.update(
                        {
                            "ok": False,
                            "status": "game_object_handle_retirement_failed",
                            "error_code": getattr(
                                exc,
                                "error_code",
                                "GAME_OBJECT_HANDLE_RETIREMENT_FAILED",
                            ),
                            "message": str(exc),
                            "agent_result": None,
                            "automatic_retry": False,
                        }
                    )
                    return payload
            if transaction_api == STOP_PLAYING_ID_URI and soundengine_authority_revocation is None:
                if project is None:  # pragma: no cover - invariant project guard
                    raise GatewayResultShapeError(
                        "SoundEngine verification lacks its live project identity.",
                        details={"transaction_id": transaction_id, "api": transaction_api,
                            "phase": "post_verification_runtime_handle_binding", "state": final_record.state.value,
                            "executed": True, "verification_recorded": True,
                            "verified": verification.business_state_verified and verification.ok,
                            "project_identity_available": False, "handle_persistence": "not_attempted",
                            "automatic_retry": False},
                        error_code="INVALID_STATUS_RESULT",
                    )
                native_args = transaction_arguments.get("args")
                playing_id = (
                    native_args.get("playingId")
                    if isinstance(native_args, Mapping)
                    else None
                )
                try:
                    retired = RuntimePlayingHandleStore(
                        store.state_dir
                    ).retire_native_id(
                        playing_id,
                        context=_runtime_game_object_context_from_live(
                            endpoint=common["endpoint"],
                            project=project,
                            detected_version=detected_version,
                            live_info=live_info,
                        ),
                    )
                    agent_result["business_result"] = {
                        "contract": "waapi-skill.soundengine-control-result/v1",
                        "retired_playing_handle_count": len(retired),
                    }
                except (RuntimePlayingHandleError, OSError, ValueError) as exc:
                    payload.update(
                        {
                            "ok": False,
                            "status": "playing_handle_retirement_failed",
                            "error_code": getattr(
                                exc,
                                "error_code",
                                "PLAYING_HANDLE_RETIREMENT_FAILED",
                            ),
                            "message": str(exc),
                            "agent_result": None,
                            "automatic_retry": False,
                        }
                    )
                    return payload
            if agent_result["operation"] in {"waapi.call", "waapi.undoGroup"}:
                projected_result = execution_result.get("result")
                if agent_result["operation"] == "waapi.undoGroup" and isinstance(projected_result, Mapping):
                    from wwise_waapi.owned_result_stages import public_result
                    projected_result = public_result(projected_result)
                if (
                    transaction_api == POST_EVENT_URI
                    and isinstance(agent_result.get("business_result"), Mapping)
                ):
                    projected_result = {
                        "playing_handle": agent_result["business_result"][
                            "playing_handle"
                        ]
                    }
                verification_plan = prepared.get("verification_plan")
                if (
                    agent_result["operation"] == "waapi.call"
                    and isinstance(projected_result, Mapping)
                    and isinstance(verification_plan, Mapping)
                    and verification_plan.get("uri")
                    == SOURCE_CONTROL_GET_SOURCE_FILES_URI
                    and isinstance(
                        verification_plan.get("result_projection"), Mapping
                    )
                ):
                    projected_result = project_source_control_result(
                        SOURCE_CONTROL_GET_SOURCE_FILES_URI,
                        projected_result,
                        verification_plan["result_projection"],
                    )
                agent_result["result"] = projected_result
            payload["agent_result"] = agent_result
        return payload
    raise GatewayInputError(f"unsupported transaction command: {args.command}")


def dispatch_host_control_transaction(
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    store: TransactionStore,
    transaction_id: str,
    artifact_hash: str,
    prepared: Mapping[str, Any],
    call_uri: str,
    call_args: Mapping[str, Any],
    call_options: Mapping[str, Any],
    capability: CapabilityRecord,
    schema_validation: Mapping[str, Any],
    role_validation: Mapping[str, Any],
    guard_validation: Mapping[str, Any],
    project_call: Mapping[str, Any] | None,
    verification_plan: Mapping[str, Any],
) -> dict[str, Any]:
    """Dispatch one deliberately terminal debug host control exactly once.

    A returned empty result does not prove that a restart, assertion handler,
    or process crash completed.  Conversely, a dropped WAAPI connection cannot
    prove that the request reached Wwise.  Both outcomes therefore terminate
    in a durable indeterminate state with explicit lifecycle evidence and no
    retry/reconnect/verify command.
    """

    expected_disconnect = verification_plan.get("expected_disconnect")
    process_expectation = verification_plan.get("process_expectation")
    if not isinstance(expected_disconnect, bool) or not isinstance(
        process_expectation, str
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Host-control verification lacks its expected disconnect and process lifecycle.",
        )
    authorization_record = store.load(transaction_id)
    if authorization_record.state is not TransactionState.CONFIRMED:
        raise InvalidTransition(
            "Dangerous host-control transactions require durable explicit "
            "confirmation and cannot execute from policy authorization."
        )
    authorization = require_transaction_execution_authorization(
        record=authorization_record,
        events=store.read_events(transaction_id),
        env=env,
        read_only_transaction=False,
    )
    store.begin_execution(
        transaction_id,
        expected_authorization=authorization_record.state,
    )
    result: Mapping[str, Any] | None = None
    exception_evidence: Mapping[str, Any] | None = None
    try:
        result = gateway_dispatch.dispatch(
            dispatcher,
            call_uri,
            connection=connection,
            version=detected_version,
            args=call_args,
            options=call_options,
            allow_destructive=True,
            operation_timeout=float(
                capability.execution_contract["timeout_seconds"]
            ),
            result_limit_bytes=int(
                capability.execution_contract["result_limit_bytes"]
            ),
        )
    except Exception as exc:  # noqa: BLE001 - disconnect is part of this contract
        exception_evidence = {
            "error_type": safe_type_name(exc, "Exception"),
            "message": bounded_gateway_label(str(exc), 2048),
        }

    dispatch_accepted = bool(result is not None and result.get("ok") is True)
    ambiguous_dispatch_failure = (
        result is not None and result.get("failure_origin") in {"exception", "missing_response"}
    )
    explicit_dispatch_failure = (
        result is not None
        and not dispatch_accepted
        and not (expected_disconnect and ambiguous_dispatch_failure)
    )
    if dispatch_accepted:
        delivery = "waapi_result_returned"
        disconnect_observation = "not_observed_before_result"
        terminal_classification = "dispatch_accepted_effect_unverified"
    elif result is not None:
        delivery = "indeterminate_after_dispatch_attempt"
        disconnect_observation = (
            "call_failed_or_connection_loss_observed"
            if expected_disconnect
            else "unexpected_call_failure_observed"
        )
        terminal_classification = (
            "dispatch_failed"
            if explicit_dispatch_failure
            else "expected_disconnect_delivery_indeterminate"
        )
    else:
        delivery = "exception_after_dispatch_started"
        disconnect_observation = (
            "exception_compatible_with_expected_disconnect"
            if expected_disconnect
            else "unexpected_exception_observed"
        )
        terminal_classification = (
            "expected_disconnect_delivery_indeterminate"
            if expected_disconnect
            else "dispatch_failed"
        )
    lifecycle = {
        "expected": process_expectation,
        "observed": "not_observed_by_gateway",
        "gateway_process_action": "none",
        "reconnect_attempted": False,
    }
    durable_state = (
        TransactionState.EXECUTION_FAILED
        if explicit_dispatch_failure
        else TransactionState.INDETERMINATE
    )
    durable_details = {
        "host_control": call_uri,
        "expected_disconnect": expected_disconnect,
        "disconnect_observation": disconnect_observation,
        "dispatch_delivery": delivery,
        "dispatch_accepted": dispatch_accepted,
        "process_lifecycle": lifecycle,
        "dispatch_result": dict(result) if result is not None else None,
        "exception": dict(exception_evidence) if exception_evidence else None,
        "automatic_retry": False,
        "terminal_journal": {
            "classification": terminal_classification,
            "effect_verified": False,
            "durable_state": durable_state.value,
            "retry_allowed": False,
        },
    }
    terminal_record = (
        store.mark_execution_failed(transaction_id, details=durable_details)
        if explicit_dispatch_failure
        else store.mark_execution_indeterminate(
            transaction_id,
            details=durable_details,
        )
    )
    return {
        "ok": False,
        "status": (
            "host_control_dispatch_failed"
            if explicit_dispatch_failure
            else "expected_disconnect_indeterminate"
            if expected_disconnect
            else "host_control_effect_indeterminate"
        ),
        **common,
        "transaction_id": transaction_id,
        "state": terminal_record.state.value,
        "artifact_hash": artifact_hash,
        "host_control": call_uri,
        "expected_disconnect": expected_disconnect,
        "disconnect_observation": disconnect_observation,
        "dispatch_delivery": delivery,
        "dispatch_accepted": dispatch_accepted,
        "terminal_journal": durable_details["terminal_journal"],
        "process_lifecycle": lifecycle,
        "call": (
            dispatch_call_summary(result)
            if isinstance(result, Mapping)
            else None
        ),
        "exception": dict(exception_evidence) if exception_evidence else None,
        "schema_validation": schema_validation,
        "role_validation": role_validation,
        "guard_validation": guard_validation,
        "project_call": (
            dispatch_call_summary(project_call)
            if isinstance(project_call, Mapping)
            else None
        ),
        "executed": True if dispatch_accepted else None,
        "verified": False,
        "cleanup": transaction_cleanup_payload(
            prepared,
            phase="indeterminate",
            execution_result=result,
        ),
        "automatic_retry": False,
        "reconnect_attempted": False,
        "generic_verify_allowed": False,
    }


def dispatch_owned_result_stages(dispatcher, *, connection, version, prepared, operation_timeout, context=None, cancel_reserve_seconds=0.0):
    """Materialize Gateway-owned stages on the existing session, never retry."""
    from wwise_waapi.owned_result_stages import execute as execute_owned_stages
    from wwise_waapi.execution_contracts import ExecutionContractRegistry
    def call(uri, args, options, *, write):
        contract = ExecutionContractRegistry().describe(version, uri)
        if not write and contract.effect != "read":
            raise OperationContractError("INVALID_PREVIEW", "Owned result binding requires catalog-proven reads")
        validate_semantic_payload(uri, args, options, version=version)
        remaining = connection.deadline.require_remaining("owned result stage") - cancel_reserve_seconds
        if remaining <= 0:
            raise OperationContractError('OWNED_RESULT_STAGE_DEADLINE', 'Owned stage stopped before consuming the reserved group cancellation budget')
        result = gateway_dispatch.dispatch(dispatcher, uri, connection=connection, version=version, args=args, options=options,
            allow_destructive=write, operation_timeout=min(operation_timeout, contract.timeout_seconds, remaining),
            result_limit_bytes=contract.result_limit_bytes)
        if write:
            return result
        if result.get("ok") is not True:
            raise OperationContractError("READBACK_FAILED", "Owned result stage binding read failed", details=dispatch_call_summary(result))
        validate_semantic_result(uri, result.get("result"), version=version)
        return result["result"]
    return execute_owned_stages(prepared, write=lambda uri, args, options: call(uri, args, options, write=True),
        read=lambda uri, args, options: call(uri, args, options, write=False), context=context)


def dispatch_undo_group_execution_plan(
    dispatcher: WwiseDispatcher,
    *,
    connection: GatewayConnection,
    version: str,
    execution_plan: Mapping[str, Any],
) -> dict[str, Any]:
    """Execute one reviewed Undo Group plan on the existing dispatcher/client.

    No phase is retried.  Only an inner-call failure attempts ``cancelGroup``;
    uncertainty in begin/end/cancel is terminal because replay could duplicate a
    mutation or close a different session-scoped group.
    """

    if execution_plan.get("kind") != "same_connection_undo_group":
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Undo Group execution plan kind is missing or unsupported.",
        )
    if execution_plan.get("version") != version:
        raise OperationContractError(
            "VERSION_MISMATCH",
            "Undo Group execution plan version does not match live Wwise.",
        )
    begin = require_mapping(execution_plan.get("begin"), "Undo Group begin phase")
    inner_calls = execution_plan.get("calls")
    end = require_mapping(execution_plan.get("end"), "Undo Group end phase")
    cancel = require_mapping(execution_plan.get("cancel"), "Undo Group cancel phase")
    if not isinstance(inner_calls, list):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Undo Group execution plan calls must be a JSON array.",
        )

    phases: list[dict[str, Any]] = []

    def run_phase(
        phase_name: str,
        phase: Mapping[str, Any],
        *,
        index: int | None = None,
        reserve_cancel_budget: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        uri_value = phase.get("uri", phase.get("api"))
        args_value = phase.get("args", {})
        options_value = phase.get("options", {})
        if (
            not isinstance(uri_value, str)
            or not isinstance(args_value, Mapping)
            or not isinstance(options_value, Mapping)
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"Undo Group {phase_name} phase is malformed.",
            )
        validate_semantic_payload(
            uri_value,
            args_value,
            options_value,
            version=version,
        )
        capability = CapabilityCatalog().describe(version, uri_value)
        sealed_timeout = phase.get("timeout_seconds")
        sealed_result_limit = phase.get("result_limit_bytes")
        current_timeout = float(capability.execution_contract["timeout_seconds"])
        current_result_limit = int(
            capability.execution_contract["result_limit_bytes"]
        )
        if (
            not isinstance(sealed_timeout, (int, float))
            or isinstance(sealed_timeout, bool)
            or float(sealed_timeout) != current_timeout
            or not isinstance(sealed_result_limit, int)
            or isinstance(sealed_result_limit, bool)
            or sealed_result_limit != current_result_limit
        ):
            raise OperationContractError(
                "PREVIEW_DISPATCH_MISMATCH",
                "Undo Group child execution limits no longer match the sealed contract.",
                details={"index": index, "uri": uri_value},
            )
        remaining = connection.deadline.require_remaining(
            f"Undo Group {phase_name} {uri_value}"
        )
        cancel_reserve = 0.0
        if reserve_cancel_budget:
            cancel_reserve = min(
                UNDO_GROUP_CANCEL_RESERVE_MAX_SECONDS,
                max(
                    UNDO_GROUP_CANCEL_RESERVE_MIN_SECONDS,
                    remaining * UNDO_GROUP_CANCEL_RESERVE_RATIO,
                ),
            )
        operation_timeout = min(
            float(sealed_timeout),
            max(0.001, remaining - cancel_reserve),
        )
        prepared_child = phase.get("prepared_operation", {})
        if prepared_child.get("pre_state", {}).get("owned_result_stages"):
            from wwise_waapi.object_graph_paths import compound_rename_edits
            context = {'edits': compound_rename_edits(inner_calls[:index])} if index is not None else None
            result = dispatch_owned_result_stages(dispatcher, connection=connection, version=version,
                prepared=prepared_child, operation_timeout=operation_timeout, context=context, cancel_reserve_seconds=cancel_reserve)
        else:
            result = gateway_dispatch.dispatch(
                dispatcher,
                uri_value,
                connection=connection,
                version=version,
                args=args_value,
                options=options_value,
                allow_destructive=True,
                operation_timeout=operation_timeout,
                result_limit_bytes=(
                    int(sealed_result_limit)
                ),
            )
        row: dict[str, Any] = {
            "phase": phase_name,
            "uri": uri_value,
            "dispatch_result": result,
            "operation_timeout_seconds": operation_timeout,
            "cancel_reserve_seconds": cancel_reserve,
        }
        if index is not None:
            row["index"] = index
        try:
            accumulated_size = len(
                json.dumps(
                    [*phases, row],
                    ensure_ascii=False,
                    indent=2,
                    allow_nan=False,
                ).encode("utf-8")
            )
        except (TypeError, ValueError):
            accumulated_size = UNDO_GROUP_MAX_ACCUMULATED_RESULT_BYTES + 1
        if accumulated_size > UNDO_GROUP_MAX_ACCUMULATED_RESULT_BYTES:
            row["dispatch_result"] = dispatch_call_summary(result)
            row["failure"] = {
                "kind": "compound_result_limit_exceeded",
                "limit_bytes": UNDO_GROUP_MAX_ACCUMULATED_RESULT_BYTES,
                "observed_at_least_bytes": accumulated_size,
            }
            phases.append(row)
            return row, False
        if result.get("ok") is not True:
            row["failure"] = {
                "kind": "dispatch_failed",
                "error_code": result.get("error_code"),
                "message": result.get("message"),
            }
            phases.append(row)
            return row, False
        try:
            validate_semantic_result(
                uri_value,
                result.get("result"),
                version=version,
            )
        except SemanticValidationError as exc:
            row["failure"] = {
                "kind": "result_schema_mismatch",
                "validation": exc.as_dict(),
            }
            phases.append(row)
            return row, False
        # The immutable request plan already records request validation, and
        # verification re-validates every recorded dispatch result.  Avoid
        # copying both validation documents into the live phase envelope.
        phases.append(row)
        return row, True

    def best_effort_cancel() -> tuple[Mapping[str, Any], bool]:
        try:
            return run_phase("cancel", cancel)
        except Exception as exc:  # noqa: BLE001 - evidence only; caller remains indeterminate
            return (
                {
                    "phase": "cancel",
                    "failure": {
                        "kind": "cancel_exception",
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    },
                },
                False,
            )

    def cancellation_observation() -> dict[str, Any]:
        from wwise_waapi.compound_undo_observation import observe_cancelled_child_state
        from wwise_waapi.execution_contracts import ExecutionContractRegistry

        def observe(uri: str, args: Mapping[str, Any], options: Mapping[str, Any]) -> Mapping[str, Any]:
            contract = ExecutionContractRegistry().describe(version, uri)
            if contract.effect != "read":
                raise ValueError("Sealed cancellation observation is not a catalog-proven read")
            result = gateway_dispatch.dispatch(dispatcher, uri, connection=connection, version=version,
                              args=args, options=options, allow_destructive=False,
                              operation_timeout=min(contract.timeout_seconds, connection.deadline.require_remaining("compound cancellation readback")),
                              result_limit_bytes=contract.result_limit_bytes)
            summary = dispatch_call_summary(result)
            if result.get("ok") is not True:
                return {"call": summary, "error": "Cancellation readback failed: " + str(result.get("error_code"))}
            try:
                validate_semantic_result(uri, result.get("result"), version=version)
            except SemanticValidationError as exc:
                return {"call": summary, "error": str(exc)}
            return {"result": result["result"], "call": summary}
        return observe_cancelled_child_state(inner_calls, observe_read=observe)

    try:
        begin_row, begin_ok = run_phase("begin", begin, reserve_cancel_budget=True)
    except Exception as exc:  # noqa: BLE001 - begin may have reached Wwise
        cancel_row, cancel_ok = best_effort_cancel()
        return {
            "status": "indeterminate",
            "same_connection": True,
            "automatic_retry": False,
            "reason": "beginGroup raised and is not safely replayable",
            "failed_phase": {
                "phase": "begin",
                "failure": {
                    "kind": "begin_exception",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                },
            },
            "cancel_phase": cancel_row,
            "cancel_succeeded": cancel_ok,
            "phases": phases,
        }
    if not begin_ok:
        cancel_row, cancel_ok = best_effort_cancel()
        return {
            "status": "indeterminate",
            "same_connection": True,
            "automatic_retry": False,
            "reason": "beginGroup outcome is not safely replayable",
            "failed_phase": begin_row,
            "cancel_phase": cancel_row,
            "cancel_succeeded": cancel_ok,
            "phases": phases,
        }

    for index, inner in enumerate(inner_calls):
        if not isinstance(inner, Mapping):
            raise OperationContractError(
                "INVALID_PREVIEW",
                f"Undo Group inner call {index} is malformed.",
            )
        try:
            inner_row, inner_ok = run_phase(
                "inner",
                inner,
                index=index,
                reserve_cancel_budget=True,
            )
        except Exception as exc:  # noqa: BLE001 - inner mutation outcome is uncertain
            cancel_row, cancel_ok = best_effort_cancel()
            observation = cancellation_observation() if cancel_ok else None
            return {
                "status": "indeterminate",
                "same_connection": True,
                "automatic_retry": False,
                "reason": "an inner Undo Group mutation raised and is not safely replayable",
                "failed_phase": {
                    "phase": "inner",
                    "index": index,
                    "failure": {
                        "kind": "inner_exception",
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    },
                },
                "cancel_phase": cancel_row,
                "cancel_succeeded": cancel_ok,
                "phases": phases,
                **({"cancellation_observation": observation,
                    "rollback_verified": cancel.get("args", {}).get("undo") is True and observation["pre_state_restored"]}
                   if observation is not None else {}),
            }
        if inner_ok:
            continue
        cancel_row, cancel_ok = best_effort_cancel()
        if not cancel_ok:
            return {
                "status": "indeterminate",
                "same_connection": True,
                "automatic_retry": False,
                "reason": "cancelGroup outcome is uncertain after an inner-call failure",
                "failed_phase": inner_row,
                "cancel_phase": cancel_row,
                "phases": phases,
            }
        observation = cancellation_observation()
        return {
            "status": ("indeterminate" if inner_row.get("dispatch_result", {}).get("error_code") == "OWNED_RESULT_STAGE_INDETERMINATE" else "execution_cancelled"),
            "same_connection": True,
            "automatic_retry": False,
            "failed_phase": inner_row,
            "cancel_phase": cancel_row,
            "phases": phases,
            "rollback_verified": cancel.get("args", {}).get("undo") is True and observation["pre_state_restored"],
            "cancellation_observation": observation,
            "message": "The group cancellation was acknowledged; scoped pre-state restoration is reported separately.",
        }

    try:
        end_row, end_ok = run_phase("end", end, reserve_cancel_budget=True)
    except Exception as exc:  # noqa: BLE001 - best-effort cancel cannot make end certain
        cancel_row, cancel_ok = best_effort_cancel()
        return {
            "status": "indeterminate",
            "same_connection": True,
            "automatic_retry": False,
            "reason": "endGroup raised and is not safely replayable",
            "failed_phase": {
                "phase": "end",
                "failure": {
                    "kind": "end_exception",
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                },
            },
            "cancel_phase": cancel_row,
            "cancel_succeeded": cancel_ok,
            "phases": phases,
        }
    if not end_ok:
        cancel_row, cancel_ok = best_effort_cancel()
        return {
            "status": "indeterminate",
            "same_connection": True,
            "automatic_retry": False,
            "reason": "endGroup outcome is not safely replayable",
            "failed_phase": end_row,
            "cancel_phase": cancel_row,
            "cancel_succeeded": cancel_ok,
            "phases": phases,
        }
    dispatch_result = {
        "ok": True,
        "api": "waapi.undoGroup",
        "version": version,
        "result": {"same_connection": True, "phases": phases},
        "error_code": None,
        "message": "ok",
    }
    return {
        "status": "completed",
        "same_connection": True,
        "automatic_retry": False,
        "dispatch_result": dispatch_result,
    }


def undo_group_role_validation_summary(
    role_validation: Mapping[str, Any],
) -> dict[str, Any]:
    """Return the successful Undo guard facts without duplicating its plan."""

    raw_assertions = role_validation.get("assertions")
    assertions = raw_assertions if isinstance(raw_assertions, list) else []
    return {
        "contract": role_validation.get("contract"),
        "operation": role_validation.get("operation"),
        "ok": role_validation.get("ok") is True,
        "status": role_validation.get("status"),
        "assertions": [
            {
                "name": assertion.get("name"),
                "passed": assertion.get("passed") is True,
            }
            for assertion in assertions
            if isinstance(assertion, Mapping)
        ],
        "readbacks": [],
        "evidence_location": "immutable transaction preview artifact",
    }


def selected_ui_boundary(result: Mapping[str, Any], *, live_info: Mapping[str, Any]) -> bool:
    if result.get("error_code") == "API_NOT_FOUND":
        return True
    unavailable_uri = "ak.wwise.unavailable"
    message = str(result.get("message") or "").casefold()
    error_code = str(result.get("error_code") or "").casefold()
    structured_uri = str(result.get("waapi_error_uri") or "").casefold()
    unavailable = (
        structured_uri == unavailable_uri
        or error_code == unavailable_uri
        or unavailable_uri in message
    )
    return unavailable and bool(live_info.get("isCommandLine"))


def status_wwise_summary(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    keys = (
        "apiVersion",
        "displayName",
        "isCommandLine",
        "processId",
        "processPath",
        "sessionId",
        "version",
    )
    return {key: value.get(key) for key in keys if key in value}


def status_project_summary(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    keys = (
        "id",
        "name",
        "type",
        "path",
        "displayTitle",
        "isDirty",
        "currentLanguageId",
        "currentPlatformId",
    )
    return {key: value.get(key) for key in keys if key in value}


def strict_selected_rows(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Require the exact documented selected-object success shape."""

    payload = result.get("result")
    if not isinstance(payload, Mapping):
        raise GatewayResultShapeError(
            "selected expected the successful WAAPI result to be a JSON object.",
            details={
                "command": "selected",
                "expected": {"objects": "array<object>"},
                "actual_result_type": type(payload).__name__,
                "evidence_path": result.get("evidence_path"),
            },
            error_code="INVALID_SELECTION_RESULT",
        )
    rows = payload.get("objects")
    if not isinstance(rows, list):
        raise GatewayResultShapeError(
            "selected expected result.objects to be an array.",
            details={
                "command": "selected",
                "expected": {"objects": "array<object>"},
                "actual_objects_type": type(rows).__name__,
                "evidence_path": result.get("evidence_path"),
            },
            error_code="INVALID_SELECTION_RESULT",
        )
    invalid_indices = [index for index, row in enumerate(rows) if not isinstance(row, Mapping)]
    if invalid_indices:
        raise GatewayResultShapeError(
            "selected expected every result.objects row to be a JSON object.",
            details={
                "command": "selected",
                "expected": {"objects": "array<object>"},
                "invalid_row_indices": invalid_indices,
                "evidence_path": result.get("evidence_path"),
            },
            error_code="INVALID_SELECTION_RESULT",
        )
    invalid_field_rows = {
        index: [
            field
            for field in SELECTED_REQUIRED_RETURN_FIELDS
            if not isinstance(row.get(field), str) or not str(row.get(field)).strip()
        ]
        for index, row in enumerate(rows)
        if isinstance(row, Mapping)
    }
    invalid_field_rows = {
        index: fields for index, fields in invalid_field_rows.items() if fields
    }
    if invalid_field_rows:
        raise GatewayResultShapeError(
            "selected returned rows without id, name, type, and path strings.",
            details={
                "command": "selected",
                "required_string_fields": list(SELECTED_REQUIRED_RETURN_FIELDS),
                "invalid_rows": invalid_field_rows,
                "evidence_path": result.get("evidence_path"),
            },
            error_code="INVALID_SELECTION_RESULT",
        )
    return [dict(row) for row in rows]


def _add_field_browsing(value: Any) -> None:
    if isinstance(value, dict):
        prefix = value.get("fixed_argv_prefix", ())
        if "draft-discover-fields" in prefix or "draft-discover-fields" in str(value.get("fixed_argv_prefix_copy", "")):
            value["selection_modes"] = {
                "list": "replace --meaning with --list; optional --page-size 1..64 and returned --page",
                "exact_detail_and_handle": "replace --meaning with --selection copied from this Draft/scope list",
                "search": "--meaning is auxiliary lexical discovery",
                "selection_authority": "read-only until normal Field Handle validation; never a mutation authorization",
            }
        for child in tuple(value.values()):
            _add_field_browsing(child)
    elif isinstance(value, list):
        for child in value:
            _add_field_browsing(child)


def _compact_business_binding_continuation(value: Any) -> Any:
    """Remove repeated argv arrays while preserving every copy-ready route."""

    if isinstance(value, Mapping):
        return {
            str(key): _compact_business_binding_continuation(nested)
            for key, nested in value.items()
            if key not in {"fixed_argv_prefix", "fixed_full_argv"}
        }
    if isinstance(value, list):
        return [
            _compact_business_binding_continuation(nested)
            for nested in value
        ]
    return value


def _compact_object_set_update_continuation(
    value: Mapping[str, Any],
    *,
    command: str,
    draft_id: str,
    task_authority: str,
) -> dict[str, Any]:
    """Keep only phase-relevant object.set follow-ups Agent-visible.

    The complete capability catalog remains available through one exact
    ``draft-inspect`` continuation. Repeating every long-tail action and copy
    policy after each binding or field discovery can exceed an Agent shell view
    even though the JSON result itself is complete.
    """

    object_binding = value.get("object_binding")
    compact_object_binding = (
        {
            key: object_binding[key]
            for key in (
                "by_id",
                "by_path_segments",
                "event_action_by_event_path_segments",
                "selection_rule",
                "result_validation_rule",
                "result",
            )
            if key in object_binding
        }
        if isinstance(object_binding, Mapping)
        else None
    )
    if command == "draft-declare-existing" and compact_object_binding:
        complete_object_binding = compact_object_binding
        by_id = compact_object_binding.get("by_id")
        by_path = compact_object_binding.get("by_path_segments")
        by_event = compact_object_binding.get(
            "event_action_by_event_path_segments"
        )
        if all(
            isinstance(route, Mapping)
            for route in (by_id, by_path, by_event)
        ):
            compact_object_binding = {
                key: by_id[key]
                for key in (
                    "fixed_argv_prefix_copy",
                    "fixed_argv_prefix_copy_instruction",
                )
                if key in by_id
            }
            compact_object_binding.update(
                {
                    "choose_exactly_one_selector_form": True,
                    "selector_forms": {
                        "by_id": by_id.get("append"),
                        "by_path_segments": {
                            "append_repeated": by_path.get(
                                "append_repeated"
                            ),
                            "segment_order": by_path.get("segment_order"),
                        },
                        "event_action_by_event_path_segments": {
                            "append_repeated": by_event.get(
                                "append_repeated"
                            ),
                            "segment_order": by_event.get("segment_order"),
                            "gateway_owned_resolution": by_event.get(
                                "gateway_owned_resolution"
                            ),
                        },
                    },
                    "selection_rule": complete_object_binding.get(
                        "selection_rule"
                    ),
                    "result": complete_object_binding.get("result"),
                }
            )
    inspect_argv = [
        "python",
        gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
        "gateway.py",
        "draft-inspect",
        draft_id,
        "--task-authority",
        task_authority,
    ]
    compact: dict[str, Any] = {
        key: value[key]
        for key in (
            "contract",
            "required_next_phase",
        )
        if key in value
    }
    if command == "draft-bind-object" and "existing_target_count_decision" in value:
        compact["existing_target_count_decision"] = value[
            "existing_target_count_decision"
        ]
    if (
        command in {"draft-bind-object", "draft-declare-existing"}
        and compact_object_binding
    ):
        compact["object_binding"] = compact_object_binding
    common_actions = {
        "draft-bind-object": [
            "field_discovery",
            "declare_existing",
            "declare_existing_batch",
            "declare_new",
            "declare_rtpc",
        ],
        "draft-discover-fields": [
            "field_discovery",
            "declare_existing",
            "declare_existing_batch",
            "declare_rtpc",
        ],
        "draft-declare-existing": [
            "completion_candidate",
        ],
        "draft-declare-existing-batch": [
            "completion_candidate",
        ],
    }.get(command, [])
    for key in common_actions:
        if key in value:
            action = value[key]
            if key == "field_discovery" and command == "draft-bind-object":
                # Scope selectors are already disclosed beside this route.
                # Retain the copy-ready List discovery choice here; its full
                # provenance/selection guidance remains in draft-inspect.
                action = {
                    **action,
                    "documented_lists": {
                        "append": action["documented_lists"]["append"],
                        "details_via": "more_actions",
                    },
                }
            elif key == "field_discovery" and command == "draft-discover-fields":
                # The selected handles and metadata are the useful result now.
                # Further discovery keeps its complete copy-ready routes in the
                # already disclosed exact draft-inspect continuation.
                action = {
                    "available_via": "more_actions",
                    "use_when": "additional_fields_or_other_scopes_are_needed",
                }
            elif key == "declare_rtpc":
                action = {
                    "available_via": "more_actions",
                    "use_when": "an_rtpc_outcome_is_requested",
                }
            elif key == "declare_existing" and isinstance(action, Mapping):
                action = {
                    **action,
                    "cardinality": "exactly_one_declaration_per_command",
                    "repeat_rule": (
                        "after_each_success_copy_the_next_response_revision_and_"
                        "submit_the_next_declaration_separately"
                    ),
                }
            elif key == "declare_existing_batch" and isinstance(action, Mapping):
                action = {
                    name: action[name]
                    for name in (
                        "fixed_argv_prefix_copy",
                        "fixed_argv_prefix_copy_instruction",
                        "append_repeated",
                        "row_value_orders",
                        "gateway_disambiguation",
                        "precondition",
                        "field_selection_rule",
                    )
                    if name in action
                    # Binding replies already state this requirement in the
                    # target-count decision; draft-inspect retains it in full.
                    and not (name == "precondition" and command == "draft-bind-object"
                             and "existing_target_count_decision" in value)
                }
            compact[key] = action
    compact["more_actions"] = {
        "use_only_when_common_followups_cannot_express_the_user_intent": True,
        **_compact_business_binding_continuation(
            operation_draft_exact_copy_binding(inspect_argv)
        ),
    }
    for key in (
        "shell_tool_timeout_ms",
        "then_read_next_response",
        "precompute_or_increment_revision",
    ):
        if key in value:
            compact[key] = value[key]
    return compact


def transaction_state_payload(
    command: str,
    record: Any,
    *,
    offline: bool,
    state_dir: str | Path | None = None,
) -> dict[str, Any]:
    payload = {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": record.state.value,
        "command": command,
        "offline": offline,
        "transaction_id": record.transaction_id,
        "state": record.state.value,
        "artifact_hash": record.artifact_hash,
    }
    if command == "confirm" and record.state is TransactionState.CONFIRMED:
        payload["next_command"] = gateway_copy.transaction_next_command(
            "execute",
            ["execute", record.transaction_id],
            state_dir=state_dir,
        )
    return payload


def _operation_draft_projection_handles(value: Any) -> set[str]:
    handles: set[str] = set()
    if isinstance(value, Mapping):
        handle = value.get("handle")
        if isinstance(handle, str):
            handles.add(handle)
        for nested in value.values():
            handles.update(_operation_draft_projection_handles(nested))
    elif isinstance(value, list):
        for nested in value:
            handles.update(_operation_draft_projection_handles(nested))
    return handles


def _operation_draft_projection_handles_in_order(value: Any) -> tuple[str, ...]:
    handles: list[str] = []
    seen: set[str] = set()

    def visit(item: Any) -> None:
        if isinstance(item, Mapping):
            handle = item.get("handle")
            if isinstance(handle, str) and handle not in seen:
                seen.add(handle)
                handles.append(handle)
            for nested in item.values():
                visit(nested)
        elif isinstance(item, list):
            for nested in item:
                visit(nested)

    visit(value)
    return tuple(handles)


def _operation_draft_facts_summary(current_facts: list[Any]) -> dict[str, Any]:
    return {
        "contract": "waapi-skill.operation-draft-facts-summary/v1",
        "target_count": len(current_facts),
        "handle_count": len(_operation_draft_projection_handles(current_facts)),
        "canonical_sha256": canonical_sha256(current_facts),
    }


def _object_lifecycle_handles_by_role(
    session: BusinessDeclarationSession,
    roles: Sequence[str],
) -> dict[str, str]:
    """Return Draft-owned lifecycle handles without exposing them as inputs."""

    object_rows = session.handles.as_dict()["objects"]
    handles_by_role = {
        row["role"]: row["handle"]
        for row in object_rows
        if isinstance(row, Mapping)
        and isinstance(row.get("role"), str)
        and isinstance(row.get("handle"), str)
    }
    if (
        len(roles) == 1
        and len(object_rows) == 1
        and roles[0] not in handles_by_role
        and isinstance(object_rows[0], Mapping)
        and isinstance(object_rows[0].get("handle"), str)
    ):
        handles_by_role[roles[0]] = object_rows[0]["handle"]
    return handles_by_role


def _draft_preview_command(
    record: OperationDraftRecord,
    *,
    action: DraftAction,
    task_authority: str,
    state_dir: str | Path | None,
) -> dict[str, Any]:
    return gateway_copy.transaction_next_command(
        "preview-from-draft",
        [
            "preview-from-draft",
            record.draft_id,
            "--task-authority",
            task_authority,
            "--expected-revision",
            str(record.revision),
            *action.preview_flags(),
        ],
        state_dir=state_dir,
    )


def _business_next_action_binding(
    record: OperationDraftRecord,
    *,
    task_authority: str | None,
    state_dir: str | Path | None,
) -> dict[str, Any]:
    authority = task_authority or "<task-authority-from-draft-start>"
    base = [
        "python",
        gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
        "gateway.py",
    ]
    binding = [
        record.draft_id,
        "--task-authority",
        authority,
        "--expected-revision",
        str(record.revision),
    ]
    raw_session = (
        record.composition.get("business_session")
        if record.composition is not None
        else None
    )
    session = (
        None
        if raw_session is None
        else BusinessDeclarationSession.from_dict(raw_session)
    )
    adapter = business_adapter(record.operation)
    if record.check is not None:
        raw_compound_parent = (
            record.composition.get("compound_parent")
            if record.composition is not None
            else None
        )
        if raw_compound_parent is not None:
            parent = CompoundParentDraftBinding.from_dict(
                raw_compound_parent
            )
            start_next_child = [
                *base,
                "draft-start-undo-child",
                parent.draft_id,
                "--task-authority",
                parent.task_authority,
                "--expected-revision",
                str(parent.expected_revision),
            ]
            finish_parent = [
                *base,
                "draft-declare-undo-plan",
                parent.draft_id,
                "--task-authority",
                parent.task_authority,
                "--expected-revision",
                str(parent.expected_revision),
            ]
            return {
                "contract": "waapi-skill.business-draft-next-action/v1",
                "required_next_phase": (
                    "return_checked_child_to_compound_parent"
                ),
                "checked_child_argument": [
                    "--child-draft",
                    record.draft_id,
                    authority,
                ],
                "start_next_child": {
                    **operation_draft_prefix_copy_binding(
                        start_next_child
                    ),
                    "append": ["--operation <eligible-child-operation>"],
                    "eligible_operations": sorted(
                        compound_business_child_operations(record.version)
                    ),
                },
                "finish_parent": {
                    **operation_draft_prefix_copy_binding(finish_parent),
                    "append": [
                        "--display-name <user-facing-Wwise-Undo-step-name>",
                        "each checked_child_argument in exact user-requested order",
                    ],
                },
                "child_preview": "forbidden",
                "decision_rule": (
                    "start_next_child_when_a_requested_child_outcome_remains; "
                    "otherwise_finish_parent_with_every_checked_child_argument"
                ),
                "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            }
        preview = _draft_preview_command(
            record,
            action=draft_action(record.operation, record.version),
            task_authority=authority,
            state_dir=state_dir,
        )
        return {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "required_next_phase": "preview_from_checked_business_draft",
            **operation_draft_exact_copy_binding(preview["full_argv"]),
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        }
    object_bind_prefix = [*base, "draft-bind-object", *binding]
    field_discover_prefix = [*base, "draft-discover-fields", *binding]
    configure_prefix = [*base, "draft-business-configure", *binding]
    declare_new_prefix = [*base, "draft-declare-new", *binding]
    declare_existing_prefix = [*base, "draft-declare-existing", *binding]
    declare_existing_batch_prefix = [
        *base,
        "draft-declare-existing-batch",
        *binding,
    ]
    declare_import_batch_prefix = [
        *base,
        "draft-declare-import-batch",
        *binding,
    ]
    add_media_prefix = [*base, "draft-add-media", *binding]
    clear_object_list_prefix = [
        *base,
        "draft-clear-object-list",
        *binding,
    ]
    declare_object_change_prefix = [
        *base,
        "draft-declare-object-change",
        *binding,
    ]
    declare_field_change_prefix = [
        *base,
        "draft-declare-field-change",
        *binding,
    ]
    declare_rtpc_prefix = [*base, "draft-declare-rtpc", *binding]
    declare_soundbank_plan_prefix = [
        *base,
        "draft-declare-soundbank-plan",
        *binding,
    ]
    declare_artifact_plan_prefix = [
        *base,
        "draft-declare-artifact-plan",
        *binding,
    ]
    declare_cli_console_plan_prefix = [
        *base,
        "draft-declare-cli-console-plan",
        *binding,
    ]
    declare_host_plan_prefix = [
        *base,
        "draft-declare-host-plan",
        *binding,
    ]
    declare_ui_plan_prefix = [*base, "draft-declare-ui-plan", *binding]
    add_ui_command_prefix = [*base, "draft-add-ui-command", *binding]
    declare_debug_intent_prefix = [
        *base,
        "draft-declare-debug-intent",
        *binding,
    ]
    declare_undo_plan_prefix = [
        *base,
        "draft-declare-undo-plan",
        *binding,
    ]
    declare_core_plan_prefix = [
        *base,
        "draft-declare-core-plan",
        *binding,
    ]
    declare_project_setting_plan_prefix = [
        *base,
        "draft-declare-project-setting-plan",
        *binding,
    ]
    declare_runtime_control_plan_prefix = [
        *base,
        "draft-declare-runtime-control-plan",
        *binding,
    ]
    declare_soundengine_plan_prefix = [
        *base,
        "draft-declare-soundengine-plan",
        *binding,
    ]
    declare_source_control_plan_prefix = [
        *base,
        "draft-declare-source-control-plan",
        *binding,
    ]
    revise_prefix = [*base, "draft-revise-declaration", *binding]
    remove_prefix = [*base, "draft-remove-declaration", *binding]
    check = [*base, "draft-check", *binding]
    by_id = operation_draft_prefix_copy_binding(object_bind_prefix)
    by_id["append"] = ["--object-id", "<exact-guid>"]
    by_verified_creation = operation_draft_prefix_copy_binding(object_bind_prefix)
    by_verified_creation["append"] = ["--verified-created-from", "<creation-transaction-id>"]
    by_verified_creation["requires"] = "sealed_independent_root_identity_and_fresh_exact_GUID_name_type_path_match"
    by_verified_creation["selected_created_node"] = {"append": ["--created-result-handle", "<returned-created-result-handle>"],
        "requires": "same_transaction_verified_ordinary_created_node; copy_its_configuration_binding",
        "default_without_selection": "created_root_only"}
    by_path_segments = operation_draft_prefix_copy_binding(object_bind_prefix)
    by_path_segments["append_repeated"] = [
        "--object-path-segment",
        "<one-exact-user-path-segment-without-separators>",
    ]
    by_path_segments["segment_order"] = "root_to_leaf"
    object_binding = {
        "by_id": by_id,
        "by_verified_creation": by_verified_creation,
        "by_path_segments": by_path_segments,
        "selection_rule": (
            "user_supplied_complete_path_requires_by_path_segments; "
            "user_supplied_name_without_a_path_requires_query_then_by_id; "
            "user_selected_guid_uses_by_id"
        ),
        "path_rule": (
            "copy_each_nonempty_literal_business_name_root_to_leaf; gateway_"
            "inserts_every_wwise_separator; type_prefixes_are_forbidden"
        ),
        "new_target_parent_rule": (
            "when_the_user_supplies_a_complete_new_object_path_bind_every_segment_"
            "except_the_final_new_object_name; pass_that_final_segment_once_as_the_"
            "later_declaration_name; never_skip_the_immediate_parent_or_substitute_"
            "an_ancestor; a_missing_immediate_parent_is_a_structured_stop"
        ),
        "name_rule": "unscoped_name_is_not_a_mutation_identity",
        "result": "copy_the_returned_bound_object.handle",
        "result_validation_rule": (
            "before_declaration_compare_returned_name_and_path_to_the_user_"
            "target; when_business_kind_resolution_status_is_resolved_and_the_"
            "user_supplied_a_business_type_compare_business_kind_not_the_"
            "version_specific_reflected_type; when_status_is_ambiguous_stop_only_"
            "when_the_user_supplied_a_business_type; continue_when_the_user_did_"
            "not_state_a_business_type_and_the_returned_name_and_path_match; "
            "hierarchy_label_is_not_an_object_type; bind_again_or_stop_if_they_"
            "differ"
        ),
        "use_only_for": [
            "existing_target",
            "new_target_parent",
            "output_bus",
            "event_parent",
            "custom_reference_value",
        ],
    }
    if record.operation == "object.setProperty":
        context_binding = operation_draft_prefix_copy_binding(
            [*base, "draft-bind-switch-child-context", *binding]
        )
        context_binding["append"] = ["--owner-handle", "<bound-switch-owner-handle>",
                                     "--child-handle", "<bound-direct-child-handle>"]
        context_binding["result"] = "copy_the_returned_bound_context.handle_as_object_handle"
        object_binding["switch_child_context"] = context_binding
    if record.operation == "object.set":
        event_action_by_event_path_segments = (
            operation_draft_prefix_copy_binding(object_bind_prefix)
        )
        event_action_by_event_path_segments["append_repeated"] = [
            "--event-action-of-path-segment",
            "<one-exact-event-path-segment-without-separators>",
        ]
        event_action_by_event_path_segments["segment_order"] = "root_to_leaf"
        event_action_by_event_path_segments["gateway_owned_resolution"] = (
            "the_single_direct_Action_child_of_the_exact_Event"
        )
        object_binding["event_action_by_event_path_segments"] = (
            event_action_by_event_path_segments
        )
        object_binding["selection_rule"] = (
            "user_supplied_complete_path_requires_by_path_segments; "
            "the_Action_owned_by_a_named_Event_requires_"
            "event_action_by_event_path_segments; "
            "user_supplied_name_without_a_path_requires_query_then_by_id; "
            "user_selected_guid_uses_by_id"
        )
    if record.operation == "object.create":
        object_binding["existing_same_name_root_merge_rule"] = (
            "after_exact_preflight_proves_the_existing_same_name_root_and_the_"
            "user_requests_merge; bind_that_root_direct_parent_not_the_existing_"
            "root; declare_the_existing_root_name_once; configure_name_conflict_"
            "merge; never_use_the_existing_root_as_its_own_new_parent"
        )
    if adapter.family == "audio-import":
        object_binding["import_row_path_rule"] = (
            "existing_import_row_bind_the_complete_existing_sound_path_including_"
            "its_final_sound_name; new_import_row_bind_only_its_exact_existing_"
            "immediate_parent_and_pass_the_final_new_sound_name_once_in_the_"
            "declaration; never_reuse_a_parent_binding_for_an_existing_row; "
            "semantic_kind_belongs_to_the_business_declaration; wwise_type_prefixes_"
            "are_forbidden"
        )
    role_declaration = adapter.role_declaration
    if role_declaration is not None:
        object_binding.pop("new_target_parent_rule", None)

    def role_object_binding(next_role: str) -> dict[str, Any]:
        role_bind_prefix = [*object_bind_prefix, "--role", next_role]
        role_by_id = operation_draft_prefix_copy_binding(role_bind_prefix)
        role_by_id["append"] = ["--object-id", "<exact-guid>"]
        role_by_path_segments = operation_draft_prefix_copy_binding(
            role_bind_prefix
        )
        role_by_path_segments["append_repeated"] = [
            "--object-path-segment",
            "<one-exact-user-path-segment-without-separators>",
        ]
        role_by_path_segments["segment_order"] = "root_to_leaf"
        role_by_path_segments["scoped_child_of_complete_parent"] = {
            "append_child": [
                "--scoped-child-name",
                "<exact-direct-child-name>",
            ],
            "append_parent_repeated": [
                "--parent-path-segment",
                "<one-exact-parent-path-segment-without-separators>",
            ],
            "parent_segment_order": "root_to_leaf",
            "gateway_owned_resolution": (
                "join_parent_segments_and_child_then_require_one_exact_row"
            ),
            "direct_query_before_binding": "forbidden",
        }
        result = {
            **object_binding,
            "by_id": role_by_id,
            "by_path_segments": role_by_path_segments,
            "selection_rule": (
                "user_supplied_complete_path_requires_by_path_segments; "
                "complete_parent_path_plus_exact_direct_child_name_requires_"
                "by_path_segments.scoped_child_of_complete_parent_without_a_"
                "query; "
                "truly_unscoped_name_requires_query_then_by_id; "
                "user_selected_guid_uses_by_id"
            ),
            "name_rule": (
                "a_name_scoped_to_one_user_supplied_complete_parent_path_is_a_"
                "closed_child_identity; only_a_truly_unscoped_name_requires_a_"
                "query"
            ),
            "next_role": next_role,
            "use_only_for": [next_role],
            "role_assignment": (
                "copy this Gateway-owned role prefix exactly, then copy "
                "the returned handle into the same named declaration field"
            ),
        }
        if record.operation in {"switchContainer.addAssignment", "switchContainer.removeAssignment"}:
            result.update({
                "selection_rule": (
                    "complete_path_or_scoped_child_uses_by_path_segments;_"
                    "unscoped_name_requires_query_then_by_id;_selected_GUID_uses_by_id"
                ),
                "name_rule": "scoped_child_is_exact_identity;_query_only_unscoped_names",
                "path_rule": "copy_literal_nonempty_segments_root_to_leaf;_Gateway_inserts_separators;_no_type_prefixes",
                "result_validation_rule": (
                    "match_returned_name_and_path_to_user_target;_for_user_stated_type_use_resolved_business_kind_"
                    "not_reflected_type_and_stop_if_ambiguous;_hierarchy_labels_are_not_types;_rebind_or_stop_on_mismatch"
                ),
                "role_assignment": "copy_role_prefix_exactly;_use_returned_handle_in_same_named_declaration_field",
            })
        return result

    forbidden_inputs = [
        "native_request",
        "model_invented_object_path",
        "object_type",
        "metadata_scope",
        "waapi_args",
        "waapi_options",
    ]
    business_contract = operation_business_contract(
        record.operation,
        record.version,
    )
    if not adapter.supports_field_discovery:
        object_binding = {
            **object_binding,
            "use_only_for": business_contract["binding"]["roles"],
            "role_assignment": (
                "bind_each_required_role_then_copy_its_returned_handle_into_"
                "the_same_named_declaration_field"
            ),
        }
    if adapter.family == "object-lifecycle":
        roles = list(business_contract["binding"]["roles"])

        def lifecycle_object_binding(next_role: str) -> dict[str, Any]:
            result = (
                role_object_binding(next_role)
                if len(roles) > 1
                else dict(object_binding)
            )
            result["result"] = (
                "gateway_stores_the_bound_role;_do_not_copy_the_handle_into_"
                "the_declaration"
            )
            result["role_assignment"] = (
                "the_Gateway-owned_route_fixes_the_role_and_the_Draft_keeps_"
                "the_returned_handle"
                if len(roles) > 1
                else "the_Draft_keeps_the_single_returned_handle"
            )
            return result

        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_object_lifecycle_outcome",
                "gateway": (
                    "bound_objects_and_business_values_to_exact_waapi_preview"
                ),
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_request",
                "native_object_identity",
                "object_handle",
                "parent_handle",
                "request_fragment",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is None:
            return {
                **shared,
                "required_next_phase": "bind_next_object_lifecycle_role",
                "object_binding": lifecycle_object_binding(roles[0]),
            }
        handles_by_role = _object_lifecycle_handles_by_role(session, roles)
        if session.declarations:
            return {
                **shared,
                "required_next_phase": "check_complete_business_declaration",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        next_role = next(
            (role for role in roles if role not in handles_by_role),
            None,
        )
        if next_role is not None:
            return {
                **shared,
                "required_next_phase": "bind_next_object_lifecycle_role",
                "object_binding": lifecycle_object_binding(next_role),
            }
        declaration_append: list[str] = []
        if record.operation == "object.setName":
            declaration_append.extend(["--new-name", "<exact-new-name>"])
        elif record.operation == "object.setNotes":
            declaration_append.extend(["--notes", "<exact-notes>"])
        optional_fields = business_contract["declaration"]["optional_fields"]
        if "name_conflict" in optional_fields:
            declaration_append.append("[--name-conflict fail|rename|replace]")
        if "add_to_source_control" in optional_fields:
            declaration_append.append(
                "[--add-to-source-control|--no-add-to-source-control]"
            )
        if "check_out_from_source_control" in optional_fields:
            declaration_append.append(
                "[--check-out-from-source-control|--no-check-out-from-source-control]"
            )
        if "verify_saved_source" in optional_fields:
            declaration_append.append("[--verify-saved-source|--no-verify-saved-source]")
        return {
            **shared,
            "required_next_phase": "declare_complete_object_change",
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    declare_object_change_prefix,
                    append_action=(
                        "copy_verbatim_then_append_only_the_disclosed_business_values"
                    ),
                ),
                "append": declaration_append,
                "opaque_handles_inferred_from_bound_roles": True,
                "submit_once": True,
            },
        }
    if adapter.family == "soundengine-control-business":
        roles = business_contract["binding"].get(
            "required_roles",
            business_contract["binding"]["roles"],
        )
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_soundengine_outcome",
                "gateway": (
                    "business_outcome_to_exact_native_request_preview_and_lifecycle"
                ),
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_soundengine_id",
                "native_overload_branch",
                "native_array",
                "wire_type",
                "complete_request",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_soundengine_plan",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        bound_roles = (
            set()
            if session is None
            else {
                row.get("role")
                for row in session.handles.as_dict()["objects"]
                if isinstance(row, Mapping) and isinstance(row.get("role"), str)
            }
        )
        next_role = next((role for role in roles if role not in bound_roles), None)
        if next_role is not None:
            role_binding = role_object_binding(next_role)
            exact_type = {
                "event": "Event",
                "state_group": "StateGroup",
                "state": "State",
                "switch_group": "SwitchGroup",
                "switch": "Switch",
                "trigger": "Trigger",
                "game_parameter": "GameParameter",
                "sound_bank": "SoundBank",
                "aux_bus": "AuxBus",
            }.get(next_role)
            if exact_type is not None:
                exact_name = operation_draft_prefix_copy_binding(
                    [
                        *object_bind_prefix,
                        "--role",
                        next_role,
                        "--exact-type-name",
                        exact_type,
                    ]
                )
                exact_name["append"] = [
                    f"<exact-{next_role.replace('_', '-')}-name>"
                ]
                role_binding = {
                    **role_binding,
                    "by_exact_name": exact_name,
                    "direct_query_before_binding": "forbidden",
                    "selection_rule": (
                        "user_supplied_exact_name_uses_by_exact_name; "
                        "user_supplied_complete_path_uses_by_path_segments; "
                        "user_selected_guid_uses_by_id"
                    ),
                    "name_rule": (
                        f"the_gateway_fixes_type_{exact_type}_and_requires_one_"
                        "unique_exact_name_match"
                    ),
                }
            return {
                **shared,
                "required_next_phase": "bind_next_soundengine_role",
                "object_binding": role_binding,
            }
        declaration = {
            **operation_draft_prefix_copy_binding(
                declare_soundengine_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_one_complete_soundengine_plan"
                ),
            ),
            "append_fields": business_contract["declaration"],
            "append": {
                "ak.soundengine.postMsgMonitor": [
                    "--monitor-message <exact-bounded-message>"
                ],
                "ak.soundengine.registerGameObj": [
                    "--game-object-name <exact-runtime-game-object-name>"
                ],
                "ak.soundengine.unregisterGameObj": [
                    "<exactly-one-of --game-object-handle <gateway-runtime-game-object-handle> | --all-game-objects>"
                ],
                "ak.soundengine.postEvent": [
                    "--event-handle <bound-event-handle>",
                    *(
                        ["--game-object-handle <gateway-runtime-game-object-handle>"]
                        if record.version in {"2021.1", "2022.1", "2023.1"}
                        else [
                            "[--game-object-handle <gateway-runtime-game-object-handle>]"
                        ]
                    ),
                ],
                "ak.soundengine.stopPlayingID": [
                    "--playing-handle <gateway-runtime-playing-handle>",
                    "[--fade-duration-ms <nonnegative-whole-milliseconds>]",
                    "[--fade-curve <Log3|Sine|Log1|InvSCurve|Linear|SCurve|Exp1|SineRecip|Exp3>]",
                ],
                "ak.soundengine.executeActionOnEvent": [
                    "--event-handle <bound-event-handle>",
                    "--action <Stop|Pause|Resume|Break|ReleaseEnvelope>",
                    "[--game-object-handle <gateway-runtime-game-object-handle>]",
                    "[--fade-duration-ms <nonnegative-whole-milliseconds>]",
                    "[--fade-curve <Log3|Sine|Log1|InvSCurve|Linear|SCurve|Exp1|SineRecip|Exp3>]",
                ],
                "ak.soundengine.stopAll": [
                    "[--game-object-handle <gateway-runtime-game-object-handle>]",
                ],
                "ak.soundengine.seekOnEvent": [
                    "--event-handle <bound-event-handle>",
                    "<exactly-one-of --position-ms <whole-ms> | --position-percent <0..100>>",
                    "[--playing-handle <gateway-runtime-playing-handle> | --game-object-handle <gateway-runtime-game-object-handle>]",
                    "[--nearest-marker]",
                ],
                "ak.soundengine.setState": [
                    "--state-group-handle <bound-state-group-handle>",
                    "--state-handle <bound-direct-child-state-handle>",
                ],
                "ak.soundengine.setSwitch": [
                    "--switch-group-handle <bound-switch-group-handle>",
                    "--switch-handle <bound-direct-child-switch-handle>",
                    *(
                        ["--game-object-handle <gateway-runtime-game-object-handle>"]
                        if record.version in {"2021.1", "2022.1"}
                        else ["[--game-object-handle <gateway-runtime-game-object-handle>]"]
                    ),
                ],
                "ak.soundengine.postTrigger": [
                    "--trigger-handle <bound-trigger-handle>",
                    *(
                        ["--game-object-handle <gateway-runtime-game-object-handle>"]
                        if record.version in {"2021.1", "2022.1"}
                        else ["[--game-object-handle <gateway-runtime-game-object-handle>]"]
                    ),
                ],
                "ak.soundengine.setRTPCValue": [
                    "--game-parameter-handle <bound-game-parameter-handle>",
                    "--value <finite-business-value>",
                    "<exactly-one-of --game-object-handle <gateway-runtime-game-object-handle> | --global-scope>" if record.version in {"2021.1", "2022.1"} else "[--game-object-handle <gateway-runtime-game-object-handle> | --global-scope] (omission uses the transport game object)",
                ],
                "ak.soundengine.resetRTPCValue": [
                    "--game-parameter-handle <bound-game-parameter-handle>",
                    "<exactly-one-of --game-object-handle <gateway-runtime-game-object-handle> | --global-scope>" if record.version in {"2021.1", "2022.1"} else "[--game-object-handle <gateway-runtime-game-object-handle> | --global-scope] (omission uses the transport game object)",
                ],
                "ak.soundengine.loadBank": [
                    "--sound-bank-handle <bound-sound-bank-handle>",
                ],
                "ak.soundengine.unloadBank": [
                    "--sound-bank-handle <bound-sound-bank-handle>",
                ],
                "ak.soundengine.setDefaultListeners": [
                    "<exactly-one-of --listener-handle <gateway-runtime-game-object-handle> [repeat] | --clear-listeners>",
                ],
                "ak.soundengine.setListeners": [
                    "--emitter-handle <gateway-runtime-game-object-handle>",
                    "<exactly-one-of --listener-handle <gateway-runtime-game-object-handle> [repeat] | --clear-listeners>",
                ],
                "ak.soundengine.setPosition": [
                    "--game-object-handle <gateway-runtime-game-object-handle>",
                    "--position-frame <x> <y> <z> <front-x> <front-y> <front-z> <top-x> <top-y> <top-z>",
                ],
                "ak.soundengine.setMultiplePositions": [
                    "--game-object-handle <gateway-runtime-game-object-handle>",
                    "--multi-position-mode <SingleSource|MultiSources|MultiDirections>",
                    "<exactly-one-of --position-frame <x> <y> <z> <front-x> <front-y> <front-z> <top-x> <top-y> <top-z> [repeat for each frame] | --clear-positions>",
                ],
                "ak.soundengine.setObjectObstructionAndOcclusion": [
                    "--emitter-handle <gateway-runtime-game-object-handle>",
                    "--listener-handle <gateway-runtime-game-object-handle>",
                    "--obstruction-percent <0..100>",
                    "--occlusion-percent <0..100>",
                ],
                "ak.soundengine.setScalingFactor": [
                    "--game-object-handle <gateway-runtime-game-object-handle>",
                    "--attenuation-scale-percent <positive-percentage>",
                ],
                "ak.soundengine.setGameObjectOutputBusVolume": [
                    "--emitter-handle <gateway-runtime-game-object-handle>",
                    "<exactly-one-of --listener-handle <gateway-runtime-game-object-handle> | --all-listeners>",
                    "<exactly-one-of --volume-db <finite-decibels-within-append-fields-maximum> | --volume-percent <0..1600; zero is silence>>",
                ],
                "ak.soundengine.setListenerSpatialization": [
                    "--listener-handle <gateway-runtime-game-object-handle>",
                    "--spatialization <enabled|disabled>",
                    "<exactly-one-of --channel-layout <1.0|1.1|2.0|2.1|3.0|3.1|4.0|4.1|5.0|5.1|6.0|6.1|7.0|7.1> | --channel-layout-kind Standard --channel-speaker <Wwise-speaker-name> [repeat] | --channel-layout-kind <Anonymous|Ambisonic> --channel-count <channels> | --channel-layout-kind Objects>",
                    "[--speaker-offset-db <standard-speaker-name> <decibels>] [repeat per changed standard speaker]",
                    "[--channel-offset-db <one-based-channel-index> <decibels>] [repeat per changed Anonymous or Ambisonic channel]",
                ],
                "ak.soundengine.setGameObjectAuxSendValues": [
                    "--emitter-handle <gateway-runtime-game-object-handle>",
                    "<one-or-both --aux-send <listener-game-object-handle> <bound-aux-bus-handle> <0..1600-percent> | --aux-send-all-listeners <bound-aux-bus-handle> <0..1600-percent> [combined 1..4 rows]; or --clear-aux-sends>",
                ],
            }[record.operation],
            "submit_once": True,
            "native_request_input": "forbidden",
        }
        if record.operation == "ak.soundengine.setGameObjectAuxSendValues":
            declaration["optional_aux_bus_binding"] = {
                **role_object_binding("aux_bus"),
                "repeat": "bind once for each distinct Aux Bus, maximum four",
                "skip_only_when": "--clear-aux-sends is the complete user intent",
            }
        return {
            **shared,
            "required_next_phase": "declare_complete_soundengine_plan",
            "declaration": declaration,
        }
    if adapter.family == "runtime-control-business":
        roles = business_contract["binding"]["roles"]
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_runtime_control_outcome",
                "gateway": (
                    "business_outcome_to_exact_native_request_preview_and_lifecycle"
                ),
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_cursor_enum",
                "native_runtime_handle",
                "complete_request",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_runtime_control_plan",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        bound_roles = (
            set()
            if session is None
            else {
                row.get("role")
                for row in session.handles.as_dict()["objects"]
                if isinstance(row, Mapping) and isinstance(row.get("role"), str)
            }
        )
        next_role = next((role for role in roles if role not in bound_roles), None)
        if next_role is not None:
            return {
                **shared,
                "required_next_phase": "bind_next_runtime_control_role",
                "object_binding": role_object_binding(next_role),
            }
        append_by_operation = {
            "ak.wwise.core.profiler.moveCursor": [
                "--cursor-move first-frame|last-frame|next-frame|previous-frame"
            ],
            "ak.wwise.core.profiler.setCursorTime": [
                "--cursor-target-ms <signed-integer-milliseconds>"
            ],
            "ak.wwise.core.profiler.enableProfilerData": [
                "--capture-data <disclosed-version-data-set> enable|disable (repeat, preserving rows and order) OR --capture-data-empty"
            ],
            "ak.wwise.core.log.addItem": [
                "--message <exact-bounded-message>",
                "[--log-channel <disclosed-log-view>]",
                "[--severity message|warning|error|fatal]",
            ],
            "ak.wwise.core.log.clear": [
                "--log-channel <disclosed-log-view>"
            ],
            "ak.wwise.core.remote.connect": [
                "--remote-host <exact-host-or-prof-capture>",
                "[--application-name <exact-application-name>]",
                "[--command-port <1..65535>]",
                *(
                    ["[--notification-port <1..65535>] (Wwise 2021.1 only)"]
                    if record.version == "2021.1"
                    else []
                ),
            ],
            "ak.wwise.core.transport.create": [
                "--target-handle <bound-target-handle>",
                "[--game-object-id <unsigned-64-bit-id>]",
            ],
            "ak.wwise.core.transport.destroy": [
                "--transport-handle <gateway-transport-session-handle>"
            ],
            "ak.wwise.core.transport.executeAction": [
                "--audition-action play|stop|pause|toggle-play-stop|play-directly",
                "--transport-scope one-transport|all-active",
                "[--transport-handle <gateway-transport-session-handle>]",
            ],
            "ak.wwise.core.transport.prepare": [
                "--target-handle <bound-target-handle>"
            ],
            "ak.wwise.core.transport.useOriginals": [
                "--audition-media originals|converted"
            ],
            "ak.wwise.core.profiler.registerMeter": [
                "--meter-object-handle <bound-meter-object-handle>"
            ],
            "ak.wwise.core.profiler.unregisterMeter": [
                "--meter-object-handle <bound-meter-object-handle>"
            ],
            "ak.wwise.core.profiler.saveCapture": [
                "--capture-output-directory <exact-authorized-absolute-directory>",
                "--capture-name <host-valid-capture-name>",
            ],
        }
        declaration = {
            **operation_draft_prefix_copy_binding(
                declare_runtime_control_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_one_complete_runtime_control_plan"
                ),
            ),
            "append_fields": business_contract["declaration"],
            "append": append_by_operation[record.operation],
            "submit_once": True,
            "native_request_input": "forbidden",
        }
        return {
            **shared,
            "required_next_phase": "declare_complete_runtime_control_plan",
            "declaration": declaration,
        }
    if adapter.family == "project-setting-business":
        roles = business_contract["binding"]["roles"]
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_project_setting_outcome",
                "gateway": "bound_objects_and_business_values_to_exact_waapi_preview",
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_curve_update_enum",
                "complete_request",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_project_setting_plan",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        declaration = {
            **operation_draft_prefix_copy_binding(
                declare_project_setting_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_one_complete_project_setting_plan"
                ),
            ),
            "append_fields": business_contract["declaration"],
            "append": (
                [
                    "--game-parameter-handle <bound-game-parameter-handle>",
                    "--minimum <finite-number>",
                    "--maximum <finite-number>",
                    "--curve-update-outcome stretch|preserve-x",
                ]
                if record.operation == "ak.wwise.core.gameParameter.setRange"
                else [
                    "--sound-handle <bound-sound-handle>",
                    "--source-handle <bound-sound-source-handle>",
                    "[--platform-name <exact-installed-platform-name>]",
                ]
            ),
            "submit_once": True,
            "native_request_input": "forbidden",
        }
        bound_roles = (
            set()
            if session is None
            else {
                row.get("role")
                for row in session.handles.as_dict()["objects"]
                if isinstance(row, Mapping) and isinstance(row.get("role"), str)
            }
        )
        next_role = next((role for role in roles if role not in bound_roles), None)
        if next_role is not None:
            role_binding = role_object_binding(next_role)
            if next_role == "game_parameter":
                exact_name = operation_draft_prefix_copy_binding(
                    [
                        *object_bind_prefix,
                        "--role",
                        next_role,
                        "--exact-type-name",
                        "GameParameter",
                    ]
                )
                exact_name["append"] = ["<exact-game-parameter-name>"]
                role_binding = {
                    **role_binding,
                    "by_exact_name": exact_name,
                    "direct_query_before_binding": "forbidden",
                    "selection_rule": (
                        "user_supplied_exact_game_parameter_name_uses_by_exact_name; "
                        "user_supplied_complete_path_uses_by_path_segments; "
                        "user_selected_guid_uses_by_id"
                    ),
                    "name_rule": (
                        "the_gateway_fixes_type_GameParameter_and_requires_one_"
                        "unique_exact_name_match"
                    ),
                }
            return {
                **shared,
                "required_next_phase": "bind_next_project_setting_role",
                "object_binding": role_binding,
            }
        return {
            **shared,
            "required_next_phase": "declare_complete_project_setting_plan",
            "declaration": declaration,
        }
    if adapter.family == "source-control-business":
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_source_control_file_action",
                "gateway": (
                    "live_roots_and_file_locators_to_exact_absolute_paths_and_preview"
                ),
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_absolute_path_for_project_or_originals_locator",
                "source_control_provider_credentials",
                "complete_request",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_source_control_plan",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        if record.operation == SOURCE_CONTROL_SET_PROVIDER_URI:
            return {**shared, "responsibility_split": {
                "agent": "explicit_safe_profile_label_and_provider_configuration_intent",
                "gateway": "private_file_proof_immutable_preview_and_protected_dispatch"},
                "required_next_phase": "declare_complete_source_control_plan",
                "declaration": {**operation_draft_prefix_copy_binding(declare_source_control_plan_prefix,
                    append_action="copy_verbatim_then_append_disclosed_configured_profile_choice"),
                    "append": ["--provider-profile", "configured"],
                    "append_fields": business_contract["declaration"],
                    "submit_once": True, "native_request_input": "forbidden"}}
        return {
            **shared,
            "required_next_phase": "declare_complete_source_control_plan",
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    declare_source_control_plan_prefix,
                    append_action=(
                        "copy_verbatim_then_append_one_complete_source_control_plan"
                    ),
                ),
                "append_fields": business_contract["declaration"],
                "file_locator_flags": {} if record.operation == SOURCE_CONTROL_SET_PROVIDER_URI else {
                    "project-relative": "--project-file <exact-relative-path>",
                    "originals-relative": "--originals-file <exact-relative-path>",
                    "exact-user-path-under-io-root": [
                        "--exact-file <exact-absolute-path>",
                        "--io-root <exact-approved-absolute-root>",
                    ],
                },
                **({"optional_object_file_binding": {
                    **operation_draft_prefix_copy_binding(object_bind_prefix),
                    "append": ["--object-id <chosen-exact-GUID>"],
                    "alternative_selector": "--object-path-segment <literal-name> (repeat)",
                    "purpose": "copy_returned_Object_Handle_to_a_disclosed_object_file_scope",
                }} if {"object_files", "object_moves"} & set(business_contract["declaration"]["optional_fields"]) else {}),
                "move_pair_flag": (
                    "--move <project|originals|exact> <source-path> "
                    "<project|originals|exact> <destination-path>"
                ),
                "stable_scalar_flags": {
                    "commit_message": "--commit-message <exact-user-message>",
                    "usage_scope": "--usage-scope <all|used|unused>",
                    "originals_folder": "--originals-folder <exact-relative-folder>",
                    "recursive": "--recursive | --no-recursive",
                    "include_usage_objects": (
                        "--include-usage-objects | --no-usage-objects"
                    ),
                    "usage_outputs": "--usage-output <disclosed-business-output> (repeatable)",
                    "max_results": "--max-results <1..1000>",
                },
                "submit_once": True,
                "native_request_input": "forbidden",
            },
        }
    if adapter.family == "core-project-object":
        roles = business_contract["binding"]["roles"]

        def core_role_binding() -> dict[str, Any]:
            if len(roles) == 1:
                return {
                    **role_object_binding(roles[0]),
                    "repeat_until": (
                        "every_object_for_this_business_role_is_bound"
                    ),
                }
            return {
                "role_routes": {
                    role: role_object_binding(role) for role in roles
                },
                "selection_rule": (
                    "choose_the_business_role_then_copy_only_its_"
                    "Gateway_owned_binding_route"
                ),
                "result": (
                    "copy_each_returned_handle_into_the_same_named_"
                    "declaration_field"
                ),
            }

        core_field_types = business_contract["declaration"]["field_types"]
        needs_field_discovery = any(
            value_type in {"bound_field_handle", "bound_field_handle_list"}
            for value_type in core_field_types.values()
        )
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_high_level_business_facts",
                "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_field_name",
                "native_enum_token",
                "complete_request",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if record.operation == "ak.wwise.core.audio.setConversionPlugin":
            shared["type_discovery"] = {
                **operation_draft_prefix_copy_binding([*base, "draft-discover-types", *binding]),
                "append": ["--role", "conversion", "--meaning", "<requested-codec-name>"],
                "result": "copy_one_returned_type_candidate.handle_into_plugin_type_handle",
            }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_core_plan",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        declaration = {
            **operation_draft_prefix_copy_binding(
                declare_core_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_one_complete_core_business_plan"
                ),
            ),
            "append_fields": business_contract["declaration"],
            "submit_once": True,
            "native_request_input": "forbidden",
        }
        field_discovery = {
            **operation_draft_prefix_copy_binding(field_discover_prefix),
            "append": [
                "--object-handle",
                "<bound-field-owner-handle>",
                "[--platform <exact-user-requested-platform>]",
            ],
            "append_repeated": [
                "--meaning",
                "<user-facing-field-meaning>",
            ],
            "meaning_count": (
                f"1..{MAX_METADATA_DISCOVERY_QUERIES}_distinct_meanings"
            ),
            "result": (
                "copy_exactly_one_meaning_results[].candidates[].handle_"
                "per_requested_meaning"
            ),
            "token_input": "forbidden",
        }
        if session is None and roles:
            return {
                **shared,
                "required_next_phase": "bind_remaining_core_roles",
                "object_binding": core_role_binding(),
                "declaration": declaration,
                **(
                    {"field_discovery": field_discovery}
                    if needs_field_discovery
                    else {}
                ),
            }
        return {
            **shared,
            "required_next_phase": "declare_complete_core_plan",
            **(
                {
                    "object_binding": core_role_binding()
                }
                if roles
                else {}
            ),
            "declaration": declaration,
            **(
                {"field_discovery": field_discovery}
                if needs_field_discovery
                else {}
            ),
        }
    if adapter.family == "compound-undo-business":
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": business_contract["responsibility_split"],
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "child_call_handle",
                "child_schema_digest",
                "child_native_request",
                "action_ordering_grammar",
                "begin_group_call",
                "end_group_call",
                "cancel_group_call",
                "revision_arithmetic",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_compound_undo_plan",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        start_child_prefix = [
            *base,
            "draft-start-undo-child",
            record.draft_id,
            "--task-authority",
            authority,
            "--expected-revision",
            str(record.revision),
        ]
        return {
            **shared,
            "required_next_phase": "declare_ordered_checked_child_business_drafts",
            "start_child": {
                **operation_draft_prefix_copy_binding(start_child_prefix),
                "append": ["--operation <eligible-child-operation>"],
                "eligible_operations": sorted(
                    compound_business_child_operations(record.version)
                ),
                "result": (
                    "complete_the_returned_child_business_draft_until_its_"
                    "compound_handoff;_never_preview_the_child"
                ),
            },
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    declare_undo_plan_prefix,
                    append_action=(
                        "copy_verbatim_then_append_display_name_and_each_checked_"
                        "child_draft_in_user_requested_order"
                    ),
                ),
                "append": [
                    "--display-name <user-facing-Wwise-Undo-step-name>",
                    "--child-draft <checked-child-draft-id> <its-task-authority> [--child-draft ...]",
                ],
                "failure_cancellation": business_contract["declaration"]["failure_cancellation"],
                "order_rule": "repeat_child_draft_in_exact_user_requested_execution_order",
                "order_ownership": {
                    "business_sequence": "caller_owned_stable_business_value",
                    "native_phase_dependencies": (
                        "gateway_owned_begin_then_business_sequence_then_end_"
                        "with_cancel_on_failure"
                    ),
                    "dependency_edges_input": "forbidden",
                },
                "child_prerequisite": (
                    "each_child_is_a_current_revision_draft-check-passed_closed_"
                    "business_draft_for_this_project_and_version_with_a_supported_"
                    "business_outcome_verifier; generic_typed_children_are_"
                    "prohibited_until_their_separate_interface_depth_migration"
                ),
                "submit_once": True,
                "native_request_input": "forbidden",
            },
        }
    if adapter.family == "debug-host-control":
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": business_contract["responsibility_split"],
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "acknowledgement_literal",
                "native_uri",
                "native_request",
                "waapi_args",
                "waapi_options",
                "disconnect_classification",
                "retry_or_reconnect_plan",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_debug_business_intent",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        append = (
            ["exactly one of --enable or --disable"]
            if record.operation
            in {"debug.setAsserts", "debug.setAutomationMode"}
            else []
        )
        return {
            **shared,
            "required_next_phase": "declare_debug_business_intent",
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    declare_debug_intent_prefix,
                    append_action=(
                        "copy_verbatim_then_append_the_stable_boolean_outcome"
                        if append
                        else "copy_and_execute_verbatim_once"
                    ),
                ),
                "append": append,
                "submit_once": True,
                "native_request_input": "forbidden",
            },
        }
    if adapter.family == "authoring-ui-business":
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": operation_business_contract(
                record.operation,
                record.version,
            )["responsibility_split"],
            "business_contract": operation_business_contract(
                record.operation,
                record.version,
            ),
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_command_id_for_registration",
                "source_authority",
                "host_platform",
                "acknowledgement_literal",
                "native_request",
                "revision_arithmetic",
                "request_fragment",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if record.operation in {
            "ui.commands.execute",
            "ui.commands.register",
            "ui.commands.unregister",
        }:
            shared["fresh_command_inventory"] = {
                "owner": "gateway",
                "agent_action": (
                    "declare_the_user_requested_business_choice_without_an_"
                    "extra_getCommands_or_request_schema_call"
                ),
                "validation_timing": "immediately_before_dispatch",
            }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_authoring_ui_plan",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        if record.operation == "ui.commands.register" and session is not None:
            raw_plan = session.settings.get("ui_plan")
            commands = raw_plan.get("commands") if isinstance(raw_plan, Mapping) else None
            expected = raw_plan.get("command_count") if isinstance(raw_plan, Mapping) else None
            next_index = len(commands) if isinstance(commands, list) else 0
            handler_kinds = ["notification", "program"]
            if record.version in {"2023.1", "2024.1", "2025.1"}:
                handler_kinds.append("lua_script")
            return {
                **shared,
                "required_next_phase": "add_next_complete_ui_command",
                "command_index": next_index,
                "expected_command_count": expected,
                "declaration": {
                    **operation_draft_prefix_copy_binding(
                        add_ui_command_prefix,
                        append_action="copy_verbatim_then_append_one_complete_ui_command",
                    ),
                    "append": [
                        "--key <stable-business-command-key>",
                        "--display-name <user-facing-name>",
                        f"--handler-kind {'|'.join(handler_kinds)}",
                        "[--handler-path <exact-user-supplied-existing-path>]",
                        "[--argument-token <one-exact-token>]... (lua_script only)",
                        "[--working-directory <exact-existing-directory>]",
                        "[--start-mode SingleSelectionSingleProcess|MultipleSelectionSingleProcessSpaceSeparated|MultipleSelectionMultipleProcesses]",
                        "[--redirect-outputs] (program/Windows only)",
                        "[--lua-module-directory <exact-existing-directory>]...",
                        "[--lua-selected-return <field>]...",
                        "[--default-shortcut <shortcut>]",
                        "[--context-menu-segment <Wwise-menu-segment>]...",
                        "[--context-visible-for <Wwise-object-type>]...",
                        "[--context-enabled-for <Wwise-object-type>]...",
                        "[--main-menu-segment <Wwise-menu-segment>]...",
                    ],
                    "submit_once": True,
                },
            }
        shapes = {
            "ui.captureScreen": [
                "[--view-name <exact-Wwise-view-name>]",
                "[--view-channel 1|2|3|4]",
                "[--rect <x> <y> <width> <height>]",
            ],
            "ui.commands.execute": [
                "--command-id <exact-user-requested-command-choice>",
                "[--command-object <exact-object-guid-or-command-operand>]...",
                "[--command-platform <exact-project-platform>]...",
                "[--value string|boolean|integer|number|null <exact-value>]",
                "[--command-file <exact-user-supplied-file>]... (2025.1 only)",
            ],
            "ui.commands.register": [
                "--command-count <number-of-user-requested-commands-1-to-32>",
            ],
            "ui.commands.unregister": [
                "either --registered-command-key <Gateway-derived-registration-key> [...]",
                "or --existing-command-id <exact-id-from-fresh-getCommands-choice> [...] --confirm-unknown-ownership",
            ],
        }
        return {
            **shared,
            "required_next_phase": "declare_authoring_ui_business_plan",
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    declare_ui_plan_prefix,
                    append_action="copy_verbatim_then_append_one_complete_ui_business_plan",
                ),
                "append": shapes[record.operation],
                "submit_once": True,
            },
        }
    if adapter.family == "exact-artifact-code":
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": (
                    "select_the_operation_and_copy_exact_user_artifacts_plus_"
                    "closed_business_values"
                ),
                "gateway": (
                    "derive_source_authority_io_root_native_loader_fields_"
                    "request_order_and_serialization"
                ),
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "source_authority",
                "native_loader_field",
                "luaScript",
                "luaString",
                "doFiles",
                "luaPaths",
                "requires",
                "request_fragment",
                "serialized_native_payload",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and session.settings:
            return {
                **shared,
                "required_next_phase": "check_complete_business_declaration",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        binding_roles = business_contract["binding"]["roles"]
        bound_roles = (
            set()
            if session is None
            else {
                row.get("role")
                for row in session.handles.as_dict()["objects"]
                if isinstance(row, Mapping)
            }
        )
        missing_roles = [role for role in binding_roles if role not in bound_roles]
        if missing_roles:
            next_role = missing_roles[0]
            return {
                **shared,
                "required_next_phase": "bind_exact_artifact_business_role",
                "object_binding": role_object_binding(next_role),
            }
        declaration_shapes = {
            "audio.importTabDelimited": [
                "--table-file <exact-user-supplied-tsv-file>",
                "--location-handle <bound-import-location-handle>",
                "--language <exact-project-language>",
                "[--mode create|reimport|replace]",
                "[--add-to-source-control|--no-add-to-source-control]",
                "[--check-out-from-source-control|--no-check-out-from-source-control] (2023.1+)",
            ],
            "lua.executeCliFile": [
                "--script-file <exact-user-supplied-lua-file>",
                "[--argument <key> string|boolean|integer|number|json|null <value>]...",
                "[--watchdog-seconds <non-negative-integer>] (2024.1+)",
            ],
            "lua.executeCoreFile": [
                "--script-file <exact-user-supplied-lua-file>",
                "[--argument <key> string|boolean|integer|number|json|null <value>]...",
            ],
            "lua.executeCoreInline": [
                "--lua-source <exact-user-supplied-utf8-source>",
                "--io-root <exact-isolated-transaction-root>",
                "[--argument <key> string|boolean|integer|number|json|null <value>]...",
            ],
        }
        declaration_binding = {
            **operation_draft_prefix_copy_binding(
                declare_artifact_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_one_complete_exact_artifact_plan"
                ),
            ),
            "append": declaration_shapes[record.operation],
            "submit_once": True,
            "native_request_input": "forbidden",
        }
        if record.operation.startswith("lua."):
            declaration_binding["argument_types"] = {
                "string": "exact_text_value",
                "boolean": "true_or_false",
                "integer": "strict_json_integer_not_a_native_width",
                "number": "finite_json_number",
                "json": "strict_json_object_or_array",
                "null": "literal_null",
            }
        if record.operation == "audio.importTabDelimited":
            declaration_binding["business_value_choices"] = {
                "mode": {
                    "create": "Wwise createNew",
                    "reimport": "Wwise useExisting",
                    "replace": "Wwise replaceExisting",
                }
            }
        return {
            **shared,
            "required_next_phase": "declare_complete_exact_artifact_plan",
            "declaration": declaration_binding,
        }
    if adapter.family == "cli-console-business":
        declaration = business_contract["declaration"]
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": (
                    "select_the_project_build_operation_and_supply_only_closed_"
                    "business_values_and_exact_user_artifacts"
                ),
                "gateway": (
                    "derive_native_cli_options_version_deltas_platform_mappings_"
                    "io_root_ordering_and_shell_serialization"
                ),
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_request",
                "waapi_args",
                "waapi_options",
                "native_cli_option",
                "custom_command",
                "shell_fragment",
                "request_fragment",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_cli_console_plan",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        return {
            **shared,
            "required_next_phase": "declare_complete_cli_console_plan",
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    declare_cli_console_plan_prefix,
                    append_action=(
                        "copy_verbatim_then_append_one_complete_cli_console_plan"
                    ),
                ),
                "required_fields": list(declaration["required_fields"]),
                "optional_fields": list(declaration["optional_fields"]),
                "input_forms": dict(declaration["input_forms"]),
                "submit_once": True,
                "native_request_input": "forbidden",
            },
        }
    if adapter.family in {"authoring-model-business", "authoring-layout-business"}:
        declaration = business_contract['declaration']
        shared = {'contract': 'waapi-skill.business-draft-next-action/v1',
            'responsibility_split': business_contract['responsibility_split'],
            'business_contract': business_contract, 'forbidden_inputs': forbidden_inputs,
            'shell_tool_timeout_ms': GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            'then_read_next_response': True, 'precompute_or_increment_revision': False}
        if session is not None and adapter.is_complete(session):
            return {**shared, 'required_next_phase': 'check_complete_layout_plan',
                'check': {**operation_draft_prefix_copy_binding(check), 'append': []}}
        return {**shared, 'required_next_phase': 'declare_complete_layout_plan',
            'declaration': {**operation_draft_prefix_copy_binding([*base, declaration['subcommand'], *binding],
                append_action='copy_verbatim_then_append_disclosed_layout_fields'),
                'required_fields': declaration['required_fields'], 'optional_fields': declaration['optional_fields'],
                'input_forms': declaration['input_forms'], 'submit_once': True, 'native_request_input': 'forbidden'}}
    if adapter.family == "host-ui-debug-business":
        declaration = business_contract["declaration"]
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": business_contract["responsibility_split"],
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_request",
                "waapi_args",
                "waapi_options",
                "waveform_channel_mask",
                "native_project_policy_field",
                "request_fragment",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and adapter.is_complete(session):
            return {
                **shared,
                "required_next_phase": "check_complete_host_plan",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        return {
            **shared,
            "required_next_phase": "declare_complete_host_plan",
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    declare_host_plan_prefix,
                    append_action=(
                        "copy_verbatim_then_append_one_complete_host_plan"
                    ),
                ),
                "required_fields": list(declaration["required_fields"]),
                "optional_fields": list(declaration["optional_fields"]),
                "input_forms": dict(declaration["input_forms"]),
                "submit_once": True,
                "native_request_input": "forbidden",
            },
        }
    if adapter.family == "soundbank-planning":
        def soundbank_role_route(role: str) -> dict[str, Any]:
            role_prefix = [*object_bind_prefix, "--role", role]
            role_by_id = operation_draft_prefix_copy_binding(role_prefix)
            role_by_id["append"] = ["--object-id", "<exact-guid>"]
            role_by_path_segments = operation_draft_prefix_copy_binding(
                role_prefix
            )
            role_by_path_segments["append_repeated"] = [
                "--object-path-segment",
                "<one-exact-user-path-segment-without-separators>",
            ]
            role_by_path_segments["segment_order"] = "root_to_leaf"
            route: dict[str, Any] = {
                "fixed_role": role,
                "by_id": role_by_id,
                "by_path_segments": role_by_path_segments,
                "result": "copy_the_returned_bound_object.handle",
            }
            if role == "soundbank":
                role_exact_name = operation_draft_prefix_copy_binding(
                    [*role_prefix, "--exact-type-name", "SoundBank"]
                )
                role_exact_name["append"] = ["<exact-object-name>"]
                route["by_exact_name"] = role_exact_name
            return route

        soundbank_object_binding = {
            "direct_query_before_binding": "forbidden",
            "route_by_user_fact": {
                "complete_object_path": "role_routes.<role>.by_path_segments",
                "exact_soundbank_name": (
                    "role_routes.soundbank.by_exact_name"
                ),
                "selected_guid": "role_routes.<role>.by_id",
            },
            "role_routes": {
                role: soundbank_role_route(role)
                for role in business_contract["binding"]["roles"]
            },
            "selection_rule": (
                "choose_the_business_role_first_then_copy_its_disclosed_identity_route"
            ),
            "name_rule": (
                "an_unscoped_soundbank_name_uses_the_soundbank_exact_name_route"
            ),
            "result_validation_rule": (
                "compare_returned_name_type_path_to_the_user_target_before_using_"
                "the_handle"
            ),
        }
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_high_level_business_facts",
                "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *(
                    item
                    for item in forbidden_inputs
                    if item != "object_type"
                ),
                "native_object_type_field",
                "native_soundbank_row",
                "identity_selector",
                "skip_languages",
                "write_to_disk",
                "request_fragment",
                "batch_layout",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session is not None and session.settings:
            return {
                **shared,
                "required_next_phase": "check_complete_business_declaration",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
            }
        declaration_shapes = {
            "soundbank.setInclusions": [
                "--mode add|remove|replace",
                "--soundbank-handle <bound-soundbank-handle>",
                "[--inclusion <bound-object-handle> <one-or-more-unique-events|structures|media-filters>]...",
            ],
            "soundbank.generate": [
                "--soundbank <bound-soundbank-handle> nonlocalized|localized|mixed",
                "[--event <bound-soundbank-handle> <bound-event-handle>]...",
                "[--aux-bus <bound-soundbank-handle> <bound-aux-bus-handle>]...",
                "[--generation-inclusion <bound-soundbank-handle> <one-or-more-unique-events|structures|media-filters>]...",
                "[--soundbank-rebuild <bound-soundbank-handle> true|false]...",
                "--platform <project-platform-name> [--platform ...] | --all-platforms (explicit all configured platforms, at most 16; do not combine)",
                "[--language <localized-project-language>]...",
                "[--rebuild-soundbanks true|false]",
                "[--clear-audio-file-cache true|false]",
                "[--rebuild-init-bank true|false]",
                "--io-root <exact-caller-owned-authority-root-containing-project-cache-"
                "and-all-generated-output-not-the-final-output-directory>",
            ],
            "soundbank.convertExternalSources": [
                "--source <exact-wsources-file> <project-platform-name> <exact-output-root>",
                "[--source ...]...",
                "--io-root <exact-isolated-root>",
            ],
            "soundbank.processDefinitionFiles": [
                "--definition-file <exact-definition-file> [--definition-file ...]",
                "--io-root <exact-isolated-root>",
            ],
        }
        binding_roles = business_contract["binding"]["roles"]
        result = {
            **shared,
            "required_next_phase": (
                "bind_remaining_plan_objects_or_declare_complete_soundbank_plan"
                if binding_roles
                else "declare_complete_soundbank_plan"
            ),
        }
        if binding_roles:
            result["object_binding"] = {
                **soundbank_object_binding,
                "use_only_for": binding_roles,
                "repeat_until": "every_object_named_by_the_business_plan_is_bound",
            }
        result["declaration"] = {
            **operation_draft_prefix_copy_binding(
                declare_soundbank_plan_prefix,
                append_action=(
                    "copy_verbatim_then_append_one_complete_soundbank_business_plan"
                ),
            ),
            "append": declaration_shapes[record.operation],
            "optional_field_policy": {
                "append_only_when": "explicitly_present_in_user_request",
                "unspecified": "omit",
                "infer_defaults": False,
            },
            "submit_once": True,
            "native_request_input": "forbidden",
        }
        return result
    if session is None:
        if role_declaration is not None:
            next_role = role_declaration.roles[0]
            return {
                "contract": "waapi-skill.business-draft-next-action/v1",
                "required_next_phase": "bind_remaining_switch_assignment_roles",
                "responsibility_split": {
                    "agent": "natural_language_to_closed_high_level_business_facts",
                    "gateway": (
                        "business_facts_to_exact_waapi_request_and_execution_plan"
                    ),
                },
                "business_contract": business_contract,
                "object_binding": role_object_binding(next_role),
                "forbidden_inputs": [
                    *forbidden_inputs,
                    *role_declaration.forbidden_inputs,
                ],
                "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
                "then_read_next_response": True,
            }
        return {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "required_next_phase": "bind_existing_business_object",
            "responsibility_split": {
                "agent": "natural_language_to_closed_high_level_business_facts",
                "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
            },
            "business_contract": business_contract,
            "object_binding": object_binding,
            "forbidden_inputs": forbidden_inputs,
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
    if role_declaration is not None:
        bound_count = len(session.handles.as_dict()["objects"])
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_high_level_business_facts",
                "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                *role_declaration.forbidden_inputs,
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if session.declarations:
            return {
                **shared,
                "required_next_phase": "check_complete_business_declaration",
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
        }
        if bound_count < len(role_declaration.roles):
            next_role = role_declaration.roles[bound_count]
            return {
                **shared,
                "required_next_phase": "bind_remaining_switch_assignment_roles",
                "object_binding": role_object_binding(next_role),
            }
        return {
            **shared,
            "required_next_phase": "declare_complete_switch_assignment",
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    [*base, role_declaration.command, *binding]
                ),
                "append": list(role_declaration.continuation_argv),
                "submit_once": True,
            },
        }
    if adapter.supports_type_discovery and record.operation != "object.setRTPC":
        type_discover_prefix = [*base, "draft-discover-types", *binding]
        declaration_prefix = [*base, "draft-declare-new", *binding]
        if record.operation == "object.createPlugin":
            shared = {
                "contract": "waapi-skill.business-draft-next-action/v1",
                "responsibility_split": {
                    "agent": "natural_language_to_closed_high_level_business_facts",
                    "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
                },
                "business_contract": business_contract,
                "object_binding": object_binding,
                "forbidden_inputs": [
                    *forbidden_inputs,
                    "plugin_class_id",
                    "plugin_property_token",
                    "native_plugin_topology",
                ],
                "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
                "then_read_next_response": True,
                "precompute_or_increment_revision": False,
            }
            if session.declarations:
                return {
                    **shared,
                    "required_next_phase": "check_complete_business_declaration",
                    "check": {
                        **operation_draft_prefix_copy_binding(check),
                        "append": [],
                    },
                }
            type_discovery = {
                **operation_draft_prefix_copy_binding(type_discover_prefix),
                "role_decision": {
                    role: ["--meaning", "<user-facing-plugin-name>", "--role", role]
                    for role in ("source", "effect", "sink", "metadata")
                },
                "result": "copy_one_returned_type_candidate.handle",
            }
            field_discovery = {
                **operation_draft_prefix_copy_binding(field_discover_prefix),
                "append": [
                    "--type-handle",
                    "<selected-plugin-type-handle>",
                ],
                "append_repeated": [
                    "--meaning",
                    "<user-facing-plugin-property-or-reference-meaning>",
                ],
                "meaning_count": (
                    f"1..{MAX_METADATA_DISCOVERY_QUERIES}_distinct_meanings"
                ),
                "use_only_when": "the_user_requested_plugin_properties_or_references",
                "token_input": "forbidden",
            }
            declaration = {
                **operation_draft_prefix_copy_binding(declare_existing_prefix),
                "append": [
                    "--declaration-id",
                    "plugin",
                    "--object-handle",
                    "<bound-plugin-target-handle>",
                    "--field",
                    "plugin_role",
                    "<source-or-effect-or-sink-or-metadata>",
                    "--field",
                    "plugin_name",
                    "<requested-plugin-object-name>",
                    "--field",
                    "plugin_type_handle",
                    "<selected-plugin-type-handle>",
                    "[--field plugin_placement owner|shareset]",
                    "[--field notes <exact-user-notes>]",
                    "[--field platform <exact-user-platform>]",
                    "[--field language <exact-source-language>]",
                    "[--field-value <bound-field-handle> <business-value-or-bound-object-handle>]...",
                ],
            }
            return {
                **shared,
                "required_next_phase": (
                    "declare_plugin_or_discover_requested_properties"
                    if session.handles.as_dict()["types"]
                    else "discover_plugin_type"
                ),
                "type_discovery": type_discovery,
                "field_discovery": field_discovery,
                "declaration": declaration,
            }
        if record.operation == "object.set":
            shared = {
                "contract": "waapi-skill.business-draft-next-action/v1",
                "responsibility_split": {
                    "agent": "natural_language_to_closed_high_level_business_facts",
                    "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
                },
                "business_contract": business_contract,
                "object_binding": object_binding,
                "forbidden_inputs": [
                    *forbidden_inputs,
                    "property_token",
                    "reference_token",
                    "target_row",
                    "batch_layout",
                    "recursive_request_fragment",
                ],
                "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
                "then_read_next_response": True,
                "precompute_or_increment_revision": False,
            }
            result = {
                **shared,
                "required_next_phase": (
                    "declare_remaining_object_outcomes_or_check_complete_batch"
                    if session.declarations
                    else "declare_existing_or_new_object_outcome"
                ),
                "field_discovery": {
                    **operation_draft_prefix_copy_binding(field_discover_prefix),
                    "scope_decision": {
                        "existing_object": [
                            "--object-handle",
                            "<bound-existing-target-handle>",
                        ],
                        "stable_new_kind": [
                            "--semantic-kind",
                            "<disclosed-stable-semantic-kind>",
                        ],
                        "discovered_new_type": [
                            "--type-handle",
                            "<selected-type-handle>",
                        ],
                    },
                    "documented_lists": documented_list_discovery_contract(),
                    "append_repeated": [
                        "--meaning",
                        "<user-facing-field-meaning>",
                    ],
                    "meaning_count": (
                        f"1..{MAX_METADATA_DISCOVERY_QUERIES}_distinct_meanings"
                    ),
                    "result": (
                        "copy_exactly_one_meaning_results[].candidates[].handle_"
                        "per_requested_meaning"
                    ),
                    "token_input": "forbidden",
                },
                "type_discovery": {
                    **operation_draft_prefix_copy_binding(type_discover_prefix),
                    "append": [
                        "--meaning",
                        "<user-facing-long-tail-child-kind>",
                        "--role",
                        "object",
                    ],
                    "use_when": "new_kind_is_not_one_disclosed_stable_semantic_kind",
                },
                "stable_semantic_kinds": list(SUPPORTED_BUSINESS_KINDS),
                "stable_kind_display_aliases": {
                    "Sound SFX": "sound-sfx",
                    "Sound Voice": "sound-voice",
                    "Random Container": "random-container",
                    "Sequence Container": "sequence-container",
                },
                "declare_existing": {
                    **operation_draft_prefix_copy_binding(declare_existing_prefix),
                    "append": [
                        "--declaration-id",
                        "<task-local-id>",
                        "--object-handle",
                        "<bound-existing-target-handle>",
                        "[--field <stable-business-field> <business-value>]...",
                        "[--field-value <bound-field-handle> <business-value>]...",
                    ],
                },
                "declare_existing_batch": {
                    **operation_draft_prefix_copy_binding(
                        declare_existing_batch_prefix
                    ),
                    "append_repeated": {
                        "row_order": ["--row-order", "<task-local-id>"],
                        "row": [
                            "--row",
                            "<same-task-local-id>",
                            "<bound-existing-target-handle>",
                        ],
                        "stable_field": [
                            "--field",
                            "<same-task-local-id>",
                            "<stable-business-field>",
                            "<business-value>",
                        ],
                        "dynamic_field": [
                            "--field-value",
                            "<same-task-local-id>",
                            "<selected-object-scoped-field-handle>",
                            "<business-value>",
                        ],
                    },
                    "row_value_orders": [
                        "task_local_id_then_bound_object_handle",
                        "bound_object_handle_then_task_local_id",
                    ],
                    "gateway_disambiguation": (
                        "the_exact_boh1_object_handle_contract_identifies_the_handle"
                    ),
                    "field_resolution": (
                        "fixed_fields_are_strict;_dynamic_fields_require_selected_"
                        "exact_object_scoped_handles_from_field_discovery"
                    ),
                    "field_selection_rule": OBJECT_SET_BATCH_FIELD_SELECTION_RULE,
                    "maximum_rows": OBJECT_SET_BUSINESS_BATCH_MAX_ROWS,
                    "gateway_owned_behavior": (
                        "validate_selected_fields_for_each_exact_object_"
                        "then_apply_one_atomic_draft_revision"
                    ),
                    "precondition": (
                        "bind_every_requested_existing_target_before_starting_"
                        "this_single_batch"
                    ),
                    "use_when": (
                        "all_requested_existing_targets_are_bound_and_two_or_"
                        "more_outcomes_remain"
                    ),
                },
                "replace_owned_control_input": {
                    **operation_draft_prefix_copy_binding(declare_field_change_prefix),
                    "append": ["--object-handle", "<bound-existing-RTPC-handle>",
                        "--field-handle", "<selected-object-ControlInput-Field-Handle>",
                        "--new-control-input-kind", "<selected-Modulator-Type-Handle>",
                        "--new-control-input-name", "<requested-name>",
                        "[--new-control-input-notes <input-notes>]",
                        "[--new-control-input-field-value <class-Field-Handle> <typed-value>]..."],
                    "semantics": business_contract["reference_values"]["replace_owned_control_input"],
                },
                "declare_rtpc": {
                    **operation_draft_prefix_copy_binding(declare_rtpc_prefix),
                    "append": ["--declaration-id", "<task-local-id>", "--object-handle", "<bound-or-planned-owner-handle>",
                        "--field-handle", "<selected-owner-property-handle>",
                        "--control-input-handle", "<bound-control-input-handle>",
                        "--point", "<x>", "<y>", "<Wwise-shape>", "[--point <x> <y> <Wwise-shape>]...",
                        "[--mode add-only|add-or-update]", "[--notes <exact-user-notes>]"],
                    "semantics": business_contract["rtpc_declaration"],
                    "new_owned_input_alternative": {
                        "replace_arguments": ["--control-input-handle", "<bound-control-input-handle>"],
                        "with_arguments": ["--new-control-input-kind", "<selected-Modulator-Type-Handle>",
                            "--new-control-input-name", "<requested-name>", "[--new-control-input-notes <input-notes>]",
                            "[--new-control-input-field-value <class-Field-Handle> <typed-value>]..."],
                        "mutually_exclusive": True,
                    },
                },
                "declare_new": {
                    **operation_draft_prefix_copy_binding(declare_new_prefix),
                    "source_plugin_details": "operation-schema object.set",
                    "anonymous_list_member": {
                        **operation_draft_prefix_copy_binding(declare_new_prefix),
                        "append": ["--declaration-id", "<task-local-id>", "--parent-handle", "<bound-or-planned-owner-handle>",
                            "--kind", "<selected-profile-Type-Handle>", "--field", "object_list", "<selected-owner-List-Field-Handle>",
                            "[--field-value <selected-class-Field-Handle> <business-value>]..."],
                        "native_name": "Gateway_owned_empty_string",
                        "semantics": business_contract["declaration"]["anonymous_list_member"],
                        "local_plugin": {"parent": "new_slot_result_handle", "kind": "selected_effect_Type_Handle",
                            "name": "user_requested_plugin_name", "plugin_placement": "owner"},
                        "new_shareset": {"parent": "bound_Effects_WorkUnit_or_source_proven_Folder_Handle", "kind": "selected_effect_Type_Handle",
                            "name": "user_requested_ShareSet_name", "plugin_placement": "shareset"},
                    },
                    "append": [
                        "--declaration-id",
                        "<task-local-id>",
                        "--parent-handle",
                        "<bound-or-planned-parent-handle>",
                        "--name",
                        "<requested-child-name>",
                        "--kind",
                        "<stable-semantic-kind-or-selected-type-handle>",
                        "[--field <stable-business-field> <business-value>]...",
                        "[--field-value <bound-field-handle> <business-value>]...",
                    ],
                },
                "configure": {
                    **operation_draft_prefix_copy_binding(configure_prefix),
                    "append": [
                        "[--name-conflict fail|rename|merge|replace]",
                        "[--list-behavior append|replace-all]",
                        "[--platform <exact-user-platform>]",
                        "[--add-to-source-control|--no-add-to-source-control]",
                    ],
                },
                "clear_object_list": {
                    **operation_draft_prefix_copy_binding(
                        clear_object_list_prefix
                    ),
                    "append": [
                        "--declaration-id",
                        "<task-local-existing-target-id>",
                        "--object-handle",
                        "<bound-existing-target-handle>",
                        "--list-name",
                        "<exact-user-owned-wwise-object-list-name>",
                    ],
                    "list_name_input": (
                        "selected_List_Field_Handle_or_exact_source_proven_alias_for_this_owner"
                    ),
                    "effect": "replace_all_with_empty_list",
                },
                **(
                    {
                        "add_media": {
                            **operation_draft_prefix_copy_binding(add_media_prefix),
                            "append": [
                                "--declaration-id",
                                "<existing-task-local-declaration-id>",
                                "--media-file",
                                "<exact-user-media-path>",
                                "or",
                                "--inline-wav",
                                "<exact-user-inline-wav>",
                                "[--kind <stable-semantic-kind-or-selected-type-handle>]",
                                "[--language <exact-project-language>]",
                                "[--originals-subfolder <exact-relative-subfolder>]",
                                "[--add-to-source-control|--no-add-to-source-control]",
                            ],
                            "supported_versions": ["2023.1", "2024.1", "2025.1"],
                            "native_import_fragment_input": "forbidden",
                            "source_control_scope": "one_import_group_for_this_declaration; repeated_explicit_choices_must_agree",
                            "repeat_for_each_media_artifact": True,
                        }
                    }
                    if record.version in {"2023.1", "2024.1", "2025.1"}
                    else {}
                ),
                "completion_candidate": {
                    "condition": "all_user_requested_object_outcomes_are_declared",
                    **operation_draft_exact_copy_binding(check),
                    "is_next_command_when_condition_true": bool(
                        session.declarations
                    ),
                },
            }
            batch_ready = (
                not session.declarations
                and len(session.handles.as_dict()["objects"])
                >= 3
            )
            if not session.declarations:
                result["existing_target_count_decision"] = {
                    "three_or_more_requested": (
                        "bind_every_requested_existing_target_before_any_field_"
                        "discovery_or_declaration_then_use_declare_existing_batch"
                    ),
                    "one_or_two_requested": (
                        "use_the_individual_discover_and_declare_routes"
                    ),
                }
            if batch_ready:
                result["required_next_phase"] = (
                    "bind_remaining_targets_or_declare_all_ready_existing_"
                    "targets_as_one_batch"
                )
                result.pop("declare_existing", None)
            elif session.declarations:
                result.pop("declare_existing_batch", None)
            return result
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_high_level_business_facts",
                "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
            },
            "business_contract": business_contract,
            "object_binding": object_binding,
            "forbidden_inputs": [
                *forbidden_inputs,
                "native_object_type",
                "plugin_class_id",
                "recursive_request_fragment",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        type_discovery = {
            **operation_draft_prefix_copy_binding(type_discover_prefix),
            "append": [
                "--meaning",
                "<user-facing-object-kind>",
                "--role",
                "object",
            ],
            "use_when": "requested_kind_is_not_one_disclosed_stable_semantic_kind",
            "result": "copy_one_returned_type_candidate.handle",
            "native_type_input": "forbidden",
            "class_id_input": "forbidden",
        }
        declare = {
            **operation_draft_prefix_copy_binding(declaration_prefix),
            "append": [
                "--declaration-id",
                "<task-local-id>",
                "--parent-handle",
                "<bound-or-planned-parent-handle>",
                "--name",
                "<requested-object-name>",
                "--kind",
                "<stable-semantic-kind-or-selected-type-handle>",
                "[--field <stable-business-field> <business-value>]...",
            ],
            "task_local_id": "bounded_unique_not_business_data",
            "planned_child_result": "copy_returned_declaration.result_handle",
        }
        field_discovery = {
            **operation_draft_prefix_copy_binding(field_discover_prefix),
            "scope_decision": {
                "stable_semantic_kind": [
                    "--semantic-kind",
                    "<disclosed-stable-semantic-kind>",
                ],
                "discovered_type": [
                    "--type-handle",
                    "<selected-type-handle>",
                ],
            },
            "documented_lists": documented_list_discovery_contract(),
            "append_repeated": [
                "--meaning",
                "<user-facing-field-meaning>",
            ],
            "meaning_count": (
                f"1..{MAX_METADATA_DISCOVERY_QUERIES}_distinct_meanings"
            ),
            "use_only_when": "the_user_requested_custom_properties_or_references",
            "token_input": "forbidden",
        }
        configure = {
            **operation_draft_prefix_copy_binding(configure_prefix),
            "append": [
                "[--name-conflict fail|rename|merge|replace]",
                "[--replace-owner-handle <bound-existing-owner-handle>]",
                "[--platform <exact-user-platform>]",
                "[--add-to-source-control|--no-add-to-source-control]",
            ],
        }
        merge_configured = (
            record.operation == "object.create"
            and session.settings.get("name_conflict") == "merge"
        )
        existing_same_name_root_merge = {
            **operation_draft_prefix_copy_binding(
                configure_prefix,
                append_action="execute_verbatim_to_configure_the_proven_merge",
            ),
            "append": ["--name-conflict", "merge"],
            "use_only_when": (
                "the_exact_preflight_found_the_existing_same_name_root_and_the_"
                "user_requested_merge"
            ),
            "required_before_root_declaration": True,
            "then": (
                "declare_that_existing_root_name_once_under_its_bound_direct_"
                "parent_then_declare_only_the_requested_descendants"
            ),
        }
        return {
            **shared,
            "required_next_phase": (
                "declare_remaining_named_objects_or_check_complete_graph"
                if session.declarations
                else (
                    "merge_configured_declare_existing_same_name_root_once_then_"
                    "requested_descendants"
                    if merge_configured
                    else (
                        "if_exact_preflight_found_an_existing_same_name_root_"
                        "configure_merge_before_its_declaration; otherwise_"
                        "declare_named_object_or_discover_long_tail_kind"
                        if record.operation == "object.create"
                        else "declare_named_object_or_discover_long_tail_kind"
                    )
                )
            ),
            "type_discovery": type_discovery,
            "field_discovery": field_discovery,
            "configure": configure,
            **(
                {
                    "existing_same_name_root_merge_status": "satisfied",
                }
                if merge_configured
                else (
                    {
                        "existing_same_name_root_merge": (
                            existing_same_name_root_merge
                        ),
                        "existing_same_name_root_merge_status": "required_when_"
                        "exact_preflight_found_the_existing_root",
                    }
                    if record.operation == "object.create"
                    else {}
                )
            ),
            "declaration": declare,
            "completion_candidate": {
                "condition": "all_user_requested_named_objects_are_declared",
                **operation_draft_exact_copy_binding(check),
                "is_next_command_when_condition_true": bool(session.declarations),
            },
        }
    if not adapter.supports_field_discovery:
        if session.declarations:
            return {
                "contract": "waapi-skill.business-draft-next-action/v1",
                "required_next_phase": "check_complete_business_declaration",
                "business_contract": business_contract,
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
                "forbidden_inputs": forbidden_inputs,
                "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
                "then_read_next_response": True,
                "precompute_or_increment_revision": False,
            }
        return {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "required_next_phase": (
                "bind_remaining_business_objects_then_declare_complete_object_change"
                if len(session.handles.as_dict()["objects"])
                < len(business_contract["binding"]["roles"])
                else "declare_complete_object_change"
            ),
            "responsibility_split": {
                "agent": "natural_language_to_closed_high_level_business_facts",
                "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
            },
            "business_contract": business_contract,
            "object_binding": object_binding,
            "declaration": {
                **operation_draft_prefix_copy_binding(
                    declare_object_change_prefix
                ),
                "append_fields": business_contract["declaration"],
                "submit_once": True,
            },
            "forbidden_inputs": forbidden_inputs,
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
    if adapter.supports_field_discovery and adapter.family != "audio-import":
        if record.operation == "object.setRTPC":
            handle_state = session.handles.as_dict()
            bound_objects = handle_state["objects"]
            bound_fields = handle_state["fields"]
            shared = {
                "contract": "waapi-skill.business-draft-next-action/v1",
                "responsibility_split": {
                    "agent": "natural_language_to_closed_high_level_business_facts",
                    "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
                },
                "business_contract": business_contract,
                "forbidden_inputs": [
                    *forbidden_inputs,
                    "property_token",
                    "rtpc_list_row",
                    "native_curve_fragment",
                ],
                "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
                "then_read_next_response": True,
                "precompute_or_increment_revision": False,
                "new_control_input": {
                    "type_discovery": {**operation_draft_prefix_copy_binding([*base, "draft-discover-types", *binding]),
                        "append": ["--role", "object", "--meaning", "<LFO, Envelope, or Time Modulator meaning>"]},
                    "field_discovery": {**operation_draft_prefix_copy_binding(field_discover_prefix),
                        "append": ["--type-handle", "<selected-Modulator-Type-Handle>", "--meaning", "<requested-property-meaning>"]},
                    "declaration": {**operation_draft_prefix_copy_binding(declare_rtpc_prefix),
                        "append": ["--object-handle", "<bound-owner>", "--field-handle", "<RTPC-property-Field-Handle>",
                            "--new-control-input-kind", "<selected-Modulator-Type-Handle>", "--new-control-input-name", "<requested-name>",
                            "[--new-control-input-notes <requested-input-notes>]", "[--new-control-input-field-value <class-Field-Handle> <typed-value>]...",
                            "--point", "<x>", "<y>", "<shape>", "[--point <x> <y> <shape>]..."]},
                },
            }
            if session.declarations:
                return {
                    **shared,
                    "required_next_phase": "check_complete_business_declaration",
                    "check": {
                        **operation_draft_prefix_copy_binding(check),
                        "append": [],
                    },
                }
            if not bound_fields:
                discovery = {
                    **operation_draft_prefix_copy_binding(field_discover_prefix),
                    "append": [
                        "--object-handle",
                        "<bound-rtpc-owner-handle>",
                        "--meaning",
                        "<user-facing-rtpc-property-meaning>",
                    ],
                    "result": "copy_one_returned_property_candidate.handle",
                    "token_input": "forbidden",
                }
                return {
                    **shared,
                    "required_next_phase": "discover_rtpc_property_for_bound_object",
                    "field_discovery": discovery,
                }
            if len(bound_objects) < 2:
                return {
                    **shared,
                    "required_next_phase": "bind_rtpc_control_input",
                    "object_binding": {
                        **object_binding,
                        "use_only_for": ["control_input"],
                    },
                }
            return {
                **shared,
                "required_next_phase": "declare_complete_rtpc_curve",
                "declaration": {
                    **operation_draft_prefix_copy_binding(declare_rtpc_prefix),
                    "append": [
                        "--object-handle",
                        "<bound-rtpc-owner-handle>",
                        "--field-handle",
                        "<selected-property-handle>",
                        "--control-input-handle",
                        "<bound-control-input-handle>",
                        "--point",
                        "<x>",
                        "<y>",
                        "<Wwise-shape>",
                        "[--point <x> <y> <Wwise-shape>]...",
                        "[--mode add-only|add-or-update]",
                        "[--notes <exact-user-notes>]",
                    ],
                    "submit_once": True,
                },
            }
        if session.declarations:
            return {
                "contract": "waapi-skill.business-draft-next-action/v1",
                "required_next_phase": "check_complete_business_declaration",
                "business_contract": business_contract,
                "check": {
                    **operation_draft_prefix_copy_binding(check),
                    "append": [],
                },
                "forbidden_inputs": forbidden_inputs,
                "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
                "then_read_next_response": True,
                "precompute_or_increment_revision": False,
            }
        handle_state = session.handles.as_dict()
        bound_objects = handle_state["objects"]
        bound_fields = handle_state["fields"]
        field_discovery = {
            **operation_draft_prefix_copy_binding(field_discover_prefix),
            "append": [
                "--object-handle",
                "<bound-target-object-handle>",
                "--meaning",
                "<user-facing-field-meaning>",
                "[--platform <exact-user-requested-platform>]",
            ],
            "result": "copy_one_returned_field_candidate.handle",
            "token_input": "forbidden",
            "refine_only_when": "returned_candidates_do_not_identify_user_intent",
        }
        declaration_prefix = {
            **operation_draft_prefix_copy_binding(
                declare_field_change_prefix
            ),
            "submit_once": True,
        }
        shared = {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "responsibility_split": {
                "agent": "natural_language_to_closed_high_level_business_facts",
                "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
            },
            "business_contract": business_contract,
            "forbidden_inputs": [
                *forbidden_inputs,
                "property_token",
                "reference_token",
                "field_scope",
                "field_wire_type",
            ],
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
        if not bound_fields:
            return {
                **shared,
                "required_next_phase": "discover_field_for_bound_object",
                "field_discovery": field_discovery,
            }
        if record.operation == "object.setReference" and len(bound_objects) < 2:
            clear_declaration = {
                **declaration_prefix,
                "append": [
                    "--object-handle",
                    "<bound-source-object-handle>",
                    "--field-handle",
                    "<selected-field-handle>",
                    "--clear-reference",
                ],
            }
            return {
                **shared,
                "required_next_phase": "choose_clear_or_bind_reference_target",
                "decision": {
                    "clear": clear_declaration,
                    "set_target": "bind_the_exact_reference_target_then_read_next_response",
                },
                "object_binding": {
                    **object_binding,
                    "use_only_for": ["reference_target"],
                },
            }
        if record.operation == "object.setProperty":
            declaration_append = [
                "--object-handle",
                "<bound-source-object-handle>",
                "--field-handle",
                "<selected-field-handle>",
                "--business-value",
                "<user-requested-business-value>",
            ]
        elif record.operation == "object.setReference":
            declaration_append = [
                "--object-handle",
                "<bound-source-object-handle>",
                "--field-handle",
                "<selected-field-handle>",
                "--target-handle",
                "<bound-reference-target-handle>",
            ]
        else:
            declaration_append = [
                "--object-handle",
                "<bound-source-object-handle>",
                "--field-handle",
                "<selected-field-handle>",
                "--link-state",
                "<linked-or-unlinked>",
            ]
        return {
            **shared,
            "required_next_phase": "declare_complete_field_change",
            "declaration": {
                **declaration_prefix,
                "append": declaration_append,
            },
        }
    if adapter.family == "audio-import":
        dependency_closure = {
            "scope": "all_remaining_user_requested_rows_not_only_the_next_chunk",
            "bind_before_append": [
                "existing_row_target_or_new_row_parent",
                "output_bus_or_custom_reference",
                "event_parent_for_every_row_requesting_an_event",
            ],
            "never_bind": [
                "switch_group",
                "switch_value",
                "preservation_only_object",
            ],
            "literal_transport": {
                "switch_value": (
                    "copy_the_exact_user_value_into_--switch-value; "
                    "never_call_draft-bind-object_for_it"
                ),
            },
            "event_row": (
                "include_--event_in_that_rows_same_chunk; omission_is_not_deferred"
            ),
            "append_gate": (
                "every_handle_needed_by_the_next_chunk_is_already_bound"
            ),
        }
        audio_object_binding = {
            **object_binding,
            "use_only_for": [
                "existing_import_row_target",
                "new_import_row_parent",
                "output_bus_reference",
                "new_event_parent",
                "custom_reference_value",
            ],
            "forbidden_for": [
                "switch_group",
                "switch_value",
                "preservation_only_object",
            ],
        }
        return {
            "contract": "waapi-skill.business-draft-next-action/v1",
            "required_next_phase": (
                "bind_all_prompt_visible_handle_dependencies_before_any_import_"
                "chunk_then_append_bounded_complete_rows"
            ),
            "object_binding": audio_object_binding,
            "field_discovery": {
                "object_scope": {
                    **operation_draft_prefix_copy_binding(field_discover_prefix),
                    "append": [
                        "--object-handle",
                        "<bound-object-handle>",
                        "--meaning",
                        "<user-facing-field-meaning>",
                    ],
                },
                "new_object_scope": {
                    **operation_draft_prefix_copy_binding(field_discover_prefix),
                    "append": [
                        "--semantic-kind",
                        "<declared-semantic-kind>",
                        "--meaning",
                        "<user-facing-field-meaning>",
                    ],
                },
                "use_only_for": "custom_property_or_reference_field_values",
            },
            "target_form_mode": {
                "all_new_rows": "Gateway derives create",
                "one_or_more_existing_rows": "Gateway derives reimport",
                "explicit_replace_request": (
                    "use explicit_batch_overrides --mode replace"
                ),
                "use_existing_is_not_a_batch_override": True,
            },
            "explicit_batch_overrides": {
                **operation_draft_prefix_copy_binding(configure_prefix),
                "append": [
                    "[--mode replace] only_for_explicit_replace_existing",
                    "[--add-to-source-control|--no-add-to-source-control]",
                    "[--check-out-from-source-control|--no-check-out-from-source-control]",
                    "[--default <stable-field> <business-value>]...",
                    "[--default-field-value <bound-field-handle> <business-value>]...",
                ],
                "use_only_when": (
                    "the_user_explicitly_requests_replace_existing_media_source_"
                    "control_behavior_or_one_global_default"
                ),
            },
            "declare_import_batch": {
                **operation_draft_prefix_copy_binding(
                    declare_import_batch_prefix
                ),
                "derived_batch_facts": {
                    "declaration_count": "Gateway_counts_the_closed_row_set",
                    "switch_assignment_count": (
                        "Gateway_counts_rows_with_switch_assignment"
                    ),
                    "caller_supplied_counts": "forbidden",
                },
                "row_order": {
                    "grouped": [
                        "--row-order",
                        "<declaration-id-1>",
                        "[<declaration-id-2>...]",
                    ],
                    "repeated": [
                        "--row-order",
                        "<one-declaration-id>",
                        "repeat_the_option_for_each_remaining_row",
                    ],
                    "rule": (
                        "both_forms_are_equivalent; preserve_exact_import_order; "
                        "supply_one_to_six_ids"
                    ),
                },
                "row_forms": {
                    "new": [
                        "--new-row",
                        "<id>",
                        "<bound-parent-handle-or-earlier-parent-id>",
                        "<name>",
                        "<semantic-kind>",
                    ],
                    "existing": [
                        "--existing-row",
                        "<id>",
                        "<bound-existing-object-handle>",
                    ],
                },
                "row_fields": {
                    "stable": [
                        "--field",
                        "<id>",
                        "<stable-field-except-switch_value>",
                        "<business-value>",
                    ],
                    "custom": [
                        "--field-value",
                        "<id>",
                        "<bound-field-handle>",
                        "<business-value>",
                    ],
                    "switch_assignment": [
                        "--switch-value",
                        "<id>",
                        "<exact-user-requested-switch-value>",
                    ],
                    "event": [
                        "--event",
                        "<id>",
                        "<bound-event-parent-handle>",
                        "<event-name>",
                        "<Play|Stop|Pause|Resume|Break|Seek>",
                    ],
                },
                "switch_assignment_ownership": {
                    "attach_to": (
                        "the_exact_declaration_assigned_as_the_Switch_Container_child"
                    ),
                    "container_with_media_children": (
                        "put_switch_value_on_the_container_row_only_not_its_"
                        "descendant_Sound_rows"
                    ),
                    "sound_row_exception": (
                        "only_when_the_user_explicitly_assigns_that_Sound_directly"
                    ),
                },
                "media_source": {
                    "directory": [
                        "--media-directory",
                        "<one-absolute-source-directory>",
                    ],
                    "file": [
                        "--media-file",
                        "<id>",
                        "<one-file-name-without-separators>",
                    ],
                    "rule": (
                        "when two or more requested media files share a directory, "
                        "copy that directory once and submit one leaf file name per row; "
                        "later chunks may omit the directory only while every prior "
                        "media row in this Draft has that same sole directory"
                    ),
                },
                "rows_per_command": {
                    "minimum": 1,
                    "maximum": AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS,
                },
                "row_completeness": (
                    "each_row_must_include_every_known_requested_field_"
                    "switch_assignment_and_event_in_the_same_command; partial_"
                    "rows_are_forbidden; media_bearing_rows_include_their_media; "
                    "structure_only_rows_omit_media_and_language"
                ),
                "row_requirements": business_contract["row_requirements"],
                "dependency_closure": dependency_closure,
                "repeat_with_next_response_revision": True,
                "check_only_after": (
                    "every_user_requested_row_has_been_appended"
                ),
            },
            "forbidden_inputs": forbidden_inputs,
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            "then_read_next_response": True,
            "precompute_or_increment_revision": False,
        }
    return {
        "contract": "waapi-skill.business-draft-next-action/v1",
        "required_next_phase": (
            "bind_only_handle_typed_business_objects_then_configure_and_declare"
            if session is None
            else "complete_business_declarations_then_check"
        ),
        "responsibility_split": {
            "agent": "natural_language_to_closed_high_level_business_facts",
            "gateway": "business_facts_to_exact_waapi_request_and_execution_plan",
        },
        "business_contract": business_contract,
        "object_binding": object_binding,
        "field_discovery": {
            "object_scope": {
                **operation_draft_prefix_copy_binding(field_discover_prefix),
                "append": [
                    "--object-handle",
                    "<bound-object-handle>",
                    "--meaning",
                    "<user-facing-field-meaning>",
                ],
            },
            "new_object_scope": {
                **operation_draft_prefix_copy_binding(field_discover_prefix),
                "append": [
                    "--semantic-kind",
                    "<declared-semantic-kind>",
                    "--meaning",
                    "<user-facing-field-meaning>",
                ],
            },
            "result": "choose_one_returned_candidate_handle_and_business_value",
            "use_only_for": "custom_property_or_reference_field_values",
        },
        "binding_decision": {
            "bound_object_handle_fields": [
                "output_bus",
                "event_parent",
                "dialogue_event_parent",
                "custom_reference_value",
            ],
            "literal_never_bind": [
                "audio_source_notes",
                "inline_wav",
                "language",
                "loop",
                "max_instances",
                "media_file",
                "notes",
                "originals_subfolder",
                "ignore_parent_instance_limit",
                "switch_value",
                "volume_db",
            ],
            "rule": "bind_only_when_the_disclosed_value_type_requires_a_handle",
        },
        "configure": {
            **operation_draft_prefix_copy_binding(configure_prefix),
            "append": [
                "[--mode replace] only_for_explicit_replacement; "
                "create_and_reimport_derive_from_target_form",
                "[--add-to-source-control|--no-add-to-source-control]",
                "[--check-out-from-source-control|--no-check-out-from-source-control]",
            ],
        },
        "explicit_global_defaults": {
            **operation_draft_prefix_copy_binding(configure_prefix),
            "append": [
                "[--default <stable-field> <business-value>]...",
                "[--default-field-value <bound-field-handle> <business-value>]...",
            ],
            "use_only_when": (
                "user_explicitly_requests_a_Wwise_global_batch_default"
            ),
            "scope": "every_declaration_in_the_batch_after_expansion",
            "reference_default_rule": (
                "copy_one_bound_object_handle_never_a_path_or_name"
            ),
            "default_use_rule": (
                "use_only_when_the_user_explicitly_requests_one_value_for_every_"
                "declaration_and_the_field_is_valid_for_every_target_kind; otherwise_"
                "put_the_field_on_each_applicable_declaration"
            ),
        },
        "declare_new": {
            **operation_draft_prefix_copy_binding(declare_new_prefix),
            "append": [
                "--declaration-id",
                "<task-local-id>",
                "--parent-handle",
                "<bound-or-planned-object-handle>",
                "--name",
                "<child-name>",
                "--kind",
                "<semantic-kind>",
                "--switch-value <exact-user-requested-switch-value> "
                "required_when_user_requests_this_declaration_be_assigned_to_a_"
                "switch_value; omission_is_incomplete",
                "[--field <stable-field-except-switch_value> <business-value>]...",
                "[--field-value <bound-field-handle> <business-value>]...",
            ],
            "task_local_id": "bounded_unique_not_business_data",
            "known_user_fields": "complete_on_first_submission",
            "conditional_required_user_fields": {
                "switch_assignment": {
                    "argument": "--switch-value",
                    "value": "exact_user_requested_switch_value",
                    "required_when": (
                        "user_requests_this_declaration_be_assigned_to_a_switch_value"
                    ),
                    "omission": "incomplete_declaration",
                }
            },
        },
        "declare_existing": {
            **operation_draft_prefix_copy_binding(declare_existing_prefix),
            "append": [
                "--declaration-id",
                "<task-local-id>",
                "--object-handle",
                "<bound-object-handle>",
                "--switch-value <exact-user-requested-switch-value> "
                "required_when_user_requests_this_declaration_be_assigned_to_a_"
                "switch_value; omission_is_incomplete",
                "[--field <stable-field-except-switch_value> <business-value>]...",
                "[--field-value <bound-field-handle> <business-value>]...",
            ],
            "task_local_id": "bounded_unique_not_business_data",
            "known_user_fields": "complete_on_first_submission",
            "conditional_required_user_fields": {
                "switch_assignment": {
                    "argument": "--switch-value",
                    "value": "exact_user_requested_switch_value",
                    "required_when": (
                        "user_requests_this_declaration_be_assigned_to_a_switch_value"
                    ),
                    "omission": "incomplete_declaration",
                }
            },
        },
        "revise": {
            **operation_draft_prefix_copy_binding(revise_prefix),
            "append": [
                "--declaration-id",
                "<existing-task-local-id>",
                "[--switch-value <corrected-exact-user-requested-switch-value>]",
                "[--field <stable-field-except-switch_value> <corrected-business-value>]...",
                "[--field-value <bound-field-handle> <corrected-business-value>]...",
            ],
            "use_only_for": "correction_or_late_discovered_fact",
        },
        "remove": {
            **operation_draft_prefix_copy_binding(remove_prefix),
        },
        "completion_candidate": {
            "condition": "all_user_requested_business_declarations_are_complete",
            **operation_draft_exact_copy_binding(check),
            "is_next_command_when_condition_true": bool(
                session is not None and session.declarations
            ),
        },
        "forbidden_inputs": forbidden_inputs,
        "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        "then_read_next_response": True,
        "precompute_or_increment_revision": False,
    }


def _operation_draft_node_batch_continuation(
    actions: Sequence[Mapping[str, Any]],
    *,
    operation: str,
    version: str,
) -> dict[str, Any] | None:
    """Resume the disclosed child after one atomic parent-plus-node batch."""

    if len(actions) < 2:
        return None
    parent_fact = actions[0]
    response_handle = parent_fact.get("value")
    if (
        parent_fact.get("action") != "add_typed_fact"
        or parent_fact.get("fact_action") not in {"append", "map-put", "set"}
        or not isinstance(response_handle, str)
        or not response_handle.startswith("trm1-")
    ):
        return None
    reachable_handles = {response_handle}
    for row in actions[1:]:
        if (
            row.get("action") != "add_typed_fact"
            or row.get("field_handle") not in reachable_handles
        ):
            return None
        nested_handle = row.get("value")
        if (
            row.get("fact_action") in {"append", "map-put", "set"}
            and isinstance(nested_handle, str)
            and nested_handle.startswith("trm1-")
        ):
            reachable_handles.add(nested_handle)
    return {
        "source": "most_recent_typed_container_handle_response",
        "response_was_complete_not_truncated": True,
        "current_handle": response_handle,
        "completed_fact_action": "batch",
        "next_rule": (
            "resume_previous_container_response_after_current_node_fact_batch"
        ),
        "stop_cancel_or_claim_truncation_before_current_root_is_complete": (
            "invalid"
        ),
        "resume_previous_container_response": (
            _operation_draft_resume_previous_container_payload(
                response_handle=response_handle,
                completed_candidate="current_node_fact_batch",
                operation=operation,
                version=version,
                actions=actions,
            )
        ),
    }


def _operation_draft_root_array_next_item_disclosure(
    *,
    operation: str,
    version: str,
    actions: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Carry the exact next direct-root array command across child receipts."""

    if not actions:
        return None
    parent_fact = actions[0]
    candidate_handles = {
        value
        for value in (parent_fact.get("field_handle"), parent_fact.get("value"))
        if isinstance(value, str) and value.startswith("trm1-")
    }
    if not candidate_handles:
        return None
    contract = draft_operation_request_contract(operation, version)
    for field in contract.fields:
        if field.parent_handle is not None or field.shape != "array":
            continue
        for index in range(MAX_TYPED_ARRAY_ITEMS):
            matched = False
            for shape in ("object", "array"):
                choices = dynamic_array_item_choices(
                    contract,
                    array_handle=field.handle,
                    index=index,
                    shape=shape,
                )
                if len(choices) != 1:
                    continue
                current_handle = dynamic_array_item_handle(
                    contract,
                    array_handle=field.handle,
                    index=index,
                    shape=shape,
                )
                if current_handle in candidate_handles:
                    matched = True
                    break
            if not matched:
                continue
            next_index = index + 1
            if next_index >= MAX_TYPED_ARRAY_ITEMS:
                return None
            copy_command_by_shape: dict[str, str] = {}
            for shape in ("object", "array"):
                choices = dynamic_array_item_choices(
                    contract,
                    array_handle=field.handle,
                    index=next_index,
                    shape=shape,
                )
                if len(choices) != 1:
                    continue
                copy_command_by_shape[shape] = gateway_copy.operation_draft_copy_command(
                    [
                        "python",
                        gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
                        "gateway.py",
                        "request-array-item",
                        operation,
                        "--schema-digest",
                        contract.schema_digest,
                        "--array-handle",
                        field.handle,
                        "--index",
                        str(next_index),
                        "--shape",
                        shape,
                    ]
                )
            if not copy_command_by_shape:
                return None
            return {
                "condition": "current_business_request_contains_next_complex_item",
                "business_cardinality_authority": "current_business_request",
                "index": next_index,
                "copy_command_by_shape": copy_command_by_shape,
            }
    return None


def _operation_draft_current_item_business_sibling(
    *,
    operation: str,
    version: str,
    actions: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Reissue the exact schema sibling after one connected branch subtree."""

    if not actions:
        return None
    parent_fact = actions[0]
    candidate_handles = {
        value
        for value in (parent_fact.get("field_handle"), parent_fact.get("value"))
        if isinstance(value, str) and value.startswith("trm1-")
    }
    if not candidate_handles:
        return None
    contract = draft_operation_request_contract(operation, version)
    for field in contract.fields:
        if field.parent_handle is not None or field.shape != "array":
            continue
        for index in range(MAX_TYPED_ARRAY_ITEMS):
            for item_shape in ("object", "array"):
                choices = dynamic_array_item_choices(
                    contract,
                    array_handle=field.handle,
                    index=index,
                    shape=item_shape,
                )
                if len(choices) != 1:
                    continue
                item_handle = dynamic_array_item_handle(
                    contract,
                    array_handle=field.handle,
                    index=index,
                    shape=item_shape,
                )
                if item_handle not in candidate_handles:
                    continue
                item_disclosure = dynamic_container_disclosure(
                    contract,
                    parent_handle=field.handle,
                    key=str(index),
                    shape=item_shape,
                    child_handle=item_handle,
                )
                item_schema = item_disclosure.get("schema_lineage")
                if not isinstance(item_schema, Mapping):
                    return None
                item_lineage_token = typed_schema_lineage_token(
                    contract,
                    child_handle=item_handle,
                    parent_token=None,
                    parent_handle=field.handle,
                    key=str(index),
                    shape=item_shape,
                    choice_handle=None,
                )
                for branch in actions[1:]:
                    branch_key = branch.get("key")
                    branch_choice = branch.get("value")
                    if (
                        branch.get("action") != "add_typed_fact"
                        or branch.get("fact_action") != "choose-dynamic"
                        or branch.get("field_handle") != item_handle
                        or not isinstance(branch_key, str)
                        or not isinstance(branch_choice, str)
                    ):
                        continue
                    children = tuple(
                        row
                        for row in actions[1:]
                        if row.get("action") == "add_typed_fact"
                        and row.get("fact_action") == "map-put"
                        and row.get("field_handle") == item_handle
                        and row.get("key") == branch_key
                        and row.get("value_type") in {"object", "array"}
                        and isinstance(row.get("value"), str)
                    )
                    if len(children) != 1:
                        return None
                    child = children[0]
                    child_shape = str(child["value_type"])
                    child_handle = str(child["value"])
                    choice_rows = dynamic_map_container_choices(
                        contract,
                        map_handle=item_handle,
                        key=branch_key,
                        shape=child_shape,
                        parent_schema=item_schema,
                        parent_section=field.section,
                    )
                    if not any(
                        choice_handle == branch_choice
                        for choice_handle, _choice_index, _variant in choice_rows
                    ):
                        return None
                    expected_child_handle = dynamic_map_entry_handle(
                        contract,
                        map_handle=item_handle,
                        key=branch_key,
                        shape=child_shape,
                        choice_handle=branch_choice,
                        parent_schema=item_schema,
                        parent_section=field.section,
                    )
                    if child_handle != expected_child_handle:
                        return None
                    child_lineage_token = typed_schema_lineage_token(
                        contract,
                        child_handle=child_handle,
                        parent_token=item_lineage_token,
                        parent_handle=item_handle,
                        key=branch_key,
                        shape=child_shape,
                        choice_handle=branch_choice,
                    )
                    try:
                        business_pointer = typed_schema_lineage_business_pointer(
                            contract,
                            child_handle=child_handle,
                            token=child_lineage_token,
                        )
                    except TypedRequestError:
                        return None
                    sibling = _next_map_sibling_disclosure(
                        argparse.Namespace(
                            command="request-map-container",
                            parent_schema_token=item_lineage_token,
                            key=branch_key,
                            shape=child_shape,
                            map_handle=item_handle,
                            api=operation,
                        ),
                        contract=contract,
                        parent_schema=item_schema,
                        parent_section=field.section,
                        current_business_value_pointer=business_pointer,
                    )
                    projected = _dynamic_disclosure_copy_commands(sibling)
                    transition = projected.get("business_sibling_transition")
                    return dict(transition) if isinstance(transition, Mapping) else None
                return None
    return None


def _operation_draft_resume_previous_container_payload(
    *,
    response_handle: str,
    completed_candidate: str,
    operation: str,
    version: str,
    actions: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "contract": "waapi-skill.typed-container-handle/v1",
        "response_handle": response_handle,
        "completed_candidate": completed_candidate,
        "decision_pointer": "/continuation/next_command_decision/evaluate_in_order",
        "selection": "first_remaining_business_present_candidate_in_order",
        "continue_in_same_turn": True,
        "after_exhausted": "resume_ancestor_response_stack",
        "ancestor_resume_gate": (
            "current_response_and_all_descendant_business_candidates_exhausted"
        ),
        "ancestor_next_item_source": "next_item_disclosure.copy_command_by_shape",
        "retype_schema_digest": "invalid",
    }
    business_sibling = _operation_draft_current_item_business_sibling(
        operation=operation,
        version=version,
        actions=actions,
    )
    if business_sibling is not None:
        payload["decision_pointer"] = "/business_sibling_transition"
        payload["selection"] = "business_present_sibling_before_ancestor_item"
        payload["business_sibling_transition"] = business_sibling
    disclosure = _operation_draft_root_array_next_item_disclosure(
        operation=operation,
        version=version,
        actions=actions,
    )
    if disclosure is not None:
        payload["ancestor_next_item_source"] = (
            "ancestor_next_item_disclosure.copy_command_by_shape"
        )
        payload["ancestor_next_item_disclosure"] = disclosure
    return payload


def _operation_draft_compact_action_projection(
    *,
    actions: Sequence[Mapping[str, Any]],
    prior_record: OperationDraftRecord,
    record: OperationDraftRecord,
    current_facts: list[Any],
) -> dict[str, Any]:
    if (
        prior_record.composition is None
        or record.composition is None
        or prior_record.operation != record.operation
        or prior_record.version != record.version
    ):
        raise GatewayInputError(
            "Compact Draft action projection requires one bound Composer transition."
        )
    prior_facts = composition_projection(
        prior_record.operation,
        prior_record.version,
        prior_record.composition,
    )["current_facts"]
    prior_handles = _operation_draft_projection_handles(prior_facts)
    current_handles = _operation_draft_projection_handles(current_facts)
    if not actions:
        raise GatewayInputError("Compact Draft action result lacks its action batch.")
    action = actions[-1]
    action_name = action.get("action")
    if not isinstance(action_name, str) or not action_name:
        raise GatewayInputError("Compact Draft action result lacks its action name.")
    affected_handles = sorted(
        {
            value
            for row in actions
            for key, value in row.items()
            if key.endswith("_handle") and isinstance(value, str)
        }
    )
    action_result: dict[str, Any] = {
        "contract": "waapi-skill.operation-draft-action-result/v1",
        "action": action_name,
        "created_handles": [
            handle
            for handle in _operation_draft_projection_handles_in_order(current_facts)
            if handle not in prior_handles
        ],
        "affected_handles": affected_handles,
    }
    fact_action = action.get("fact_action")
    field_handle = action.get("field_handle")
    value = action.get("value")
    key = action.get("key")
    dynamic_field = (
        field_handle
        if isinstance(field_handle, str) and field_handle.startswith("trm1-")
        else None
    )
    dynamic_value = (
        value
        if isinstance(value, str) and value.startswith("trm1-")
        else None
    )
    if fact_action in {"append", "set", "map-put", "choose-dynamic"} and (
        dynamic_field is not None or dynamic_value is not None
    ):
        continuation: dict[str, Any] = {
            "source": "most_recent_typed_container_handle_response",
            "response_was_complete_not_truncated": True,
            "current_handle": dynamic_field or dynamic_value,
            "completed_fact_action": fact_action,
            "next_rule": (
                "map_put_the_same_key_from_its_disclosed_choice"
                if fact_action == "choose-dynamic"
                else (
                    "continue_with_child_contract_facts_for_the_appended_value"
                    if fact_action == "append" and dynamic_value is not None
                    else (
                        "continue_with_the_next_business_present_child_contract_"
                        "fact_in_queue_index_order"
                    )
                )
            ),
            "stop_cancel_or_claim_truncation_before_current_root_is_complete": (
                "invalid"
            ),
        }
        if isinstance(key, str):
            continuation["current_key"] = key
        if fact_action == "map-put" and dynamic_value is not None:
            continuation["next_rule"] = (
                "resume_previous_container_response_after_deferred_fact_queue"
            )
            continuation["resume_previous_container_response"] = (
                _operation_draft_resume_previous_container_payload(
                    response_handle=dynamic_value,
                    completed_candidate="deferred_fact_queue",
                    operation=record.operation,
                    version=record.version,
                    actions=actions,
                )
            )
        action_result["construction_continuation"] = continuation
    if action.get("fact_action") == "choose" and isinstance(
        action.get("value"), str
    ):
        field_payloads = draft_operation_request_contract(
            record.operation, record.version
        ).gateway_field_payloads()
        selected_handle = action["value"]
        selected = next(
            (
                field
                for field in field_payloads
                if field.get("handle") == selected_handle
            ),
            None,
        )
        constants = (
            selected.get("branch_choice_constants")
            if isinstance(selected, Mapping)
            else None
        )
        if isinstance(constants, Mapping) and constants:
            required_followups: list[dict[str, Any]] = []
            for field in field_payloads:
                name = field.get("name")
                if (
                    field.get("parent_handle") != selected_handle
                    or not isinstance(name, str)
                    or name not in constants
                ):
                    continue
                value = constants[name]
                if isinstance(value, bool):
                    value_type, value_text = "boolean", "true" if value else "false"
                elif isinstance(value, int):
                    value_type, value_text = "integer", str(value)
                elif isinstance(value, float) and math.isfinite(value):
                    value_type, value_text = (
                        "number",
                        json.dumps(value, ensure_ascii=False, allow_nan=False),
                    )
                elif isinstance(value, str):
                    value_type, value_text = "string", value
                else:
                    raise GatewayInputError(
                        "Selected branch constant has an unsupported typed value."
                    )
                required_followups.append(
                    {
                        "reason": "selected_branch_constant",
                        "typed_fact_arguments": [
                            "--action",
                            "add_typed_fact",
                            "--fact-action",
                            "set",
                            "--field-handle",
                            field["handle"],
                            "--value-type",
                            value_type,
                            "--fact-value",
                            value_text,
                        ],
                    }
                )
            if required_followups:
                action_result["required_followup_facts"] = required_followups
    return {
        "current_facts_summary": _operation_draft_facts_summary(current_facts),
        "action_result": action_result,
    }


def operation_draft_payload(
    command: str,
    record: OperationDraftRecord,
    *,
    offline: bool = True,
    state_dir: str | Path | None = None,
    compact_actions: Sequence[Mapping[str, Any]] | None = None,
    prior_record: OperationDraftRecord | None = None,
    task_authority: str | None = None,
) -> dict[str, Any]:
    """Project bounded lifecycle facts without inventing adapter-owned fields."""

    if record.intent == "design" and record.check is not None:
        receipt = design_receipt(command, record.check["design_preview"], offline=offline)
        draft = {
            "draft_id": record.draft_id, "revision": record.revision, "intent": "design",
            "lifecycle_state": record.state.value, "check": {"status": "passed"},
        }
        if command == "draft-check" and (record.composition or {}).get("compound_parent"):
            draft["next_action_binding"] = _business_next_action_binding(
                record, task_authority=task_authority, state_dir=state_dir,
            )
        return {"draft": draft, **receipt}

    read_only_draft = (
        record.operation not in LAYOUT_MUTATION_URIS | MODEL_OPERATIONS
        and record.operation.startswith("ak.")
        and public_typed_contract(record.version, record.operation).effect == "read"
    )

    if record.composer_digest is not None and record.composition is not None:
        projection = composition_projection(
            record.operation,
            record.version,
            record.composition,
        )
        if record.state is not OperationDraftState.EDITABLE:
            projection["allowed_actions"] = []
            if record.state in {
                OperationDraftState.CANCELLED,
                OperationDraftState.EXPIRED,
            }:
                projection["missing_fields"] = []
                projection["missing_fields_status"] = "lifecycle_terminal"
        if record.check is None:
            projection["check"] = None
        else:
            projection["check"] = {
                "status": "passed",
                "checked_at": record.check["checked_at"],
                "source_revision": record.check["source_revision"],
                "request_digest": record.check["request_digest"],
            }
            if record.state is OperationDraftState.EDITABLE:
                projection["allowed_actions"] = [
                    action
                    for action in projection["allowed_actions"]
                    if action != "check"
                ]
                projection["allowed_actions"].extend(
                    ["check", "preview-from-draft"]
                )
            if command == "draft-check" and not operation_uses_business_declaration(
                record.operation,
                record.version,
            ):
                current_facts = projection.pop("current_facts")
                if not isinstance(current_facts, list):
                    raise GatewayInputError(
                        "Checked Draft projection requires bounded current facts."
                    )
                projection["current_facts_summary"] = (
                    _operation_draft_facts_summary(current_facts)
                )
                projection["response_integrity"] = {
                    "complete": True,
                    "truncated": False,
                    "projection": "checked_draft_receipt",
                    "compact_projection_is_not_truncation": True,
                    "draft_inspect_required_before_preview": False,
                }
                projection["construction_state"] = {
                    "draft_complete": True,
                    "preview_created": False,
                    "required_next_phase": "preview-from-draft",
                    "execute_returned_next_command_exactly": True,
                    "construction_boundary": (
                        operation_draft_construction_boundary(
                            read_only=read_only_draft
                        )
                    ),
                }
        if record.seal is None:
            projection["seal"] = None
        else:
            projection["seal"] = {
                "status": (
                    "sealed"
                    if record.state is OperationDraftState.SEALED
                    else "reserved"
                ),
                "source_revision": record.seal["source_revision"],
                "transaction_id": record.seal["transaction_id"],
                "artifact_hash": record.seal["artifact_hash"],
            }
        if compact_actions is not None:
            if command != "draft-apply" or prior_record is None:
                raise GatewayInputError(
                    "Compact Draft action projection is valid only for draft-apply."
                )
            current_facts = projection.pop("current_facts")
            if not isinstance(current_facts, list):
                raise GatewayInputError(
                    "Compact Draft action projection requires bounded current facts."
                )
            projection.update(
                _operation_draft_compact_action_projection(
                    actions=compact_actions,
                    prior_record=prior_record,
                    record=record,
                    current_facts=current_facts,
                )
            )
            if len(compact_actions) > 1:
                action_result = projection.get("action_result")
                if not isinstance(action_result, dict):
                    raise GatewayInputError(
                        "Compact Draft batch projection lacks its action result."
                    )
                action_result["last_action"] = action_result.pop("action")
                action_result["action"] = "batch"
                action_result["action_count"] = len(compact_actions)
                action_result["applied_atomically"] = True
                batch_continuation = _operation_draft_node_batch_continuation(
                    compact_actions,
                    operation=record.operation,
                    version=record.version,
                )
                if batch_continuation is None:
                    action_result.pop("construction_continuation", None)
                else:
                    action_result["construction_continuation"] = batch_continuation
            projection["schema_required_fields_status"] = projection.pop(
                "missing_fields_status"
            )
            projection["response_integrity"] = {
                "complete": True,
                "truncated": False,
                "projection": "action_delta_and_draft_receipt",
                "compact_projection_is_not_truncation": True,
                "construction_boundary": (
                    operation_draft_construction_boundary(
                        read_only=read_only_draft
                    )
                ),
            }
            projection = {
                key: projection[key]
                for key in (
                    "schema_required_fields_status",
                    "current_facts_summary",
                    "action_result",
                    "response_integrity",
                )
            }
    else:
        projection = {
            "current_facts": [],
            "missing_fields": [],
            "missing_fields_status": "no_operation_adapter",
            "allowed_actions": (
                ["inspect", "cancel"]
                if record.state is OperationDraftState.EDITABLE
                else []
            ),
        }
    projection = operation_draft_public_projection(projection)
    draft = {
        "contract": OPERATION_DRAFT_CONTRACT,
        "draft_id": record.draft_id,
        "lifecycle_state": record.state.value,
        "revision": record.revision,
        "binding": {
            "operation": record.operation,
            "version": record.version,
            "schema_digest": record.schema_digest,
        },
        **(
            {}
            if compact_actions is not None
            else {
                "created_at": record.created_at,
                "updated_at": record.updated_at,
                "expires_at": record.expires_at,
            }
        ),
        **projection,
    }
    if (
        record.state is OperationDraftState.EDITABLE
        and operation_uses_business_declaration(
            record.operation,
            record.version,
        )
    ):
        checked_business_preview = (
            command == "draft-check"
            and record.check is not None
            and record.composition.get("compound_parent") is None
        )
        next_action_binding = {} if checked_business_preview else _business_next_action_binding(
            record,
            task_authority=task_authority,
            state_dir=state_dir,
        )
        _add_field_browsing(next_action_binding)
        adapter = business_adapter(record.operation)
        audio_import_declaration_receipt = (
            record.operation == "audio.import"
            and command
            in {
                "draft-declare-import-batch",
                "draft-declare-new",
                "draft-declare-existing",
            }
        )
        compact_business_update = (
            record.check is None
            and not audio_import_declaration_receipt
            and (
                command
                in {
                    "draft-bind-object",
                    "draft-discover-fields",
                    "draft-discover-types",
                }
                or adapter.accepts_update_command(command)
                or command == "draft-declare-existing-batch"
            )
        )
        if compact_business_update:
            declared_object: dict[str, str] | None = None
            if command in {"draft-declare-new", "draft-declare-existing", "draft-declare-rtpc"}:
                declarations = draft.get("declarations")
                if isinstance(declarations, list) and declarations:
                    latest = declarations[-1]
                    if (
                        isinstance(latest, Mapping)
                        and isinstance(latest.get("declaration_id"), str)
                        and isinstance(latest.get("result_handle"), str)
                    ):
                        declared_object = {
                            "declaration_id": latest["declaration_id"],
                            "result_handle": latest["result_handle"],
                        }
            next_action_binding = {
                key: value
                for key, value in next_action_binding.items()
                if key
                not in {
                    "business_contract",
                    "responsibility_split",
                    "forbidden_inputs",
                }
            }
            next_action_binding = _compact_business_binding_continuation(
                next_action_binding
            )
            if (
                command in {
                    "draft-bind-object",
                    "draft-discover-fields",
                    "draft-declare-existing",
                    "draft-declare-existing-batch",
                }
                and record.operation == "object.set"
            ):
                next_action_binding = _compact_object_set_update_continuation(
                    next_action_binding,
                    command=command,
                    draft_id=record.draft_id,
                    task_authority=(
                        task_authority or "<task-authority-from-draft-start>"
                    ),
                )
            draft = {
                key: draft[key]
                for key in (
                    "contract",
                    "draft_id",
                    "lifecycle_state",
                    "revision",
                    "binding",
                    "business_revision",
                )
                if key in draft
            }
            if declared_object is not None:
                draft["declared_object"] = declared_object
            draft["response_integrity"] = {
                "complete": True,
                "truncated": False,
                "projection": (
                    "bound_object_and_copy_ready_continuation"
                    if command == "draft-bind-object"
                    else "business_update_and_copy_ready_continuation"
                ),
                "compact_projection_is_not_truncation": True,
            }
        if (
            record.operation == "audio.import"
            and record.check is None
            and command == "draft-declare-import-batch"
        ):
            declarations = draft.get("declarations")
            if not isinstance(declarations, list) or not declarations:
                raise GatewayInputError(
                    "Audio import batch receipt is unavailable."
                )
            check_argv = [
                "python",
                gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
                "gateway.py",
                "draft-check",
                record.draft_id,
                "--task-authority",
                task_authority or "<task-authority-from-draft-start>",
                "--expected-revision",
                str(record.revision),
            ]
            append_import_chunk = next_action_binding.get(
                "declare_import_batch"
            )
            if not isinstance(append_import_chunk, Mapping):
                raise GatewayInputError(
                    "Audio import chunk continuation is unavailable."
                )
            compact_append = _compact_business_binding_continuation(
                append_import_chunk
            )
            if not isinstance(compact_append, Mapping):  # pragma: no cover
                raise GatewayInputError(
                    "Audio import chunk continuation is malformed."
                )
            append_import_chunk = {
                key: compact_append[key]
                for key in (
                    "fixed_argv_prefix_copy",
                    "fixed_argv_prefix_copy_instruction",
                    "row_order",
                    "rows_per_command",
                    "row_completeness",
                    "row_requirements",
                    "dependency_closure",
                )
            }
            raw_object_binding = next_action_binding.get("object_binding")
            by_path_binding = (
                raw_object_binding.get("by_path_segments")
                if isinstance(raw_object_binding, Mapping)
                else None
            )
            if not isinstance(by_path_binding, Mapping):
                raise GatewayInputError(
                    "Audio import path binding continuation is unavailable."
                )
            compact_path_binding = _compact_business_binding_continuation(
                by_path_binding
            )
            if not isinstance(compact_path_binding, Mapping):  # pragma: no cover
                raise GatewayInputError(
                    "Audio import path binding continuation is malformed."
                )
            bind_additional_object = {
                key: compact_path_binding[key]
                for key in (
                    "fixed_argv_prefix_copy",
                    "fixed_argv_prefix_copy_instruction",
                    "append_repeated",
                )
            }
            next_action_binding = {
                "contract": "waapi-skill.business-draft-next-action/v1",
                "required_next_phase": (
                    "bind_all_remaining_user_requested_dependencies_before_append_"
                    "next_import_chunk_or_use_draft_next_command_when_complete"
                ),
                "bind_additional_object_by_path_segments": bind_additional_object,
                "append_import_chunk": append_import_chunk,
                "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
            }
            draft = {
                key: draft[key]
                for key in (
                    "contract",
                    "draft_id",
                    "lifecycle_state",
                    "revision",
                    "binding",
                )
                if key in draft
            }
            declaration_ids = [
                row.get("declaration_id")
                for row in declarations
                if isinstance(row, Mapping)
            ]
            if (
                len(declaration_ids) != len(declarations)
                or not all(isinstance(value, str) for value in declaration_ids)
            ):
                raise GatewayInputError(
                    "Audio import batch receipt has invalid declaration identities."
                )
            switch_assignment_count = sum(
                1
                for row in declarations
                if isinstance(row, Mapping)
                and isinstance(row.get("fields"), Mapping)
                and "switch_value" in row["fields"]
            )
            prior_declaration_count = 0
            if prior_record is not None and prior_record.composition is not None:
                prior_session = prior_record.composition.get(
                    "business_session"
                )
                if isinstance(prior_session, Mapping):
                    prior_declarations = prior_session.get("declarations")
                    if isinstance(prior_declarations, list):
                        prior_declaration_count = len(prior_declarations)
            chunk_declaration_count = len(declarations) - prior_declaration_count
            if not 1 <= chunk_declaration_count <= AUDIO_IMPORT_BUSINESS_BATCH_MAX_ROWS:
                raise GatewayInputError(
                    "Audio import chunk receipt has an invalid declaration count."
                )
            draft["batch_receipt"] = {
                "contract": (
                    "waapi-skill.business-declaration-batch-receipt/v1"
                ),
                "chunk_declaration_count": chunk_declaration_count,
                "cumulative_declaration_count": len(declarations),
                "switch_assignment_count": switch_assignment_count,
            }
            draft["response_integrity"] = {
                "complete": True,
                "truncated": False,
                "projection": "business_declaration_batch_receipt_and_check",
                "compact_projection_is_not_truncation": True,
            }
            draft["next_command"] = gateway_copy.transaction_next_command(
                "draft-check",
                check_argv[3:],
                state_dir=state_dir,
            )
        elif (
            record.operation == "audio.import"
            and record.check is None
            and command in {"draft-declare-new", "draft-declare-existing"}
        ):
            declarations = draft.get("declarations")
            if not isinstance(declarations, list) or not declarations:
                raise GatewayInputError(
                    "Audio import declaration receipt is unavailable."
                )
            check_argv = [
                "python",
                gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
                "gateway.py",
                "draft-check",
                record.draft_id,
                "--task-authority",
                task_authority or "<task-authority-from-draft-start>",
                "--expected-revision",
                str(record.revision),
            ]
            next_action_binding = {
                "contract": "waapi-skill.business-draft-next-action/v1",
                "required_next_phase": "check_complete_business_declaration",
                "check": {
                    **operation_draft_prefix_copy_binding(check_argv),
                    "append": [],
                },
                "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
                "then_read_next_response": True,
                "precompute_or_increment_revision": False,
            }
            draft = {
                key: draft[key]
                for key in (
                    "contract",
                    "draft_id",
                    "lifecycle_state",
                    "revision",
                    "binding",
                    "business_revision",
                )
                if key in draft
            }
            draft["declaration_receipt"] = declarations[-1]
            draft["declarations_summary"] = {
                "count": len(declarations),
                "canonical_sha256": canonical_sha256(declarations),
            }
            draft["response_integrity"] = {
                "complete": True,
                "truncated": False,
                "projection": "business_declaration_receipt_and_continuation",
                "compact_projection_is_not_truncation": True,
            }
        if checked_business_preview:
            draft["construction_state"] = {
                "draft_complete": True,
                "preview_created": False,
                "required_next_phase": "preview-from-draft",
                "sole_continuation_source": "/next_command",
            }
        else:
            draft["next_action_binding"] = next_action_binding
            draft["agent_control"] = {
                "terminal": False,
                "required_outcome_before_reply": "preview_or_structured_refusal",
                "next": "follow_next_action_binding",
                "reply_or_claim_preview_now": "invalid",
            }
        return {
            "contract": GATEWAY_RESULT_CONTRACT,
            "ok": True,
            "status": record.state.value,
            "command": command,
            "offline": offline,
            "draft": draft,
        }
    if record.state is OperationDraftState.EDITABLE:
        generic_typed_draft = record.operation.startswith("ak.") or (
            record.operation in DRAFT_TYPED_OPERATIONS
            and record.operation != "waapi.undoGroup"
        )
        next_action_binding: dict[str, Any] = {
            "contract": "waapi-skill.operation-draft-next-action/v1",
            "shell_tool_timeout_ms": GATEWAY_SHELL_TOOL_TIMEOUT_MS,
        }
        if (
            command == "draft-start"
            and compact_actions is None
            and record.check is None
            and not generic_typed_draft
        ):
            composer_input = operation_composer_input_contract(
                record.operation,
                record.version,
            )
            apply_contract = require_mapping(
                composer_input.get("apply"),
                "operation Composer apply contract",
            )
            action_argv = require_mapping(
                apply_contract.get("action_argv"),
                "operation Composer action argv",
            )
            allowed_actions = draft.get("allowed_actions")
            if not isinstance(allowed_actions, list):
                raise GatewayInputError(
                    "Editable operation Draft lacks its allowed actions."
                )
            allowed_action_argv = {
                action: list(action_argv[action])
                for action in allowed_actions
                if isinstance(action, str) and action in action_argv
            }
            if allowed_action_argv:
                next_action_binding["allowed_action_argv"] = allowed_action_argv
                next_action_binding["action_argv_discipline"] = {
                    "source": "allowed_action_argv[action-name]",
                    "copy_placeholder_positions_exactly": True,
                    "insert_type_only_where_template_contains_TYPE": True,
                }
            if (
                operation_uses_business_declaration(
                    record.operation,
                    record.version,
                )
                and business_adapter(
                    record.operation
                ).requires_wwise_path_discipline
            ):
                next_action_binding["wwise_path_discipline"] = {
                    "parent_source": "exact_user_supplied_business_path",
                    "append_descendant": (
                        "one_literal_backslash_before_each_child_name"
                    ),
                    "remove_or_normalize_existing_separators": "invalid",
                }
        if generic_typed_draft:
            typed_draft_contract = (
                request_contract(record.version, record.operation)
                if record.operation.startswith("ak.")
                else draft_operation_request_contract(
                    record.operation,
                    record.version,
                )
            )
            next_action_binding["typed_fact_batch_discipline"] = {
                "batch_size": "6 until fewer than 6 facts remain",
                "final_batch": (
                    "include every remaining complete action; never split"
                ),
                "top_level_facts_before_dynamic_disclosure": True,
                "branch_choice_requires_selected_branch_facts": True,
                "schema_candidates_without_business_values": "skip",
            }
            next_action_binding["selected_branch_fact_completion"] = {
                "choose_only": "invalid",
                "same_batch_before_next_top_level_fact": True,
                "path_selector_exact_sequence": [
                    "choose branch handle with the path choice handle",
                    "set selected path choice kind handle to string path",
                    "set selected path choice value handle to the exact business path",
                ],
                "exact_type_name_selector_exact_sequence": [
                    "choose branch handle with the exact-type-name choice handle",
                    "set selected choice kind handle to string exact-type-name",
                    "set selected choice type handle to the exact business object type",
                    "set selected choice name handle to the exact business object name",
                ],
                "copy_handles_from_operation_schema_exactly": True,
            }
            root_disclosures = _root_dynamic_disclosure_commands(
                typed_draft_contract
            )
            if root_disclosures["rows"]:
                next_action_binding["root_dynamic_disclosure_commands"] = (
                    root_disclosures
                )
            next_action_binding["next_phase_decision"] = {
                "business_presence_source": "current_user_business_request",
                "evaluate_in_order": [
                    {
                        "candidate": "remaining_top_level_fact_batch",
                        "condition": (
                            "unsubmitted_top_level_or_selected_branch_fact_is_present"
                        ),
                        "action": (
                            "use_fixed_argv_prefix_for_next_full_or_final_batch"
                        ),
                    },
                    {
                        "candidate": "dynamic_disclosure",
                        "condition": (
                            "no_remaining_top_level_or_selected_branch_fact"
                        ),
                    },
                ],
                "first_true_candidate_is_the_only_next_phase": True,
            }
        if generic_typed_draft:
            next_action_binding["prompt_fact_completion_guard"] = {
                "schema_optional_is_not_evidence_of_prompt_absence": True,
                "account_for_every_prompt_present_scalar_array_item_and_map_entry": True,
                "copy_boolean_values_exactly": True,
                "infer_or_replace_prompt_values": "invalid",
            }
        if compact_actions is None:
            next_action_binding.update(
                {
                    "draft_id": record.draft_id,
                    "expected_revision": record.revision,
                    "one_atomic_action_batch_only": True,
                    "minimum_actions": 1,
                    "maximum_actions": MAX_TYPED_ACTIONS_PER_APPLY,
                    "then_read_next_response": True,
                    "precompute_or_increment_revision": False,
                }
            )
            if (
                record.revision == 1
                and record.check is None
                and generic_typed_draft
            ):
                next_action_binding.update(
                    {
                        "required_next_phase": "typed_fact_batch",
                        "fact_order_source": (
                            "/operation-schema/composer/construction_order"
                            if not record.operation.startswith("ak.")
                            else "/request-schema/construction_order"
                        ),
                        "first_batch_rule": (
                            "submit the next 6 schema-ordered facts when "
                            "available; otherwise submit every remaining fact "
                            "before disclosure"
                        ),
                        "branch_choice_rule": (
                            "after choose, add required selected-branch "
                            "constant and prompt-value facts before the next "
                            "top-level fact"
                        ),
                        "dynamic_disclosure_before_first_fact": "invalid",
                    }
                )
        if record.check is not None:
            next_action_binding.update(
                {
                    "fixed_full_argv_template": [
                        "python",
                        gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
                        "gateway.py",
                        "preview-from-draft",
                        record.draft_id,
                        "--task-authority",
                        task_authority or "<task-authority-from-draft-start>",
                        "--expected-revision",
                        str(record.revision),
                        "--apply",
                    ],
                    "replace_only": (
                        []
                        if task_authority is not None
                        else ["<task-authority-from-draft-start>"]
                    ),
                }
            )
        else:
            draft_apply_prefix = [
                "python",
                gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
                "gateway.py",
                "draft-apply",
                record.draft_id,
                "--task-authority",
                task_authority or "<task-authority-from-draft-start>",
                "--expected-revision",
                str(record.revision),
                "--compact",
                "--facts",
            ]
            if compact_actions is None:
                next_action_binding.update(
                    operation_draft_prefix_copy_binding(draft_apply_prefix)
                )
            else:
                next_action_binding["fixed_argv_prefix"] = draft_apply_prefix
            next_action_binding.update(
                {
                    "append_every_next_complete_handle_ready_typed_action_until_limit_or_new_handle_dependency": [
                        "--action",
                        "<action-name>",
                        "<typed-fact-arguments>",
                    ],
                    "replace_only": [
                        "<action-name>",
                        "<typed-fact-arguments>",
                    ],
                }
            )
            if task_authority is None:
                next_action_binding["replace_only"].insert(
                    0, "<task-authority-from-draft-start>"
                )
        if compact_actions is None:
            next_action_binding["copy_all_other_values_exactly"] = True
        elif record.check is None:
            action_result = draft.get("action_result")
            construction_continuation = (
                action_result.get("construction_continuation")
                if isinstance(action_result, Mapping)
                else None
            )
            resume_previous = (
                construction_continuation.get(
                    "resume_previous_container_response"
                )
                if isinstance(construction_continuation, Mapping)
                else None
            )
            if isinstance(resume_previous, Mapping):
                for stale_key in (
                    "typed_fact_batch_discipline",
                    "selected_branch_fact_completion",
                    "root_dynamic_disclosure_commands",
                    "next_phase_decision",
                ):
                    next_action_binding.pop(stale_key, None)
                next_action_binding["resume_previous_container_response"] = dict(
                    resume_previous
                )
            if (
                compact_actions is not None
                and draft.get("schema_required_fields_status") == "complete"
            ):
                completion_argv = [
                    "python",
                    gateway_copy.GATEWAY_RUNNER_PATH.as_posix(),
                    "gateway.py",
                    "draft-check",
                    record.draft_id,
                    "--task-authority",
                    task_authority or "<task-authority-from-draft-start>",
                    "--expected-revision",
                    str(record.revision),
                ]
                completion_candidate = {
                    "condition": (
                        "all_current_business_request_facts_and_disclosures_submitted"
                    ),
                    "business_completion_check": {
                        "source": "current_user_business_request",
                        "schema_required_fields_complete_is_insufficient": True,
                        "all_user_present_optional_map_and_constant_facts_required": True,
                        "exact_values_and_object_types_required": True,
                    },
                    "is_next_command_when_condition_true": True,
                    "fixed_argv_prefix": completion_argv,
                    "copy_exactly": True,
                    "copy_instruction": {
                        "contract": (
                            OPERATION_DRAFT_COMMAND_COPY_INSTRUCTION_CONTRACT
                        ),
                        "source_field": "copy_command",
                        "action": "execute_verbatim_as_one_shell_tool_call",
                        "forbidden_transformations": [
                            "reconstruct",
                            "shorten",
                            "normalize",
                            "substitute_path_segments",
                            "select_another_field",
                        ],
                    },
                    "copy_command": gateway_copy.operation_draft_copy_command(
                        completion_argv
                    ),
                    "allowed_suffix_source": (
                        "request_schema_terminal_arguments_only"
                    ),
                    "draft_apply_action_check": "invalid",
                    "when_condition_false": (
                        "continue_with_one_atomic_typed_action_batch_or_dynamic_disclosure"
                    ),
                }
                if generic_typed_draft:
                    terminal_arguments = typed_draft_contract.as_gateway_payload().get(
                        "result_filter"
                    )
                    if isinstance(terminal_arguments, Mapping):
                        completion_candidate[
                            "request_schema_terminal_arguments"
                        ] = {
                            "source_pointer": "/request-schema/result_filter",
                            "append_before_execute": True,
                            "contract": dict(terminal_arguments),
                        }
                next_action_binding["completion_candidate"] = completion_candidate
            followups = (
                action_result.get("required_followup_facts")
                if isinstance(action_result, Mapping)
                else None
            )
            prefix = next_action_binding.get("fixed_argv_prefix")
            if isinstance(followups, list) and isinstance(prefix, list):
                for followup in followups:
                    arguments = (
                        followup.get("typed_fact_arguments")
                        if isinstance(followup, dict)
                        else None
                    )
                    if not isinstance(arguments, list):
                        continue
                    followup.update(
                        {
                            "is_next_command": True,
                            "literal_copy_policy": {
                                "copy_fixed_full_argv_exactly": True,
                                "business_value_substitution": "invalid",
                            },
                            "fixed_full_argv": [*prefix, *arguments],
                        }
                    )
        if compact_actions is not None and "completion_candidate" in next_action_binding:
            # A long generic composition can repeat several exact root
            # disclosure commands after every atomic fact batch.  Put the
            # terminal decision first so a caller that has finished every
            # business-present fact sees the complete draft-check command in
            # the bounded stdout prefix instead of mistaking the receipt for a
            # truncated continuation.
            contract_name = next_action_binding.pop("contract")
            completion_candidate = next_action_binding.pop(
                "completion_candidate"
            )
            next_action_binding = {
                "contract": contract_name,
                "completion_candidate": completion_candidate,
                **next_action_binding,
            }
        checked_compound_child = (
            command == "draft-check"
            and record.check is not None
            and record.composition is not None
            and record.composition.get("compound_parent") is not None
        )
        if (
            not (command == "draft-check" and record.check is not None)
            or checked_compound_child
        ):
            priority_keys = (
                "contract",
                "required_next_phase",
                "fixed_argv_prefix_copy",
                "fixed_argv_prefix_copy_instruction",
                "next_phase_decision",
            )
            next_action_binding = {
                **{
                    key: next_action_binding[key]
                    for key in priority_keys
                    if key in next_action_binding
                },
                **{
                    key: value
                    for key, value in next_action_binding.items()
                    if key not in priority_keys
                },
            }
            draft["next_action_binding"] = next_action_binding
        if command in {
            "draft-start",
            "draft-start-undo-child",
            "draft-apply",
        }:
            agent_control = {
                "terminal": False,
                "required_outcome_before_reply": (
                    "preview_or_structured_refusal"
                ),
                "next": "follow_next_action_binding",
                "reply_or_claim_preview_now": "invalid",
            }
            draft = {
                **{
                    key: draft[key]
                    for key in (
                        "contract",
                        "draft_id",
                        "lifecycle_state",
                        "revision",
                        "binding",
                    )
                },
                "agent_control": agent_control,
                **(
                    {"next_action_binding": draft["next_action_binding"]}
                    if "next_action_binding" in draft
                    else {}
                ),
                **{
                    key: value
                    for key, value in draft.items()
                    if key
                    not in {
                        "contract",
                        "draft_id",
                        "lifecycle_state",
                        "revision",
                        "binding",
                        "next_action_binding",
                    }
                },
            }
    if record.intent == "design":
        draft["intent"] = "design"
    return {
        "contract": GATEWAY_RESULT_CONTRACT,
        "ok": True,
        "status": record.state.value,
        "command": command,
        "offline": offline,
        "draft": draft,
    }


def transaction_project_guard_spec(
    request: Mapping[str, Any],
    *,
    version: str,
) -> tuple[str, str | None]:
    """Resolve the immutable project guard mode from the public API contract."""

    if request.get("operation") != "waapi.call":
        return PROJECT_GUARD_INVARIANT, None
    arguments = request.get("arguments")
    if not isinstance(arguments, Mapping):
        return PROJECT_GUARD_INVARIANT, None
    api = arguments.get("api")
    if not isinstance(api, str):
        return PROJECT_GUARD_INVARIANT, None
    capability = transaction_capability(version, api)
    mode = capability.execution_contract.get("project_guard_mode", PROJECT_GUARD_INVARIANT)
    if not isinstance(mode, str) or mode not in PROJECT_GUARD_MODES:
        raise GatewayInputError(
            f"Execution contract for {api!r} has unsupported project_guard_mode {mode!r}"
        )
    target_project_path: str | None = None
    if mode == PROJECT_GUARD_TRANSITION_TO_PATH:
        call_args = arguments.get("args")
        target_value = call_args.get("path") if isinstance(call_args, Mapping) else None
        if not isinstance(target_value, str) or not target_value.strip():
            raise GatewayInputError(
                f"Project transition {api!r} requires an explicit target WPROJ path"
            )
        target_project_path = target_value
    return mode, target_project_path


def transaction_post_execution_project_guard_policy(
    request: Mapping[str, Any],
    prepared: Mapping[str, Any],
    *,
    version: str,
) -> str:
    """Read the post-execution project policy sealed into the preview."""

    if request.get("operation") != "waapi.call":
        return POST_EXECUTION_PROJECT_GUARD_REVALIDATE
    arguments = require_mapping(request.get("arguments"), "waapi.call arguments")
    api = arguments.get("api")
    if not isinstance(api, str):
        raise GatewayInputError("waapi.call preview lacks an API URI")
    prepared_request = require_mapping(prepared.get("request"), "prepared request")
    if prepared_request != request:
        raise GatewayInputError(
            "Prepared request does not match the immutable transaction request"
        )
    dispatch_payload = require_mapping(prepared.get("dispatch"), "prepared dispatch")
    pre_state = require_mapping(prepared.get("pre_state"), "prepared pre-state")
    expected_args = dict(require_mapping(arguments.get("args", {}), "waapi.call args"))
    if api == "ak.wwise.core.blendContainer.addAssignment" and "blend_assignment" in pre_state:
        from wwise_waapi.blend_assignment import materialize_index
        plan = require_mapping(pre_state["blend_assignment"], "sealed Blend assignment plan")
        before = require_mapping(plan.get("before"), "sealed Blend assignment before state")
        assignments = before.get("assignments")
        if not isinstance(assignments, list):
            raise GatewayInputError("Blend index materialization requires its sealed assignment snapshot")
        expected_args = materialize_index(expected_args, len(assignments))
    expected_dispatch = {
        "uri": api,
        "args": expected_args,
        "options": dict(require_mapping(arguments.get("options", {}), "waapi.call options")),
    }
    if dispatch_payload != expected_dispatch:
        raise GatewayInputError(
            "Prepared dispatch does not match the immutable transaction request"
        )
    sealed_contract = require_mapping(
        pre_state.get("execution_contract"),
        "prepared execution contract",
    )
    if sealed_contract.get("version") != version or sealed_contract.get("uri") != api:
        raise GatewayInputError(
            "Prepared execution contract does not match the immutable versioned request"
        )
    policy = sealed_contract.get("post_execution_project_guard_policy")
    if not isinstance(policy, str) or policy not in POST_EXECUTION_PROJECT_GUARD_POLICIES:
        raise GatewayInputError(
            f"Execution contract for {api!r} has unsupported "
            f"post_execution_project_guard_policy {policy!r}"
        )
    current_contract = transaction_capability(version, api).execution_contract
    current_policy = current_contract.get("post_execution_project_guard_policy")
    if not isinstance(current_policy, str) or current_policy not in POST_EXECUTION_PROJECT_GUARD_POLICIES:
        raise GatewayInputError(
            f"Packaged execution contract for {api!r} lacks an explicit supported "
            "post-execution project-guard policy"
        )
    if policy != current_policy:
        raise GatewayInputError(
            f"Prepared execution contract for {api!r} no longer matches the packaged "
            "post-execution project-guard policy"
        )
    if (
        policy == POST_EXECUTION_PROJECT_GUARD_CONTEXT_RUNTIME_ONLY
        and (
            api not in CONTEXT_RUNTIME_ONLY_POST_EXECUTION_URIS
            or sealed_contract.get("route") != "isolated_transaction"
            or sealed_contract.get("project_guard_mode") != PROJECT_GUARD_INVARIANT
            or sealed_contract.get("verification_strategy") != "result_schema"
            or current_contract.get("route") != "isolated_transaction"
            or current_contract.get("project_guard_mode") != PROJECT_GUARD_INVARIANT
            or current_contract.get("verification_strategy") != "result_schema"
            or require_mapping(
                prepared.get("verification_plan"),
                "prepared verification plan",
            )
            != ({
                "kind": "console-project-process",
                "uri": api,
                "version": version,
                "base_result_strategy": "result_schema",
            } if api in CLI_PROJECT_FILE_URIS else {
                "kind": "result-schema",
                "uri": api,
                "version": version,
                "strategy": "result_schema",
            })
        )
    ):
        raise GatewayInputError(
            "The context/runtime-only post-execution policy requires the sealed "
            "reviewed explicit-project Wwise CLI isolated/result-schema contract"
        )
    return policy


def strengthen_project_transition_verification(
    verification: VerificationResult,
    *,
    guard_validation: Mapping[str, Any],
    project_call: Mapping[str, Any],
    project_creation: bool = False,
    project_opening: bool = False,
) -> VerificationResult:
    """Combine the transition with any independently observed creation effect."""

    if not verification.ok:
        return verification
    transition = guard_validation.get("project_transition")
    if not isinstance(transition, Mapping) or transition.get("matched") is not True:
        raise GatewayInputError(
            "Project transition verification requires one matched structured postcondition"
        )
    assertion = {
        "name": "live project matches the immutable transition postcondition",
        "passed": True,
        "evidence": dict(transition),
    }
    readback = {
        "kind": "project-transition-observation",
        "call": dispatch_call_summary(project_call),
        "project": transition.get("actual"),
    }
    assertions = [*verification.assertions, assertion]
    business_verified = True
    if project_creation or project_opening:
        artifacts = [row for row in verification.readbacks
            if row.get('kind') in {'console-created-project-artifact', 'authoring-created-project-artifact', 'console-open-project-identity'}]
        if len(artifacts) != 1:
            raise GatewayInputError('Project transition requires its independent saved identity observation')
        saved = artifacts[0]['project']
        actual = transition.get('actual', {})
        identity_matches = (_canonical_guid(saved.get('id')) and _canonical_guid(actual.get('id'))
            and saved['id'].upper() == actual['id'].upper()
            and saved.get('name') == actual.get('name'))
        assertions.append({'name': 'Saved project identity matches the observed open project',
            'passed': identity_matches, 'evidence': {'saved': saved, 'live': actual}})
        business_verified = identity_matches and (project_opening or verification.business_state_verified)
    passed = all(row.get('passed') is True for row in assertions)
    return VerificationResult(
        operation=verification.operation,
        status=('verification_failed' if not passed else 'verified' if business_verified else 'result_schema_checked'),
        assertions=tuple(assertions),
        readbacks=(*verification.readbacks, readback),
        message=('The returned WAAPI payload and live project transition postcondition both passed.' if not (project_creation or project_opening) else
            'Saved artifact identity does not match the observed project.' if not passed else
            'The returned WAAPI payload and requested project transition/effect checks passed.' if business_verified else
            'The project transition passed; requested artifact semantics remain explicitly unresolved.'),
        verification_strength=f"{verification.verification_strength}+project_transition_readback",
        business_state_verified=business_verified,
    )


def parse_json_object(
    text: str,
    option_name: str,
    *,
    max_document_bytes: int = MAX_GATEWAY_JSON_INPUT_BYTES,
    max_string_bytes: int = MAX_GATEWAY_JSON_STRING_BYTES,
) -> dict[str, Any]:
    payload = parse_strict_json(
        text,
        option_name,
        max_document_bytes=max_document_bytes,
        max_string_bytes=max_string_bytes,
    )
    if not isinstance(payload, dict):
        raise GatewayInputError(f"{option_name} must decode to a JSON object")
    return payload


def parse_operation_draft_cli_actions(
    args: argparse.Namespace,
) -> tuple[dict[str, Any], ...]:
    """Build one bounded ordered production Draft action batch."""

    if not args.facts:
        raise GatewayInputError("draft-apply requires --facts --action and typed facts")
    try:
        return parse_typed_action_cli_argument_sequence(args.facts)
    except OperationComposerError as exc:
        raise GatewayInputError(str(exc)) from exc


def parse_optional_json(text: str | None, option_name: str) -> Any:
    if text is None:
        return None
    return parse_strict_json(text, option_name)


def parse_strict_json(
    text: str,
    option_name: str,
    *,
    max_document_bytes: int = MAX_GATEWAY_JSON_INPUT_BYTES,
    max_string_bytes: int = MAX_GATEWAY_JSON_STRING_BYTES,
) -> Any:
    """Parse one bounded strict JSON document and validate its value graph."""

    if not isinstance(text, str):
        raise GatewayInputError(f"{option_name} must be a JSON string")
    try:
        encoded_size = len(text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise GatewayInputError(f"{option_name} must contain valid Unicode") from exc
    if encoded_size > max_document_bytes:
        raise GatewayInputError(
            f"{option_name} exceeds the {max_document_bytes}-byte JSON input limit"
        )
    try:
        payload = json.loads(
            text,
            parse_constant=_reject_non_json_constant,
            parse_float=_parse_strict_json_float,
            object_pairs_hook=_reject_duplicate_gateway_json_keys,
        )
    except json.JSONDecodeError as exc:
        raise GatewayInputError(f"{option_name} must be valid JSON: {exc.msg}") from exc
    except RecursionError as exc:
        raise GatewayInputError(
            f"{option_name} exceeds the {MAX_GATEWAY_JSON_DEPTH}-level JSON depth limit"
        ) from exc
    except ValueError as exc:
        raise GatewayInputError(f"{option_name} must be strict JSON: {exc}") from exc
    _validate_gateway_json_graph(
        payload,
        option_name=option_name,
        max_string_bytes=max_string_bytes,
    )
    return payload


def _reject_non_json_constant(token: str) -> Any:
    raise ValueError(f"non-finite number {token!r} is not JSON")


def _parse_strict_json_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"non-finite number {token!r} is not JSON")
    return value












def canonicalize_bounded_direct_call_request(
    api: str,
    version: str,
    request_args: Mapping[str, Any],
) -> dict[str, Any]:
    """Apply exact versioned WAAPI numeric representations after schema validation."""

    normalized = dict(request_args)
    float_fields = (
        MEDIA_POOL_FLOAT_FILTER_FIELDS_BY_VERSION.get(version)
        if api == MEDIA_POOL_GET_URI
        else None
    )
    if not float_fields:
        return normalized

    filters = request_args.get("filters")
    if not isinstance(filters, list):
        return normalized

    normalized_filters: list[Any] = []
    for index, raw_filter in enumerate(filters):
        if not isinstance(raw_filter, Mapping):
            normalized_filters.append(raw_filter)
            continue
        item = dict(raw_filter)
        value = item.get("value")
        if (
            item.get("type") == "field"
            and item.get("field") in float_fields
            and type(value) is int
        ):
            try:
                canonical_value = float(value)
            except OverflowError as exc:
                raise GatewayInputError(
                    f"mediaPool.get filters[{index}].value for {item['field']} "
                    "must be exactly representable as a finite WAAPI double"
                ) from exc
            if not math.isfinite(canonical_value) or int(canonical_value) != value:
                raise GatewayInputError(
                    f"mediaPool.get filters[{index}].value for {item['field']} "
                    "must be exactly representable as a finite WAAPI double"
                )
            item["value"] = canonical_value
        normalized_filters.append(item)
    normalized["filters"] = normalized_filters
    return normalized


def validate_bounded_direct_call_request(
    api: str,
    request_args: Mapping[str, Any],
    request_options: Mapping[str, Any],
) -> None:
    """Apply URI-specific ceilings that reflected schemas do not express."""

    if api != MEDIA_POOL_GET_URI:
        return
    max_results = request_args.get("maxResults")
    if (
        not isinstance(max_results, int)
        or isinstance(max_results, bool)
        or not 1 <= max_results <= MAX_MEDIA_POOL_RESULTS
    ):
        raise GatewayInputError(
            "mediaPool.get requires an explicit maxResults between 1 and "
            f"{MAX_MEDIA_POOL_RESULTS}"
        )
    filters = request_args.get("filters", [])
    databases = request_args.get("databases", [])
    return_fields = request_options.get("return", [])
    if not isinstance(filters, list):
        raise GatewayInputError("mediaPool.get filters must be an array")
    if not isinstance(databases, list):
        raise GatewayInputError("mediaPool.get databases must be an array")
    if not isinstance(return_fields, list):
        raise GatewayInputError("mediaPool.get return must be an array")
    if len(filters) > MAX_MEDIA_POOL_FILTERS:
        raise GatewayInputError(
            f"mediaPool.get accepts at most {MAX_MEDIA_POOL_FILTERS} filters"
        )
    if len(databases) > MAX_MEDIA_POOL_DATABASES:
        raise GatewayInputError(
            f"mediaPool.get accepts at most {MAX_MEDIA_POOL_DATABASES} databases"
        )
    if len(return_fields) > MAX_MEDIA_POOL_RETURN_FIELDS:
        raise GatewayInputError(
            f"mediaPool.get accepts at most {MAX_MEDIA_POOL_RETURN_FIELDS} return fields"
        )
    if len(set(return_fields)) != len(return_fields):
        raise GatewayInputError("mediaPool.get return fields must be unique")
    if not all(isinstance(item, str) and item for item in databases):
        raise GatewayInputError("mediaPool.get databases must contain non-empty strings")
    if len(set(databases)) != len(databases):
        raise GatewayInputError("mediaPool.get databases must be unique")
    for index, raw_filter in enumerate(filters):
        _validate_media_pool_filter(raw_filter, index=index)
    search_text = request_args.get("searchText")
    if isinstance(search_text, str) and len(search_text) > MAX_MEDIA_POOL_SEARCH_TEXT_CHARS:
        raise GatewayInputError(
            "mediaPool.get searchText exceeds the reviewed "
            f"{MAX_MEDIA_POOL_SEARCH_TEXT_CHARS}-character limit"
        )


def _validate_media_pool_filter(raw_filter: Any, *, index: int) -> None:
    path = f"mediaPool.get filters[{index}]"
    if not isinstance(raw_filter, Mapping):
        raise GatewayInputError(f"{path} must be an object")
    filter_type = raw_filter.get("type")
    if filter_type == "field":
        required = {"type", "field", "operator", "value"}
        allowed = required
    elif filter_type == "audioDescription":
        required = {"type", "value"}
        allowed = required | {"weight"}
    elif filter_type == "audioSimilarity":
        required = {"type", "value"}
        allowed = required | {"weight"}
    else:
        raise GatewayInputError(
            f"{path}.type must be field, audioDescription, or audioSimilarity"
        )
    actual = set(raw_filter)
    missing = sorted(required - actual)
    unknown = sorted(actual - allowed)
    if missing or unknown:
        raise GatewayInputError(
            f"{path} does not match the closed {filter_type} filter shape; "
            f"missing={missing}, unknown={unknown}"
        )

    value = raw_filter.get("value")
    if filter_type == "field":
        field = raw_filter.get("field")
        operator = raw_filter.get("operator")
        if (
            not isinstance(field, str)
            or not field
            or len(field) > MAX_MEDIA_POOL_FILTER_TOKEN_CHARS
        ):
            raise GatewayInputError(
                f"{path}.field must be a non-empty string of at most "
                f"{MAX_MEDIA_POOL_FILTER_TOKEN_CHARS} characters"
            )
        if (
            not isinstance(operator, str)
            or not operator
            or len(operator) > MAX_MEDIA_POOL_FILTER_TOKEN_CHARS
        ):
            raise GatewayInputError(
                f"{path}.operator must be a non-empty string of at most "
                f"{MAX_MEDIA_POOL_FILTER_TOKEN_CHARS} characters"
            )
        if isinstance(value, str):
            if len(value) > MAX_MEDIA_POOL_FILTER_VALUE_CHARS:
                raise GatewayInputError(
                    f"{path}.value exceeds the "
                    f"{MAX_MEDIA_POOL_FILTER_VALUE_CHARS}-character limit"
                )
        elif (
            not _is_finite_waapi_number(value)
        ):
            raise GatewayInputError(
                f"{path}.value must be a finite number or bounded string"
            )
        return

    if not isinstance(value, str) or not value:
        raise GatewayInputError(f"{path}.value must be a non-empty string")
    if len(value) > MAX_MEDIA_POOL_FILTER_VALUE_CHARS:
        raise GatewayInputError(
            f"{path}.value exceeds the "
            f"{MAX_MEDIA_POOL_FILTER_VALUE_CHARS}-character limit"
        )
    weight = raw_filter.get("weight", 1.0)
    if (
        not _is_finite_waapi_number(weight)
        or not 0 <= weight <= 1
    ):
        raise GatewayInputError(
            f"{path}.weight must be a finite number from 0 through 1"
        )
    if filter_type == "audioDescription":
        return

    source = Path(value)
    if not source.is_absolute():
        raise GatewayInputError(
            f"{path}.value must be an absolute regular audio-file path"
        )
    try:
        file_mode = source.lstat().st_mode
    except OSError as exc:
        raise GatewayInputError(
            f"{path}.value must name an existing absolute regular audio file"
        ) from exc
    if stat.S_ISLNK(file_mode) or not stat.S_ISREG(file_mode):
        raise GatewayInputError(
            f"{path}.value must name a non-symlink regular audio file"
        )
    if not os.access(source, os.R_OK):
        raise GatewayInputError(f"{path}.value must be readable")


def _is_finite_waapi_number(value: Any) -> bool:
    """Return whether a JSON number has one finite WAAPI double representation."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float):
        return math.isfinite(value)
    try:
        converted = float(value)
    except (OverflowError, ValueError):
        return False
    return math.isfinite(converted)


def _reject_duplicate_gateway_json_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, value in pairs:
        if key in payload:
            raise ValueError(f"duplicate JSON key {key!r}")
        payload[key] = value
    return payload


def _validate_gateway_json_graph(
    value: Any,
    *,
    option_name: str,
    max_string_bytes: int = MAX_GATEWAY_JSON_STRING_BYTES,
) -> None:
    stack: list[tuple[Any, int]] = [(value, 1)]
    nodes = 0
    while stack:
        current, depth = stack.pop()
        if depth > MAX_GATEWAY_JSON_DEPTH:
            raise GatewayInputError(
                f"{option_name} exceeds the {MAX_GATEWAY_JSON_DEPTH}-level JSON depth limit"
            )
        nodes += 1
        if nodes > MAX_GATEWAY_JSON_NODES:
            raise GatewayInputError(
                f"{option_name} exceeds the {MAX_GATEWAY_JSON_NODES}-node JSON input limit"
            )
        if isinstance(current, str):
            _validate_gateway_json_string(
                current,
                option_name=option_name,
                max_string_bytes=max_string_bytes,
            )
            continue
        if isinstance(current, float) and not math.isfinite(current):
            raise GatewayInputError(f"{option_name} must not contain non-finite numbers")
        if isinstance(current, dict):
            nodes += len(current)
            if nodes > MAX_GATEWAY_JSON_NODES:
                raise GatewayInputError(
                    f"{option_name} exceeds the {MAX_GATEWAY_JSON_NODES}-node JSON input limit"
                )
            for key, item in current.items():
                _validate_gateway_json_string(
                    key,
                    option_name=option_name,
                    max_string_bytes=max_string_bytes,
                )
                stack.append((item, depth + 1))
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current)


def _validate_gateway_json_string(
    value: str,
    *,
    option_name: str,
    max_string_bytes: int = MAX_GATEWAY_JSON_STRING_BYTES,
) -> None:
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise GatewayInputError(f"{option_name} must contain valid Unicode") from exc
    if size > max_string_bytes:
        raise GatewayInputError(
            f"{option_name} contains a string longer than the "
            f"{max_string_bytes}-byte string limit"
        )


def normalize_reflection_inventory_result(
    api: str,
    result: Mapping[str, Any],
    *,
    version: str,
) -> dict[str, Any]:
    """Validate and normalize the two zero-input public reflection lists."""

    field, item_type = REFLECTION_INVENTORY_CALLS[api]
    payload = result.get("result")
    if not isinstance(payload, Mapping) or set(payload) != {field}:
        raise GatewayResultShapeError(
            f"{api} requires an exact result object containing only {field!r}.",
            details={
                "api": api,
                "expected_fields": [field],
                "actual_fields": sorted(str(key) for key in payload) if isinstance(payload, Mapping) else None,
            },
            error_code="INVALID_REFLECTION_RESULT",
        )
    raw_entries = payload.get(field)
    if not isinstance(raw_entries, list) or len(raw_entries) > MAX_REFLECTION_INVENTORY_ITEMS:
        raise GatewayResultShapeError(
            f"{api} requires a bounded JSON string array.",
            details={
                "api": api,
                "field": field,
                "maximum_items": MAX_REFLECTION_INVENTORY_ITEMS,
                "actual_count": len(raw_entries) if isinstance(raw_entries, list) else None,
            },
            error_code="INVALID_REFLECTION_RESULT",
        )
    live_uris: list[str] = []
    for index, uri in enumerate(raw_entries):
        if not isinstance(uri, str) or not uri or uri != uri.strip() or not uri.startswith("ak."):
            raise GatewayResultShapeError(
                f"{api} returned an invalid URI at index {index}.",
                details={"api": api, "field": field, "invalid_index": index},
                error_code="INVALID_REFLECTION_RESULT",
            )
        try:
            uri_size = len(uri.encode("utf-8"))
        except UnicodeEncodeError as exc:
            raise GatewayResultShapeError(
                f"{api} returned invalid Unicode at index {index}.",
                details={"api": api, "field": field, "invalid_index": index},
                error_code="INVALID_REFLECTION_RESULT",
            ) from exc
        if uri_size > MAX_REFLECTION_URI_BYTES:
            raise GatewayResultShapeError(
                f"{api} returned an oversized URI at index {index}.",
                details={
                    "api": api,
                    "field": field,
                    "invalid_index": index,
                    "maximum_uri_bytes": MAX_REFLECTION_URI_BYTES,
                },
                error_code="INVALID_REFLECTION_RESULT",
            )
        live_uris.append(uri)
    if len(set(live_uris)) != len(live_uris):
        raise GatewayResultShapeError(
            f"{api} returned duplicate URIs.",
            details={"api": api, "field": field, "actual_count": len(live_uris)},
            error_code="INVALID_REFLECTION_RESULT",
        )

    normalized = sorted(live_uris)
    packaged = sorted(
        entry.uri
        for entry in CapabilityCatalog().select(version, item_type=item_type)
    )
    live_set = set(normalized)
    packaged_set = set(packaged)
    missing = sorted(packaged_set - live_set)
    extra = sorted(live_set - packaged_set)
    return {
        "kind": item_type,
        "count": len(normalized),
        "uris": normalized,
        "packaged_manifest": {
            "count": len(packaged),
            "matches": not missing and not extra,
            "missing_count": len(missing),
            "extra_count": len(extra),
            "missing_sample": missing[:20],
            "extra_sample": extra[:20],
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    def stream_stdout_sink(record: Mapping[str, Any]) -> None:
        print(topic_stream_stdout_json_encoder().encode(record), flush=True)

    command_line = tuple(sys.argv[1:] if argv is None else argv)
    token = _CLI_ENTRY.set(True)
    try:
        if "stream-topic" in command_line:
            exit_code, payload = execute_gateway(argv, stream_sink=stream_stdout_sink)
        else:
            exit_code, payload = execute_gateway(argv)
    finally:
        _CLI_ENTRY.reset(token)
    if payload.get("contract") == TOPIC_STREAM_RECORD_CONTRACT:
        print(topic_stream_stdout_json_encoder().encode(payload), flush=True)
    else:
        stdout_payload = gateway_stdout_payload(payload)
        print(gateway_stdout_json_encoder(stdout_payload).encode(stdout_payload))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
