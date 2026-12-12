"""Shared RTPC rows, curves and owned control inputs for graph and standalone edits."""

from __future__ import annotations

import re
from typing import Any, Mapping

from .builders.identity import OBJECT_GET_URI, ObjectIdentity, ResolvedObject
from .builders.metadata import (
    GET_PROPERTY_AND_REFERENCE_NAMES_URI,
    parse_property_and_reference_names_result,
)
from .canonical import canonical_sha256
from .metadata_restrictions import condition_values_equal, reference_type_token
from .operation_contracts import OperationContractError, ReadCall
from .operation_field_metadata import (
    _is_finite_waapi_number,
    _read_property_info,
    _read_property_info_cached,
    _require_object_property_value,
    _require_object_reference_metadata,
)
from .operation_field_values import _has_field, _native_snapshot_equal
from .operation_graph_arguments import _OBJECT_PROPERTY_ARGUMENT_SCHEMA
from .operation_identity import _resolve_identity, IDENTITY_ARGUMENT_SCHEMA, IDENTITY_RETURN_FIELDS
from .operation_object import ObjectOperationContractError
from .operation_object_reads import (
    _dedupe_fields,
    _object_class_matches,
    _PLUGIN_GUID,
    _prove_omitted_object_list_empty,
    _read_object_id_rows,
    _read_object_type_catalog,
    _resolve_object_type,
    _valid_object_id,
)
from .operation_readbacks import (
    field_value as _field_value,
    identity_key as _identity_key,
    object_rows as _rows,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)
from .operation_reference_targets import _read_shared_reference_target
from .owned_control_inputs import (
    CONTROL_INPUT_CLASSES,
    CONTROL_INPUT_VERSIONS,
    OwnedControlInputDescriptor,
)


RTPC_SNAPSHOT_FIELDS = (
    "id",
    "name",
    "type",
    "path",
    "notes",
    "@PropertyName",
    "@ControlInput",
    "@Curve",
)
RTPC_MAX_LIST_ROWS = 128
RTPC_CONTROL_INPUT_TYPE_TOKENS = frozenset(
    {
        "gameparameter",
        "modulatorlfo",
        "modulatorenvelope",
        "modulatortime",
        "midiparameter",
    }
)
_RTPC_POINT_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["x", "y", "shape"],
    "additionalProperties": False,
    "properties": {
        "x": {"type": "number"},
        "y": {"type": "number"},
        "shape": {
            "type": "string",
            "enum": [
                "Constant",
                "Linear",
                "Log3",
                "Log2",
                "Log1",
                "InvertedSCurve",
                "SCurve",
                "Exp1",
                "Exp2",
                "Exp3",
            ],
        },
    },
}
_RTPC_CONTROL_INPUT_ARGUMENT_SCHEMA = {"oneOf": [IDENTITY_ARGUMENT_SCHEMA,
    {"type": "object", "required": ["new_control_input"], "additionalProperties": False,
     "properties": {"new_control_input": {"type": "object", "required": ["type", "name", "properties"],
        "additionalProperties": False, "properties": {
            "type": {"type": "string", "enum": sorted(CONTROL_INPUT_CLASSES)},
            "name": {"type": "string", "minLength": 1, "maxLength": 255},
            "notes": {"type": "string", "maxLength": 65536},
            "platform": {"type": "string", "minLength": 1, "maxLength": 128},
            "properties": {"type": "array", "maxItems": 32, "items": _OBJECT_PROPERTY_ARGUMENT_SCHEMA}}}}}]}


def _require_owned_control_input_reference(reference, input_type):
    _require_object_reference_metadata(reference)
    from .metadata_restrictions import reference_allowed_types
    allowed = reference_allowed_types(reference.restriction)
    input_token = reference_type_token(input_type)
    if allowed and input_token not in {reference_type_token(value) for value in allowed}:
        raise OperationContractError("INVALID_CONTROL_INPUT_TYPE", "Live ControlInput metadata does not permit the requested type.")
    for row in reference.restriction.get("restrictions", []):
        if row == "notNull":
            continue
        if not isinstance(row, Mapping) or "type" not in row or set(row) - {"type", "sharedOnlyTypes"}:
            raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "Owned ControlInput has an unproved live reference classifier.")
        types = row["type"]
        if not isinstance(types, list) or not all(isinstance(value, str) and value for value in types):
            raise OperationContractError("INVALID_METADATA", "Reference type restriction must be a string array.")
        shared = row.get("sharedOnlyTypes", [])
        if (not isinstance(shared, list) or any(not isinstance(value, str) or not value for value in shared)
                or {reference_type_token(value) for value in shared} - {reference_type_token(value) for value in types}):
            raise OperationContractError("INVALID_METADATA", "Shared-only reference types must be non-empty strings within the allowed type array.")
        if input_token in {reference_type_token(value) for value in shared}:
            raise OperationContractError("INVALID_CONTROL_INPUT_TYPE", "This live target type requires a shared reference.")


