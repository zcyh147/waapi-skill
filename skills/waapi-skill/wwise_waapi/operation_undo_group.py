"""Own the compound Undo plan, effective platform scopes, child evidence and failure cancellation."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Mapping, TypeVar

from .builders.common import SemanticEnvelope, SemanticPreview, SemanticValidationError
from .builders.schema import validate_semantic_result
from .canonical import canonical_json_bytes, canonical_sha256
from .execution_contracts import ExecutionContractRegistry
from .object_lifecycle_graph import lifecycle_snapshot_equal
from .operation_contracts import (
    OperationContractError,
    OperationRequest,
    ROLE_VALIDATION_CONTRACT,
    ReadCall,
    json_mapping as _json_mapping,
    object_contract as _object_contract,
    selection_guidance as _selection_guidance,
)
from .operation_field_metadata import _compound_platform_guid, _compound_project_platform
from .operation_languages import GET_PROJECT_INFO_URI
from .operation_platform_link import OBJECT_IS_LINKED_URI
from .operation_preview import PreparedOperation
from .operation_readbacks import identity_key as _identity_key, same_identity as _same_identity


UNDO_BEGIN_GROUP_URI = "ak.wwise.core.undo.beginGroup"
UNDO_END_GROUP_URI = "ak.wwise.core.undo.endGroup"
UNDO_CANCEL_GROUP_URI = "ak.wwise.core.undo.cancelGroup"
UNDO_GROUP_MAX_CALLS = 32
UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH = 256
UNDO_GROUP_MAX_REQUEST_BYTES = 128 * 1024
UNDO_GROUP_MAX_PLAN_BYTES = 256 * 1024
_UNDO_GROUP_2021_INNER_URIS = frozenset(
    {
        "ak.wwise.core.object.create",
        "ak.wwise.core.object.setAttenuationCurve",
        "ak.wwise.core.object.setName",
        "ak.wwise.core.object.setNotes",
        "ak.wwise.core.object.setProperty",
        "ak.wwise.core.object.setRandomizer",
        "ak.wwise.core.object.setReference",
        "ak.wwise.core.soundbank.setInclusions",
        "ak.wwise.core.switchContainer.addAssignment",
        "ak.wwise.core.switchContainer.removeAssignment",
    }
)
_UNDO_GROUP_2022_INNER_URIS = _UNDO_GROUP_2021_INNER_URIS | {
    "ak.wwise.core.object.set",
    "ak.wwise.core.object.pasteProperties",
    "ak.wwise.core.sound.setActiveSource",
}
_UNDO_GROUP_2023_INNER_URIS = _UNDO_GROUP_2022_INNER_URIS | {
    "ak.wwise.core.object.setLinked",
    "ak.wwise.core.object.setStateGroups",
    "ak.wwise.core.object.setStateProperties",
}
_UNDO_GROUP_2024_INNER_URIS = _UNDO_GROUP_2023_INNER_URIS | {
    "ak.wwise.core.audio.setConversionPlugin",
    "ak.wwise.core.blendContainer.addAssignment",
    "ak.wwise.core.blendContainer.addTrack",
    "ak.wwise.core.blendContainer.removeAssignment",
    "ak.wwise.core.gameParameter.setRange",
}
UNDO_GROUP_INNER_URIS_BY_VERSION: Mapping[str, frozenset[str]] = {
    "2021.1": _UNDO_GROUP_2021_INNER_URIS,
    "2022.1": frozenset(_UNDO_GROUP_2022_INNER_URIS),
    "2023.1": frozenset(_UNDO_GROUP_2023_INNER_URIS),
    "2024.1": frozenset(_UNDO_GROUP_2024_INNER_URIS),
    "2025.1": frozenset(_UNDO_GROUP_2024_INNER_URIS),
}


_Spec = TypeVar("_Spec")


def operation_specs(spec: Callable[..., _Spec]) -> dict[str, _Spec]:
    return {
        "waapi.undoGroup": spec(
            "waapi.undoGroup",
            UNDO_BEGIN_GROUP_URI,
            "same-connection-compound",
            "Execute 1-32 reviewed project mutations inside one same-session Wwise Undo Group.",
            ("display_name", "calls"),
            ("failure_cancellation",),
            argument_contract=_object_contract(
                ("display_name", "calls"),
                {
                    "display_name": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH,
                    },
                    "failure_cancellation": {"type": "string", "enum": ["undo-changes", "preserve-changes", "native-default"]},
                    "calls": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": UNDO_GROUP_MAX_CALLS,
                        "items": _object_contract(
                            ("schema_digest", "request"),
                            {
                                "schema_digest": {"type": "string", "pattern": r"^[0-9a-f]{64}$"},
                                "request": {"type": "object"},
                            },
                        ),
                    },
                },
                optional=("failure_cancellation",),
            ),
            constraints=(
                "beginGroup, every inner mutation, and endGroup execute on one existing WAAPI client",
                "inner calls are selected from an immutable version-specific project-mutation allowlist",
                "inner failure triggers same-connection cancelGroup; cancellation is not rollback verification",
                "begin/end/cancel uncertainty is terminal and never retried automatically",
            ),
            selection_guidance=_selection_guidance(
                use_when=(
                    "The user explicitly wants several heterogeneous allowlisted mutations to appear as one Wwise Undo step.",
                ),
                avoid_when=(
                    "One dedicated semantic operation already covers the complete batch and provides stronger operation-specific verification.",
                    "The Agent is grouping unrelated changes without an explicit one-Undo-step intent.",
                ),
                choose_instead=(
                    (
                        "the matching dedicated batch operation",
                        "one operation owns the complete requested outcome",
                    ),
                    (
                        "separate ordered transactions",
                        "the user requests several outcomes but not one Wwise Undo step",
                    ),
                ),
            ),
        ),
    }


def execution_plan(
    version: str, arguments: Mapping[str, Any], *, parse_child: Callable,
) -> dict[str, Any]:
    display_name = arguments.get("display_name")
    try:
        request_size = len(canonical_json_bytes(dict(arguments)))
    except (TypeError, ValueError) as exc:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "waapi.undoGroup arguments must be a strict JSON document.",
        ) from exc
    if request_size > UNDO_GROUP_MAX_REQUEST_BYTES:
        raise OperationContractError(
            "UNDO_GROUP_REQUEST_TOO_LARGE",
            "waapi.undoGroup arguments exceed the packaged compound-request byte limit.",
            details={"size_bytes": request_size, "limit_bytes": UNDO_GROUP_MAX_REQUEST_BYTES},
        )
    if not isinstance(display_name, str) or not display_name.strip():
        raise OperationContractError(
            "INVALID_ARGUMENT",
            "waapi.undoGroup display_name must be a non-empty string.",
        )
    if len(display_name) > UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"waapi.undoGroup display_name must be at most {UNDO_GROUP_MAX_DISPLAY_NAME_LENGTH} characters.",
            details={"length": len(display_name)},
        )
    raw_calls = arguments.get("calls")
    if not isinstance(raw_calls, list) or not 1 <= len(raw_calls) <= UNDO_GROUP_MAX_CALLS:
        raise OperationContractError(
            "INVALID_ARGUMENT",
            f"waapi.undoGroup calls must contain between 1 and {UNDO_GROUP_MAX_CALLS} items.",
            details={"count": len(raw_calls) if isinstance(raw_calls, list) else None},
        )
    allowed = UNDO_GROUP_INNER_URIS_BY_VERSION.get(version)
    if allowed is None:
        raise OperationContractError(
            "UNSUPPORTED_VERSION",
            f"Unsupported Wwise version {version!r}.",
        )
    registry = ExecutionContractRegistry()
    calls: list[dict[str, Any]] = []
    for index, raw_child_binding in enumerate(raw_calls):
        child, expected_child_schema_digest, api, args, options, validation = parse_child(
            raw_child_binding, version=version, index=index,
        )
        if not isinstance(api, str) or api not in allowed:
            raise OperationContractError(
                "UNDO_GROUP_INNER_NOT_ALLOWED",
                f"{api!r} is not an allowed waapi.undoGroup inner mutation for Wwise {version}.",
                details={
                    "index": index,
                    "api": api,
                    "version": version,
                    "allowed": sorted(allowed),
                },
            )
        contract = registry.describe(version, api)
        if contract.route != "transaction" or contract.effect != "project_mutation":
            raise OperationContractError(
                "UNDO_GROUP_INNER_ROUTE_MISMATCH",
                "Undo Group inner calls must remain ordinary packaged project-mutation transactions.",
                details={
                    "index": index,
                    "api": api,
                    "route": contract.route,
                    "effect": contract.effect,
                },
            )
        calls.append(
            {
                "child_operation": child.operation,
                "child_request": child.as_dict(),
                "child_schema_digest": expected_child_schema_digest,
                "api": api,
                "args": dict(args),
                "options": dict(options),
                "timeout_seconds": contract.timeout_seconds,
                "result_limit_bytes": contract.result_limit_bytes,
                **(
                    {
                        "request_validation": validation.as_dict(),
                        "request_validation_strength": (
                            "partial_reflected_schema"
                            if validation.unresolved_refs
                            else "complete_reflected_schema"
                        ),
                    }
                    if child.operation == "waapi.call"
                    else {"request_validation_strength": "dedicated_operation_preparation"}
                ),
            }
        )
    cancellation = arguments.get("failure_cancellation",
                                 "native-default" if version in {"2021.1", "2022.1"} else "undo-changes")
    if not isinstance(cancellation, str) or cancellation not in {"undo-changes", "preserve-changes", "native-default"}:
        raise OperationContractError("INVALID_ARGUMENT", "Unknown failure_cancellation choice.")
    if version in {"2021.1", "2022.1"} and cancellation != "native-default":
        raise OperationContractError("UNSUPPORTED_CANCELLATION_OPTION",
                                     "This pinned cancelGroup schema has no undo option; use native-default.")
    cancel_args = {} if cancellation == "native-default" else {"undo": cancellation == "undo-changes"}
    def phase(uri: str, args: Mapping[str, Any]) -> dict[str, Any]:
        phase_contract = registry.describe(version, uri)
        return {
            "uri": uri,
            "args": dict(args),
            "options": {},
            "timeout_seconds": phase_contract.timeout_seconds,
            "result_limit_bytes": phase_contract.result_limit_bytes,
        }

    plan = {
        "kind": "same_connection_undo_group",
        "version": version,
        "begin": phase(UNDO_BEGIN_GROUP_URI, {}),
        "calls": calls,
        "end": phase(UNDO_END_GROUP_URI, {"displayName": display_name}),
        "cancel": phase(UNDO_CANCEL_GROUP_URI, cancel_args),
        "same_connection_required": True,
        "automatic_retry": False,
    }
    plan_size = len(canonical_json_bytes(plan))
    if plan_size > UNDO_GROUP_MAX_PLAN_BYTES:
        raise OperationContractError(
            "UNDO_GROUP_PLAN_TOO_LARGE",
            "waapi.undoGroup immutable execution plan exceeds the packaged byte limit.",
            details={"size_bytes": plan_size, "limit_bytes": UNDO_GROUP_MAX_PLAN_BYTES},
        )
    return plan


def _compound_business_outcome_key(plan: Mapping[str, Any]) -> str:
    """Name one final business outcome that a child verifier owns."""

    kind = plan.get("kind")
    if kind == "same-guid-renamed":
        identity = {"object_id": plan.get("object_id"), "field": "name"}
    elif kind == "same-guid-notes":
        identity = {"object_id": plan.get("object_id"), "field": "notes"}
    elif kind in {"same-guid-property", "same-guid-reference"}:
        identity = {
            "object_id": plan.get("object_id"),
            "field_kind": kind,
            "field": plan.get("field"),
            "platform": plan.get("platform"),
        }
    elif kind == "object-linked-state":
        identity = {
            "object_id": plan.get("object_id"),
            "field_kind": kind,
            "field": plan.get("property"),
            "platform": plan.get("platform"),
        }
    elif kind == "soundbank-inclusions-exact":
        identity = {
            "soundbank_id": plan.get("soundbank_id"),
            "field": "inclusions",
        }
    elif kind == "switch-assignment-pair":
        identity = {
            "switch_container_id": plan.get("switch_container_id"),
            "child_id": plan.get("child_id"),
            "field": "assignment",
        }
    else:
        raise OperationContractError(
            "UNDO_GROUP_CHILD_VERIFIER_REQUIRED",
            "Compound Undo accepts only child operations with a supported "
            "final business-outcome verifier.",
            details={"verification_kind": kind},
        )
    # Preserve legal current-platform omission as a stable key value; do not
    # invent a platform token. Other outcome identity components must exist.
    if any(value is None for key, value in identity.items() if key != "platform"):
        raise OperationContractError(
            "UNDO_GROUP_CHILD_VERIFIER_REQUIRED",
            "Compound Undo child verification lacks its complete outcome identity.",
            details={"verification_kind": kind},
        )
    return canonical_sha256(identity)


def _require_compound_ordinary_creation(prepared: PreparedOperation) -> None:
    from .creation_observations import ordinary_creation_graph
    from .edit_history_business import MAX_OBSERVATIONS
    try:
        if prepared.request.operation != "object.create":
            raise ValueError("Creation history requires object.create")
        ordinary_creation_graph(prepared.verification_plan, prepared.pre_state,
            parent=prepared.resolved_roles.get("parent", {}).get("row"), max_observations=MAX_OBSERVATIONS)
    except ValueError as exc:
        raise OperationContractError("UNDO_GROUP_CHILD_OBSERVATION_REQUIRED", str(exc)) from exc


def _compound_field_outcome_scope(
    prepared: PreparedOperation, *, version: str, read: ReadCall, evidence: dict[str, Any],
) -> Mapping[str, Any] | None:
    """Bind field scope without equating selector spelling with independence."""
    plan = prepared.verification_plan
    kind = plan.get("kind")
    if kind not in {"same-guid-property", "same-guid-reference", "object-linked-state"}:
        return None
    evidence["compound_platform_scope_version"] = 1
    object_id = plan.get("object_id")
    field = plan.get("field", plan.get("property"))
    platform = plan.get("platform")
    scope: dict[str, Any] = {"object_id": object_id, "field": field, "platform": platform, "kind": "unknown"}
    if kind == "object-linked-state":
        return {**scope, "kind": "all"}
    needs_current = kind == "same-guid-property" and platform is None
    needs_alias = isinstance(platform, str) and not _compound_platform_guid(platform)
    if needs_current or needs_alias:
        if version == "2021.1":
            raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN",
                "The compound field needs a live effective-platform binding that this pinned lane does not yet provide.",
                details={"field": field, "implementation_obligation": "current_platform_or_global_linkage_observer"})
        context = read(GET_PROJECT_INFO_URI, {}, {})
        if needs_current:
            platform = context.get("currentPlatformId")
            if not _compound_project_platform(context, platform):
                raise OperationContractError("INVALID_READBACK", "Compound current-platform binding requires one non-null currentPlatformId matching exactly one project platform.")
            expected = evidence.setdefault("compound_current_platform", platform)
            if not _same_identity(expected, platform):
                raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN", "Current platform changed during compound preparation.")
        else:
            rows = context.get("platforms")
            matches = [row for row in rows if isinstance(row, Mapping) and row.get("name") == platform] if isinstance(rows, list) else []
            if len(matches) != 1 or not _compound_project_platform(context, matches[0].get("id")):
                raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN", "The explicit platform name did not resolve exactly in live project platforms.", details={"platform": platform})
            previous = evidence.setdefault("compound_platform_aliases", {}).setdefault(str(platform), matches[0]["id"])
            if not _same_identity(previous, matches[0]["id"]):
                raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN", "A platform name changed identity during compound preparation.")
            platform = matches[0]["id"]
    scope["platform"] = platform
    # setReference's platform links the reference; its omission is not documented
    # as setProperty's current-platform shorthand. Do not share that inference.
    if kind == "same-guid-property" and version in {"2023.1", "2024.1", "2025.1"}:
        info = prepared.pre_state.get("field_info", {})
        if isinstance(info, Mapping) and info.get("supports", {}).get("unlink") is True and _compound_platform_guid(platform):
            args = {"object": object_id, "property": field, "platform": platform}
            result = read(OBJECT_IS_LINKED_URI, args, {})
            linked = result.get("linked")
            if type(linked) is not bool:
                raise OperationContractError("INVALID_READBACK", "Compound linkage observation requires an explicit linked boolean.")
            evidence.setdefault("compound_linkage_guards", []).append({"args": args, "linked": linked})
            scope["kind"] = "all" if linked else "platform"
    return scope


def _compound_outcome_scopes(prepared: PreparedOperation, *, version: str, read: ReadCall, evidence: dict[str, Any]):
    """Own each materialized field, including Render-induced writes, separately."""
    plan, state = prepared.verification_plan, prepared.pre_state
    kind = plan.get("kind")
    scopes = []
    if kind == 'object-create-graph' and plan.get('list') is not None:
        from .creation_observations import compound_root_list_creation_scope
        try:
            guard = compound_root_list_creation_scope(plan, state)
        except ValueError as exc:
            raise OperationContractError('UNDO_GROUP_CHILD_OBSERVATION_REQUIRED', str(exc)) from exc
        return [{'object_id': plan['parent_id'], 'field': plan['list'], 'kind': 'all', 'platform': None},
            {'object_id': plan['parent_id'], 'field': 'notes', 'kind': 'all', 'platform': None},
            *({'object_id': row['id'], 'field': field, 'kind': 'all', 'platform': None}
                for row in guard['members'] for field in ('name', 'notes'))]
    if kind in {"object-create-graph", "object-set-batch"} and state.get("owned_result_stages"):
        from .creation_observations import compound_source_creation_graphs
        try:
            groups = compound_source_creation_graphs(plan, state)
        except ValueError as exc:
            raise OperationContractError("UNDO_GROUP_CHILD_OBSERVATION_REQUIRED", str(exc)) from exc
        paths = state['owned_result_stages']['prospective_paths']
        from .owned_result_stages import preservation_rows
        def source_key(node):
            path = paths[node['request_path']]
            if path is not None:
                return 'path:' + path.casefold()
            owner_path = paths[node['parent_request_path']]
            if not isinstance(owner_path, str) or node.get('collection') in {None, 'children'}:
                raise OperationContractError('UNDO_GROUP_CHILD_OBSERVATION_REQUIRED', 'Owned List requires its exact ordinary source owner scope.')
            return 'owned-list:' + owner_path.casefold() + ':' + node['collection']
        # The complete fresh tree belongs to its ordinary root (or retained
        # owner's List). Nested opaque members need no invented path scopes.
        scopes = [{"object_id": source_key(node),
            "field": "presence", "kind": "all", "platform": None} for group in groups
            for node in group['nodes'] if node['request_path'] == group['root']] + [
            {'object_id': row['id'], 'field': 'notes', 'kind': 'all', 'platform': None}
            for row, _ in preservation_rows({'verification_plan': plan, 'pre_state': state})]
        for node in plan['nodes']:
            if node.get('existing_target') or node.get('preexisting_id'):
                for kind, fields in (('same-guid-reference', node.get('references', [])),
                        ('same-guid-property', node.get('properties', []))):
                    for field in fields:
                        child = replace(prepared, verification_plan={'kind': kind,
                            'object_id': node.get('preexisting_id') or node['target_id'],
                            'field': field['name'], 'platform': node.get('platform')})
                        scopes.append(_compound_field_outcome_scope(child, version=version, read=read, evidence=evidence))
        by_path = {node['request_path']: node for node in plan['nodes']}
        for profile in state['owned_result_stages'].get('lists', []):
            owner = by_path[profile['owner']]
            if owner.get('existing_target') or owner.get('preexisting_id'):
                scopes.append({'object_id': owner.get('preexisting_id') or owner['target_id'],
                    'field': profile['name'], 'kind': 'all', 'platform': None})
            # Append preserves these exact rows; replacement requires their
            # absence. Neither may compose with a child changing those objects.
            scopes.extend({'object_id': row['id'], 'field': field, 'kind': 'all', 'platform': None}
                for row in profile['before'] for field in ('name', 'notes'))
        from .creation_observations import compound_source_removed_ids
        scopes.extend({'object_id': object_id, 'field': '*', 'kind': 'all', 'platform': None}
            for object_id in sorted(compound_source_removed_ids(plan, state)))
        return scopes
    if kind == "object-create-graph":
        _require_compound_ordinary_creation(prepared)
        from .creation_observations import ordinary_creation_graph
        _, paths = ordinary_creation_graph(plan, state, parent=prepared.resolved_roles.get("parent", {}).get("row"))
        return [{"object_id": "path:" + path.casefold(), "field": "presence", "kind": "all", "platform": None}
            for path in paths.values()]
    elif kind == "object-set-batch":
        nodes = plan.get("nodes", [])
        if (prepared.request.operation != "object.set" or not nodes
                or any(node.get("existing_target") is not True or node.get("preexisting_id") is not None
                    or node.get("import") or node.get("children_request_paths") or node.get("list_request_paths")
                    or node.get("list_snapshots") or node.get("requested_language") for node in nodes)
                or plan.get("replaced_subtree_rows") or plan.get("replaced_list_subtree_rows")):
            raise OperationContractError("UNDO_GROUP_CHILD_OBSERVATION_REQUIRED",
                "Compound object.set currently needs existing-only ordinary fields; graph/List/restoration remain implementation obligations.")
        proofs = state.get("existing_field_observations", [])
        for node in nodes:
            if node.get("requested_name") != node.get("original_name"):
                scopes.append({"object_id": node["target_id"], "field": "name", "platform": None, "kind": "all"})
            if node.get("notes_supplied"):
                scopes.append({"object_id": node["target_id"], "field": "notes", "platform": None, "kind": "all"})
            for field_kind, key in (("same-guid-property", "properties"), ("same-guid-reference", "references")):
                for field in node.get(key, []):
                    if (field_kind == "same-guid-property" and ("value" not in field or not isinstance(field["value"], (str, bool, int, float)))
                            or field_kind == "same-guid-reference" and ("target_id" not in field or not (field["target_id"] is None or isinstance(field["target_id"], str)))):
                        raise OperationContractError("UNDO_GROUP_CHILD_OBSERVATION_REQUIRED", "Compound field union needs its complete observation.")
                    matching = [item for proof in proofs if proof.get("request_path") == node["request_path"]
                        for item in proof.get("fields", []) if item.get("field") == field["name"]]
                    info = matching[0].get("field_info", {}) if len(matching) == 1 else {}
                    child = replace(prepared, verification_plan={"kind": field_kind, "object_id": node["target_id"],
                        "field": field["name"], "platform": node.get("platform")}, pre_state={"field_info": info})
                    scopes.append(_compound_field_outcome_scope(child, version=version, read=read, evidence=evidence))
    elif kind in {"same-guid-property", "same-guid-reference", "object-linked-state"}:
        scopes.append(_compound_field_outcome_scope(prepared, version=version, read=read, evidence=evidence))
    elif kind in {"same-guid-notes", "same-guid-renamed"}:
        scopes.append({"object_id": plan["object_id"], "field": "notes" if kind.endswith("notes") else "name",
            "platform": None, "kind": "all"})
    else:
        scopes.append({"object_id": "business:" + _compound_business_outcome_key(plan), "field": "outcome",
            "platform": None, "kind": "all"})
    # A selected later Render can also write earlier slots. They participate in
    # the same collision algebra as explicit property/object.set declarations.
    for chain in state.get("effect_render_chains", []):
        for item in chain.get("snapshots", []):
            for field in item.get("after_changes", {}):
                matches = [info for info in chain["metadata"]
                    if str(info["scope"].get("object_id")).upper() == str(item["object_id"]).upper() and info["field"] == field]
                info = matches[0]["normalized"] if matches else {}
                child = replace(prepared, verification_plan={"kind": "same-guid-property", "object_id": item["object_id"],
                    "field": field, "platform": chain.get("platform")}, pre_state={"field_info": info})
                scopes.append(_compound_field_outcome_scope(child, version=version, read=read, evidence=evidence))
    return scopes


def prepare(
    *, request: OperationRequest, arguments, read: ReadCall, metadata, warnings,
    parse_child: Callable, prepare_child: Callable, build_plan: Callable,
) -> tuple[SemanticPreview, dict[str, Any], dict[str, Any]]:
    execution_plan = build_plan(request.version, arguments)
    prepared_children: list[Mapping[str, Any]] = []
    platform_outcomes: dict[tuple[str, str], list[tuple[int, Mapping[str, Any]]]] = {}
    for index, child_plan in enumerate(execution_plan["calls"]):
        child_request = parse_child(
            child_plan["child_request"],
            expected_version=request.version,
        )
        if child_request.operation == "waapi.call":
            prepared_children.append(dict(child_plan))
            continue
        child_prepared = prepare_child(child_request, read_call=read, compound_child=True)
        child_scopes = _compound_outcome_scopes(child_prepared, version=request.version, read=read, evidence=metadata)
        child_scopes.extend({'object_id': object_id, 'field': 'presence', 'kind': 'identity-read', 'platform': None}
            for object_id in sorted({role['row']['id'] for role in child_prepared.resolved_roles.values()}))
        for scope in child_scopes:
            field_key = (_identity_key(scope["object_id"]), str(scope["field"]))
            previous_scopes = platform_outcomes.setdefault(field_key, [])
            matching_scopes = [row for key, rows in platform_outcomes.items()
                if key[0] == field_key[0] and (key[1] == field_key[1] or '*' in {key[1], field_key[1]})
                for row in rows]
            for previous_index, previous_scope in matching_scopes:
                if previous_index == index:
                    continue  # Explicit and induced writes within one sealed child are one outcome.
                if ('identity-read' in {scope['kind'], previous_scope['kind']}
                        and '*' not in {scope['field'], previous_scope['field']}):
                    continue  # Shared exact identities conflict only with their removal.
                same_platform = (_same_identity(scope["platform"], previous_scope["platform"])
                    if _compound_platform_guid(scope["platform"]) and _compound_platform_guid(previous_scope["platform"])
                    else scope["platform"] == previous_scope["platform"])
                if scope["kind"] == "all" or previous_scope["kind"] == "all" or same_platform:
                    raise OperationContractError("UNDO_GROUP_OVERLAPPING_OUTCOME",
                        "Compound children affect the same final field and effective platform scope.",
                        details={"first_index": previous_index, "second_index": index, "field": scope["field"]})
                if scope["kind"] != "platform" or previous_scope["kind"] != "platform":
                    raise OperationContractError("UNDO_GROUP_PLATFORM_SCOPE_UNPROVEN",
                        "Distinct platform selectors need live unlinked scope evidence before their outcomes can be composed.",
                        details={"first_index": previous_index, "second_index": index,
                            "field": scope["field"], "implementation_obligation": "effective_platform_and_linkage_scope"})
            previous_scopes.append((index, scope))
        child_dispatch = child_prepared.semantic_preview.dispatch_payload()
        if child_dispatch.get("uri") != child_plan["api"]:
            raise OperationContractError(
                "UNDO_GROUP_INNER_ROUTE_MISMATCH",
                "Dedicated Undo child preparation changed its exact native URI.",
                details={"index": index, "operation": child_request.operation},
            )
        prepared_children.append(
            {
                **dict(child_plan),
                "args": dict(child_dispatch.get("args", {})),
                "options": dict(child_dispatch.get("options", {})),
                "prepared_operation": child_prepared.as_dict(),
                "request_validation_strength": "dedicated_operation_preparation",
            }
        )
    from .creation_observations import require_compound_creation_scope
    require_compound_creation_scope(prepared_children)
    if any(stage.get('lists') or any('targets' in field for field in stage.get('deferred', []))
            or (child.get('prepared_operation', {}).get('verification_plan', {}).get('kind') == 'object-create-graph'
                and child['prepared_operation']['verification_plan'].get('list') is not None)
            for child in prepared_children
            for stage in [child.get('prepared_operation', {}).get('pre_state', {}).get('owned_result_stages', {})]):
        warnings.append("This group's verification checks its requested child changes. Undo/redo restoration for created List members remains unobserved; "
            'this source does not provide a supported history expectation receipt. Cancellation is not proof of rollback.')
    from .object_graph_paths import prepare_compound_path_context
    try:
        compound_path_context = prepare_compound_path_context(prepared_children, read=read)
    except ValueError as exc:
        raise OperationContractError('UNDO_GROUP_GRAPH_PATH_DEPENDENCY_UNPROVEN', str(exc)) from exc
    if compound_path_context is not None:
        from .object_graph_paths import compound_phase_arguments
        for index, child in enumerate(prepared_children):
            child['args'] = compound_phase_arguments(prepared_children, index, compound_path_context)
    execution_plan = {
        **execution_plan,
        "calls": prepared_children,
        **({'path_context': compound_path_context} if compound_path_context is not None else {}),
    }
    prepared_plan_size = len(canonical_json_bytes(execution_plan))
    if prepared_plan_size > UNDO_GROUP_MAX_PLAN_BYTES:
        raise OperationContractError(
            "UNDO_GROUP_PLAN_TOO_LARGE",
            "waapi.undoGroup prepared execution plan exceeds the packaged byte limit.",
            details={
                "size_bytes": prepared_plan_size,
                "limit_bytes": UNDO_GROUP_MAX_PLAN_BYTES,
            },
        )
    begin = execution_plan["begin"]
    preview = SemanticPreview(
        envelope=SemanticEnvelope(
            uri=str(begin["uri"]),
            args=dict(begin["args"]),
            options=dict(begin["options"]),
            metadata={
                "compound_operation": "waapi.undoGroup",
                "execution_plan": execution_plan,
                "model_authored_code": False,
            },
        ),
        source_note_family="same-connection-undo-group",
        version=request.version,
        requires_destructive_gate=True,
        raw_dispatch_allowed=False,
    )
    verification = {
        "kind": "undo-group-result-schemas",
        "version": request.version,
        "execution_plan": execution_plan,
        "business_state_verified": False,
    }
    cleanup = {
        "kind": "same_connection_cancel_on_inner_failure",
        "cancel": dict(execution_plan["cancel"]),
        "automatic_cleanup": "only_while_group_is_open_after_an_inner_failure",
        "automatic_retry": False,
        "rollback_verified": False,
    }
    metadata["execution_plan"] = execution_plan
    return preview, verification, cleanup


def guard(
    *, operation, prepared, assertions, read_call: ReadCall, build_plan: Callable, validate_child: Callable,
) -> Mapping[str, Any]:
    request_payload = prepared.get("request")
    dispatch_payload = prepared.get("dispatch")
    pre_state = prepared.get("pre_state")
    if (
        not isinstance(request_payload, Mapping)
        or not isinstance(dispatch_payload, Mapping)
        or not isinstance(pre_state, Mapping)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "waapi.undoGroup preview lacks request, dispatch, or execution plan data.",
        )
    version = request_payload.get("version")
    arguments = request_payload.get("arguments")
    if not isinstance(version, str) or not isinstance(arguments, Mapping):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "waapi.undoGroup preview lacks versioned arguments.",
        )
    actual_plan = pre_state.get("execution_plan")
    base_plan = build_plan(version, arguments)
    expected_dispatch = {
        key: base_plan["begin"][key] for key in ("uri", "args", "options")
    }
    passed = isinstance(actual_plan, Mapping)
    child_assertions: list[Mapping[str, Any]] = []
    child_readbacks: list[Mapping[str, Any]] = []
    if passed:
        actual_calls = actual_plan.get("calls")
        base_calls = base_plan.get("calls")
        passed = (
            isinstance(actual_calls, list)
            and isinstance(base_calls, list)
            and len(actual_calls) == len(base_calls)
            and actual_plan.get("begin") == base_plan.get("begin")
            and actual_plan.get("end") == base_plan.get("end")
            and actual_plan.get("cancel") == base_plan.get("cancel")
            and dict(dispatch_payload) == expected_dispatch
        )
        if passed:
            for index, (actual_child, base_child) in enumerate(
                zip(actual_calls, base_calls, strict=True)
            ):
                if not isinstance(actual_child, Mapping):
                    passed = False
                    break
                binding_keys = (
                    "child_operation",
                    "child_request",
                    "child_schema_digest",
                    "api",
                    "timeout_seconds",
                    "result_limit_bytes",
                )
                binding_ok = all(
                    actual_child.get(key) == base_child.get(key)
                    for key in binding_keys
                )
                prepared_child = actual_child.get("prepared_operation")
                if isinstance(prepared_child, Mapping):
                    child_validation = validate_child(
                        prepared_child, read_call=read_call
                    )
                    binding_ok = binding_ok and child_validation.get("ok") is True
                    child_assertions.extend(
                        {
                            **dict(item),
                            "name": f"child[{index}] {item.get('name', 'role validation')}",
                        }
                        for item in child_validation.get("assertions", [])
                        if isinstance(item, Mapping)
                    )
                    child_readbacks.extend(
                        item
                        for item in child_validation.get("readbacks", [])
                        if isinstance(item, Mapping)
                    )
                else:
                    binding_ok = binding_ok and all(
                        actual_child.get(key) == base_child.get(key)
                        for key in ("args", "options", "request_validation")
                    )
                passed = passed and binding_ok
    if passed and isinstance(actual_plan, Mapping):
        from .object_graph_paths import prepare_compound_path_context
        def path_guard_read(uri, args, options):
            result = read_call(uri, args, options)
            child_readbacks.append({'role': 'compound-path-context-before', 'uri': uri,
                'args': args, 'options': options, 'result': result})
            return result
        try:
            rebuilt_context = prepare_compound_path_context(actual_plan['calls'], read=path_guard_read)
            context_unchanged = lifecycle_snapshot_equal(rebuilt_context, actual_plan.get('path_context'))
            from .object_graph_paths import compound_phase_arguments
            context_unchanged = context_unchanged and all(lifecycle_snapshot_equal(
                child.get('args'), compound_phase_arguments(actual_plan['calls'], index, rebuilt_context))
                for index, child in enumerate(actual_plan['calls']) if 'prepared_operation' in child)
        except ValueError:
            context_unchanged = False
        passed = passed and context_unchanged
        child_assertions.append({'name': 'compound original GUID ancestry is unchanged', 'passed': context_unchanged})
    current_platform_children = [
        child for child in actual_plan.get("calls", [])
        if isinstance(child, Mapping)
        and isinstance(child.get("prepared_operation"), Mapping)
        and child["prepared_operation"].get("verification_plan", {}).get("kind") == "same-guid-property"
        and child["prepared_operation"]["verification_plan"].get("platform") is None
    ] if isinstance(actual_plan, Mapping) else []
    if current_platform_children or "compound_current_platform" in pre_state:
        expected_platform = pre_state.get("compound_current_platform")
        actual_platform = None
        context = None
        if version != "2021.1" and _compound_platform_guid(expected_platform):
            context = read_call(GET_PROJECT_INFO_URI, {}, {})
            actual_platform = context.get("currentPlatformId") if isinstance(context, Mapping) else None
            child_readbacks.append({"role": "compound-current-platform", "uri": GET_PROJECT_INFO_URI,
                "args": {}, "options": {}, "result": dict(context) if isinstance(context, Mapping) else context})
        platform_unchanged = (_compound_project_platform(context, actual_platform)
                              and _same_identity(actual_platform, expected_platform))
        passed = passed and platform_unchanged
        child_assertions.append({"name": "compound omitted property platform unchanged", "passed": platform_unchanged,
                                 "evidence": {"expected": expected_platform, "actual": actual_platform}})
    platform_field_children = [child for child in actual_plan.get("calls", [])
        if isinstance(child, Mapping) and isinstance(child.get("prepared_operation"), Mapping)
        and child["prepared_operation"].get("verification_plan", {}).get("kind") in
            {"same-guid-property", "same-guid-reference", "object-linked-state"}
    ] if isinstance(actual_plan, Mapping) else []
    if platform_field_children:
        scope_bound = pre_state.get("compound_platform_scope_version") == 1
        passed = passed and scope_bound
        child_assertions.append({"name": "compound effective platform scopes were prepared", "passed": scope_bound})
    aliases = pre_state.get("compound_platform_aliases", {})
    if aliases:
        context = read_call(GET_PROJECT_INFO_URI, {}, {})
        rows = context.get("platforms") if isinstance(context, Mapping) else None
        child_readbacks.append({"role": "compound-platform-aliases", "uri": GET_PROJECT_INFO_URI,
            "args": {}, "options": {}, "result": dict(context) if isinstance(context, Mapping) else context})
        for name, expected_id in aliases.items():
            matches = [row for row in rows if isinstance(row, Mapping) and row.get("name") == name] if isinstance(rows, list) else []
            unchanged = (len(matches) == 1 and _compound_project_platform(context, matches[0].get("id"))
                         and _same_identity(matches[0].get("id"), expected_id))
            passed = passed and unchanged
            child_assertions.append({"name": "compound platform name still resolves to its sealed GUID", "passed": unchanged,
                "evidence": {"name": name, "expected": expected_id, "actual": matches}})
    for guard in pre_state.get("compound_linkage_guards", []):
        args = guard["args"]
        result = read_call(OBJECT_IS_LINKED_URI, args, {})
        actual_linked = result.get("linked") if isinstance(result, Mapping) else None
        unchanged = type(actual_linked) is bool and actual_linked is guard["linked"]
        passed = passed and unchanged
        child_readbacks.append({"role": "compound-linkage", "uri": OBJECT_IS_LINKED_URI,
            "args": dict(args), "options": {}, "result": dict(result) if isinstance(result, Mapping) else result})
        child_assertions.append({"name": "compound field linkage unchanged", "passed": unchanged,
            "evidence": {"args": dict(args), "expected": guard["linked"], "actual": actual_linked}})
    assertions.append(
        {
            "name": "waapi.undoGroup execution plan still matches the immutable reviewed composite",
            "passed": passed,
            "evidence": {
                "expected_plan": base_plan,
                "actual_plan": actual_plan,
                "expected_dispatch": expected_dispatch,
                "actual_dispatch": dict(dispatch_payload),
            },
        }
    )
    return {
        "contract": ROLE_VALIDATION_CONTRACT,
        "operation": operation,
        "ok": passed,
        "status": "valid" if passed else "repreview_required",
        "assertions": [
            _json_mapping(item) for item in (*assertions, *child_assertions)
        ],
        "readbacks": [_json_mapping(item) for item in child_readbacks],
    }


def verify(
    *,
    plan, execution_result, read_call: ReadCall, check, assertions, readbacks, verify_child: Callable,
) -> tuple[str, str, bool]:
    version = plan.get("version")
    execution_plan = plan.get("execution_plan")
    compound_payload = execution_result.get("result")
    if (
        not isinstance(version, str)
        or not isinstance(execution_plan, Mapping)
        or not isinstance(compound_payload, Mapping)
    ):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Undo Group verification lacks a versioned execution plan or recorded compound result.",
        )
    raw_phases = compound_payload.get("phases")
    phases = raw_phases if isinstance(raw_phases, list) else []
    inner_plan = execution_plan.get("calls")
    if not isinstance(inner_plan, list):
        raise OperationContractError(
            "INVALID_PREVIEW",
            "Undo Group execution plan lacks its inner call list.",
        )
    expected_uris = [UNDO_BEGIN_GROUP_URI]
    expected_uris.extend(
        item.get("api") for item in inner_plan if isinstance(item, Mapping)
    )
    expected_uris.append(UNDO_END_GROUP_URI)
    actual_uris = [
        phase.get("uri") if isinstance(phase, Mapping) else None
        for phase in phases
    ]
    check(
        "Undo Group recorded the exact immutable phase order",
        actual_uris == expected_uris,
        {"expected": expected_uris, "actual": actual_uris},
    )
    partial_schema = False
    child_business_state_verified = True
    verified_child_count = 0
    if actual_uris == expected_uris:
        for index, phase in enumerate(phases):
            if not isinstance(phase, Mapping):
                check(f"Undo Group phase {index} is structured", False, phase)
                continue
            dispatch_result = phase.get("dispatch_result")
            uri = phase.get("uri")
            if not isinstance(dispatch_result, Mapping) or not isinstance(uri, str):
                check(
                    f"Undo Group phase {index} recorded a structured dispatch result",
                    False,
                    dict(phase),
                )
                continue
            check(
                f"Undo Group phase {index} dispatch succeeded",
                dispatch_result.get("ok") is True,
                {"uri": uri, "error_code": dispatch_result.get("error_code")},
            )
            try:
                validation = validate_semantic_result(
                    uri,
                    dispatch_result.get("result"),
                    version=version,
                )
            except SemanticValidationError as exc:
                check(
                    f"Undo Group phase {index} result matches the packaged reflected schema",
                    False,
                    exc.as_dict(),
                )
            else:
                partial_schema = partial_schema or bool(validation.unresolved_refs)
                check(
                    f"Undo Group phase {index} result matches the packaged reflected schema",
                    True,
                    validation.as_dict(),
                )
        path_context = execution_plan.get('path_context')
        created_children = ()
        if path_context is not None:
            from .object_graph_paths import compound_created_child_roots
            created_children = compound_created_child_roots(inner_plan, phases)
        if path_context is not None:
            from .object_graph_paths import compound_expected_context, observe_compound_path_context
            path_context = compound_expected_context(path_context, inner_plan)
            context_assertion, context_read = observe_compound_path_context(path_context, read=read_call)
            assertions.append(context_assertion)
            readbacks.append(context_read)
        for index, child_plan in enumerate(inner_plan):
            if not isinstance(child_plan, Mapping):
                child_business_state_verified = False
                continue
            prepared_child = child_plan.get("prepared_operation")
            child_phase = phases[index + 1]
            dispatch_result = (
                child_phase.get("dispatch_result")
                if isinstance(child_phase, Mapping)
                else None
            )
            if not isinstance(prepared_child, Mapping) or not isinstance(
                dispatch_result, Mapping
            ):
                child_business_state_verified = False
                continue
            phase_path_context = None
            if path_context is not None or prepared_child.get('pre_state', {}).get('owned_result_stages'):
                from .object_graph_paths import compound_rename_edits
                phase_path_context = {'edits': compound_rename_edits(inner_plan[:index + 1])}
            child_verification = verify_child(
                prepared_child,
                execution_result=dispatch_result,
                read_call=read_call,
                compound_path_context=path_context,
                compound_created_children=created_children,
                compound_phase_path_context=phase_path_context,
            )
            verified_child_count += 1
            child_business_state_verified = (
                child_business_state_verified
                and child_verification.business_state_verified
            )
            assertion_start, readback_start = len(assertions), len(readbacks)
            assertions.extend(
                {
                    **dict(assertion),
                    "compound_child_index": index,
                    "name": (
                        f"Undo Group child[{index}] "
                        f"{assertion.get('name', 'postcondition')}"
                    ),
                }
                for assertion in child_verification.assertions
            )
            readbacks.extend(
                {
                    **dict(readback),
                    "compound_child_index": index,
                }
                for readback in child_verification.readbacks
            )
            # The parent owns these exact flattened ranges. No independent
            # child transaction or inferred after-state is manufactured.
            child_header = child_verification.as_dict()
            child_header.pop("assertions")
            child_header.pop("readbacks")
            assertions.append({
                "name": f"Undo Group child[{index}] actual observation association",
                "kind": "compound_child_observation",
                "passed": child_verification.business_state_verified,
                "evidence": {
                    "index": index,
                    "prepared_sha256": canonical_sha256(prepared_child),
                    **({'path_context_sha256': canonical_sha256(path_context),
                        'phase_args_sha256': canonical_sha256(child_plan['args']),
                        'created_children_sha256': canonical_sha256(created_children)} if path_context is not None else {}),
                    "dispatch_sha256": canonical_sha256(dispatch_result),
                    "verification": child_header,
                    "assertions": {"start": assertion_start, "count": len(assertions) - assertion_start,
                        "sha256": canonical_sha256(assertions[assertion_start:])},
                    "readbacks": {"start": readback_start, "count": len(readbacks) - readback_start,
                        "sha256": canonical_sha256(readbacks[readback_start:])},
                },
            })

    business_state_verified = (
        child_business_state_verified
        and verified_child_count == len(inner_plan)
    )
    success_status = (
        "verified" if business_state_verified else "result_schema_checked"
    )
    verification_strength = (
        "compound_child_readback"
        if business_state_verified
        else "compound_mixed_child_verification"
        if verified_child_count
        else (
            "partial_reflected_schema"
            if partial_schema
            else "complete_reflected_schema"
        )
    )
    return success_status, verification_strength, business_state_verified
