"""Prove field activation, override and association dependencies."""

from __future__ import annotations

import math
from typing import Any, Mapping

from .builders.identity import OBJECT_GET_URI
from .builders.metadata import PropertyInfoMetadataRecord
from .canonical import canonical_sha256
from .condition_limits import MAX_CONDITION_CONTROLLERS, MAX_CONDITION_PATH_FIELDS
from .metadata_restrictions import (
    condition_values_equal,
    is_master_bus_visibility_dependency,
    is_terminal_override_dependency,
)
from .operation_contracts import OperationContractError, ReadCall
from .operation_field_metadata import (
    _read_property_info,
    _read_property_info_cached,
    _require_object_property_value,
    _require_object_reference_metadata,
    _require_platform_field_enabled,
)
from .operation_field_values import (
    _has_field,
    _REFERENCE_ACTIVATION_FIELD_NAME,
    _reference_value_is_null,
)
from .operation_identity import _resolve_identity
from .operation_object_reads import _PLUGIN_GUID
from .operation_readbacks import (
    field_value as _field_value,
    object_rows as _rows,
    reference_identity as _reference_identity,
    same_identity as _same_identity,
)


_REFERENCE_ACTIVATION_DEPENDENCY_FIELDS = frozenset(
    {"action", "context", "property", "type"}
)


def _prepare_association_parent_condition(*, object_id, property_name, restriction, read, requirements, activation_path, platform=None, context_binding=None):
    """Bind the observed Switch association context to its exact native owner."""
    from .metadata_restrictions import condition_matches
    if object_id is None:
        raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "AssocParent conditions require an existing context GUID.")
    rows = _rows(read(OBJECT_GET_URI, {"from": {"id": [object_id]}},
                      {"return": ["id", "name", "type", "path", "owner"]}))
    if (len(rows) != 1 or not _same_identity(rows[0].get("id"), object_id)
            or (rows[0].get("type") != "ObjectSettingAssociation" and not (context_binding
                and _same_identity(context_binding["context_id"], object_id)))):
        raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "AssocParent needs the observed native association context identity.")
    source = rows[0]
    owner_id = _reference_identity(source.get("owner"))
    if not isinstance(owner_id, str) or _PLUGIN_GUID.fullmatch(owner_id) is None:
        raise OperationContractError("INVALID_READBACK", "Association context must expose its canonical owner GUID.")
    owner = _resolve_identity({"kind": "id", "value": owner_id}, role="association_owner", read=read)
    if owner.row.get("type") != "SwitchContainer":
        raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "Association owner must be the observed SwitchContainer context.")
    info = _read_property_info(read, name=property_name, object_id=owner.object)
    if info.name != property_name:
        raise OperationContractError("INVALID_METADATA", "Association controller metadata names a different field.")
    owner_specs: list[dict[str, Any]] = []
    owner_metadata = {property_name.casefold(): info}
    owner_references: dict[str, Any] = {}
    try:
        _apply_reference_activation_dependencies(
            info, read=read, object_id=owner.object, property_specs=owner_specs,
            property_info_by_name=owner_metadata, derived_properties={},
            request_path="association_owner", related_conditions=requirements, platform=platform,
            reference_requirements=owner_references,
            _activation_path=tuple(f"{object_id}:{name}" for name in activation_path),
        )
    except OperationContractError as exc:
        if exc.error_code != "REFERENCE_ACTIVATION_REQUIRED":
            raise
        raise OperationContractError(exc.error_code, str(exc), details={
            **exc.details, "object_id": object_id, "owner_id": owner.object,
        }) from exc
    values = _rows(read(OBJECT_GET_URI, {"from": {"id": [owner.object]}}, {
        "return": ["id", property_name], **({"platform": platform} if platform is not None else {}),
    }))
    if len(values) != 1 or not _same_identity(values[0].get("id"), owner.object) or not _has_field(values[0], property_name):
        raise OperationContractError("INVALID_READBACK", "Association controller must resolve on its exact owner.")
    value = _field_value(values[0], property_name)
    _require_object_property_value(info, value)
    if not condition_matches(restriction, value):
        choices = restriction.get("values", [])
        raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED", "Separately preview the prerequisite on this exact association owner.", details={
            "object_id": object_id, "owner_id": owner.object, "mutation_dispatched": False,
            "prerequisite_changes": [{"operation": "object.setProperty", "object_id": owner.object,
                "discovery_meaning": property_name, "selection": "live_discovered_Field_Handle",
                "restriction": restriction, **({"required_value": choices[0]["value"]} if len(choices) == 1 else {})}],
        })
    # The owner is a separate authorization boundary. Reuse the condition
    # planner to resolve its closure, then require every planned value to be
    # already present; never add the owner to this mutation.
    owner_values = [(property_name, value)]
    for spec in owner_specs:
        name = spec["name"]
        rows = _rows(read(OBJECT_GET_URI, {"from": {"id": [owner.object]}}, {
            "return": ["id", name], **({"platform": platform} if platform is not None else {}),
        }))
        if len(rows) != 1 or not _same_identity(rows[0].get("id"), owner.object) or not _has_field(rows[0], name):
            raise OperationContractError("INVALID_READBACK", "Related prerequisite must resolve on the exact owner.")
        current = _field_value(rows[0], name)
        _require_object_property_value(owner_metadata[name.casefold()], current)
        if not condition_values_equal(current, spec["value"]):
            raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED", "Separately preview the prerequisite on this exact association owner.", details={
                "object_id": object_id, "owner_id": owner.object, "mutation_dispatched": False,
                "prerequisite_changes": [{"operation": "object.setProperty", "object_id": owner.object,
                    "discovery_meaning": name, "selection": "live_discovered_Field_Handle", "required_value": spec["value"]}],
            })
        owner_values.append((name, current))
    for name, current in owner_values:
        _append_association_condition(requirements, source=source, owner=owner, property_name=name,
                                      value=current, info=owner_metadata[name.casefold()], platform=platform)
    for name, identity in owner_references.items():
        _append_association_condition(requirements, source=source, owner=owner, property_name=name,
                                      value=identity, info=owner_metadata[name.casefold()], platform=platform,
                                      is_reference=True)


