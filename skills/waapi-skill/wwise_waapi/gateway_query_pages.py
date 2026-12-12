"""Restore, bind and deliver retained query results without repeating the original read."""

from __future__ import annotations

import argparse
import time
from typing import Any, Callable, Mapping

from . import gateway_copy, gateway_dispatch
from .canonical import canonical_sha256
from .dispatcher import WwiseDispatcher
from .gateway_config import (
    require_runtime_directory_outside_project,
    resolve_transaction_state_directory,
    selected_connection_binding,
)
from .gateway_connection import build_gateway_session_context
from .gateway_contracts import GET_PROJECT_INFO_URI, OBJECT_GET_URI
from .gateway_encoding import probe_gateway_json_document_size
from .gateway_errors import GatewayInputError, GatewayResultShapeError
from .gateway_query_originals import original_file_reference_match_requested
from .gateway_reads import (
    _opening_project_timeout_allows_read,
    _retained_read_get_info,
    _retained_read_has_session,
    _retained_read_host_scope,
    transaction_read_call,
)
from .gateway_response import (
    dispatch_call_summary,
    require_project_identity,
    require_single_result_row,
    strict_call_result_mapping,
    strict_object_get_rows,
)
from .gateway_transport import GatewayConnection
from .object_query_schema import MAX_QUERY_PAGE_BYTES


def preflight_query_page(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    original_argv: list[str],
    parse_args: Callable[[list[str]], argparse.Namespace],
) -> None:
    from wwise_waapi.object_query_result_pages import ObjectQueryPlanStore, QueryResultPageError, parse_offset
    if args.result_query is not None or args.result_page is not None:
        if args.result_query is None or args.result_page is None:
            raise GatewayInputError("Query projection requires both returned --result-query and --result-page")
        expected = parse_args(["query-object", "--result-query", args.result_query, "--result-page", args.result_page])
        expected.state_dir = args.state_dir
        if vars(expected) != vars(args):
            raise GatewayInputError("A query result continuation accepts only its returned handle/page and existing state directory")
        try:
            store = ObjectQueryPlanStore(resolve_transaction_state_directory(args, env=env))
            record = store.resolve(args.result_query)
            if "projection" not in record["plan"]:
                raise QueryResultPageError("This query plan predates retained observations; restart the original read")
            args.result_seal = canonical_sha256(record)
            args.result_offset, args.result_character = parse_offset(
                args.result_page, args.result_seal, record["plan"]["projection"]["payload"])
        except QueryResultPageError as exc:
            raise GatewayResultShapeError(str(exc),
                details={"native_query_dispatched": False, "restart_original_read": True},
                error_code=exc.code) from exc
        args.result_record = record
        args.detail = record["plan"]["projection"]["detail"]
    args.original_query_argv = original_argv


def prepare_query_observation(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
) -> dict[str, Any] | None:
    if getattr(args, "result_record", None) is not None:
        context = _query_result_context(args, env=env, connection=connection, detected_version=detected_version,
            dispatcher=dispatcher, common=common, live_info=live_info)
        if context != args.result_record["context"]:
            raise GatewayResultShapeError("Query configuration, project or host session changed; restart the original read",
                details={"native_query_dispatched": False, "restart_original_read": True},
                error_code="QUERY_RESULT_CONTINUATION_CHANGED")
        return _render_retained_object_query_page(args, args.result_record, env=env, seal=args.result_seal,
            offset=args.result_offset, character=args.result_character)
    if _retained_read_has_session(live_info) and not original_file_reference_match_requested(args):
        try:
            context = _query_result_context(args, env=env, connection=connection,
                detected_version=detected_version, dispatcher=dispatcher, common=common, live_info=live_info,
                before_read=True)
            if context is not None:
                args.query_origin_context_sha256 = canonical_sha256(context)
        except GatewayResultShapeError as exc:
            if exc.error_code == "TIMEOUT":
                raise
            # The direct read can still succeed. Without an initial
            # project witness its result cannot issue a reusable page.
    return None


