"""Bounded transaction review preserving the exact request and evidence digests."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from .canonical import canonical_json_bytes, canonical_sha256
from .gateway_encoding import gateway_json_document_size
from .gateway_errors import GatewayResultShapeError
from .gateway_transaction_evidence import transaction_cleanup_payload
from .gateway_transaction_outcomes import history_view_continuation, none_state_outcome_continuation
from .transaction_cleanup import project_persistent_artifact
from .transactions import TransactionState


# ``transaction-show --summary-only`` must carry the exact immutable request,
# but every other review field has a closed projection.  This ceiling bounds
# that summary fragment independently of request complexity; the small outer
# gateway/session envelope keeps its existing contract.  Prepared runtime
# snapshots therefore cannot duplicate and multiply the request size.
TRANSACTION_SHOW_SUMMARY_FIXED_BUDGET_BYTES = 6 * 1024
# Prefer a model-visible summary below this softer target.  The 6 KiB ceiling
# remains the fail-closed boundary for cleanup specs or event chains that cannot
# be reduced further without losing required evidence.
TRANSACTION_SHOW_SUMMARY_TARGET_BYTES = 4 * 1024
TRANSACTION_SHOW_SUMMARY_CONTRACT = "waapi-skill.transaction-show-summary/v1"


def transaction_show_summary(
    artifact: Any,
    events: Sequence[Mapping[str, Any]],
    *, state_dir: str | Path | None = None, _page_history: bool = False,
) -> dict[str, Any]:
    """Return a bounded review projection of one immutable transaction preview.

    The exact request remains visible because it is the object the user reviews
    before authorization.  The committed summary shape is returned unchanged
    whenever its fixed (non-request) portion fits the public budget.  Only an
    oversized artifact switches to explicitly labelled digest projections so a
    large object graph is not printed two or three times.  Nothing is
    byte-truncated.
    """

    artifact_map = project_persistent_artifact(artifact) if isinstance(artifact, Mapping) else {}
    prepared_raw = artifact_map.get("prepared_operation")
    prepared = dict(prepared_raw) if isinstance(prepared_raw, Mapping) else {}
    project_guard_raw = artifact_map.get("project_guard")
    project_guard = dict(project_guard_raw) if isinstance(project_guard_raw, Mapping) else {}
    runtime_guard_raw = artifact_map.get("runtime_guard")
    runtime_guard = dict(runtime_guard_raw) if isinstance(runtime_guard_raw, Mapping) else {}
    event_rows = [
        {
            key: event.get(key)
            for key in ("sequence", "event_type", "from_state", "to_state", "event_hash")
            if event.get(key) is not None
        }
        for event in events
    ]
    current_state = next(
        (
            str(event.get("to_state"))
            for event in reversed(events)
            if isinstance(event.get("to_state"), str)
        ),
        TransactionState.DRAFT.value,
    )
    cleanup_phase = {
        TransactionState.EXECUTING.value: "indeterminate",
        TransactionState.INDETERMINATE.value: "indeterminate",
        TransactionState.EXECUTION_FAILED.value: "indeterminate",
        TransactionState.EXECUTED_UNVERIFIED.value: "executed",
        TransactionState.VERIFIED.value: "verified",
        TransactionState.RESULT_SCHEMA_CHECKED.value: "verified",
        TransactionState.VERIFICATION_FAILED.value: "verified",
        TransactionState.EXECUTION_CANCELLED.value: "execution_cancelled",
    }.get(current_state, "preview")
    execution_result: Mapping[str, Any] | None = None
    for event in reversed(events):
        if event.get("event_type") != "execution_completed":
            continue
        details = event.get("details")
        candidate = details.get("dispatch_result") if isinstance(details, Mapping) else None
        if isinstance(candidate, Mapping):
            execution_result = candidate
        break
    cleanup = transaction_cleanup_payload(
        prepared,
        phase=cleanup_phase,
        execution_result=execution_result,
    )
    request = artifact_map.get("request")
    derived_changes = []
    verification = prepared.get("verification_plan")
    if isinstance(verification, Mapping):
        for node in verification.get("nodes", []):
            if not isinstance(node, Mapping):
                continue
            for field in node.get("properties", []):
                if not isinstance(field, Mapping) or field.get("derived") is not True:
                    continue
                if field.get("already_satisfied") is True:
                    continue
                derived_changes.append({
                    "object_id": node.get("target_id"),
                    "request_path": node.get("request_path"),
                    "field": field.get("name"),
                    "value": field.get("value"),
                    "activates_references": field.get("activates_references", []),
                })
    # Required user notice survives every compact variant; the existing byte
    # ceiling fails closed if the complete change list cannot fit.
    derived_notice = {"derived_changes": derived_changes} if derived_changes else {}
    condition_state = prepared.get("pre_state", {})
    condition_groups = list(condition_state.get("condition_metadata_guards", []))
    if isinstance(condition_state.get("condition_metadata"), Mapping):
        condition_groups.append(condition_state["condition_metadata"])
    kind_proofs = [info["reference_kind_evidence"] for group in condition_groups for info in group.get("fields", [])
        if info.get("reference_kind_evidence")]
    if kind_proofs:
        derived_notice["reference_kind_evidence"] = [{"field": proof["field"], "object_id": proof["object_id"],
            "version": proof["version"], "authority": "pinned_sdk_field_kind", "source_sha256": proof["source_sha256"],
            "restrictions_authority": proof["restrictions_authority"]} for proof in kind_proofs]
    structural = [proof for group in condition_groups for proof in group.get("structural_applicability", [])]
    if structural:
        derived_notice["reference_applicability"] = [{"kind": proof["kind"], "object_id": proof["object_id"],
            "field": proof["field"], "condition": proof["condition"], "platform": proof["platform"],
            "native_enabled_state": proof["native_enabled_state"], "ancestry_count": len(proof["rows"]),
            "proof_sha256": canonical_sha256(proof)} for proof in structural]
    owned_replacements = prepared.get("semantic_preview", {}).get("envelope", {}).get("metadata", {}).get("owned_control_input_replacements")
    if owned_replacements:
        derived_notice["owned_control_input_replacements"] = owned_replacements
    transition_replacements = prepared.get("semantic_preview", {}).get("envelope", {}).get("metadata", {}).get("music_transition_replacements")
    if transition_replacements:
        from wwise_waapi.music_transitions import replacement_notice
        derived_notice["music_transition_replacements"] = [replacement_notice(row) for row in transition_replacements]
    playlist_replacements = prepared.get("semantic_preview", {}).get("envelope", {}).get("metadata", {}).get("music_playlist_replacements")
    if playlist_replacements:
        from wwise_waapi.music_playlist import replacement_notice
        derived_notice["music_playlist_replacements"] = [replacement_notice(row) for row in playlist_replacements]
    paste_selection = prepared.get("semantic_preview", {}).get("envelope", {}).get("metadata", {}).get("paste_selection")
    if isinstance(paste_selection, Mapping):
        derived_notice["paste_selection"] = dict(paste_selection)
    source_linkage = prepared.get("semantic_preview", {}).get("envelope", {}).get("metadata", {}).get("source_linkage")
    blend_assignment = prepared.get("pre_state", {}).get("blend_assignment")
    conversion_plugin = prepared.get("pre_state", {}).get("conversion_plugin")
    if isinstance(conversion_plugin, Mapping):
        from wwise_waapi.conversion_plugin import notice as conversion_plugin_notice
        derived_notice["conversion_plugin"] = conversion_plugin_notice(conversion_plugin)
    if isinstance(blend_assignment, Mapping):
        from wwise_waapi.blend_assignment import notice as blend_assignment_notice
        derived_notice["blend_assignment"] = blend_assignment_notice(blend_assignment)
    if isinstance(source_linkage, Mapping):
        derived_notice["source_linkage"] = dict(source_linkage)
    if isinstance(request, Mapping) and isinstance(request.get("arguments"), Mapping):
        history_binding = prepared.get("pre_state", {}).get("history_binding")
        if isinstance(history_binding, Mapping):
            from wwise_waapi.edit_history_business import history_summary
            notice = history_summary(history_binding)
            if _page_history or len(canonical_json_bytes(notice)) > 2048:
                transaction_id = next((event.get('transaction_id') for event in events if event.get('transaction_id')), None)
                if transaction_id is None or state_dir is None:
                    raise GatewayResultShapeError('History detail lacks its immutable transaction/store binding',
                        details={'transaction_id': transaction_id, 'view': 'expectation', 'store_bound': state_dir is not None})
                notice.pop('expected_observations')
                notice.update(observations_complete=False, observation_count=len(history_binding['observations']),
                    field_count=sum(row.get('kind') not in {'creation_presence', 'existing_render_chain'}
                        for row in history_binding['observations']),
                    object_count=len({row.get('object_before', row.get('object', {})).get('id', row.get('object_id'))
                        for row in history_binding['observations']}),
                    detail=history_view_continuation(transaction_id, canonical_sha256(artifact), 'expectation', state_dir=state_dir))
            derived_notice["history_action"] = notice

    optional_none = prepared.get('pre_state', {}).get('cli_project_effect', {}).get(
        'model_before', {}).get('optional_none_state_materialization')
    if optional_none is not None:
        from wwise_waapi.console_media_ids import none_state_notice
        notice = none_state_notice(optional_none)
        if gateway_json_document_size(notice) > 2048:
            notice.pop('eligible_groups')
            notice.pop('outcome', None)
            notice['source_build'] = notice.pop('source')['installed_build']
            notice['relationships_complete'] = False
            transaction_id = next((event.get('transaction_id') for event in events if event.get('transaction_id')), None)
            if transaction_id is None:
                raise GatewayResultShapeError('Optional saved-state materialization review lacks its transaction identity',
                    details={'view': 'eligible-bindings', 'reason': 'transaction_identity_missing',
                        'artifact_hash': canonical_sha256(artifact)})
            notice['detail'] = none_state_outcome_continuation(transaction_id, canonical_sha256(artifact),
                'eligible-bindings', state_dir=state_dir)
            notice['review_required'] = True
        derived_notice['optional_none_state_materialization'] = notice

    plugin_verification_plan = prepared.get("verification_plan")
    staged_arrays = [field for field in prepared.get('pre_state', {}).get('owned_result_stages', {}).get('deferred', [])
        if 'targets' in field]
    if staged_arrays:
        derived_notice['staged_reference_lists'] = [{'field': field['field'], 'mode': field['list_mode'],
            'target_count': len(field['targets']), 'target_binding': 'independently_verified_created_GUIDs',
            'constructor_roster': 'observed_after_creation_before_assignment',
            'append_prefix': 'retain_the_complete_observed_constructor_roster',
            'replacement': 'exact_requested_order', 'hierarchy_targets': 'preserved'} for field in staged_arrays]
    inner_nodes = ([node for node in plugin_verification_plan.get("nodes", []) if node.get("inner_identity") and not node.get("preexisting_id")]
        if isinstance(plugin_verification_plan, Mapping) else [])
    if inner_nodes:
        inner_profiles = {(node["inner_identity"]["class_name"], node["inner_identity"]["collection"]) for node in inner_nodes}
        inner_class, inner_collection = next(iter(inner_profiles)) if len(inner_profiles) == 1 else ("multiple", "multiple")
        derived_notice["owned_inner_naming"] = {"occurrence_count": len(inner_nodes),
            "class_name": inner_class, "collection": inner_collection,
            **({"profiles": [{"class_name": name, "collection": collection} for name, collection in sorted(inner_profiles)]}
                if len(inner_profiles) > 1 else {}),
            "declaration_name_role": "label", "native_name": "",
            "identity": "actual_GUID_exact_class_owner_and_ordered_List",
            "notice": "The supplied name labels the declaration; Wwise returns an unnamed owned member."}

    if (isinstance(plugin_verification_plan, Mapping)
            and plugin_verification_plan.get("verification_scope", {}).get("mode") == "direct_metadata_list_association_and_fields"):
        derived_notice["metadata_placement_verification"] = dict(plugin_verification_plan["verification_scope"])

    plugin_name_binding = (plugin_verification_plan.get("name_binding")
        if isinstance(plugin_verification_plan, Mapping) else None)
    if isinstance(plugin_name_binding, Mapping):
        # Keep the requested spelling and permitted native adjustment visible
        # even when the full verifier/dispatch is summarized for output bounds.
        derived_notice["plugin_name_binding"] = dict(plugin_name_binding)

    # ``transaction-show --summary-only`` predates the bounded projections.
    # Preserve that committed public shape exactly for ordinary transactions;
    # consumers can keep reading exact dispatch, role, pre-state, and verifier
    # objects.  Oversized artifacts are the only compatibility boundary where
    # returning the legacy shape would defeat the result ceiling.
    legacy_result = {
        "summary_only": True,
        "preview_summary": {
            "contract": artifact_map.get("contract"),
            "request": request,
            "dispatch": prepared.get("dispatch"),
            **derived_notice,
            "resolved_roles": prepared.get("resolved_roles"),
            "pre_state": prepared.get("pre_state"),
            "verification_plan": prepared.get("verification_plan"),
            "cleanup": cleanup,
            "project_guard_fingerprint": project_guard.get("fingerprint"),
            "runtime_guard_fingerprint": runtime_guard.get("fingerprint"),
            "expires_at": artifact_map.get("expires_at"),
        },
        "event_count": len(event_rows),
        "events": event_rows,
    }
    legacy_fixed_result = {
        "summary_only": True,
        "preview_summary": {
            key: value
            for key, value in legacy_result["preview_summary"].items()
            if key != "request"
        },
        "event_count": len(event_rows),
        "events": event_rows,
    }
    if (
        gateway_json_document_size(
            legacy_fixed_result,
            stop_after_bytes=TRANSACTION_SHOW_SUMMARY_FIXED_BUDGET_BYTES,
        )
        <= TRANSACTION_SHOW_SUMMARY_FIXED_BUDGET_BYTES
    ):
        return legacy_result

    request_digest = canonical_sha256(request)
    request_bytes = len(canonical_json_bytes(request))

    variants = (
        {
            "detail_level": "review",
            "include_dispatch_payload": True,
            "include_role_items": True,
            "include_names_and_sections": True,
        },
        {
            "detail_level": "compact-dispatch",
            "include_dispatch_payload": False,
            "include_role_items": True,
            "include_names_and_sections": True,
        },
        {
            "detail_level": "digest",
            "include_dispatch_payload": False,
            "include_role_items": False,
            "include_names_and_sections": False,
        },
    )
    observed_by_variant: dict[str, int] = {}
    bounded_fallback: dict[str, Any] | None = None
    for variant in variants:
        detail_level = str(variant["detail_level"])
        result = {
            "summary_only": True,
            "preview_summary": {
                # Preserve the legacy artifact contract field for consumers
                # that already display it; ``summary_contract`` versions the
                # compact shape introduced here.
                "contract": artifact_map.get("contract"),
                "summary_contract": TRANSACTION_SHOW_SUMMARY_CONTRACT,
                "detail_level": detail_level,
                **derived_notice,
                "request": request,
                "request_canonical_sha256": request_digest,
                "dispatch": transaction_dispatch_summary(
                    prepared.get("dispatch"),
                    include_payload=bool(variant["include_dispatch_payload"]),
                    include_key_names=bool(variant["include_names_and_sections"]),
                ),
                "resolved_roles": transaction_roles_summary(
                    prepared.get("resolved_roles"),
                    include_items=bool(variant["include_role_items"]),
                    include_role_names=bool(variant["include_names_and_sections"]),
                ),
                "pre_state": transaction_value_summary(
                    prepared.get("pre_state"),
                    include_keys=bool(variant["include_names_and_sections"]),
                    include_sections=bool(variant["include_names_and_sections"]),
                ),
                "verification_plan": transaction_verification_summary(
                    prepared.get("verification_plan"),
                    include_keys=bool(variant["include_names_and_sections"]),
                ),
                # Cleanup is a safety obligation rather than optional review
                # detail.  Preserve the complete immutable spec (including a
                # companion request and binding) in every detail level.
                "cleanup": cleanup,
                "project_guard_fingerprint": project_guard.get("fingerprint"),
                "runtime_guard_fingerprint": runtime_guard.get("fingerprint"),
                "expires_at": artifact_map.get("expires_at"),
                "fixed_projection_limit_bytes": TRANSACTION_SHOW_SUMMARY_FIXED_BUDGET_BYTES,
                "fixed_projection_target_bytes": TRANSACTION_SHOW_SUMMARY_TARGET_BYTES,
                "fixed_projection_bytes": 0,
            },
            "event_count": len(event_rows),
            "events": event_rows,
        }
        if ("history_action" in derived_notice and not variant["include_dispatch_payload"]
                and prepared.get("dispatch", {}).get("args") == {}
                and prepared.get("dispatch", {}).get("options") == {}):
            # Native undo/redo has genuinely empty arguments. Their exact values
            # are more legible and smaller than two repeated empty-value hashes.
            dispatch_value = prepared["dispatch"]
            result["preview_summary"]["dispatch"] = {
                "uri": dispatch_value["uri"], "args": {}, "options": {},
                "canonical_sha256": canonical_sha256(dispatch_value), "payload_included": True}
        if "history_action" in derived_notice and prepared.get("resolved_roles") == {}:
            # The complete history identities are in history_action and its sealed
            # request. An empty role map needs no repeated shape/digest headers.
            result["preview_summary"]["resolved_roles"] = {}
        if (optional_none is not None and derived_notice['optional_none_state_materialization'].get('relationships_complete') is False
                or derived_notice.get('history_action', {}).get('observations_complete') is False):
            # Exact None relationships have their own bounded reader. Avoid
            # repeating empty role headers and unrelated snapshot statistics.
            if not prepared.get('resolved_roles'):
                result['preview_summary']['resolved_roles'] = {}
            result['preview_summary']['pre_state'] = {
                'canonical_sha256': canonical_sha256(prepared.get('pre_state')),
                'full_state_sealed': True}
        if derived_notice.get('history_action', {}).get('observations_complete') is False:
            # Detailed statistics repeat the full proof already linked by the
            # fixed history reader; retain its exact kind/URI/version/hash once.
            plan = prepared.get('verification_plan', {})
            result['preview_summary']['verification_plan'] = {
                **{key: plan.get(key) for key in ('kind', 'uri', 'version')},
                'history_binding_sha256': canonical_sha256(plan.get('history_binding'))}
        observed = stabilize_transaction_summary_size(result)
        observed_by_variant[detail_level] = observed
        if observed <= TRANSACTION_SHOW_SUMMARY_FIXED_BUDGET_BYTES:
            if observed <= TRANSACTION_SHOW_SUMMARY_TARGET_BYTES:
                return result
            # Keep walking toward a smaller projection.  If even the digest
            # variant cannot hit the preferred target, the last bounded
            # candidate is still honest and remains below the hard ceiling.
            bounded_fallback = result

    if bounded_fallback is not None:
        return bounded_fallback

    if not _page_history and "history_action" in derived_notice and "detail" not in derived_notice["history_action"]:
        # Canonical notice size is only a cheap initial choice; actual pretty
        # review bytes can still exceed the fixed budget. Reuse its exact reader.
        return transaction_show_summary(artifact, events, state_dir=state_dir, _page_history=True)

    raise GatewayResultShapeError(
        "The transaction review summary could not fit its fixed JSON budget",
        error_code="SUMMARY_BUDGET_EXCEEDED",
        details={
            "contract": TRANSACTION_SHOW_SUMMARY_CONTRACT,
            "limit_bytes": TRANSACTION_SHOW_SUMMARY_FIXED_BUDGET_BYTES,
            "target_bytes": TRANSACTION_SHOW_SUMMARY_TARGET_BYTES,
            "observed_fixed_projection_bytes": observed_by_variant,
            "request_bytes_excluded_from_limit": request_bytes,
            "request_canonical_sha256": request_digest,
            "truncated": False,
        },
    )


def transaction_dispatch_summary(
    value: Any,
    *,
    include_payload: bool,
    include_key_names: bool = True,
) -> dict[str, Any]:
    """Project a prepared dispatch without duplicating an arbitrarily large request."""

    summary = transaction_value_summary(value, include_keys=include_key_names)
    dispatch = value if isinstance(value, Mapping) else {}
    uri = dispatch.get("uri")
    args = dispatch.get("args")
    options = dispatch.get("options")
    if isinstance(uri, str):
        summary["uri"] = uri
    summary["args_canonical_sha256"] = canonical_sha256(args)
    summary["options_canonical_sha256"] = canonical_sha256(options)
    summary["argument_key_count"] = len(args) if isinstance(args, Mapping) else 0
    summary["option_key_count"] = len(options) if isinstance(options, Mapping) else 0
    summary["key_names_included"] = include_key_names
    if include_key_names:
        summary["argument_keys"] = (
            sorted(str(key) for key in args) if isinstance(args, Mapping) else []
        )
        summary["option_keys"] = (
            sorted(str(key) for key in options) if isinstance(options, Mapping) else []
        )
    summary["payload_included"] = include_payload
    if include_payload:
        summary["args"] = args
        summary["options"] = options
    return summary


def transaction_roles_summary(
    value: Any,
    *,
    include_items: bool,
    include_role_names: bool = True,
) -> dict[str, Any]:
    """Return stable role evidence with optional bounded identity rows."""

    summary = transaction_value_summary(value, include_keys=include_role_names)
    roles = value if isinstance(value, Mapping) else {}
    role_names = sorted(str(role) for role in roles)
    summary["role_count"] = len(role_names)
    summary["role_names_included"] = include_role_names
    if include_role_names:
        summary["role_names"] = role_names
    summary["items_included"] = include_items
    if not include_items:
        return summary

    items: list[dict[str, Any]] = []
    for role in role_names:
        raw = roles.get(role)
        item: dict[str, Any] = {
            "role": role,
            "canonical_sha256": canonical_sha256(raw),
        }
        if isinstance(raw, Mapping):
            for key in ("resolution", "object"):
                candidate = raw.get(key)
                if isinstance(candidate, (str, int, float, bool)) or candidate is None:
                    item[key] = candidate
            identity = raw.get("row")
            if not isinstance(identity, Mapping):
                identity = raw.get("identity")
            if isinstance(identity, Mapping):
                projected = {
                    key: identity.get(key)
                    for key in ("id", "path", "name", "type")
                    if identity.get(key) is not None
                }
                if projected:
                    item["identity"] = projected
        items.append(item)
    summary["items"] = items
    return summary


def transaction_value_summary(
    value: Any,
    *,
    include_keys: bool = True,
    include_sections: bool = False,
) -> dict[str, Any]:
    """Describe one JSON value by type, shape, and canonical digest."""

    summary: dict[str, Any] = {"canonical_sha256": canonical_sha256(value)}
    if isinstance(value, Mapping):
        keys = sorted(str(key) for key in value)
        summary.update(
            {
                "json_type": "object",
                "key_count": len(keys),
                "key_names_included": include_keys,
            }
        )
        if include_keys:
            summary["keys"] = keys
        if include_sections:
            summary["sections"] = [
                {
                    "name": key,
                    **transaction_value_summary(value.get(key), include_keys=include_keys),
                }
                for key in keys
            ]
    elif isinstance(value, list):
        summary.update({"json_type": "array", "item_count": len(value)})
    elif value is None:
        summary["json_type"] = "null"
    elif isinstance(value, bool):
        summary["json_type"] = "boolean"
    elif isinstance(value, (int, float)):
        summary["json_type"] = "number"
    elif isinstance(value, str):
        summary.update({"json_type": "string", "utf8_bytes": len(value.encode("utf-8"))})
    else:
        # Transaction artifacts are strict JSON.  Keeping a distinct label here
        # makes a malformed stored artifact fail during canonical hashing rather
        # than being silently represented as valid JSON evidence.
        summary["json_type"] = type(value).__name__
    return summary


def transaction_verification_summary(
    value: Any,
    *,
    include_keys: bool = True,
) -> dict[str, Any]:
    """Keep the verification strategy legible while hashing its full plan."""

    summary = transaction_value_summary(value, include_keys=include_keys)
    plan = value if isinstance(value, Mapping) else {}
    if isinstance(plan.get("verification_scope"), Mapping):
        summary["verification_scope"] = dict(plan["verification_scope"])
    if isinstance(plan.get("source_copy_saved_proof"), Mapping):
        summary["source_copy_saved_proof"] = dict(plan["source_copy_saved_proof"])
    if isinstance(plan.get("reference_observation"), Mapping):
        from wwise_waapi.operation_field_values import _stored_reference_clear_observation
        if plan["reference_observation"] == _stored_reference_clear_observation(plan.get("field")):
            summary["reference_observation"] = {key: plan["reference_observation"][key]
                for key in ("contract", "value_source", "outcome")}
    for key in (
        "kind",
        "strategy",
        "uri",
        "version",
        "on_name_conflict",
        "parent_id",
    ):
        candidate = plan.get(key)
        if isinstance(candidate, (str, int, float, bool)) or candidate is None:
            if key in plan:
                summary[key] = candidate
    for key in (
        "nodes",
        "preexisting_root_rows",
        "replaced_subtree_rows",
        "readbacks",
        "assertions",
    ):
        candidate = plan.get(key)
        if isinstance(candidate, list):
            summary[f"{key}_count"] = len(candidate)
            summary[f"{key}_canonical_sha256"] = canonical_sha256(candidate)
    return summary


def stabilize_transaction_summary_size(result: Mapping[str, Any]) -> int:
    """Record the exact pretty JSON size of the fixed projection.

    The request is deliberately removed for this calculation.  The size field
    itself is included and iterated to a fixed point so the published number is
    exact for the returned summary projection.
    """

    preview_raw = result.get("preview_summary")
    if not isinstance(preview_raw, dict):
        raise GatewayResultShapeError(
            "transaction summary preview must be a JSON object",
            details={"summary_contract": TRANSACTION_SHOW_SUMMARY_CONTRACT},
            error_code="INVALID_TRANSACTION_SUMMARY",
        )
    fixed_preview = {key: value for key, value in preview_raw.items() if key != "request"}
    fixed_result = {
        "summary_only": result.get("summary_only"),
        "preview_summary": fixed_preview,
        "event_count": result.get("event_count"),
        "events": result.get("events"),
    }
    observed = -1
    for _ in range(8):
        fixed_preview["fixed_projection_bytes"] = max(observed, 0)
        next_observed = gateway_json_document_size(fixed_result)
        if next_observed == observed:
            preview_raw["fixed_projection_bytes"] = observed
            return observed
        observed = next_observed
    fixed_preview["fixed_projection_bytes"] = observed
    observed = gateway_json_document_size(fixed_result)
    preview_raw["fixed_projection_bytes"] = observed
    return observed