def _append_association_condition(requirements, *, source, owner, property_name, value, info, platform, is_reference=False):
    requirement = {"source_id": source["id"], "owner_id": owner.object, "property": property_name, "value": value,
                   "source_identity": {key: source.get(key) for key in ("id", "name", "type", "path")},
                   "owner_identity": {key: owner.row.get(key) for key in ("id", "name", "type", "path")},
                   "metadata": info.as_dict()}
    if is_reference:
        requirement["is_reference"] = True
    if platform is not None:
        requirement["platform"] = platform
    if requirement not in requirements:
        requirements.append(requirement)
    if len(requirements) > 16:
        raise OperationContractError("REFERENCE_DEPENDENCY_LIMIT", "Related condition count exceeds 16.")


def _existing_override_applicability(info, dependency, *, read, object_id, version, proofs):
    if object_id is None or version is None or proofs is None:
        return None
    from .override_applicability import prove_existing_absent_override, DEPENDENCY
    if dependency != DEPENDENCY:
        return None
    key = (info.name, canonical_sha256(dependency))
    if key not in proofs:
        try:
            proofs[key] = prove_existing_absent_override(version=version, object_id=object_id,
                info=info, dependency=dependency, read=read)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            raise OperationContractError("OVERRIDE_APPLICABILITY_INVALID", str(exc)) from exc
    return proofs[key]


