"""Revalidate shared condition metadata and retained field proofs in evidence order."""

from __future__ import annotations

from typing import Mapping

from .builders.identity import OBJECT_GET_URI
from .builders.metadata import GET_PROPERTY_INFO_URI, parse_get_property_info_result
from .canonical import canonical_json_bytes, canonical_sha256
from .metadata_restrictions import condition_values_equal, is_master_bus_visibility_dependency
from .object_inline_curve import observe_inline_curve_proof
from .operation_contracts import OperationContractError, ReadCall
from .operation_effect_placement import _effect_shareset_placement_assertions
from .operation_field_metadata import (
    _read_property_info,
    _read_property_info_cached,
    OBJECT_IS_PROPERTY_ENABLED_URI,
)
from .operation_field_values import (
    _has_field,
    _native_snapshot_equal,
    _reference_requirement_matches,
)
from .operation_languages import _read_import_language_inventory, _select_construction_language
from .operation_object_reads import (
    OBJECT_GET_TYPES_URI,
    _bounded_multi_identity_read,
    _read_direct_children,
    _read_object_id_rows,
    _read_object_type_catalog,
)
from .operation_object_text import _inner_name_scope_assertion
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    object_rows as _rows,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)
from .operation_reference_targets import _reference_target_condition_assertions