def _prepare_owned_control_input(descriptor, *, version, read, inherited_platform=None, curve_points=None, curve_context="new_rtpc"):
    """Seal the exact new class, reference allowance and prospective fields."""
    from .new_object_defaults import class_default_evidence, NewObjectDefaultError
    if version not in CONTROL_INPUT_VERSIONS or not isinstance(descriptor, OwnedControlInputDescriptor):
        raise OperationContractError("CONTROL_INPUT_CONSTRUCTION_VERSION_BOUNDARY", "This property-bound owned ControlInput constructor was introduced in 2022.1.")
    if descriptor.platform is None and descriptor.properties and inherited_platform is not None:
        raise OperationContractError("OWNED_CONTROL_INPUT_PLATFORM_ASSIGNMENTS_UNRESOLVED",
            "Generic new-input Field Handles cannot inherit an explicit graph platform. Create and verify the input with one scope, then bind its exact GUID in a new object.setProperty Draft for separately previewed platform assignments.",
            details={"tracking_issue": 180, "inherited_platform": inherited_platform})
    from .owned_control_inputs import constructor_authority
    try:
        source_authority = constructor_authority(version)
    except (ValueError, KeyError, TypeError, OSError, StopIteration) as exc:
        raise OperationContractError("OWNED_CONTROL_INPUT_SOURCE_INVALID", "Packaged constructor authority is unavailable or changed.") from exc
    catalog = _read_object_type_catalog(read)
    info = _resolve_object_type(descriptor.type, catalog=catalog)
    rtpc = _resolve_object_type("RTPC", catalog=catalog)
    if info.class_id != CONTROL_INPUT_CLASSES[descriptor.type] or rtpc.class_id != 1441808:
        raise OperationContractError("INVALID_CONTROL_INPUT_TYPE", "Live classes differ from the version-proven owned ControlInput classes.")
    reference = _read_property_info(read, class_id=rtpc.class_id, name="ControlInput")
    _require_owned_control_input_reference(reference, descriptor.type)
    fields = [_read_property_info(read, class_id=info.class_id, name=name) for name, _ in descriptor.properties]
    for field, (_, value) in zip(fields, descriptor.properties):
        _require_object_property_value(field, value)
    time_axis = None
    if descriptor.type == "ModulatorTime":
        duration_field = next((field for field in fields if field.name == "TimeModDuration"), None)
        if duration_field is None:
            duration_field = _read_property_info(read, class_id=info.class_id, name="TimeModDuration")
            fields.append(duration_field)
        supplied = dict(descriptor.properties)
        explicit = "TimeModDuration" in supplied
        duration = supplied.get("TimeModDuration", duration_field.default)
        repair = {"discover_field": {"subcommand": "draft-discover-fields", "type_handle": "<selected ModulatorTime Type Handle>", "meaning": "Duration"},
            "declare": {"subcommand": "draft-declare-field-change" if curve_context == "replacement_preservation" else "draft-declare-rtpc",
                "option": "--new-control-input-field-value", "arguments": ["<returned Duration Field Handle>", "<explicit duration in seconds within its live restriction>"]}}
        if (duration_field.name != "TimeModDuration" or (duration_field.type or "").casefold() != "real64"
                or not explicit and "default" not in duration_field.raw
                or not _is_finite_waapi_number(duration) or duration <= 0):
            raise OperationContractError("CONTROL_INPUT_TIME_DURATION_REQUIRED", "Discover the Duration class Field Handle and declare its explicit value in seconds; no usable typed class default is proved.",
                details={"repair": repair, "tracking_issue": 180, "mutation_dispatched": False})
        try:
            _require_object_property_value(duration_field, duration)
        except OperationContractError as exc:
            raise OperationContractError("CONTROL_INPUT_TIME_DURATION_REQUIRED", "The effective Duration does not satisfy fresh class metadata; declare an explicit Duration Field Handle value.",
                details={"repair": repair, "tracking_issue": 180, "mutation_dispatched": False}) from exc
        if not isinstance(curve_points, (list, tuple)) or not curve_points:
            raise OperationContractError("INVALID_READBACK", "Time-axis admission requires the exact declared or preserved Curve points.")
        if any(not isinstance(point, Mapping) or not _is_finite_waapi_number(point.get("x")) for point in curve_points):
            raise OperationContractError("INVALID_READBACK", "Time-axis admission requires Curve point objects with finite numeric X coordinates.")
        outside = [index for index, point in enumerate(curve_points) if not 0 <= point["x"] <= duration]
        if outside:
            if curve_context == "replacement_preservation":
                repair["preservation"] = "This replacement changes only ControlInput and cannot rewrite its existing Curve. Choose an explicit Duration Field Handle value that contains every existing X within its live restriction, if one exists; otherwise retain this input. A separate object.setRTPC draft-declare-rtpc can add a new RTPC with explicitly chosen Time points while preserving the old RTPC."
            raise OperationContractError("CONTROL_INPUT_TIME_AXIS_OUT_OF_RANGE", "Interim Time intent-preservation policy requires explicit Curve X coordinates in seconds within effective Duration; points and Duration are never normalized.",
                details={"x_range_seconds": [0, duration], "effective_duration_source": "explicit" if explicit else "class_default",
                    "offending_point_indices": outside, "curve_context": curve_context, "repair": repair,
                    "tracking_issue": 180, "native_domain_complete": False, "mutation_dispatched": False})
        time_axis = {"unit": "seconds", "x_range_seconds": [0, duration], "effective_duration": duration,
            "effective_duration_source": "explicit" if explicit else "class_default", "curve_context": curve_context,
            "platform": descriptor.platform, "points": [dict(point) for point in curve_points],
            "authority": source_authority["time_axis"], "native_domain_complete": False, "tracking_issue": 180}
    try:
        defaults = class_default_evidence(infos=fields, scope={"classId": info.class_id}, read_call=read,
            supplied_values=dict(descriptor.properties), validate_scalar=_require_object_property_value, version=version)
        reference_defaults = class_default_evidence(infos=[reference], scope={"classId": rtpc.class_id}, read_call=read,
            supplied_references={"ControlInput": True}, validate_scalar=_require_object_property_value, version=version)
    except NewObjectDefaultError as exc:
        raise OperationContractError(exc.error_code, str(exc), details=exc.details) from exc
    properties = {**dict(descriptor.properties), **defaults["derived_properties"]}
    if time_axis is not None:
        properties["TimeModDuration"] = time_axis["effective_duration"]
    return {"type": info.name, "class_id": info.class_id, "name": descriptor.name,
        "constructor_authority": source_authority,
        "platform": descriptor.platform,
        "notes": descriptor.notes, "properties": properties, **({"time_axis": time_axis} if time_axis is not None else {}),
        "native": descriptor.native(defaults["derived_properties"]),
        "metadata_guards": [{"class_metadata": info.as_dict(), "new_object_default_evidence": [defaults]},
            {"class_metadata": rtpc.as_dict(), "new_object_default_evidence": [reference_defaults]}]}


