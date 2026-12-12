"""Check reference target restrictions and revalidate live target conditions."""

from __future__ import annotations

from typing import Mapping

from .builders.identity import OBJECT_GET_URI, ResolvedObject
from .builders.metadata import PropertyInfoMetadataRecord
from .condition_limits import MAX_CONDITION_CONTROLLERS
from .metadata_restrictions import (
    MetadataRestrictionError,
    reference_allowed_types,
    reference_type_token,
)
from .operation_contracts import OperationContractError
from .operation_field_metadata import (
    _read_property_info,
    _read_property_info_cached,
    _require_object_reference_metadata,
)
from .operation_field_values import (
    _has_field,
    _native_snapshot_equal,
    _REFERENCE_ACTIVATION_FIELD_NAME,
    _reference_value_is_null,
)
from .operation_identity import _resolve_identity
from .operation_object_reads import _PLUGIN_GUID, _read_object_type_catalog, _valid_object_id
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    object_rows as _rows,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)


def _require_reference_target_allowed(
    metadata: PropertyInfoMetadataRecord,
    target: ResolvedObject,
    *, source_id=None, read=None, platform=None, conditions=None,
    desired_references=None, property_info_cache=None, _restriction_path=(),
    _restriction_context=None,
    wwise_version=None,
    allow_playlist_slot=False,
) -> None:
    if read is not None and conditions is not None:
        from .reference_applicability import master_sink_target
        try:
            sink_condition = master_sink_target(version=wwise_version, source_id=source_id,
                target_id=target.object, info=metadata, read=read)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise OperationContractError("REFERENCE_APPLICABILITY_UNPROVEN", str(exc)) from exc
        if sink_condition is not None:
            if sink_condition["CanBeMasterSink"] is False:
                raise OperationContractError("INVALID_REFERENCE_TARGET",
                    "The selected Audio Device class explicitly cannot be a Master Sink.",
                    details={**sink_condition, "mutation_dispatched": False})
            if sink_condition not in conditions:
                conditions.append(sink_condition)
    if "mustChildOf" in (metadata.restriction.get("restrictions") or []):
        if not allow_playlist_slot or source_id is None or read is None or conditions is None:
            raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "PlaylistSlot hierarchy requires the existing object.setReference business path.")
        from .playlist_reference_conditions import observe
        try:
            condition = observe(version=wwise_version, source_id=source_id, target_id=target.object,
                name=metadata.name, restriction=metadata.restriction, read=read)
        except ValueError as exc:
            raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", str(exc)) from exc
        conditions.append(condition)
        return
    try:
        allowed_types = set(reference_allowed_types(metadata.restriction,
            allow_target_classifiers=read is not None and conditions is not None))
    except MetadataRestrictionError as exc:
        raise OperationContractError(
            exc.error_code,
            str(exc),
            details={"reference": metadata.name, "restriction": dict(metadata.restriction)},
        ) from exc
    target_type = target.row.get("type")
    restrictions = metadata.restriction.get("restrictions") or []
    category_rows = [row for row in restrictions if isinstance(row, Mapping) and "category" in row]
    ambiguous_categories = len(category_rows) > 1 or bool(category_rows) and any(
        isinstance(row, Mapping) and "type" in row for row in restrictions)
    if allowed_types and not ambiguous_categories and (not isinstance(target_type, str) or not target_type):
        raise OperationContractError(
            "INVALID_READBACK",
            "Reference target readback must expose a type when live restrictions are present.",
            details={"reference": metadata.name, "target": target.as_dict()},
        )
    target_token = reference_type_token(target_type) if isinstance(target_type, str) else None
    allowed_tokens = {reference_type_token(value) for value in allowed_types}
    if allowed_types and not ambiguous_categories and target_token not in allowed_tokens:
        raise OperationContractError(
            "INVALID_REFERENCE_TARGET",
            "Reference target type is not allowed by live getPropertyInfo restrictions.",
            details={
                "reference": metadata.name,
                "target_type": target_type,
                "allowed_types": sorted(allowed_types),
            },
        )
    requires_shared = False
    for row in metadata.restriction.get("restrictions", []):
        if not isinstance(row, Mapping):
            continue  # String flags and malformed entries are handled by reference_allowed_types.
        if "type" in row:
            if set(row) - {"type", "sharedOnlyTypes"}:
                raise OperationContractError("INVALID_METADATA", "Reference type restriction has unknown fields.")
            types = row["type"]
            if not isinstance(types, list) or not all(isinstance(value, str) and value for value in types):
                raise OperationContractError("INVALID_METADATA", "Reference type restriction must be a string array.")
            shared = row.get("sharedOnlyTypes", [])
            if (not isinstance(shared, list) or not all(isinstance(value, str) and value for value in shared)
                    or {reference_type_token(value) for value in shared} - {reference_type_token(value) for value in types}):
                raise OperationContractError("INVALID_METADATA", "Shared-only reference types must be a subset of the allowed type array.")
            if target_token in {reference_type_token(value) for value in shared}:
                requires_shared = True
        elif "category" in row:
            if set(row) != {"category"} or not isinstance(row["category"], list) or not all(isinstance(value, str) for value in row["category"]):
                raise OperationContractError("INVALID_METADATA", "Reference category restriction must be an exact string array.")
        elif set(row) != {"childOfReference"}:
            raise OperationContractError("INVALID_METADATA", "Reference restriction has an unknown object shape.")
    type_rows = [row for row in restrictions if isinstance(row, Mapping) and "type" in row]
    classifier_fields = (["type"] if ambiguous_categories and type_rows else []) + (
        ["category"] if category_rows else []) + (["isPlayable"] if "playable" in restrictions else [])
    if classifier_fields:
        if read is None or conditions is None:
            raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "Target classifiers require an exact existing scoped Preview.")
        facts = _read_reference_target_classifiers(target.object, classifier_fields, read=read, platform=platform)
        if "isPlayable" in facts and facts["isPlayable"] is not True:
            raise OperationContractError("INVALID_REFERENCE_TARGET", "Fresh native target classification does not satisfy live reference restrictions.",
                details={"reference": metadata.name, "target_id": target.object, "classifiers": facts})
        if ambiguous_categories:
            if "type" in facts and not _native_snapshot_equal(facts["type"], target_type):
                raise OperationContractError("INVALID_READBACK", "Selected target type changed between exact identity and classifier observations.")
            # Every disclosed row is independently satisfied. This sufficient
            # proof does not assign AND/OR semantics to partial native matches.
            all_satisfied = all(facts["category"] in row["category"] for row in category_rows) and all(
                reference_type_token(facts["type"]) in {reference_type_token(value) for value in row["type"]}
                for row in type_rows)
            if not all_satisfied:
                raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY",
                    "Partially satisfied combined type/category rows require separately established native admission semantics.",
                    details={"reference": metadata.name, "target_id": target.object, "classifiers": facts})
        elif category_rows and facts["category"] not in category_rows[0]["category"]:
            raise OperationContractError("INVALID_REFERENCE_TARGET", "Fresh native target classification does not satisfy live reference restrictions.",
                details={"reference": metadata.name, "target_id": target.object, "classifiers": facts})
        classifier_condition = {"kind": "target_classifier", "target_id": target.object,
            "reference": metadata.name, "classifiers": facts, "platform": platform}
        if classifier_condition not in conditions:
            conditions.append(classifier_condition)
    if requires_shared:
        if read is None or conditions is None or wwise_version not in {"2022.1", "2023.1", "2024.1", "2025.1"}:
            raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "Shared-only classification requires its pinned existing-object scope.")
        facts = _read_shared_reference_target(target.object, read=read, platform=platform, version=wwise_version)
        condition = {"kind": "shared_target", "target_id": target.object, "reference": metadata.name,
            "classification": facts, "version": wwise_version, "platform": platform}
        if condition not in conditions:
            conditions.append(condition)
    parent_fields = []
    for row in metadata.restriction.get("restrictions", []):
        if not isinstance(row, Mapping) or "childOfReference" not in row:
            continue
        name = row["childOfReference"]
        if set(row) != {"childOfReference"} or not isinstance(name, str) or _REFERENCE_ACTIVATION_FIELD_NAME.fullmatch(name) is None:
            raise OperationContractError("INVALID_METADATA", "Reference parent restriction must name one exact reference field.")
        if name not in parent_fields:
            parent_fields.append(name)
    if not parent_fields:
        return
    if source_id is None or read is None or conditions is None:
        raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED",
            "Reference hierarchy constraints need an exact existing object and a separately scoped field Preview.",
            details={"reference": metadata.name, "parent_references": parent_fields, "mutation_dispatched": False})
    if _restriction_context is None:
        _restriction_context = {"fields": set(), "values": {}, "identities": {}, "validated": set()}
    if property_info_cache is None:
        property_info_cache = {}
    validation_key = (metadata.name.casefold(), _identity_key(target.object))
    if validation_key in _restriction_context["validated"]:
        return
    path = (*_restriction_path, metadata.name.casefold())
    for name in parent_fields:
        if name.casefold() in path:
            raise OperationContractError("REFERENCE_DEPENDENCY_CYCLE", "Reference hierarchy constraints contain a cycle.")
        _restriction_context["fields"].add(name.casefold())
        if len(_restriction_context["fields"]) > MAX_CONDITION_CONTROLLERS:
            raise OperationContractError("REFERENCE_DEPENDENCY_LIMIT", "Reference hierarchy exceeds the finite controller budget.")
        info = (_read_property_info_cached(read, cache=property_info_cache, name=name, object_id=source_id)
                if property_info_cache is not None else _read_property_info(read, name=name, object_id=source_id))
        _require_object_reference_metadata(info, allow_hierarchy=True)
        if info.name != name:
            raise OperationContractError("INVALID_METADATA", "Reference parent metadata names a different field.")
        if name.casefold() not in _restriction_context["values"]:
            _restriction_context["values"][name.casefold()] = _rows(read(OBJECT_GET_URI, {"from": {"id": [source_id]}}, {
                "return": ["id", name], **({"platform": platform} if platform is not None else {})}))
        rows = _restriction_context["values"][name.casefold()]
        if len(rows) != 1 or not _same_identity(rows[0].get("id"), source_id) or not _has_field(rows[0], name):
            raise OperationContractError("INVALID_READBACK", "Reference parent field must resolve on the exact source object.")
        current = _field_value(rows[0], name)
        before = None if _reference_value_is_null(current) else _reference_identity(current)
        expected = desired_references.get(name.casefold(), before) if desired_references is not None else before
        if expected is None:
            raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED", "Choose and separately preview the controlling reference first.", details={
                "object_id": source_id, "reference": metadata.name, "mutation_dispatched": False,
                "prerequisite_changes": [{"operation": "object.setReference", "object_id": source_id,
                    "discovery_meaning": name, "selection": "live_discovered_Field_Handle", "required_presence": True,
                    "target_selection": "user_chosen_exact_object", **({"platform": platform} if platform is not None else {})}]})
        if (not isinstance(expected, str) or _PLUGIN_GUID.fullmatch(expected) is None
                or (before is not None and (not isinstance(before, str) or _PLUGIN_GUID.fullmatch(before) is None))):
            raise OperationContractError("INVALID_READBACK", "Reference parent must expose a canonical GUID or native null.")
        actual_parent = _reference_identity(target.row.get("parent"))
        if not isinstance(actual_parent, str) or _PLUGIN_GUID.fullmatch(actual_parent) is None:
            raise OperationContractError("INVALID_READBACK", "Chosen reference target must expose its exact parent GUID.")
        if not _same_identity(actual_parent, expected):
            raise OperationContractError("INVALID_REFERENCE_TARGET", "Chosen reference target is not a child of the controlling reference.", details={
                "reference": metadata.name, "target_id": target.object, "parent_reference": name,
                "required_parent_id": expected, "actual_parent_id": actual_parent})
        parent = _resolve_identity({"kind": "id", "value": expected}, role="reference_parent", read=read,
            identity_cache=_restriction_context["identities"])
        _require_reference_target_allowed(info, parent, source_id=source_id, read=read, platform=platform,
            conditions=conditions, desired_references=desired_references, property_info_cache=property_info_cache,
            _restriction_path=path, _restriction_context=_restriction_context, wwise_version=wwise_version)
        condition = {"source_id": source_id, "target_id": target.object, "reference": metadata.name,
            "parent_reference": name, "before_parent_id": before, "parent_id": expected,
            "controller_metadata": info.as_dict(), "controller_native_metadata": dict(info.raw), "platform": platform}
        if condition not in conditions:
            conditions.append(condition)
    _restriction_context["validated"].add(validation_key)