def _new_object_class_metadata_assertions(pre_state, *, read, readbacks=None, after_write=False):
    """Revalidate selected class identities and field/default facts once per phase."""
    if not isinstance(pre_state, Mapping):
        return []
    nodes = [*pre_state.get("object_create_nodes", []), *pre_state.get("object_set_nodes", [])]
    nodes.extend(guard for node in tuple(nodes) for key in ("owned_control_input", "owned_control_input_replacement")
        for guard in node.get(key, {}).get("metadata_guards", []))
    from .owned_control_inputs import constructor_authority_current
    authority_proofs = {canonical_sha256(proof.get("constructor_authority")): proof.get("constructor_authority")
        for node in nodes for proof in (node.get("owned_control_input"), node.get("owned_control_input_replacement"))
        if isinstance(proof, Mapping)}
    authority_assertions = [{"name": "constructor source authority unchanged", "passed": constructor_authority_current(proof),
        "evidence": proof} for proof in authority_proofs.values()]
    if isinstance(pre_state.get("plugin_creation_guard"), Mapping):
        nodes.append(pre_state["plugin_creation_guard"])
    assertions, seen = [], set()
    class_bindings = [node["class_metadata"] for node in nodes if "class_metadata" in node]
    class_bindings.extend(pre_state.get("import_guard", {}).get("class_metadata", []))
    class_bindings.extend(pre_state.get("source_transfer_parent_guard", {}).get("class_metadata", []))
    for node in nodes:
        if isinstance(node.get("import"), Mapping):
            class_bindings.extend(node["import"].get("class_metadata", []))
    if class_bindings:
        actual_classes = [row.as_dict() for row in _read_object_type_catalog(read)]
        expected_classes = {canonical_json_bytes(row): row for row in class_bindings}
        assertions.append({"name": "selected object classes still match live getTypes metadata",
            "passed": all([actual for actual in actual_classes if actual.get("classId") == row.get("classId")] == [row]
                for row in expected_classes.values()),
            "evidence": {"expected": list(expected_classes.values()),
                "actual": [row for row in actual_classes if row.get("classId") in
                    {expected.get("classId") for expected in expected_classes.values()}]}})
    if pre_state.get("control_surface_constructors"):
        from .control_surface_construction import guard_assertions
        assertions.extend(guard_assertions(pre_state["control_surface_constructors"], read=read, after_write=after_write))
    for boundary in ([pre_state["saved_object_constructors"]] if pre_state.get("saved_object_constructors") else []) + pre_state.get("saved_object_constructor_batches", []):
        from .saved_object_construction import guard_matches
        assertions.append({"name": "saved constructor source and exact project owner remain bound",
            "passed": guard_matches(boundary, read), "evidence": boundary})
    from .constructor_inputs import authority as constructor_authority, complete as constructor_complete, public_requirements
    for node in nodes:
        if node.get('media_pool_database'):
            from .media_pool_database import current
            assertions.append({'name': 'Media Pool directory constructor source remains bound',
                'passed': current(node['media_pool_database']), 'evidence': node['media_pool_database']})
        if node.get('anonymous_list_mode_source'):
            from .anonymous_list_construction import authority as list_mode_authority
            proof = node['anonymous_list_mode_source']
            assertions.append({'name': 'anonymous List population source remains bound',
                'passed': list_mode_authority(proof['version']) == proof, 'evidence': proof})
        if node.get('action_constructor'):
            from .action_construction import authority
            proof = node['action_constructor']
            assertions.append({'name': 'Action constructor source remains bound',
                'passed': authority(proof['version']) == proof, 'evidence': proof})
            snapshot = node.get('action_parent_snapshot')
            if snapshot is not None:
                parents = _read_object_id_rows(snapshot['object_id'], fields=snapshot['parent_fields'], read=read)
                actual = _read_direct_children(snapshot['object_id'], fields=snapshot['fields'], read=read)
                before = {row['id'].casefold(): row for row in snapshot['rows']}
                now = {row['id'].casefold(): row for row in actual}
                retired = {identity.casefold() for identity in snapshot.get('retired_ids', [])} if after_write else set()
                merged = snapshot.get('merged_id', '').casefold() if after_write else ''
                def retained_action_matches(key, row):
                    if key not in now: return False
                    omitted = {'path', 'ActionType', '@ActionType', 'Target', '@Target'} if key == merged else set()
                    return _native_snapshot_equal({field: value for field, value in now[key].items() if field not in omitted},
                        {field: value for field, value in row.items() if field not in omitted})
                retained = set(before) - retired
                same = all(retained_action_matches(key, before[key]) for key in retained)
                complete = (len(now) == len(actual) and retained <= set(now) and not retired & set(now)
                    and (len(set(now) - retained) == snapshot['new_occurrences'] if after_write else set(now) == set(before)))
                assertions.append({'name': 'Action Event retains its exact previous children and constructor occurrence count',
                    'passed': bool(same and complete and _native_snapshot_equal(parents, [snapshot['parent']])),
                    'evidence': {'before': snapshot, 'actual': actual, 'parents': parents, 'after_write': after_write}})

        try:
            required = constructor_authority(node)
            valid = constructor_complete(node)
        except (ValueError, OSError, KeyError, TypeError):
            required, valid = True, False
        if required or "constructor_inputs" in node:
            assertions.append({"name": "source-certified constructor inputs remain complete",
                "passed": valid, "evidence": {"request_path": node.get("request_path"),
                    "constructor_inputs": public_requirements(required)}})
        for evidence in node.get("new_object_default_evidence", []):
            scope = evidence["class_scope"]
            for field, expected in evidence["metadata"].items():
                key = (scope.get("classId"), field)
                if key in seen:
                    continue
                seen.add(key)
                args = {**scope, "property": field}
                result = read(GET_PROPERTY_INFO_URI, args, {})
                actual_info = parse_get_property_info_result(result)
                proof = expected.get('reference_kind_evidence', {})
                if proof.get('kind') == 'documented-class-reference-kind':
                    from .reference_kind_evidence import certify_class
                    actual_info = certify_class(actual_info, version=proof['version'], class_id=scope['classId'], read=read)
                actual = actual_info.as_dict()
                if readbacks is not None:
                    readbacks.append({"role": "new-object-class-default", "uri": GET_PROPERTY_INFO_URI,
                        "args": args, "options": {}, "result": dict(result)})
                assertions.append({"name": f"new object class metadata {field} unchanged",
                    "passed": _native_snapshot_equal(actual, expected) and ("default" in result) == evidence["default_presence"][field],
                    "evidence": {"expected": expected, "actual": actual,
                        "expected_default_present": evidence["default_presence"][field], "actual_default_present": "default" in result}})
    return [*authority_assertions, *assertions]


