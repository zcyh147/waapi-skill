"""Verify create and set graph results, including preservation and ordered history evidence."""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from . import operation_limits, operation_rtpc
from .builders.common import SemanticValidationError
from .builders.identity import OBJECT_GET_URI
from .canonical import canonical_sha256
from .metadata_restrictions import condition_values_equal
from .operation_contracts import OperationContractError, ReadCall
from .operation_field_values import (
    _has_field,
    _native_snapshot_equal,
    _reference_requirement_matches,
    _reference_value_is_null,
    _typed_value_equal,
)
from .operation_graph_nodes import (
    OBJECT_SET_IMPORT_READBACK_FIELDS,
    _child_path,
    _object_spec_return_fields,
    _object_spec_row_matches,
)
from .operation_identity import IDENTITY_RETURN_FIELDS
from .operation_import import ImportContractError, regular_file_proof as import_regular_file_proof
from .operation_import_originals import (
    _import_candidate_ancestor_chain,
    _import_created_name_matches,
    _import_language_name,
    _import_originals_root_from_context,
    _import_originals_subfolder_matches,
    _import_path_leaf_name,
    _import_relative_original_path,
    _localized_import_read_language,
)
from .operation_object import (
    ObjectOperationContractError,
    ObjectResultNode,
    flatten_create_result,
    flatten_set_result,
)
from .operation_object_reads import (
    OBJECT_LIST_SNAPSHOT_FIELDS,
    _PLUGIN_GUID,
    _dedupe_fields,
    _object_class_matches,
    _object_type_matches,
    _object_type_token,
    _read_object_list_rows_with_evidence,
    _valid_object_id,
)
from .operation_plugin import (
    PluginOperationContractError,
    ValidatedPluginProperty,
    normalize_plugin_creation,
    plugin_verification_fields,
    verify_created_plugin_row,
)
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    parent_value as _parent_value,
    reference_identity as _reference_identity,
    object_rows as _rows,
    same_identity as _same_identity,
)
from .operation_replacement import OBJECT_REPLACE_SNAPSHOT_FIELDS, _normalize_object_list_snapshot
from .operation_rtpc_rows import (
    _observe_owned_reference_result,
    _owned_control_input_assertions,
    _owned_rtpc_outcome_signature,
    _rtpc_baseline_identities,
)
from .operation_verification import VerificationResult, _execution_payload, _verification


def _bind_object_set_result_nodes(
    result_nodes: Sequence[ObjectResultNode],
    specs: Sequence[Mapping[str, Any]],
    *,
    on_name_conflict: str,
    observed_rtpcs: Mapping[str, Mapping[str, Any]] | None = None,
    observed_owned_controls: Mapping[str, Mapping[str, Any]] | None = None,
    observed_actions: Mapping[str, Mapping[str, Any]] | None = None,
    observe_anonymous: Callable | None = None,
    observe_owned_reference: Callable | None = None,
    observe_control_surface: Callable | None = None,
) -> dict[str, ObjectResultNode]:
    """Bind sparse ``object.set`` associations to the sealed request graph.

    Wwise returns only parent associations that own created child/list objects;
    field-only targets may be absent and association order is not the request
    order.  Parent GUIDs are therefore the only trusted root binding.  Child
    rows are then matched inside that sealed parent topology.  Every explicitly
    requested new node is required exactly once.  Native ``importArg`` may also
    report object children that were created implicitly from the sealed media
    sources; those result-only subtrees are consumed here and proved later by
    the import hash/type/topology verifier.
    """

    spec_by_path: dict[str, Mapping[str, Any]] = {}
    children_by_parent: dict[str, list[Mapping[str, Any]]] = {}
    target_by_id: dict[str, Mapping[str, Any]] = {}
    for spec in specs:
        request_path = spec.get("request_path")
        if not isinstance(request_path, str) or request_path in spec_by_path:
            raise ObjectOperationContractError(
                "INVALID_RESULT_BINDING",
                "object.set verification contains a missing or duplicate request path.",
                details={"request_path": request_path},
            )
        spec_by_path[request_path] = spec
        parent_path = spec.get("parent_request_path")
        if isinstance(parent_path, str):
            children_by_parent.setdefault(parent_path, []).append(spec)
        if spec.get("existing_target") is True or spec.get("rtpc_update"):
            target_id = spec.get("target_id") or spec.get("preexisting_id")
            try:
                target_key = _identity_key(target_id)
            except OperationContractError as exc:
                raise ObjectOperationContractError(
                    "INVALID_RESULT_BINDING",
                    "object.set verification target lacks a sealed canonical identity.",
                    details={"request_path": request_path, "target_id": target_id},
                ) from exc
            if target_key in target_by_id:
                raise ObjectOperationContractError(
                    "INVALID_RESULT_BINDING",
                    "object.set verification contains duplicate sealed target identities.",
                    details={"target_id": target_id},
                )
            target_by_id[target_key] = spec

    returned_children: dict[str, list[ObjectResultNode]] = {}
    roots: list[ObjectResultNode] = []
    for node in result_nodes:
        if node.parent_request_path is None:
            roots.append(node)
        else:
            returned_children.setdefault(node.parent_request_path, []).append(node)

    bound: dict[str, ObjectResultNode] = {}
    anonymous_ids: dict[str, str] = {}
    seen_result_ids: dict[str, str] = {}

    def name_matches(node: ObjectResultNode, spec: Mapping[str, Any], *, owner_id=None) -> bool:
        from .documented_list_fields import inner_result_candidate
        inner_match = inner_result_candidate(spec, node.object, node.name)
        if inner_match is not None:
            return inner_match
        if spec.get("anonymous_list_member"):
            return node.name == "" and _same_identity(node.object, anonymous_ids.get(str(spec["request_path"])))
        if spec.get('action_constructor'):
            actual = (observed_actions or {}).get(node.object, {})
            return (node.name == '' and actual.get('name') == ''
                and _object_spec_row_matches(actual, spec, node.object)
                and _same_identity(_parent_value(actual.get('parent')), owner_id)
                and (not spec.get('notes_supplied') or spec.get('preexisting_id') is not None or actual.get('notes') == spec.get('requested_notes'))
                and all(_has_field(actual, prop['name']) and condition_values_equal(_field_value(actual, prop['name']), prop['value'])
                    for prop in spec.get('properties', []))
                and all(_reference_requirement_matches(actual, ref['name'], ref.get('target_id'))
                    for ref in spec.get('references', [])))
        if spec.get("rtpc_binding"):
            actual = (observed_rtpcs or {}).get(node.object, {})
            control = next((ref.get("target_id") for ref in spec.get("references", []) if ref["name"] == "ControlInput"), None)
            if spec.get("owned_control_input"):
                control = _reference_identity(_field_value(actual, "ControlInput"))
                proof = spec["owned_control_input"]
                input_row = (observed_owned_controls or {}).get((control, proof.get("platform")), {})
                if (input_row.get("name") != proof["name"] or input_row.get("type") != proof["type"]
                        or input_row.get("classId") != proof["class_id"]
                        or not _same_identity(_reference_identity(input_row.get("owner")), node.object)
                        or any(not _has_field(input_row, name) or not condition_values_equal(_field_value(input_row, name), value)
                            for name, value in proof["properties"].items())
                        or proof["notes"] is not None and input_row.get("notes") != proof["notes"]):
                    return False
                curve = _field_value(actual, "Curve")
                expected_curve = next(ref["curve"] for ref in spec["references"] if ref["name"] == "Curve")
                if (not isinstance(curve, Mapping) or not _native_snapshot_equal(curve.get("points"), expected_curve["points"])
                        or spec.get("notes_supplied") and actual.get("notes") != spec.get("requested_notes")):
                    return False
            return (node.name == "" and actual.get("name") == ""
                and actual.get("classId") == spec["class_id"]
                and _same_identity(_reference_identity(actual.get("owner")), owner_id)
                and _field_value(actual, "PropertyName") == spec["rtpc_binding"]["property"]
                and _same_identity(_reference_identity(_field_value(actual, "ControlInput")), control))
        requested_name = spec.get("requested_name")
        if not isinstance(requested_name, str):
            return False
        if spec.get("preexisting_id") is not None:
            return node.name == requested_name
        effective_conflict = spec.get("on_name_conflict", on_name_conflict)
        if effective_conflict == "rename" and spec.get("control_surface_constructor"):
            if observe_control_surface is None:
                return False
            actual = observe_control_surface(node.object, spec)
            return (bool(node.name) and actual.get("name") == node.name
                and _object_spec_row_matches(actual, spec, node.object)
                and _same_identity(_parent_value(actual.get("parent")), owner_id)
                and (not spec.get("notes_supplied") or actual.get("notes") == spec.get("requested_notes"))
                and all(_has_field(actual, prop["name"]) and condition_values_equal(_field_value(actual, prop["name"]), prop["value"])
                    for prop in spec.get("properties", []))
                and all(_reference_requirement_matches(actual, ref["name"], ref.get("target_id"))
                    for ref in spec.get("references", []) if "target_id" in ref))
        if effective_conflict == "rename":
            return node.name == requested_name or node.name.startswith(requested_name)
        return node.name == requested_name

    def consume_import_result_subtree(
        node: ObjectResultNode,
        *,
        import_parent_path: str,
    ) -> None:
        if node.reference_lists:
            raise ObjectOperationContractError("INVALID_RESULT_SHAPE", "Implicit import objects have no sealed reference-list associations.")
        result_id_key = _identity_key(node.object)
        previous_path = seen_result_ids.get(result_id_key)
        if previous_path is not None:
            raise ObjectOperationContractError(
                "DUPLICATE_RESULT_IDENTITY",
                "object.set returned one object identity for multiple result nodes.",
                details={
                    "object_id": node.object,
                    "first_path": previous_path,
                    "request_path": node.request_path,
                },
            )
        seen_result_ids[result_id_key] = (
            f"{import_parent_path}.import-result:{node.request_path}"
        )
        for child in returned_children.get(node.request_path, ()):
            if child.collection != "children":
                raise ObjectOperationContractError(
                    "UNEXPECTED_RESULT_NODE",
                    "object.set import returned an unreviewed object-list association.",
                    details={
                        "import_parent_request_path": import_parent_path,
                        "object_id": child.object,
                        "collection": child.collection,
                    },
                )
            consume_import_result_subtree(
                child,
                import_parent_path=import_parent_path,
            )

    def bind_node(node: ObjectResultNode, spec: Mapping[str, Any]) -> None:
        request_path = str(spec.get("request_path"))
        if request_path in bound:
            raise ObjectOperationContractError(
                "DUPLICATE_RESULT_NODE",
                "object.set returned the same reviewed request node more than once.",
                details={"request_path": request_path},
            )
        result_id_key = _identity_key(node.object)
        previous_path = seen_result_ids.get(result_id_key)
        if previous_path is not None:
            raise ObjectOperationContractError(
                "DUPLICATE_RESULT_IDENTITY",
                "object.set returned one object identity for multiple result nodes.",
                details={"object_id": node.object, "first_path": previous_path, "request_path": request_path},
            )
        sealed_id = spec.get("target_id") if spec.get("existing_target") is True else spec.get("preexisting_id")
        if sealed_id is not None and not _same_identity(node.object, sealed_id):
            raise ObjectOperationContractError(
                "RESULT_IDENTITY_MISMATCH",
                "object.set returned a different identity for a sealed existing node.",
                details={"request_path": request_path, "expected": sealed_id, "actual": node.object},
            )
        reference_names = {reference["name"] for reference in spec.get("references", [])
            if reference.get("metadata_evidence") == "documented-list"}
        if not set(node.reference_lists) <= reference_names:
            raise ObjectOperationContractError("INVALID_RESULT_SHAPE",
                "Returned reference-list associations are not sealed for this exact result owner.",
                details={"request_path": request_path, "unrequested_lists": sorted(set(node.reference_lists) - reference_names)})
        bound[request_path] = node
        seen_result_ids[result_id_key] = request_path

        available = list(children_by_parent.get(request_path, ()))
        if any(child.get("anonymous_list_member") for child in available):
            if observe_anonymous is None:
                raise ObjectOperationContractError("INVALID_RESULT_BINDING", "Anonymous results require independent ordered membership")
            anonymous_ids.update(observe_anonymous(node.object, spec, available))
        returned = list(returned_children.get(node.request_path, ()))
        if any(child.get("owned_control_input") for child in available):
            # Association arrays have no ordering authority. Equivalent outcomes
            # use a canonical GUID/occurrence bijection; distinct outcomes still
            # require independent full-value matching below.
            rtpcs = iter(sorted((child for child in returned if child.collection == "RTPC"),
                key=lambda child: _identity_key(child.object)))
            returned = [next(rtpcs) if child.collection == "RTPC" else child for child in returned]
        action_assignment = {}
        action_specs = [child for child in available if child.get('action_constructor')]
        if action_specs:
            # Like owned RTPCs, unnamed Actions bind by independent full-value
            # readback and canonical GUID occurrences, never association order.
            actions = sorted((child for child in returned if child.collection == 'children'
                and (observed_actions or {}).get(child.object, {}).get('type') == 'Action'),
                key=lambda child: _identity_key(child.object))
            if len(actions) != len(action_specs) or len({_identity_key(child.object) for child in actions}) != len(actions):
                raise ObjectOperationContractError('ACTION_RESULT_POPULATION_MISMATCH',
                    'Every new Action needs one distinct returned GUID inside its exact Event')
            # A bounded complete matching also handles overlapping requests,
            # e.g. the same action once with explicit notes and once without.
            edges = {candidate['request_path']: [child for child in actions
                if name_matches(child, candidate, owner_id=node.object)] for candidate in action_specs}
            assigned = {}
            def assign(path, visited):
                for child in edges[path]:
                    key = _identity_key(child.object)
                    if key in visited:
                        continue
                    visited.add(key)
                    if key not in assigned or assign(assigned[key], visited):
                        assigned[key] = path
                        return True
                return False
            if not all(assign(path, set()) for path in sorted(edges, reverse=True)):
                raise ObjectOperationContractError('ACTION_RESULT_OUTCOME_MISMATCH',
                    'Returned Action GUIDs do not satisfy every sealed constructor occurrence')
            action_assignment = {path: key for key, path in assigned.items()}
        for owned in available:
            if owned.get("owned_reference") and owned.get("collection") == "ControlInput" and not any(
                    child.collection == "ControlInput" for child in returned):
                if observe_owned_reference is None:
                    raise ObjectOperationContractError("INVALID_RESULT_BINDING", "Sparse owned reference outcomes require exact-ID reference readback")
                identity, name = observe_owned_reference(node.object, "ControlInput")
                returned.append(ObjectResultNode(node.request_path + ".@ControlInput[0]", node.request_path,
                    identity, name, 0, "ControlInput"))
        def exact_control_name(child, candidate):
            return (candidate.get("control_surface_constructor") and candidate.get("preexisting_id") is None
                and candidate.get("on_name_conflict", on_name_conflict) == "rename"
                and child.collection == candidate.get("collection", "children")
                and child.name == candidate.get("requested_name"))
        # Reserve exact declaration names before considering unrelated native
        # names. Remaining fallbacks must still have one independent match;
        # association array order never chooses between ambiguous candidates.
        returned = sorted(returned, key=lambda child: not any(exact_control_name(child, candidate) for candidate in available))
        for child in returned:  # result-relative parent path
            collection_matches = [
                candidate
                for candidate in available
                if child.collection
                == candidate.get("collection", "children")
            ]
            sealed_matches = [
                candidate
                for candidate in collection_matches
                if candidate.get("preexisting_id") is not None
                and _same_identity(child.object, candidate.get("preexisting_id"))
            ]
            exact_names = [candidate for candidate in collection_matches if exact_control_name(child, candidate)]
            matches = sealed_matches or [
                candidate
                for candidate in (exact_names or collection_matches)
                if (name_matches(child, candidate, owner_id=node.object)
                    and (not candidate.get('action_constructor')
                        or action_assignment.get(candidate['request_path']) == _identity_key(child.object)))
            ]
            if (len(matches) > 1 and all(candidate.get("owned_control_input") for candidate in matches)
                    and len({_owned_rtpc_outcome_signature(candidate) for candidate in matches}) == 1):
                matches = [min(matches, key=lambda candidate: candidate["request_path"])]
            if (
                not matches
                and child.collection == "children"
                and isinstance(spec.get("import"), Mapping)
            ):
                consume_import_result_subtree(
                    child,
                    import_parent_path=request_path,
                )
                continue
            if len(matches) != 1:
                raise ObjectOperationContractError(
                    "UNEXPECTED_RESULT_NODE",
                    "object.set returned a child that cannot be bound uniquely inside the sealed request topology.",
                    details={
                        "parent_request_path": request_path,
                        "object_id": child.object,
                        "name": child.name,
                        "candidate_paths": [candidate.get("request_path") for candidate in matches],
                    },
                )
            matched = matches[0]
            available.remove(matched)
            bind_node(child, matched)

    for root in roots:
        target = target_by_id.get(_identity_key(root.object))
        if target is None:
            raise ObjectOperationContractError(
                "UNKNOWN_RESULT_ASSOCIATION",
                "object.set returned an association for an unsealed parent identity.",
                details={"object_id": root.object, "name": root.name},
            )
        bind_node(root, target)

    for target in target_by_id.values():
        if target.get("owned_control_input_replacement") and target["request_path"] not in bound:
            # Existing GUID is already sealed. Sparse field-only results gain
            # no identity authority: the owned edge is read independently.
            bind_node(ObjectResultNode("$sparse." + target["request_path"], None,
                target["target_id"], target["requested_name"], 0, None), target)

    required_new_paths = {
        str(spec.get("request_path"))
        for spec in specs
        if spec.get("existing_target") is not True and spec.get("preexisting_id") is None
    }
    missing = sorted(required_new_paths - set(bound))
    if missing:
        raise ObjectOperationContractError(
            "MISSING_RESULT_NODES",
            "object.set omitted one or more newly requested child nodes from its sparse result associations.",
            details={"missing": missing},
        )
    return bound


