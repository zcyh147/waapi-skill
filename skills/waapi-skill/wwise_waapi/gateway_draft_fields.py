"""Bind scoped object and class fields or browse metadata without changing the Draft."""

from __future__ import annotations

import argparse
from typing import Any, Callable, Mapping

from . import gateway_copy
from .business_adapters import business_adapter
from .business_declaration_state import BusinessDeclarationSession
from .business_declarations import (
    BusinessDeclarationError,
    BusinessHandleRegistry,
    bind_live_field,
    resolve_semantic_kind,
)
from .dispatcher import WwiseDispatcher
from .gateway_draft_binding import _open_business_binding
from .gateway_draft_field_candidates import eligible_live_fields
from .gateway_draft_view import operation_draft_payload
from .gateway_errors import BusinessFieldInputError, GatewayInputError
from .gateway_response import dispatch_call_summary
from .gateway_schema_binding import operation_draft_schema_digest
from .gateway_transport import GatewayConnection
from .metadata_discovery import (
    MAX_METADATA_DISCOVERY_QUERIES,
    MAX_METADATA_DISCOVERY_QUERY_CHARS,
    MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS,
)
from .operation_composer import operation_composer_digest
from .operation_drafts import OperationDraftBindingDrift


def _documented_list_selection(
    args, binding, *, detected_version, meanings, scope_kind, scope_value, session, source,
):
    if binding.record.operation not in {"object.create", "object.set"}:
        raise GatewayInputError("Documented List selection belongs to the existing object graph operations")
    if args.platform is not None or args.detail_page or args.detail_view != "raw" or meanings:
        raise GatewayInputError("Documented Lists use the bounded list/selection path without scalar metadata detail or platform")
    from wwise_waapi.documented_list_fields import browse_lists, bind_documented_field
    result = browse_lists(detected_version, scope_kind=scope_kind, scope_value=scope_value,
        read=binding.read_call, context={"draft": args.draft_id, "context": session.context.as_binding_dict()},
        page_size=args.page_size, page=args.page, selection=args.selection)
    if source is not None and result.get("scope", {}).get("owner") not in (None, {
            "id": source.object_id, "name": source.name, "type": source.object_type, "path": source.path}):
        raise GatewayInputError("The documented List owner changed; bind it again")
    captured = []
    record = binding.record
    if args.selection:
        def bind_documented(current):
            handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
            captured.append(bind_documented_field(handles, result))
            return current.with_handle_registry(handles)
        record = binding.store.apply_business_update(args.draft_id, task_authority=args.task_authority,
            expected_revision=args.expected_revision,
            schema_digest=operation_draft_schema_digest(binding.record.operation, detected_version),
            composer_digest=operation_composer_digest(binding.record.operation, detected_version),
            context=binding.context, update=bind_documented, event_type="handles.bound")
    payload = operation_draft_payload(args.command, record, offline=False,
        state_dir=args.state_dir, task_authority=args.task_authority)
    if not args.selection:
        payload["agent_result"] = result
    else:
        bound = captured[0]
        from wwise_waapi.documented_list_fields import legacy_playlist_authority
        planned_array = (binding.record.operation == 'object.set' and result['scope']['scope_kind'] == 'class'
            and legacy_playlist_authority(result) is not None)
        payload["meaning_results"] = [{"meaning": result["declaration"]["display_name"], "candidates": [{
            "handle": bound.handle, "label": result["declaration"]["display_name"], "field_kind": "list",
            "value_type": "list", "evidence": result,
            "value_input": {"use": "object_list_or_clear_list_selection", "native_token_input": "forbidden",
                "accepted_forms": ["owned_list_construction", "owned_list_clear"] +
                    (["json_array_of_bound_object_handles"] if binding.record.operation == "object.set"
                     and detected_version in {"2023.1", "2024.1", "2025.1"} else []) +
                    (["json_array_of_same_draft_result_handles"] if planned_array else []),
                "maximum_array_members": 32,
                **({'planned_array_validation': 'new_direct_children_of_this_declared_owner; independently_bind_GUIDs_before_SET'} if planned_array else {}),
                "array_validation": "exact_source_element_classes_and_fresh_native_members; ownership_not_inferred"}}]}]
    return payload