def _condition_metadata_assertions(pre_state, *, read, after_write=False, deferred_render_chains=(), compound_path_context=None):
    """Keep the exact selected condition metadata valid through verification."""
    if pre_state is None:
        pre_state = {}  # Historical prepared records predate condition metadata.
    elif not isinstance(pre_state, Mapping):
        raise OperationContractError("INVALID_PREVIEW", "Prepared condition metadata must be an object.")
    assertions = _new_object_class_metadata_assertions(pre_state, read=read, after_write=True) if after_write else []
    if pre_state.get("inner_name_scope") is not None:
        assertions.append(_inner_name_scope_assertion(pre_state["inner_name_scope"], read=read, after_write=after_write))
    declared_notes = {_identity_key(node["target_id"]): node["requested_notes"]
        for node in pre_state.get("object_set_nodes", [])
        if node.get("existing_target") is True and node.get("notes_supplied") is True} if after_write else {}
    owned_proofs = ([pre_state["owned_identity"]] if isinstance(pre_state, Mapping) and pre_state.get("owned_identity") is not None else [])
    for node in pre_state.get("object_set_nodes", []):
        owned = node.get("owned_identity")
        if owned is None:
            continue
        owned_proofs.append(owned)
    for owned in owned_proofs:
        if declared_notes:
            owned = {**owned, "members": [
                {**member, "notes": declared_notes[_identity_key(member["id"])]} if _identity_key(member["id"]) in declared_notes else member
                for member in owned["members"]]}
        from .documented_list_fields import capture_owned_empty_identity
        try:
            rows = _rows(read(OBJECT_GET_URI, {"from": {"id": [owned["object_id"]]}},
                {"return": ["id", "name", "type", "path", "classId"]}))
            actual = capture_owned_empty_identity(owned['descriptor']['version'], rows[0], read=read) if len(rows) == 1 else None
            passed = actual == owned
        except (ValueError, TypeError, KeyError) as exc:
            actual, passed = {"error": str(exc)}, False
        assertions.append({"name": "retained owned identity source and complete typed List remain unchanged",
            "passed": passed, "evidence": {"expected": owned, "actual": actual}})

    from .switch_child_context import assertions as context_assertions
    assertions.extend(context_assertions(pre_state, read=read))
    transfer = pre_state.get("source_transfer_parent_guard") if isinstance(pre_state, Mapping) else None
    if after_write and isinstance(transfer, Mapping):
        expected = transfer["objects"]
        batch = _bounded_multi_identity_read([row["id"] for row in expected], fields=("id", "type", "classId"),
            read=read, context="Source transfer verified class identities")
        assertions.append({"name": "Source and destination class identities unchanged", "passed": batch["exact"] and all(
            batch["rows_by_key"].get(_identity_key(row["id"])) == [row] for row in expected),
            "evidence": {"expected": expected, "actual": batch["result"]}})
    for node in (pre_state.get("object_set_nodes", []) if isinstance(pre_state, Mapping) else ()):
        owner = node.get("source_owner")
        if owner is None:
            continue
        rows = _read_object_id_rows(node["target_id"], fields=["id", "classId", "IsVoice"], read=read, platform=node.get("platform"))
        actual_metadata = _read_property_info(read, object_id=node["target_id"], name="IsVoice").as_dict()
        assertions.append({"name": "existing Source owner Boolean Voice intent and metadata remain bound",
            "passed": (len(rows) == 1 and _same_identity(rows[0].get("id"), node["target_id"])
                and rows[0].get("classId") == node["class_id"]
                and _field_value(rows[0], "IsVoice") is owner["is_voice"]
                and _native_snapshot_equal(actual_metadata, owner["metadata"])),
            "evidence": {"expected": owner, "actual": rows, "metadata": actual_metadata}})
    from .voice_source_staging import assertions as staged_assertions
    assertions.extend(staged_assertions(pre_state, read, after_write=after_write))
    language_contexts = [node[key] for node in pre_state.get("object_set_nodes", [])
        for key in ("construction_language", "source_language") if key in node] if isinstance(pre_state, Mapping) else []
    if language_contexts:
        try:
            inventory = _read_import_language_inventory(language_contexts[0]["version"], read=read)
            for context in language_contexts:
                selected = _select_construction_language(inventory, context["requested"])
                assertions.append({"name": "selected Voice/Source language binding remains valid", "passed":
                    selected == context["selected"] and inventory["project"] == context["project"],
                    "evidence": {"expected": context, "selected": selected, "project": inventory["project"]}})
        except OperationContractError as exc:
            assertions.append({"name": "selected Voice/Source language binding remains valid", "passed": False, "evidence": exc.as_dict()})
    result_context = pre_state.get("planned_reference_context") if isinstance(pre_state, Mapping) else None
    if result_context:
        try:
            types = _read_object_type_catalog(read)
            valid_types = all(len([info for info in types if info.class_id == result_context["facts"][path]["class_id"]
                and info.name == result_context["facts"][path].get("class_name", result_context["facts"][path]["type"])]) == 1 for path in result_context["target_paths"])
            metadata_cache = {}
            changed_fields = [binding["name"] for binding in result_context["metadata"]
                if _read_property_info_cached(read, cache=metadata_cache,
                    **({"object_id": binding["object_id"]} if "object_id" in binding else {"class_id": binding["class_id"]}),
                    name=binding["name"]).as_dict() != binding["metadata"]]
            collision_changes = []
            for rename in result_context["renames"]:
                for snapshot in rename["collision_state"]:
                    expected = snapshot["rows"]
                    if after_write and compound_path_context:
                        from .object_graph_paths import project_compound_snapshot
                        expected = [project_compound_snapshot(row, compound_path_context) for row in expected]
                    identities = [row["id"] for row in expected]
                    actual = _rows(read(OBJECT_GET_URI, {"from": {"id": identities}}, {"return": snapshot["fields"]}))
                    normalized = [{key: row[key] for key in snapshot["fields"] if key in row} for row in actual]
                    if sorted(normalized, key=lambda row: row.get("id", "")) != expected:
                        collision_changes.append(rename["request_path"])
            passed = valid_types and not changed_fields and not collision_changes
            evidence = {"target_classes_match": valid_types, "changed_fields": changed_fields, "changed_rename_collisions": collision_changes}
        except (OperationContractError, ValueError, KeyError, TypeError) as exc:
            passed, evidence = False, {"error": str(exc)}
        assertions.append({"name": "planned scalar reference target classes and field metadata remain bound", "passed": bool(passed), "evidence": evidence})
    if isinstance(pre_state, Mapping) and pre_state.get("documented_list_guards"):
        from .documented_list_fields import list_guard_assertions
        assertions.extend(list_guard_assertions(pre_state["documented_list_guards"], read=read, after_write=after_write))
    if isinstance(pre_state, Mapping) and pre_state.get("documented_planned_list_guards"):
        from .documented_list_fields import planned_list_guard_assertions
        assertions.extend(planned_list_guard_assertions(pre_state["documented_planned_list_guards"], read=read, after_write=after_write))
    if isinstance(pre_state, Mapping) and pre_state.get("documented_list_reference_targets"):
        from .documented_list_fields import slot_reference_preservation_assertions
        assertions.extend(slot_reference_preservation_assertions(pre_state["documented_list_reference_targets"], read=read))
    if isinstance(pre_state, Mapping) and pre_state.get("documented_planned_reference_guards"):
        from .documented_list_fields import planned_reference_guard_assertions
        assertions.extend(planned_reference_guard_assertions(pre_state["documented_planned_reference_guards"], read=read, after_write=after_write))
    if isinstance(pre_state, Mapping) and pre_state.get("effect_render_chains"):
        from .effect_render_conditions import chain_assertions
        assertions.extend(chain_assertions([chain for chain in pre_state["effect_render_chains"]
            if chain not in deferred_render_chains], read=read, after_write=after_write,
            edits=pre_state.get("object_set_nodes", pre_state.get("object_create_nodes", [])),
            compound_path_context=compound_path_context))
    condition_metadata = pre_state.get("condition_metadata") if isinstance(pre_state, Mapping) else None
    condition_metadata_groups = list(pre_state.get("condition_metadata_guards", [])) if isinstance(pre_state, Mapping) else []
    if isinstance(condition_metadata, Mapping):
        condition_metadata_groups.append(condition_metadata)
    observed_fields = {}
    def observed_field(object_id, name, kind_version=None):
        key = (object_id, name, kind_version)
        if key not in observed_fields:
            observed_fields[key] = _read_property_info(read, object_id=object_id, name=name, reference_kind_version=kind_version)
        return observed_fields[key]
    for condition_metadata in condition_metadata_groups:
        for proof in condition_metadata.get("override_applicability", []):
            from .override_applicability import proof_current
            try:
                passed = proof_current(proof, read=read, after_write=after_write,
                    edits=pre_state.get("object_set_nodes", pre_state.get("object_create_nodes", [])) if after_write else ())
                evidence = proof
            except (ValueError, OSError, KeyError, TypeError, OperationContractError) as exc:
                passed, evidence = False, {"error": str(exc), "proof": proof}
            assertions.append({"name": "existing user-send class/actual placement applicability remains bound",
                "passed": bool(passed), "evidence": evidence})
        for expected in condition_metadata["fields"]:
            name = expected.get("field_binding", {}).get("token", expected["name"])
            kind_version = expected.get("reference_kind_evidence", {}).get("version")
            observed = observed_field(condition_metadata["object_id"], name, kind_version).as_dict()
            proof = expected.get('reference_kind_evidence', {})
            if after_write and proof.get('kind') == 'documented-reference-kind' and proof.get('identity', {}).get('type') == 'Action':
                edits = pre_state.get('object_set_nodes', pre_state.get('object_create_nodes', []))
                values = [prop['value'] for node in edits
                    if node.get('class_id') == 327696 and _same_identity(node.get('target_id', node.get('preexisting_id')), condition_metadata['object_id'])
                    for prop in node.get('properties', []) if prop['name'] == 'ActionType']
                if len(values) == 1:
                    expected = {**expected, 'reference_kind_evidence': {**proof,
                        'identity': {**proof['identity'], 'ActionType': values[0]}}}
            assertions.append({"name": f"condition metadata {name} unchanged",
                               "passed": _native_snapshot_equal(observed, expected),
                               "evidence": {"expected": expected, "actual": observed}})
            if any(is_master_bus_visibility_dependency(item) and item["value"] is True
                   for item in expected.get("dependencies", [])):
                from .reference_applicability import is_reference, proof_current
                observed_info = observed_field(condition_metadata["object_id"], name)
                if is_reference(expected):
                    proofs = [proof for proof in condition_metadata.get("structural_applicability", [])
                        if proof.get("field") == name and _same_identity(proof.get("object_id"), condition_metadata["object_id"])]
                    try:
                        passed = len(proofs) == 1 and proof_current(proofs[0], read=read, info=observed_info,
                            after_write=after_write, edits=pre_state.get("object_set_nodes", []) if after_write else ())
                        evidence = proofs
                    except (ValueError, OSError, KeyError, TypeError, OperationContractError) as exc:
                        passed, evidence = False, {"error": str(exc)}
                    assertions.append({"name": f"reference {name} structural visibility remains bound; missing legacy proof requires fresh Preview",
                        "passed": bool(passed), "evidence": evidence})
                    continue
                args = {"object": condition_metadata["object_id"], "property": name,
                        "platform": condition_metadata.get("platform") or "{00000000-0000-0000-0000-000000000000}"}
                result = read(OBJECT_IS_PROPERTY_ENABLED_URI, args, {})
                assertions.append({"name": f"structurally visible field {name} remains enabled",
                    "passed": isinstance(result, Mapping) and result.get("return") is True,
                    "evidence": {"uri": OBJECT_IS_PROPERTY_ENABLED_URI, "args": args, "result": result}})
        for selected in condition_metadata.get("native_fields", []):
            name = selected["token"]
            expected = next((item for item in condition_metadata["fields"]
                if item.get("field_binding", {}).get("token", item.get("name")) == name), {})
            observed = dict(observed_field(condition_metadata["object_id"], name,
                expected.get("reference_kind_evidence", {}).get("version")).raw)
            assertions.append({"name": f"selected native metadata {name} unchanged",
                               "passed": _native_snapshot_equal(observed, selected["metadata"]),
                               "evidence": {"expected": selected["metadata"], "actual": observed}})
    assertions.extend(_reference_target_condition_assertions(pre_state, read=read, after_write=after_write))
    if isinstance(pre_state, Mapping):
        for key in ("object_create_nodes", "object_set_nodes"):
            for node in pre_state.get(key, []):
                assertions.extend(_reference_target_condition_assertions(node, read=read, after_write=after_write))
    return assertions