def _read_shared_reference_target(target_id, *, read, platform, version, require_match=True):
    """Prove SDK ShareSet relations without interpreting an omitted owner field.

    The pinned 2022 SDK documents select-this/owner object projection. Its
    owner=null comparison returned no match for an independently created Game
    Parameter, so use the relationship projection in that version only. Keeping
    this in the projection proves the exact source still exists in that read.
    """
    from .builders.query import WaqlQueryBuilder, STRUCTURED_QUERY_CONTRACT
    options = {"return": ["id", "parent"]}
    if platform is not None:
        options["platform"] = platform
    rows = _rows(read(OBJECT_GET_URI, {"from": {"id": [target_id]}}, options))
    if len(rows) != 1 or not _same_identity(rows[0].get("id"), target_id):
        raise OperationContractError("INVALID_READBACK", "Shared-only target must resolve exactly the chosen GUID.")
    parent = rows[0].get("parent")
    if "parent" not in rows[0] or isinstance(parent, Mapping) and "id" not in parent:
        raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "Shared-only target needs a fresh canonical parent relationship.")
    if parent is None:
        parent_id = None
    else:
        parent_id = _reference_identity(parent)
        if not isinstance(parent, Mapping) or not isinstance(parent_id, str) or _PLUGIN_GUID.fullmatch(parent_id) is None:
            raise OperationContractError("INVALID_READBACK", "Shared-only target parent must expose a canonical GUID.")
        if _reference_value_is_null(parent_id):
            parent_id = None
    if parent_id is None and require_match:
        raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "Shared-only target needs a non-null parent relationship.")
    preview = WaqlQueryBuilder(version=version).build({
        "contract": STRUCTURED_QUERY_CONTRACT,
        "source": {"kind": "object", "objects": [{"kind": "id", "value": target_id}]},
        "transforms": ([
            {"kind": "select", "expressions": [["this"], ["owner"]]},
            {"kind": "take", "value": 3}] if version == "2022.1" else [
            {"kind": "where", "predicate": {"kind": "compare", "path": ["owner"], "operator": "=", "value": None}},
            {"kind": "take", "value": 1}]),
        "return": ["id"],
    })
    query_options = dict(preview.envelope.options)
    if platform is not None:
        query_options["platform"] = platform
    query = {"version": version, "args": dict(preview.envelope.args), "options": query_options}
    result = read(OBJECT_GET_URI, query["args"], query_options)
    if version == "2022.1":
        if not isinstance(result, Mapping) or set(result) != {"return"}:
            raise OperationContractError("INVALID_READBACK", "Owner projection needs a complete native object.get envelope.")
        rows = _rows(result)
        ids = [row.get("id") for row in rows]
        if (not 1 <= len(ids) <= 2
                or any(not _valid_object_id(value) or _reference_value_is_null(value) for value in ids)
                or len({_identity_key(value) for value in ids}) != len(ids)
                or sum(_same_identity(value, target_id) for value in ids) != 1):
            raise OperationContractError("INVALID_READBACK", "Owner projection must contain the exact source once and at most one distinct owner.")
        owner_absent = len(ids) == 1
        if not owner_absent and require_match:
            raise OperationContractError("INVALID_REFERENCE_TARGET", "The selected target has a native projected owner and is not a ShareSet.")
        return {"parent_id": parent_id, "owner_absent": owner_absent, "native_query": query,
            "native_result": dict(result)}
    matches = _rows(result)
    if not matches and require_match:
        raise OperationContractError("INVALID_REFERENCE_TARGET", "The selected target does not satisfy the native owner-null ShareSet predicate.")
    if matches and (len(matches) != 1 or not _same_identity(matches[0].get("id"), target_id)):
        raise OperationContractError("INVALID_READBACK", "Owner-null predicate must return exactly the selected target GUID.")
    return {"parent_id": parent_id, "owner_absent": bool(matches), "native_query": query}


