"""Bounded schema reads and live function/topic inventory comparisons."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from . import gateway_dispatch
from .builders.schema import validate_semantic_payload, validate_semantic_result
from .capabilities import CapabilityCatalog, CapabilityNotFoundError
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import live_capability, unreflected_interface_payload
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_project_reads import status_wwise_summary
from .gateway_response import dispatch_call_summary, strict_call_result_mapping
from .gateway_transport import GatewayConnection
from .host_ui_debug_business import materialize_waapi_schema_read_args


REFLECTION_INVENTORY_CALLS = {
    "ak.wwise.waapi.getFunctions": ("functions", "function"),
    "ak.wwise.waapi.getTopics": ("topics", "topic"),
}
MAX_REFLECTION_INVENTORY_ITEMS = 4096
MAX_REFLECTION_URI_BYTES = 512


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


def dispatch_waapi_schema(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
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