def _related_condition_assertions(requirements, *, read):
    assertions = []

    readbacks = []
    for requirement in requirements:
        source_id, owner_id, name = requirement["source_id"], requirement["owner_id"], requirement["property"]
        args = {"from": {"id": [source_id, owner_id]}}
        options = {"return": ["id", "name", "type", "path", "owner", name]}
        if requirement.get("platform") is not None:
            options["platform"] = requirement["platform"]
        result = read(OBJECT_GET_URI, args, options)
        readbacks.append({"uri": OBJECT_GET_URI, "args": args, "options": options, "result": result})
        rows = _rows(result)
        source_rows = [row for row in rows if _same_identity(row.get("id"), source_id)]
        owner_rows = [row for row in rows if _same_identity(row.get("id"), owner_id)]
        exact = (len(rows) == 2 and len(source_rows) == 1 and len(owner_rows) == 1)
        if exact:
            source, owner = source_rows[0], owner_rows[0]
            exact = (all(source.get(key) == value for key, value in requirement["source_identity"].items())
                     and all(owner.get(key) == value for key, value in requirement["owner_identity"].items())
                     and _same_identity(_reference_identity(source.get("owner")), owner_id)
                     and _has_field(owner, name) and (
                         _reference_requirement_matches(owner, name, requirement["value"])
                         if requirement.get("is_reference") else
                         condition_values_equal(_field_value(owner, name), requirement["value"])))
        args = {"object": owner_id, "property": name}
        metadata = _read_property_info(read, object_id=owner_id, name=name).as_dict()
        assertions.append({"name": f"association owner condition {name} unchanged", "passed": exact and _native_snapshot_equal(metadata, requirement["metadata"]),
                           "evidence": {"rows": rows, "metadata": metadata, "expected": requirement}})
    return assertions, readbacks


