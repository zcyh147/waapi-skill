#!/usr/bin/env python3
"""Stable JSON gateway from agent commands to the WAAPI Skill runtime."""

from __future__ import annotations

import argparse
import os
from contextvars import ContextVar
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping, NoReturn, Sequence


SKILL_ROOT = Path(__file__).resolve().parents[1]
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))

from wwise_waapi import gateway_config, gateway_copy, gateway_dispatch  # noqa: E402
from wwise_waapi.gateway_transaction_decision import (  # noqa: E402
    confirm_transaction,
    reject_transaction,
    show_transaction,
)
from wwise_waapi.gateway_transaction_lease import (  # noqa: E402
    _dispatch_transaction_command_with_execution_lease,
    dispatch_transaction_command,
)
from wwise_waapi.gateway_transaction_paths import prepared_wire_path_io_audit  # noqa: E402
from wwise_waapi.gateway_transaction_policy import (  # noqa: E402
    POLICY_AUTHORIZATION_AUTHORITY,
    _verify_is_executed_project_transition,
    require_project_modification_policy,
    require_transaction_preconnection_policy,
    transaction_authorization,
)
from wwise_waapi.gateway_transaction_preview import create_transaction_preview  # noqa: E402
from wwise_waapi.gateway_transaction_reservation import (  # noqa: E402
    dispatch_operation_draft_preview,
)
from wwise_waapi.gateway_draft_check import dispatch_operation_draft_check  # noqa: E402
from wwise_waapi.gateway_draft_existing_batch import dispatch_business_existing_batch  # noqa: E402
from wwise_waapi.gateway_draft_fields import dispatch_business_field_discovery  # noqa: E402
from wwise_waapi.gateway_draft_lifecycle import (  # noqa: E402
    apply_draft_actions,
    inspect_or_cancel_draft,
    start_operation_draft,
    start_undo_child,
)
from wwise_waapi.gateway_draft_objects import (  # noqa: E402
    dispatch_business_object_binding,
    dispatch_switch_child_context_binding,
)
from wwise_waapi.gateway_draft_types import dispatch_business_type_discovery  # noqa: E402
from wwise_waapi.gateway_draft_updates import dispatch_offline_business_draft_update  # noqa: E402
from wwise_waapi.gateway_source_copy_save import dispatch_source_copy_proof  # noqa: E402
from wwise_waapi.gateway_voice_source import dispatch_voice_source_continuation  # noqa: E402
from wwise_waapi.gateway_build_plans import (  # noqa: E402
    dispatch_business_exact_artifact_plan,
    dispatch_business_soundbank_plan,
)
from wwise_waapi.gateway_compound_undo_plan import (  # noqa: E402
    dispatch_business_compound_undo_plan,
)
from wwise_waapi.gateway_core_plans import (  # noqa: E402
    dispatch_business_core_plan,
    dispatch_business_project_setting_plan,
)
from wwise_waapi.gateway_host_plans import (  # noqa: E402
    dispatch_business_authoring_ui_update,
    dispatch_business_cli_console_plan,
    dispatch_business_debug_intent,
    dispatch_business_host_ui_debug_plan,
)
from wwise_waapi.gateway_runtime_control_plan import (  # noqa: E402
    dispatch_business_runtime_control_plan,
)
from wwise_waapi.gateway_soundengine_plan import dispatch_business_soundengine_plan  # noqa: E402
from wwise_waapi.gateway_source_control_plan import (  # noqa: E402
    dispatch_business_source_control_plan,
)
from wwise_waapi.gateway_authoring_layout import (  # noqa: E402
    dispatch_business_layout_plan,
    dispatch_layout_inspect,
    dispatch_layout_read,
    preflight_layout_blueprint,
    preflight_layout_read,
)
from wwise_waapi.gateway_authoring_model import (  # noqa: E402
    dispatch_authoring_resource,
    dispatch_business_model_plan,
)
from wwise_waapi.gateway_core_reads import (  # noqa: E402
    dispatch_core_business_read,
    preflight_core_business_input,
)
from wwise_waapi.gateway_media_filters import (  # noqa: E402
    canonicalize_bounded_direct_call_request,
    validate_bounded_direct_call_request,
)
from wwise_waapi.gateway_debug_reads import (  # noqa: E402
    dispatch_debug_validate_call,
    dispatch_debug_wal_tree,
    preflight_debug_read_input,
)
from wwise_waapi.gateway_object_lists import dispatch_buses, dispatch_selected  # noqa: E402
from wwise_waapi.gateway_profiler_reads import (  # noqa: E402
    dispatch_profiler_game_objects,
    dispatch_profiler_voice_contributions,
    preflight_stable_read_input,
)
from wwise_waapi.gateway_transaction_evidence import (  # noqa: E402
    transaction_cleanup_payload,
)
from wwise_waapi.gateway_transaction_limits import (  # noqa: E402
    TRANSACTION_VERIFY_SUCCESS_STDOUT_BUDGET_BYTES,
    transaction_verify_terminal_budget,
)
from wwise_waapi.gateway_transaction_projection import (  # noqa: E402
    TRANSACTION_EXECUTE_SUCCESS_STDOUT_BUDGET_BYTES,
    TRANSACTION_VERIFICATION_RESULT_SUMMARY_CONTRACT,
    TRANSACTION_VERIFY_SUCCESS_SUMMARY_CONTRACT,
    project_successful_transaction_execute_payload,
    project_successful_transaction_verify_payload,
    transaction_verify_cleanup_projection_safe,
)
from wwise_waapi.gateway_transaction_review import (  # noqa: E402
    transaction_dispatch_summary,
    transaction_show_summary,
)
from wwise_waapi.gateway_draft_binding import (  # noqa: E402
    preflight_retired_media_build_draft,
)
from wwise_waapi.gateway_draft_selector import (  # noqa: E402
    preflight_business_object_binding_input,
)
from wwise_waapi.gateway_request_schema import (  # noqa: E402
    core_business_schema_builder,
    describe_request_schema,
)
from wwise_waapi.gateway_container_projection import gateway_stdout_payload  # noqa: E402
from wwise_waapi.gateway_operation_schema import (  # noqa: E402
    describe_operation_schema,
)
from wwise_waapi.gateway_operations import list_gateway_operations  # noqa: E402
from wwise_waapi.gateway_schema_binding import (  # noqa: E402
    operation_draft_schema_digest,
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
from wwise_waapi.gateway_query_input import (  # noqa: E402
    preflight_query_object_input,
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
    live_authoring_api_boundary,
    live_authoring_transaction_boundary,
    live_capability,
    query_object_required_payload,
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
    operation_draft_copy_command,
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
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from wwise_waapi.gateway_connection import (  # noqa: E402
    attach_gateway_session_context,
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
from wwise_waapi.recovery import recovery_receipt
from wwise_waapi.native_catalog import NATIVE_HOSTS  # noqa: E402
from wwise_waapi.capabilities import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    CapabilityCatalog,
    CapabilityNotFoundError,
    FIXED_COMMANDS_BY_URI,
)
from wwise_waapi.authoring_layout import (  # noqa: E402
    LAYOUT_READS, LAYOUT_READ_URIS,
)
from wwise_waapi.authoring_model_business import model_file_audit  # noqa: E402
from wwise_waapi.canonical import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    canonical_sha256,
)
from wwise_waapi.manifest import command_manifest_resources  # noqa: E402
from wwise_waapi.builders.debug_lua import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_WAL_TREE_NODES,
)
from wwise_waapi.metadata_catalog import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_OBJECT_TYPE_SEARCH_RESULTS,
)
from wwise_waapi.builders.query import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_QUERY_TAKE,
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
    query_business_schema_payload,
)
from wwise_waapi.builders.stable_reads import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    STABLE_READ_RESULT_LIMIT_BYTES,
    build_project_default_work_units_request,
    normalize_project_default_work_units_result,
)
from wwise_waapi.typed_requests import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    TypedRequestFact,
    dynamic_container_disclosure,
    materialize_typed_request,
    request_contract,
)
from wwise_waapi.builders.schema import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    validate_resolved_semantic_result,
    validate_semantic_payload,
    validate_semantic_result,
)
from wwise_waapi.dispatcher import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    WwiseDispatcher,
)
from wwise_waapi.execution_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    AUTHORING_UI_EXECUTION_PROFILE,
    CONSOLE_EXECUTION_PROFILE,
)
from wwise_waapi.operation_registry import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    INLINE_TYPED_INPUT_MODE,
    OPERATION_REQUEST_CONTRACT,
    OperationContractError,
    VerificationResult,
    operation_business_contract,
    list_operation_specs,
    operation_input_mode,
    operation_request_schema_digest,
)
from wwise_waapi.typed_operations import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    INLINE_OPERATIONS,
    TypedOperationInputError,
    materialize_inline_operation_request,
)
from wwise_waapi.operation_drafts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    OperationDraftStore,
)
from wwise_waapi.cli_console_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    add_cli_console_plan_arguments,
)
from wwise_waapi.host_ui_debug_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    add_host_ui_debug_plan_arguments,
)
from wwise_waapi.host_ui_debug_business import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    materialize_waapi_schema_read_args,
)
from wwise_waapi.core_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    core_business_operations,
)
from wwise_waapi.source_control_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    source_control_business_draft_operations,
)
from wwise_waapi.source_control_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    add_source_control_arguments,
)
from wwise_waapi.media_build_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    media_build_business_operations,
)
from wwise_waapi.media_build_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    add_media_build_read_arguments,
)
from wwise_waapi.runtime_inspection_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    runtime_inspection_business_read_operations,
)
from wwise_waapi.soundengine_business_contracts import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    LOAD_BANK_URI,
    SET_DEFAULT_LISTENERS_URI,
    SET_LISTENERS_URI,
    SET_LISTENER_SPATIALIZATION_URI,
    SET_OBSTRUCTION_OCCLUSION_URI,
    SET_OUTPUT_BUS_VOLUME_URI,
    SET_STATE_URI,
    UNLOAD_BANK_URI,
    soundengine_control_business_read_operations,
)
from wwise_waapi.business_declarations import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    semantic_kind_for_live_type,
)
from wwise_waapi.soundbank_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    add_soundbank_plan_arguments,
)
from wwise_waapi.exact_artifact_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    add_exact_artifact_plan_arguments,
)
from wwise_waapi.authoring_ui_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    add_authoring_ui_command_arguments,
    add_authoring_ui_plan_arguments,
)
from wwise_waapi.debug_business_cli import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    add_debug_intent_arguments,
)
from wwise_waapi.operation_composer import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    operation_composer_digest,
    parse_typed_action_cli_arguments,
)
from wwise_waapi.platform_paths import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    WWISE_WIRE_PATH_INPUT_AUDIT_CONTRACT,
    WwiseWirePathError,
)
from wwise_waapi.subscriptions import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    MAX_WAIT_EVENT_COUNT,
)
from wwise_waapi.transaction_locality import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    is_loopback_waapi_host,
)
from wwise_waapi.transaction_runtime import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    DEFAULT_PREVIEW_TTL_SECONDS,
    build_project_guard,
)
from wwise_waapi.transactions import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    STATE_DIRECTORY_ENV,
    TransactionState,
    TransactionStore,
)