def _bind_field_candidates(
    args, binding, *, detected_version, read_call, meanings, scope_kind, scope_value, eligible,
):
    captured: list[Any] = []
    rejected: list[Mapping[str, Any]] = []

    def bind(current: BusinessDeclarationSession) -> BusinessDeclarationSession:
        handles = BusinessHandleRegistry.from_dict(current.handles.as_dict())
        for candidate in eligible:
            try:
                captured.append(
                    bind_live_field(
                        handles,
                        read_call=read_call,
                        scope_kind=scope_kind,
                        scope_value=scope_value,
                        token=str(candidate["name"]),
                        platform=args.platform,
                    )
                )
            except BusinessDeclarationError as exc:
                rejected.append(
                    {
                        "error_code": exc.error_code,
                        "field_kind": candidate.get("kind"),
                        "field": candidate.get("name"),
                        "reason": str(exc)[:512],
                        "details": exc.details,
                    }
                )
        if not captured:
            raise BusinessFieldInputError("Selected live fields could not be bound", details={"rejected_candidates": rejected[:8], "draft_changed": False})
        captured_tokens = {bound.token for bound in captured}
        if any(
            not any(
                str(candidate.get("name")) in captured_tokens
                and any(
                    isinstance(matched, str)
                    and " ".join(matched.split()).casefold()
                    == " ".join(meaning.split()).casefold()
                    for matched in candidate.get("matched_queries", [])
                )
                for candidate in eligible
            )
            for meaning in meanings
        ):
            raise BusinessFieldInputError("Selected live fields could not be bound", details={"rejected_candidates": rejected[:8], "draft_changed": False})
        return current.with_handle_registry(handles)

    schema_digest = operation_draft_schema_digest(
        binding.record.operation,
        detected_version,
    )
    composer_digest = operation_composer_digest(
        binding.record.operation,
        detected_version,
    )
    record = binding.store.apply_business_update(
        args.draft_id,
        task_authority=args.task_authority,
        expected_revision=args.expected_revision,
        schema_digest=schema_digest,
        composer_digest=composer_digest,
        context=binding.context,
        update=bind,
        event_type="handles.bound",
    )
    return record, captured, rejected


def _project_field_candidates(
    args, binding, *, captured, session, eligible, scope_kind, detail_projection, browsed,
):
    metadata_by_name = {
        str(candidate["name"]): candidate
        for candidate in eligible
    }
    from wwise_waapi.business_fields import field_value_input
    from wwise_waapi.metadata_discovery import metadata_unit

    field_candidates: list[dict[str, Any]] = []
    for bound in captured:
        candidate = metadata_by_name[bound.token]
        metadata = candidate.get("metadata")
        display = metadata.get("display") if isinstance(metadata, Mapping) else None
        label = (
            display.get("name")
            if isinstance(display, Mapping)
            and isinstance(display.get("name"), str)
            and display["name"].strip()
            else bound.token
        )
        restrictions = dict(bound.restrictions)
        value_input = field_value_input(session, bound, choice_limit=20 if detail_projection is not None else None)
        if binding.record.operation in {"object.create", "object.set"} and bound.field_kind == "reference":
            value_input["accepted_forms"] = ["bound_object_handle", "null_to_clear_reference"]
            if binding.record.operation == "object.set":
                from wwise_waapi.object_inline_curve import require_inline_curve_field
                try:
                    require_inline_curve_field(metadata.get("restriction", {}))
                    inline_curve_eligible = True
                except ValueError:
                    inline_curve_eligible = False
                if inline_curve_eligible:
                    value_input["accepted_forms"].append("json_curve_points")
                    value_input["curve_points"] = {"keys": ["x", "y", "shape"], "maximum_points": 256,
                        "applicability": "fresh_explicit_Curve_type_allowance_and_custom_target_restrictions"}
        label_detail = "metadata_detail.field.choices" if detail_projection is not None else "metadata.restriction.values"
        if "enum_labels" in restrictions:
            restrictions["enum_labels"] = [dict(row) for row in restrictions["enum_labels"]]
            for row in restrictions["enum_labels"]:
                if len(row["label"].encode("utf-8")) > 512:
                    row["label"] = row["label"].encode("utf-8")[:512].decode("utf-8", errors="ignore")
                    row["label_complete"] = False
                    row["label_detail"] = label_detail
        for choice in value_input.get("choices", []):
            if any(len(label.encode("utf-8")) > 512 for label in choice["labels"]):
                choice["labels"] = [label.encode("utf-8")[:512].decode("utf-8", errors="ignore") for label in choice["labels"]]
                choice["labels_complete"] = False
                choice["label_detail"] = label_detail
        if detail_projection is not None:
            if len(label.encode("utf-8")) > 1024:
                label = bound.token
            for key in ("enum_choices", "enum_labels"):
                if isinstance(restrictions.get(key), list) and len(restrictions[key]) > 20:
                    restrictions[key] = restrictions[key][:20]
                    restrictions["enum_complete"] = False
                    restrictions["enum_detail"] = "metadata_detail.field.choices"
            if isinstance(value_input.get("choices"), list) and len(value_input["choices"]) > 20:
                value_input["total_choice_count"] = len(value_input["choices"])
                value_input["choices"] = value_input["choices"][:20]
                value_input["choices_complete"] = False
                value_input["choice_continuation"] = "metadata_detail.field.choices.next_command"
        field_candidates.append(
            {
                "handle": bound.handle,
                "label": label,
                "field_kind": bound.field_kind,
                **({"kind_evidence": dict(candidate["kind_evidence"])} if candidate.get("kind_evidence") else {}),
                "value_type": bound.value_type,
                "platform": bound.platform,
                **({"applicability": dict(bound.applicability)} if bound.applicability is not None else {}),
                "restrictions": restrictions,
                "metadata": (dict(browsed["metadata"] if args.selection else metadata) if detail_projection is None else {"name": bound.token, "type": metadata["type"], "detail_projection": "metadata_detail", "complete": False}),
                "unit": metadata_unit(metadata),
                "value_input": value_input,
                "matched_meanings": list(candidate.get("matched_queries", [])),
                **({"scope_evidence": {"kind": "class_metadata", "placement": "unresolved",
                    "required_before_mutation": True, "mutation_authority": False}} if scope_kind == "class" else {}),
            }
        )
    return field_candidates