def guard_class_defaults(*, pre_state, read_call, readbacks, assertions):
    # Class defaults authorize only genuinely new objects. Re-read the exact
    # metadata sealed at Preview before dispatching their single creation call.
    assertions.extend(_new_object_class_metadata_assertions(pre_state, read=read_call, readbacks=readbacks))
    if isinstance(pre_state, Mapping):
        condition_nodes = [*pre_state.get("object_create_nodes", []), *pre_state.get("object_set_nodes", [])]
        if isinstance(pre_state.get("plugin_creation_guard"), Mapping):
            condition_nodes.append(pre_state["plugin_creation_guard"])
        for node in condition_nodes:
            for evidence in node.get("new_object_default_evidence", []):
                for proof in evidence.get("override_applicability", []):
                    from .override_applicability import proof_current
                    assertions.append({"name": "new user-send override applicability proof unchanged",
                        "passed": proof_current(proof, read=read_call), "evidence": proof})
                for rule in evidence.get("structural_visibility", []):
                    from .new_object_defaults import structural_bus_proof_current
                    assertions.append({"name": "new non-master bus class/source/parent proof unchanged",
                        "passed": structural_bus_proof_current(rule["proof"], read=read_call), "evidence": rule["proof"]})


def check_related(pre_state, *, read_call: ReadCall, assertions, readbacks) -> None:
    related = pre_state.get("related_conditions", []) if isinstance(pre_state, Mapping) else []
    related_assertions, related_reads = _related_condition_assertions(related, read=read_call)
    assertions.extend(related_assertions)
    readbacks.extend(related_reads)


