"""Dispatch object queries, preserving the resolved source through the final live read."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from . import gateway_dispatch
from .builders.query import build_object_get_query
from .dispatcher import WwiseDispatcher
from .gateway_contracts import OBJECT_GET_URI
from .gateway_errors import GatewayResultShapeError
from .gateway_identity import _canonical_guid
from .gateway_query_active_source import dispatch_active_source_query
from .gateway_query_advanced import dispatch_advanced_object_query
from .gateway_query_fields import (
    _bind_custom_kind_from_live_types,
    _bind_query_custom_fields_from_live_metadata,
)
from .gateway_query_identity import (
    _canonical_exact_query_request,
    _query_bound_summary,
    _query_result_maximum,
    _require_exact_identity_return_field,
    _require_explicit_query_bound,
    validate_exact_query_identity,
    validate_query_business_view_result,
)
from .gateway_query_input import typed_query_predicates
from .gateway_query_originals import (
    dispatch_original_file_reference_match,
    original_file_reference_match_requested,
)
from .gateway_query_pages import _finish_object_query_result, prepare_query_observation
from .gateway_query_projection import (
    _project_query_business_rows,
    _query_business_continuations,
    _query_incomplete_identity_observation,
    _query_mutation_selection,
)
from .gateway_query_related import _prepare_query_related_outputs, _prepare_root_field_conditions
from .gateway_response import dispatch_call_summary, strict_object_get_rows
from .gateway_transport import GatewayConnection
from .object_query_schema import SELECTED_REQUIRED_RETURN_FIELDS


def dispatch_object_query(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    page = prepare_query_observation(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
        common=common,
    )
    if page is not None:
        return page
    if getattr(args, "advanced_query_preview", None) is not None:
        return dispatch_advanced_object_query(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
        )
    if original_file_reference_match_requested(args):
        return dispatch_original_file_reference_match(
            args,
            connection=connection,
            detected_version=detected_version,
            dispatcher=dispatcher,
            common=common,
        )
    source_resolution = None
    if args.short_id is not None:
        source_call = gateway_dispatch.dispatch(dispatcher, OBJECT_GET_URI, connection=connection, version=detected_version,
            args=args.short_id_query_args,
            options=args.short_id_query_options, exact_object_lookup=False)
        if not source_call.get("ok"):
            return {"ok": False, "status": "error", **common, "call": dispatch_call_summary(source_call), "agent_result": None}
        source_rows = strict_object_get_rows(source_call, command="query-object --short-id", maximum_rows=65)
        if any(not _canonical_guid(row.get("id")) for row in source_rows):
            raise GatewayResultShapeError("Short ID source returned a malformed canonical GUID",
                details={"native_observation": source_call["result"], "call": dispatch_call_summary(source_call)})
        ids = [row["id"].upper() for row in source_rows]
        if len(set(ids)) != len(ids):
            raise GatewayResultShapeError("Short ID source returned duplicate canonical GUIDs",
                details={"native_observation": source_call["result"], "call": dispatch_call_summary(source_call)})
        source_resolution = {"source": "short-id", "short_id": args.short_id, "business_kind": args.short_id_kind, "candidate_count": len(ids),
            "complete": len(ids) < 65, "mutation_authority": False, "call": dispatch_call_summary(source_call)}
        if len(ids) >= 65 or (len(ids) > 1 and args.query_custom_field_meanings):
            return {"ok": True, "status": "needs_clarification", **common, "source_resolution": source_resolution,
                "agent_result": {"candidates": source_rows[:64], "complete": len(ids) < 65, "mutation_authority": False,
                    "reason": "short_id_source_limit_reached" if len(ids) >= 65 else "custom_fields_require_one_exact_guid",
                    "repair": "Select a canonical candidate GUID and use query-object --exact-id with the requested read options."}}
        if not ids:
            return {"ok": True, "status": "ok", **common, "source_resolution": source_resolution,
                    "query_bound": _query_bound_summary(args), "count": 0, "objects": [], "agent_result": []}
        args.object_ids = tuple(ids) if len(ids) > 1 else None
        args.object_id = ids[0] if len(ids) == 1 else None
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
            "query_layer": "business-declaration",
            "agent_result": custom_kind_clarification,
        }
    custom_field_clarification = _bind_query_custom_fields_from_live_metadata(
        args,
        connection=connection,
        detected_version=detected_version,
        dispatcher=dispatcher,
    )
    if custom_field_clarification is not None:
        return {
            "ok": True,
            "status": "needs_clarification",
            **common,
            "query_layer": "business-declaration",
            "agent_result": custom_field_clarification,
        }
    where = typed_query_predicates(args)
    root_conditions = None
    if args.query_field_conditions:
        source = build_object_get_query(path=args.path,object_id=args.object_id,object_ids=args.object_ids,
            type=args.object_type,search=args.search,query=args.query,where=where,
            select=tuple(args.select or ()),return_fields=SELECTED_REQUIRED_RETURN_FIELDS,version=detected_version,
            platform=args.query_platform,language=args.query_language)
        root_conditions = _prepare_root_field_conditions(args,source.envelope.args['waql'],
            connection=connection,detected_version=detected_version,dispatcher=dispatcher)
    def related_business_preview(fields):
        if root_conditions is not None:
            return root_conditions.preview(fields)
        return build_object_get_query(path=args.path, object_id=args.object_id, object_ids=args.object_ids,
            type=args.object_type, search=args.search, query=args.query, where=where,
            select=tuple(args.select or ()), take=args.take, return_fields=fields, version=detected_version,
            platform=args.query_platform, language=args.query_language)
    clarification = _prepare_query_related_outputs(args, build_preview=related_business_preview,
        connection=connection, detected_version=detected_version, dispatcher=dispatcher)
    if clarification is not None:
        return {"ok": True, "status": "needs_clarification", **common, "query_layer": "business-declaration", "agent_result": clarification}
    return_fields = args.query_return_fields
    _require_exact_identity_return_field(args, return_fields)
    if getattr(args, "query_derived_outputs", ()):
        return dispatch_active_source_query(
            args,
            env=env,
            connection=connection,
            detected_version=detected_version,
            live_info=live_info,
            dispatcher=dispatcher,
            common=common,
            where=where,
            root_conditions=root_conditions,
            return_fields=return_fields,
        )
    preview = related_business_preview(return_fields)
    _require_explicit_query_bound(args)
    envelope = preview.envelope
    result = gateway_dispatch.dispatch(
        dispatcher,
        envelope.uri,
        connection=connection,
        version=detected_version,
        args=envelope.args,
        options=envelope.options,
        exact_object_lookup=_canonical_exact_query_request(args),
    )
    rows = (
        strict_object_get_rows(
            result,
            command="query-object",
            maximum_rows=_query_result_maximum(args),
        )
        if result.get("ok")
        else []
    )
    if result.get("ok"):
        if args.short_id is not None and not args.select and any(row["id"].upper() not in ids for row in rows):
            raise GatewayResultShapeError("Short ID final read returned a GUID outside the resolved source",
                details={"native_observation": result["result"], "source_resolution": source_resolution,
                         "call": dispatch_call_summary(result)}, error_code="SHORT_ID_CANDIDATE_DRIFT")
        validate_exact_query_identity(args, rows, native_result=result)
        validate_query_business_view_result(args, rows)
    business_rows = (
        _project_query_business_rows(args, rows) if result.get("ok") else []
    )
    continuations = (
        _query_business_continuations(args, business_rows)
        if result.get("ok")
        else []
    )
    mutation_selection = (
        _query_mutation_selection(args, business_rows)
        if result.get("ok")
        else None
    )
    query_payload = {
        "ok": bool(result.get("ok")),
        "status": "ok" if result.get("ok") else "error",
        **common,
        **({"source_resolution": source_resolution} if source_resolution is not None else {}),
        "semantic_preview": preview.as_dict(),
        "query_bound": _query_bound_summary(args),
        "call": dispatch_call_summary(result),
        "count": len(rows) if result.get("ok") else None,
        "objects": business_rows if result.get("ok") else None,
        **_query_incomplete_identity_observation(result, business_rows),
        **({"continuations": continuations} if continuations else {}),
        **(
            {"mutation_selection": mutation_selection}
            if mutation_selection is not None
            else {}
        ),
        "agent_result": business_rows if result.get("ok") else None,
    }
    return _finish_object_query_result(args, query_payload, native=result,
        env=env, connection=connection, detected_version=detected_version, dispatcher=dispatcher,
        common=common, live_info=live_info)
