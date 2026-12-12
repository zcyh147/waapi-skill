"""Dispatch the bounded read-only expression and project its declared outputs."""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from . import gateway_dispatch
from .builders.query import ADVANCED_QUERY_CONTRACT, build_advanced_object_get_query
from .dispatcher import WwiseDispatcher
from .gateway_query_pages import _finish_object_query_result
from .gateway_query_projection import (
    _project_query_business_rows,
    _query_incomplete_identity_observation,
    _query_mutation_selection,
)
from .gateway_query_related import _prepare_query_related_outputs, _prepare_root_field_conditions
from .gateway_response import dispatch_call_summary, strict_object_get_rows
from .gateway_transport import GatewayConnection


def dispatch_advanced_object_query(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any]:
    root_conditions = (_prepare_root_field_conditions(args,args.advanced_waql,
        connection=connection,detected_version=detected_version,dispatcher=dispatcher)
        if args.query_field_conditions else None)
    def related_advanced_preview(fields):
        if root_conditions is not None:
            return root_conditions.preview(fields)
        return build_advanced_object_get_query({"contract": ADVANCED_QUERY_CONTRACT,
            "waql": args.advanced_waql, "return": list(fields), "max_results": args.max_results},
            version=detected_version, platform=args.query_platform, language=args.query_language)
    clarification = _prepare_query_related_outputs(args, build_preview=related_advanced_preview,
        connection=connection, detected_version=detected_version, dispatcher=dispatcher)
    if clarification is not None:
        return {"ok": True, "status": "needs_clarification", **common, "query_layer": "advanced-native-waql", "agent_result": clarification}
    advanced_preview = related_advanced_preview(args.query_return_fields)
    envelope = advanced_preview.envelope
    maximum_rows = int(
        advanced_preview.envelope.metadata["query_bound"]["value"]
    )
    result = gateway_dispatch.dispatch(
        dispatcher,
        envelope.uri,
        connection=connection,
        version=detected_version,
        args=envelope.args,
        options=envelope.options,
        exact_object_lookup=False,
    )
    rows = (
        strict_object_get_rows(
            result,
            command="query-object --advanced-waql",
            maximum_rows=maximum_rows,
        )
        if result.get("ok")
        else []
    )
    business_rows = (
        _project_query_business_rows(args, rows) if result.get("ok") else []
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
        "query_layer": "advanced-native-waql",
        "query_contract": ADVANCED_QUERY_CONTRACT,
        "semantic_preview": advanced_preview.as_dict(),
        "query_bound": {
            "mode": "gateway-appended-take",
            "value": maximum_rows,
        },
        "call": dispatch_call_summary(result),
        "count": len(rows) if result.get("ok") else None,
        "limit_reached": (
            len(rows) == maximum_rows if result.get("ok") else None
        ),
        "objects": business_rows if result.get("ok") else None,
        **_query_incomplete_identity_observation(result, business_rows),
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