def check_fields(
    pre_state, *, read_call: ReadCall, assertions, readbacks, after_write=False,
    deferred_render_chains=(), compound_path_context=None,
) -> ReadCall:
    """Check shared proofs in order and keep platform reads local to this phase."""
    from .edit_history_business import cache_field_project_info, observe_field_read_platform

    field_platform_read = cache_field_project_info(read_call)
    assertions.extend(_condition_metadata_assertions(
        pre_state, read=field_platform_read, after_write=after_write,
        deferred_render_chains=deferred_render_chains, compound_path_context=compound_path_context,
    ))
    assertions.extend(_effect_shareset_placement_assertions(pre_state, read=read_call, after_write=after_write))
    platform_observation = observe_field_read_platform(pre_state or {}, read=field_platform_read)
    if platform_observation is not None:
        readbacks.extend(platform_observation["readbacks"])
        assertions.append({
            "name": "source field original read-platform binding unchanged",
            "passed": platform_observation["matches"],
            "evidence": {key: value for key, value in platform_observation.items() if key != "readbacks"},
        })
    return field_platform_read


def check_curves(curves, *, read_call: ReadCall, assertions, readbacks, after_write: bool) -> None:
    curve_type_cache = {}

    def curve_read(uri, args, options):
        if uri == OBJECT_GET_TYPES_URI and uri in curve_type_cache:
            return curve_type_cache[uri]
        result = read_call(uri, args, options)
        readbacks.append({
            "role": "inline-curve-field-metadata", "uri": uri,
            "args": dict(args), "options": dict(options), "result": dict(result),
        })
        if uri == OBJECT_GET_TYPES_URI:
            curve_type_cache[uri] = result
        return result

    name = "inline curve field and class evidence unchanged"
    if after_write:
        name += " after execution"
    for expected in curves:
        try:
            actual = observe_inline_curve_proof(expected, read=curve_read)
        except (ValueError, TypeError) as exc:
            actual = {"error": str(exc)}
        assertions.append({
            "name": name,
            "passed": _native_snapshot_equal(actual, expected),
            "evidence": {"expected": expected, "actual": actual},
        })