def _collect_existing_condition_closure(
    sources, *, read, object_id, property_info_by_name, property_info_cache,
    wwise_version=None, override_applicability=None,
):
    """Acquire the complete bounded Self graph before selecting prerequisites.

    A controller can be reached through several fields. Choosing its value
    while following the first path loses restrictions disclosed by later paths.
    Collection only acquires metadata; the ordinary planner still validates
    each native shape, checks live values and owns every prospective write.
    """
    collected = {info.name.casefold(): info for info in sources}
    controllers: set[str] = set()
    visited: set[str] = set()

    def visit(info, path):
        key = info.name.casefold()
        if key in path:
            raise OperationContractError("REFERENCE_DEPENDENCY_CYCLE", "Reference activation dependencies contain a cycle.")
        if key in visited:
            return
        if len(path) >= MAX_CONDITION_PATH_FIELDS:
            raise OperationContractError("REFERENCE_DEPENDENCY_LIMIT", "Condition path exceeds the finite unique-field budget.")
        for dependency in info.dependencies:
            if is_terminal_override_dependency(info.name, info.type, dependency):
                continue
            if (dependency.get("action") != "Enable" or dependency.get("context") != "Self"
                    or dependency.get("type") not in {"property", "override", "reference"}):
                continue
            name = dependency.get("property")
            if not isinstance(name, str) or _REFERENCE_ACTIVATION_FIELD_NAME.fullmatch(name) is None:
                continue  # The ordinary planner reports the malformed shape.
            if _existing_override_applicability(info, dependency, read=read, object_id=object_id,
                    version=wwise_version, proofs=override_applicability) is not None:
                continue
            controller = name.casefold()
            controllers.add(controller)
            if len(controllers) > MAX_CONDITION_CONTROLLERS:
                raise OperationContractError("REFERENCE_DEPENDENCY_LIMIT", "Reference activation dependency count exceeds the finite unique-field budget.")
            child = collected.get(controller) or property_info_by_name.get(controller)
            if child is None:
                try:
                    child = (_read_property_info_cached(read, cache=property_info_cache, name=name, object_id=object_id)
                             if property_info_cache is not None else _read_property_info(read, name=name, object_id=object_id))
                except OperationContractError as exc:
                    raise OperationContractError(exc.error_code,
                        "Required condition controller metadata is unavailable; this field change cannot be prepared.",
                        details={"reason": "required_controller_metadata_unavailable", "field": info.name,
                            "controller": name, "cause": {"error_code": exc.error_code,
                                "message": str(exc), "details": exc.details}}) from exc
            if child.name != name:
                raise OperationContractError("INVALID_METADATA", "Condition controller metadata names a different field.")
            collected[controller] = child
            property_info_by_name[controller] = child
            visit(child, (*path, key))
        visited.add(key)

    for info in tuple(collected.values()):
        visit(info, ())
    return tuple(collected.values())