def _query_result_context(args, *, env, connection, detected_version, dispatcher, common, live_info,
                          before_read=False):
    project_call = gateway_dispatch.dispatch(dispatcher, OBJECT_GET_URI if detected_version == "2021.1" else GET_PROJECT_INFO_URI,
        connection=connection, version=detected_version,
        **({"args": {"waql": "from type Project take 1"}, "options": {"return": ["id", "name", "type", "path", "filePath"]}}
           if detected_version == "2021.1" else {}))
    if not project_call.get("ok"):
        if before_read and _opening_project_timeout_allows_read(project_call, connection=connection):
            return None
        raise GatewayResultShapeError("Project identity could not be bound for the query continuation",
            details={"call": dispatch_call_summary(project_call)},
            error_code="TIMEOUT" if project_call.get("error_code") == "TIMEOUT" else "QUERY_RESULT_CONTINUATION_CHANGED")
    if detected_version == "2021.1":
        project = require_single_result_row(strict_object_get_rows(project_call, command="query projection project",
            maximum_rows=1, error_code="QUERY_RESULT_CONTINUATION_CHANGED"), command="query projection project",
            error_code="QUERY_RESULT_CONTINUATION_CHANGED")
    else:
        project = strict_call_result_mapping(project_call, command="query projection project", error_code="QUERY_RESULT_CONTINUATION_CHANGED")
    project = require_project_identity(project, command="query projection project", error_code="QUERY_RESULT_CONTINUATION_CHANGED")
    if before_read:
        args.query_project_observation = project
    else:
        require_runtime_directory_outside_project(resolve_transaction_state_directory(args, env=env), project=project)
    return {"configuration": selected_connection_binding(env), "endpoint": common["endpoint"],
        "origin_attested": True, "live": _retained_read_host_scope(live_info),
        "project": {key: project.get(key) for key in ("id", "path", "filePath")}}


def _finish_object_query_result(args, payload, *, native, env, connection,
                                detected_version, dispatcher, common, live_info):
    from wwise_waapi.canonical import canonical_json_bytes, canonical_sha256
    from wwise_waapi.object_query_result_pages import ObjectQueryPlanStore, QueryResultPageError, retained_payload
    if not payload.get("ok"):
        return payload
    kind_proofs = list(getattr(args, 'query_reference_kind_proofs', ()))
    kind_proofs.extend((getattr(args, 'query_related_scope_binding', None) or {}).get('reference_kind_proofs', ()))
    if kind_proofs:
        from wwise_waapi.reference_kind_evidence import revalidate_query_read_proofs
        try:
            revalidate_query_read_proofs(kind_proofs,
                read=transaction_read_call(dispatcher, connection=connection, version=detected_version))
        except ValueError as exc:
            raise GatewayResultShapeError(str(exc), details={'restart_original_read': True, 'mutation_authority': False}, error_code='QUERY_REFERENCE_KIND_CHANGED') from exc
    root_conditions = getattr(args,'query_root_condition_plan',None)
    if root_conditions is not None:
        args.query_related_scope_binding = {**(getattr(args,'query_related_scope_binding',None) or {}),
            'root_field_conditions':root_conditions.proof()}
    if args.detail and getattr(args, "query_related_scope_binding", None) is not None:
        terminal = payload.pop("agent_result")
        payload["related_scope_binding"] = args.query_related_scope_binding
        if getattr(args, "query_related_read_evidence", None) is not None:
            payload["related_read_evidence"] = args.query_related_read_evidence
            payload["related_read_evidence_provenance"] = "current_query_invocation"
        payload["agent_result"] = terminal
    if len(canonical_json_bytes(project_successful_query_object_payload(payload, detail=args.detail))) <= 64 * 1024:
        return payload
    try:
        context = None
        if (origin_digest := getattr(args, "query_origin_context_sha256", None)) is not None:
            after_info = _retained_read_get_info(dispatcher, connection=connection,
                version=detected_version, error_code="QUERY_RESULT_CONTINUATION_CHANGED")
            context = _query_result_context(args, env=env, connection=connection, detected_version=detected_version,
                dispatcher=dispatcher, common=common, live_info=after_info)
            if canonical_sha256(context) != origin_digest:
                raise QueryResultPageError("Query configuration, project or host session changed during the read")
        origin_evidence = payload.get("related_read_evidence")
        plan = {"argv": args.original_query_argv,
            **({"origin_related_read_evidence": origin_evidence} if origin_evidence is not None else {}),
            "projection": {"detail": bool(args.detail), "payload": retained_payload(payload, detail=args.detail),
                "native_result_sha256": canonical_sha256(native["result"])}}
        issued = int(time.time())
        handle = None
        if context is not None:
            store = ObjectQueryPlanStore(resolve_transaction_state_directory(args, env=env))
            handle = store.issue(plan=plan, context=context, issued=issued)
        record = {"contract": ObjectQueryPlanStore.CONTRACT, "handle": handle, "plan": plan,
            "context": context, "expires_at": issued + 900}
        return _render_retained_object_query_page(args, record, env=env, seal=canonical_sha256(record), offset=0,
            unavailable_reason="project_identity_unavailable" if _retained_read_has_session(live_info)
                else "host_session_identity_unavailable")
    except QueryResultPageError as exc:
        raise GatewayResultShapeError(str(exc),
            details={"native_query_dispatched": True, "projection_complete": False, "call": dispatch_call_summary(native)},
            error_code=exc.code) from exc


