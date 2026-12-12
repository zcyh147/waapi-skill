"""Bind typed inputs before connection and dispatch reads or immutable previews."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from . import gateway_dispatch
from .authoring_layout import LAYOUT_READ_URIS
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .capabilities import CapabilityCatalog, CapabilityRecord
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import live_authoring_api_boundary, live_capability
from .gateway_config import resolve_catalog_versions
from .gateway_errors import GatewayInputError
from .gateway_project_reads import status_wwise_summary
from .gateway_reflection import REFLECTION_INVENTORY_CALLS, normalize_reflection_inventory_result
from .gateway_request_schema import core_business_schema_builder
from .gateway_response import dispatch_call_summary
from .gateway_transaction_preview import create_transaction_preview
from .gateway_transport import GatewayConnection
from .metadata_discovery import ReadCall
from .operation_registry import (
    INLINE_TYPED_INPUT_MODE,
    OPERATION_REQUEST_CONTRACT,
    operation_input_mode,
    operation_request_schema_digest,
)
from .typed_operations import TypedOperationInputError, materialize_inline_operation_request
from .typed_requests import (
    MaterializedTypedRequest,
    TypedRequestFact,
    materialize_typed_request,
    request_contract,
)


def _require_typed_route(api: str) -> None:
    from .edit_history_contracts import HISTORY_VERSIONS

    if api in HISTORY_VERSIONS:
        raise GatewayInputError("Standalone history uses its closed Core business Draft with explicit latest_project_history scope")
    if api in LAYOUT_READ_URIS:
        raise GatewayInputError("Layout reads use the closed layout-read continuation")


def preflight_typed_request_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Bind all typed facts to one exact packaged schema before connecting."""

    versions = resolve_catalog_versions(args, env=env)
    if len(versions) != 1:
        raise GatewayInputError("typed-call requires one exact Wwise version")
    _require_typed_route(args.api)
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


def dispatch_typed_call(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    metadata_cached_read_call: Callable[..., ReadCall],
) -> dict[str, Any]:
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
            metadata_cached_read_call=metadata_cached_read_call,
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
    return _dispatch_typed_read(
        typed_request,
        capability,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
        common=common,
        zero_input=False,
    )


def preflight_typed_zero_input(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
) -> None:
    """Bind a zero-input read to its exact generated schema before connecting."""

    versions = resolve_catalog_versions(args, env=env)
    if len(versions) != 1:
        raise GatewayInputError("typed-zero-call requires one configured Wwise version")
    _require_typed_route(args.api)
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


def dispatch_typed_zero_call(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    metadata_cached_read_call: Callable[..., ReadCall],
) -> dict[str, Any]:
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
            metadata_cached_read_call=metadata_cached_read_call,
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
    return _dispatch_typed_read(
        typed_request,
        capability,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
        common=common,
        zero_input=True,
    )


def _dispatch_typed_read(
    typed_request: MaterializedTypedRequest,
    capability: CapabilityRecord,
    *,
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    zero_input: bool,
) -> dict[str, Any]:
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
    inventory = None
    if zero_input and result.get("ok") and typed_request.uri in REFLECTION_INVENTORY_CALLS:
        inventory = normalize_reflection_inventory_result(
            typed_request.uri, result, version=detected_version,
        )
    payload: dict[str, Any] = {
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
            "result": result_validation.as_dict() if result_validation else None,
        },
    }
    if zero_input:
        payload["typed_request"]["business_values_required"] = False
        payload["inventory"] = inventory
    if inventory is not None:
        payload["reflection_context"] = status_wwise_summary(live_info)
        payload["agent_result"] = inventory
    else:
        payload["agent_result"] = result.get("result") if result.get("ok") else None
    return payload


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


def dispatch_typed_operation(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    metadata_cached_read_call: Callable[..., ReadCall],
) -> dict[str, Any]:
    return create_transaction_preview(
        args.typed_operation_request,
        args=args,
        metadata_cached_read_call=metadata_cached_read_call,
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
