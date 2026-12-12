"""Deliver live metadata type and Media Pool field inventories with scoped continuations."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from . import gateway_copy, gateway_dispatch
from .builders.common import SemanticValidationError
from .builders.schema import validate_semantic_result
from .dispatcher import WwiseDispatcher
from .gateway_boundaries import live_capability
from .gateway_config import selected_connection_binding
from .gateway_encoding import probe_gateway_json_document_size
from .gateway_errors import GatewayResultShapeError
from .gateway_metadata_reads import metadata_call_evidence_projection
from .gateway_reads import transaction_read_call
from .gateway_response import dispatch_call_summary
from .gateway_transport import GatewayConnection


def dispatch_media_pool_fields(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    from wwise_waapi.media_pool_field_discovery import browse_media_pool_fields
    from wwise_waapi.metadata_discovery import MetadataDiscoveryError
    api = "ak.wwise.core.mediaPool.getFields"
    capability = live_capability(detected_version, api, live_info=live_info)
    result = gateway_dispatch.dispatch(dispatcher, api, connection=connection, version=detected_version, args={}, options={},
        result_limit_bytes=int(capability.execution_contract["result_limit_bytes"]),
        operation_timeout=float(capability.execution_contract["timeout_seconds"]))
    base = {**common, "operation": args.operation, "metadata_authority": "live-waapi", "call": dispatch_call_summary(result)}
    if not result.get("ok"):
        return {"ok": False, "status": "error", **base, "agent_result": None}
    filters = [token for meaning in args.queries or () for token in ("--meaning", meaning)]
    page_size, fragment_size = args.page_size, 2048
    while True:
        try:
            validate_semantic_result(api, result["result"], version=detected_version)
            fields = browse_media_pool_fields(result["result"], context={"configuration": selected_connection_binding(env),
                "endpoint": common["endpoint"], "version": detected_version, "live_info": live_info},
                meanings=args.queries or (), page=args.page, page_size=page_size,
                selection=args.selection, detail_page=args.detail_page, fragment_size=fragment_size)
            if fields.get("next_page"):
                fields["next_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "media-pool-fields", *filters,
                    "--page-size", str(args.page_size), "--page", fields["next_page"]])
            for field in fields.get("fields", []):
                if field.get("detail_required"):
                    field["next_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "media-pool-fields", *filters,
                        "--selection", field["selection"]])
            if fields.get("next_detail_page"):
                fields["next_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "media-pool-fields", *filters,
                    "--selection", args.selection, "--detail-page", fields["next_detail_page"]])
            if probe_gateway_json_document_size({**base, "agent_result": fields}, 28 * 1024) == "ok":
                break
            if args.selection is not None and fragment_size > 1:
                fragment_size //= 2
            elif args.selection is None and page_size > 1:
                page_size -= 1
            else:
                raise MetadataDiscoveryError("DISCOVERY_RESULT_LIMIT_EXCEEDED", "The complete Media Pool field page and continuation exceed the bounded output")
        except (SemanticValidationError, MetadataDiscoveryError) as exc:
            evidence = {"call": dispatch_call_summary(result)}
            if probe_gateway_json_document_size(result["result"], 64 * 1024) == "ok":
                evidence["native_observation"] = result["result"]
            else:
                evidence["native_observation_boundary"] = {"complete": False, "inline_limit_bytes": 64 * 1024,
                    "evidence_path": result.get("evidence_path")}
            raise GatewayResultShapeError(str(exc), details=evidence,
                error_code=getattr(exc, "error_code", "MEDIA_POOL_FIELDS_INVALID")) from exc
    return {"ok": True, "status": "partial" if fields.get("projection_complete") is False else "ok", **base, "agent_result": fields}


def dispatch_metadata_types(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    from wwise_waapi.metadata_discovery import browse_metadata_types
    metadata_calls: list[dict[str, Any]] = []
    filters = [token for meaning in args.queries or () for token in ("--meaning", meaning)]
    def decorate_types(page):
        if page.get("next_page"):
            page["next_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "types", *filters, "--page-size", str(args.page_size), "--page", page["next_page"]])
        for row in page["types"]:
            if row.get("details_complete") is False or row.get("name") == "Language":
                # Cover the admitted 64-row Project inventory and any
                # additional native Language rows within the public cap.
                maximum = "1000" if row.get("name") == "Language" else "20"
                row["query_command"] = gateway_copy.transaction_next_command("query-object", ["query-object", "--type-selection", row["selection"], "--max-results", maximum])
            if row.get("details_complete") is False:
                row["detail_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "types", "--selection", row["selection"]])
                if isinstance(row.get("classId"), int):
                    row["fields_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "list", "--type-selection", row["selection"]])
    result = browse_metadata_types(
        read_call=transaction_read_call(dispatcher, connection=connection, version=detected_version, call_sink=metadata_calls),
        context={"endpoint": dict(common["endpoint"]), "version": detected_version, "live_info": dict(live_info)},
        meanings=args.queries or (), page=args.page, page_size=args.page_size,
        selection=args.selection, detail_page=args.detail_page, decorate=decorate_types,
    )
    if args.selection is not None:
        from wwise_waapi.metadata_detail import fit_detail_continuations
        def decorate_type_detail(page):
            if page.get("next_detail_page"):
                page["next_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "types", "--selection", args.selection, "--detail-page", page["next_detail_page"]])
        result = fit_detail_continuations(result, decorate_type_detail)
    return {"ok": True, "status": "ok", **common, "operation": args.operation,
            "metadata_authority": "live-waapi", **metadata_call_evidence_projection(metadata_calls), "agent_result": result}
