"""Resolve the Wwise 2021.1 Active Source within query call, time and byte limits."""

from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence

from . import gateway_dispatch
from .builders.query import MAX_QUERY_TAKE
from .canonical import canonical_json_bytes
from .dispatcher import WwiseDispatcher
from .gateway_config import selected_connection_binding
from .gateway_contracts import MAX_GATEWAY_RESULT_JSON_BYTES
from .gateway_errors import GatewayResultShapeError
from .gateway_query_identity import (
    _query_bound_summary,
    _query_result_maximum,
    _require_explicit_query_bound,
    validate_exact_query_identity,
    validate_query_business_view_result,
)
from .gateway_query_pages import _finish_object_query_result
from .gateway_query_projection import (
    _project_query_business_rows,
    _query_business_continuations,
    _query_incomplete_identity_observation,
    _query_mutation_selection,
)
from .gateway_response import dispatch_call_summary
from .gateway_transport import GatewayConnection


def dispatch_active_source_query(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    where: Any,
    root_conditions: Any,
    return_fields: Sequence[str],
) -> dict[str, Any]:
    from wwise_waapi.object_query_active_source import ActiveSourceQueryError, resolve_2021_active_source
    from wwise_waapi.object_query_related_runtime import RelatedQueryError
    _require_explicit_query_bound(args)
    broad = root_conditions is not None or not ((args.object_id is not None or args.path is not None) and not args.select and not where)
    selector = ({"object_id": args.object_id} if args.object_id is not None else {"path": args.path})
    if broad:
        selector = {"path": args.path, "object_id": args.object_id, "object_ids": args.object_ids,
            "type": args.object_type, "search": args.search, "query": args.query,
            "where": where, "select": tuple(args.select or ()), "take": args.take}
    read_limit = 40 if broad else 10
    calls = []
    observed_bytes = 0
    configuration = selected_connection_binding(env)
    def read_active_source(api, native_args, native_options):
        nonlocal observed_bytes
        if len(calls) >= read_limit:
            raise GatewayResultShapeError("Active-source observation exceeded its owned read budget",
                details={"completed_calls": len(calls), "limit_calls": read_limit,
                         "observed_bytes": observed_bytes},
                error_code="ACTIVE_SOURCE_OBSERVATION_INCOMPLETE")
        if root_conditions is not None:
            try:
                observed = root_conditions.read(api,native_args,native_options)
            except RelatedQueryError as exc:
                raise GatewayResultShapeError(str(exc),details=exc.details,error_code=exc.code) from exc
            call = {'ok':True,'result':observed,**args.query_related_read_evidence[-1]['call']}
        else:
            call = gateway_dispatch.dispatch(dispatcher, api, connection=connection, version=detected_version,
                args=native_args, options=native_options)
        result_bytes = len(canonical_json_bytes(call.get("result")))
        if result_bytes > read_limit * MAX_GATEWAY_RESULT_JSON_BYTES - observed_bytes:
            raise GatewayResultShapeError("Active-source observation exceeded its aggregate byte budget",
                details={"completed_calls": len(calls), "observed_bytes": observed_bytes},
                error_code="ACTIVE_SOURCE_OBSERVATION_INCOMPLETE")
        observed_bytes += result_bytes
        calls.append(dispatch_call_summary(call))
        if not call.get("ok"):
            raise GatewayResultShapeError("Active-source observation failed", details={"calls": calls},
                error_code="ACTIVE_SOURCE_OBSERVATION_FAILED")
        return call["result"]
    try:
        native_rows, preview, source_proof, project_observation = resolve_2021_active_source(read=read_active_source,
            selector=selector, broad=broad,
            selector_preview=(lambda fields,view: root_conditions.preview(fields,view=view)) if root_conditions is not None else None,
            maximum_rows=_query_result_maximum(args) or MAX_QUERY_TAKE,
            platform=args.query_platform, language=args.query_language,
            return_fields=tuple(return_fields), live_info=live_info,
            project_before=getattr(args, "query_project_observation", None))
    except ActiveSourceQueryError as exc:
        raise GatewayResultShapeError(str(exc), details={"calls": calls, "native_absence_proven": False, **exc.details},
            error_code=exc.code) from exc
    if configuration != selected_connection_binding(env):
        raise GatewayResultShapeError("Query configuration changed",
            details={"reason": "configuration_changed", "completed_calls": len(calls)},
            error_code="ACTIVE_SOURCE_OBSERVATION_CHANGED")
    connection.deadline.require_remaining("complete active-source observation")
    args.query_project_observation = project_observation
    validate_exact_query_identity(args, native_rows)
    validate_query_business_view_result(args, native_rows)
    business_rows = _project_query_business_rows(args, native_rows)
    query_payload = {"ok": True, "status": "ok", **common, "semantic_preview": preview.as_dict(),
        "query_bound": _query_bound_summary(args), "calls": calls, "active_source_resolution": source_proof,
        "count": len(business_rows), "objects": business_rows,
        **_query_incomplete_identity_observation({"result": {"return": native_rows}}, business_rows),
        **({"mutation_selection": selection} if (selection := _query_mutation_selection(args, business_rows)) else {}),
        "agent_result": business_rows}
    continuations = _query_business_continuations(args, business_rows)
    if continuations:
        terminal_result = query_payload.pop("agent_result")
        query_payload["continuations"] = continuations
        query_payload["agent_result"] = terminal_result
    return _finish_object_query_result(args, query_payload,
        native={"result": {"return": native_rows, "active_source_resolution": source_proof}},
        env=env, connection=connection, detected_version=detected_version,
        dispatcher=dispatcher, common=common, live_info=live_info)
