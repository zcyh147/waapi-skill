"""Closed version-aware request discovery for fixed commands, business routes and typed requests."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from .authoring_layout import LAYOUT_READ_URIS, layout_read_contract
from .authoring_layout_business import (
    LAYOUT_MUTATION_URIS,
    layout_business_contract_data,
    layout_mutation_versions,
)
from .authoring_model_business import (
    MODEL_OPERATIONS,
    VERSIONS as MODEL_VERSIONS,
    model_business_contract,
)
from .builders.debug_lua import MAX_WAL_TREE_NODES
from .builders.stable_reads import (
    MAX_GAME_OBJECT_ROWS,
    MAX_STABLE_STRING_BYTES,
    STABLE_READ_RESULT_LIMIT_BYTES,
)
from .business_declarations import MAX_BUSINESS_NAME_BYTES, MAX_BUSINESS_PATH_BYTES
from .capabilities import CapabilityCatalog, CapabilityNotFoundError, CapabilityRecord
from .cli_console_business_contracts import (
    CLI_CONSOLE_BUSINESS_OPERATIONS,
    cli_console_business_contract_data,
    cli_console_business_versions,
)
from .core_business_contracts import (
    core_business_contract_data,
    core_business_operations,
    core_business_versions,
)
from .design_preview import design_start
from .draft_authorization import DraftAction, draft_action
from .execution_contracts import UNDO_GROUP_MEMBER_URIS
from .gateway_boundaries import AUTHORING_HOST_REQUIRED_URIS
from .gateway_config import resolve_catalog_versions
from .gateway_container_schema import disclose_typed_container
from .gateway_contracts import GET_INFO_URI, GET_PROJECT_INFO_URI
from .gateway_errors import GatewayInputError
from .gateway_identity import MAX_BUSINESS_OBJECT_PATH_SEGMENTS
from .gateway_metadata_input import (
    MAX_METADATA_PLATFORM_NAME_CHARS,
    metadata_attenuation_curve_roles,
)
from .gateway_schema_binding import public_typed_contract
from .host_ui_debug_business_contracts import (
    HOST_UI_DEBUG_BUSINESS_OPERATIONS,
    host_ui_debug_business_contract_data,
    host_ui_debug_business_versions,
)
from .media_build_business_contracts import (
    media_build_business_contract_data,
    media_build_business_operations,
    media_build_business_versions,
)
from .project_setting_business_contracts import (
    project_setting_business_contract_data,
    project_setting_business_operations,
    project_setting_business_versions,
)
from .runtime_inspection_business_contracts import (
    runtime_inspection_business_contract_data,
    runtime_inspection_business_operations,
    runtime_inspection_business_versions,
)
from .soundengine_business_contracts import (
    soundengine_control_business_contract_data,
    soundengine_control_business_operations,
    soundengine_control_business_versions,
)
from .source_control_business_contracts import (
    source_control_business_contract_data,
    source_control_business_operations,
    source_control_business_versions,
)
from .typed_queries import ADVANCED_TYPED_QUERY_OPERATION, STRUCTURED_TYPED_QUERY_OPERATION
from .typed_topics import TOPIC_MATCH_OPERATION_PREFIX, TOPIC_OPTIONS_OPERATION_PREFIX
from .wal_read_continuation import wal_read_contract


def core_business_schema_builder(
    api: str, version: str,
) -> Callable[[str, str], dict[str, Any]] | None:
    """Select the same reviewed version lane for discovery and typed-call preflight."""

    if api in MODEL_OPERATIONS:
        return model_business_contract if version in MODEL_VERSIONS else None
    if api in LAYOUT_MUTATION_URIS:
        return layout_business_contract_data if version in layout_mutation_versions(api) else None
    if api in HOST_UI_DEBUG_BUSINESS_OPERATIONS:
        return host_ui_debug_business_contract_data if version in host_ui_debug_business_versions(api) else None
    if api in CLI_CONSOLE_BUSINESS_OPERATIONS:
        return cli_console_business_contract_data if version in cli_console_business_versions(api) else None
    if api in media_build_business_operations():
        return media_build_business_contract_data if version in media_build_business_versions(api) else None
    if api in soundengine_control_business_operations():
        return soundengine_control_business_contract_data if version in soundengine_control_business_versions(api) else None
    if api in runtime_inspection_business_operations():
        return runtime_inspection_business_contract_data if version in runtime_inspection_business_versions(api) else None
    if api in project_setting_business_operations():
        return project_setting_business_contract_data if version in project_setting_business_versions(api) else None
    if api in source_control_business_operations():
        return source_control_business_contract_data if version in source_control_business_versions(api) else None
    if api in core_business_operations():
        return core_business_contract_data if version in core_business_versions(api) else None
    return None


def _core_business_route_payload(
    version: str, api: str, *, contract: dict[str, Any], design: bool,
) -> dict[str, Any]:
    """Expose one reviewed Core declaration without reflected typed fields."""

    start = contract["start"]
    bounded_read = contract["execution_shape"] == "bounded_read"
    if design:
        if bounded_read or draft_action(api, version) in (DraftAction.TERMINAL_READ, DraftAction.READ_TRANSACTION):
            raise GatewayInputError("Design Preview is reserved for proposed changes.")
        start = design_start(start)
        contract = {**contract, "start": start}
    argv_key = "gateway_argv_prefix" if bounded_read else "gateway_argv"
    continuation_argv = start.get(argv_key)
    if not isinstance(continuation_argv, list):
        raise GatewayInputError("Core business contract lacks its continuation")
    return {
        "contract": "waapi-skill.core-business-route/v1",
        "ok": True,
        "status": "ok",
        "command": "request-schema",
        "offline": True,
        "version": version,
        "uri": api,
        "input_shape": "business_declaration",
        "native_request_fields_disclosed": False,
        "business_adapter": contract,
        "continuation": {
            "subcommand": start.get(
                "subcommand",
                "core-call" if bounded_read else "draft-start",
            ),
            argv_key: list(continuation_argv),
            **(
                {"append_only_disclosed_business_fields": True}
                if bounded_read
                else {"copy_exactly": True, "append_arguments": "forbidden"}
            ),
        },
    }


def fixed_command_route_payload(capability: CapabilityRecord) -> dict[str, Any]:
    """Describe one deep fixed route without exposing its native request schema."""
    from .media_pool_field_discovery import media_pool_field_discovery_contract

    def command_requires_business_values(command: str) -> bool:
        return (
            command.split()[0]
            in {
                "query-object",
                "metadata",
                "profiler-game-objects",
                "profiler-voice-contributions",
                "debug-validate-call",
            }
            and command not in {"metadata types", "metadata media-pool-fields"}
        )

    commands = [
        {
            "subcommand": command.split()[0],
            "arguments": command.split()[1:],
            "business_values_required": command_requires_business_values(command),
        }
        for command in capability.fixed_commands
    ]
    if capability.uri in {GET_INFO_URI, GET_PROJECT_INFO_URI}:
        next(command for command in commands if command["subcommand"] == "status").update({
            "optional_inputs": ["detail"],
            "input_forms": {
                "detail": {
                    "arguments": ["--detail"],
                    "meaning": "Return complete version-validated Wwise and project results; omission keeps the compact summary",
                },
            },
            "command_templates": [["status"], ["status", "--detail"]],
        })
    if capability.uri == "ak.wwise.core.profiler.getGameObjects":
        row_fields = ["id", "name", "register_time", "unregister_time"]
        unsigned_ids = capability.version in {"2022.1", "2023.1"}
        commands[0].update({
            "required_inputs": ["capture"],
            "input_forms": {
                "capture": {"exactly_one_of": ["--capture-ms <nonnegative-milliseconds>", "--capture latest|user-cursor"]},
            },
            "result_contract": {
                "collection": "game_objects",
                "row_fields": row_fields,
                "id": {
                    "domain": "uint64" if unsigned_ids else "int64-or-uint64",
                    "minimum": 0 if unsigned_ids else -(1 << 63),
                    "maximum": (1 << 64) - 1,
                },
                "timestamps": {"domain": "int32", "minimum": -(1 << 31), "maximum": (1 << 31) - 1},
                "unreported_fields": {
                    "permitted": capability.version == "2022.1", "value": None,
                    "listed_by": "unreported_fields", "list_present_only_when_unreported": True,
                    "order": row_fields,
                },
                "limits": {
                    "maximum_rows": MAX_GAME_OBJECT_ROWS,
                    "maximum_name_utf8_bytes": MAX_STABLE_STRING_BYTES,
                    "maximum_result_bytes": STABLE_READ_RESULT_LIMIT_BYTES,
                },
            },
        })
    if capability.uri == "ak.wwise.core.profiler.getVoiceContributions":
        commands[0].update({
            "required_inputs": ["capture", "voice"], "optional_inputs": ["game_object", "bus_selection"],
            "input_forms": {
                "capture": {"exactly_one_of": ["--capture-ms <nonnegative-milliseconds>", "--capture latest|user-cursor"]},
                "voice": {"exactly_one_of": ["--voice-object-id <canonical-guid>", "--voice-instance-handle <issued-handle>"]},
                "game_object": {"arguments": ["--game-object-id", "<integer>"], "only_with": "--voice-object-id",
                    "domain": "int64-or-uint64" if capability.version in {"2024.1", "2025.1"} else "uint64",
                    "minimum": -(1 << 63) if capability.version in {"2024.1", "2025.1"} else 0,
                    "maximum": (1 << 64) - 1, "version": capability.version},
                "bus_selection": {"at_most_one_of": ["--bus-object-id <canonical-guid> (repeat in path order)",
                    "--bus-instance-handle <issued-handle> (repeat in path order)", "--bus-path dry-path|wwise-default"],
                    "choices": {"dry-path": "Explicit empty dry path", "wwise-default": "Leave path selection to Wwise; no dry-path equivalence claim"},
                    "unspecified": "Selected Bus identities retain their order; no Bus selectors means the dry path"},
            },
            "observation_authority": "Reported contribution values at the selected capture position; no prospective effect authority",
        })
    if capability.uri == "ak.wwise.core.object.isPropertyEnabled":
        commands[0].update({
            "required_inputs": ["object", "field_choice", "platform"],
            "input_forms": {
                "object": {"exactly_one_of": ["--exact-id <canonical-object-guid>", "--path-segment <literal-hierarchy-name> (repeat)"]},
                "field_choice": {"exactly_one_of": ["--meaning <one-property-meaning>", "--selection <opaque-field-selection>"],
                    "selection_source": "copy one field selection from metadata list/detail for the same object",
                    "selected_kinds": ["property"], "class_scope": False,
                    "reference_boundary": "native property-enabled contract only; use operation Field/Preview structural applicability where supported",
                    "validity": "same live scope/version/project/session/inventory; 900 seconds"},
                "platform": {"arguments": ["--platform", "<exact-platform-name-or-guid>"], "required": True},
            },
            "observation_authority": "current object Boolean only; no prospective default or mutation authority",
            "native_refusal": "preserve exact bounded native error; no inferred Boolean or retry",
        })
    if capability.uri == "ak.wwise.core.object.getAttenuationCurve":
        # This existing fixed read requires business values. Disclose the
        # complete CLI input forms without exposing native curveType tokens.
        commands[0].update({
            "required_inputs": ["object", "curve_role"],
            "optional_inputs": ["platform"],
            "input_forms": {
                "object": {
                    "exactly_one_of": ["exact_id", "path_segments"],
                    "exact_id": {
                        "arguments": ["--exact-id", "<canonical-object-guid>"],
                        "format": "canonical GUID with braces from a bounded object read",
                    },
                    "path_segments": {
                        "arguments": ["--path-segment", "<literal-hierarchy-name>"],
                        "repeat": True,
                        "minimum_items": 1,
                        "maximum_items": MAX_BUSINESS_OBJECT_PATH_SEGMENTS,
                        "maximum_item_utf8_bytes": MAX_BUSINESS_NAME_BYTES,
                        "maximum_path_utf8_bytes": MAX_BUSINESS_PATH_BYTES,
                        "trimmed": True,
                        "control_free": True,
                        "forbidden_characters": ["\\", "/", '"', "<", ">"],
                        "order": "one literal object hierarchy name per level",
                    },
                },
                "curve_role": {
                    "arguments": ["--curve-role", "<curve-role>"],
                    "choices": list(metadata_attenuation_curve_roles(capability.version)),
                },
                "platform": {
                    "arguments": ["--platform", "<exact-platform-name>"],
                    "maximum_characters": MAX_METADATA_PLATFORM_NAME_CHARS,
                    "trimmed": True,
                    "control_free": True,
                    "meaning": "Exact project-platform name; omit for the default platform",
                },
            },
            "command_templates": [
                ["metadata", "attenuation", "--exact-id", "<canonical-object-guid>", "--curve-role", "<curve-role>"],
                ["metadata", "attenuation", "--path-segment", "<literal-hierarchy-name>", "--curve-role", "<curve-role>"],
            ],
            "template_instruction": (
                "Static input templates: fill one object selector and one disclosed curve role; "
                "repeat --path-segment in hierarchy order for a path, and optionally append "
                "--platform <exact-platform-name>. These are not exact-copy typed continuations."
            ),
        })
    return {
        "contract": "waapi-skill.fixed-command-route/v1",
        "ok": True,
        "status": "ok",
        "command": "request-schema",
        "version": capability.version,
        "uri": capability.uri,
        "input_shape": "fixed_business_command",
        "native_request_fields_disclosed": False,
        "commands": commands,
        **({"business_contract": media_pool_field_discovery_contract()}
           if capability.uri == "ak.wwise.core.mediaPool.getFields" else {}),
        **({'business_contract': wal_read_contract(
            native_limit=int(capability.execution_contract['result_limit_bytes']), maximum=MAX_WAL_TREE_NODES)}
           if capability.uri == 'ak.wwise.debug.getWalTree' else {}),
        "continuation": (
            commands[0]
            if len(commands) == 1
            else {
                "choose_by_business_intent": commands,
                "business_values_required": "depends_on_command",
            }
        ),
    }


def describe_request_schema(args: argparse.Namespace, *, env: Mapping[str, str]) -> dict[str, Any]:
    versions = resolve_catalog_versions(args, env=env)
    if len(versions) != 1:
        raise GatewayInputError(f"{args.command} requires one exact Wwise version")
    version = versions[0]
    if args.api in {
        STRUCTURED_TYPED_QUERY_OPERATION,
        ADVANCED_TYPED_QUERY_OPERATION,
    }:
        raise GatewayInputError(
            "Object queries use query-schema and its business continuation; "
            "archived typed query pseudo-operations are not public routes."
        )
    if args.api.startswith(
        (TOPIC_OPTIONS_OPERATION_PREFIX, TOPIC_MATCH_OPERATION_PREFIX)
    ):
        raise GatewayInputError(
            "Topic subscriptions use the handle-free business topic-schema "
            "and do not expose typed request handles or fragments."
        )
    capability: CapabilityRecord | None = None
    if args.api.startswith("ak."):
        try:
            catalog = CapabilityCatalog()
            capability = (
                catalog.authoring_ui_describe(version, args.api)
                if args.api in AUTHORING_HOST_REQUIRED_URIS
                else catalog.describe(version, args.api)
            )
        except CapabilityNotFoundError:
            capability = None
    if getattr(args, "design", False) and capability is not None and (
        capability.execution_contract["effect"] == "read" or capability.preferred_route == "fixed_command"
    ):
        raise GatewayInputError("Design Preview is reserved for proposed changes.")
    if args.api in LAYOUT_READ_URIS:
        if args.command != "request-schema":
            raise GatewayInputError("Layout reads use request-schema and its closed layout-read continuation")
        try:
            return layout_read_contract(version, args.api)
        except ValueError as exc:
            raise GatewayInputError(str(exc)) from exc
    if (
        args.command == "request-schema"
        and capability is not None
        and capability.preferred_route == "fixed_command"
    ):
        return fixed_command_route_payload(capability)
    if args.command == "request-schema" and args.api in UNDO_GROUP_MEMBER_URIS:
        raise GatewayInputError(
            f"{args.api} is a compound Undo member and has no standalone "
            "public request; use operation-schema waapi.undoGroup."
        )
    build_contract = core_business_schema_builder(args.api, version)
    if build_contract is not None:
        if args.command == "request-schema":
            return _core_business_route_payload(
                version, args.api, contract=build_contract(args.api, version), design=args.design,
            )
        raise GatewayInputError(
            f"{args.api} uses its closed Core business declaration; "
            "typed field and container construction are not public"
        )
    if args.command != "request-schema" and args.api.startswith("ak."):
        if (
            capability is not None
            and capability.preferred_route == "fixed_command"
            and args.command not in capability.fixed_commands
        ):
            raise GatewayInputError(
                f"{args.api} uses its Gateway-owned fixed command: "
                f"{', '.join(capability.fixed_commands)}"
            )
    contract = public_typed_contract(version, args.api)
    if args.command == "request-schema":
        dedicated_zero = {
            "ak.wwise.debug.restartWaapiServers": "debug.restartWaapiServers",
            "ak.wwise.debug.testAssert": "debug.testAssert",
            "ak.wwise.debug.testCrash": "debug.testCrash",
        }.get(args.api)
        if dedicated_zero is not None:
            raise GatewayInputError(
                "This dangerous host control uses operation-schema "
                f"{dedicated_zero} as its single business entry."
            )
        if args.design and contract.effect == "read":
            raise GatewayInputError("Design Preview is reserved for proposed changes.")
        return contract.as_gateway_payload(design=args.design)
    return disclose_typed_container(args, contract=contract)