def _observe_owned_reference_result(owner_id, field, *, read, readbacks):
    args, options = {"from": {"id": [owner_id]}}, {"return": ["id", field]}
    result = read(OBJECT_GET_URI, args, options)
    rows = _rows(result)
    readbacks.append({"role": "owned-reference-association", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": result})
    identity = _reference_identity(_field_value(rows[0], field)) if len(rows) == 1 and _same_identity(rows[0].get("id"), owner_id) else None
    if not _valid_object_id(identity):
        raise ObjectOperationContractError("INVALID_READBACK", "The owned reference must expose one canonical target GUID")
    args, options = {"from": {"id": [identity]}}, {"return": ["id", "name"]}
    result = read(OBJECT_GET_URI, args, options)
    rows = _rows(result)
    readbacks.append({"role": "owned-reference-result", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": result})
    if len(rows) != 1 or not _same_identity(rows[0].get("id"), identity) or not isinstance(rows[0].get("name"), str):
        raise ObjectOperationContractError("INVALID_READBACK", "The owned target must independently resolve once")
    return identity, rows[0]["name"]


def _prepare_owned_control_replacement(target, descriptor, *, target_spec, version, read):
    """An existing RTPC changes one owned reference; its list/Curve stay fixed."""
    before = _read_object_id_rows(target.object, fields=(*RTPC_SNAPSHOT_FIELDS, "classId", "owner"), read=read)
    if len(before) != 1 or not _same_identity(before[0].get("id"), target.object):
        raise OperationContractError("INVALID_READBACK", "Existing RTPC replacement needs one exact complete RTPC row.")
    row = before[0]
    owner_id = _reference_identity(row.get("owner"))
    old_id = _reference_identity(_field_value(row, "ControlInput"))
    if not _valid_object_id(owner_id) or not _valid_object_id(old_id):
        raise OperationContractError("OWNED_CONTROL_INPUT_REPLACEMENT_UNPROVEN", "The existing RTPC must have observed canonical owner/input identities.", details={"tracking_issue": 180})
    old_rows = _read_object_id_rows(old_id, fields=(*IDENTITY_RETURN_FIELDS, "classId", "owner"), read=read)
    if len(old_rows) != 1 or not _same_identity(old_rows[0].get("id"), old_id):
        raise OperationContractError("INVALID_READBACK", "Previous ControlInput must resolve once by its exact GUID.")
    old_owner = _reference_identity(old_rows[0].get("owner"))
    old_owned = _valid_object_id(old_owner)
    if old_owned:
        if (old_rows[0].get("type") not in CONTROL_INPUT_CLASSES
                or not _object_class_matches(old_rows[0].get("classId"), CONTROL_INPUT_CLASSES.get(old_rows[0].get("type")))
                or not _same_identity(old_owner, target.object)
                or _valid_object_id(_reference_identity(old_rows[0].get("parent")))):
            raise OperationContractError("INVALID_READBACK", "Previous custom ControlInput must expose its exact Modulator class and selected RTPC owner.")
    else:
        shared = _read_shared_reference_target(old_id, read=read, platform=None, version=version, require_match=False)
        if shared["owner_absent"] is not True or not _valid_object_id(shared["parent_id"]):
            raise OperationContractError("INVALID_READBACK", "Previous shared ControlInput must expose an independent parent and native absence of an owner.")
    baseline = _read_graph_rtpc_rows(owner_id, version=version, class_id=1441808, read=read)
    if sum(_same_identity(member["id"], target.object) for member in baseline) != 1:
        raise OperationContractError("INVALID_READBACK", "The selected RTPC must occur exactly once in its complete owning list.")
    curve = _field_value(row, "Curve")
    proof = _prepare_owned_control_input(descriptor.target, version=version, read=read, inherited_platform=target_spec.get("platform"),
        curve_points=curve.get("points") if isinstance(curve, Mapping) else None, curve_context="replacement_preservation")
    proof.update(baseline_rows=baseline, old_control_input=old_id, owner_id=owner_id,
        old_input_disposition="remove_previous_owned_ControlInput" if old_owned else "preserve_previous_shared_ControlInput",
        lifetime_evidence_scope="required_verification_postcondition;_shared_displacement_observation_is_not_custom_target_equivalence")
    path = target_spec["request_path"] + ".owned_control_input"
    spec = {"request_path": path, "parent_request_path": target_spec["request_path"],
        "existing_target": False, "requested_name": proof["name"], "requested_type": proof["type"],
        "canonical_type": proof["type"], "class_id": proof["class_id"],
        **proof["metadata_guards"][0], "notes_supplied": proof["notes"] is not None,
        "requested_notes": proof["notes"], "properties": [{"name": name, "value": value} for name, value in proof["properties"].items()],
        "platform": proof["platform"],
        "references": [], "collection": "ControlInput", "owned_reference": True}
    snapshots = []
    for member in baseline:
        fields = list(RTPC_SNAPSHOT_FIELDS) + ["classId", "owner"]
        if _same_identity(member["id"], target.object):
            fields = [field for field in fields if field.lstrip("@") != "ControlInput"]
        expected = {field: member[field] for field in fields if field in member}
        snapshots.append({"object_id": member["id"], "fields": fields, "rows": [expected], "preserve_after_write": True,
            **({"reference_derived_display_path": "RTPC_ControlInput"} if _same_identity(member["id"], target.object) else {})})
    curve_id = _reference_identity(curve)
    curve_fields = [*IDENTITY_RETURN_FIELDS, "classId", "owner", "points"]
    curve_rows = _read_object_id_rows(curve_id, fields=curve_fields, read=read)
    if (len(curve_rows) != 1 or not _same_identity(curve_rows[0].get("id"), curve_id)
            or curve_rows[0].get("type") != "Curve" or not _object_class_matches(curve_rows[0].get("classId"), 917520)
            or not _same_identity(_reference_identity(curve_rows[0].get("owner")), target.object)
            or not _native_snapshot_equal(curve_rows[0].get("points"), curve.get("points"))):
        raise OperationContractError("INVALID_READBACK", "Preserved Curve must retain its exact GUID/class/RTPC owner and points.")
    snapshots.append({"object_id": curve_id, "fields": curve_fields, "rows": curve_rows, "preserve_after_write": True,
        "reference_derived_display_path": "RTPC_ControlInput_Curve"})
    membership_fields = [*IDENTITY_RETURN_FIELDS, "classId", "@RTPC"]
    membership = _read_object_id_rows(owner_id, fields=membership_fields, read=read)
    if len(membership) != 1 or not _same_identity(membership[0].get("id"), owner_id):
        raise OperationContractError("INVALID_READBACK", "RTPC owner membership must independently resolve once.")
    snapshots.append({"object_id": owner_id, "fields": membership_fields, "rows": membership, "preserve_after_write": True})
    # Every old input is sealed for execution drift. Only an independent shared
    # target is preserved after writing; a previous custom must be absent then.
    from .builders.query import MAX_STRUCTURED_RETURN_FIELDS
    names = parse_property_and_reference_names_result(read(GET_PROPERTY_AND_REFERENCE_NAMES_URI, {"object": old_id}, {}))
    base = _dedupe_fields([*IDENTITY_RETURN_FIELDS, "classId", "owner"])
    tokens = _dedupe_fields(["@" + field.name for field in names])
    page_size = MAX_STRUCTURED_RETURN_FIELDS - len(base)
    for offset in range(0, max(1, len(tokens)), page_size):
        fields = [*base, *tokens[offset:offset + page_size]]
        rows = _read_object_id_rows(old_id, fields=fields, read=read)
        if len(rows) != 1 or not _same_identity(rows[0].get("id"), old_id):
            raise OperationContractError("INVALID_READBACK", "The previous ControlInput must independently resolve once.")
        snapshots.append({"object_id": old_id, "fields": fields, "rows": rows, "preserve_after_write": not old_owned})
    return proof, spec, snapshots


def _rtpc_baseline_identities(rows):
    values = []
    for row in rows:
        values.extend((row.get("id"), _reference_identity(_field_value(row, "ControlInput")),
            _reference_identity(_field_value(row, "Curve"))))
    return {_identity_key(value) for value in values if _valid_object_id(value)}


def _owned_control_input_assertions(proof, *, rtpc_id, control_id, read, owner_id=None, baseline_ids=()):
    """Independently certify the exact new owned result; shared by callers."""
    fields = ["id", "name", "type", "classId", "owner", "notes", *proof["properties"]]
    args, options = {"from": {"id": [control_id]}}, {"return": fields}
    if proof.get("platform") is not None:
        options["platform"] = proof["platform"]
    result = read(OBJECT_GET_URI, args, options)
    rows = _rows(result)
    exact = len(rows) == 1 and _same_identity(rows[0].get("id"), control_id)
    row = rows[0] if exact else {}
    assertions = [{"name": "new ControlInput identity is absent from the complete owning baseline",
        "passed": _identity_key(control_id) not in baseline_ids, "evidence": {"id": control_id, "baseline_ids": sorted(baseline_ids)}},
        {"name": "new ControlInput has its exact requested class and RTPC owner", "passed": bool(exact
        and row.get("type") == proof["type"] and _object_class_matches(row.get("classId"), proof["class_id"])
        and row.get("name") == proof["name"] and _same_identity(_reference_identity(row.get("owner")), rtpc_id)), "evidence": rows}]
    for name, value in proof["properties"].items():
        assertions.append({"name": f"new ControlInput {name} matches", "passed": bool(exact and _has_field(row, name)
            and condition_values_equal(_field_value(row, name), value)), "evidence": {"expected": value, "actual": _field_value(row, name)}})
    if proof["notes"] is not None:
        assertions.append({"name": "new ControlInput notes match", "passed": bool(exact and row.get("notes") == proof["notes"]), "evidence": rows})
    readbacks = [{"role": "new-owned-control-input", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": result}]
    if owner_id is not None:
        args, options = {"from": {"id": [rtpc_id]}}, {"return": ["id", "name", "type", "classId", "owner"]}
        result = read(OBJECT_GET_URI, args, options)
        rows = _rows(result)
        assertions.append({"name": "new RTPC retains the exact native class and selected owner", "passed": bool(len(rows) == 1
            and _same_identity(rows[0].get("id"), rtpc_id) and rows[0].get("name") == ""
            and rows[0].get("type") == "RTPC" and _object_class_matches(rows[0].get("classId"), 1441808)
            and _same_identity(_reference_identity(rows[0].get("owner")), owner_id)), "evidence": rows})
        readbacks.append({"role": "new-owned-control-rtpc", "uri": OBJECT_GET_URI, "args": args, "options": options, "result": result})
    return assertions, readbacks


def _require_rtpc_property_count(property_name, rtpc_support, count):
    if isinstance(rtpc_support, str) and rtpc_support.casefold() == "exclusive" and count > 1:
        raise OperationContractError("RTPC_EXCLUSIVE_CONFLICT",
            "Exclusive RTPC support permits only one curve per property, regardless of ControlInput; an append cannot replace an unrequested old pair.",
            details={"property": property_name, "rtpc_support": rtpc_support, "expected_count": count, "limit": 1})


def _match_rtpc_pair(rows, property_name, control_id, *, mode, rtpc_support=None):
    """The pair, rather than the empty native name, defines RTPC identity."""
    matches = [row for row in rows if _field_value(row, "PropertyName") == property_name
        and _same_identity(_reference_identity(_field_value(row, "ControlInput")), control_id)]
    if len(matches) > 1:
        raise OperationContractError("AMBIGUOUS_RTPC", "More than one RTPC matches the requested property and ControlInput.",
            details={"property": property_name, "control_input": control_id, "matches": matches})
    if mode == "add" and matches:
        raise OperationContractError("TARGET_EXISTS", "RTPC add requires the property/ControlInput pair to be absent.",
            details={"property": property_name, "control_input": control_id})
    existing_property_count = sum(isinstance(_field_value(row, "PropertyName"), str)
        and _field_value(row, "PropertyName").casefold() == property_name.casefold() for row in rows)
    _require_rtpc_property_count(property_name, rtpc_support, existing_property_count + (not matches))
    return matches


def _read_graph_rtpc_rows(owner_id, *, version, class_id, read, snapshot_cache=None):
    key = (_identity_key(owner_id), version, class_id)
    if snapshot_cache is not None and key in snapshot_cache:
        return snapshot_cache[key]
    rows, _ = _read_rtpc_rows_with_evidence(owner_id, version=version, read=read)
    complete = []
    for row in rows:
        observed = _read_object_id_rows(row["id"], fields=(*RTPC_SNAPSHOT_FIELDS, "classId", "owner"), read=read)
        if (len(observed) != 1 or any(observed[0].get(key) != value for key, value in row.items())
                or type(observed[0].get("classId")) is not int or observed[0]["classId"] != class_id
                or observed[0].get("name") != ""
                or not _same_identity(_reference_identity(observed[0].get("owner")), owner_id)):
            raise OperationContractError("INVALID_READBACK", "Every RTPC must retain its exact complete pair/class/owner observation.")
        complete.append(observed[0])
    if snapshot_cache is not None:
        snapshot_cache[key] = complete
    return complete


def _rtpc_pair_key(spec):
    control_ref = next(ref for ref in spec["references"] if ref["name"] == "ControlInput")
    input_key = ("new", control_ref["target_request_path"]) if spec.get("owned_control_input") else _identity_key(control_ref["target_id"])
    return (spec["rtpc_binding"]["property"].casefold(), input_key)


def _owned_rtpc_outcome_signature(spec):
    """Observable requested outcome, independent of temporary occurrence IDs."""
    proof = spec["owned_control_input"]
    return canonical_sha256({"property": spec["rtpc_binding"]["property"],
        "platform": spec.get("platform"),
        "input": {key: proof.get(key) for key in ("type", "class_id", "name", "notes", "platform", "properties")},
        "rtpc_notes": {"supplied": spec.get("notes_supplied"), "value": spec.get("requested_notes")},
        "curve": next(ref["curve"] for ref in spec["references"] if ref["name"] == "Curve")})


def _validate_graph_rtpc_capacity(specs, *, version):
    """Admit the combined owner outcome, including aliases of an existing owner."""
    by_path = {spec["request_path"]: spec for spec in specs}
    owners = {}
    for spec in specs:
        if not spec.get("rtpc_binding"):
            continue
        guard = spec.get("rtpc_list_guard")
        parent = by_path.get(spec.get("parent_request_path"), {})
        owner = (("existing", _identity_key(guard["owner_id"])) if guard is not None else
            ("planned", spec.get("parent_request_path")))
        group = owners.setdefault(owner, {"before": guard["before"] if guard else [],
            "class_id": spec["class_id"], "version": version, "modes": set(), "pairs": set(), "new": 0,
            "properties": {}, "owned_outcomes": {}})
        if group["class_id"] != spec["class_id"] or (guard and group["before"] != guard["before"]):
            raise OperationContractError("INVALID_READBACK", "One RTPC owner needs one exact class and complete pre-state.")
        mode = spec.get("list_mode", parent.get("list_mode", "append"))
        group["modes"].add(mode)
        pair = _rtpc_pair_key(spec)
        if pair in group["pairs"]:
            raise OperationContractError("DUPLICATE_RTPC_PAIR", "One owner may request each exact RTPC pair once across the graph.")
        group["pairs"].add(pair)
        if spec.get("owned_control_input"):
            group["owned_outcomes"].setdefault(_owned_rtpc_outcome_signature(spec), []).append(spec["request_path"])
        is_new = spec.get("preexisting_id") is None
        group["new"] += is_new
        support = spec["rtpc_property_guard"]["metadata"]["supports"].get("rtpc")
        property_group = group["properties"].setdefault(pair[0], {"support": support, "requested": 0, "new": 0})
        if property_group["support"] != support:
            raise OperationContractError("INVALID_READBACK", "One RTPC property needs one unchanged support mode.")
        property_group["requested"] += 1
        property_group["new"] += is_new
    for owner, group in owners.items():
        for paths in group["owned_outcomes"].values():
            if len(paths) > 1 and any(ref.get("target_request_path") in paths
                    for node in specs for ref in node.get("references", [])):
                raise OperationContractError("OWNED_RTPC_ASSOCIATION_DISTINGUISHED_UNPROVEN",
                    "Equivalent owned RTPC outcomes cannot be externally distinguished without a proved association.",
                    details={"tracking_issue": 180, "paths": paths})
        if len(group["modes"]) != 1:
            raise OperationContractError("OBJECT_SET_LIST_BEHAVIOR_CONFLICT", "One actual RTPC owner cannot mix list modes.")
        for property_name, property_group in group["properties"].items():
            before_count = sum(isinstance(_field_value(row, "PropertyName"), str)
                and _field_value(row, "PropertyName").casefold() == property_name for row in group["before"])
            count = (property_group["requested"] if group["modes"] == {"replaceAll"} else
                before_count + property_group["new"])
            _require_rtpc_property_count(property_name, property_group["support"], count)
        count = (len(group["pairs"]) if group["modes"] == {"replaceAll"} else
            len(group["before"]) + group["new"])
        if count > RTPC_MAX_LIST_ROWS:
            raise OperationContractError("RTPC_LIST_LIMIT_EXCEEDED", "The combined requested RTPC list exceeds the complete-list limit.",
                details={"owner": list(owner), "before_count": len(group["before"]), "requested_new_count": group["new"],
                    "expected_count": count, "limit": RTPC_MAX_LIST_ROWS})


def _resolve_graph_rtpc_target(node, spec, specs, *, root_parent, version, read, identity_cache, property_info_cache, snapshot_cache, replace_all=False, platform=None):
    parent = next((item for item in specs if item["request_path"] == node.parent_request_path), None)
    if parent is not None:
        owner_id = parent.get("preexisting_id")
        owner_class = parent["class_id"]
    elif root_parent is not None:
        owner_id, owner_class = root_parent.object, None
    else:
        raise OperationContractError("INVALID_PREVIEW", "RTPC requires one closed owner occurrence.")
    scope = {"object_id": owner_id} if owner_id is not None else {"class_id": owner_class}
    info = _read_property_info_cached(read, cache=property_info_cache, **scope, name=node.rtpc.property)
    support = info.supports.get("rtpc")
    if not isinstance(support, str) or support.casefold() == "none":
        raise OperationContractError("RTPC_UNSUPPORTED", "Live property metadata does not support an RTPC for this field.")
    spec["rtpc_property_guard"] = {**scope, "property": node.rtpc.property, "metadata": info.as_dict()}
    owned = isinstance(node.rtpc.control_input, OwnedControlInputDescriptor)
    if owned:
        inherited_platform = parent.get("platform", platform) if parent is not None else platform
        spec["owned_control_input"] = _prepare_owned_control_input(node.rtpc.control_input, version=version, read=read,
            inherited_platform=inherited_platform, curve_points=[point.as_dict() for point in node.rtpc.points])
    control = None if owned else _resolve_identity(node.rtpc.control_input.as_dict(), role=node.request_path + ".control_input", read=read, identity_cache=identity_cache)
    if control is not None and not _is_rtpc_control_input(control.row.get("type")):
        raise OperationContractError("INVALID_CONTROL_INPUT_TYPE", "RTPC ControlInput must have a supported actual type.")
    if owner_id is None:
        return None
    before = _read_graph_rtpc_rows(owner_id, version=version, class_id=spec["class_id"], read=read, snapshot_cache=snapshot_cache)
    spec["rtpc_list_guard"] = {"owner_id": owner_id, "version": version, "class_id": spec["class_id"], "before": before}
    if owned:
        _require_rtpc_property_count(node.rtpc.property, support, 1 + (0 if replace_all else sum(
            _field_value(row, "PropertyName").casefold() == node.rtpc.property.casefold() for row in before)))
        matches = []
    else:
        matches = _match_rtpc_pair([] if replace_all else before, node.rtpc.property, control.object, mode=node.rtpc_mode, rtpc_support=support)
    if not matches:
        if not replace_all and len(before) >= RTPC_MAX_LIST_ROWS:
            raise OperationContractError("RTPC_LIST_LIMIT_EXCEEDED", "Adding an RTPC exceeds the complete-list limit.")
        return None
    spec["rtpc_update"] = True
    row = matches[0]
    return ResolvedObject(identity=ObjectIdentity(id=row["id"]), object=row["id"], resolution="live-exact-rtpc-pair", row=row)


def _read_rtpc_rows_with_evidence(
    object_id: Any,
    *,
    version: str,
    read: ReadCall,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read one complete RTPC list through schema-valid object accessors.

    ``transform.select`` accepts hierarchy relationships, not object-list
    accessors.  Read the owner's ``@RTPC`` accessor first, then resolve the
    returned bounded GUID set in one ordinary ``from.id`` query.
    """

    owner_args = {"from": {"id": [object_id]}}
    owner_options = {"return": ["id", "@RTPC"]}
    owner_result = read(OBJECT_GET_URI, owner_args, owner_options)
    if not isinstance(owner_result, Mapping):
        raise OperationContractError(
            "INVALID_READBACK",
            "The RTPC owner readback must be an object.",
        )
    owner_rows = _rows(owner_result)
    if (
        len(owner_rows) != 1
        or not _same_identity(owner_rows[0].get("id"), object_id)
    ):
        raise OperationContractError(
            "INVALID_READBACK",
            "The RTPC owner must resolve exactly once by canonical ID.",
            details={"object_id": object_id, "rows": owner_rows},
        )
    owner_row = owner_rows[0]
    compatibility_normalization: dict[str, Any] | None = None
    if "@RTPC" not in owner_row:
        if set(owner_row) == {"id"}:
            emptiness_readback = _prove_omitted_object_list_empty(
                object_id, "RTPC", read=read,
            )
            raw_references: Any = []
            compatibility_normalization = {
                "kind": "missing-empty-object-list",
                "version": version,
                "field": "@RTPC",
                "observed_row_keys": ["id"],
                "normalized_value": [],
                "emptiness_readback": emptiness_readback,
            }
        else:
            raise OperationContractError(
                "INVALID_READBACK",
                "The RTPC owner readback must contain an @RTPC array.",
                details={
                    "object_id": object_id,
                    "version": version,
                    "row": owner_row,
                },
            )
    else:
        raw_references = owner_row["@RTPC"]
    if not isinstance(raw_references, list):
        raise OperationContractError(
            "INVALID_READBACK",
            "The RTPC owner readback must contain an @RTPC array.",
            details={
                "object_id": object_id,
                "version": version,
                "row": owner_row,
            },
        )
    if len(raw_references) > RTPC_MAX_LIST_ROWS:
        raise OperationContractError(
            "RTPC_LIST_LIMIT_EXCEEDED",
            "The target RTPC list exceeds the reviewed snapshot limit.",
            details={
                "count": len(raw_references),
                "limit": RTPC_MAX_LIST_ROWS,
            },
        )
    reference_ids: list[Any] = []
    reference_keys: set[str] = set()
    for index, reference in enumerate(raw_references):
        reference_id = (
            reference.get("id")
            if isinstance(reference, Mapping)
            else None
        )
        if (
            not isinstance(reference_id, str)
            or not _PLUGIN_GUID.fullmatch(reference_id)
        ):
            raise OperationContractError(
                "INVALID_READBACK",
                "Every @RTPC list entry must expose a canonical GUID.",
                details={"index": index, "entry": reference},
            )
        key = _identity_key(reference_id)
        if key in reference_keys:
            raise OperationContractError(
                "INVALID_READBACK",
                "The @RTPC list contains a duplicate GUID.",
                details={"index": index, "id": reference_id},
            )
        reference_keys.add(key)
        reference_ids.append(reference_id)

    owner_readback = {
        "role": "object-rtpc-owner",
        "uri": OBJECT_GET_URI,
        "args": owner_args,
        "options": owner_options,
        "result": dict(owner_result),
    }
    if compatibility_normalization is not None:
        owner_readback["compatibility_normalization"] = (
            compatibility_normalization
        )
    readbacks = [owner_readback]
    if not reference_ids:
        return [], readbacks

    entries_args = {"from": {"id": reference_ids}}
    entries_options = {"return": list(RTPC_SNAPSHOT_FIELDS)}
    entries_result = read(OBJECT_GET_URI, entries_args, entries_options)
    if not isinstance(entries_result, Mapping):
        raise OperationContractError(
            "INVALID_READBACK",
            "The RTPC entry readback must be an object.",
        )
    unordered_rows = _rows(entries_result)
    rows_by_id: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(unordered_rows):
        row_id = row.get("id")
        if not isinstance(row_id, str) or not _PLUGIN_GUID.fullmatch(row_id):
            raise OperationContractError(
                "INVALID_READBACK",
                "Every RTPC detail row must expose a canonical GUID.",
                details={"index": index, "row": row},
            )
        key = _identity_key(row_id)
        if key in rows_by_id:
            raise OperationContractError(
                "INVALID_READBACK",
                "The RTPC detail readback contains a duplicate GUID.",
                details={"index": index, "id": row_id},
            )
        rows_by_id[key] = row
    if set(rows_by_id) != reference_keys:
        raise OperationContractError(
            "INVALID_READBACK",
            "The RTPC detail readback does not match the owner's complete @RTPC GUID list.",
            details={
                "owner_ids": reference_ids,
                "detail_ids": [row.get("id") for row in unordered_rows],
            },
        )
    rows = [rows_by_id[_identity_key(reference_id)] for reference_id in reference_ids]
    if not all(
        _valid_object_id(row.get("id"))
        and row.get("type") == "RTPC"
        and isinstance(row.get("@PropertyName"), str)
        and _valid_object_id(_reference_identity(row.get("@ControlInput")))
        and isinstance(row.get("@Curve"), Mapping)
        and isinstance(row["@Curve"].get("points"), list)
        for row in rows
    ):
        raise OperationContractError(
            "INVALID_READBACK",
            "The complete RTPC list snapshot contains an unrecognized row.",
            details={"rows": rows},
        )
    readbacks.append(
        {
            "role": "object-rtpc-entries",
            "uri": OBJECT_GET_URI,
            "args": entries_args,
            "options": entries_options,
            "result": dict(entries_result),
        }
    )
    return rows, readbacks


def _is_rtpc_control_input(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    token = re.sub(r"[^a-z0-9]", "", value.casefold())
    return token in RTPC_CONTROL_INPUT_TYPE_TOKENS
_OBJECT_SET_RTPC_NODE_ARGUMENT_SCHEMA: Mapping[str, Any] = {
    "type": "object", "required": ["rtpc"], "additionalProperties": False,
    "properties": {
        "rtpc": {"type": "object", "required": ["property", "control_input", "points"], "additionalProperties": False, "properties": {
            "property": {"type": "string", "minLength": 1}, "control_input": _RTPC_CONTROL_INPUT_ARGUMENT_SCHEMA,
            "points": {"type": "array", "minItems": 1, "maxItems": 256, "items": _RTPC_POINT_ARGUMENT_SCHEMA},
            "notes": {"type": "string"}}},
        "rtpc_mode": {"type": "string", "enum": ["add", "add_or_replace"], "default": "add_or_replace"},
    },
    "description": "Gateway-owned unnamed RTPC semantic descriptor; valid only inside the source-proven RTPC List in 2022.1–2025.1.",
}