def dispatch_business_field_discovery(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str],
    connection: GatewayConnection,
    detected_version: str,
    live_info: Mapping[str, Any],
    dispatcher: WwiseDispatcher,
    common: Mapping[str, Any],
    metadata_cached_read_call: Callable[..., Any],
) -> dict[str, Any]:
    """Bind bounded live candidates without accepting a model-authored token."""

    meanings = tuple(args.meanings or ())
    if args.detail_item is not None and (args.detail_view == "raw" or args.detail_item < 0):
        raise GatewayInputError("--detail-item requires a nonnegative typed choices/dependencies item index")
    if not (args.list_fields or args.selection) and (
        not 1 <= len(meanings) <= MAX_METADATA_DISCOVERY_QUERIES
        or any(
            not isinstance(value, str)
            or not value.strip()
            or value != value.strip()
            or len(value) > MAX_METADATA_DISCOVERY_QUERY_CHARS
            for value in meanings
        )
        or len({" ".join(value.split()).casefold() for value in meanings})
        != len(meanings)
        or sum(len(value) for value in meanings)
        > MAX_METADATA_DISCOVERY_TOTAL_QUERY_CHARS
    ):
        raise GatewayInputError(
            "Business field meanings must be 1..8 distinct bounded search phrases"
        )

    binding = _open_business_binding(
        args,
        env=env,
        connection=connection,
        detected_version=detected_version,
        live_info=live_info,
        dispatcher=dispatcher,
    )
    adapter = business_adapter(binding.record.operation)
    if not adapter.supports_field_discovery:
        raise GatewayInputError(
            f"Business field discovery is unavailable for {binding.record.operation}"
        )
    if adapter.family == "core-project-object":
        field_types = adapter.contract(detected_version)["declaration"]["field_types"]
        if not any(
            value_type in {"bound_field_handle", "bound_field_handle_list"}
            for value_type in field_types.values()
        ):
            raise GatewayInputError(
                f"Business field discovery is unavailable for {binding.record.operation}"
            )
    raw_session = (
        binding.record.composition.get("business_session")
        if binding.record.composition is not None
        else None
    )
    if raw_session is None:
        raise GatewayInputError("Bind the exact target object before field discovery")
    session = BusinessDeclarationSession.from_dict(raw_session)
    if binding.context != session.context:
        raise OperationDraftBindingDrift(
            "Live project or Wwise build differs from the business declaration binding."
        )
    source = None
    bound_type = None
    if args.object_handle is not None:
        source = (session.handles.resolve_property_target(args.object_handle) if binding.record.operation == "object.setProperty"
            else session.handles.resolve_object(args.object_handle))
        from wwise_waapi.switch_child_context import BoundContext, validate as validate_context
        if isinstance(source, BoundContext):
            validate_context(source.proof, read=binding.read_call)
        scope_kind = "object"
        scope_value: str | int = source.object_id
        discovery_scope = {"object": source.object_id}
    elif args.type_handle is not None:
        bound_type = session.handles.resolve_type(args.type_handle)
        scope_kind = "class"
        scope_value = bound_type.class_id
        discovery_scope = {"class_id": bound_type.class_id}
    else:
        kind = resolve_semantic_kind(
            args.semantic_kind,
            version=detected_version,
        )
        scope_kind = "class"
        scope_value = kind.metadata_object_type
        discovery_scope = {"object_type": kind.metadata_object_type}
    if (
        binding.record.operation
        in {"object.setLinked", "object.setProperty", "object.setReference"}
        or adapter.family == "core-project-object"
    ) and source is None:
        raise GatewayInputError(
            f"{binding.record.operation} field discovery requires its exact bound object"
        )
    if binding.record.operation == "object.setRTPC" and source is None and args.type_handle is None:
        raise GatewayInputError("New Control Input fields require one selected Modulator Type Handle")
    if binding.record.operation == "object.setLinked" and args.platform is None:
        raise GatewayInputError(
            "object.setLinked field discovery requires one explicit platform"
        )
    if args.field_source == "documented-lists":
        return _documented_list_selection(
            args, binding, detected_version=detected_version, meanings=meanings,
            scope_kind=scope_kind, scope_value=scope_value, session=session, source=source,
        )
    browsed = None
    read_call = metadata_cached_read_call(
        binding.read_call,
        connection=connection,
        version=detected_version,
        live_info=live_info,
        project=binding.project,
        state_dir=binding.state_dir,
    )
    if args.page and not args.list_fields:
        raise GatewayInputError("--page requires --list")
    if (args.detail_page or args.detail_view != "raw" or args.detail_item is not None) and not args.selection:
        raise GatewayInputError("--detail-page requires --selection")
    detail_projection = None
    if args.list_fields or args.selection:
        from wwise_waapi.metadata_discovery import browse_metadata
        browsed = browse_metadata(
            read_call=binding.read_call,
            context={"draft": args.draft_id, "context": session.context.as_binding_dict(),
                     "endpoint": dict(common["endpoint"]), "live_info": dict(live_info)},
            **discovery_scope, page_size=args.page_size, page=args.page, selection=args.selection,
            complete_detail=True, project_detail=False,
        )
        if args.selection:
            from wwise_waapi.metadata_discovery import MetadataDiscoveryError, MAX_METADATA_DISCOVERY_AGENT_RESULT_BYTES, _require_result_size
            try:
                _require_result_size(browsed, maximum_bytes=MAX_METADATA_DISCOVERY_AGENT_RESULT_BYTES, pretty=True)
            except MetadataDiscoveryError:
                from wwise_waapi.metadata_detail import detail_page
                detail_projection = detail_page(browsed["metadata"], selection=args.selection, scope=browsed["scope"], cursor=args.detail_page, view=args.detail_view, item_index=args.detail_item)
            if (args.detail_page or args.detail_view != "raw") and detail_projection is None:
                from wwise_waapi.metadata_detail import detail_page
                detail_projection = detail_page(browsed["metadata"], selection=args.selection, scope=browsed["scope"], cursor=args.detail_page, view=args.detail_view, item_index=args.detail_item)
        def detail_continuation(result, revision, view=None, item=None):
            if result.get("next_detail_page"):
                scope_flag, scope_handle = (("--object-handle", args.object_handle) if args.object_handle else ("--type-handle", args.type_handle) if args.type_handle else ("--semantic-kind", args.semantic_kind))
                continuation = ["draft-discover-fields", args.draft_id, "--task-authority", args.task_authority, "--expected-revision", str(revision), scope_flag, scope_handle, "--selection", args.selection, "--detail-view", view or args.detail_view, "--detail-page", result["next_detail_page"]]
                if item is not None or (view is None and args.detail_item is not None):
                    continuation.extend(["--detail-item", str(item if item is not None else args.detail_item)])
                if args.platform:
                    continuation.extend(["--platform", args.platform])
                result["next_command"] = gateway_copy.transaction_next_command("draft-discover-fields", continuation, state_dir=args.state_dir)
            if result.get("detail_required"):
                scope_flag, scope_handle = (("--object-handle", args.object_handle) if args.object_handle else ("--type-handle", args.type_handle) if args.type_handle else ("--semantic-kind", args.semantic_kind))
                continuation = ["draft-discover-fields", args.draft_id, "--task-authority", args.task_authority, "--expected-revision", str(revision), scope_flag, scope_handle, "--selection", args.selection, "--detail-view", result["detail_view"], "--detail-item", str(result["detail_item"])]
                if args.platform:
                    continuation.extend(["--platform", args.platform])
                result["next_command"] = gateway_copy.transaction_next_command("draft-discover-fields", continuation, state_dir=args.state_dir)
            for item_row in result.get("items", []):
                if isinstance(item_row, Mapping) and item_row.get("detail_required"):
                    detail_continuation(item_row, revision, item_row["detail_view"], item_row["detail_item"])
            if "field" in result:
                for key in ("choices", "dependency_page"):
                    detail_continuation(result["field"][key], revision, result["field"][key]["detail_view"])
        if args.list_fields or args.detail_page or args.detail_view != "raw":
            payload = operation_draft_payload(args.command, binding.record, offline=False,
                state_dir=args.state_dir, task_authority=args.task_authority)
            payload.update({"endpoint": dict(common["endpoint"]), "detected_version": detected_version,
                            "agent_result": detail_projection if not args.list_fields else browsed})
            if not args.list_fields:
                from wwise_waapi.metadata_detail import fit_detail_continuations
                payload["agent_result"] = fit_detail_continuations(payload["agent_result"], lambda page: detail_continuation(page, binding.record.revision))
            return payload
        meanings = (browsed["selected_field_token"],)
        read_call = binding.read_call
    eligible, incompatible = eligible_live_fields(
        args, binding, adapter, read_call=read_call, detected_version=detected_version, source=source,
        bound_type=bound_type, scope_kind=scope_kind, scope_value=scope_value,
        discovery_scope=discovery_scope, meanings=meanings,
    )
    record, captured, rejected = _bind_field_candidates(
        args, binding, detected_version=detected_version, read_call=read_call, meanings=meanings,
        scope_kind=scope_kind, scope_value=scope_value, eligible=eligible,
    )
    field_candidates = _project_field_candidates(
        args, binding, captured=captured, session=session, eligible=eligible, scope_kind=scope_kind,
        detail_projection=detail_projection, browsed=browsed,
    )
    meaning_results: list[dict[str, Any]] = []
    for meaning in meanings:
        matching = [
            candidate
            for candidate in field_candidates
            if any(
                isinstance(matched, str)
                and " ".join(matched.split()).casefold()
                == " ".join(meaning.split()).casefold()
                for matched in candidate["matched_meanings"]
            )
        ]
        meaning_results.append(
            {
                "meaning": meaning,
                "candidates": matching,
                "candidate_count": len(matching),
            }
        )
    selection_required = any(
        result["candidate_count"] != 1 for result in meaning_results
    )
    payload = operation_draft_payload(
        args.command,
        record,
        offline=False,
        state_dir=args.state_dir,
        task_authority=args.task_authority,
    )
    payload.update(
        {
            "endpoint": dict(common["endpoint"]),
            "detected_version": detected_version,
            "project_call": dispatch_call_summary(binding.project_call),
            "field_candidates": field_candidates,
            "candidate_count": len(field_candidates),
            "meaning_results": meaning_results,
            "meaning_count": len(meaning_results),
            "rejected_candidate_count": len(rejected) + len(incompatible),
            "rejected_candidates": [*incompatible, *rejected][:8],
            "selection_required": selection_required,
            "selection_rule": (
                "copy_exactly_one_candidate.handle_per_requested_meaning"
            ),
        }
    )
    if binding.record.operation == "object.set":
        payload.pop("field_candidates", None)
        for result in meaning_results:
            result["candidates"] = [
                {
                    key: value
                    for key, value in candidate.items()
                    if key != "matched_meanings"
                }
                for candidate in result["candidates"]
            ]
        payload["candidate_projection"] = (
            "meaning_results[].candidates_without_duplicate_top_level_rows"
        )
    if detail_projection is not None:
        from wwise_waapi.metadata_detail import fit_detail_continuations
        payload["metadata_detail"] = fit_detail_continuations(detail_projection, lambda page: detail_continuation(page, record.revision))
    return payload
