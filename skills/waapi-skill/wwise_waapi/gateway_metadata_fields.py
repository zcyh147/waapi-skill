"""Resolve scoped field discovery, selection, list pages and live property state."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping, Sequence

from . import gateway_copy, gateway_dispatch
from .builders.common import SemanticValidationError
from .builders.metadata import MetadataBuilder, parse_is_property_enabled_result
from .dispatcher import WwiseDispatcher
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_metadata_reads import (
    metadata_call_evidence_projection,
    prepare_read_only_metadata_cache_state_directory,
)
from .gateway_query_fields import _bind_custom_kind_from_live_types
from .gateway_reads import current_project, transaction_read_call
from .gateway_response import dispatch_call_summary
from .gateway_transport import GatewayConnection
from .metadata_discovery import (
    DEFAULT_METADATA_DISCOVERY_LIMIT,
    MetadataDiscoveryResult,
    ReadCall,
    discover_metadata,
)
from .operation_contracts import OperationContractError


def dispatch_scoped_metadata(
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
    custom_kind_clarification = _bind_custom_kind_from_live_types(
        args,
        connection=connection,
        detected_version=detected_version,
        dispatcher=dispatcher,
        context={"endpoint": dict(common["endpoint"]), "version": detected_version, "live_info": dict(live_info)},
    )
    if custom_kind_clarification is not None:
        return {
            "ok": True,
            "status": "needs_clarification",
            **common,
            "operation": args.operation,
            "metadata_authority": "live-waapi",
            "agent_result": custom_kind_clarification,
        }
    metadata_calls: list[dict[str, Any]] = []
    read_call = transaction_read_call(
        dispatcher,
        connection=connection,
        version=detected_version,
        call_sink=metadata_calls,
    )
    project: Mapping[str, Any] | None
    try:
        project, _project_call = current_project(
            dispatcher,
            connection=connection,
            version=detected_version,
            allow_none=True,
        )
    except (
        GatewayInputError,
        GatewayResultShapeError,
        OperationContractError,
    ):
        # Project/session binding is a cache optimization for this
        # read-only command.  A failed probe must not prevent the
        # authoritative live metadata reads below.
        project = None
    state_dir = prepare_read_only_metadata_cache_state_directory(
        args,
        env=env,
        project=project,
    )
    read_call = metadata_cached_read_call(
        read_call,
        connection=connection,
        version=detected_version,
        live_info=live_info,
        project=project,
        state_dir=state_dir,
    )
    if args.operation in {"list", "detail"}:
        return _dispatch_field_list(
            args,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
            project=project,
            metadata_calls=metadata_calls,
        )
    selected_state = None
    if args.operation == "property-state" and args.selection is not None:
        from wwise_waapi.metadata_discovery import browse_metadata
        selected_state = browse_metadata(
            read_call=transaction_read_call(dispatcher, connection=connection, version=detected_version, call_sink=metadata_calls),
            context={"endpoint": dict(common["endpoint"]), "version": detected_version, "live_info": dict(live_info), "project": project},
            object=args.object, selection=args.selection, complete_detail=True, project_detail=False,
        )
        discovery = None
    else:
        discovery = discover_metadata(
            read_call=read_call,
            queries=tuple(args.queries),
            object_type=args.object_type,
            class_id=args.class_id,
            object=args.object,
            limit=(
                DEFAULT_METADATA_DISCOVERY_LIMIT
                if args.limit is None
                else args.limit
            ),
        )
    if args.operation == "discover":
        return _discovery_payload(
            args,
            detected_version=detected_version,
            live_info=live_info,
            common=common,
            project=project,
            metadata_calls=metadata_calls,
            discovery=discovery,
        )
    candidates = (({"name": selected_state["selected_field_token"], "kind": selected_state["selected_field_kind"]},)
                  if selected_state is not None else tuple(discovery.candidates))
    return _dispatch_property_state(
        args,
        connection=connection,
        detected_version=detected_version,
        dispatcher=dispatcher,
        common=common,
        metadata_calls=metadata_calls,
        candidates=candidates,
        selected_state=selected_state,
    )


def _dispatch_field_list(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    project: Mapping[str, Any] | None,
    metadata_calls: list[dict[str, Any]],
) -> dict[str, Any]:
    from wwise_waapi.metadata_discovery import browse_metadata
    if args.metadata_type_selection is not None:
        from wwise_waapi.metadata_discovery import resolve_metadata_type_selection
        args.class_id = resolve_metadata_type_selection(
            read_call=transaction_read_call(dispatcher, connection=connection, version=detected_version, call_sink=metadata_calls),
            context={"endpoint": dict(common["endpoint"]), "version": detected_version, "live_info": dict(live_info)},
            selection=args.metadata_type_selection)
    result = browse_metadata(
        read_call=transaction_read_call(dispatcher, connection=connection, version=detected_version, call_sink=metadata_calls),
        context={"endpoint": dict(common["endpoint"]), "version": detected_version, "live_info": dict(live_info), "project": project},
        object_type=args.object_type, class_id=args.class_id, object=args.object,
        page_size=args.page_size, page=args.page, selection=args.selection,
        complete_detail=True, detail_page=args.detail_page, detail_view=args.detail_view, detail_item=args.detail_item,
    )
    scope_argv = []
    if args.metadata_type_selection is not None:
        scope_argv.extend(["--type-selection", args.metadata_type_selection])
    for flag, value in (("--kind", args.metadata_semantic_kind), ("--custom-kind", args.metadata_custom_kind_meaning), ("--exact-id", args.metadata_exact_id)):
        if value is not None:
            scope_argv.extend([flag, value])
    for segment in args.metadata_path_segments or []:
        scope_argv.extend(["--path-segment", segment])
    if result.get("next_page"):
        result["next_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "list", *scope_argv, "--page-size", str(args.page_size), "--page", result["next_page"]])
    def continue_detail(target, view, item=None):
        extra = ["--detail-item", str(item)] if item is not None else []
        if target.get("next_detail_page"):
            target["next_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "detail", *scope_argv, "--selection", args.selection, "--detail-view", view, *extra, "--detail-page", target["next_detail_page"]])
        if target.get("detail_required"):
            target["next_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "detail", *scope_argv, "--selection", args.selection, "--detail-view", target["detail_view"], "--detail-item", str(target["detail_item"])])
        for row in target.get("items", []):
            if isinstance(row, Mapping) and row.get("detail_required"):
                continue_detail(row, row["detail_view"], row["detail_item"])
    def decorate_detail(page):
        continue_detail(page, args.detail_view, args.detail_item)
        for key in ("choices", "dependency_page"):
            continue_detail(page["field"][key], page["field"][key]["detail_view"])
    if "field" in result:
        from wwise_waapi.metadata_detail import fit_detail_continuations
        result = fit_detail_continuations(result, decorate_detail)

    return {"ok": True, "status": "ok", **common, "operation": args.operation,
            "metadata_authority": "live-waapi", **metadata_call_evidence_projection(metadata_calls),
            "agent_result": result}


def _discovery_payload(
    args: argparse.Namespace,
    *,
    detected_version: str,
    live_info: Mapping[str, Any],
    common: Mapping[str, Any],
    project: Mapping[str, Any] | None,
    metadata_calls: list[dict[str, Any]],
    discovery: MetadataDiscoveryResult,
) -> dict[str, Any]:
    payload = {
        "ok": True,
        "status": "ok",
        **common,
        "operation": args.operation,
        "metadata_authority": "live-waapi",
        **metadata_call_evidence_projection(metadata_calls),
    }
    projected = discovery.as_dict(detail=False)
    detail_candidates = [row for row in projected["candidates"] if row.get("metadata_details_complete") is False]
    if detail_candidates:
        selections = discovery.detail_selections(
            [row["name"] for row in detail_candidates],
            context={"endpoint": dict(common["endpoint"]), "version": detected_version, "live_info": dict(live_info), "project": project},
        )
        scope_argv = []
        for flag, value in (("--kind", args.metadata_semantic_kind), ("--custom-kind", args.metadata_custom_kind_meaning), ("--exact-id", args.metadata_exact_id)):
            if value is not None:
                scope_argv.extend([flag, value])
        for segment in args.metadata_path_segments or []:
            scope_argv.extend(["--path-segment", segment])
        for candidate in detail_candidates:
            candidate["next_command"] = gateway_copy.transaction_next_command("metadata", ["metadata", "detail", *scope_argv, "--selection", selections[candidate["name"]], "--detail-view", "choices" if candidate["metadata"].get("restriction", {}).get("type") == "enum" else "dependencies"])
    payload["agent_result"] = projected
    return payload


def _dispatch_property_state(
    args: argparse.Namespace,
    *,
    connection: GatewayConnection,
    detected_version: str,
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    metadata_calls: list[dict[str, Any]],
    candidates: Sequence[Mapping[str, Any]],
    selected_state: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if len(candidates) != 1:
        return {
            "ok": True,
            "status": "needs_clarification",
            **common,
            "operation": args.operation,
            "metadata_authority": "live-waapi",
            **metadata_call_evidence_projection(metadata_calls),
            "agent_result": {
                "meaning": args.queries[0],
                "candidate_count": len(candidates),
                "candidates": [
                    {
                        "field": candidate.get("name"),
                        "display_name": (
                            candidate.get("metadata", {})
                            .get("display", {})
                            .get("name")
                            if isinstance(candidate.get("metadata"), Mapping)
                            else None
                        ),
                    }
                    for candidate in candidates
                ],
                "repair": (
                    "refine --meaning until exactly one live field matches"
                ),
            },
        }
    field_name = candidates[0].get("name")
    field_kind = candidates[0].get("kind")
    if not isinstance(field_name, str) or not field_name:
        raise GatewayResultShapeError(
            "metadata property-state discovery returned an invalid field.",
            details={"operation": args.operation},
            error_code="INVALID_METADATA_RESULT",
        )
    if field_kind not in {"property", "reference"}:
        raise GatewayResultShapeError("Selected metadata does not certify a property or reference.",
            details={"selection": args.selection, "kind": field_kind}, error_code="INVALID_METADATA_RESULT")
    if field_kind != "property":
        return {
            "ok": True,
            "status": "needs_clarification",
            **common,
            "operation": args.operation,
            "metadata_authority": "live-waapi",
            **metadata_call_evidence_projection(metadata_calls),
            "agent_result": {
                **({"selection": args.selection, "scope": selected_state["scope"]} if selected_state is not None else {"meaning": args.queries[0]}),
                "platform": args.platform, "mutation_authority": False,
                "candidate_count": 1,
                "candidates": [
                    {
                        "field": field_name,
                        "kind": field_kind,
                    }
                ],
                "repair": (
                    "This route certifies native property enabled state only. "
                    "For reference applicability use the operation Field/Preview evidence where supported; "
                    "no reference enabled state is certified here."
                ),
            },
        }
    preview = MetadataBuilder(version=detected_version).is_property_enabled(
        object=args.object,
        property=field_name,
        platform=args.platform,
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
    try:
        normalized = (
            parse_is_property_enabled_result(result.get("result")).as_dict()
            if result.get("ok") else None
        )
    except SemanticValidationError as exc:
        if selected_state is None:
            raise
        raise GatewayResultShapeError(str(exc), error_code="INVALID_METADATA_RESULT",
            details={"call": dispatch_call_summary(result), "native_result": result.get("result")}) from exc
    return {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **common,
        "operation": args.operation,
        "metadata_authority": "live-waapi",
        **metadata_call_evidence_projection(metadata_calls),
        "semantic_preview": preview.as_dict(),
        "call": dispatch_call_summary(result),
        "agent_result": (
            {
                **({"selection": args.selection, "scope": selected_state["scope"],
                    "field": field_name, "kind": field_kind, "mutation_authority": False,
                    "authority": "current_object_enabled_state_only; no prospective/default/write authority"}
                   if selected_state is not None else {"meaning": args.queries[0]}),
                "platform": args.platform,
                "enabled": normalized["enabled"],
            }
            if normalized is not None
            else None
        ),
    }