def _read_reference_target_classifiers(target_id, fields, *, read, platform):
    options = {"return": ["id", *fields]}
    if platform is not None:
        options["platform"] = platform
    rows = _rows(read(OBJECT_GET_URI, {"from": {"id": [target_id]}}, options))
    if len(rows) != 1 or not _same_identity(rows[0].get("id"), target_id):
        raise OperationContractError("INVALID_READBACK", "Native target classifier must resolve exactly the selected GUID.")
    facts = {}
    for field in fields:
        if field not in rows[0]:
            raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "Native target classifier is unavailable for this exact object.",
                details={"target_id": target_id, "classifier": field})
        value = rows[0][field]
        if not (isinstance(value, str) and value if field in {"category", "type"} else isinstance(value, bool)):
            raise OperationContractError("INVALID_READBACK", "Native target classifier has an invalid value.",
                details={"target_id": target_id, "classifier": field})
        facts[field] = value
    return facts


def _reference_target_condition_assertions(pre_state, *, read, after_write):
    conditions = pre_state.get("reference_target_conditions", []) if isinstance(pre_state, Mapping) else []
    assertions = []
    for condition in conditions:
        if condition.get("kind") == "master_sink_target":
            from .reference_applicability import master_sink_target
            info = _read_property_info(read, object_id=condition["source_id"], name=condition["reference"])
            try:
                actual = master_sink_target(version=condition["version"], source_id=condition["source_id"],
                    target_id=condition["target_id"], info=info, read=read)
                valid = _native_snapshot_equal(actual, condition)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                actual, valid = {"error": str(exc)}, False
            assertions.append({"name": "Audio Device retains its source-bound Master Sink target class",
                "passed": valid, "evidence": {"expected": condition, "actual": actual}})
            continue
        if condition.get("kind") == "prospective_playlist_slot_direct_child":
            from .playlist_reference_conditions import prospective_assertion
            assertions.append(prospective_assertion(condition, read=read, after_write=after_write))
            continue
        if condition.get("kind") == "playlist_slot_direct_child":
            from .playlist_reference_conditions import assertion
            assertions.append(assertion(condition, read=read, after_write=after_write))
            continue
        source_metadata = condition.get("source_class_metadata")
        if source_metadata is not None:
            expected_class = source_metadata["class"]
            types = [row for row in _read_object_type_catalog(read) if row.class_id == expected_class["classId"]]
            info = _read_property_info(read, class_id=expected_class["classId"], name=source_metadata["field"])
            valid = (source_metadata["version"] == condition.get("version")
                and expected_class["name"] == "RTPC" and source_metadata["field"] == "ControlInput"
                and len(types) == 1 and types[0].as_dict(include_raw=True) == expected_class
                and _native_snapshot_equal(info.as_dict(), source_metadata["normalized"])
                and _native_snapshot_equal(dict(info.raw), source_metadata["native"]))
            assertions.append({"name": "prospective RTPC ControlInput class and full metadata remain bound",
                "passed": valid, "evidence": {"expected": source_metadata,
                    "actual_class": [row.as_dict(include_raw=True) for row in types],
                    "actual_metadata": info.as_dict(), "actual_native_metadata": dict(info.raw)}})
        if condition.get("kind") == "prospective_reference_metadata":
            continue
        if condition.get("kind") == "planned_reference_parent":
            valid = all(_native_snapshot_equal(_read_property_info(read, class_id=condition["class_id"], name=name).as_dict(), expected["normalized"])
                for name, expected in condition["metadata"].items())
            assertions.append({"name": "planned reference parent metadata remains bound", "passed": valid,
                "evidence": {"actual_parent_verification": "deferred_to_independent_graph_GUIDs"}})
            continue
        if condition.get("kind") == "prospective_reference_parent":
            target = condition["target_id"]
            options = {"return": ["id", "parent"]}
            rows = _rows(read(OBJECT_GET_URI, {"from": {"id": [target]}}, options))
            valid = (len(rows) == 1 and _same_identity(rows[0].get("id"), target)
                     and _same_identity(_reference_identity(rows[0].get("parent")), condition["parent_id"]))
            for name, expected in condition["metadata"].items():
                info = _read_property_info(read, class_id=condition["class_id"], name=name)
                valid = (valid and _native_snapshot_equal(info.as_dict(), expected["normalized"])
                         and _native_snapshot_equal(dict(info.raw), expected["native"]))
            assertions.append({"name": f"new reference {condition['reference']} retains its declared {condition['parent_reference']} parent",
                "passed": valid, "evidence": {"target_id": target, "required_parent_id": condition["parent_id"], "rows": rows}})
            continue
        if condition.get("kind") == "shared_target":
            facts = _read_shared_reference_target(condition["target_id"], read=read,
                platform=condition.get("platform"), version=condition["version"], require_match=False)
            assertions.append({"name": f"reference {condition['reference']} retains native ShareSet classification",
                "passed": _native_snapshot_equal(facts, condition["classification"]),
                "evidence": {"target_id": condition["target_id"], "expected": condition["classification"], "actual": facts}})
            continue
        if condition.get("kind") == "target_classifier":
            facts = _read_reference_target_classifiers(condition["target_id"], condition["classifiers"],
                read=read, platform=condition.get("platform"))
            assertions.append({"name": f"reference {condition['reference']} retains native target classification",
                "passed": _native_snapshot_equal(facts, condition["classifiers"]),
                "evidence": {"target_id": condition["target_id"], "expected": condition["classifiers"], "actual": facts}})
            continue
        source, target, name = condition["source_id"], condition["target_id"], condition["parent_reference"]
        options = {"return": ["id", "parent", name]}
        if condition.get("platform") is not None:
            options["platform"] = condition["platform"]
        identities = [source] if _same_identity(source, target) else [source, target]
        rows = _rows(read(OBJECT_GET_URI, {"from": {"id": identities}}, options))
        owners = [row for row in rows if _same_identity(row.get("id"), source)]
        targets = [row for row in rows if _same_identity(row.get("id"), target)]
        expected = condition["parent_id"] if after_write else condition["before_parent_id"]
        actual = None
        valid = len(rows) == len(identities) and len(owners) == len(targets) == 1 and _has_field(owners[0], name)
        if valid:
            value = _field_value(owners[0], name)
            actual = None if _reference_value_is_null(value) else _reference_identity(value)
            valid = ((actual is None and expected is None) or _same_identity(actual, expected)) and _same_identity(
                _reference_identity(targets[0].get("parent")), condition["parent_id"])
        info = _read_property_info(read, object_id=source, name=name)
        valid = valid and _native_snapshot_equal(info.as_dict(), condition["controller_metadata"]) and _native_snapshot_equal(
            dict(info.raw), condition["controller_native_metadata"])
        assertions.append({"name": f"reference {condition['reference']} retains exact {name} parent scope", "passed": valid,
            "evidence": {"expected_source_reference": expected, "actual_source_reference": actual,
                "required_parent_id": condition["parent_id"], "rows": rows}})
    return assertions