def defer_render_chains(plan, pre_state, assertions):
    deferred_render_chains = [chain for chain in (pre_state or {}).get("effect_render_chains", [])
        if plan.get("kind") in {"object-create-graph", "object-set-batch"}
        and any("target_request_path" in intent for snapshot in chain["snapshots"]
            for intent in snapshot.get("reference_changes", {}).values())]
    # Keep a failing assertion until the normal graph association proof is reached.
    # Malformed/early graph outcomes can never silently omit a deferred chain.
    render_association = {"name": "planned Render chains reach the owned graph association proof",
        "passed": False, "evidence": {"chain_count": len(deferred_render_chains)}}
    if deferred_render_chains:
        assertions.append(render_association)
    return deferred_render_chains, render_association


def verify(
    *, operation: str, kind: str, plan: Mapping[str, Any], pre_state: Mapping[str, Any],
    prepared: Mapping[str, Any], execution_result: Mapping[str, Any], read_call: ReadCall,
    assertions, readbacks, check, check_result_schema, read_object, read_direct_children,
    deferred_render_chains, render_association, field_platform_read,
    compound_path_context, compound_phase_path_context, compound_created_children,
) -> VerificationResult:
    """Check the sealed create/set topology before recording optional history evidence."""
    from .edit_history_business import observe_field_read_platform

    success_status = "verified"
    verification_strength = "operation_specific_readback"
    business_state_verified = True
    created_history_metadata: list[tuple[Mapping[str, Any], str]] = []
    version = plan.get("version")
    if not isinstance(version, str):
        raise OperationContractError("INVALID_PREVIEW", "Object graph verification lacks a version.")
    uri = "ak.wwise.core.object.create" if kind == "object-create-graph" else "ak.wwise.core.object.set"
    check_result_schema(uri, version)
    raw_specs = plan.get("nodes")
    if not isinstance(raw_specs, list) or not all(isinstance(row, Mapping) for row in raw_specs):
        raise OperationContractError("INVALID_PREVIEW", "Object graph verification nodes are malformed.")
    specs = [dict(row) for row in raw_specs]
    history_graph = False
    owned_stage_identities = None
    if pre_state.get("owned_result_stages"):
        from .owned_result_stages import validate as validate_owned_stages
        try:
            owned_stage_identities = validate_owned_stages(prepared, execution_result, context=compound_phase_path_context)
        except (ValueError, KeyError, TypeError, StopIteration, SemanticValidationError) as exc:
            check("Actual owned result stages match their immutable declaration and independent observations", False, {"error": str(exc)})
        else:
            check("Actual owned result stages match their immutable declaration and independent observations", True,
                {"sha256": canonical_sha256(execution_result['owned_result_execution'])})
            from .owned_result_stages import reference_list_assertions
            for assertion in reference_list_assertions(prepared, execution_result, read=read_call):
                check(assertion['name'], assertion['passed'], assertion['evidence'])
        from .creation_observations import ordinary_staged_creation_graphs
        try:
            ordinary_staged_creation_graphs(plan, pre_state)
        except ValueError:
            pass
        else:
            history_graph = True
    if kind == "object-create-graph" and not pre_state.get("owned_result_stages") and len(specs) > 1:
        from .creation_observations import ordinary_creation_graph
        try:
            ordinary_creation_graph(plan, pre_state or {}, parent=prepared.get("resolved_roles", {}).get("parent", {}).get("row"))
        except ValueError:
            pass  # Richer unions retain their existing source verifier.
        else:
            history_graph = True
    renamed_owner_rows = {}
    def read_renamed_owner(object_id):
        if object_id not in renamed_owner_rows:
            observations = read_object(object_id=object_id, fields=IDENTITY_RETURN_FIELDS)
            if len(observations) != 1 or not _same_identity(observations[0].get("id"), object_id):
                raise ValueError("Renamed List owner must retain its exact GUID")
            renamed_owner_rows[object_id] = observations[0]
        return renamed_owner_rows[object_id]
    verified_import_direct_child_ids: dict[str, set[str]] = {}
    object_set_originals_root: str | None = None
    if kind == "object-set-batch" and any(
        isinstance(spec.get("import"), Mapping) for spec in specs
    ):
        raw_pre_state = prepared.get("pre_state")
        raw_import_guard = (
            raw_pre_state.get("import_guard")
            if isinstance(raw_pre_state, Mapping)
            else None
        )
        raw_originals_context = (
            raw_import_guard.get("originals_context")
            if isinstance(raw_import_guard, Mapping)
            else None
        )
        object_set_originals_root = _import_originals_root_from_context(
            raw_originals_context,
            version=version,
        )
    payload = _execution_payload(execution_result)
    if pre_state.get("music_transitions"):
        from .music_transitions import verify as verify_music_transitions, without_result_tree as without_transition_result
        for proof in pre_state["music_transitions"]:
            try:
                transition_checks, transition_identities = verify_music_transitions(proof, payload, read=read_call)
                assertions.extend(transition_checks)
                readbacks.append({"role": "music-transition-verified-identities", "identities": transition_identities,
                    "scope": proof["verification_scope"]})
            except OperationContractError as exc:
                check("Transition root and rules are independently readable", False, exc.as_dict())
        payload = without_transition_result(payload, proof)
    if pre_state.get("music_playlists"):
        from .music_playlist import verify as verify_music_playlist, without_result_tree
        for proof in pre_state["music_playlists"]:
            try:
                playlist_checks, playlist_identities = verify_music_playlist(proof, payload, read=read_call)
                assertions.extend(playlist_checks)
                readbacks.append({"role": "music-playlist-verified-occurrences", "identities": playlist_identities,
                    "scope": proof["verification_scope"], "native_order_evidence": proof["ordered_getter_evidence"]})
            except OperationContractError as exc:
                check("Music Playlist exact ordered tree is independently readable", False, exc.as_dict())
        payload = without_result_tree(payload)
    result_nodes: tuple[ObjectResultNode, ...] = ()
    result_by_path: dict[str, ObjectResultNode] = {}
    try:
        if owned_stage_identities is not None:
            # Project the validated business association roster, never a
            # synthetic merged native response. Every native stage stays
            # separately retained in owned_result_execution.
            result_by_path = {spec['request_path']: ObjectResultNode(spec['request_path'], spec.get('parent_request_path'),
                owned_stage_identities[spec['request_path']]['id'], owned_stage_identities[spec['request_path']]['name'],
                len([child for child in specs if child.get('parent_request_path') == spec['request_path']]), spec.get('collection'))
                for spec in specs}
            result_nodes = tuple(result_by_path.values())
        elif kind == "object-create-graph":
            result_nodes = flatten_create_result(payload)
            result_by_path = {row.request_path: row for row in result_nodes}
        else:
            raw_list_names = plan.get("list_names", [])
            if not isinstance(raw_list_names, list) or not all(
                isinstance(item, str) for item in raw_list_names
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "Object-set list-name verification scope is malformed.",
                )
            result_nodes = flatten_set_result(
                payload,
                allowed_lists=raw_list_names,
                reference_lists=sorted({reference["name"] for spec in specs
                    for reference in spec.get("references", [])
                    if reference.get("metadata_evidence") == "documented-list"}),
            )
            observed_rtpcs, observed_owned_controls = {}, {}
            if any(spec.get("rtpc_binding") for spec in specs):
                for result_node in result_nodes:
                    if result_node.collection == "RTPC":
                        observations = read_object(object_id=result_node.object,
                            fields=("id", "name", "type", "path", "classId", "owner", "notes", "PropertyName", "ControlInput", "Curve"))
                        if len(observations) != 1 or not _same_identity(observations[0].get("id"), result_node.object):
                            raise ObjectOperationContractError("INVALID_READBACK", "Returned RTPC must resolve by its exact GUID once")
                        observed_rtpcs[result_node.object] = observations[0]
                        if any(spec.get("owned_control_input") for spec in specs):
                            control_id = _reference_identity(_field_value(observations[0], "ControlInput"))
                            platforms = {spec["owned_control_input"].get("platform") for spec in specs if spec.get("owned_control_input")}
                            for platform in platforms if _valid_object_id(control_id) else ():
                                if (control_id, platform) in observed_owned_controls:
                                    continue
                                fields = ["id", "name", "type", "classId", "owner", "notes", *sorted({
                                    name for spec in specs for name in spec.get("owned_control_input", {}).get("properties", {})})]
                                control_rows = read_object(object_id=control_id, fields=fields, platform=platform)
                                if len(control_rows) != 1 or not _same_identity(control_rows[0].get("id"), control_id):
                                    raise ObjectOperationContractError("INVALID_READBACK", "Owned ControlInput must resolve by its exact GUID once")
                                observed_owned_controls[(control_id, platform)] = control_rows[0]
            observed_actions = {}
            action_specs = [spec for spec in specs if spec.get('action_constructor')]
            if action_specs:
                fields = _dedupe_fields(['parent', *[field for spec in action_specs for field in _object_spec_return_fields(spec)]])
                for result_node in result_nodes:
                    if result_node.collection == 'children':
                        rows = read_object(object_id=result_node.object, fields=fields)
                        if len(rows) != 1 or not _same_identity(rows[0].get('id'), result_node.object):
                            raise ObjectOperationContractError('INVALID_READBACK', 'Returned Action candidate must resolve exactly once by GUID')
                        observed_actions[result_node.object] = rows[0]
            def observe_anonymous(owner_id, owner_spec, children):
                # Native List order, not returned association order or post
                # values, assigns stable declaration identities.
                anonymous = [child for child in children if child.get("anonymous_list_member")]
                collections = {child.get("collection") for child in anonymous}
                if (not collections <= {"Effects", "Markers", "Paths"} or any(child.get("collection") == "Markers"
                        and not isinstance(child.get("manual_marker"), Mapping) for child in anonymous)
                        or any(child.get("collection") == "Paths" and not isinstance(child.get("media_pool_database"), Mapping) for child in anonymous)):
                    raise ObjectOperationContractError("INVALID_RESULT_BINDING", "Anonymous results require their sealed List profile")
                bound_ids = {}
                for collection in sorted(collections):
                    guards = [guard for guard in pre_state.get("documented_list_guards", [])
                        if _same_identity(guard["evidence"]["scope"]["scope_value"], owner_id)
                        and guard["evidence"]["declaration"]["name"] == collection]
                    planned = [guard for guard in pre_state.get("documented_planned_list_guards", [])
                        if guard["binding"]["planned_owner"]["request_path"] == owner_spec["request_path"]
                        and guard["binding"]["declaration"]["name"] == collection]
                    if len(guards) + len(planned) != 1:
                        raise ObjectOperationContractError("INVALID_RESULT_BINDING", "Anonymous results need one exact source List proof")
                    before = (guards[0] if guards else planned[0].get("before") or {"members": []})["members"]
                    old_ids = [_identity_key(member["id"]) for member in before]
                    replacement = owner_spec.get("list_mode", "append") == "replaceAll"
                    prefix = [] if replacement else old_ids
                    rows = read_object(object_id=owner_id, fields=("id", "@" + collection), platform=owner_spec.get("platform"))
                    members = rows[0].get("@" + collection) if len(rows) == 1 and _same_identity(rows[0].get("id"), owner_id) else None
                    ids = [_reference_identity(member) for member in members] if isinstance(members, list) and len(members) <= operation_limits.OBJECT_LIST_MAX_SUBTREE_NODES else []
                    reviewed = [child for child in children if child.get("collection") == collection]
                    if (len(ids) != len(prefix) + len(reviewed) or any(not _valid_object_id(identity) for identity in ids)
                            or len({_identity_key(identity) for identity in ids}) != len(ids)
                            or [_identity_key(identity) for identity in ids[:len(prefix)]] != prefix
                            or any(_identity_key(identity) in old_ids for identity in ids[len(prefix):])):
                        raise ObjectOperationContractError("ANONYMOUS_LIST_MEMBERSHIP_MISMATCH", "Anonymous creation requires the complete new ordered GUID population and preserved append prefix")
                    bound_ids.update({child["request_path"]: identity for child, identity in zip(reviewed, ids[len(prefix):], strict=True)
                        if child.get("anonymous_list_member")})
                return bound_ids

            control_rows, control_fields = {}, {}
            for spec in specs:
                if spec.get("control_surface_constructor"):
                    key = (spec["class_id"], spec.get("platform"))
                    control_fields[key] = _dedupe_fields([*control_fields.get(key, []), *_object_spec_return_fields(spec)])
            def observe_control_surface(object_id, spec):
                key = (object_id, spec.get("platform"))
                if key not in control_rows:
                    rows = read_object(object_id=object_id, fields=("id", "name", "type", "classId", "path", "parent", "notes"))
                    if len(rows) != 1 or not _same_identity(rows[0].get("id"), object_id):
                        raise ObjectOperationContractError("INVALID_READBACK", "Control Surface result candidate must resolve exactly once by GUID")
                    fields = control_fields.get((rows[0].get("classId"), spec.get("platform")))
                    if fields:
                        rows = read_object(object_id=object_id, fields=fields, platform=spec.get("platform"))
                        if len(rows) != 1 or not _same_identity(rows[0].get("id"), object_id):
                            raise ObjectOperationContractError("INVALID_READBACK", "Control Surface fields lost their exact result GUID")
                    control_rows[key] = rows[0]
                return control_rows[key]

            result_by_path = _bind_object_set_result_nodes(
                result_nodes, specs, on_name_conflict=str(plan.get("on_name_conflict")),
                observed_rtpcs=observed_rtpcs, observed_owned_controls=observed_owned_controls, observed_actions=observed_actions, observe_anonymous=observe_anonymous,
                observe_owned_reference=lambda owner, field: _observe_owned_reference_result(owner, field, read=read_call, readbacks=readbacks),
                observe_control_surface=observe_control_surface,
            )
    except ObjectOperationContractError as exc:
        assertion_name = (
            "returned object topology is structurally valid"
            if kind == "object-create-graph"
            else "sparse object.set result associations bind exactly to the sealed request graph"
        )
        check(assertion_name, False, exc.as_dict())
        if kind == "object-create-graph":
            return _verification(operation, assertions, readbacks)
    else:
        if kind == "object-create-graph":
            expected_paths = [row.get("request_path") for row in specs]
            actual_paths = [row.request_path for row in result_nodes]
            check(
                "returned object topology contains every requested node exactly once",
                len(expected_paths) == len(set(expected_paths)) and actual_paths == expected_paths,
                {"expected": expected_paths, "actual": actual_paths},
            )
        else:
            check(
                "sparse object.set result associations bind exactly to the sealed request graph",
                True,
                {
                    "returned_association_count": sum(
                        row.parent_request_path is None for row in result_nodes
                    ),
                    "returned_node_count": len(result_nodes),
                    "bound_request_paths": sorted(result_by_path),
                },
            )
    spec_by_path = {str(row.get("request_path")): row for row in specs}
    resolved_id_by_path: dict[str, Any] = {}
    observed_row_by_path: dict[str, Mapping[str, Any]] = {}
    for spec in specs:
        request_path = str(spec.get("request_path"))
        result_node = result_by_path.get(request_path)
        if kind == "object-set-batch" and spec.get("existing_target") is True:
            object_id = spec.get("target_id")
        elif kind == "object-set-batch" and spec.get("preexisting_id") is not None:
            object_id = spec.get("preexisting_id")
        elif result_node is not None:
            object_id = result_node.object
        else:
            continue
        resolved_id_by_path[request_path] = object_id
        check(
            f"{request_path} has a canonical verification GUID",
            _valid_object_id(object_id),
            {
                "id": object_id,
                "returned": result_node is not None,
                "returned_name": result_node.name if result_node is not None else None,
            },
        )
        if not _valid_object_id(object_id):
            continue
        if spec.get("existing_target") is True and result_node is not None:
            check(
                f"{request_path} returned association retained its sealed target GUID",
                _same_identity(result_node.object, spec.get("target_id")),
                {"expected": spec.get("target_id"), "actual": result_node.object},
            )
        preexisting_id = spec.get("preexisting_id")
        if preexisting_id is not None and result_node is not None:
            check(
                f"{request_path} merge retained the pre-existing GUID",
                _same_identity(result_node.object, preexisting_id),
                {"expected": preexisting_id, "actual": result_node.object},
            )
        fields = _object_spec_return_fields(spec)
        platform = spec.get("platform")
        history_view = (pre_state or {}).get("field_read_platform", {})
        history_fields = ((kind == "object-create-graph" or history_graph)
            and history_view.get("status") == "certified")
        if history_fields:
            fields = _dedupe_fields([*fields, "classId"])
            platform = history_view["platform_id"]
        if platform is not None and (not isinstance(platform, str) or not platform):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Object graph verification platform is malformed.",
            )
        requested_language = spec.get("requested_language")
        if requested_language is not None and (
            not isinstance(requested_language, str)
            or not requested_language
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Object graph verification language is malformed.",
            )
        source_read_language = (spec["source_language"]["selected"]["name"] if "source_language" in spec else None)
        rows = read_object(
            object_id=object_id,
            fields=fields,
            language=source_read_language if "source_plugin" in spec else None if "construction_language" in spec else _localized_import_read_language(requested_language),
            platform=platform,
        )
        check(f"{request_path} GUID resolves exactly once", len(rows) == 1, rows)
        if len(rows) != 1:
            continue
        row = rows[0]
        observed_row_by_path[request_path] = row
        if history_graph:
            readbacks[-1] = {**readbacks[-1], "role": "created-node-history-source", "request_path": request_path}
        check(
            f"{request_path} readback GUID matches the result",
            _same_identity(row.get("id"), object_id),
            {"expected": object_id, "actual": row.get("id")},
        )
        check(
            f"{request_path} reflected type matches the live-resolved request type",
            _object_type_matches(row.get("type"), spec, actual_class_id=row.get("classId")),
            {"requested": spec.get("requested_type"), "canonical": spec.get("canonical_type"), "actual": row.get("type"),
                "expected_class": spec.get("class_id"), "actual_class": row.get("classId")},
        )
        returned_name = result_node.name if result_node is not None else None
        effective_conflict = spec.get(
            "on_name_conflict",
            plan.get("on_name_conflict"),
        )
        if spec.get("inner_identity") is not None:
            from .documented_list_fields import inner_result_candidate
            name_ok = (result_node is not None and row.get("name") == returned_name
                and inner_result_candidate(spec, object_id, returned_name) is True)
            owner_spec = spec_by_path.get(spec.get("parent_request_path"), {})
            old_ids = [member['id'] for snapshot in owner_spec.get('list_snapshots', [])
                if snapshot['list'] == spec.get('collection') for member in snapshot['rows']]
            check(f"{request_path} fresh Inner GUID is outside the sealed List pre-state",
                spec.get('preexisting_id') is not None or not any(_same_identity(object_id, old) for old in old_ids),
                {"actual": object_id, "retained_ids": old_ids})
        elif owned_stage_identities is not None and spec.get("existing_target") is not True:
            # Native conflict naming is certified by the owned GUID/name
            # association, never a guessed prefix or suffix convention.
            name_ok = row.get("name") == owned_stage_identities[request_path]["name"] == returned_name
        elif spec.get("control_surface_constructor") and effective_conflict == "rename":
            name_ok = result_node is not None and isinstance(row.get("name"), str) and bool(row["name"]) and row["name"] == returned_name
        elif effective_conflict == "rename" and spec.get("existing_target") is not True:
            actual_name = row.get("name")
            requested_name = spec.get("requested_name")
            name_ok = (
                isinstance(actual_name, str)
                and isinstance(requested_name, str)
                and (
                    actual_name == requested_name
                    or actual_name.startswith(requested_name)
                )
                and (
                    result_node is None
                    or actual_name == returned_name
                )
            )
        else:
            name_ok = row.get("name") == spec.get("requested_name") and (
                result_node is None or row.get("name") == returned_name
            )
        if (compound_path_context and compound_phase_path_context is not None
                and kind == 'object-set-batch' and spec.get('existing_target') is True
                and spec.get('requested_name') == spec.get('original_name')):
            from .object_graph_paths import project_compound_snapshot
            final_name = project_compound_snapshot(spec['pre_state'], compound_path_context)['name']
            phase_name = project_compound_snapshot(spec['pre_state'], compound_phase_path_context)['name']
            name_ok = row.get('name') == final_name and (result_node is None or returned_name == phase_name)
        check(
            f"{request_path} name follows the reviewed conflict policy",
            name_ok,
            {"requested": spec.get("requested_name"), "result": returned_name, "actual": row.get("name")},
        )
        parent_request_path = spec.get("parent_request_path")
        if kind == "object-create-graph" and parent_request_path is None:
            expected_parent_id = plan.get("parent_id")
        elif isinstance(parent_request_path, str):
            parent_result = result_by_path.get(parent_request_path)
            parent_spec = spec_by_path.get(parent_request_path)
            expected_parent_id = (
                resolved_id_by_path.get(parent_request_path)
                or (parent_result.object if parent_result is not None else None)
                or (
                    parent_spec.get("target_id")
                    if isinstance(parent_spec, Mapping)
                    else None
                )
            )
        else:
            expected_parent_id = spec.get("expected_parent_id")
        if expected_parent_id is not None:
            if spec.get("owned_control_input"):
                control_id = _reference_identity(_field_value(row, "ControlInput"))
                if _valid_object_id(control_id):
                    owned_assertions, owned_reads = _owned_control_input_assertions(spec["owned_control_input"],
                        rtpc_id=object_id, control_id=control_id, read=read_call, owner_id=expected_parent_id,
                        baseline_ids=_rtpc_baseline_identities(spec.get("rtpc_list_guard", {}).get("before", [])))
                    assertions.extend(owned_assertions)
                    readbacks.extend(owned_reads)
                else:
                    check("new ControlInput exposes a canonical GUID", False, row)
            collection = spec.get("collection")
            if collection == "ControlInput":
                fact = pre_state.get("planned_reference_context", {}).get("facts", {}).get(request_path, {})
                identity = {key: row.get(key) for key in ("id", "name", "type", "path")}
                assertions.append({"name": "owned ControlInput occurrence is independently bound",
                    "kind": "verified_owned_control_input_identity", "passed": bool(fact
                        and _same_identity(row.get("id"), object_id) and name_ok
                        and _object_class_matches(row.get("classId"), fact["class_id"])
                        and row.get("type") == fact["type"]
                        and _same_identity(_reference_identity(row.get("owner")), expected_parent_id)),
                    "evidence": {"result_handle": fact.get("result_handle"), "request_path": request_path,
                        "object": identity, "class_id": row.get("classId"), "owner_id": expected_parent_id}})
            if collection not in {None, "children"}:
                actual_owner = _reference_identity(row.get("owner"))
                check(
                    f"{request_path} list owner matches the requested topology",
                    _same_identity(actual_owner, expected_parent_id),
                    {"expected": expected_parent_id, "actual": actual_owner},
                )
            else:
                check(
                    f"{request_path} parent edge matches the requested topology",
                    _same_identity(_parent_value(row.get("parent")), expected_parent_id),
                    {"expected": expected_parent_id, "actual": _parent_value(row.get("parent"))},
                )
        if spec.get("owned_control_input_replacement"):
            proof = spec["owned_control_input_replacement"]
            control_id = _reference_identity(_field_value(row, "ControlInput"))
            if _valid_object_id(control_id):
                owned_assertions, owned_reads = _owned_control_input_assertions(proof, rtpc_id=object_id,
                    control_id=control_id, read=read_call, owner_id=proof["owner_id"],
                    baseline_ids=_rtpc_baseline_identities(proof["baseline_rows"]))
                assertions.extend(owned_assertions)
                readbacks.extend(owned_reads)
            else:
                check("replacement ControlInput exposes a canonical GUID", False, row)
            if proof.get("old_input_disposition") == "remove_previous_owned_ControlInput":
                old_rows, failure = None, None
                try:
                    old_rows = read_object(object_id=proof["old_control_input"], fields=("id", "name", "type", "classId", "owner"))
                except OperationContractError as exc:
                    failure = exc.as_dict()
                assertions.append({"name": "previous owned ControlInput GUID is absent",
                    "kind": "replaced_owned_control_input_absent", "passed": old_rows == [],
                    "evidence": {"old_id": proof["old_control_input"], "rows": old_rows, "failure": failure,
                        "scope": "verified_postcondition_not_a_native_lifetime_guarantee"}})
        expected_path = spec.get("expected_path")
        if spec.get('action_constructor'):
            before_ids = {item['id'].casefold() for item in spec.get('action_parent_snapshot', {}).get('rows', [])}
            check('Action GUID matches its sealed creation or unique merge identity',
                _same_identity(object_id, spec['preexisting_id']) if spec.get('preexisting_id') else object_id.casefold() not in before_ids,
                {'actual': object_id, 'before_ids': sorted(before_ids)})
            check('created Action uses its source-certified empty name and actual derived display path',
                row.get('name') == '' and isinstance(row.get('path'), str) and row['path'].startswith('\\'),
                {'actual': row.get('path'), 'constructor': spec['action_constructor']})
        if owned_stage_identities and not spec.get('existing_target'):
            from .object_graph_paths import project_compound_path
            expected_path = project_compound_path(owned_stage_identities[request_path]['path'], compound_path_context)
        if kind == 'object-create-graph' and compound_path_context and not pre_state.get('owned_result_stages'):
            from .creation_observations import ordinary_creation_graph
            from .object_graph_paths import project_compound_path
            _, original_paths = ordinary_creation_graph(plan, pre_state,
                parent=prepared['resolved_roles']['parent']['row'])
            expected_path = project_compound_path(original_paths[request_path], compound_path_context)
        if (spec.get("preexisting_id") is not None and spec.get("collection") not in {None, "children"}
                and isinstance(spec.get("pre_state"), Mapping)):
            from .object_graph_paths import expected_snapshot
            try:
                expected_path = expected_snapshot(dict(spec["pre_state"]), edits=specs,
                    read_row=read_renamed_owner)["path"]
            except (ValueError, KeyError, TypeError) as exc:
                check(f"{request_path} existing List path intent is bound", False, {"error": str(exc)})
        if isinstance(spec.get("ancestor_rename_path_guard"), Mapping):
            from .object_graph_paths import verify_ancestor_path_guard
            try:
                path_ok, expected_path, path_evidence = verify_ancestor_path_guard(
                    spec["ancestor_rename_path_guard"], edits=specs, read=read_call)
            except (ValueError, KeyError, TypeError, OperationContractError) as exc:
                path_ok, path_evidence = False, {"error": str(exc)}
            check(f"{request_path} exact GUID ancestry and requested rename paths match", path_ok, path_evidence)
        if compound_path_context and kind == 'object-set-batch' and isinstance(spec.get('pre_state'), Mapping):
            from .object_graph_paths import project_compound_snapshot
            expected_path = project_compound_snapshot(spec['pre_state'], compound_path_context)['path']
        if spec.get("owned_control_input_replacement"):
            # This exact RTPC's display label derives from ControlInput;
            # its sealed GUID/class/owner and snapshot fields certify it.
            # The scoped preservation snapshot records before/after paths.
            expected_path = None
        if spec.get("control_surface_constructor") and effective_conflict == "rename":
            parent_row = observed_row_by_path.get(parent_request_path)
            if parent_row is None:
                parent_row = next((item for item in pre_state.get("control_surface_constructors", {}).get("parents", [])
                    if _same_identity(item.get("id"), expected_parent_id)), {})
            expected_path = _child_path(parent_row.get("path"), returned_name, field="actual_control_surface_parent.path")
        if isinstance(expected_path, str):
            check(
                f"{request_path} exact path matches",
                row.get("path") == expected_path,
                {"expected": expected_path, "actual": row.get("path")},
            )
        stage_record = pre_state.get("voice_source_staging", {}).get("record", {})
        staged_voice_root = (kind == "object-set-batch" and stage_record.get("stage") == "voice"
            and request_path == "$.objects[0].children[0]" and len(specs) == 2
            and not spec.get("existing_target") and not spec.get("preexisting_id"))
        if ((kind == "object-create-graph" and parent_request_path is None and not spec.get("preexisting_id")
                and not spec.get("inner_identity")) or staged_voice_root):
            identity = {key: row.get(key) for key in ("id", "name", "type", "path")}
            relation = ("owner" if spec.get("collection") not in {None, "children"} else "parent")
            identity_ok = (
                result_node is not None and _same_identity(row.get("id"), object_id)
                and _object_type_matches(row.get("type"), spec, actual_class_id=row.get("classId")) and name_ok
                and _same_identity(_reference_identity(row.get(relation)), expected_parent_id)
                and (expected_path is None or row.get("path") == expected_path)
                and all(isinstance(identity[key], str) and identity[key] for key in ("type", "path"))
                and (isinstance(identity["name"], str) and bool(identity["name"]) or spec.get("action_constructor") and identity["name"] == "")
            )
            assertions.append({"name": "created root identity is independently verified",
                "kind": "verified_created_root_identity", "passed": bool(identity_ok), "evidence": identity})
            if identity_ok and history_fields and len(specs) == 1:
                created_history_metadata.append((spec, object_id))
        if (history_graph or owned_stage_identities is not None or spec.get("inner_identity")) and not spec.get("preexisting_id") and not spec.get("existing_target"):
            identity = {key: row.get(key) for key in ("id", "name", "type", "path")}
            identity_ok = (result_node is not None and _same_identity(row.get("id"), object_id)
                and type(row.get("classId")) is int and row["classId"] == spec.get("class_id")
                and _object_type_matches(row.get("type"), spec, actual_class_id=row.get("classId")) and name_ok
                and _same_identity(_reference_identity(row.get('owner' if spec.get('collection') not in {None, 'children'} else 'parent')), expected_parent_id)
                and isinstance(row.get("notes"), str))
            assertions.append({"name": ("created owned List member is independently verified" if spec.get("collection") not in {None, "children"} else "created hierarchy node is independently verified"),
                "kind": ("verified_created_list_member_identity" if spec.get("collection") not in {None, "children"} else "verified_created_node_identity"), "passed": bool(identity_ok),
                "evidence": {"request_path": request_path, "object": identity,
                    **({"declaration_label": spec["requested_name"], "name_role": "declaration_label",
                        "native_name": row.get("name")} if spec.get("inner_identity") else
                        {"requested_name": spec.get("original_requested_name", spec["requested_name"])}),
                    **({"result_handle": pre_state["planned_reference_context"]["facts"][request_path]["result_handle"]}
                       if request_path in pre_state.get("planned_reference_context", {}).get("facts", {}) else {}),
                    "class_id": row.get("classId"),
                    **({"owner_id": expected_parent_id, "list_name": spec["collection"]} if spec.get("collection") not in {None, "children"}
                       else {"parent_id": expected_parent_id})}})
            if identity_ok and history_fields and history_graph:
                created_history_metadata.append((spec, object_id))
        if spec.get("notes_supplied") is True and (spec.get('existing_target') is True or spec.get('preexisting_id') is None):
            check(
                f"{request_path} notes match",
                row.get("notes") == spec.get("requested_notes"),
                {"expected": spec.get("requested_notes"), "actual": row.get("notes")},
            )
        elif (spec.get("existing_target") is True or spec.get("preexisting_id") is not None) and isinstance(spec.get("pre_state"), Mapping):
            expected_notes = spec["pre_state"].get("notes")
            if compound_path_context:
                from .object_graph_paths import project_compound_snapshot
                expected_notes = project_compound_snapshot(spec["pre_state"], compound_path_context).get("notes")
            check(
                f"{request_path} untouched notes remain unchanged",
                row.get("notes") == expected_notes,
                {"expected": expected_notes, "actual": row.get("notes")},
            )
        for field_spec in spec.get("properties", []):
            if not isinstance(field_spec, Mapping):
                continue
            field_name = field_spec.get("name")
            actual = _field_value(row, str(field_name))
            expected = field_spec.get("value")
            check(
                f"{request_path}.{field_name} matches typed metadata",
                (_has_field(row, str(field_name)) and condition_values_equal(actual, expected))
                if field_spec.get("derived") else _typed_value_equal(actual, expected, str(field_spec.get("metadata_type", ""))),
                {"expected": expected, "actual": actual, "metadata_type": field_spec.get("metadata_type")},
            )
        for evidence in spec.get("new_object_default_evidence", []):
            for proof in evidence.get("override_applicability", []):
                from .override_applicability import proof_current
                check(f"{request_path} user-send override applicability remains valid",
                    proof_current(proof, read=read_call, after_write=True), proof)
            for rule in evidence.get("structural_visibility", []):
                from .new_object_defaults import structural_bus_proof_current
                check(f"{request_path} non-master bus class/source/parent proof remains valid",
                    structural_bus_proof_current(rule["proof"], read=read_call, after_write=True), rule["proof"])
            for requirement in evidence["requirements"]:
                name = requirement["name"]
                expected = requirement["effective_value"]
                if isinstance(expected, Mapping) and "planned_result_handle" in expected:
                    continue
                passed = (_reference_requirement_matches(row, name, expected)
                          if requirement["kind"] == "reference" else
                          _has_field(row, name) and condition_values_equal(_field_value(row, name), expected))
                check(f"{request_path}.{name} creation prerequisite is independently verified", passed,
                      {"expected": expected, "actual": _field_value(row, name), "source": requirement["source"]})
        for field_spec in spec.get("references", []):
            if not isinstance(field_spec, Mapping):
                continue
            if 'target_results' in field_spec:
                continue  # The retained staged List guard owns ordered arrays and target preservation.
            field_name = field_spec.get("name")
            if "target_request_path" in field_spec:
                continue
            if "curve" in field_spec:
                curve = _field_value(row, str(field_name))
                curve_type = None
                curve_id = curve.get("id") if isinstance(curve, Mapping) else None
                # The embedded value cannot independently prove its class.
                # Only a canonical GUID permits a separate exact-ID read.
                if isinstance(curve_id, str) and _PLUGIN_GUID.fullmatch(curve_id):
                    curve_rows = read_object(object_id=curve_id, fields=("id", "type"))
                    curve_type = curve_rows[0].get("type") if len(curve_rows) == 1 and _same_identity(curve_rows[0].get("id"), curve_id) else None
                points = curve.get("points") if isinstance(curve, Mapping) else None
                check(f"{request_path}.{field_name} inline Curve class and points match",
                      curve_type == "Curve" and _native_snapshot_equal(points, field_spec["curve"]["points"]),
                      {"expected": field_spec["curve"], "actual": curve, "observed_type": curve_type})
                continue
            # Only the exact certified constructor profile interprets its
            # observed local singleton array. Native read evidence stays raw.
            from .constructor_inputs import local_reference_value
            reference_row = row
            local_key = "@" + str(field_name)
            if field_name not in row and "@@" + str(field_name) not in row and local_key in row:
                reference_row = {**row, local_key: local_reference_value(spec, field_name, row[local_key])}
            expected_reference = field_spec.get("expected_roster", field_spec.get("target_id"))
            empty_proof = None
            if (version in {"2023.1", "2024.1"} and field_name == "Playlist"
                    and field_spec.get("metadata_evidence") == "documented-list" and expected_reference == []
                    and not _has_field(reference_row, str(field_name))):
                from .documented_list_fields import resolve_live_list_evidence, prove_source_owned_empty_list, legacy_playlist_authority
                source = resolve_live_list_evidence(version, object_id, str(field_name), read=read_call)
                if legacy_playlist_authority(source) is not None:
                    empty_proof = prove_source_owned_empty_list(source, {"id": row.get("id")}, read=read_call, platform=platform)
                    reference_row = {**reference_row, local_key: empty_proof["normalized_value"]}
            actual = (empty_proof["normalized_value"] if empty_proof is not None else
                _reference_identity(_field_value(reference_row, str(field_name))))
            check(
                f"{request_path}.{field_name} reference matches",
                _reference_requirement_matches(reference_row, str(field_name), expected_reference),
                {"expected": expected_reference, "actual": actual,
                    **({"compatibility_normalization": empty_proof} if empty_proof is not None else {})},
            )
        if "source_plugin" in spec:
            source_plan = spec["source_plugin"]
            descriptor_row = dict(source_plan["descriptor"])
            if spec.get('preexisting_id') is not None:
                descriptor_row['notes'] = spec['pre_state']['notes']
            if spec.get('on_name_conflict') == 'rename':
                # The ordinary graph name/path checks bind native's actual
                # renamed occurrence; plugin verification retains that name.
                descriptor_row['name'] = row.get('name')
            if platform is not None:
                descriptor_row["platform"] = platform
            if "source_language" in spec:
                descriptor_row["language"] = source_read_language
                actual_language = row.get('audioSource:language')
                if isinstance(actual_language, Mapping) and 'id' in actual_language:
                    check(f"{request_path} exposed Source language GUID matches the selected Project language",
                        _same_identity(actual_language['id'], spec['source_language']['selected']['id']),
                        {'expected': spec['source_language']['selected'], 'actual': actual_language})
            descriptor = normalize_plugin_creation(descriptor_row)
            projection = plugin_verification_fields(descriptor)
            try:
                evidence = verify_created_plugin_row(descriptor,
                    {field: row[field] for field in projection if field in row}, version=version,
                    expected_parent_id=expected_parent_id, expected_owner_id=expected_parent_id,
                    validated_properties=tuple(ValidatedPluginProperty(**item) for item in source_plan["property_validation"]),
                    preexisting_plugin_ids=[identity for identity in source_plan["preexisting_plugin_ids"]
                        if not _same_identity(identity, spec.get('preexisting_id'))],
                    readback_view={"fields": list(projection), "language": descriptor.language, "platform": descriptor.platform},
                    placement_evidence={"kind": "source_child"})
            except PluginOperationContractError as exc:
                check(f"{request_path} Source plugin state and parent match the immutable plan", False, exc.as_dict())
            else:
                check(f"{request_path} Source plugin state and parent match the immutable plan", True, evidence.as_dict())
        import_spec = spec.get("import")
        if "construction_language" in spec and not spec["construction_language"]["expected_sources"]:
            children = read_direct_children(object_id=object_id, fields=IDENTITY_RETURN_FIELDS)
            check(f"{request_path} empty Voice has no Source children", not children,
                  {"expected": [], "children": children, "construction_language": spec["construction_language"]})
            check(f"{request_path} empty Voice has an observed nil active Source",
                  _has_field(row, "activeSource") and _reference_requirement_matches(row, "activeSource", None),
                  {"present": _has_field(row, "activeSource"), "activeSource": _field_value(row, "activeSource")})
        if isinstance(import_spec, Mapping) or (isinstance(requested_language, str) and "construction_language" not in spec):
            raw_sources: list[Mapping[str, Any]] = []
            if isinstance(import_spec, Mapping):
                raw_import_sources = import_spec.get("sources")
                if (
                    not isinstance(raw_import_sources, list)
                    or not raw_import_sources
                    or not all(
                        isinstance(source, Mapping)
                        for source in raw_import_sources
                    )
                    or not isinstance(object_set_originals_root, str)
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "object.set import verification lacks sources or the sealed Originals root.",
                    )
                raw_sources = list(raw_import_sources)

            base_read_language = _localized_import_read_language(
                requested_language
            )
            read_languages: list[str | None] = [base_read_language]
            for raw_source in raw_sources:
                source_language = raw_source.get("requested_language")
                if source_language is not None and (
                    not isinstance(source_language, str)
                    or not source_language
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "object.set import source language is malformed.",
                    )
                source_type = raw_source.get("requested_object_type")
                if source_type is not None and (
                    not isinstance(source_type, str)
                    or not source_type
                ):
                    raise OperationContractError(
                        "INVALID_PREVIEW",
                        "object.set import source object type is malformed.",
                    )
                if source_language is not None:
                    read_language = _localized_import_read_language(
                        source_language
                    )
                    if read_language not in read_languages:
                        read_languages.append(read_language)

            grouped_candidates: dict[str | None, list[dict[str, Any]]] = {}
            grouped_target_rows: dict[str | None, list[dict[str, Any]]] = {}
            for read_language in read_languages:
                target_rows = (
                    [row]
                    if read_language == base_read_language
                    else read_object(
                        object_id=object_id,
                        fields=OBJECT_SET_IMPORT_READBACK_FIELDS,
                        language=read_language,
                        platform=platform,
                    )
                )
                grouped_target_rows[read_language] = target_rows
                language_rows = list(target_rows)
                for target_row in target_rows:
                    active_source_id = _reference_identity(
                        _field_value(target_row, "activeSource")
                    )
                    if (
                        _valid_object_id(active_source_id)
                        and not _same_identity(active_source_id, object_id)
                    ):
                        language_rows.extend(
                            read_object(
                                object_id=active_source_id,
                                fields=OBJECT_SET_IMPORT_READBACK_FIELDS,
                                language=read_language,
                                platform=platform,
                            )
                        )
                if isinstance(import_spec, Mapping):
                    descendant_args = {
                        "from": {"id": [object_id]},
                        "transform": [{"select": ["descendants"]}],
                    }
                    descendant_options = {
                        "return": list(OBJECT_SET_IMPORT_READBACK_FIELDS)
                    }
                    if read_language is not None:
                        descendant_options["language"] = read_language
                    if platform is not None:
                        descendant_options["platform"] = platform
                    descendant_result = read_call(
                        OBJECT_GET_URI,
                        descendant_args,
                        descendant_options,
                    )
                    if not isinstance(descendant_result, Mapping):
                        raise OperationContractError(
                            "INVALID_READBACK",
                            "object.set import descendant verification must return an object.",
                        )
                    readbacks.append(
                        {
                            "role": (
                                f"{request_path}.import-descendants"
                                f"[{read_language or 'default'}]"
                            ),
                            "uri": OBJECT_GET_URI,
                            "args": descendant_args,
                            "options": descendant_options,
                            "result": dict(descendant_result),
                        }
                    )
                    language_rows.extend(_rows(descendant_result))
                for source_row in language_rows:
                    if _object_type_token(source_row.get("type")) == "audiofilesource":
                        check(f"{request_path} imported source class matches the sealed live class",
                            _object_class_matches(source_row.get("classId"), import_spec.get("audio_source_class_id") if isinstance(import_spec, Mapping) else None),
                            {"expected": import_spec.get("audio_source_class_id") if isinstance(import_spec, Mapping) else None, "actual": source_row.get("classId"), "id": source_row.get("id")})
                grouped_candidates[read_language] = language_rows

            candidate_rows: list[dict[str, Any]] = []
            seen_candidate_keys: set[str] = set()
            for read_language, language_rows in grouped_candidates.items():
                for candidate in language_rows:
                    candidate_id = candidate.get("id")
                    candidate_path = candidate.get("path")
                    reported_language = _import_language_name(
                        _field_value(candidate, "audioSource:language")
                    )
                    reported_original = _field_value(
                        candidate,
                        "originalFilePath",
                    ) or _field_value(
                        candidate,
                        "sound:originalWavFilePath",
                    )
                    candidate_key = ":".join(
                        (
                            (
                                f"id:{_identity_key(candidate_id)}"
                                if _valid_object_id(candidate_id)
                                else f"path:{candidate_path}"
                            ),
                            str(
                                reported_language
                                or read_language
                                or ""
                            ).casefold(),
                            str(reported_original or "").casefold(),
                        )
                    )
                    if candidate_key in seen_candidate_keys:
                        continue
                    seen_candidate_keys.add(candidate_key)
                    candidate_rows.append(candidate)

            if isinstance(requested_language, str):
                reported_languages = [
                    name
                    for name in (
                        _import_language_name(
                            _field_value(candidate, "audioSource:language")
                        )
                        for candidate in grouped_candidates.get(
                            base_read_language,
                            [],
                        )
                    )
                    if isinstance(name, str)
                ]
                check(
                    f"{request_path} Sound Voice language matches exactly",
                    bool(reported_languages)
                    and set(reported_languages) == {requested_language},
                    {
                        "expected": requested_language,
                        "reported": reported_languages,
                    },
                )

            if isinstance(import_spec, Mapping):
                copied_candidates: list[dict[str, Any]] = []
                for candidate_index, candidate in enumerate(candidate_rows):
                    copied_path = _field_value(
                        candidate,
                        "originalFilePath",
                    )
                    if copied_path is None:
                        copied_path = _field_value(
                            candidate,
                            "sound:originalWavFilePath",
                        )
                    if copied_path is None:
                        continue
                    try:
                        relative = _import_relative_original_path(
                            copied_path,
                            originals_root=object_set_originals_root,
                        )
                        copied_proof = import_regular_file_proof(
                            relative["copied_path"],
                            field=(
                                f"{request_path}.import copied source "
                                f"{candidate_index}"
                            ),
                        )
                    except (OperationContractError, ImportContractError) as exc:
                        copied_candidates.append(
                            {
                                "candidate": candidate,
                                "reported_path": copied_path,
                                "error": (
                                    exc.as_dict()
                                    if hasattr(exc, "as_dict")
                                    else str(exc)
                                ),
                            }
                        )
                        continue
                    copied_candidates.append(
                        {
                            "candidate": candidate,
                            **relative,
                            "proof": copied_proof,
                        }
                    )

                matched_candidate_keys: set[str] = set()
                for source_index, raw_source in enumerate(raw_sources):
                    if not isinstance(raw_source, Mapping):
                        raise OperationContractError(
                            "INVALID_PREVIEW",
                            "object.set import source proof is malformed.",
                        )
                    requested_hash = raw_source.get("sha256")
                    requested_subfolder = raw_source.get(
                        "requested_originals_subfolder"
                    )
                    requested_source_language = raw_source.get(
                        "requested_language"
                    )
                    requested_source_type = raw_source.get(
                        "requested_object_type"
                    )
                    expected_filename = raw_source.get(
                        "expected_original_filename"
                    )
                    expected_object_name = raw_source.get(
                        "expected_object_name"
                    )
                    if (
                        not isinstance(expected_filename, str)
                        or not expected_filename
                        or not isinstance(expected_object_name, str)
                        or not expected_object_name
                    ):
                        raise OperationContractError(
                            "INVALID_PREVIEW",
                            "object.set import source lacks its sealed file and object names.",
                            details={
                                "request_path": request_path,
                                "source_index": source_index,
                            },
                        )
                    matches = [
                        candidate
                        for candidate in copied_candidates
                        if isinstance(candidate.get("proof"), Mapping)
                        and candidate["proof"].get("sha256")
                        == requested_hash
                        and _import_path_leaf_name(
                            candidate.get("relative_path")
                        ).casefold()
                        == expected_filename.casefold()
                        and (
                            requested_subfolder is None
                            or _import_originals_subfolder_matches(
                                candidate.get("relative_path"),
                                requested_subfolder,
                            )
                        )
                        and (
                            requested_source_language is None
                            or _import_language_name(
                                _field_value(
                                    candidate.get("candidate", {}),
                                    "audioSource:language",
                                )
                            )
                            == requested_source_language
                        )
                    ]
                    matches_by_key = {
                        ":".join(
                            (
                                (
                                    _identity_key(
                                        candidate.get(
                                            "candidate",
                                            {},
                                        ).get("id")
                                    )
                                    if isinstance(
                                        candidate.get("candidate"),
                                        Mapping,
                                    )
                                    and _valid_object_id(
                                        candidate.get(
                                            "candidate",
                                            {},
                                        ).get("id")
                                    )
                                    else ""
                                ),
                                str(candidate.get("copied_path")),
                                str(
                                    _import_language_name(
                                        _field_value(
                                            candidate.get(
                                                "candidate",
                                                {},
                                            ),
                                            "audioSource:language",
                                        )
                                    )
                                    or ""
                                ),
                            )
                        ): candidate
                        for candidate in matches
                        if isinstance(candidate.get("copied_path"), str)
                    }
                    unique_match_keys = set(matches_by_key)
                    media_match_ok = (
                        len(unique_match_keys) == 1
                        and not bool(
                            unique_match_keys & matched_candidate_keys
                        )
                    )
                    check(
                        (
                            f"{request_path}.import source {source_index} "
                            "was copied once with the exact hash"
                        ),
                        media_match_ok,
                        {
                            "expected_sha256": requested_hash,
                            "expected_original_filename": expected_filename,
                            "requested_originals_subfolder": requested_subfolder,
                            "requested_language": requested_source_language,
                            "requested_object_type": requested_source_type,
                            "matches": matches,
                            "all_candidates": copied_candidates,
                        },
                    )
                    matched_candidate_keys.update(unique_match_keys)
                    if not media_match_ok:
                        continue
                    matched_media = next(iter(matches_by_key.values()))
                    matched_row = matched_media.get("candidate")
                    if not isinstance(matched_row, Mapping):
                        continue
                    ancestor_chain = _import_candidate_ancestor_chain(
                        matched_row,
                        candidate_rows,
                        target_id=object_id,
                    )
                    topology_ok = ancestor_chain is not None
                    check(
                        (
                            f"{request_path}.import source {source_index} "
                            "belongs to the sealed target topology"
                        ),
                        topology_ok,
                        {
                            "target_id": object_id,
                            "matched_candidate": matched_row,
                            "ancestor_chain": ancestor_chain,
                        },
                    )
                    if ancestor_chain is None:
                        continue

                    type_ok = True
                    type_matches: list[Mapping[str, Any]] = []
                    if requested_source_type is not None:
                        type_matches = [
                            candidate
                            for candidate in ancestor_chain
                            if _object_type_token(candidate.get("type"))
                            == _object_type_token(requested_source_type)
                            and _object_class_matches(candidate.get("classId"), raw_source.get("requested_object_type_class_id"))
                            and _import_created_name_matches(
                                candidate.get("name"),
                                expected_object_name,
                                on_name_conflict=spec.get(
                                    "on_name_conflict",
                                    plan.get("on_name_conflict"),
                                ),
                            )
                        ]
                        # Importing into an already-declared Sound creates
                        # an AudioFileSource below that Sound. The ancestor
                        # helper intentionally excludes the sealed target;
                        # include it only with the exact active-source edge
                        # in this source's language. Localized accessors
                        # differ, but the separately read target identity
                        # must still match the verified base-language row.
                        source_read_language = (
                            _localized_import_read_language(requested_source_language)
                            if requested_source_language is not None
                            else base_read_language
                        )
                        source_target_rows = grouped_target_rows[source_read_language]
                        source_target = source_target_rows[0] if len(source_target_rows) == 1 else {}
                        target_sound_matches = (
                            _object_type_token(requested_source_type) == "sound"
                            and _object_type_token(source_target.get("type")) == "sound"
                            and _same_identity(source_target.get("id"), object_id)
                            and _object_type_matches(source_target.get("type"), spec, actual_class_id=source_target.get("classId"))
                            and _object_class_matches(source_target.get("classId"), raw_source.get("requested_object_type_class_id"))
                            and source_target.get("name") == row.get("name")
                            and isinstance(source_target.get("path"), str)
                            and bool(source_target.get("path"))
                            and source_target.get("path") == row.get("path")
                            and _valid_object_id(_parent_value(source_target.get("parent")))
                            and _same_identity(
                                _parent_value(source_target.get("parent")),
                                _parent_value(row.get("parent")),
                            )
                            and _import_created_name_matches(
                                source_target.get("name"), spec.get("requested_name"),
                                on_name_conflict=effective_conflict,
                            )
                            and len(ancestor_chain) == 1
                            and _object_type_token(matched_row.get("type")) == "audiofilesource"
                            and _same_identity(_parent_value(matched_row.get("parent")), object_id)
                            and _same_identity(
                                _reference_identity(_field_value(source_target, "activeSource")),
                                matched_row.get("id"),
                            )
                        )
                        if target_sound_matches:
                            type_matches.append(source_target)
                        unique_type_ids = {
                            _identity_key(candidate.get("id"))
                            for candidate in type_matches
                            if _valid_object_id(candidate.get("id"))
                        }
                        type_ok = len(unique_type_ids) == 1
                        check(
                            (
                                f"{request_path}.import source "
                                f"{source_index} created the requested "
                                "object type"
                            ),
                            type_ok,
                            {
                                "requested_object_type": requested_source_type,
                                "expected_object_name": expected_object_name,
                                "matches": type_matches,
                                "ancestor_chain": ancestor_chain,
                                "sealed_target_is_requested_sound": target_sound_matches,
                                "target_read_language": source_read_language,
                                "target_readback": source_target_rows,
                            },
                        )
                    if type_ok and ancestor_chain:
                        direct_child_id = ancestor_chain[-1].get("id")
                        if _valid_object_id(direct_child_id):
                            verified_import_direct_child_ids.setdefault(
                                request_path,
                                set(),
                            ).add(_identity_key(direct_child_id))

    for source_spec in specs:
        source_path = str(source_spec["request_path"])
        source_row = observed_row_by_path.get(source_path, {})
        for evidence in source_spec.get("new_object_default_evidence", []):
            for requirement in evidence["requirements"]:
                expected = requirement["effective_value"]
                if not isinstance(expected, Mapping) or "planned_result_handle" not in expected:
                    continue
                target_path = expected["target_request_path"]
                target_id = resolved_id_by_path.get(target_path)
                check(f"{source_path}.{requirement['name']} planned creation prerequisite matches its actual GUID",
                    isinstance(target_id, str) and _PLUGIN_GUID.fullmatch(target_id) is not None and target_path in observed_row_by_path
                    and _reference_requirement_matches(source_row, requirement["name"], target_id),
                    {"target_path": target_path, "expected_id": target_id, "actual": _field_value(source_row, requirement["name"])})
        for condition in source_spec.get("reference_target_conditions", []):
            if condition.get("kind") != "planned_reference_parent":
                continue
            context = pre_state["planned_reference_context"]
            target_path = context["handles"].get(condition["target_id"])
            parent_path = context["handles"].get(condition["parent_id"])
            target_row = observed_row_by_path.get(target_path, {})
            parent_id = resolved_id_by_path.get(parent_path) if parent_path else condition["parent_id"]
            check(f"{source_path}.{condition['reference']} actual target retains its chosen controlling parent",
                isinstance(parent_id, str) and _PLUGIN_GUID.fullmatch(parent_id) is not None and bool(target_row)
                and _same_identity(_reference_identity(target_row.get("parent")), parent_id),
                {"target_path": target_path, "expected_parent_id": parent_id, "actual_parent": target_row.get("parent")})
        for reference in source_spec.get("references", []):
            if "target_request_path" not in reference:
                continue
            target_path = reference["target_request_path"]
            target_id = resolved_id_by_path.get(target_path)
            check(f"{source_path}.{reference['name']} references the exact independently verified graph result",
                isinstance(target_id, str) and _PLUGIN_GUID.fullmatch(target_id) is not None and target_path in observed_row_by_path
                and _reference_requirement_matches(source_row, reference["name"], target_id),
                {"target_request_path": target_path, "target_id": target_id, "actual": _field_value(source_row, reference["name"])})
    if kind == "object-create-graph" and plan.get("on_name_conflict") == "replace":
        replaced_rows = plan.get("replaced_subtree_rows")
        if (
            not isinstance(replaced_rows, list)
            or not replaced_rows
            or not all(
                isinstance(row, Mapping)
                and _valid_object_id(row.get("id"))
                and isinstance(row.get("path"), str)
                for row in replaced_rows
            )
        ):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "object.create replace verification lacks the complete old subtree GUID/path snapshot.",
            )
        old_ids = [row.get("id") for row in replaced_rows]
        old_identity_keys = {_identity_key(value) for value in old_ids}
        root_result = result_by_path.get(str(specs[0].get("request_path"))) if specs else None
        check(
            "replace returned a new root GUID outside the deleted subtree",
            root_result is not None and _identity_key(root_result.object) not in old_identity_keys,
            {
                "old_ids": old_ids,
                "new_root_id": root_result.object if root_result is not None else None,
            },
        )
        for spec in specs:
            request_path = str(spec.get("request_path"))
            result_node = result_by_path.get(request_path)
            if result_node is None or not _valid_object_id(result_node.object):
                continue
            child_specs = [
                row
                for row in specs
                if row.get("parent_request_path") == request_path
            ]
            child_results = [
                result_by_path.get(str(row.get("request_path")))
                for row in child_specs
            ]
            complete_expected = all(
                row is not None and _valid_object_id(row.object)
                for row in child_results
            )
            expected_ids = {
                _identity_key(row.object)
                for row in child_results
                if row is not None and _valid_object_id(row.object)
            }
            args = {
                "from": {"id": [result_node.object]},
                "transform": [{"select": ["children"]}],
            }
            options = {"return": list(OBJECT_REPLACE_SNAPSHOT_FIELDS)}
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError(
                    "INVALID_READBACK",
                    "object.create replace child-set verification must return an object.",
                )
            actual_children = _rows(result)
            readbacks.append(
                {"uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)}
            )
            actual_ids = [
                _identity_key(row.get("id"))
                for row in actual_children
                if _valid_object_id(row.get("id"))
            ]
            actual_is_closed = (
                len(actual_ids) == len(actual_children)
                and len(actual_ids) == len(set(actual_ids))
            )
            check(
                f"{request_path} direct child GUID set is exactly the new reviewed topology",
                complete_expected and actual_is_closed and set(actual_ids) == expected_ids,
                {
                    "expected": sorted(expected_ids),
                    "actual": sorted(actual_ids),
                    "rows": actual_children,
                },
            )
        old_options = {"return": list(OBJECT_REPLACE_SNAPSHOT_FIELDS)}
        remaining_old_rows: list[dict[str, Any]] = []
        for index, old_row in enumerate(replaced_rows):
            old_id = old_row["id"]
            old_args = {"from": {"id": [old_id]}}
            old_result = read_call(OBJECT_GET_URI, old_args, old_options)
            if not isinstance(old_result, Mapping):
                raise OperationContractError(
                    "INVALID_READBACK",
                    "object.create replace old-subtree verification must return an object.",
                )
            rows = _rows(old_result)
            remaining_old_rows.extend(rows)
            readbacks.append(
                {
                    "role": f"object-create-replaced-guid-absence[{index}]",
                    "uri": OBJECT_GET_URI,
                    "args": old_args,
                    "options": old_options,
                    "expected_absent": dict(old_row),
                    "result": dict(old_result),
                }
            )
            check(
                f"replaced subtree GUID {index} is absent after object.create",
                not rows,
                {"old_row": dict(old_row), "remaining_rows": rows},
            )
        check(
            "every replaced subtree GUID is absent after object.create",
            not remaining_old_rows,
            {"old_rows": replaced_rows, "remaining_rows": remaining_old_rows},
        )
    if kind == "object-create-graph" and plan.get("on_name_conflict") == "rename":
        before_rows = plan.get("preexisting_root_rows")
        if isinstance(before_rows, list) and before_rows:
            collided_id = before_rows[0].get("id") if isinstance(before_rows[0], Mapping) else None
            root_result = result_by_path.get(str(specs[0].get("request_path"))) if specs else None
            check(
                "rename created a different root GUID and preserved the collided object",
                root_result is not None and not _same_identity(root_result.object, collided_id),
                {"collided_id": collided_id, "created_id": root_result.object if root_result else None},
            )
            if collided_id is not None:
                collided_rows = read_object(object_id=collided_id, fields=IDENTITY_RETURN_FIELDS)
                expected_collision = dict(before_rows[0])
                if pre_state.get("owned_result_stages") and compound_path_context:
                    from .object_graph_paths import project_compound_snapshot
                    expected_collision = project_compound_snapshot(expected_collision, compound_path_context)
                unchanged = len(collided_rows) == 1 and all(
                    (
                        _same_identity(
                            _parent_value(collided_rows[0].get(field_name)),
                            _parent_value(expected_collision.get(field_name)),
                        )
                        if field_name in {"id", "parent"}
                        else collided_rows[0].get(field_name) == expected_collision.get(field_name)
                    )
                    for field_name in IDENTITY_RETURN_FIELDS
                )
                check(
                    "rename collision full identity snapshot is unchanged",
                    unchanged,
                    {"expected": expected_collision, "actual": collided_rows},
                )
    if deferred_render_chains:
        from .effect_render_conditions import chain_assertions
        assertions.extend(chain_assertions(deferred_render_chains, read=read_call, after_write=True,
            edits=specs, resolved_ids=resolved_id_by_path, compound_path_context=compound_path_context))
        render_association["passed"] = True
    replaced_set_rows: list[Any] = []
    if kind == "object-set-batch":
        for field in ("replaced_subtree_rows", "replaced_list_subtree_rows"):
            rows = plan.get(field, [])
            if not isinstance(rows, list):
                raise OperationContractError("INVALID_PREVIEW", "object.set replacement snapshots must be arrays.")
            replaced_set_rows.extend(rows)
    replaced_set_ids = {_identity_key(row.get("id")) for row in replaced_set_rows if isinstance(row, Mapping) and _valid_object_id(row.get("id"))}
    if kind == "object-set-batch" or (kind == "object-create-graph" and plan.get("on_name_conflict") == "merge"):
        direct_specs_by_parent: dict[str, list[Mapping[str, Any]]] = {}
        for child_spec in specs:
            if child_spec.get("collection") not in {None, "children"}:
                continue
            parent_path = child_spec.get("parent_request_path")
            if isinstance(parent_path, str):
                direct_specs_by_parent.setdefault(parent_path, []).append(child_spec)
        closure_specs = [
            row
            for row in specs
            if row.get("existing_target") is True
            or row.get("preexisting_id") is not None
            or direct_specs_by_parent.get(str(row.get("request_path")))
            or isinstance(row.get("import"), Mapping)
        ]
        for parent_spec in closure_specs:
            parent_path = str(parent_spec.get("request_path"))
            parent_id = resolved_id_by_path.get(parent_path)
            if not _valid_object_id(parent_id):
                check(
                    f"{parent_path} direct child GUID set is closed",
                    False,
                    {"error": "parent verification identity is unavailable"},
                )
                continue
            args = {"from": {"id": [parent_id]}, "transform": [{"select": ["children"]}]}
            options = {"return": list(IDENTITY_RETURN_FIELDS)}
            result = read_call(OBJECT_GET_URI, args, options)
            if not isinstance(result, Mapping):
                raise OperationContractError("INVALID_READBACK", "object.set child-set verification must return an object.")
            actual_children = _rows(result)
            readbacks.append({"uri": OBJECT_GET_URI, "args": args, "options": options, "result": dict(result)})
            expected_ids = {
                _identity_key(row.get("id"))
                for row in parent_spec.get("preexisting_children", [])
                if isinstance(row, Mapping) and _valid_object_id(row.get("id"))
            }
            expected_ids.difference_update(replaced_set_ids)
            expected_ids.update(_identity_key(root['object_id']) for root in compound_created_children
                if _same_identity(root['parent_id'], parent_id))
            complete_expected = True
            for child_spec in direct_specs_by_parent.get(parent_path, ()):
                child_id = resolved_id_by_path.get(str(child_spec.get("request_path")))
                if not _valid_object_id(child_id):
                    complete_expected = False
                    continue
                expected_ids.add(_identity_key(child_id))
            expected_ids.update(
                verified_import_direct_child_ids.get(parent_path, set())
            )
            actual_identity_keys = [
                _identity_key(row.get("id"))
                for row in actual_children
                if _valid_object_id(row.get("id"))
            ]
            actual_is_closed = (
                len(actual_identity_keys) == len(actual_children)
                and len(actual_identity_keys) == len(set(actual_identity_keys))
            )
            actual_ids = set(actual_identity_keys)
            check(
                f"{parent_path} direct child GUID set equals sealed pre-state plus reviewed children",
                complete_expected and actual_is_closed and actual_ids == expected_ids,
                {
                    "expected": sorted(expected_ids),
                    "actual": sorted(actual_ids),
                    "complete_expected": complete_expected,
                    "actual_is_closed": actual_is_closed,
                    "rows": actual_children,
                },
            )
            requested_ids = {_identity_key(value) for value in resolved_id_by_path.values() if _valid_object_id(value)}
            for before_child in parent_spec.get("preexisting_children", []):
                if not isinstance(before_child, Mapping) or _identity_key(before_child.get("id")) in requested_ids | replaced_set_ids:
                    continue
                original_child = before_child
                if compound_path_context:
                    from .object_graph_paths import project_compound_snapshot
                    before_child = project_compound_snapshot(before_child, compound_path_context)
                matches = [row for row in actual_children if _same_identity(row.get("id"), before_child.get("id"))]
                unchanged = len(matches) == 1 and all(
                    (_same_identity(_parent_value(matches[0].get(field)), _parent_value(before_child.get(field)))
                     if field in {"id", "parent"} and before_child.get(field) is not None
                     else matches[0].get(field) == before_child.get(field))
                    for field in ("id", "name", "type", "parent", "notes", *(["path"] if kind == "object-create-graph" else [])) if field in before_child
                )
                check(f"{parent_path} unrequested pre-existing child identity and notes remain unchanged", unchanged,
                      {"before": dict(original_child), "expected": dict(before_child), "after": matches})
    list_roots_by_owner: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for list_spec in specs:
        collection = list_spec.get("collection")
        parent_path = list_spec.get("parent_request_path")
        if (
            isinstance(collection, str)
            and collection != "children"
            and not list_spec.get("owned_reference")
        ):
            if kind == "object-create-graph" and parent_path is None:
                parent_path = "$create-parent"
            if not isinstance(parent_path, str):
                continue
            list_roots_by_owner.setdefault(
                (parent_path, collection),
                [],
            ).append(list_spec)
    if kind == "object-set-batch":
        for owner_spec in specs:
            if not owner_spec.get("list_snapshots"):
                continue
            owner_path = owner_spec.get("request_path")
            snapshots = owner_spec.get("list_snapshots", [])
            if not isinstance(owner_path, str) or not isinstance(
                snapshots,
                list,
            ):
                continue
            for snapshot in snapshots:
                list_name = (
                    snapshot.get("list")
                    if isinstance(snapshot, Mapping)
                    else None
                )
                if isinstance(list_name, str):
                    list_roots_by_owner.setdefault(
                        (owner_path, list_name),
                        [],
                    )
    for (owner_path, list_name), list_root_specs in list_roots_by_owner.items():
        owner_id = (
            plan.get("parent_id")
            if owner_path == "$create-parent"
            else resolved_id_by_path.get(owner_path)
        )
        if not _valid_object_id(owner_id):
            check(
                f"{owner_path}.@{list_name} has a canonical owner GUID",
                False,
                {"owner_id": owner_id},
            )
            continue
        owner_spec = spec_by_path.get(owner_path, {})
        if kind == "object-create-graph":
            before_rows = plan.get("list_before", [])
            list_mode = "append"
        else:
            raw_snapshots = owner_spec.get("list_snapshots", [])
            matching = [
                row
                for row in raw_snapshots
                if isinstance(row, Mapping) and row.get("list") == list_name
            ] if isinstance(raw_snapshots, list) else []
            if len(matching) != 1:
                check(
                    f"{owner_path}.@{list_name} has one sealed pre-state snapshot",
                    False,
                    {"snapshots": raw_snapshots},
                )
                continue
            before_rows = matching[0].get("rows", [])
            list_mode = owner_spec.get("list_mode", "append")
        if not isinstance(before_rows, list):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Object-list verification pre-state is malformed.",
            )
        expected_ids = (
            set()
            if list_mode == "replaceAll"
            else {
                _identity_key(row.get("id"))
                for row in before_rows
                if isinstance(row, Mapping) and _valid_object_id(row.get("id"))
            }
        )
        expected_ids.difference_update(replaced_set_ids)
        complete_expected = True
        for list_root_spec in list_root_specs:
            object_id = resolved_id_by_path.get(
                str(list_root_spec.get("request_path"))
            )
            if not _valid_object_id(object_id):
                complete_expected = False
                continue
            expected_ids.add(_identity_key(object_id))
        list_platform = (
            list_root_specs[0].get("platform")
            if list_root_specs
            else owner_spec.get("platform")
        )
        effective_platform = (
            list_platform
            if isinstance(list_platform, str) and list_platform
            else None
        )
        list_rows, list_readbacks = _read_object_list_rows_with_evidence(
            owner_id,
            list_name,
            fields=OBJECT_LIST_SNAPSHOT_FIELDS,
            read=read_call,
            platform=effective_platform,
            context=f"object-list-verification[{owner_path}].{list_name}",
            version=version,
        )
        actual_rows = _normalize_object_list_snapshot(
            list_rows,
            owner_id=owner_id,
            list_name=list_name,
        )
        readbacks.extend(list_readbacks)
        documented = [guard for guard in pre_state.get("documented_list_guards", [])
            if guard["evidence"]["scope"]["scope_value"] == owner_id
            and guard["evidence"]["declaration"]["name"] == list_name
            and "reference_targets" not in guard["evidence"]]
        planned = [guard for guard in pre_state.get("documented_planned_list_guards", [])
            if guard["binding"]["planned_owner"]["request_path"] == owner_path
            and guard["binding"]["declaration"]["name"] == list_name]
        if planned:
            from .documented_list_fields import observe_planned_list
            try:
                actual_planned = observe_planned_list(planned[0]["binding"], owner_id, read=read_call)
                check(f"{owner_path}.@{list_name} actual owner and member classes match the planned source", len(planned) == 1, actual_planned)
            except (ValueError, KeyError, TypeError) as exc:
                check(f"{owner_path}.@{list_name} actual owner and member classes match the planned source", False, {"error": str(exc)})
        if documented or planned:
            if len(documented) + len(planned) != 1:
                raise OperationContractError("INVALID_PREVIEW", "Ordered List verification requires one exact source guard")
            before_proof = documented[0] if documented else planned[0].get("before") or {"members": []}
            expected_order = ([] if list_mode == "replaceAll" else
                [row["id"] for row in before_proof["members"]
                 if _identity_key(row["id"]) not in replaced_set_ids])
            for list_root_spec in list_root_specs:
                object_id = resolved_id_by_path.get(str(list_root_spec.get("request_path")))
                if _valid_object_id(object_id) and object_id not in expected_order:
                    expected_order.append(object_id)
            # The complete List reader preserves the exact owner accessor
            # order. The normalized identity snapshot sorts GUIDs, so only
            # the validated reader sequence can prove declaration order.
            actual_order = [row["id"] for row in list_rows]
            check(f"{owner_path}.@{list_name} ordered membership matches the reviewed declaration",
                complete_expected and actual_order == expected_order,
                {"expected": expected_order, "actual": actual_order})
        actual_ids = {_identity_key(row["id"]) for row in actual_rows}
        check(
            f"{owner_path}.@{list_name} GUID set matches the reviewed {list_mode} operation",
            complete_expected and actual_ids == expected_ids,
            {
                "expected": sorted(expected_ids),
                "actual": sorted(actual_ids),
                "complete_expected": complete_expected,
                "rows": actual_rows,
            },
        )
        if list_mode == "append":
            requested_ids = {_identity_key(resolved_id_by_path[str(spec["request_path"])])
                             for spec in list_root_specs if str(spec["request_path"]) in resolved_id_by_path}
            for before_member in before_rows:
                if _identity_key(before_member["id"]) in requested_ids | replaced_set_ids:
                    continue
                matches = [row for row in actual_rows if _same_identity(row.get("id"), before_member["id"])]
                from .object_graph_paths import expected_snapshot
                try:
                    expected_member_path = expected_snapshot(dict(before_member), edits=specs,
                        read_row=read_renamed_owner)["path"]
                except (ValueError, KeyError, TypeError) as exc:
                    check(f"{owner_path}.@{list_name} preserved path intent is bound", False, {"error": str(exc)})
                    expected_member_path = None
                unchanged = len(matches) == 1 and all(
                    (_same_identity(_parent_value(matches[0].get(field)), _parent_value(before_member.get(field)))
                     if field in {"id", "parent", "owner"} and before_member.get(field) is not None
                     else matches[0].get(field) == (expected_member_path if field == "path" else before_member.get(field)))
                    for field in ("id", "name", "type", "path", "parent", "owner", "notes") if field in before_member
                )
                check(f"{owner_path}.@{list_name} unrequested member identity and notes remain unchanged", unchanged,
                      {"before": dict(before_member), "after": matches})
    for snapshot in pre_state.get("object_graph_guard", {}).get("field_snapshots", []):
        if not snapshot.get("preserve_after_write"):
            continue
        from .object_graph_paths import expected_snapshot
        expected = expected_snapshot(snapshot["rows"][0], edits=specs, read_row=read_renamed_owner)
        for chain in pre_state.get("effect_render_chains", []):
            for member in chain["snapshots"]:
                if _same_identity(member["object_id"], snapshot["object_id"]):
                    for name, value in member["after_changes"].items():
                        expected[name if name in expected else "@" + name] = value
        selected_references = {}
        observed_fields = {field.lstrip("@") for field in snapshot["fields"]}
        for name in snapshot.get("reference_fields", []):
            if _has_field(expected, name):
                value = _field_value(expected, name)
                selected_references[name] = None if _reference_value_is_null(value) else _reference_identity(value)
        for node in specs:
            if not _same_identity(node.get("target_id", node.get("preexisting_id")), snapshot["object_id"]):
                continue
            for prop in node.get("properties", []):
                if prop["name"] in observed_fields:
                    expected["@" + prop["name"]] = prop["value"]
            for reference in node.get("references", []):
                if reference.get("condition_guard") or reference["name"] not in observed_fields:
                    continue
                selected_references[reference["name"]] = resolved_id_by_path.get(reference.get("target_request_path"), reference.get("target_id"))
        actual = read_object(object_id=snapshot["object_id"], fields=snapshot["fields"], platform=snapshot.get("platform"))
        # A deliberately retargeted reference uses the ordinary canonical
        # identity/null primitive, never old target display labels with a
        # new id spliced into them. All unselected fields remain exact.
        expected_unselected = {key: value for key, value in expected.items() if key.lstrip("@") not in selected_references}
        actual_unselected = [{key: value for key, value in row.items() if key.lstrip("@") not in selected_references} for row in actual]
        if snapshot.get("reference_derived_display_path") in {"RTPC_ControlInput", "RTPC_ControlInput_Curve"}:
            # RTPC/Curve display paths reflect the changed ControlInput.
            # Intrinsic GUID/class/owner/fields remain the identity proof;
            # retain rendered paths without reconstructing localized labels.
            check("reference-derived RTPC display path is observed with exact identity",
                len(actual) == 1 and isinstance(actual[0].get("path"), str) and actual[0]["path"].startswith("\\")
                and not any(ord(char) < 32 for char in actual[0]["path"]),
                {"object_id": snapshot["object_id"], "before": expected.get("path"),
                    "after": actual[0].get("path") if len(actual) == 1 else None,
                    "scope": snapshot["reference_derived_display_path"]})
            expected_unselected.pop("path", None)
            for actual_row in actual_unselected:
                actual_row.pop("path", None)
        passed = (_native_snapshot_equal(actual_unselected, [expected_unselected]) and len(actual) == 1
            and all(_reference_requirement_matches(actual[0], name, value) for name, value in selected_references.items()))
        check("unrequested existing anonymous member state remains unchanged", passed,
            {"expected": expected, "selected_reference_intent": selected_references, "actual": actual})
    operation_rtpc.verify_graph(
        specs=specs, read_call=read_call, read_renamed_owner=read_renamed_owner, check=check,
    )
    if kind == "object-set-batch":
        replaced_rows = replaced_set_rows
        if not isinstance(replaced_rows, list):
            raise OperationContractError(
                "INVALID_PREVIEW",
                "object.set replacement old-subtree verification is malformed.",
            )
        seen_old_ids: set[str] = set()
        for index, old_row in enumerate(replaced_rows):
            if not isinstance(old_row, Mapping) or not _valid_object_id(
                old_row.get("id")
            ):
                raise OperationContractError(
                    "INVALID_PREVIEW",
                    "object.set replacement old-subtree row is malformed.",
                )
            old_id = old_row.get("id")
            old_key = _identity_key(old_id)
            if old_key in seen_old_ids:
                continue
            seen_old_ids.add(old_key)
            old_rows = read_object(
                object_id=old_id,
                fields=OBJECT_LIST_SNAPSHOT_FIELDS,
            )
            check(
                f"replaced object.set subtree GUID {index} is absent",
                not old_rows,
                {"old_row": dict(old_row), "remaining_rows": old_rows},
            )
    if pre_state.get("control_surface_constructors"):
        from .control_surface_construction import verification_assertions
        assertions.extend(verification_assertions(pre_state["control_surface_constructors"], resolved_id_by_path, read=read_call))
    if owned_stage_identities and all(item.get("passed") is True for item in assertions):
        from .owned_result_stages import observe_preservation
        preserved = observe_preservation(prepared, owned_stage_identities, read=read_call, context=compound_path_context)
        readbacks.extend(preserved)
        for record in preserved:
            check("Owned native creation retained parent/collision identity, class, notes and exact child membership",
                record['passed'], {'object_id': record['object_id']})
    if created_history_metadata and all(item.get("passed") is True for item in assertions):
        # Optional receipt evidence follows all mandatory source readbacks.
        # A missing/failed optional read cannot consume a later required read.
        from .creation_observations import capture_created_field_metadata
        for spec, object_id in created_history_metadata:
            readbacks.extend(capture_created_field_metadata(spec, object_id, read=read_call))
    if kind == "object-create-graph" and history_graph and all(item.get("passed") is True for item in assertions):
        record = {"role": "created-graph-history-membership", **({"request_path": "$"} if pre_state.get("owned_result_stages") else {}), "uri": OBJECT_GET_URI,
            "args": {"from": {"id": [resolved_id_by_path.get("$")]}, "transform": [{"select": ["descendants"]}]},
            "options": {"return": [*IDENTITY_RETURN_FIELDS, "classId"]}}
        try:
            record["result"] = read_call(record["uri"], record["args"], record["options"])
        except OperationContractError as exc:
            record["error"] = exc.as_dict()
        readbacks.append(record)
    if kind == "object-set-batch" and history_graph and all(item.get("passed") is True for item in assertions):
        from .creation_observations import ordinary_staged_creation_graphs
        for group in ordinary_staged_creation_graphs(plan, pre_state):
            record = {"role": "created-graph-history-membership", "request_path": group['root'], "uri": OBJECT_GET_URI,
                "args": {"from": {"id": [resolved_id_by_path[group['root']]]}, "transform": [{"select": ["descendants"]}]},
                "options": {"return": [*IDENTITY_RETURN_FIELDS, "classId"]}}
            try:
                record["result"] = read_call(record['uri'], record['args'], record['options'])
            except OperationContractError as exc:
                record["error"] = exc.as_dict()
            readbacks.append(record)
    if kind == "object-set-batch" and all(item.get("passed") is True for item in assertions):
        from .existing_field_observations import capture_after
        optional_platform = observe_field_read_platform(pre_state or {}, read=field_platform_read, optional_existing=True)
        changed_views = set()
        if optional_platform is not None:
            readbacks.extend(optional_platform["readbacks"])
            changed_views = {view["request_path"] for view in optional_platform["views"] if not view["matches"]}
        for proof in (pre_state or {}).get("existing_field_observations", []):
            readbacks.append(capture_after(proof, read=read_call,
                platform_view_unchanged=proof["request_path"] not in changed_views))
    if (plan.get("verification_scope", {}).get("mode") == "saved_object_identity_and_fields"
            and not plan["verification_scope"]["complete_business_verification"]):
        success_status = "result_schema_checked"
        business_state_verified = False
        verification_strength = "saved_object_identity_and_field_readback"
    outcome = _verification(
        operation,
        assertions,
        readbacks,
        success_status=success_status,
        verification_strength=verification_strength,
        business_state_verified=business_state_verified,
        verification_scope=plan.get("verification_scope") if plan.get("source_copy_live_fields") is True else None,
    )

    if plan.get("verification_scope", {}).get("mode") == "saved_object_identity_and_fields":
        scope = plan["verification_scope"]
        return VerificationResult(outcome.operation, outcome.status, outcome.assertions, outcome.readbacks,
            "Saved object identity, topology and requested fields were checked. The disclosed history/clipboard/file and criterion evaluation effects remain unobserved where listed; do not replay the executed constructor.",
            outcome.verification_strength, outcome.business_state_verified and scope["complete_business_verification"], scope)
    return outcome