REFLECTION_INVENTORY_CALLS = {
    "ak.wwise.waapi.getFunctions": ("functions", "function"),
    "ak.wwise.waapi.getTopics": ("topics", "topic"),
}
MAX_REFLECTION_INVENTORY_ITEMS = 4096
MAX_REFLECTION_URI_BYTES = 512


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
        if args.command == "draft-declare-layout-plan":
            preflight_layout_blueprint(args)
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
            preflight_layout_read(args, env=source_env)
        if args.command == "core-call":
            result = preflight_core_business_input(
                args, env=source_env, parse_args=lambda argv: build_parser().parse_args(argv)
            )
            if result is not None:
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


def dispatch_offline_command(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    """Run catalog commands without requiring a WAAPI port or live Wwise."""

    if args.command == "topic-schema":
        return describe_topic_schema(args, env=env)
    if args.command in {"request-schema", "request-map-container", "request-array-item"}:
        return describe_request_schema(args, env=env)
    if args.command == "draft-start-undo-child":
        return start_undo_child(args, env=env)
    if args.command == "draft-start":
        return start_operation_draft(args, env=env)
    if args.command == "draft-apply":
        return apply_draft_actions(args, env=env)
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
        return inspect_or_cancel_draft(args, env=env)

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
    if args.command == "transaction-show":
        return show_transaction(args, env=env)
    if args.command == "confirm":
        return confirm_transaction(args, env=env)
    if args.command == "reject":
        return reject_transaction(args, env=env)
    raise GatewayInputError(f"unsupported offline command: {args.command}")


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
        return dispatch_authoring_resource(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "draft-declare-model-plan":
        return dispatch_business_model_plan(args, env=env, connection=connection, detected_version=detected_version,
            live_info=live_info, dispatcher=dispatcher, common=common)
    if args.command == "draft-declare-layout-plan":
        return dispatch_business_layout_plan(args, env=env, connection=connection,
            detected_version=detected_version, live_info=live_info, dispatcher=dispatcher, common=common)
    if args.command == "layout-inspect":
        return dispatch_layout_inspect(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "layout-read":
        return dispatch_layout_read(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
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
            live_info=live_info, dispatcher=dispatcher, common=common,
            verify_with_lease=_dispatch_transaction_command_with_execution_lease)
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
            metadata_cached_read_call=metadata_cached_read_call,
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
            metadata_cached_read_call=metadata_cached_read_call,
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
            metadata_cached_read_call=metadata_cached_read_call,
        )
    if args.command == "preview-from-draft":
        return dispatch_operation_draft_preview(
            args,
            env=env,
            metadata_cached_read_call=metadata_cached_read_call,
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
                metadata_cached_read_call=metadata_cached_read_call,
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
            metadata_cached_read_call=metadata_cached_read_call,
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
                metadata_cached_read_call=metadata_cached_read_call,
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
        return dispatch_profiler_game_objects(
            args,
            connection=connection,
            detected_version=detected_version,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "profiler-voice-contributions":
        return dispatch_profiler_voice_contributions(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "debug-wal-tree":
        return dispatch_debug_wal_tree(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "debug-validate-call":
        return dispatch_debug_validate_call(
            args,
            connection=connection,
            detected_version=detected_version,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "buses":
        return dispatch_buses(
            args,
            connection=connection,
            detected_version=detected_version,
            dispatcher=dispatcher,
            common=common,
        )
    if args.command == "selected":
        return dispatch_selected(
            args,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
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