def _require_reference_clear_allowed(
    metadata: PropertyInfoMetadataRecord,
) -> None:
    """Reject an explicit clear when live metadata proves the reference non-null."""

    restrictions = metadata.restriction.get("restrictions")
    if restrictions is None:
        return
    if not isinstance(restrictions, list):
        raise OperationContractError(
            "INVALID_METADATA",
            "Reference restriction metadata must be an array when present.",
            details={
                "reference": metadata.name,
                "restriction": dict(metadata.restriction),
            },
        )
    if "notNull" in restrictions:
        raise OperationContractError("REFERENCE_NOT_CLEARABLE",
            "Live getPropertyInfo metadata marks this reference as non-null.",
            details={"reference": metadata.name, "restriction": dict(metadata.restriction)})
    for item in restrictions:
        if isinstance(item, str):
            if item == "notNull":
                raise OperationContractError(
                    "REFERENCE_NOT_CLEARABLE",
                    "Live getPropertyInfo metadata marks this reference as non-null.",
                    details={
                        "reference": metadata.name,
                        "restriction": dict(metadata.restriction),
                    },
                )
            if item == "playable":
                # A target classifier is unnecessary when no target remains.
                continue
            if item == "mustChildOf":
                raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY",
                    "The native mustChildOf flag has no proven clear-operation semantics.",
                    details={"reference": metadata.name, "restriction": dict(metadata.restriction)})
            raise OperationContractError(
                "INVALID_METADATA",
                "Reference restriction metadata contains an unknown string flag.",
                details={
                    "reference": metadata.name,
                    "restriction": dict(metadata.restriction),
                    "flag": item,
                },
            )
        if not isinstance(item, Mapping):
            raise OperationContractError(
                "INVALID_METADATA",
                "Reference restriction entries must be objects or supported string flags.",
                details={
                    "reference": metadata.name,
                    "restriction": dict(metadata.restriction),
                },
            )