def _apply_reference_activation_dependencies(
    metadata: PropertyInfoMetadataRecord,
    *,
    read: ReadCall,
    property_specs: list[dict[str, Any]],
    property_info_by_name: dict[str, PropertyInfoMetadataRecord],
    derived_properties: dict[str, Any],
    request_path: str,
    object_id: Any | None = None,
    class_id: int | None = None,
    property_info_cache: dict[
        tuple[str, str, str],
        PropertyInfoMetadataRecord,
    ] | None = None,
    _activation_path: tuple[str, ...] = (),
    _activation_fields: set[str] | None = None,
    _condition_sources: tuple[PropertyInfoMetadataRecord, ...] = (),
    reference_requirements: dict[str, Any] | None = None,
    desired_references: Mapping[str, Any] | None = None,
    related_conditions: list[dict[str, Any]] | None = None,
    context_binding=None,
    platform: str | None = None,
    _closure_collected: bool = False,
    wwise_version: str | None = None,
    override_applicability: dict | None = None,
    structural_applicability: dict | None = None,
) -> tuple[str, ...]:
    """Compile bounded scalar and reference-presence activation requirements.

    Wwise references such as ``OutputBus`` can be accepted syntactically while
    remaining inherited unless a same-object Boolean override is enabled.  The
    dependency is therefore part of the reviewed dispatch, field snapshot, and
    operation-specific verification rather than a hidden follow-up call.
    """

    if (object_id is None) == (class_id is None):  # pragma: no cover - internal invariant.
        raise AssertionError("object_id or class_id must be supplied exclusively")

    if object_id is not None and not _closure_collected:
        _condition_sources = _collect_existing_condition_closure(
            (metadata, *_condition_sources), read=read, object_id=object_id,
            property_info_by_name=property_info_by_name, property_info_cache=property_info_cache,
            wwise_version=wwise_version, override_applicability=override_applicability,
        )
        _closure_collected = True

    if len(_activation_path) >= MAX_CONDITION_PATH_FIELDS:
        raise OperationContractError("REFERENCE_DEPENDENCY_LIMIT", "Condition path exceeds the finite unique-field budget.",
            details={"maximum_path_fields": MAX_CONDITION_PATH_FIELDS, "maximum_controller_fields": MAX_CONDITION_CONTROLLERS})
    path = (*_activation_path, metadata.name.casefold())
    all_fields = set() if _activation_fields is None else _activation_fields
    activation_names: list[str] = []
    seen_dependencies: set[str] = set()
    for index, dependency in enumerate(metadata.dependencies):
        if is_terminal_override_dependency(metadata.name, metadata.type, dependency):
            continue
        if _existing_override_applicability(metadata, dependency, read=read, object_id=object_id,
                version=wwise_version, proofs=override_applicability) is not None:
            continue
        # Reflected attenuation metadata also describes UI visibility. This
        # exact Show rule is not an activation requirement or an implied write.
        if is_master_bus_visibility_dependency(dependency):
            if dependency["value"] is True:
                if object_id is None:
                    raise OperationContractError("FIELD_OBJECT_SCOPE_REQUIRED", "Master-bus visibility needs fresh object-scoped applicability proof on the selected existing object.")
                from .reference_applicability import is_reference, prove
                if is_reference(metadata):
                    try:
                        proof = prove(version=wwise_version, object_id=object_id, info=metadata, read=read, platform=platform)
                    except (ValueError, KeyError, TypeError, OSError) as exc:
                        raise OperationContractError("REFERENCE_APPLICABILITY_UNPROVEN", str(exc)) from exc
                    if structural_applicability is not None:
                        structural_applicability[metadata.name] = proof
                else:
                    _require_platform_field_enabled(read, object_id=object_id, field_name=metadata.name,
                        platform=platform or "{00000000-0000-0000-0000-000000000000}")
            continue
        if dependency.get("type") == "reference" and reference_requirements is not None:
            expected_fields = {"type", "action", "context", "property", "conditions"}
            conditions = dependency.get("conditions")
            name = dependency.get("property")
            if (set(dependency) != expected_fields or not isinstance(name, str)
                    or _REFERENCE_ACTIVATION_FIELD_NAME.fullmatch(name) is None
                    or not all(isinstance(dependency.get(key), str) for key in ("action", "context"))):
                raise OperationContractError("INVALID_METADATA", "Reference-presence dependency metadata is malformed.")
            from .metadata_restrictions import reference_presence_condition, MetadataRestrictionError
            try:
                required_presence = reference_presence_condition(conditions)
                if dependency["action"] == "Enable":
                    accumulated = {
                        reference_presence_condition(item.get("conditions"))
                        for source in (metadata, *_condition_sources) for item in source.dependencies
                        if item.get("type") == "reference" and item.get("action") == dependency["action"]
                        and item.get("context") == dependency["context"]
                        and isinstance(item.get("property"), str) and item["property"].casefold() == name.casefold()
                    }
                    if len(accumulated) != 1:
                        raise OperationContractError("REFERENCE_DEPENDENCY_CONFLICT", "Reference-presence conditions require incompatible states.")
            except MetadataRestrictionError as exc:
                raise OperationContractError("INVALID_METADATA", str(exc)) from exc
            if dependency["action"] == "Show" and dependency["context"] in {"Self", "Parent", "AssocParent"}:
                continue
            if dependency["action"] != "Enable" or dependency["context"] != "Self":
                raise OperationContractError("CONSTRAINED_REFERENCE_BOUNDARY", "Reference-presence activation needs its exact object context.")
            if name.casefold() in path:
                raise OperationContractError("REFERENCE_DEPENDENCY_CYCLE", "Reference activation dependencies contain a cycle.")
            all_fields.add(name.casefold())
            if len(all_fields) > MAX_CONDITION_CONTROLLERS:
                raise OperationContractError("REFERENCE_DEPENDENCY_LIMIT", "Reference activation dependency count exceeds the finite unique-field budget.")
            if object_id is None:
                raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED", "A reference prerequisite needs an explicit target or a staged object-scoped Preview.")
            reference_info = property_info_by_name.get(name.casefold())
            if reference_info is None:
                reference_info = _read_property_info_cached(read, cache=property_info_cache, name=name, object_id=object_id) if property_info_cache is not None else _read_property_info(read, name=name, object_id=object_id)
                property_info_by_name[name.casefold()] = reference_info
            if reference_info.name != name:
                raise OperationContractError("INVALID_METADATA", "Reference prerequisite metadata names a different field.")
            _require_object_reference_metadata(reference_info)
            rows = _rows(read(OBJECT_GET_URI, {"from": {"id": [object_id]}}, {
                "return": ["id", name], **({"platform": platform} if platform is not None else {}),
            }))
            if len(rows) != 1 or not _same_identity(rows[0].get("id"), object_id) or not _has_field(rows[0], name):
                raise OperationContractError("INVALID_READBACK", "Reference prerequisite must resolve on the exact object.")
            value = _field_value(rows[0], name)
            identity = None if _reference_value_is_null(value) else _reference_identity(value)
            if not _reference_value_is_null(value) and (not isinstance(identity, str) or _PLUGIN_GUID.fullmatch(identity) is None):
                raise OperationContractError("INVALID_READBACK", "Reference prerequisite must expose a canonical GUID or native null.")
            if desired_references is not None and name.casefold() in desired_references:
                identity = desired_references[name.casefold()]
            if (identity is not None) != required_presence:
                raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED", "Choose and separately preview the required reference state before editing this field.", details={
                    "object_id": object_id, "property": metadata.name, "mutation_dispatched": False,
                    "prerequisite_changes": [{"operation": "object.setReference", "discovery_meaning": name,
                        "selection": "live_discovered_Field_Handle", "required_presence": required_presence,
                        "target_selection": "user_chosen_exact_object" if required_presence else "clear_reference"}],
                })
            reference_requirements[name] = identity
            activation_names.extend(_apply_reference_activation_dependencies(
                reference_info, read=read, object_id=object_id,
                property_specs=property_specs, property_info_by_name=property_info_by_name,
                derived_properties=derived_properties, request_path=request_path,
                property_info_cache=property_info_cache, _activation_path=path,
                _activation_fields=all_fields, _condition_sources=_condition_sources,
                reference_requirements=reference_requirements,
                desired_references=desired_references,
                related_conditions=related_conditions, context_binding=context_binding,
                platform=platform,
                _closure_collected=_closure_collected,
                wwise_version=wwise_version, override_applicability=override_applicability,
                structural_applicability=structural_applicability,
            ))
            continue
        fields = set(dependency)
        expected_fields = (_REFERENCE_ACTIVATION_DEPENDENCY_FIELDS | {"conditions"}
                           if dependency.get("type") == "property"
                           else _REFERENCE_ACTIVATION_DEPENDENCY_FIELDS)
        if fields != expected_fields:
            raise OperationContractError(
                "INVALID_METADATA",
                "Reference dependency metadata does not match the closed activation shape.",
                details={
                    "reference": metadata.name,
                    "request_path": request_path,
                    "dependency_index": index,
                    "fields": sorted(str(field) for field in fields),
                    "expected_fields": sorted(expected_fields),
                },
            )

        action = dependency.get("action")
        context = dependency.get("context")
        property_name = dependency.get("property")
        dependency_type = dependency.get("type")
        if not all(
            isinstance(value, str)
            for value in (action, context, property_name, dependency_type)
        ):
            raise OperationContractError(
                "INVALID_METADATA",
                "Reference dependency metadata fields must all be strings.",
                details={
                    "reference": metadata.name,
                    "request_path": request_path,
                    "dependency_index": index,
                },
            )
        if (
            not property_name
            or property_name.startswith("@")
            or _REFERENCE_ACTIVATION_FIELD_NAME.fullmatch(property_name) is None
            or property_name.casefold() == metadata.name.casefold()
        ):
            raise OperationContractError(
                "INVALID_METADATA",
                "Reference dependency metadata names an invalid activation property.",
                details={
                    "reference": metadata.name,
                    "request_path": request_path,
                    "dependency_index": index,
                    "property": property_name,
                },
            )
        required_value = True
        if dependency_type == "property":
            from .metadata_restrictions import condition_restriction, condition_matches, intersect_condition_restrictions, MetadataRestrictionError
            try:
                if action == "Show" and context in {"Self", "Parent", "AssocParent"}:
                    condition_restriction(dependency.get("conditions"))
                    continue
                restriction = intersect_condition_restrictions([
                    condition_restriction(item.get("conditions"))
                    for source in (metadata, *_condition_sources)
                    for item in source.dependencies
                    if item.get("type") == "property"
                    and item.get("action") == action and item.get("context") == context
                    and isinstance(item.get("property"), str)
                    and item["property"].casefold() == property_name.casefold()
                ])
            except MetadataRestrictionError as exc:
                code = "REFERENCE_DEPENDENCY_CONFLICT" if exc.error_code == "CONDITION_CONFLICT" else "CONSTRAINED_REFERENCE_BOUNDARY"
                raise OperationContractError(code, str(exc),
                    details={"reference": metadata.name, "property": property_name}) from exc
            if action == "Enable" and context == "AssocParent" and related_conditions is not None:
                _prepare_association_parent_condition(
                    object_id=object_id, property_name=property_name, restriction=restriction,
                    read=read, requirements=related_conditions, activation_path=path,
                    platform=platform, context_binding=context_binding,
                )
                continue
            supplied = next((spec for spec in property_specs
                             if str(spec.get("name", "")).casefold() == property_name.casefold()), None)
            if supplied is not None:
                required_value = supplied["value"]
                if not condition_matches(restriction, required_value):
                    raise OperationContractError("REFERENCE_DEPENDENCY_CONFLICT",
                        "An explicit property value conflicts with the activation condition.",
                        details={"property": property_name, "value": required_value, "restriction": restriction})
            else:
                choices = restriction.get("values", [])
                if object_id is not None:
                    rows = _rows(read(OBJECT_GET_URI, {"from": {"id": [object_id]}},
                                      {"return": ["id", property_name], **({"platform": platform} if platform is not None else {})}))
                    if len(rows) != 1 or not _same_identity(rows[0].get("id"), object_id) or not _has_field(rows[0], property_name):
                        raise OperationContractError("INVALID_READBACK", "Condition value must resolve on the exact object.")
                    required_value = _field_value(rows[0], property_name)
                    if not condition_matches(restriction, required_value) and len(choices) == 1:
                        required_value = choices[0]["value"]
                    elif not condition_matches(restriction, required_value):
                        raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED",
                            "Choose an explicit prerequisite value satisfying the live condition.",
                            details={"property": property_name, "current_value": required_value,
                                     "restriction": restriction, "mutation_dispatched": False,
                                     "prerequisite_changes": [{
                                         "operation": "object.setProperty", "discovery_meaning": property_name,
                                         "object_id": object_id, "selection": "live_discovered_Field_Handle",
                                         "restriction": restriction,
                                     }]})
                elif len(choices) == 1:
                    required_value = choices[0]["value"]
                else:
                    raise OperationContractError("REFERENCE_ACTIVATION_REQUIRED",
                        "A new object needs an explicit prerequisite value satisfying the live condition.",
                        details={"property": property_name, "restriction": restriction, "mutation_dispatched": False})
        if not (
            dependency_type in {"override", "property"}
            and action == "Enable"
            and context == "Self"
        ):
            raise OperationContractError(
                "CONSTRAINED_REFERENCE_BOUNDARY",
                "This context requires a supported same-object Enable scalar or override dependency.",
                details={
                    "reference": metadata.name,
                    "request_path": request_path,
                    "dependency_index": index,
                    "dependency": {
                        "type": dependency_type,
                        "action": action,
                        "context": context,
                        "property": property_name,
                    },
                },
            )

        property_key = property_name.casefold()
        if property_key in path:
            raise OperationContractError("REFERENCE_DEPENDENCY_CYCLE", "Reference activation dependencies contain a cycle.", details={"property": property_name})
        all_fields.add(property_key)
        if len(all_fields) > MAX_CONDITION_CONTROLLERS:
            raise OperationContractError("REFERENCE_DEPENDENCY_LIMIT", "Reference activation dependency count exceeds the finite unique-field budget.")
        if property_key in seen_dependencies:
            prior = next(spec for spec in property_specs if str(spec["name"]).casefold() == property_key)
            if not condition_values_equal(prior["value"], required_value):
                raise OperationContractError("REFERENCE_DEPENDENCY_CONFLICT", "Reference activation conditions conflict.", details={"property": property_name})
            continue
        seen_dependencies.add(property_key)

        property_info = property_info_by_name.get(property_key)
        if property_info is None:
            property_info = (
                _read_property_info_cached(
                    read,
                    cache=property_info_cache,
                    name=property_name,
                    object_id=object_id,
                    class_id=class_id,
                )
                if property_info_cache is not None
                else _read_property_info(
                    read,
                    name=property_name,
                    object_id=object_id,
                    class_id=class_id,
                )
            )
            property_info_by_name[property_key] = property_info
        if (
            property_info.name != property_name
            or (dependency_type == "override" and property_info.type.casefold() not in {"bool", "boolean"})
        ):
            raise OperationContractError(
                "INVALID_METADATA",
                "A reference activation dependency must resolve to the exact Boolean property.",
                details={
                    "reference": metadata.name,
                    "request_path": request_path,
                    "property": property_name,
                    "metadata_name": property_info.name,
                    "metadata_type": property_info.type,
                },
            )
        if (dependency_type == "property" and supplied is None
                and property_info.type.casefold().startswith(("int", "uint"))
                and isinstance(required_value, float) and math.isfinite(required_value)
                and required_value.is_integer()):
            required_value = int(required_value)
        _require_object_property_value(property_info, required_value)
        activation_names.extend(_apply_reference_activation_dependencies(
            property_info, read=read, property_specs=property_specs,
            property_info_by_name=property_info_by_name,
            derived_properties=derived_properties, request_path=request_path,
            object_id=object_id, class_id=class_id, property_info_cache=property_info_cache,
            _activation_path=path, _activation_fields=all_fields,
            _condition_sources=_condition_sources,
            reference_requirements=reference_requirements,
            desired_references=desired_references,
            related_conditions=related_conditions, context_binding=context_binding,
            platform=platform,
            _closure_collected=_closure_collected,
            wwise_version=wwise_version, override_applicability=override_applicability,
                structural_applicability=structural_applicability,
        ))

        matching_specs = [
            spec
            for spec in property_specs
            if isinstance(spec.get("name"), str)
            and str(spec["name"]).casefold() == property_key
        ]
        if len(matching_specs) > 1:  # pragma: no cover - normalized descriptors are unique.
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Reference activation property specifications are not unique.",
                details={"request_path": request_path, "property": property_name},
            )
        if matching_specs:
            property_spec = matching_specs[0]
            if not condition_values_equal(property_spec.get("value"), required_value):
                raise OperationContractError(
                    "REFERENCE_DEPENDENCY_CONFLICT",
                    "An explicit property value conflicts with the reference activation requirement.",
                    details={
                        "reference": metadata.name,
                        "request_path": request_path,
                        "property": property_name,
                        "value": property_spec.get("value"),
                    },
                )
        else:
            property_spec = {
                "name": property_info.name,
                "value": required_value,
                "metadata_type": property_info.type,
                "derived": True,
            }
            if dependency_type == "property":
                property_spec["condition_restriction"] = restriction
            property_specs.append(property_spec)
            derived_properties[property_info.name] = required_value

        activators = property_spec.setdefault("activates_references", [])
        if not isinstance(activators, list):  # pragma: no cover - internal invariant.
            raise OperationContractError(
                "INVALID_PREVIEW",
                "Reference activation provenance is malformed.",
                details={"request_path": request_path, "property": property_name},
            )
        if metadata.name not in activators:
            activators.append(metadata.name)
        activation_names.append(property_info.name)

    return tuple(dict.fromkeys(activation_names))