def _render_retained_object_query_page(args, record, *, env, seal, offset, character=0, unavailable_reason=None):
    from wwise_waapi.canonical import canonical_json_bytes
    from wwise_waapi.object_query_result_pages import QueryResultPageError, build_page

    plan = record["plan"]
    projection = plan["projection"]
    payload = dict(projection["payload"])
    detail = projection["detail"]
    origin_evidence = plan.get("origin_related_read_evidence")
    if origin_evidence is not None:
        payload["related_read_evidence"] = origin_evidence
        payload["related_read_evidence_provenance"] = "origin_invocation_of_retained_observation"
    handle = record["handle"]
    prefix = ["--state-dir", args.state_dir] if args.state_dir is not None else []
    detail_fragment_required = detail and len(canonical_json_bytes(payload.get("semantic_preview"))) > 4096
    scope_fragment_required = detail and len(canonical_json_bytes(payload.get("related_scope_binding"))) > 4096
    evidence_fragment_required = detail and len(canonical_json_bytes(origin_evidence)) > 4096
    page_payload = {**payload, "detail_fragment_required": detail_fragment_required,
        "scope_fragment_required": scope_fragment_required, "evidence_fragment_required": evidence_fragment_required}
    envelope = {key: value for key, value in payload.items()
                if key not in {"objects", "ordered_objects", "native_observation"}}
    if detail_fragment_required:
        envelope.pop("semantic_preview", None)
    if scope_fragment_required:
        envelope.pop("related_scope_binding", None)
    if evidence_fragment_required:
        envelope.pop("related_read_evidence", None)
    envelope["native_query_dispatched"] = not (offset or character)
    envelope["projection_boundary"] = {
        "page_limit_bytes": MAX_QUERY_PAGE_BYTES, "mutation_authority": False,
        "semantic_preview_source": "agent_result.entries/semantic_preview" if detail_fragment_required else "inline_when_detail_requested",
        "related_read_evidence_source": "agent_result.entries/related_read_evidence" if evidence_fragment_required else "inline_when_detail_requested",
        "related_scope_binding_source": "agent_result.entries/related_scope_binding" if scope_fragment_required else "inline_when_detail_requested",
        "identity_rule": "For a later mutation, obtain the user's exact choice and run a fresh query-object --exact-id for each chosen GUID. Stop if its name, type or path differs from the exact retained identity."}
    session = build_gateway_session_context(args=args, env=env, payload=envelope)

    def response(page):
        return {**envelope, "status": "ok" if page["projection_complete"] else "partial",
                "projection_complete": page["projection_complete"],
                "objects_source": "agent_result.fragment" if "fragment" in page else "agent_result.objects",
                "agent_result": page}

    def fits_document(page):
        result = project_successful_query_object_payload(response(page), detail=detail)
        return (probe_gateway_json_document_size(result, 28 * 1024) == "ok"
                and probe_gateway_json_document_size({**result, "session_context": session}, MAX_QUERY_PAGE_BYTES) == "ok")

    try:
        page = build_page(page_payload, offset=offset, character=character, seal=seal,
            native_result_sha256=projection["native_result_sha256"], expires_at=record["expires_at"],
            next_command=(lambda token: gateway_copy.transaction_next_command("query-object", [*prefix, "query-object",
                "--result-query", handle, "--result-page", token])) if handle is not None else None,
            fits_document=fits_document, unavailable_reason=unavailable_reason)
        return response(page)
    except QueryResultPageError as exc:
        if not (offset or character):
            raise
        raise GatewayResultShapeError(str(exc),
            details={"native_query_dispatched": False, "projection_complete": False}, error_code=exc.code) from exc


def project_successful_query_object_payload(
    payload: Mapping[str, Any],
    *,
    detail: bool,
) -> dict[str, Any]:
    """Keep ordinary successful query output focused on business rows.

    The complete compiled preview and dispatch/evidence summary remain available
    through ``query-object --detail``.  Failed and boundary results are never
    projected because their complete evidence is required for a truthful stop.
    """

    if detail or payload.get("ok") is not True or "native_observation" in payload:
        return dict(payload)
    compact_keys = (
        "contract",
        "ok",
        "status",
        "command",
        "endpoint",
        "detected_version",
        "is_command_line",
        "query_layer",
        "query_contract",
        "query_bound",
        "source_resolution",
        "active_source_resolution",
        "count",
        "limit_reached",
        "projection_complete",
        "projection_boundary",
        "native_query_dispatched",
        "objects_source",
        "objects",
        "continuations",
        "mutation_selection",
    )
    projected = {key: payload[key] for key in compact_keys if key in payload}
    if "objects" in projected and payload.get("objects") is payload.get("agent_result"):
        from wwise_waapi.canonical import canonical_json_bytes
        if len(canonical_json_bytes(payload["agent_result"])) > 16 * 1024:
            projected.pop("objects")
            projected["objects_source"] = "agent_result"
    if "agent_result" in payload:
        # Preserve the exact object and keep it insertion-order last.  The outer
        # session-context attachment repeats the same terminal-order guarantee.
        projected["agent_result"] = payload["agent_result"]
    return projected
